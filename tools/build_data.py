"""Build docs/data/mobs.json + docs/data/items.json for the grinding-spots site.

Sources (see docs/about section of the site for credits):
  raw/forever.json.gz   forever-db master export (GPL-3.0): WoW Forever NPCs, ranks, spawns,
                        zones, dungeons, gold per kill and Forever-recorded drop rates.
  raw/cmangos.sql.gz    cMaNGOS classic-db (GPL-3.0): loot-table mechanics (groups, world-drop
                        pools, stack sizes), HP, respawn timers, vendor sell prices, BoP flags.
  raw/eg/data/wowf/*/creatures.json   EG Link output (CC BY 4.0): Forever combat-log max HP.

Run:  python tools/build_data.py
"""
import glob
import gzip
import json
import math
import os
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import sqldump  # noqa: E402

RAW = os.path.join(ROOT, "raw")
OUT = os.path.join(ROOT, "docs", "data")

MIN_LEVEL = 40          # keep mobs whose max level is >= this
MAX_LEVEL = 63
POOL_MIN_ITEMS = 12     # reference tables at least this big become shared "pools"
CLUSTER_LINK = 80.0     # yards: spawns closer than this belong to the same camp (one pull-to-pull walk)
CAMP_BUFFER = 20.0      # yards added around a camp's hull (pull radius)
FOREVER_GOLD_MIN_KILLS = 10

# Classic instance map ids -> (name, kind)
INSTANCES = {
    33: ("Shadowfang Keep", "dungeon"), 34: ("The Stockade", "dungeon"), 36: ("The Deadmines", "dungeon"),
    43: ("Wailing Caverns", "dungeon"), 47: ("Razorfen Kraul", "dungeon"), 48: ("Blackfathom Deeps", "dungeon"),
    70: ("Uldaman", "dungeon"), 90: ("Gnomeregan", "dungeon"), 109: ("Sunken Temple", "dungeon"),
    129: ("Razorfen Downs", "dungeon"), 189: ("Scarlet Monastery", "dungeon"), 209: ("Zul'Farrak", "dungeon"),
    229: ("Blackrock Spire", "dungeon"), 230: ("Blackrock Depths", "dungeon"), 289: ("Scholomance", "dungeon"),
    329: ("Stratholme", "dungeon"), 349: ("Maraudon", "dungeon"), 389: ("Ragefire Chasm", "dungeon"),
    429: ("Dire Maul", "dungeon"),
    249: ("Onyxia's Lair", "raid"), 309: ("Zul'Gurub", "raid"), 409: ("Molten Core", "raid"),
    469: ("Blackwing Lair", "raid"), 509: ("Ruins of Ahn'Qiraj", "raid"), 531: ("Temple of Ahn'Qiraj", "raid"),
    533: ("Naxxramas", "raid"),
    30: ("Alterac Valley", "bg"), 489: ("Warsong Gulch", "bg"), 529: ("Arathi Basin", "bg"),
}
CREATURE_TYPES = {1: "Beast", 2: "Dragonkin", 3: "Demon", 4: "Elemental", 5: "Giant", 6: "Undead",
                  7: "Humanoid", 8: "Critter", 9: "Mechanical", 10: "Other", 11: "Totem"}


