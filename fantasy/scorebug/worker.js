// scorebug: the live fantasy dashboard, served from Cloudflare so that it
// runs with the Mac off (fantasy/scorebug/README.md).
//
// The Mac (or a GitHub Actions runner when the Mac is away) posts a model
// snapshot to /ingest: each starter's mean, spread and pregame mixture, the
// correlations, team names and logos, the season odds. This Worker adds the
// live part on every request: ESPN's live fantasy points and the NFL game
// clocks, combined by model.js exactly as espncli.value.win_prob does.
//
// Routes: /ingest and /ingest/wire (POST, INGEST_TOKEN); /, /api/state,
// /api/wire, /logo/<id> (the view key, as ?k= once, then a cookie; or
// "Authorization: Bearer <VIEW_KEY>").
// Cron each minute: history every HISTORY_GAP_S while a game is on, and a
// GitHub dispatch of the snapshot workflow when the snapshot is stale.
// Bindings: KV SB; secrets INGEST_TOKEN, VIEW_KEY, ESPN_CREDENTIALS, GH_TOKEN,
// APNS_KEY, APNS_KEY_ID, APNS_TEAM_ID; vars APNS_TOPIC (the app bundle id),
// vars GH_REPO, GH_WORKFLOW. KV writes stay under the free tier's 1000 a day.

import { clockRemaining, shown, winProb } from "./model.js";
import { feedFilter, normalize } from "./wire.js";
import { seasonOdds } from "./season.js";
import PAGE from "./page.html";
import FAVICON from "./favicon-32.png";
import ICON192 from "./icon-192.png";
import TOUCH from "./apple-touch-icon.png";

const READS = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl";
const NFL = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard";
const UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15";
const LIVE_TTL_MS = 8000;           // ESPN reads shared by every request in an isolate
const HISTORY_GAP_S = 120;          // about 330 KV writes on a full Sunday (free plan: 1000 writes a day per account)
const INGEST_GAP_S = 180;           // a changed snapshot is written at most this often
const STALE_PREGAME_S = 20 * 60;    // refresh the snapshot this often while kickoffs are near
const STALE_IDLE_S = 6 * 3600;
const DISPATCH_GAP_S = 20 * 60;

const json = (obj, status = 200, extra = {}) =>
  new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json", "cache-control": "no-store", ...extra } });

let memo = { at: 0, key: "", val: null };

async function espnLive(env, snap) {
  const key = `${snap.season}:${snap.week}`;
  if (memo.key === key && Date.now() - memo.at < LIVE_TTL_MS) return memo.val;
  const creds = JSON.parse(env.ESPN_CREDENTIALS);
  const cookie = `espn_s2=${creds.espn_s2}; SWID=${creds.swid || creds.SWID}`;
  const url = `${READS}/seasons/${snap.season}/segments/0/leagues/${creds.league_id}?view=mMatchupScore&view=mScoreboard&scoringPeriodId=${snap.week}`;
  const [league, nfl] = await Promise.all([
    fetch(url, { headers: { cookie, "user-agent": UA, accept: "application/json" } }).then(r => r.ok ? r.json() : Promise.reject(new Error(`ESPN league ${r.status}`))),
    fetch(`${NFL}?seasontype=2&week=${snap.week}&dates=${snap.season}`, { headers: { "user-agent": UA } }).then(r => r.ok ? r.json() : Promise.reject(new Error(`NFL scoreboard ${r.status}`))),
  ]);
  const teams = {}, players = {}, lineups = {}, decided = {};   // decided: ESPN has closed the matchup
  for (const m of league.schedule || []) {
    if (m.matchupPeriodId !== snap.week) continue;
    for (const k of ["home", "away"]) {
      const s = m[k];
      if (!s) continue;
      teams[s.teamId] = s.totalPointsLive ?? s.totalPoints ?? 0;
      decided[s.teamId] = !!m.winner && m.winner !== "UNDECIDED";
      lineups[s.teamId] = [];
      for (const e of (s.rosterForCurrentScoringPeriod || {}).entries || []) {
        players[e.playerPoolEntry.id] = e.playerPoolEntry.appliedStatTotal ?? 0;
        if (e.lineupSlotId !== 20 && e.lineupSlotId !== 21) lineups[s.teamId].push(e.playerPoolEntry.id);
      }
    }
  }
  const games = {};   // pro team abbrev -> {state, left}
  for (const e of nfl.events || []) {
    const comp = (e.competitions || [{}])[0], st = (e.status || {}).type || {};
    const left = clockRemaining(st.state, (e.status || {}).period, (e.status || {}).displayClock);
    for (const c of comp.competitors || []) {
      const ab = (c.team || {}).abbreviation;
      if (ab) games[ab] = { state: st.state, left };
    }
  }
  memo = { at: Date.now(), key, val: { teams, players, lineups, decided, games, at: new Date().toISOString() } };
  return memo.val;
}

