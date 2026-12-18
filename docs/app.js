"use strict";

// Sustained single-target DPS (and share of time resting) for a freshly dinged 60
// in quest greens + a few dungeon blues, no world buffs or consumables. Estimates — editable.
const PRESETS = {
  custom:  { label: "Custom", dps: null, down: null },
  hunter:  { label: "Hunter (Marksmanship, incl. pet)", dps: 200, down: 12 },
  mage:    { label: "Mage (Frost)", dps: 190, down: 30 },
  rogue:   { label: "Rogue (Combat)", dps: 170, down: 22 },
  warlock: { label: "Warlock (Affliction, incl. pet)", dps: 170, down: 15 },
  priest:  { label: "Priest (Shadow)", dps: 160, down: 25 },
  shaman:  { label: "Shaman (Enhancement)", dps: 150, down: 20 },
  warrior: { label: "Warrior (Arms/Fury)", dps: 140, down: 32 },
  druid:   { label: "Druid (Feral cat)", dps: 140, down: 18 },
  paladin: { label: "Paladin (Retribution)", dps: 120, down: 12 },
};

const DEFAULTS = {
  preset: "hunter", dps: 200, downtime: 12, eliteMult: 2, respawn: 300, useDbRespawn: false,
  runSpeed: 7, lootTime: 4, runsPerHour: 5, minListed: 10, priceMode: "best", region: "us", house: "", ahStat: "1", ahCut: 5,
  worldDrops: true, epics: true, skinning: false, guards: false, verified: false,
  q: "", lmin: 50, lmax: 63, faction: "", zone: "", ctype: "", water: "", minCamp: 3,
  loc: ["world"], rank: ["0"],
  sortKey: "gph", sortAsc: false, view: "mobs", allDrops: false,
};
const STORE = "fgs-settings-v4";
const PAGE = 150;
const FV = '<span class="fv" title="Recorded in WoW Forever">●</span>';
const WV = `<span class="fv" title="From Wowhead's WoW Forever loot table, used with permission">●</span>`;

let S = loadSettings();
let DB = null, ITEMS = {}, POOLS = {}, BAGS = {}, PRICES = {}, SELL = {};
let rows = [], shown = PAGE, openId = null;

const $ = (id) => document.getElementById(id);

// ------------------------------------------------------------------ settings
function loadSettings() {
  try { return Object.assign({}, DEFAULTS, JSON.parse(localStorage.getItem(STORE) || "{}")); }
  catch { return Object.assign({}, DEFAULTS); }
}
function saveSettings() { localStorage.setItem(STORE, JSON.stringify(S)); }

const NUM = ["dps", "downtime", "eliteMult", "respawn", "runSpeed", "lootTime", "runsPerHour", "minListed", "ahCut", "lmin", "lmax", "minCamp"];
const BOOL = ["useDbRespawn", "worldDrops", "epics", "skinning", "guards", "verified"];
const STR = ["preset", "priceMode", "region", "house", "ahStat", "q", "faction", "zone", "ctype", "water"];
const WET = 0.5; // a mob or spot counts as under water when this share of its spawns is
const waterOk = (share) => !S.water || (S.water === "wet") === (share >= WET);

function bindControls() {
  const sel = $("preset");
  for (const [k, p] of Object.entries(PRESETS)) sel.add(new Option(p.dps ? `${p.label} — ${p.dps} DPS` : p.label, k));
  for (const k of NUM) { $(k).value = S[k]; $(k).addEventListener("input", () => { S[k] = parseFloat($(k).value) || 0; if (k === "dps" || k === "downtime") { S.preset = "custom"; $("preset").value = "custom"; } changed(); }); }
  for (const k of BOOL) { $(k).checked = S[k]; $(k).addEventListener("change", () => { S[k] = $(k).checked; changed(); }); }
  for (const k of STR) {
    const el = $(k);
    el.value = S[k];
    el.addEventListener(el.tagName === "INPUT" ? "input" : "change", () => {
      S[k] = el.value;
      if (k === "preset" && PRESETS[S.preset].dps) {
        S.dps = PRESETS[S.preset].dps; S.downtime = PRESETS[S.preset].down;
        $("dps").value = S.dps; $("downtime").value = S.downtime;
      }
      if (k === "region") { S.house = ""; loadPrices().then(changed); return; }
      changed();
    });
  }
  for (const name of ["loc", "rank"]) {
    document.querySelectorAll(`input[name=${name}]`).forEach((cb) => {
      cb.checked = S[name].includes(cb.value);
      cb.addEventListener("change", () => {
        S[name] = [...document.querySelectorAll(`input[name=${name}]:checked`)].map((c) => c.value);
        changed();
      });
    });
  }
  document.querySelectorAll("#tbl thead th").forEach((th) => {
    th.tabIndex = 0;
    const go = () => {
      const k = th.dataset.k;
      if (S.sortKey === k) S.sortAsc = !S.sortAsc;
      else { S.sortKey = k; S.sortAsc = ["name", "zone", "lvl", "ttk"].includes(k); }
      changed(false);
    };
    th.addEventListener("click", go);
    th.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } });
  });
  $("reset").addEventListener("click", () => { localStorage.removeItem(STORE); location.reload(); });
  $("more").addEventListener("click", () => { shown += PAGE; render(); });
  document.querySelectorAll("#view button").forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
}

async function setView(v) {
  if (v === S.view) return;
  S.view = v;
  openId = null;
  if (v === "spots" && !SPOTS) {
    $("count").textContent = "Loading spots…";
    try { await loadSpots(); } catch (e) { S.view = "mobs"; $("count").innerHTML = `<span class="warn">Couldn't load spots: ${esc(e.message)}</span>`; return; }
  }
  changed();
}

let timer = null;
function changed(recompute = true) {
  saveSettings();
  shown = PAGE;
  clearTimeout(timer);
  timer = setTimeout(() => { if (recompute) compute(); sortRows(); render(); }, 60);
}

// ------------------------------------------------------------------ data
async function getJSON(url) {
  const r = await fetch(url, { cache: "no-cache" });
  if (!r.ok) throw new Error(`${url}: ${r.status}`);
  return r.json();
}

