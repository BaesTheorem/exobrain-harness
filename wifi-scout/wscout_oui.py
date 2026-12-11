"""Vendor lookup for access point addresses (BSSIDs), from the IEEE registry.

The first three octets of a BSSID name the maker of the radio. The maker tells
a wireless engineer what kind of network it is before anyone connects: Cisco
Meraki or Ruckus hardware is a planned installation, a Sagemcom or Commscope
box is the gateway that a cable company supplied, and a Cradlepoint is a
cellular router.

Two facts make the lookup less direct than one table read:

- An access point that carries more than one network name gives each extra
  name a "locally administered" address made from its own (bit 1 of the first
  octet is set, and vendors also step the first octet by 4 for each name).
  `vendor()` maps such an address to its base when the registry has one, and
  marks the result `inferred`.
- A vendor name does not always name one product class. The table below gives
  each name the class that is most probable for a fixed access point, and the
  model gives this evidence a small weight.

Source: https://standards-oui.ieee.org/oui/oui.csv (public registry).
"""

from __future__ import annotations

import csv
import io
from typing import NamedTuple

from wscout_net import http
from wscout_paths import cached

OUI_URL = "https://standards-oui.ieee.org/oui/oui.csv"

# (text that the registry name contains, class, ISP hint). The first match wins,
# so a more specific name comes before a more general one.
#   enterprise   planned, centrally managed access points
#   managed      small-business managed gear (one site, a controller)
#   mesh         home mesh systems that small shops frequently buy
#   consumer     a retail router
#   isp_gateway  the box that the internet provider supplied
#   cellular     a router whose uplink is a cellular modem
#   device       not network infrastructure (a printer, a TV, a phone hotspot)
VENDOR_CLASSES: tuple[tuple[str, str, str], ...] = (
    ("cisco meraki", "enterprise", ""),
    ("ruckus", "enterprise", ""),
    ("hewlett packard enterprise", "enterprise", ""),   # Aruba access points are registered under this name
    ("aruba", "enterprise", ""),
    ("extreme networks", "enterprise", ""),
    ("mist systems", "enterprise", ""),
    ("juniper", "enterprise", ""),
    ("fortinet", "enterprise", ""),
    ("cambium", "enterprise", ""),
    ("arista", "enterprise", ""),
    ("mojo networks", "enterprise", ""),
    ("alcatel-lucent enterprise", "enterprise", ""),
    ("sonicwall", "enterprise", ""),
    ("watchguard", "enterprise", ""),
    ("sophos", "enterprise", ""),
    ("nomadix", "enterprise", ""),
    ("cisco-linksys", "consumer", ""),
    ("linksys", "consumer", ""),
    ("cisco spvtg", "isp_gateway", "cable"),
    ("cisco", "enterprise", ""),
    ("ubiquiti", "managed", ""),
    ("engenius", "managed", ""),
    ("open mesh", "managed", ""),
    ("datto", "managed", ""),
    ("grandstream", "managed", ""),
    ("routerboard", "managed", ""),
    ("cradlepoint", "cellular", "cellular"),
    ("inseego", "cellular", "cellular"),
    ("sierra wireless", "cellular", "cellular"),
    ("peplink", "cellular", "cellular"),
    ("pepwave", "cellular", "cellular"),
    ("eero", "mesh", ""),
    ("google", "mesh", "google-fiber"),
    ("nest labs", "mesh", "google-fiber"),
    ("plume", "mesh", ""),
    ("airties", "mesh", ""),
    ("commscope", "isp_gateway", "cable-or-att"),
    ("arris", "isp_gateway", "cable-or-att"),
    ("sagemcom", "isp_gateway", "cable"),
    ("askey", "isp_gateway", "cable"),
    ("hitron", "isp_gateway", "cable"),
    ("ubee", "isp_gateway", "cable"),
    ("vantiva", "isp_gateway", "cable"),
    ("technicolor", "isp_gateway", "cable"),
    ("humax", "isp_gateway", "att"),
    ("2wire", "isp_gateway", "att"),
    ("nokia", "isp_gateway", "att-or-fwa"),
    ("arcadyan", "isp_gateway", "fwa"),
    ("sercomm", "isp_gateway", "fwa"),
    ("wistron", "isp_gateway", "fwa"),
    ("gemtek", "isp_gateway", "fwa"),
    ("calix", "isp_gateway", "regional-fiber"),
    ("adtran", "isp_gateway", "regional-fiber"),
    ("zyxel", "isp_gateway", "regional-fiber"),
    ("actiontec", "isp_gateway", ""),
    ("kaon", "isp_gateway", ""),
    ("taicang t&w", "isp_gateway", ""),
    ("cig shanghai", "isp_gateway", ""),
    ("smartrg", "isp_gateway", ""),
    ("altice", "isp_gateway", "cable"),
    ("comcast", "isp_gateway", "cable"),
    ("tp-link", "consumer", ""),
    ("netgear", "consumer", ""),
    ("asustek", "consumer", ""),
    ("belkin", "consumer", ""),
    ("d-link", "consumer", ""),
    ("tenda", "consumer", ""),
    ("xiaomi", "consumer", ""),
    ("apple", "device", ""),
    ("samsung", "device", ""),
    ("roku", "device", ""),
    ("sonos", "device", ""),
    ("hp inc", "device", ""),
    ("seiko epson", "device", ""),
    ("canon", "device", ""),
    ("brother", "device", ""),
    ("amazon", "device", ""),
    ("vizio", "device", ""),
    ("lg electronics", "device", ""),
    ("lg innotek", "device", ""),
    ("intel corporate", "device", ""),
    ("murata", "device", ""),
    ("espressif", "device", ""),
    ("tuya", "device", ""),
    ("ring llc", "device", ""),
    ("wyze", "device", ""),
    ("ecobee", "device", ""),
    ("chamberlain", "device", ""),
    ("texas instruments", "device", ""),
    ("azurewave", "device", ""),
    ("liteon", "device", ""),
    ("hon hai", "device", ""),
    ("tesla", "device", ""),
    ("harman", "device", ""),
    ("motorola mobility", "device", ""),
    ("microsoft", "device", ""),
    ("nintendo", "device", ""),
    ("sony", "device", ""),
)