function compute(snap, live) {
  const g = t => live.games[t] || { state: "none", left: 0 };
  const pts = r => (g(r.team).state === "pre" || g(r.team).state === "none") ? null : (live.players[r.id] ?? 0);
  const views = {}, stale = [];
  for (const v of snap.views) {
    const w = winProb(v, pts, t => g(t).left);
    const side = (s, off) => ({
      team_id: s.team_id, team: s.team, actual: live.teams[s.team_id] ?? 0,
      rows: s.rows.map((r, i) => {
        const st = g(r.team), p = pts(r);
        return { id: r.id, slot: r.slot, name: r.name, team: r.team, opp: r.opp, kick: r.kick, status: r.status,
                 jersey: r.jersey, bank: p ?? 0, rem: Math.round(w.rem[off + i] * 10) / 10,
                 state: st.state === "in" ? "live" : p == null ? "upcoming" : "final", left: st.state === "in" ? st.left : null };
      }),
      // Bench and IR: shown with their points, never counted in the score or the odds.
      bench: (s.bench || []).map(r => {
        const st = g(r.team), p = pts(r), left = st.state === "in" ? st.left : p == null ? 1 : 0;
        return { id: r.id, slot: r.slot, name: r.name, team: r.team, opp: r.opp, kick: r.kick, status: r.status,
                 jersey: r.jersey, bank: p ?? 0, rem: Math.round(left * (r.mean || 0) * 10) / 10,
                 state: st.state === "in" ? "live" : p == null ? "upcoming" : "final", left: st.state === "in" ? st.left : null };
      }),
    });
    // The headline is the lineups that will play, not the lineups as set (model.js shown).
    views[v.id] = { id: v.id, win: shown(w, v.kickoff, (v.check || {}).win),
                    me: side(v.me, 0), opp: side(v.opp, v.me.rows.length) };
    for (const s of [v.me, v.opp]) {
      const now = new Set(live.lineups[s.team_id] || []), had = new Set(s.rows.map(r => r.id));
      if (now.size && (now.size !== had.size || [...now].some(id => !had.has(id)))) stale.push(s.team);
    }
  }
  const isLive = Object.values(live.games).some(x => x.state === "in");
  const frac = Object.fromEntries(Object.entries(live.games).filter(([, x]) => x.state === "in").map(([k, x]) => [k, x.left]));
  const games = snap.views.map(v => ({ id: v.id, hid: v.me.team_id, aid: v.opp.team_id, h: v.me.team, a: v.opp.team,
    hs: live.teams[v.me.team_id] ?? 0, as: live.teams[v.opp.team_id] ?? 0, p: views[v.id].win.p, mine: v.id === snap.mine }));
  const team_ids = Object.fromEntries(Object.entries(snap.teams).map(([id, t]) => [t.name, Number(id)]));
  return { ok: true, at: snap.at, source: snap.source, scoresAt: live.at, week: snap.week, live: isLive, frac, mine: snap.mine,
           team_id: snap.team_id ?? null, team: snap.teams[snap.team_id]?.name ?? null,
           views, games, team_ids, season: snap.season_sim, lineup_changed: stale };
}

// ---------- the short summary (widget) and the Live Activity ----------

const lastName = n => n.split(" ").slice(-1)[0];
function names(rows) {
  const n = rows.map(r => lastName(r.name));
  return n.length > 2 ? `${n.length} players` : n.join(" and ");
}

function summary(st) {
  const v = st.views[st.mine];
  if (!v) return { week: st.week, meName: st.team || "", oppName: "Bye", meScore: 0, oppScore: 0, p: 0,
                   line: "Bye week", live: false, final: true, updated: Math.floor(Date.now() / 1000) };
  const me = v.me, op = v.opp;
  const rm = me.rows.filter(r => r.rem > 0), ro = op.rows.filter(r => r.rem > 0);
  const final = !rm.length && !ro.length;
  const live = [...me.rows, ...op.rows].some(r => r.state === "live");
  const gap = Math.round((op.actual - me.actual) * 100) / 100;
  let line;
  if (final) line = me.actual >= op.actual ? `Won by ${(-gap).toFixed(2)}` : `Lost by ${gap.toFixed(2)}`;
  else if (rm.length && ro.length) line = `${names(rm)} vs ${names(ro)}`;
  else line = `${names(rm.length ? rm : ro)} still to play`;
  return { week: st.week, meName: me.team, oppName: op.team, meScore: me.actual, oppScore: op.actual,
           p: Math.round(v.win.p * 1000) / 1000, line, live, final, updated: Math.floor(Date.now() / 1000) };
}

const enc = new TextEncoder();
const sha256 = async (text) => [...new Uint8Array(await crypto.subtle.digest("SHA-256", enc.encode(text)))].map(b => b.toString(16).padStart(2, "0")).join("");
const b64url = buf => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
let apnsJwt = { token: "", iat: 0 };

async function apnsToken(env) {
  const now = Math.floor(Date.now() / 1000);
  if (apnsJwt.token && now - apnsJwt.iat < 40 * 60) return apnsJwt.token;   // Apple: refresh every 20-60 min
  const pem = env.APNS_KEY.replace(/-----[^-]+-----/g, "").replace(/\s+/g, "");
  const der = Uint8Array.from(atob(pem), c => c.charCodeAt(0));
  const key = await crypto.subtle.importKey("pkcs8", der, { name: "ECDSA", namedCurve: "P-256" }, false, ["sign"]);
  const head = b64url(enc.encode(JSON.stringify({ alg: "ES256", kid: env.APNS_KEY_ID })));
  const body = b64url(enc.encode(JSON.stringify({ iss: env.APNS_TEAM_ID, iat: now })));
  const sig = await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, key, enc.encode(`${head}.${body}`));
  apnsJwt = { token: `${head}.${body}.${b64url(sig)}`, iat: now };
  return apnsJwt.token;
}

async function laPush(env, dev, aps, priority) {
  const host = dev.env === "sandbox" ? "api.sandbox.push.apple.com" : "api.push.apple.com";
  const r = await fetch(`https://${host}/3/device/${dev.token}`, {
    method: "POST",
    headers: { authorization: `bearer ${await apnsToken(env)}`, "apns-topic": `${env.APNS_TOPIC}.push-type.liveactivity`,
               "apns-push-type": "liveactivity", "apns-priority": String(priority), "content-type": "application/json" },
    body: JSON.stringify({ aps: { timestamp: Math.floor(Date.now() / 1000), ...aps } }),
  });
  return { status: r.status, reason: r.ok ? "" : ((await r.json().catch(() => ({}))).reason || "") };
}

const LA_MAX_S = 7.5 * 3600;   // iOS ends an activity after 8 hours of updates