# ----------------------------------------------------------------------------- loot expansion
class Loot:
    """Expected items per kill from cMaNGOS loot tables (vanilla loot mechanics)."""

    def __init__(self, creature_rows, reference_rows, skinning_rows):
        self.tables = {"c": defaultdict(list), "r": defaultdict(list), "s": defaultdict(list)}
        for key, rows in (("c", creature_rows), ("r", reference_rows), ("s", skinning_rows)):
            for r in rows:
                self.tables[key][r["entry"]].append(r)
        self.pools = {}       # ref id -> {item: expected count per roll}
        self._pool_busy = set()

    def _expand(self, kind, entry, mult, acc, pools_acc, depth=0):
        rows = self.tables[kind].get(entry, [])
        if depth > 6 or not rows:
            return
        groups = defaultdict(list)
        for r in rows:
            groups[r["groupid"]].append(r)
        for gid, grp in groups.items():
            if gid == 0:
                probs = [(r, max(r["ChanceOrQuestChance"], 0) / 100.0) for r in grp]
            else:
                explicit = [r for r in grp if r["ChanceOrQuestChance"] > 0]
                equal = [r for r in grp if r["ChanceOrQuestChance"] == 0]
                rest = max(0.0, 100.0 - sum(r["ChanceOrQuestChance"] for r in explicit)) / 100.0
                probs = [(r, r["ChanceOrQuestChance"] / 100.0) for r in explicit]
                if equal:
                    probs += [(r, rest / len(equal)) for r in equal]
            for r, p in probs:
                if p <= 0:
                    continue  # negative chance = quest-only drop
                m = r["mincountOrRef"]
                if m < 0:  # reference
                    ref = -m
                    rolls = max(1, r["maxcount"]) * p * mult
                    if len(self.tables["r"].get(ref, [])) >= POOL_MIN_ITEMS and pools_acc is not None:
                        self._build_pool(ref)
                        pools_acc[ref] += rolls
                    else:
                        self._expand("r", ref, rolls, acc, pools_acc, depth + 1)
                else:
                    cnt = (max(1, m) + max(1, r["maxcount"], m)) / 2.0
                    acc[r["item"]] += p * mult * cnt

    def _build_pool(self, ref):
        if ref in self.pools or ref in self._pool_busy:
            return
        self._pool_busy.add(ref)
        acc = defaultdict(float)
        self._expand("r", ref, 1.0, acc, None)
        self.pools[ref] = dict(acc)
        self._pool_busy.discard(ref)

    def creature(self, loot_id):
        acc, pools = defaultdict(float), defaultdict(float)
        if loot_id:
            self._expand("c", loot_id, 1.0, acc, pools)
        return acc, pools

    def skinning(self, skin_id):
        acc = defaultdict(float)
        if skin_id:
            self._expand("s", skin_id, 1.0, acc, None)
        return acc


# ----------------------------------------------------------------------------- geometry
def convex_hull(pts):
    pts = sorted(set(pts))
    if len(pts) <= 2:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def hull_area_perimeter(h):
    if len(h) < 2:
        return 0.0, 0.0
    if len(h) == 2:
        return 0.0, 2 * math.dist(h[0], h[1])
    a = 0.0
    per = 0.0
    for i in range(len(h)):
        x1, y1 = h[i]
        x2, y2 = h[(i + 1) % len(h)]
        a += x1 * y2 - x2 * y1
        per += math.dist(h[i], h[(i + 1) % len(h)])
    return abs(a) / 2.0, per


