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
  q: "", lmin: 50, lmax: 63, faction: "", zone: "", ctype: "", minCamp: 3,
  loc: ["world"], rank: ["0"],
  sortKey: "gph", sortAsc: false,
};
const STORE = "fgs-settings-v4";
const PAGE = 150;
const FV = '<span class="fv" title="Recorded in WoW Forever">●</span>';

let S = loadSettings();
let DB = null, ITEMS = {}, POOLS = {}, PRICES = {}, SELL = {};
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
const STR = ["preset", "priceMode", "region", "house", "ahStat", "q", "faction", "zone", "ctype"];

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
  try { SELL = await getJSON("data/forever_items.json"); } catch { SELL = {}; }
  await loadPrices();

  const zones = [...new Set(DB.mobs.map((m) => m.z).filter(Boolean))].sort();
  for (const z of zones) $("zone").add(new Option(z, z));
  const types = [...new Set(DB.mobs.map((m) => m.t).filter(Boolean))].sort();
  for (const t of types) $("ctype").add(new Option(t, t));
  $("zone").value = S.zone; $("ctype").value = S.ctype;
  compute(); sortRows(); render();
}

// ------------------------------------------------------------------ value model
function vendorPrice(id) {
  const f = SELL[id];
  if (f !== undefined && f !== null) return f;
  const it = ITEMS[id];
  return it && it[2] ? it[2] : 0;
}