// Start the activity by push when one of our starters' games is on, update it
// on the history cadence, end it when nothing of ours is live or due today.
async function liveActivity(env, st, snap) {
  if (!env.APNS_KEY) return null;
  if (!st.views[st.mine]) return { bye: true };
  const la = (await env.SB.get("la", "json")) || {};
  const now = Math.floor(Date.now() / 1000);
  const rows = [...st.views[st.mine].me.rows, ...st.views[st.mine].opp.rows];
  const live = rows.some(r => r.state === "live");
  const kick = new Map(snap.views.flatMap(v => [...v.me.rows, ...v.opp.rows]).map(r => [r.id, r.kickoff]));
  const dueSoon = rows.some(r => r.state === "upcoming" && kick.get(r.id) && Date.parse(kick.get(r.id)) - Date.now() < 4 * 3600e3);
  const s = summary(st), v = st.views[st.mine];
  const state = { meScore: s.meScore, oppScore: s.oppScore, p: s.p, line: s.line, live: s.live, final: s.final, updated: s.updated };
  let out = { live, dueSoon }, dirty = false;
  if (la.update && now - (la.update.at || 0) > LA_MAX_S) { delete la.update; dirty = true; }
  if (live && !la.update && la.start && (!la.startedAt || now - la.startedAt > LA_MAX_S)) {
    out.start = await laPush(env, la.start, { event: "start", "content-state": state, "attributes-type": "ScorebugAttributes",
      attributes: { week: st.week, meName: v.me.team, oppName: v.opp.team },
      alert: { title: `Week ${st.week} is live`, body: `${Scorebug(s.p)} to win · ${s.line}` } }, 10);
    la.startedAt = now; dirty = true;
  } else if (la.update) {
    if (live || dueSoon) {
      out.update = await laPush(env, la.update, { event: "update", "content-state": state, "stale-date": now + 600 }, 5);
    } else {
      out.end = await laPush(env, la.update, { event: "end", "content-state": state, "dismissal-date": now + 3 * 3600 }, 10);
      delete la.update; dirty = true;
    }
    if ((out.update || {}).status === 410 || (out.update || {}).status === 400) { delete la.update; dirty = true; }
  }
  if (dirty) await env.SB.put("la", JSON.stringify(la));
  return out;
}
const Scorebug = p => `${Math.round(p * 100)}%`;

// ---------- ESPN Fantasy Chat (league chat and DMs) ----------
// The same endpoints as espncli/chat.py (read) and espncli/tx.py chat_send /
// chat_open (write). A send is always Alex's own tap in the app; it is
// verified like espn-tx: read the thread back, each chunk exactly once.
// People show as their team name, or initials for a member with no team,
// never a real name (espncli.client.initials).

const WRITES = "https://lm-api-writes.fantasy.espn.com/apis/v3/games/ffl";
const CHAT_VIEW = "kona_league_communication";
const CHAT_TYPES = new Set(["CHAT", "CHAT_DIRECT_MESSAGE", "CHAT_ALL_MEMBERS"]);
const MAX_CONTENT = 240;
let chatMemo = { at: 0, val: null }, teamMemo = { at: 0, val: null };

function espnAuth(env) {
  const c = JSON.parse(env.ESPN_CREDENTIALS);
  return { c, cookie: `espn_s2=${c.espn_s2}; SWID=${c.SWID || c.swid}` };
}

function splitMessage(text, limit = MAX_CONTENT) {
  text = text.trim();
  const out = [];
  while (text.length > limit) {
    const w = text.slice(0, limit);
    let cut = -1;
    for (const seam of ["\n\n", ". ", "! ", "? ", "\n", " "]) {
      const i = w.lastIndexOf(seam);
      if (i > Math.floor(limit / 3)) { cut = i + (seam === " " ? 1 : seam.length); break; }
    }
    if (cut <= 0) cut = limit;
    out.push(text.slice(0, cut).trim());
    text = text.slice(cut).trim();
  }
  if (text) out.push(text);
  return out;
}

async function leagueTeams(env, snap) {
  if (teamMemo.val && Date.now() - teamMemo.at < 10 * 60e3) return teamMemo.val;
  const { c, cookie } = espnAuth(env);
  const r = await fetch(`${READS}/seasons/${snap.season}/segments/0/leagues/${c.league_id}?view=mTeam`, { headers: { cookie, "user-agent": UA } });
  if (!r.ok) throw new Error(`ESPN teams ${r.status}`);
  const d = await r.json();
  const members = Object.fromEntries((d.members || []).map(m => [m.id, m]));
  const ini = m => { if (!m) return "?"; const s = [m.firstName, m.lastName].filter(Boolean).map(x => x[0].toUpperCase() + ".").join(""); return s || ((m.displayName || "?")[0].toUpperCase() + "."); };
  const bySwid = {}, teams = [];
  for (const t of d.teams || []) {
    const owner = t.primaryOwner || (t.owners || [])[0];
    const name = (t.name || t.abbrev || "").trim();
    if (owner) bySwid[owner] = { name, team_id: t.id };
    teams.push({ id: t.id, name, owner, mine: t.id === Number(c.team_id) });
  }
  for (const [id, m] of Object.entries(members)) if (!bySwid[id]) bySwid[id] = { name: ini(m), team_id: null };
  teamMemo = { at: Date.now(), val: { bySwid, teams, me: String(c.SWID || c.swid) } };
  return teamMemo.val;
}

async function rawTopics(env, snap) {
  const { c, cookie } = espnAuth(env);
  const r = await fetch(`${READS}/seasons/${snap.season}/segments/0/leagues/${c.league_id}/communication/topics?view=${CHAT_VIEW}`,
    { headers: { cookie, "user-agent": UA, accept: "application/json" } });
  if (!r.ok) throw new Error(`ESPN chat ${r.status}`);
  return r.json();
}