INFRA = ("enterprise", "managed", "mesh", "consumer", "isp_gateway", "cellular", "unknown")


class Vendor(NamedTuple):
    name: str        # registry name, "" when no entry matches
    cls: str         # one of the classes above, or "unknown"
    isp_hint: str
    inferred: bool   # True when the address is a virtual one mapped to a base entry


def normalize(bssid: str) -> str:
    """Lower case, colon separated, each octet two digits (Apple omits a leading zero)."""
    parts = bssid.strip().lower().replace("-", ":").split(":")
    if len(parts) != 6:
        return bssid.strip().lower()
    return ":".join(p.zfill(2) for p in parts)


def _parse_registry(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for row in csv.reader(io.StringIO(text)):
        if len(row) >= 3 and len(row[1]) == 6:
            out[row[1].lower()] = row[2].strip()
    return out


_registry: dict[str, str] | None = None
_by_tail: dict[str, list[tuple[int, str]]] | None = None


def registry(refresh: bool = False) -> dict[str, str]:
    """{six hex digits: organization}. Downloaded once, then kept for 90 days."""
    global _registry, _by_tail
    if _registry is not None and not refresh:
        return _registry

    def fetch() -> dict | None:
        r = http(OUI_URL, timeout=90)
        reg = _parse_registry(r.text) if r.ok else {}
        return reg if len(reg) > 20000 else None

    reg: dict[str, str] = cached("ieee-oui", 90, fetch, refresh=refresh).data or {}
    _registry, _by_tail = reg, None
    return reg


def load_registry(reg: dict[str, str]) -> None:
    """Use `reg` in place of the downloaded registry (tests)."""
    global _registry, _by_tail
    _registry, _by_tail = dict(reg), None


def _tails() -> dict[str, list[tuple[int, str]]]:
    global _by_tail
    if _by_tail is None:
        _by_tail = {}
        for prefix, name in registry().items():
            _by_tail.setdefault(prefix[2:], []).append((int(prefix[:2], 16), name))
    return _by_tail


def classify(name: str) -> tuple[str, str]:
    low = name.lower()
    for needle, cls, hint in VENDOR_CLASSES:
        if needle in low:
            return cls, hint
    return "unknown", ""


def is_local(bssid: str) -> bool:
    """True for a locally administered address (bit 1 of the first octet)."""
    try:
        return bool(int(normalize(bssid)[:2], 16) & 0x02)
    except ValueError:
        return False


def vendor(bssid: str) -> Vendor:
    b = normalize(bssid).replace(":", "")
    if len(b) != 12:
        return Vendor("", "unknown", "", False)
    reg = registry()
    name = reg.get(b[:6])
    if name:
        return Vendor(name, *classify(name), False)
    if not is_local(bssid):
        return Vendor("", "unknown", "", False)
    # Rule 1, most vendors (Ubiquiti and others): the base has the same second
    # and third octets, and a first octet that is lower by 2, 6, 10, ... Take the nearest.
    first = int(b[:2], 16)
    best: tuple[int, str] | None = None
    for base_first, base_name in _tails().get(b[2:6], ()):
        diff = (first - base_first) % 256
        if diff % 4 == 2 and diff <= 30 and (best is None or diff < best[0]):
            best = (diff, base_name)
    if best:
        return Vendor(best[1], *classify(best[1]), True)
    # Rule 2, Cisco Meraki: the radio for the second band also changes one bit of
    # the third octet (a8:46:9d becomes aa:46:8d). Measured on a field of 33
    # such addresses that share their last octets with registered Meraki bases.
    # Only a Meraki entry is accepted, so a random address rarely matches.
    third = int(b[4:6], 16)
    for low in (0x0, 0x4, 0x8, 0xC):
        base_first = (first & 0xF0) | low
        for bit in range(8):
            name = reg.get(f"{base_first:02x}{b[2:4]}{third ^ (1 << bit):02x}")
            if name and "meraki" in name.lower():
                return Vendor(name, *classify(name), True)
    return Vendor("", "unknown", "", False)