async function loadPrices() {
  PRICES = {};
  try { PRICES = await getJSON(`data/prices-${S.region}.json`); } catch { /* no prices yet */ }
  const hs = $("house");
  hs.innerHTML = "";
  const houses = PRICES.houses || [];
  const seen = {};
  for (const h of houses) {
    const base = h.name.replace(/ Auction House$/, "");
    seen[base] = (seen[base] || 0) + 1;
    hs.add(new Option(`${base} #${seen[base]} (${(h.auctions || 0).toLocaleString()} listings)`, String(h.id)));
  }
  if (!houses.length) hs.add(new Option("No auction data yet", ""));
  if (!houses.some((h) => String(h.id) === S.house)) {
    const busiest = [...houses].sort((a, b) => (b.auctions || 0) - (a.auctions || 0))[0];
    S.house = busiest ? String(busiest.id) : "";
  }
  hs.value = S.house;
}

async function init() {
  bindControls();
  try {
    [DB, ITEMS] = await Promise.all([getJSON("data/mobs.json"), getJSON("data/items.json")]);
  } catch (e) {
    $("status").innerHTML = `<span class="warn">Couldn't load data: ${esc(e.message)}</span>`;
    return;
  }
  POOLS = DB.pools;
  BAGS = DB.bags || {};
  try { SELL = await getJSON("data/forever_items.json"); } catch { SELL = {}; }
  await loadPrices();

  const zones = [...new Set(DB.mobs.map((m) => m.z).filter(Boolean))].sort();
  for (const z of zones) $("zone").add(new Option(z, z));
  const types = [...new Set(DB.mobs.map((m) => m.t).filter(Boolean))].sort();
  for (const t of types) $("ctype").add(new Option(t, t));
  $("zone").value = S.zone; $("ctype").value = S.ctype;
  if (S.view === "spots") { try { await loadSpots(); } catch { S.view = "mobs"; } }
  compute(); sortRows(); render();
}

// ------------------------------------------------------------------ value model
function vendorPrice(id) {
  const f = SELL[id];
  if (f !== undefined && f !== null) return f;
  const it = ITEMS[id];
  return it && it[2] ? it[2] : 0;
}

// Containers (Oozing Bag ...) are worth what's inside, unless the bag itself sells for more.
function itemValue(id, depth = 0) {
  const base = sellValue(id);
  const bag = depth < 3 && BAGS[id];
  if (!bag) return base;
  return Math.max(base, bag.reduce((a, [i, e]) => a + e * itemValue(i, depth + 1), 0));
}

function sellValue(id) {
  const it = ITEMS[id];
  if (!it) return 0;
  const [, quality, , bop] = it;
  if (!S.epics && quality >= 4) return 0;
  const vendor = vendorPrice(id);
  if (S.priceMode === "vendor" || bop || quality === 0) return vendor;
  const p = PRICES.items && PRICES.items[S.house] && PRICES.items[S.house][id];
  // Thin markets (a handful of listings) show asking prices, not what things sell for: use vendor.
  const ah = p && p[2] >= S.minListed ? p[+S.ahStat] * (1 - S.ahCut / 100) : null;
  if (ah == null) return vendor;
  return S.priceMode === "ah" ? ah : Math.max(vendor, ah);
}

// Kill rate in an open-world camp of N mobs over `area` yd². Every kill leaves its spot empty for
// `resp` seconds, so at k kills/h about up(k) = N − k·resp/3600 mobs are standing, and the walk to
// the next one is the average gap between them, √(A / up). Solve k = pace(k) by bisection.
function worldRate(N, area, busy, down, resp) {
  const v = Math.max(S.runSpeed, 0.1);
  const cap = (N * 3600) / Math.max(resp, 1);
  const up = (k) => Math.max(N - (k * resp) / 3600, 1e-6);
  const pace = (k) => (3600 * (1 - down)) / (busy + Math.sqrt(area / up(k)) / v);
  let lo = 0, hi = cap;
  for (let i = 0; i < 50; i++) { const mid = (lo + hi) / 2; if (pace(mid) > mid) lo = mid; else hi = mid; }
  const upAvg = up(lo);
  return { kph: lo, cap, upAvg, walk: Math.sqrt(area / upAvg) / v, free: (3600 * (1 - down)) / (busy + Math.sqrt(area / N) / v) };
}

function valuer() {
  const valueCache = new Map();
  const val = (id) => { let v = valueCache.get(id); if (v === undefined) { v = itemValue(id); valueCache.set(id, v); } return v; };
  const poolEV = {};
  for (const [ref, list] of Object.entries(POOLS)) poolEV[ref] = list.reduce((a, [i, e]) => a + e * val(i), 0);
  return { val, poolEV };
}

// Value per kill and the per-kill time costs of one mob, wherever it's farmed.
function mobStats(m, { val, poolEV }) {
  let items = 0;
  for (const [i, e] of m.d) items += e * val(i);
  let world = 0;
  if (S.worldDrops) for (const [ref, rolls] of m.p) world += rolls * (poolEV[ref] || 0);
  let skin = 0;
  if (S.skinning) for (const [i, e] of m.s) skin += e * val(i);
  const ev = m.g + items + world + skin;
  const hp = m.hp || 0;
  const ttk = hp && S.dps > 0 ? hp / S.dps : null;
  const elite = m.r === 1 || m.r === 2 || m.r === 3;
  const down = Math.min(0.95, (S.downtime / 100) * (elite ? S.eliteMult : 1));
  // Rares and bosses: one up at a time, on the database respawn timer (often hours).
  const unique = m.r === 2 || m.r === 3 || m.r === 4;
  const resp = unique ? m.rs || 7200 : S.useDbRespawn && m.rs ? m.rs : S.respawn;
  const busy = ttk != null ? ttk + S.lootTime : null;
  return { ev, items, world, skin, hp, ttk, down, unique, resp, busy };
}