async function chatThreads(env, snap, fresh = false) {
  if (!fresh && chatMemo.val && Date.now() - chatMemo.at < LIVE_TTL_MS) return chatMemo.val;
  const [raw, T] = await Promise.all([rawTopics(env, snap), leagueTeams(env, snap)]);
  // A member is a SWID in braces. ESPN's own posts (the weekly recap) carry
  // the author "LM" or none, so they show as ESPN.
  const who = s => T.bySwid[s] || { name: s && s.startsWith("{") ? "?" : "ESPN", team_id: null };
  const threads = [];
  for (const t of Array.isArray(raw) ? raw : []) {
    if (!CHAT_TYPES.has(t.type || "")) continue;
    const messages = (t.messages || []).filter(m => m.content != null).sort((a, b) => (a.date || 0) - (b.date || 0))
      .map(m => ({ id: m.id, date: m.date, mine: m.author === T.me, who: m.author === T.me ? "You" : who(m.author).name,
                   team_id: who(m.author).team_id, content: m.content }));
    const others = (t.viewableBy || []).filter(s => s !== T.me);
    const dm = t.type === "CHAT_DIRECT_MESSAGE";
    threads.push({ id: t.id, type: t.type, dm, title: dm ? others.map(s => who(s).name).join(", ") || "Direct message" : t.type === "CHAT_ALL_MEMBERS" ? "All members" : "League chat",
                   team_id: dm && others.length === 1 ? who(others[0]).team_id : null,
                   messages: messages.slice(-200), last: messages.length ? messages[messages.length - 1].date : 0 });
  }
  threads.sort((a, b) => (b.last || 0) - (a.last || 0));
  const val = { threads, teams: T.teams.filter(t => !t.mine).map(t => ({ id: t.id, name: t.name })), at: new Date().toISOString() };
  chatMemo = { at: Date.now(), val };
  return val;
}

async function espnPost(env, snap, path, body) {
  const { c, cookie } = espnAuth(env);
  const r = await fetch(`${WRITES}/seasons/${snap.season}/segments/0/leagues/${c.league_id}${path}`, {
    method: "POST", body: JSON.stringify(body),
    headers: { cookie, "user-agent": UA, accept: "application/json", "content-type": "application/json",
               origin: "https://fantasy.espn.com", referer: "https://fantasy.espn.com/",
               "x-fantasy-source": "kona", "x-fantasy-platform": "kona-PROD" } });
  const text = await r.text();
  if (!r.ok) throw new Error(`ESPN ${r.status}: ${text.slice(0, 300)}`);
  return text ? JSON.parse(text) : {};
}

async function chatSend(env, snap, topic, text) {
  const chunks = splitMessage(String(text || ""));
  if (!chunks.length) throw new Error("nothing to send");
  const { c } = espnAuth(env);
  const sent = [], failed = [];
  for (const chunk of chunks) {
    try { await espnPost(env, snap, `/communication/topics/${topic}/messages`, { author: String(c.SWID || c.swid), content: chunk, topicId: topic, messageTypeId: 0 }); sent.push(chunk); }
    catch (e) { failed.push({ chunk, error: String(e.message || e) }); break; }   // stop rather than scatter the rest
  }
  const back = (await chatThreads(env, snap, true)).threads.find(t => t.id === topic);
  const posted = back ? back.messages.map(m => m.content) : [];
  const missing = sent.filter(ch => posted.filter(p => p === ch).length !== 1);
  return { chunks: chunks.length, sent: sent.length, failed, verified: !failed.length && !missing.length, missing_or_duplicated: missing };
}

async function chatOpen(env, snap, teamId) {
  const T = await leagueTeams(env, snap);
  const target = T.teams.find(t => t.id === Number(teamId));
  if (!target || !target.owner) throw new Error("no such team");
  const want = [T.me, target.owner].sort().join("|");
  const find = async () => (await rawTopics(env, snap)).find(t => t.type === "CHAT_DIRECT_MESSAGE" && [...(t.viewableBy || [])].sort().join("|") === want);
  const have = await find();
  if (have) return { topic: have.id, created: false };
  const mine = T.teams.find(t => t.mine);
  try {
    const r = await espnPost(env, snap, "/communication/topics", { type: "CHAT_DIRECT_MESSAGE", viewableBy: [T.me, target.owner], subject: (mine && mine.name) || "Direct message" });
    chatMemo.at = 0;
    return { topic: r.id, created: true };
  } catch (e) {
    if (!String(e.message).includes("TOPIC_IDENTICAL_MEMBERS")) throw e;   // ESPN dedupes DM threads by membership
    const again = await find();
    if (again) return { topic: again.id, created: false };
    throw e;
  }
}

// ---------- chat alerts ----------
// Each minute: any chat message from someone else newer than chat:last goes
// to the phone as one alert (one digest when several arrived together). The
// first run only sets the mark, so old messages never alert. KV is written
// only when a message arrived. Tapping the alert opens the thread.

async function alertPush(env, dev, alert, extra) {
  const host = dev.env === "sandbox" ? "api.sandbox.push.apple.com" : "api.push.apple.com";
  const r = await fetch(`https://${host}/3/device/${dev.token}`, {
    method: "POST",
    headers: { authorization: `bearer ${await apnsToken(env)}`, "apns-topic": env.APNS_TOPIC, "apns-push-type": "alert",
               "apns-priority": "10", "content-type": "application/json" },
    body: JSON.stringify({ aps: { alert, sound: "default", "thread-id": extra.topic || "scorebug-chat" }, ...extra }),
  });
  return { status: r.status, reason: r.ok ? "" : ((await r.json().catch(() => ({}))).reason || "") };
}

