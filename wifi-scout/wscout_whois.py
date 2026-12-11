"""Find the public internet address of a venue from outside, then measure the path to it.

A venue with a server or a mail relay on its own line leaks the address of
that line in public records. Three records are read, all through public
lookups:

- DNS: the A records of the venue's domain, the hosts in its MX records, and
  the `ip4:` entries of its SPF record. An address that belongs to an access
  provider or to the organization itself (not to a web host or a mail
  service) is probably on the venue's own line. The downtown library's SPF
  record names one such address.
- ARIN WHOIS: an organization with its own address blocks (libraries,
  universities, hospitals, large hotels) is listed by name.
- Routing: RIPEstat names the network (ASN) that announces an address. The
  holder is the venue's upstream provider, which is a fact about the line.

With an address, `ping_stats` measures loss and round-trip spread from this
computer, with a control target measured in the same minute. That is a
measurement of the venue's line with no visit. Limits: many routers ignore
ping (then the result is "no answer", which is not "line down"), and the
figure includes this computer's own link, which the control exposes.

Small cafes rarely leak an address. Their sites and mail are hosted.
"""

from __future__ import annotations

import ipaddress
import re
import subprocess
from typing import Any
from urllib.parse import quote, urlparse

from wscout_net import get_json, http
from wscout_paths import cached, offline

DOH = "https://dns.google/resolve"
HOSTING = ("amazon", "google llc", "google cloud", "microsoft", "cloudflare", "fastly", "akamai", "squarespace", "wix",
           "godaddy", "automattic", "shopify", "digitalocean", "linode", "ovh", "hetzner", "proofpoint", "mimecast",
           "sendgrid", "twilio", "mailgun", "rackspace", "salesforce", "hubspot", "rocket science", "oracle", "zoho",
           "namecheap", "unified layer", "newfold", "endurance", "liquid web", "vultr", "choopa", "leaseweb",
           "dreamhost", "siteground", "wpengine", "wp engine", "kinsta", "netlify", "vercel", "github", "weebly",
           "square", "hosting", "cloud", "datacenter", "data center", "server", "incapsula", "imperva", "sucuri",
           "constant contact", "mailchimp", "sparkpost", "message systems", "postmark", "elastic email", "ionos",
           "network solutions", "web.com", "tucows", "hostinger", "a2 hosting", "inmotion", "pair networks", "webflow")


def domain_of(url: str | None) -> str | None:
    if not url:
        return None
    host = urlparse(url if "//" in url else "//" + url).hostname or ""
    host = host.lower().removeprefix("www.")
    return host if "." in host else None


def _doh(name: str, rtype: str) -> list[str]:
    d = get_json(DOH, params={"name": name, "type": rtype}, timeout=15)
    return [a.get("data", "") for a in (d or {}).get("Answer", []) if a.get("data")]


def dns_addresses(domain: str) -> list[dict]:
    """[{ip, via}] from the A, MX and SPF records of a domain."""
    found: dict[str, str] = {}
    for ip in _doh(domain, "A"):
        found.setdefault(ip, "A record")
    for mx in _doh(domain, "MX"):
        host = mx.split()[-1].rstrip(".")
        if host:
            for ip in _doh(host, "A")[:2]:
                found.setdefault(ip, f"MX {host}")
    for txt in _doh(domain, "TXT"):
        if "v=spf1" in txt:
            for m in re.finditer(r"ip4:([0-9.]+)(/\d+)?", txt):
                found.setdefault(m.group(1), "SPF record")
    out = []
    for ip, via in found.items():
        try:
            if ipaddress.ip_address(ip).is_global:
                out.append({"ip": ip, "via": via})
        except ValueError:
            continue
    return out


def network_of(ip: str) -> dict[str, Any] | None:
    """{asn, holder, prefix} of the network that announces an address (RIPEstat)."""

    def fetch() -> dict | None:
        d = get_json("https://stat.ripe.net/data/network-info/data.json", params={"resource": ip}, timeout=25)
        try:
            asns, prefix = d["data"]["asns"], d["data"]["prefix"]
        except (TypeError, KeyError):
            return None
        if not asns:
            return {"asn": None, "holder": "", "prefix": prefix}
        h = get_json("https://stat.ripe.net/data/as-overview/data.json", params={"resource": f"AS{asns[0]}"}, timeout=25)
        return {"asn": int(asns[0]), "holder": ((h or {}).get("data") or {}).get("holder") or "", "prefix": prefix}

    return cached(f"netinfo-{ip}", 90, fetch).data