// Mobs you'd kill: passes the rank, level, faction and guard filters. (Zone, type, search,
// verified and camp size pick which rows to show instead.)
function killable(m) {
  if (!S.rank.includes(String(m.r))) return false;
  if (m.l[1] < S.lmin || m.l[0] > S.lmax) return false;
  if (S.faction && m.f && m.f.includes(S.faction)) return false; // friendly to the player's faction
  if (!S.guards && m.f) return false; // guards and town NPCs of either faction
  return true;
}

function compute() {
  if (S.view === "spots") return computeSpots();
  const V = valuer();
  const q = S.q.trim().toLowerCase();
  rows = [];
  for (const m of DB.mobs) {
    const loc = m.i || "world";
    if (!S.loc.includes(loc)) continue;
    if (!killable(m)) continue;
    if (S.verified && (m.fk || 0) < 20) continue;
    if (S.zone && m.z !== S.zone) continue;
    if (S.ctype && m.t !== S.ctype) continue;
    if (!waterOk(m.uw || 0)) continue;
    const unique0 = m.r === 2 || m.r === 3 || m.r === 4;
    const campN = unique0 ? 1 : m.c ? m.c.n : (m.sp || 0);
    if (!unique0 && campN < S.minCamp) continue;
    if (q && !m.n.toLowerCase().includes(q) && !(m.z || "").toLowerCase().includes(q)) continue;

    const st = mobStats(m, V);
    const { ev, hp, busy, down, resp } = st;
    const area = m.c ? m.c.a : 3600;
    let kph = null, upAvg = campN, walk = null, cap = Infinity, free = null;
    if (busy != null && campN > 0) {
      if (loc === "world") {
        ({ kph, upAvg, walk, cap, free } = worldRate(campN, area, busy, down, resp));
      } else {
        // Instances don't respawn: at most the mobs in one copy × resets per hour.
        walk = Math.sqrt(area / campN) / Math.max(S.runSpeed, 0.1);
        const pace = (3600 * (1 - down)) / (busy + walk);
        cap = (m.ni || campN) * S.runsPerHour;
        kph = Math.min(pace, cap);
        free = pace;
      }
    }
    rows.push({
      ...st, m, walk, cap, kph, campN, upAvg, free,
      evhp: hp ? (ev / hp) * 1000 : null,
      dens: m.c ? (campN / area) * 10000 : null,
      gph: kph != null ? ev * kph : null,
      // "Respawn" when the camp is more than half empty at your pace (or capped by instance resets)
      limit: kph == null ? "" : loc === "world" ? (upAvg < campN / 2 ? "resp" : "dps") : (kph >= cap - 1e-9 ? "resp" : "dps"),
      val: V.val,
    });
  }
}

// ------------------------------------------------------------------ mixed spots
// spots.json holds candidate spots: a centre with discs of several radii and the mobs in each.
// For each candidate the radius is the smallest one that gets 95% of its best gold per hour
// (past that, more mobs don't keep you any busier), then candidates overlapping a better one go.
let SPOTS = null, MOB_BY_ID = null;
async function loadSpots() {
  if (SPOTS) return;
  const d = await getJSON("data/spots.json");
  MOB_BY_ID = new Map(DB.mobs.map((m) => [m.id, m]));
  SPOTS = {
    radii: d.radii,
    list: d.spots.map(([map, x, y, z, px, py, areas, c], id) => {
      const rings = d.radii.map(() => []);
      for (let i = 0; i < c.length; i += 3) if (MOB_BY_ID.has(c[i])) rings[c[i + 1]].push([MOB_BY_ID.get(c[i]), c[i + 2]]);
      return { id, map, x, y, zone: d.zones[z], px, py, areas, rings };
    }),
  };
}

const SPOT_KEEP = 0.95;    // smallest radius reaching this share of the candidate's best gold/h
const SPOT_OVERLAP = 0.75; // a spot hides worse ones whose centre is closer than this × (r1 + r2)