async function chatNotify(env, snap) {
  if (!env.APNS_KEY) return null;
  const la = (await env.SB.get("la", "json")) || {};
  const d = await chatThreads(env, snap, true);
  const theirs = d.threads.flatMap(t => t.messages.filter(m => !m.mine).map(m => ({ ...m, topic: t.id, title: t.title, dm: t.dm })))
    .sort((a, b) => a.date - b.date);
  const newest = theirs.length ? theirs[theirs.length - 1].date : 0;
  const last = Number(await env.SB.get("chat:last")) || 0;
  if (!last) { if (newest) await env.SB.put("chat:last", String(newest)); return { init: newest }; }
  const fresh = theirs.filter(m => m.date > last);
  if (!fresh.length) return { fresh: 0 };
  await env.SB.put("chat:last", String(newest));
  if (!la.device) return { fresh: fresh.length, pushed: false };
  const where = m => m.dm ? m.who : `${m.who} in ${m.title}`;
  const clip = (t, n) => t.length > n ? t.slice(0, n - 1) + "…" : t;
  const alert = fresh.length === 1
    ? { title: where(fresh[0]), body: clip(fresh[0].content, 300) }
    : { title: `${fresh.length} new messages`, body: clip(fresh.slice(-4).map(m => `${where(m)}: ${m.content}`).join("\n"), 300) };
  const latest = fresh[fresh.length - 1];
  const out = await alertPush(env, la.device, alert, { topic: latest.topic });
  if (out.status === 410 || out.reason === "BadDeviceToken") { delete la.device; await env.SB.put("la", JSON.stringify(la)); }
  return { fresh: fresh.length, push: out };
}

// ---------- the Wire tab: every team's moves, claims and trades ----------
// The activity feed, the last two weeks of mTransactions2 and the pending rows
// are read live (60 s memo) and normalized by wire.js, the twin of
// espncli/league_log.py (test_wire.py holds them equal). Older weeks' claims,
// votes and offers, the player names and the analysis (needs, the wire's odds,
// the opponent, the brief) come from the Mac's rival-scan build, posted to
// /ingest/wire at most every WIRE_GAP_S and only when it changed.

const WIRE_TTL_MS = 60e3;
const WIRE_GAP_S = 15 * 60;
const POS = { 1: "QB", 2: "RB", 3: "WR", 4: "TE", 5: "K", 16: "D/ST" };
const HAND = new Set(["lineup", "lineup_plan", "offer", "vote", "offer_declined"]);
let wireMemo = { at: 0, val: null };
const cardMemo = {};

async function espnGet(env, snap, query, filt) {
  const { c, cookie } = espnAuth(env);
  const r = await fetch(`${READS}/seasons/${snap.season}/segments/0/leagues/${c.league_id}${query}`,
    { headers: { cookie, "user-agent": UA, accept: "application/json", ...(filt ? { "x-fantasy-filter": JSON.stringify(filt) } : {}) } });
  if (!r.ok) throw new Error(`ESPN ${query.split("?")[0] || "league"} ${r.status}`);
  return r.json();
}

// A player the last analysis did not name (a move since the Mac's build).
async function cardNames(env, snap, ids) {
  const miss = ids.filter(i => !(i in cardMemo)).slice(0, 100);
  for (let i = 0; i < miss.length; i += 50) {
    const d = await espnGet(env, snap, "?view=kona_playercard", { players: { filterIds: { value: miss.slice(i, i + 50) } } }).catch(() => ({}));
    for (const e of d.players || []) cardMemo[e.id] = { name: (e.player || {}).fullName || `player ${e.id}`, pos: POS[(e.player || {}).defaultPositionId] || "", nfl: "" };
  }
  return Object.fromEntries(ids.filter(i => i in cardMemo).map(i => [String(i), cardMemo[i]]));
}

async function wireData(env, snap, withLineups) {
  if (!wireMemo.val || Date.now() - wireMemo.at > WIRE_TTL_MS) {
    const wk = snap.week;
    const [feed, t1, t0, pend, mt, an] = await Promise.all([
      espnGet(env, snap, "/communication/?view=kona_league_communication", feedFilter(1000, 0)),
      espnGet(env, snap, `?view=mTransactions2&scoringPeriodId=${wk}`),
      wk > 1 ? espnGet(env, snap, `?view=mTransactions2&scoringPeriodId=${wk - 1}`) : Promise.resolve({}),
      espnGet(env, snap, "?view=mPendingTransactions"),
      espnGet(env, snap, "?view=mTeam"),
      env.SB.get("wire", "json"),
    ]);
    const me = Number(espnAuth(env).c.team_id), a = an || {};
    const teams = (mt.teams || []).map(t => {
      const r = (t.record || {}).overall || {};
      return { id: t.id, name: (t.name || t.abbrev || "").trim(), abbrev: t.abbrev || "", priority: t.waiverRank ?? null,
               record: `${r.wins || 0}-${r.losses || 0}${r.ties ? `-${r.ties}` : ""}`, pf: r.pointsFor || 0, mine: t.id === me };
    });
    const log = normalize({ topics: feed.topics || [], transactions: [...(t1.transactions || []), ...(t0.transactions || [])],
                            pending: pend.pendingTransactions || [] }, teams.map(t => t.id), me, a.week_starts || []);
    const have = new Set(log.events.map(e => e.id));
    for (const e of a.tx_events || []) if (!have.has(e.id)) log.events.push(e);
    log.events.sort((x, y) => (y.at || 0) - (x.at || 0) || (x.id < y.id ? -1 : x.id > y.id ? 1 : 0));
    // Last seen: something done by hand. A processed waiver row carries the run's time.
    const hand = e => !e.auto && (HAND.has(e.kind) || ((e.kind === "add" || e.kind === "drop") && e.how !== "waiver" && e.how !== "trade"));
    for (const t of teams) t.last_seen = (log.events.find(e => e.team_id === t.id && hand(e)) || {}).at ?? null;
    const names = { ...(a.names || {}) };
    const ids = [...new Set([...log.events.flatMap(e => [e.player_id, e.drop_id, ...(e.items || []).map(i => i.player_id)]),
                             ...log.pending.flatMap(p => p.items.map(i => i.player_id))])]
      .filter(i => Number.isInteger(i) && !(String(i) in names));
    if (ids.length) Object.assign(names, await cardNames(env, snap, ids));
    const { names: _n, tx_events: _t, events: _e, ...analysis } = a;
    wireMemo = { at: Date.now(), val: { ok: true, at: new Date().toISOString(), week: wk, me, teams, events: log.events,
                                        pending: log.pending, names, analysis: an ? analysis : null } };
  }
  const v = wireMemo.val;
  return withLineups ? v : { ...v, events: v.events.filter(e => e.kind !== "lineup") };
}