def clusters(points, link):
    """Single-linkage clustering via grid buckets. points: list of (x, y)."""
    n = len(points)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    grid = defaultdict(list)
    for i, (x, y) in enumerate(points):
        grid[(int(x // link), int(y // link))].append(i)
    for (gx, gy), idxs in grid.items():
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for j in grid.get((gx + dx, gy + dy), []):
                    for i in idxs:
                        if i < j and math.dist(points[i], points[j]) <= link:
                            parent[find(i)] = find(j)
    out = defaultdict(list)
    for i in range(n):
        out[find(i)].append(points[i])
    return sorted(out.values(), key=len, reverse=True)


def camp_stats(points):
    """Best camp (largest cluster): spawn count, buffered area (yd^2), centre."""
    if not points:
        return None
    best = clusters(points, CLUSTER_LINK)[0]
    h = convex_hull(best)
    area, per = hull_area_perimeter(h)
    r = CAMP_BUFFER
    area = area + per * r + math.pi * r * r
    cx = sum(p[0] for p in best) / len(best)
    cy = sum(p[1] for p in best) / len(best)
    return {"n": len(best), "area": round(area), "cx": cx, "cy": cy, "clusters": len(clusters(points, CLUSTER_LINK))}


# ----------------------------------------------------------------------------- main
def main():
    print("reading forever-db ...")
    fdb = json.load(gzip.open(os.path.join(RAW, "forever.json.gz"), "rt", encoding="utf-8"))
    print("reading cMaNGOS ...")
    cm = sqldump.read_tables(os.path.join(RAW, "cmangos.sql.gz"), [
        "creature_template", "creature", "item_template", "creature_loot_template",
        "reference_loot_template", "skinning_loot_template"])
    ctpl = {r["Entry"]: r for r in cm["creature_template"]}
    citem = {r["entry"]: r for r in cm["item_template"]}
    cspawns = defaultdict(list)
    for r in cm["creature"]:
        cspawns[r["id"]].append(r)
    loot = Loot(cm["creature_loot_template"], cm["reference_loot_template"], cm["skinning_loot_template"])

    print("reading EG Link combat-log HP ...")
    eg_hp = defaultdict(list)  # npc -> [hp values]
    for f in glob.glob(os.path.join(RAW, "eg", "data", "wowf", "*", "creatures.json")):
        for k, v in json.load(open(f, encoding="utf-8"))["creatures"].items():
            for lvl, vals in v.get("combatLog", {}).get("maxHealth", {}).items():
                eg_hp[int(k)].extend(int(x) for x in vals if x)

    # forever-db drop table: item -> [[npc, chance/10000]] ; invert for mobs we keep
    fdrops = defaultdict(dict)
    for item, lst in fdb["drop"].items():
        for npc, ch in lst:
            if ch:
                fdrops[npc][int(item)] = ch / 10000.0
    fskin = defaultdict(dict)
    for item, lst in fdb.get("skin", {}).items():
        for npc, ch in lst:
            if ch:
                fskin[npc][int(item)] = ch / 10000.0

    umap = fdb.get("umap", {})
    # uiMap world bounds: [uiMap, continent, area, ..., minX, minY, minZ, maxX, maxY, maxZ]
    bounds = [v for v in fdb.get("umaa", {}).values()]

    def to_map(cont, x, y, prefer=None):
        """World yards -> (uiMap, map% x, map% y) using the zone whose bounds hold the point."""
        cands = []
        for b in bounds:
            if b[1] != cont:
                continue
            minx, miny, maxx, maxy = b[7], b[8], b[10], b[11]
            if minx <= x <= maxx and miny <= y <= maxy:
                cands.append(((0 if str(b[0]) == prefer else 1, (maxx - minx) * (maxy - miny)), b))
        if not cands:
            return None
        b = min(cands, key=lambda c: c[0])[1]
        minx, miny, maxx, maxy = b[7], b[8], b[10], b[11]
        return b[0], round(100 * (maxy - y) / (maxy - miny), 1), round(100 * (maxx - x) / (maxx - minx), 1)
    dng = fdb.get("dng", {})
    ind = fdb.get("ind", {})

    mobs = []
    used_items = set()
    used_pools = set()
    for sid, n in fdb["npc"].items():
        npc = int(sid)
        name, sub, lmin, lmax, rank = (n + [None] * 5)[:5]
        lmin = lmin or 0
        lmax = lmax or lmin
        if not name or lmax < MIN_LEVEL or lmin > MAX_LEVEL:
            continue
        if fdb.get("nfac", {}).get(sid) == "AH":
            continue  # friendly to everyone
        t = ctpl.get(npc)
        ctype = CREATURE_TYPES.get(t["CreatureType"], "Other") if t else None
        if ctype in ("Critter", "Totem"):
            continue
        # ---- spawns (forever-db Forever positions first, cMaNGOS fallback)
        pts_by_map = defaultdict(list)
        for chunk in fdb["spw"].get("c" + sid, []):
            m, coords = chunk[0], chunk[1:]
            for i in range(0, len(coords) - 1, 2):
                pts_by_map[m].append((coords[i], coords[i + 1]))
        if not pts_by_map:
            for r in cspawns.get(npc, []):
                pts_by_map[r["map"]].append((r["position_x"], r["position_y"]))
        if not pts_by_map and "c" + sid not in ind:
            continue
        main_map = max(pts_by_map, key=lambda m: len(pts_by_map[m])) if pts_by_map else None
        spawns_total = sum(len(v) for v in pts_by_map.values())
        camp = camp_stats(pts_by_map[main_map]) if main_map is not None else None

        inst = INSTANCES.get(main_map) if main_map is not None else None
        if inst is None and "c" + sid in ind:
            area_id = str(ind["c" + sid][0])
            if area_id in dng:
                inst = (dng[area_id][0], "dungeon")
        if inst and inst[1] == "bg":
            continue

        # zone name from Forever map spots
        zone = None
        best = None
        spz = fdb.get("spz", {}).get("c" + sid)
        if spz:
            best = max(spz, key=lambda k: len(spz[k]))
            zone = (umap.get(best) or [None])[0]
        loc = to_map(main_map, camp["cx"], camp["cy"], best) if camp and main_map in (0, 1) else None
        if loc and not zone:
            zone = (umap.get(str(loc[0])) or [None])[0]
        if inst:
            zone = inst[0]

        # ---- respawn (cMaNGOS)
        resp = [((r["spawntimesecsmin"] or 0) + (r["spawntimesecsmax"] or 0)) / 2 for r in cspawns.get(npc, [])]
        resp = [x for x in resp if x > 0]
        respawn = round(sorted(resp)[len(resp) // 2]) if resp else None

        # ---- HP
        hp, hp_src = None, None
        if eg_hp.get(npc):
            vals = sorted(eg_hp[npc])
            hp, hp_src = vals[len(vals) // 2], "F"
        elif t and t["MinLevelHealth"]:
            hp, hp_src = round((t["MinLevelHealth"] + t["MaxLevelHealth"]) / 2), "C"

        # ---- gold
        gold, gold_src, gold_n = 0, None, 0
        g = fdb.get("gold", {}).get(sid)
        if g and g[0] and (g[3] or 0) >= FOREVER_GOLD_MIN_KILLS:
            gold, gold_src, gold_n = g[0], "F", g[3]
        elif t and (t["MinLootGold"] or t["MaxLootGold"]):
            gold, gold_src = round((t["MinLootGold"] + t["MaxLootGold"]) / 2), "C"
        elif g and g[0]:
            gold, gold_src, gold_n = g[0], "F", g[3] or 0

        # ---- drops
        acc, pools = loot.creature(t["LootId"] if t else 0)
        pooled_items = set()
        for ref in pools:
            pooled_items.update(loot.pools.get(ref, {}))
        drops = {}
        for item, e in acc.items():
            drops[item] = [e, "C"]
        for item, ch in fdrops.get(npc, {}).items():
            if item in pooled_items and item not in acc:
                continue  # world-drop pool item: keep pool math, ignore small-sample spikes
            cnt = 1.0
            if item in drops and drops[item][0] > 0:
                # keep cMaNGOS stack size, replace chance with forever-db's
                base_rows = [r for r in loot.tables["c"].get(t["LootId"] if t else 0, []) if r["item"] == item]
                if base_rows:
                    r = base_rows[0]
                    cnt = (max(1, r["mincountOrRef"]) + max(1, r["maxcount"], r["mincountOrRef"])) / 2.0
            drops[item] = [ch * cnt, "F"]
        skin = dict(loot.skinning(t["SkinningLootId"] if t else 0))
        for item, ch in fskin.get(npc, {}).items():
            skin[item] = ch

        drops = {i: v for i, v in drops.items() if v[0] >= 0.0005}
        if not drops and not gold and not pools:
            continue
        used_items.update(drops)
        used_items.update(skin)
        used_pools.update(pools)

        rec = {
            "id": npc, "n": name, "l": [lmin, lmax], "r": rank or 0,
            "t": ctype or "", "f": fdb.get("nfac", {}).get(sid, ""),
            "z": zone or "", "i": inst[1] if inst else "",
            "hp": hp, "hs": hp_src, "g": gold, "gs": gold_src, "gn": gold_n,
            "d": [[i, round(v[0], 5), v[1]] for i, v in sorted(drops.items(), key=lambda kv: -kv[1][0])],
            "p": [[ref, round(rolls, 5)] for ref, rolls in pools.items()],
            "s": [[i, round(c, 4)] for i, c in skin.items()],
            "sp": spawns_total, "rs": respawn,
        }
        if camp:
            rec["c"] = {"n": camp["n"], "a": camp["area"], "k": camp["clusters"]}
            if loc:  # camp centre in map % (like in-game / Wowhead coordinates)
                rec["c"]["x"], rec["c"]["y"] = loc[1], loc[2]
        mobs.append(rec)

    # pools: keep only used ones, and their items
    pools_out = {}
    for ref in used_pools:
        p = loot.pools.get(ref, {})
        pools_out[ref] = [[i, round(e, 6)] for i, e in p.items() if e > 0]
        used_items.update(i for i, _ in pools_out[ref])

    # ---- items
    fitem = fdb["item"]
    items = {}
    for i in sorted(used_items):
        f = fitem.get(str(i))
        c = citem.get(i)
        name = (f[0] if f else None) or (c["name"] if c else None)
        if not name:
            continue
        quality = f[1] if f and f[1] is not None else (c["Quality"] if c else 1)
        sell = c["SellPrice"] if c else None
        bop = 1 if c and c["bonding"] == 1 else 0
        klass = f[4] if f and len(f) > 4 and f[4] is not None else (c["class"] if c else None)
        items[i] = [name, quality, sell, bop, klass]

    os.makedirs(OUT, exist_ok=True)
    meta = {
        "built": fdb.get("meta", {}).get("build"),
        "mobs": len(mobs), "items": len(items), "pools": len(pools_out),
    }
    with open(os.path.join(OUT, "mobs.json"), "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "mobs": mobs, "pools": pools_out}, f, separators=(",", ":"))
    with open(os.path.join(OUT, "items.json"), "w", encoding="utf-8") as f:
        json.dump(items, f, separators=(",", ":"))
    print(json.dumps(meta))


if __name__ == "__main__":
    main()