function itemValue(id) {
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

function compute() {
  const valueCache = new Map();
  const val = (id) => { let v = valueCache.get(id); if (v === undefined) { v = itemValue(id); valueCache.set(id, v); } return v; };
  const poolEV = {};
  for (const [ref, list] of Object.entries(POOLS)) poolEV[ref] = list.reduce((a, [i, e]) => a + e * val(i), 0);

  const q = S.q.trim().toLowerCase();
  rows = [];
  for (const m of DB.mobs) {
    const loc = m.i || "world";
    if (!S.loc.includes(loc)) continue;
    if (!S.rank.includes(String(m.r))) continue;
    if (m.l[1] < S.lmin || m.l[0] > S.lmax) continue;
    if (S.faction && m.f && m.f.includes(S.faction)) continue; // friendly to the player's faction
    if (!S.guards && m.f) continue; // guards and town NPCs of either faction
    if (S.verified && (m.fk || 0) < 20) continue;
    if (S.zone && m.z !== S.zone) continue;
    if (S.ctype && m.t !== S.ctype) continue;
    const unique0 = m.r === 2 || m.r === 3 || m.r === 4;
    const campN = unique0 ? 1 : m.c ? m.c.n : (m.sp || 0);
    if (!unique0 && campN < S.minCamp) continue;
    if (q && !m.n.toLowerCase().includes(q) && !(m.z || "").toLowerCase().includes(q)) continue;

    let items = 0;
    for (const [i, e] of m.d) items += e * val(i);
    let world = 0;
    if (S.worldDrops) for (const [ref, rolls] of m.p) world += rolls * (poolEV[ref] || 0);
    let skin = 0;
    if (S.skinning) for (const [i, e] of m.s) skin += e * val(i);
    const ev = m.g + items + world + skin;

    const hp = m.hp || 0;
    const ttk = hp && S.dps > 0 ? hp / S.dps : null;
    const area = m.c ? m.c.a : 3600;
    const elite = m.r === 1 || m.r === 2 || m.r === 3;
    const down = Math.min(0.95, (S.downtime / 100) * (elite ? S.eliteMult : 1));
    // Rares and bosses: one up at a time, on the database respawn timer (often hours).
    const unique = m.r === 2 || m.r === 3 || m.r === 4;
    const resp = unique ? m.rs || 7200 : S.useDbRespawn && m.rs ? m.rs : S.respawn;
    const v = Math.max(S.runSpeed, 0.1);
    const busy = ttk != null ? ttk + S.lootTime : null;

    let kph = null, upAvg = campN, walk = null, cap = Infinity;
    if (busy != null && campN > 0) {
      if (loc === "world") {
        // Every kill leaves its spot empty for `resp` seconds, so at k kills/h about
        // up(k) = N − k·resp/3600 mobs are standing in the camp, and the walk to the next one
        // is the average gap between them, √(A / up). Solve k = pace(k) by bisection.
        cap = (campN * 3600) / Math.max(resp, 1);
        const up = (k) => Math.max(campN - (k * resp) / 3600, 1e-6);
        const pace = (k) => (3600 * (1 - down)) / (busy + Math.sqrt(area / up(k)) / v);
        let lo = 0, hi = cap;
        for (let i = 0; i < 60; i++) { const mid = (lo + hi) / 2; if (pace(mid) > mid) lo = mid; else hi = mid; }
        kph = lo;
        upAvg = up(kph);
        walk = Math.sqrt(area / upAvg) / v;
      } else {
        // Instances don't respawn: at most the mobs in one copy × resets per hour.
        walk = Math.sqrt(area / campN) / v;
        const pace = (3600 * (1 - down)) / (busy + walk);
        cap = (m.ni || campN) * S.runsPerHour;
        kph = Math.min(pace, cap);
      }
    }
    const free = busy != null && walk != null ? (3600 * (1 - down)) / (busy + Math.sqrt(area / campN) / v) : null;
    rows.push({
      m, ev, items, world, skin, hp, ttk, walk, down, cap, kph, resp, campN, upAvg, free, unique,
      evhp: hp ? (ev / hp) * 1000 : null,
      dens: m.c ? (campN / area) * 10000 : null,
      gph: kph != null ? ev * kph : null,
      // "Respawn" when the camp is more than half empty at your pace (or capped by instance resets)
      limit: kph == null ? "" : loc === "world" ? (upAvg < campN / 2 ? "resp" : "dps") : (kph >= cap - 1e-9 ? "resp" : "dps"),
      val,
    });
  }
}

function sortRows() {
  const k = S.sortKey, dir = S.sortAsc ? 1 : -1;
  const key = {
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
  return b;
}

function lootNote(m) {
  const base = m.em === 2 ? "the average of two Classic emulator databases (cMaNGOS, VMaNGOS)"
    : m.em === 1 ? "a Classic emulator database" : "forever-db's WoW Forever data";
  const fk = m.fk || 0;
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
    : r.m.i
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
  const html = [];
  for (const r of rows.slice(0, shown)) {
    const m = r.m;
    const lvl = m.l[0] === m.l[1] ? m.l[0] : `${m.l[0]}–${m.l[1]}`;
    const coords = m.c && m.c.x != null ? `<div class="sub">${m.c.x}, ${m.c.y}</div>` : "";
    html.push(`<tr class="row${openId === m.id ? " open" : ""}" data-id="${m.id}">
      <td class="l name"><a href="https://www.wowhead.com/forever/npc=${m.id}" target="_blank" rel="noopener" data-wh-rename-link="false">${esc(m.n)}</a>${badges(m)}<div class="sub">${esc(m.t || "")}${m.fk ? ` · <span title="Kills recorded by WoW Forever players. With 20+ the loot numbers mostly follow WoW Forever; with fewer they're mostly Classic emulator data.">${m.fk} Forever kill${m.fk === 1 ? "" : "s"}</span>` : ""}${m.dis ? ' · <span class="warnt" title="The two Classic emulator databases (cMaNGOS and VMaNGOS) disagree on this mob\'s loot by 15+ points; the rates shown are their average.">loot uncertain</span>' : ""}</div></td>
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
  tb.innerHTML = html.join("") || '<tr><td colspan="11" class="l dim">No mobs match these filters.</td></tr>';
  $("count").textContent = `${rows.length.toLocaleString()} mobs match · showing ${Math.min(shown, rows.length).toLocaleString()}`;
  $("more").hidden = shown >= rows.length;
  tb.querySelectorAll("tr.row").forEach((tr) => tr.addEventListener("click", (e) => {
    if (e.target.closest("a")) return;
    const id = +tr.dataset.id;
    openId = openId === id ? null : id;
    render();
  }));
  if (window.$WowheadPower) window.$WowheadPower.refreshLinks();
  renderStatus();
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
  const itemRows = contrib.slice(0, 14).map((c) => {
    const it = ITEMS[c.i] || ["Item " + c.i, 1];
    const chance = c.e >= 1 ? `${c.e.toFixed(2)} per kill` : `${(c.e * 100).toFixed(c.e < 0.01 ? 2 : 1)}%`;
    return `<tr><td class="l"><a class="q${it[1]}" href="https://www.wowhead.com/forever/item=${c.i}" target="_blank" rel="noopener">${esc(it[0])}</a>${c.src === "skin" ? ' <span class="sub">skinning</span>' : c.src === "F" ? " " + FV : ""}</td>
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
      <p class="sub">Biggest camp: ${num(r.campN, 1)} up at once (of ${num(m.sp, 1)} across ${m.c ? `${m.c.k} camp${m.c.k > 1 ? "s" : ""}` : "the map"})${m.ss === "F" ? ", from de-duplicated WoW Forever spawn points" : m.ss === "M" ? ", from WoW Forever map spots" : ""}${m.c && m.c.x != null ? `, centred at ${m.c.x}, ${m.c.y}` : ""}. HP ${m.hs === "F" ? "recorded in WoW Forever combat logs" : m.hs === "E" ? "worked out from WoW Forever's HP multiplier for this mob" : "from Classic data"}.</p>
    </div>
    <div>
      <h4>Top drops by value</h4>
      <p class="sub">${lootNote(m)}</p>
      <table><thead><tr><th class="l">Item</th><th>Chance</th><th>Value</th><th>Per kill</th></tr></thead><tbody>${itemRows || '<tr><td class="l dim" colspan="4">No item drops recorded.</td></tr>'}</tbody></table>
      <p class="sub"><a href="https://bootybaybroker.com/forever/ah" target="_blank" rel="noopener">Check prices on Booty Bay Broker</a> · <a href="https://www.wowhead.com/forever/npc=${m.id}#drops" target="_blank" rel="noopener">Full loot table on Wowhead</a></p>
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