// Each 5 minutes: a trade that two other teams accepted is visible while it
// waits out the league's veto review. A new one goes to the phone once; the tap
// opens the Wire tab. KV is written only when a new trade appears.
async function tradeNotify(env, snap) {
  if (!env.APNS_KEY || new Date().getUTCMinutes() % 5) return null;
  const d = await wireData(env, snap, false);
  const review = d.pending.filter(p => p.direction === "league");
  if (!review.length) return { review: 0 };
  const seen = (await env.SB.get("wire:alerted", "json")) || [];
  const fresh = review.filter(p => !seen.includes(p.id));
  if (!fresh.length) return { review: review.length, fresh: 0 };
  await env.SB.put("wire:alerted", JSON.stringify([...seen, ...fresh.map(p => p.id)].slice(-50)));
  const la = (await env.SB.get("la", "json")) || {};
  if (!la.device) return { fresh: fresh.length, pushed: false };
  const ab = Object.fromEntries(d.teams.map(t => [t.id, t.abbrev || t.name]));
  const nm = id => (d.names[String(id)] || {}).name || `player ${id}`;
  const when = ms => ms ? new Date(ms).toLocaleString("en-US", { timeZone: "America/Chicago", weekday: "short", hour: "numeric", minute: "2-digit" }) : "?";
  const line = p => p.items.filter(i => i.type === "TRADE").map(i => `${ab[i.from] || "?"} sends ${nm(i.player_id)} to ${ab[i.to] || "?"}`).join("; ");
  const body = fresh.map(p => `${line(p)}. Veto review ends ${when(p.process_at)}.`).join("\n");
  const out = await alertPush(env, la.device, { title: fresh.length === 1 ? "Trade in review" : `${fresh.length} trades in review`,
                                                body: body.length > 300 ? body.slice(0, 299) + "…" : body }, { topic: "wire" });
  if (out.status === 410 || out.reason === "BadDeviceToken") { delete la.device; await env.SB.put("la", JSON.stringify(la)); }
  return { fresh: fresh.length, push: out };
}

// ---------- the standings: ESPN's records and the live season odds ----------

let recMemo = { at: 0, key: "", val: null };
async function records(env, snap) {
  const key = `${snap.season}:${snap.week}`;
  if (recMemo.key === key && Date.now() - recMemo.at < 5 * 60e3) return recMemo.val;
  const d = await espnGet(env, snap, "?view=mTeam");
  // Owner names come from ESPN's member records at request time; the repo
  // holds none (it is public).
  const members = Object.fromEntries((d.members || []).map(m => [m.id, [m.firstName, m.lastName].filter(Boolean).join(" ").trim()
    .replace(/\b[a-z]/g, c => c.toUpperCase())]));   // a member typed in lowercase
  const val = (d.teams || []).map(t => {
    const r = (t.record || {}).overall || {};
    return { id: t.id, name: (t.name || t.abbrev || "").trim(), owner: members[t.primaryOwner || (t.owners || [])[0]] || null, w: r.wins || 0, l: r.losses || 0, t: r.ties || 0,
             pf: Math.round((r.pointsFor || 0) * 100) / 100, pa: Math.round((r.pointsAgainst || 0) * 100) / 100, seed: t.playoffSeed || null };
  });
  recMemo = { at: Date.now(), key, val };
  return val;
}

// One row per team: ESPN's W-L, PF and seed, this week's live win chance, and
// the season odds mixed from the Mac's outcome table at the live chances
// (season.js). A table from another week falls back to its own pregame run.
// The live table: ESPN's record and PF with this week's games counted as if
// they ended now. A lead is a W, a tie on points a tie, and a game neither
// team has scored in yet is not counted. A matchup ESPN has closed is
// already in its record, so it adds nothing.
function liveRecord(r, g, decided) {
  if (!g || decided[r.id]) return { lw: r.w, ll: r.l, lt: r.t, lpf: r.pf, res: null, wk: null, wk_opp: null };
  const started = g.pts > 0 || g.opp > 0;
  const res = !started ? null : g.pts > g.opp ? "W" : g.pts < g.opp ? "L" : "T";
  return { lw: r.w + (res === "W"), ll: r.l + (res === "L"), lt: r.t + (res === "T"),
           lpf: Math.round((r.pf + g.pts) * 100) / 100, res, wk: g.pts, wk_opp: g.opp };
}