function computeSpots() {
  rows = [];
  if (!SPOTS || !S.loc.includes("world")) return;
  const V = valuer();
  const stats = new Map();
  const statOf = (m) => {
    let s = stats.get(m.id);
    if (s === undefined) { s = killable(m) && m.hp ? mobStats(m, V) : null; stats.set(m.id, s); }
    return s;
  };
  const cands = [];
  for (const sp of SPOTS.list) {
    let other = 0, best = null;
    const comp = new Map(), skipped = new Map(), curve = [];
    for (let ri = 0; ri < SPOTS.radii.length; ri++) {
      for (const [m, n] of sp.rings[ri]) {
        const st = statOf(m);
        if (!st) {
          // Filtered out (rank, level, no HP) but still standing there; friendly NPCs don't matter.
          if (!(S.faction && m.f && m.f.includes(S.faction)) && (S.guards || !m.f)) { other += n; skipped.set(m, (skipped.get(m) || 0) + n); }
          continue;
        }
        comp.set(m, (comp.get(m) || 0) + n);
      }
      if (!comp.size) { curve.push(null); continue; }
      // You can walk past mobs that aren't worth their kill time: add mob types best value per
      // second first, and keep the set that makes the most gold per hour. Mobs sharing spawn points
      // (m.sh) go in or out together: a point you walk past keeps its mob and never turns into the other.
      const units = new Map();
      for (const m of comp.keys()) {
        const k = m.sh ? [m.id, ...m.sh].sort((a, b) => a - b).join(",") : String(m.id);
        if (!units.has(k)) units.set(k, []);
        units.get(k).push(m);
      }
      const rate = (u) => {
        let e = 0, b = 0;
        for (const m of u) { const st = statOf(m), n = comp.get(m); e += n * st.ev * (1 - st.down); b += n * st.busy; }
        return e / b;
      };
      const order = [...units.values()].sort((a, b) => rate(b) - rate(a));
      let N = 0, sEv = 0, sBusy = 0, sDown = 0, sResp = 0, c = null;
      for (let i = 0; i < order.length; i++) {
        for (const m of order[i]) {
          const st = statOf(m), n = comp.get(m);
          N += n; sEv += n * st.ev; sBusy += n * st.busy; sDown += n * st.down; sResp += n * st.resp;
        }
        const ev = sEv / N, busy = sBusy / N, down = sDown / N, resp = sResp / N;
        const r = worldRate(N, sp.areas[ri], busy, down, resp);
        if (!c || ev * r.kph > c.gph) c = { ri, N, ev, busy, down, resp, k: i + 1, ...r, gph: ev * r.kph };
      }
      const kill = new Map(order.slice(0, c.k).flat().map((m) => [m, comp.get(m)]));
      const passed = new Map(order.slice(c.k).flat().map((m) => [m, comp.get(m)]));
      Object.assign(c, { other, area: sp.areas[ri], comp: kill, passed, skipped: new Map(skipped) });
      curve.push(c);
      if (!best || c.gph > best.gph) best = c;
    }
    if (!best || best.gph <= 0) continue;
    const pick = curve.find((c) => c && c.gph >= SPOT_KEEP * best.gph);
    cands.push({ sp, ...pick, r: SPOTS.radii[pick.ri] });
  }
  // Best first; drop candidates overlapping one already kept.
  cands.sort((a, b) => b.gph - a.gph);
  const kept = [], grid = new Map(), G = 2 * SPOTS.radii[SPOTS.radii.length - 1];
  const key = (map, gx, gy) => `${map}:${gx}:${gy}`;
  for (const c of cands) {
    const gx = Math.floor(c.sp.x / G), gy = Math.floor(c.sp.y / G);
    let clash = false;
    for (let dx = -1; dx <= 1 && !clash; dx++) {
      for (let dy = -1; dy <= 1 && !clash; dy++) {
        for (const k of grid.get(key(c.sp.map, gx + dx, gy + dy)) || []) {
          if (Math.hypot(k.sp.x - c.sp.x, k.sp.y - c.sp.y) < SPOT_OVERLAP * (k.r + c.r)) { clash = true; break; }
        }
      }
    }
    if (clash) continue;
    const gk = key(c.sp.map, gx, gy);
    if (!grid.has(gk)) grid.set(gk, []);
    grid.get(gk).push(c);
    kept.push(c);
  }
  const q = S.q.trim().toLowerCase();
  const bySet = new Map(); // spots killing the same mob types share one row (the best); the rest are listed in it
  for (const c of kept) {
    const mobs = [...c.comp.entries()].sort((a, b) => b[1] - a[1]);
    if (c.N < S.minCamp) continue;
    const setKey = mobs.map(([m]) => m.id).sort((a, b) => a - b).join(",");
    const first = bySet.get(setKey);
    if (first) { first.alts.push(c); continue; }
    if (S.zone && c.sp.zone !== S.zone && !mobs.some(([m]) => m.z === S.zone)) continue;
    if (S.ctype && !mobs.some(([m]) => m.t === S.ctype)) continue;
    if (!waterOk(mobs.reduce((a, [m, n]) => a + n * (m.uw || 0), 0) / c.N)) continue;
    if (S.verified && mobs.reduce((a, [m, n]) => a + ((m.fk || 0) >= 20 ? n : 0), 0) < c.N / 2) continue;
    if (q && !(c.sp.zone || "").toLowerCase().includes(q) && !mobs.some(([m]) => m.n.toLowerCase().includes(q))) continue;
    const row = {
      ...c, spot: true, mobs, statOf, val: V.val, alts: [],
      lmin: Math.min(...mobs.map(([m]) => m.l[0])), lmax: Math.max(...mobs.map(([m]) => m.l[1])),
      name: mobs[0][0].n, zone: c.sp.zone || mobs[0][0].z || "",
      dens: (c.N / c.area) * 10000,
      ttk: c.busy - S.lootTime,
      hp: mobs.reduce((a, [m, n]) => a + n * m.hp, 0) / c.N,
      evhp: (c.ev / (mobs.reduce((a, [m, n]) => a + n * m.hp, 0) / c.N)) * 1000,
      limit: c.upAvg < c.N / 2 ? "resp" : "dps",
    };
    bySet.set(setKey, row);
    rows.push(row);
  }
}

function sortRows() {
  const k = S.sortKey, dir = S.sortAsc ? 1 : -1;
  const key = S.view === "spots" ? {
    name: (r) => r.name, zone: (r) => r.zone, lvl: (r) => r.lmax, hp: (r) => r.hp, ev: (r) => r.ev,
    evhp: (r) => r.evhp, camp: (r) => r.N, dens: (r) => r.dens, ttk: (r) => r.ttk, kph: (r) => r.kph, gph: (r) => r.gph,
  }[k] || ((r) => r.gph) : {
    name: (r) => r.m.n, zone: (r) => r.m.z || "", lvl: (r) => r.m.l[1], hp: (r) => r.hp, ev: (r) => r.ev,
    evhp: (r) => r.evhp, camp: (r) => r.campN, dens: (r) => r.dens, ttk: (r) => r.ttk, kph: (r) => r.kph, gph: (r) => r.gph,
  }[k] || ((r) => r.gph);
  rows.sort((a, b) => {
    const x = key(a), y = key(b);
    if (x == null && y == null) return 0;
    if (x == null) return 1;
    if (y == null) return -1;
    return (typeof x === "string" ? x.localeCompare(y) : x - y) * dir;
  });
}

// ------------------------------------------------------------------ render
function esc(s) { return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }

function money(c, short = true) {
  if (c == null || !isFinite(c)) return '<span class="dim">—</span>';
  c = Math.round(c);
  const g = Math.floor(c / 10000), s = Math.floor((c % 10000) / 100), cu = c % 100;
  const parts = [];
  if (g) parts.push(`<span class="g">${g.toLocaleString()}g</span>`);
  if (s || (g && !short)) parts.push(`<span class="s">${s}s</span>`);
  if ((!g || !short) && (cu || (!g && !s))) parts.push(`<span class="c">${cu}c</span>`);
  return `<span class="money">${parts.join(" ")}</span>`;
}
const num = (x, d = 0) => (x == null || !isFinite(x) ? '<span class="dim">—</span>' : x.toLocaleString(undefined, { maximumFractionDigits: d, minimumFractionDigits: d }));