def is_hosting(holder: str) -> bool:
    low = holder.lower()
    return any(w in low for w in HOSTING)


ACCESS = ("research and education", "morenet", "kanren", "fiber", "communications", "cable", "telephone", "at&t", "comcast",
          "charter", "spectrum", "internet", "university", "college", "library", "county", "city of", "school", "telecom",
          "broadband", "verizon", "t-mobile", "lumen", "centurylink", "cox", "windstream", "frontier")


def leak(domain: str, refresh: bool = False) -> list[dict] | None:
    """Addresses in a domain's public DNS that are probably on the organization's own line.

    Each item: {ip, via, asn, holder, prefix}. None = no answer. [] = looked, found none.
    An SPF record also names mail services that send for the domain, so an
    address is kept only when its network belongs to an access provider, a
    research network, or a body whose name shares a word with the domain.
    """

    def fetch() -> list | None:
        addrs = dns_addresses(domain)
        if not addrs and not _doh(domain, "NS"):
            return None
        stem = domain.split(".")[0]
        out = []
        for a in addrs[:12]:
            net = network_of(a["ip"])
            if not net or not net.get("asn") or is_hosting(net["holder"]):
                continue
            low = net["holder"].lower()
            if any(w in low for w in ACCESS) or (len(stem) >= 4 and stem in re.sub(r"[^a-z0-9]", "", low)):
                out.append({**a, **net})
        out.sort(key=lambda x: x["via"] != "A record")
        return out[:4]

    return cached(f"dnsleak2-{domain}", 60, fetch, refresh=refresh).data


def arin_org_nets(name: str) -> list[dict]:
    """Address blocks that ARIN lists for an organization name: [{org, handle, cidr}]."""

    def fetch() -> list | None:
        r = http(f"https://whois.arin.net/rest/orgs;name={quote(name)}*", headers={"Accept": "application/json"}, timeout=25)
        if r.status == 404:
            return []
        d = r.json()
        if not r.ok or not isinstance(d, dict):
            return None
        refs = (d.get("orgs") or {}).get("orgRef") or []
        refs = refs if isinstance(refs, list) else [refs]
        out = []
        for ref in refs[:3]:
            n = get_json(f"https://whois.arin.net/rest/org/{ref['@handle']}/nets", headers={"Accept": "application/json"}, timeout=25)
            nets = ((n or {}).get("nets") or {}).get("netRef") or []
            nets = nets if isinstance(nets, list) else [nets]
            for net in nets[:8]:
                try:
                    blocks = ipaddress.summarize_address_range(ipaddress.ip_address(net["@startAddress"]),
                                                               ipaddress.ip_address(net["@endAddress"]))
                    for b in blocks:
                        out.append({"org": ref["@name"], "handle": ref["@handle"], "cidr": str(b)})
                except (KeyError, ValueError, TypeError):
                    continue
        return out

    return cached("arin-org-" + name.lower(), 90, fetch).data or []


def ping_once(target: str, count: int = 20, timeout_s: int = 40) -> dict[str, Any]:
    """Loss and round-trip times to one target, from the system ping."""
    try:
        p = subprocess.run(["/sbin/ping", "-c", str(count), "-i", "0.3", "-W", "1500", "-q", target],
                           capture_output=True, text=True, timeout=timeout_s, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"target": target, "error": type(e).__name__}
    out: dict[str, Any] = {"target": target}
    m = re.search(r"(\d+) packets transmitted, (\d+) (?:packets )?received", p.stdout)
    if m:
        sent, rcvd = int(m.group(1)), int(m.group(2))
        out.update(sent=sent, received=rcvd, loss_pct=round(100.0 * (sent - rcvd) / sent, 1) if sent else None)
    m = re.search(r"= ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+) ms", p.stdout)
    if m:
        out.update(min_ms=float(m.group(1)), avg_ms=float(m.group(2)), max_ms=float(m.group(3)), stddev_ms=float(m.group(4)))
    return out


def ping_stats(ip: str, count: int = 20, control: str = "1.1.1.1") -> dict[str, Any]:
    """Loss and spread to an address, and to a control target, measured one after the other."""
    if offline():
        return {"error": "offline"}
    ipaddress.ip_address(ip)   # raises on a value that is not an address, before it reaches a command line
    return {"target": ping_once(ip, count), "control": ping_once(control, count)}