function standings(st, snap, recs, decided = {}) {
  const table = snap.season_table;
  const live = {};
  const wk = {};
  for (const g of st.games) {
    live[g.hid] = g.p; live[g.aid] = 1 - g.p;
    wk[g.hid] = { pts: g.hs, opp: g.as }; wk[g.aid] = { pts: g.as, opp: g.hs };
  }
  let odds = null, current = false;
  if (table) {
    current = table.week === st.week;
    const pHome = table.games.map(([h, a]) => {
      if (!current) return null;
      const g = st.games.find(x => (x.hid === h && x.aid === a) || (x.hid === a && x.aid === h));
      return g ? (g.hid === h ? g.p : 1 - g.p) : null;
    });
    odds = seasonOdds(table, pHome);
  }
  const byId = Object.fromEntries((odds?.teams || []).map(t => [t.id, t]));
  const rows = recs.map(r => {
    const o = byId[r.id];
    return { ...r, ...liveRecord(r, wk[r.id], decided), mine: r.id === (st.team_id ?? st.views[st.mine]?.me.team_id), week_p: live[r.id] ?? null,
             ...(o ? { bye: o.bye, playoffs: o.playoffs, title: o.title, seed1: o.seed1, base: o.base, clinch: o.clinch, out: o.out } : {}) };
  });
  const pct = r => (r.w + r.t / 2) / Math.max(r.w + r.l + r.t, 1);
  rows.sort((a, b) => (a.seed && b.seed) ? a.seed - b.seed : pct(b) - pct(a) || b.pf - a.pf);
  // Rank on the live record by the league's own order: win share, then Points For.
  const lpct = r => (r.lw + r.lt / 2) / Math.max(r.lw + r.ll + r.lt, 1);
  [...rows].sort((a, b) => lpct(b) - lpct(a) || b.lpf - a.lpf).forEach((r, i) => { r.live_rank = i + 1; r.lpct = Math.round(lpct(r) * 1000) / 1000; });
  return { week: st.week, table_week: table?.week ?? null, current, built: table?.at ?? null,
           weeks_played: table?.weeks_played ?? null,
           seasons: table ? table.sims * table.cells.length : null, pre_at: table?.pre_at ?? null, rows };
}

async function getSnap(env) {
  const s = await env.SB.get("snap", "json");
  if (!s) throw new Error("no snapshot yet: run fantasy/scorebug/snapshot.py --post");
  return s;
}

async function history(env, snap) {
  const h = (await env.SB.get(`hist:${snap.season}:${snap.week}`, "json")) || [];
  return h.map(e => ({ t: e.t, p: e.all[snap.mine]?.p, me: e.all[snap.mine]?.me, opp: e.all[snap.mine]?.opp, all: e.all }));
}

async function record(env) {
  const snap = await getSnap(env);
  const live = await espnLive(env, snap);
  const st = compute(snap, live);
  const now = Math.floor(Date.now() / 1000);
  const out = { live: st.live };
  const key = `hist:${snap.season}:${snap.week}`;
  const { value: hv, metadata: hm } = await env.SB.getWithMetadata(key, "json");
  const due = now - (hm?.last || 0) >= HISTORY_GAP_S - 5;
  if (due) out.la = await liveActivity(env, st, snap).catch(e => ({ error: String(e) }));
  out.chat = await chatNotify(env, snap).catch(e => ({ error: String(e) }));
  out.trade = await tradeNotify(env, snap).catch(e => ({ error: String(e) }));
  if (st.live) {
    if (due) {
      const h = hv || [];
      h.push({ t: new Date().toISOString(), all: Object.fromEntries(Object.values(st.views).map(v =>
        [v.id, { p: Math.round(v.win.p * 1000) / 1000, me: v.me.actual, opp: v.opp.actual }])) });
      await env.SB.put(key, JSON.stringify(h), { metadata: { last: now } });
      out.history = h.length;
    }
  }
  // Ask for a fresh snapshot when starters are still to lock soon, or a lineup changed.
  const age = now - Math.floor(Date.parse(snap.at) / 1000);
  const soon = snap.views.some(v => [...v.me.rows, ...v.opp.rows].some(r => r.kickoff && Date.parse(r.kickoff) > Date.now() && Date.parse(r.kickoff) - Date.now() < 30 * 3600e3));
  const want = st.lineup_changed.length ? 0 : soon ? STALE_PREGAME_S : STALE_IDLE_S;
  if (age > want && env.GH_TOKEN) {
    const lastD = Number(await env.SB.get("dispatch:last")) || 0;
    if (now - lastD > DISPATCH_GAP_S) {
      const r = await fetch(`https://api.github.com/repos/${env.GH_REPO}/actions/workflows/${env.GH_WORKFLOW}/dispatches`, {
        method: "POST", headers: { Authorization: `Bearer ${env.GH_TOKEN}`, Accept: "application/vnd.github+json", "User-Agent": "scorebug", "content-type": "application/json" },
        body: JSON.stringify({ ref: "main" }) });
      if (r.status === 204) await env.SB.put("dispatch:last", String(now));
      out.dispatch = r.status;
    }
  }
  return out;
}