function badges(m) {
  let b = "";
  if (m.r === 1) b += '<span class="badge b-elite">ELITE</span>';
  if (m.r === 2) b += '<span class="badge b-elite">RARE ELITE</span>';
  if (m.r === 4) b += '<span class="badge b-rare">RARE</span>';
  if (m.r === 3) b += '<span class="badge b-boss">BOSS</span>';
  if (m.i) b += `<span class="badge b-${m.i}">${m.i.toUpperCase()}</span>`;
  if ((m.uw || 0) >= WET) b += `<span class="badge b-water" title="${Math.round(m.uw * 100)}% of its spawn points are under water">UNDERWATER</span>`;
  return b;
}

function lootNote(m) {
  const base = m.em === 2 ? "the average of two Classic emulator databases (cMaNGOS, VMaNGOS)"
    : m.em === 1 ? "a Classic emulator database" : "forever-db's WoW Forever data";
  const fk = m.fk || 0;
  if (m.ls === "W") return `Rates: Wowhead's WoW Forever loot table (${num(fk)} kills, used with permission) (●), which outweighs ${base}. ${m.wf ? "World drops are as recorded on Wowhead." : m.p.length ? "With under 1,000 kills, world drops still come from Classic loot tables." : ""}${m.dis ? " The two emulators disagree on this mob's loot." : ""}`;
  const blend = fk >= 20 ? `blended with ${fk} kills recorded in WoW Forever, which now outweigh the Classic data (●).`
    : fk ? `nudged toward ${fk} kill${fk === 1 ? "" : "s"} recorded in WoW Forever, still mostly Classic data.`
    : "with no WoW Forever kills recorded yet, so treat it as unverified.";
  return `Rates: ${base}, ${blend}${m.dis ? " The two emulators disagree on this mob's loot." : ""}`;
}

// What caps the kill rate: shown next to gold per hour.
function limitTag(r) {
  if (!r.limit) return "";
  const [cls, text, tip] = r.limit === "dps"
    ? ["dps", "DPS-limited", "There's nearly always a mob up nearby. Killing faster (more DPS, less resting) means more gold per hour."]
    : r.m && r.m.i
      ? ["resp", "Reset-limited", "You'd clear the instance faster than you can reset it (instance resets per hour cap)."]
      : ["resp", "Spawn-limited", "At your pace the camp is more than half empty, so you walk or wait for respawns. More DPS barely helps; a group or a second camp does."];
  return `<span class="lim lim-${cls}" title="${tip}">${text}</span>`;
}