function authed(req, env) {
  const cookie = req.headers.get("cookie") || "";
  return req.headers.get("authorization") === `Bearer ${env.VIEW_KEY}` || cookie.split(/;\s*/).includes(`sbk=${env.VIEW_KEY}`);
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    const path = url.pathname.replace(/\/+$/, "") || "/";
    if (path === "/ingest" && req.method === "POST") {
      if (req.headers.get("authorization") !== `Bearer ${env.INGEST_TOKEN}`) return json({ error: "unauthorized" }, 401);
      const snap = await req.json();
      // The signature and write time ride on the value as KV metadata: one write per snapshot, not three.
      const { value: prev, metadata: meta } = await env.SB.getWithMetadata("snap", "json");
      const prevSig = meta?.sig, now = Math.floor(Date.now() / 1000), last = meta?.last || 0;
      // The season odds are a Mac file; a cloud snapshot keeps the last ones.
      if (!snap.season_sim && prev?.season_sim) snap.season_sim = prev.season_sim;
      if (!snap.season_table && prev?.season_table) snap.season_table = prev.season_table;
      const lineupMoved = !prev || JSON.stringify(prev.views.map(v => [v.me.rows.map(r => r.id), v.opp.rows.map(r => r.id)])) !==
                          JSON.stringify(snap.views.map(v => [v.me.rows.map(r => r.id), v.opp.rows.map(r => r.id)]));
      const body = JSON.stringify(snap), sig = await sha256(JSON.stringify({ ...snap, at: null, source: null }));
      if (prevSig === sig) return json({ ok: true, stored: false, reason: "unchanged" });
      if (!lineupMoved && prev && prev.week === snap.week && now - last < INGEST_GAP_S) return json({ ok: true, stored: false, reason: "too soon" });
      await env.SB.put("snap", body, { metadata: { sig, last: now } });
      return json({ ok: true, stored: true });
    }
    if (path === "/ingest/wire" && req.method === "POST") {
      if (req.headers.get("authorization") !== `Bearer ${env.INGEST_TOKEN}`) return json({ error: "unauthorized" }, 401);
      const body = await req.text();
      const a = JSON.parse(body);
      const sig = await sha256(JSON.stringify({ ...a, at: null }));
      const { metadata: meta } = await env.SB.getWithMetadata("wire");
      if (meta?.sig === sig) return json({ ok: true, stored: false, reason: "unchanged" });
      const now = Math.floor(Date.now() / 1000);
      if (now - (meta?.last || 0) < WIRE_GAP_S) return json({ ok: true, stored: false, reason: "too soon" });
      await env.SB.put("wire", body, { metadata: { sig, last: now } });
      wireMemo.at = 0;
      return json({ ok: true, stored: true });
    }
    const icon = { "/favicon.ico": FAVICON, "/favicon.png": FAVICON, "/icon-192.png": ICON192, "/apple-touch-icon.png": TOUCH }[path];
    if (icon) return new Response(icon, { headers: { "content-type": "image/png", "cache-control": "public, max-age=604800" } });
    if (path === "/manifest.webmanifest") return json({ name: "Scorebug", short_name: "Scorebug", start_url: "/", display: "standalone",
      background_color: "#0E1013", theme_color: "#0E1013", icons: [{ src: "/icon-192.png", sizes: "192x192", type: "image/png" }, { src: "/apple-touch-icon.png", sizes: "180x180", type: "image/png" }] },
      200, { "cache-control": "public, max-age=86400" });
    if (path === "/status") {
      const s = await env.SB.get("snap", "json");
      return json({ ok: !!s, snapshot_at: s?.at, source: s?.source, week: s?.week });
    }
    if (url.searchParams.get("k") === env.VIEW_KEY) {
      url.searchParams.delete("k");
      return new Response(null, { status: 302, headers: { location: url.pathname + (url.search || ""),
        "set-cookie": `sbk=${env.VIEW_KEY}; Path=/; Max-Age=31536000; HttpOnly; Secure; SameSite=Lax` } });
    }
    if (!authed(req, env)) return new Response("Scorebug: open the link with your key once.", { status: 401 });

    try {
      if (path === "/") return new Response(PAGE, { headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" } });
      if (path === "/api/live") return json({});
      if (path === "/api/chat") return json(await chatThreads(env, await getSnap(env)));
      if (path === "/api/wire") return json(await wireData(env, await getSnap(env), url.searchParams.get("lineups") === "1"));
      if (path === "/api/chat/send" && req.method === "POST") {
        const b = await req.json();
        if (!/^[\w-]{6,80}$/.test(b.topic || "")) return json({ error: "bad topic" }, 400);
        return json(await chatSend(env, await getSnap(env), b.topic, b.text));
      }
      if (path === "/api/chat/open" && req.method === "POST") {
        const b = await req.json();
        return json(await chatOpen(env, await getSnap(env), b.team_id));
      }
      if (path === "/api/summary") {
        const snap = await getSnap(env);
        return json(summary(compute(snap, await espnLive(env, snap))));
      }
      if (path === "/la/register" && req.method === "POST") {
        const b = await req.json();
        if (!/^[0-9a-f]{32,200}$/.test(b.token || "") || !["start", "update", "device"].includes(b.kind)) return json({ error: "bad token" }, 400);
        const la = (await env.SB.get("la", "json")) || {};
        const dev = { token: b.token, env: b.env === "sandbox" ? "sandbox" : "production", at: Math.floor(Date.now() / 1000), activity: b.activity || null };
        if (JSON.stringify((la[b.kind] || {}).token) === JSON.stringify(dev.token)) return json({ ok: true, stored: false });
        la[b.kind] = dev;
        await env.SB.put("la", JSON.stringify(la));
        return json({ ok: true, stored: true });
      }
      if (path === "/api/state") {
        const snap = await getSnap(env);
        const lv = await espnLive(env, snap);
        const st = compute(snap, lv);
        st.history = await history(env, snap);
        try {
          const recs = await records(env, snap);
          st.owners = Object.fromEntries(recs.filter(r => r.owner).map(r => [r.id, r.owner]));   // every tab shows the owner beside the team
          st.standings = standings(st, snap, recs, lv.decided);
        } catch (e) { st.standings = { error: String(e.message || e) }; }
        return json(st);
      }
      if (path === "/api/record" && req.method === "POST") return json(await record(env));
      const m = path.match(/^\/logo\/(\d+)$/);
      if (m) {
        const snap = await getSnap(env);
        const src = (snap.teams[m[1]] || {}).logo;
        if (!src) return new Response("no logo", { status: 404 });
        const creds = JSON.parse(env.ESPN_CREDENTIALS);
        const r = await fetch(src, { headers: { "user-agent": UA, ...(src.includes("fantasy.espn.com") ? { cookie: `espn_s2=${creds.espn_s2}; SWID=${creds.swid || creds.SWID}` } : {}) } });
        if (!r.ok) return new Response("logo fetch failed", { status: 502 });
        let ct = r.headers.get("content-type") || "image/png";
        if (ct === "image/jpg") ct = "image/jpeg";
        return new Response(r.body, { headers: { "content-type": ct, "cache-control": "private, max-age=86400" } });
      }
      return new Response("not found", { status: 404 });
    } catch (e) {
      return json({ ok: false, error: String(e.message || e) }, 500);
    }
  },

  async scheduled(_event, env, ctx) {
    ctx.waitUntil(record(env).catch(() => null));
  },
};