function render() {
  const tb = document.querySelector("#tbl tbody");
  document.querySelectorAll("#tbl thead th").forEach((th) => {
    th.classList.toggle("sorted", th.dataset.k === S.sortKey);
    th.classList.toggle("asc", th.dataset.k === S.sortKey && S.sortAsc);
    th.setAttribute("aria-sort", th.dataset.k === S.sortKey ? (S.sortAsc ? "ascending" : "descending") : "none");
  });
  const spots = S.view === "spots";
  document.querySelectorAll("#view button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.view === S.view)));
  const h = (k) => document.querySelector(`#tbl thead th[data-k=${k}]`);
  h("name").textContent = spots ? "Spot" : "Mob";
  h("hp").title = spots ? "Average HP of a kill in this spot" : "";
  h("ev").title = spots ? "Average value of a kill in this spot: coin + item drops (+ skinning if on)" : "Expected value of one kill: coin + item drops (+ skinning if on)";
  h("camp").title = spots ? "Mobs up at once in the spot: every mob type you'd kill, within the radius shown" : "Mobs up at once in the biggest camp (spawn points within 80 yd), after spawn pools and shared spawn points / all known";
  const html = [];
  if (spots) {
    for (const r of rows.slice(0, shown)) {
      const id = "s" + r.sp.id;
      const lvl = r.lmin === r.lmax ? r.lmin : `${r.lmin}–${r.lmax}`;
      const names = r.mobs.slice(0, 3).map(([m]) => `<a href="https://www.wowhead.com/forever/npc=${m.id}" target="_blank" rel="noopener" data-wh-rename-link="false">${esc(m.n)}</a>${m.r === 1 ? '<span class="badge b-elite">ELITE</span>' : ""}`).join(", ");
      const more = r.mobs.length > 3 ? ` <span class="sub">+${r.mobs.length - 3} more</span>` : "";
      const where = `${r.sp.px != null ? `${r.sp.px}, ${r.sp.py} · ` : ""}${r.r} yd radius`;
      html.push(`<tr class="row${openId === id ? " open" : ""}" data-id="${id}">
        <td class="l name">${names}${more}<div class="sub">${r.mobs.length} mob type${r.mobs.length > 1 ? "s" : ""}${r.passed.size ? ` · walk past ${r.passed.size}` : ""}${r.alts.length ? ` · ${r.alts.length} more like it` : ""}${r.other >= 0.5 ? ` · <span class="warnt" title="Mobs here that your filters leave out (rank, level). They still stand in the spot.">${num(r.other, r.other % 1 ? 1 : 0)} filtered out</span>` : ""}</div></td>
        <td>${lvl}</td>
        <td class="l">${esc(r.zone)}<div class="sub">${where}</div></td>
        <td>${num(r.hp)}</td>
        <td>${money(r.ev)}</td>
        <td>${money(r.evhp)}</td>
        <td>${num(r.N, r.N % 1 ? 1 : 0)}</td>
        <td>${num(r.dens, 1)}</td>
        <td>${num(r.ttk, 1)}</td>
        <td>${num(r.kph)}</td>
        <td class="gph">${money(r.gph)}${limitTag(r)}</td>
      </tr>`);
      if (openId === id) html.push(spotDetail(r));
    }
  }
  for (const r of spots ? [] : rows.slice(0, shown)) {
    const m = r.m;
    const lvl = m.l[0] === m.l[1] ? m.l[0] : `${m.l[0]}–${m.l[1]}`;
    const coords = m.c && m.c.x != null ? `<div class="sub">${m.c.x}, ${m.c.y}</div>` : "";
    html.push(`<tr class="row${openId === m.id ? " open" : ""}" data-id="${m.id}">
      <td class="l name"><a href="https://www.wowhead.com/forever/npc=${m.id}" target="_blank" rel="noopener" data-wh-rename-link="false">${esc(m.n)}</a>${badges(m)}<div class="sub">${esc(m.t || "")}${m.ls === "W" ? ` · <span title="Loot numbers from Wowhead's WoW Forever loot table, used with permission">${num(m.fk)} kills on Wowhead</span>` : m.fk ? ` · <span title="Kills recorded by WoW Forever players. With 20+ the loot numbers mostly follow WoW Forever; with fewer they're mostly Classic emulator data.">${m.fk} Forever kill${m.fk === 1 ? "" : "s"}</span>` : ""}${m.dis ? ' · <span class="warnt" title="The two Classic emulator databases (cMaNGOS and VMaNGOS) disagree on this mob\'s loot by 15+ points; the rates shown are their average.">loot uncertain</span>' : ""}</div></td>
      <td>${lvl}</td>
      <td class="l">${esc(m.z || "")}${coords}</td>
      <td>${num(r.hp)}${m.hs === "F" ? FV : ""}</td>
      <td>${money(r.ev)}</td>
      <td>${money(r.evhp)}</td>
      <td>${num(r.campN, r.campN % 1 ? 1 : 0)}<span class="sub"> / ${num(m.sp, m.sp % 1 ? 1 : 0)}</span></td>
      <td>${num(r.dens, 1)}</td>
      <td>${num(r.ttk, 1)}</td>
      <td>${num(r.kph)}</td>
      <td class="gph">${money(r.gph)}${limitTag(r)}</td>
    </tr>`);
    if (openId === m.id) html.push(detail(r));
  }
  const what = spots ? "spots" : "mobs";
  const empty = spots && !S.loc.includes("world") ? "Spots are open world only: tick Open world." : `No ${what} match these filters.`;
  tb.innerHTML = html.join("") || `<tr><td colspan="11" class="l dim">${empty}</td></tr>`;
  $("count").textContent = `${rows.length.toLocaleString()} ${what} match · showing ${Math.min(shown, rows.length).toLocaleString()}`;
  $("more").hidden = shown >= rows.length;
  tb.querySelectorAll("tr.row").forEach((tr) => tr.addEventListener("click", (e) => {
    if (e.target.closest("a")) return;
    const id = spots ? tr.dataset.id : +tr.dataset.id;
    openId = openId === id ? null : id;
    render();
  }));
  tb.querySelectorAll(".drops-toggle").forEach((b) => b.addEventListener("click", () => {
    S.allDrops = !S.allDrops;
    saveSettings();
    render();
  }));
  if (window.$WowheadPower) window.$WowheadPower.refreshLinks();
  renderStatus();
}

// Drop tables show the top items; the toggle shows every item and stays on (saved setting).
const DROP_TOP = 20;
function dropToggle(total) {
  if (total <= DROP_TOP) return "";
  return `<p class="sub">${S.allDrops ? `All ${total} items.` : `Top ${DROP_TOP} of ${total} items.`}
    <button type="button" class="ghost drops-toggle">${S.allDrops ? `Show top ${DROP_TOP}` : `Show all ${total}`}</button></p>`;
}

function detail(r) {
  const m = r.m;
  const contrib = [];
  for (const [i, e, src] of m.d) contrib.push({ i, e, src, v: r.val(i) });
  if (S.skinning) for (const [i, e] of m.s) contrib.push({ i, e, src: "skin", v: r.val(i) });
  contrib.forEach((c) => (c.ev = c.e * c.v));
  const rareEV = contrib.filter((c) => c.e < 0.03 && c.src !== "skin").reduce((a, c) => a + c.ev, 0) + r.world;
  const rareShare = r.ev > 0 ? rareEV / r.ev : 0;
  contrib.sort((a, b) => b.ev - a.ev);
  const itemRows = (S.allDrops ? contrib : contrib.slice(0, DROP_TOP)).map((c) => {
    const it = ITEMS[c.i] || ["Item " + c.i, 1];
    const chance = c.e >= 1 ? `${c.e.toFixed(2)} per kill` : `${(c.e * 100).toFixed(c.e < 0.01 ? 2 : 1)}%`;
    return `<tr><td class="l"><a class="q${it[1]}" href="https://www.wowhead.com/forever/item=${c.i}" target="_blank" rel="noopener">${esc(it[0])}</a>${c.src === "skin" ? ' <span class="sub">skinning</span>' : c.src === "F" ? " " + FV : c.src === "W" ? " " + WV : ""}${BAGS[c.i] ? ' <span class="sub" title="Valued by its expected contents">opened</span>' : ""}</td>
      <td>${chance}</td><td>${money(c.v)}</td><td>${money(c.ev)}</td></tr>`;
  }).join("");
  const hrs = (sec) => (sec >= 5400 ? `${(sec / 3600).toFixed(sec >= 36000 ? 0 : 1)} h` : `${Math.round(sec / 60)} min`);
  const respNote = m.i ? `at most ${num(r.cap)} kills/h (${num(m.ni || r.campN, 1)} per instance × ${S.runsPerHour} resets/h)`
    : r.unique ? `at most ${num(r.cap, 2)} kills/h (one up at a time, ${hrs(r.resp)} respawn)`
    : `at most ${num(r.cap)} kills/h if nothing else stood between kills (${num(r.campN, 1)} up × 3600 ÷ ${r.resp}s)`;
  return `<tr class="detail"><td colspan="11"><div class="det">
    <div>
      <h4>Per kill</h4>
      <table class="kv">
        <tr><td>Coin</td><td>${money(m.g)}${m.gs === "F" ? ` ${FV}<span class="sub"> ${m.gn} Forever kills</span>` : ' <span class="sub">Classic value</span>'}</td></tr>
        <tr><td>Mob-specific drops</td><td>${money(r.items)}</td></tr>
        <tr><td>World drops</td><td>${S.worldDrops ? money(r.world) : '<span class="dim">off</span>'}</td></tr>
        ${S.skinning ? `<tr><td>Skinning</td><td>${money(r.skin)}</td></tr>` : ""}
        <tr><td><b>Total</b></td><td><b>${money(r.ev)}</b></td></tr>
      </table>
      <p class="sub">${Math.round(rareShare * 100)}% of this comes from drops under 3% chance (including world drops), so expect ${rareShare > 0.5 ? "very streaky" : rareShare > 0.25 ? "somewhat streaky" : "fairly steady"} income.</p>
      <h4 style="margin-top:14px">Per hour</h4>
      <table class="kv">
        <tr><td>Kill time</td><td>${num(r.ttk, 1)} s (${num(r.hp)} HP ÷ ${S.dps} DPS)</td></tr>
        <tr><td>Walk between pulls</td><td>${num(r.walk, 1)} s (${num(r.walk * S.runSpeed)} yd to the next mob that's up)</td></tr>
        <tr><td>Loot</td><td>${S.lootTime} s</td></tr>
        <tr><td>Resting</td><td>${num(r.down * 100)}% of the time</td></tr>
        <tr><td>Pace with a full camp</td><td>${num(r.free)} kills/h</td></tr>
        <tr><td>Respawn limit</td><td>${respNote}</td></tr>
        ${m.i ? "" : `<tr><td>Mobs up while you farm</td><td>${num(r.upAvg, 1)} of ${num(r.campN, 1)} on average</td></tr>`}
        <tr><td>Kills per hour</td><td>${num(r.kph)}</td></tr>
        <tr><td><b>Gold per hour</b></td><td><b>${money(r.gph)}</b></td></tr>
      </table>
      <p class="sub">Biggest camp: ${num(r.campN, 1)} up at once (of ${num(m.sp, 1)} across ${m.c ? `${m.c.k} camp${m.c.k > 1 ? "s" : ""}` : "the map"})${m.ss === "F" ? ", from de-duplicated WoW Forever spawn points" : m.ss === "M" ? ", from WoW Forever map spots" : ""}${m.c && m.c.x != null ? `, centred at ${m.c.x}, ${m.c.y}` : ""}.${m.sh ? ` In WoW Forever its spawn points also spawn ${m.sh.map((id) => { const o = DB.mobs.find((x) => x.id === id); return o ? esc(o.n) : `NPC ${id}`; }).join(" and ")}, so each point counts as 1 ÷ ${m.sh.length + 1} of this mob. Spots view counts them together.` : ""} HP ${m.hs === "F" ? "recorded in WoW Forever combat logs" : m.hs === "E" ? "worked out from WoW Forever's HP multiplier for this mob" : "from Classic data"}.</p>
    </div>
    <div>
      <h4>Top drops by value</h4>
      <p class="sub">${lootNote(m)}</p>
      <table><thead><tr><th class="l">Item</th><th>Chance</th><th>Value</th><th>Per kill</th></tr></thead><tbody>${itemRows || '<tr><td class="l dim" colspan="4">No item drops recorded.</td></tr>'}</tbody></table>
      ${dropToggle(contrib.length)}
      <p class="sub"><a href="https://bootybaybroker.com/forever/ah" target="_blank" rel="noopener">Check prices on Booty Bay Broker</a> · <a href="https://www.wowhead.com/forever/npc=${m.id}#drops" target="_blank" rel="noopener">Full loot table on Wowhead</a></p>
    </div>
  </div></td></tr>`;
}

function spotDetail(r) {
  const link = (m) => `<a href="https://www.wowhead.com/forever/npc=${m.id}" target="_blank" rel="noopener" data-wh-rename-link="false">${esc(m.n)}</a>`;
  const mobRows = r.mobs.map(([m, n]) => {
    const lvl = m.l[0] === m.l[1] ? m.l[0] : `${m.l[0]}–${m.l[1]}`;
    return `<tr><td class="l">${link(m)}${badges(m)}</td><td>${lvl}</td><td>${num(n, n % 1 ? 1 : 0)}</td>
      <td>${num((100 * n) / r.N)}%</td><td>${num(m.hp)}</td><td>${money(r.statOf(m).ev)}</td></tr>`;
  }).join("");
  const list = (map) => [...map.entries()].sort((a, b) => b[1] - a[1])
    .map(([m, n]) => `${link(m)}${badges(m)} (${num(n, n % 1 ? 1 : 0)} up)`).join(", ");
  const skipped = list(r.skipped), passed = list(r.passed);

  // One average kill in this spot: each mob's loot weighted by its share of the kills.
  let coin = 0, items = 0, world = 0, skin = 0;
  const agg = new Map(); // item -> { e: expected per kill here, from: Set of mobs, f: all rates from Forever }
  const add = (i, e, m, src) => {
    let a = agg.get(i);
    if (!a) { a = { i, e: 0, from: new Set(), src, skin: src === "skin" }; agg.set(i, a); }
    a.e += e; a.from.add(m); if (src !== a.src) a.src = ""; // marker only when every mob's rate has the same source
  };
  for (const [m, n] of r.mobs) {
    const share = n / r.N, st = r.statOf(m);
    coin += share * m.g; items += share * st.items; world += share * st.world; skin += share * st.skin;
    for (const [i, e, src] of m.d) add(i, share * e, m, src);
    if (S.skinning) for (const [i, e] of m.s) add(i, share * e, m, "skin");
  }
  const contrib = [...agg.values()];
  contrib.forEach((c) => { c.v = r.val(c.i); c.ev = c.e * c.v; });
  const rareEV = contrib.filter((c) => c.e < 0.03 && !c.skin).reduce((a, c) => a + c.ev, 0) + world;
  const rareShare = r.ev > 0 ? rareEV / r.ev : 0;
  contrib.sort((a, b) => b.ev - a.ev);
  const allMobs = r.mobs.length;
  const itemRows = (S.allDrops ? contrib : contrib.slice(0, DROP_TOP)).map((c) => {
    const it = ITEMS[c.i] || ["Item " + c.i, 1];
    const chance = c.e >= 1 ? `${c.e.toFixed(2)} per kill` : `${(c.e * 100).toFixed(c.e < 0.01 ? 2 : 1)}%`;
    const from = allMobs > 1 ? `<div class="sub">${c.from.size === allMobs ? "all mobs here" : [...c.from].map((m) => esc(m.n)).join(", ")}${c.skin ? " · skinning" : ""}</div>` : c.skin ? ' <span class="sub">skinning</span>' : "";
    return `<tr><td class="l"><a class="q${it[1]}" href="https://www.wowhead.com/forever/item=${c.i}" target="_blank" rel="noopener">${esc(it[0])}</a>${c.src === "F" ? " " + FV : c.src === "W" ? " " + WV : ""}${BAGS[c.i] ? ' <span class="sub" title="Valued by its expected contents">opened</span>' : ""}${from}</td>
      <td>${chance}</td><td>${money(c.v)}</td><td>${money(c.ev)}</td><td>${money(c.ev * r.kph)}</td></tr>`;
  }).join("");

  return `<tr class="detail"><td colspan="11"><div class="det">
    <div>
      <h4>Mobs in this spot</h4>
      <table><thead><tr><th class="l">Mob</th><th>Lvl</th><th>Up</th><th>Kills</th><th>HP</th><th>Value / kill</th></tr></thead><tbody>${mobRows}</tbody></table>
      <p class="sub">Every spawn point within ${r.r} yd of ${r.sp.px != null ? `${r.sp.px}, ${r.sp.py}` : "the centre"}, weighted by how often it holds each mob. Kills are split in proportion to how many of each are up.</p>
      ${r.alts.length ? `<p class="sub"><b>Same mobs elsewhere:</b> ${r.alts.slice(0, 8).map((a) => `${a.sp.px != null ? `${a.sp.px}, ${a.sp.py}` : "?"}${a.sp.zone && a.sp.zone !== r.zone ? ` (${esc(a.sp.zone)})` : ""} ${money(a.gph)}/h`).join(" · ")}${r.alts.length > 8 ? ` · and ${r.alts.length - 8} more` : ""}</p>` : ""}
      ${passed ? `<p class="sub"><b>Walk past:</b> ${passed}. Killing them too would earn less per hour than skipping them.</p>` : ""}
      ${skipped ? `<p class="sub"><span class="warnt">Also here, filtered out:</span> ${skipped}. Not counted, but they're standing in the spot.</p>` : ""}
      <h4 style="margin-top:14px">Average kill here</h4>
      <table class="kv">
        <tr><td>Coin</td><td>${money(coin)}</td></tr>
        <tr><td>Mob-specific drops</td><td>${money(items)}</td></tr>
        <tr><td>World drops</td><td>${S.worldDrops ? money(world) : '<span class="dim">off</span>'}</td></tr>
        ${S.skinning ? `<tr><td>Skinning</td><td>${money(skin)}</td></tr>` : ""}
        <tr><td><b>Total</b></td><td><b>${money(r.ev)}</b></td></tr>
      </table>
      <p class="sub">${Math.round(rareShare * 100)}% of this comes from drops under 3% chance per kill here (including world drops), so expect ${rareShare > 0.5 ? "very streaky" : rareShare > 0.25 ? "somewhat streaky" : "fairly steady"} income.</p>
      <h4 style="margin-top:14px">Per hour</h4>
      <table class="kv">
        <tr><td>Average kill time</td><td>${num(r.ttk, 1)} s (${num(r.hp)} HP ÷ ${S.dps} DPS)</td></tr>
        <tr><td>Walk between pulls</td><td>${num(r.walk, 1)} s (${num(r.walk * S.runSpeed)} yd to the next mob that's up)</td></tr>
        <tr><td>Loot</td><td>${S.lootTime} s</td></tr>
        <tr><td>Resting</td><td>${num(r.down * 100)}% of the time</td></tr>
        <tr><td>Pace with a full spot</td><td>${num(r.free)} kills/h</td></tr>
        <tr><td>Respawn limit</td><td>at most ${num(r.cap)} kills/h (${num(r.N, 1)} up × 3600 ÷ ${num(r.resp)}s)</td></tr>
        <tr><td>Mobs up while you farm</td><td>${num(r.upAvg, 1)} of ${num(r.N, 1)} on average</td></tr>
        <tr><td>Kills per hour</td><td>${num(r.kph)}</td></tr>
        <tr><td>Average value per kill</td><td>${money(r.ev)}</td></tr>
        <tr><td><b>Gold per hour</b></td><td><b>${money(r.gph)}</b></td></tr>
      </table>
      <p class="sub">The radius is the smallest of ${SPOTS.radii.join(", ")} yd that gets 95% of this spot's best gold per hour: past it, more mobs don't keep you any busier. Area ${num(r.area)} yd² (the spawns' outline plus 20 yd).</p>
    </div>
    <div>
      <h4>Top drops by value</h4>
      <p class="sub">Chance per kill in this spot: each mob's drop rate × its share of the kills, added up over the mobs that drop it. Open a mob in Mobs view for its own rates.</p>
      <table><thead><tr><th class="l">Item</th><th>Chance</th><th>Value</th><th>Per kill</th><th>Per hour</th></tr></thead><tbody>${itemRows || '<tr><td class="l dim" colspan="5">No item drops recorded.</td></tr>'}</tbody></table>
      ${dropToggle(contrib.length)}
    </div>
  </div></td></tr>`;
}

function renderStatus() {
  const parts = [];
  if (DB) parts.push(`<b>${DB.meta.mobs.toLocaleString()}</b> mobs · data built ${esc(DB.meta.built || "")}`);
  if (PRICES.updated) {
    const mins = Math.round((Date.now() / 1000 - PRICES.updated) / 60);
    const age = mins < 90 ? `${mins} min ago` : `${Math.round(mins / 60)} h ago`;
    parts.push(`auction prices ${age}`);
  } else {
    parts.push('<span class="warn">no auction prices yet, so items use vendor prices</span>');
  }
  $("status").innerHTML = parts.join(" · ");
}

init();
