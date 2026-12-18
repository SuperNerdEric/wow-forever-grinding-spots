"""Build docs/data/mobs.json + docs/data/items.json for the grinding-spots site.

Sources (see docs/about section of the site for credits):
  raw/forever.json.gz   forever-db master export (GPL-3.0): WoW Forever NPCs, ranks, spawns,
                        zones, dungeons, gold per kill and Forever-recorded drop rates.
  raw/cmangos.sql.gz    cMaNGOS classic-db (GPL-3.0): loot-table mechanics (groups, world-drop
                        pools, stack sizes), HP, respawn timers, vendor sell prices, BoP flags.
  raw/vmangos.sql.gz    VMaNGOS world database (GPL-2.0+): second, independent emulator loot table;
                        drop rates and coin are the average of cMaNGOS and VMaNGOS.
  raw/eg/data/wowf/*/   EG Link output (CC BY 4.0): Forever combat-log max HP and real Forever loot
                        counts; every drop rate and coin value is blended toward them by kill count.
  raw/adt/              WoW Classic Era map tiles (via wago.tools, cached): water surface heights,
                        to tell which spawn points are under water (tools/liquid.py).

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
import liquid  # noqa: E402
import sqldump  # noqa: E402

RAW = os.path.join(ROOT, "raw")
OUT = os.path.join(ROOT, "docs", "data")
WOWHEAD = os.path.join(ROOT, "sources", "wowhead_drops.json.gz")  # optional, see sources/README.md
WH_FULL = 1000  # Wowhead kills from which a mob's recorded world drops replace the world-drop pools

MIN_LEVEL = 40          # keep mobs whose max level is >= this
MAX_LEVEL = 63
POOL_MIN_ITEMS = 12     # reference tables at least this big become shared "pools"
CLUSTER_LINK = 80.0     # yards: spawns closer than this belong to the same camp (one pull-to-pull walk)
CAMP_BUFFER = 20.0      # yards added around a camp's hull (pull radius)
SPOT_RADII = [30, 45, 60, 80, 100, 125, 150]  # yards: candidate radii for mixed spots
SPOT_CELL = 60.0        # yards: one candidate spot centre per grid cell with spawns
SPOT_MIN_MOBS = 5       # skip candidates with fewer mobs up within the largest radius
PRIOR_KILLS = 20        # emulator rates count like this many kills when blending with Forever counts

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

    def __init__(self, creature_rows, reference_rows, skinning_rows, item_rows=()):
        self.tables = {"c": defaultdict(list), "r": defaultdict(list), "s": defaultdict(list), "i": defaultdict(list)}
        for key, rows in (("c", creature_rows), ("r", reference_rows), ("s", skinning_rows), ("i", item_rows)):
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

    def container(self, item_id):
        """Expected items from opening one container (Oozing Bag ...), or None if it has no loot table."""
        if item_id not in self.tables["i"]:
            return None
        acc = defaultdict(float)
        self._expand("i", item_id, 1.0, acc, None)
        return acc

    def skinning(self, skin_id):
        acc = defaultdict(float)
        if skin_id:
            self._expand("s", skin_id, 1.0, acc, None)
        return acc


# ----------------------------------------------------------------------------- world drops
PEERS_MIN = 5  # Classic mobs needed before their average world-drop rolls are used


def rank_group(rank):
    return {1: "e", 2: "re", 3: "b", 4: "r"}.get(rank, "n")  # rares' tables have high-chance blue pools


def borrow_world_drops(mobs, all_pools, used_pools):
    """Give WoW Forever-only mobs (no emulator loot table) the world-drop pools of Classic mobs like them.

    Random world drops (greens, blues, cloth, potions) are about half a level-60 mob's vendor value, and
    a few hundred recorded kills only ever catch a handful of them. Peers are Classic mobs at the same
    max level, creature type and rank group, in the open world only (instance loot tables carry their
    own trash and boss pools, so Forever-only instance mobs are left alone); each pool's rolls are
    averaged over all peers, counting 0 for peers without it. With too few peers, widen to any type, then +-1 and +-2 levels. World-drop
    items already in a mob's direct drops are removed so they aren't counted twice."""
    peers = defaultdict(list)
    for m in mobs:
        if m["em"] and not m["i"]:
            g = rank_group(m["r"])
            peers[(m["l"][1], m["t"], g)].append(m)
            peers[(m["l"][1], None, g)].append(m)
    for m in mobs:
        if m["em"] or m["i"] or m["wf"]:  # 1,000+ Wowhead kills already show the world drops
            continue
        lvl, g = m["l"][1], rank_group(m["r"])
        group = None
        for key in [(lvl, m["t"], g), (lvl, None, g)] + [(lvl + d, None, g) for d in (-1, 1, -2, 2)]:
            if len(peers.get(key, [])) >= PEERS_MIN:
                group = peers[key]
                break
        if not group:
            continue
        rolls = defaultdict(float)
        for p in group:
            for ref, r in p["p"]:
                rolls[ref] += r / len(group)
        m["p"] = [[ref, round(r, 5)] for ref, r in sorted(rolls.items()) if round(r, 5) > 0]
        used_pools.update(ref for ref, _ in m["p"])
        pooled = {i for ref, _ in m["p"] for i in all_pools.get(ref, {})}
        m["d"] = [x for x in m["d"] if x[0] not in pooled]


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


def camp_stats(spawns):
    """Best camp. spawns: [(x, y, weight, respawn)], weight = chance this spawn point holds this mob.

    Returns expected mobs up at once in the biggest camp (sum of weights), its buffered area (yd^2),
    centre, the weighted respawn time and how many camps there are."""
    if not spawns:
        return None
    w_at = defaultdict(float)
    resp_at = {}
    for x, y, w, rs in spawns:
        w_at[(x, y)] += w
        resp_at[(x, y)] = rs
    cl = clusters(list(w_at), CLUSTER_LINK)
    best = max(cl, key=lambda c: sum(w_at[p] for p in c))
    n = sum(w_at[p] for p in best)
    h = convex_hull(best)
    area, per = hull_area_perimeter(h)
    r = CAMP_BUFFER
    area = area + per * r + math.pi * r * r
    cx = sum(p[0] for p in best) / len(best)
    cy = sum(p[1] for p in best) / len(best)
    rs = [(resp_at[p], w_at[p]) for p in best if resp_at[p]]
    resp = sum(a * b for a, b in rs) / sum(b for _, b in rs) if rs else None
    return {"n": n, "area": round(area), "cx": cx, "cy": cy, "resp": resp, "clusters": len(cl), "points": len(best)}


def shared_spawn_groups(fdb, ctpl, cspawns):
    """Mobs that share their spawn points in WoW Forever: {npc: (member npcs, ...)}.

    forever-db gives every mob of a mixed camp the same spawn list when its points can spawn either
    mob (Warpwood Moss Flayer / Shredder, Ember Worg / Venomtip Scorpid ...). cMaNGOS often fixes
    each of those points to one mob instead, which puts a mob only in part of its real range. Only
    open-world normal and elite mobs with cMaNGOS spawns are grouped; rares keep their own spawns."""
    by_list = defaultdict(list)
    for sid, n in fdb["npc"].items():
        npc = int(sid)
        spw = fdb["spw"].get("c" + sid)
        t = ctpl.get(npc)
        if not spw or not cspawns.get(npc) or (n + [None] * 5)[4] not in (0, 1, None) or (t and t["Rank"] not in (0, 1)):
            continue
        if any(m in INSTANCES for m, *_ in cspawns[npc]):
            continue  # dungeon and raid packs are fixed
        by_list[json.dumps(spw)].append(npc)
    return {npc: tuple(g) for g in by_list.values() if len(g) > 1 for npc in g}


def shared_spawns(group, cspawns):
    """Every cMaNGOS point of the group's mobs, each held by each member 1/len(group) of the time."""
    tot, resp = defaultdict(float), {}
    for npc in group:
        for m, x, y, w, rs in cspawns.get(npc, []):
            k = (m, round(x, 1), round(y, 1))
            tot[k] += w
            resp[k] = rs
    return [(m, x, y, min(1.0, w) / len(group), resp[(m, x, y)]) for (m, x, y), w in tot.items()]


def build_spots(spot_pts, to_map, umap, mob_umap):
    """Candidate mixed spots: discs of several radii around each SPOT_CELL grid cell's spawn centroid.

    The page picks each candidate's radius with the gold/hour model (the smallest radius that gets
    95% of the best) and drops candidates overlapping a better one, so no fixed distance decides
    which mobs share a spot. Per candidate: centre (world yd and map %), zone, buffered hull area
    per radius and, flattened, [npc, first radius index that holds it, mobs up from that ring]."""
    zones, zone_ix, out = [], {}, []
    rmax = SPOT_RADII[-1]
    for m, pts in spot_pts.items():
        grid = defaultdict(list)
        for p in pts:
            grid[(int(p[0] // rmax), int(p[1] // rmax))].append(p)
        cells = defaultdict(list)
        for p in pts:
            cells[(int(p[0] // SPOT_CELL), int(p[1] // SPOT_CELL))].append(p)
        for cell in cells.values():
            wsum = sum(p[3] for p in cell)
            cx = sum(p[0] * p[3] for p in cell) / wsum
            cy = sum(p[1] * p[3] for p in cell) / wsum
            gx, gy = int(cx // rmax), int(cy // rmax)
            near = []
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for p in grid.get((gx + dx, gy + dy), []):
                        d = math.dist((cx, cy), p[:2])
                        if d <= rmax:
                            near.append((d, p))
            if sum(p[3] for _, p in near) < SPOT_MIN_MOBS:
                continue
            near.sort(key=lambda t: t[0])
            areas, ring = [], defaultdict(float)
            for ri, r in enumerate(SPOT_RADII):
                inside = [p for d, p in near if d <= r]
                h = convex_hull([p[:2] for p in inside])
                a, per = hull_area_perimeter(h)
                areas.append(round(a + per * CAMP_BUFFER + math.pi * CAMP_BUFFER ** 2) if inside else 0)
                lo = SPOT_RADII[ri - 1] if ri else -1
                for d, p in near:
                    if lo < d <= r:
                        ring[(p[2], ri)] += p[3]
            # Zone maps overlap at their edges (Mount Hyjal's covers the north of Felwood): use the
            # map most of the nearby mobs are seen on in WoW Forever, when it holds the centre.
            vote = defaultdict(float)
            for d, p in near:
                if d <= SPOT_RADII[2] and p[2] in mob_umap:
                    vote[mob_umap[p[2]]] += p[3]
            loc = to_map(m, cx, cy, max(vote, key=vote.get) if vote else None)
            zone = (umap.get(str(loc[0])) or [""])[0] if loc else ""
            if zone not in zone_ix:
                zone_ix[zone] = len(zones)
                zones.append(zone)
            comp = []
            for (npc, ri), n in sorted(ring.items()):
                if n >= 0.005:
                    comp += [npc, ri, round(n, 2) if n < 1 else round(n, 1)]
            # [map, x, y, zone index, map% x, map% y, areas per radius, composition]
            out.append([m, round(cx), round(cy), zone_ix[zone], loc[1] if loc else None, loc[2] if loc else None,
                        areas, comp])
    return {"zones": zones, "spots": out}


def dedupe(points, radius):
    """Merge points closer than `radius` (several sources list the same spawn with slightly different coords)."""
    kept = []
    grid = defaultdict(list)
    for x, y in points:
        gx, gy = int(x // radius), int(y // radius)
        if any(math.dist((x, y), q) < radius for dx in (-1, 0, 1) for dy in (-1, 0, 1) for q in grid[(gx + dx, gy + dy)]):
            continue
        grid[(gx, gy)].append((x, y))
        kept.append((x, y))
    return kept


def spawn_weights(cm):
    """cMaNGOS spawns -> {entry: [(map, x, y, weight, respawn_s)]}.

    weight = expected share of time the spawn point holds that entry, from:
      creature_spawn_entry   one spawn point randomly picks one of several entries
      pool_* tables          only max_limit of a pool's spawns are up at once (rares, rotating spawns)
      spawn_group*           MaxCount of a group's spawns up at once; random entries per group
    """
    spawn_entry = defaultdict(list)
    for r in cm["creature_spawn_entry"]:
        spawn_entry[r["guid"]].append(r["entry"])
    # pools
    limit = {r["entry"]: r["max_limit"] for r in cm["pool_template"]}
    pool_of = {r["guid"]: r["pool_entry"] for r in cm["pool_creature"]}
    tpl_pool = {r["id"]: r["pool_entry"] for r in cm["pool_creature_template"]}
    mother = {r["pool_id"]: r["mother_pool"] for r in cm["pool_pool"]}
    # spawn groups
    grp_of = {r["Guid"]: r["Id"] for r in cm["spawn_group_spawn"]}
    grp_max = {r["Id"]: r["MaxCount"] for r in cm["spawn_group"]}
    grp_entries = defaultdict(list)
    for r in cm["spawn_group_entry"]:
        grp_entries[r["Id"]].append(r)

    def candidates(r):
        g = r["guid"]
        if g in spawn_entry:
            ents = spawn_entry[g]
            return [(e, 1.0 / len(ents)) for e in ents]
        if r["id"]:
            return [(r["id"], 1.0)]
        gid = grp_of.get(g)
        if gid in grp_entries:
            ents = grp_entries[gid]
            explicit = [e for e in ents if e["Chance"] > 0]
            rest = max(0.0, 100 - sum(e["Chance"] for e in explicit)) / 100
            eq = [e for e in ents if e["Chance"] <= 0]
            out = [(e["Entry"], e["Chance"] / 100) for e in explicit]
            out += [(e["Entry"], rest / len(eq)) for e in eq] if eq else []
            return out
        return []

    rows = cm["creature"]
    cands = {r["guid"]: candidates(r) for r in rows}
    # members of each pool (template pools: every spawn of that entry)
    members = defaultdict(set)
    guid_pool = {}
    for r in rows:
        g = r["guid"]
        pid = pool_of.get(g)
        if pid is None:
            for e, _ in cands[g]:
                if e in tpl_pool:
                    pid = tpl_pool[e]
                    break
        if pid is not None:
            guid_pool[g] = pid
            members[pid].add(g)
    children = defaultdict(set)
    for c, m in mother.items():
        children[m].add(c)

    def pool_factor(pid, depth=0):
        if pid is None or depth > 5:
            return 1.0
        n = len(members[pid]) or len(children[pid]) or 1
        lim = limit.get(pid, 0)
        f = min(1.0, lim / n) if lim and lim > 0 else 1.0
        if pid in mother:
            m = mother[pid]
            nm = len(children[m]) or 1
            lm = limit.get(m, 0)
            f *= min(1.0, lm / nm) if lm and lm > 0 else 1.0
            f *= pool_factor(mother.get(m), depth + 1) if m in mother else 1.0
        return f
    grp_size = defaultdict(int)
    for g, gid in grp_of.items():
        grp_size[gid] += 1

    out = defaultdict(list)
    for r in rows:
        g = r["guid"]
        f = pool_factor(guid_pool.get(g))
        gid = grp_of.get(g)
        if gid is not None and grp_max.get(gid, 0) > 0:
            f *= min(1.0, grp_max[gid] / max(1, grp_size[gid]))
        rs = ((r["spawntimesecsmin"] or 0) + (r["spawntimesecsmax"] or 0)) / 2 or None
        for e, pe in cands[g]:
            if pe * f > 0:
                out[e].append((r["map"], r["position_x"], r["position_y"], pe * f, rs))
    return out


# ----------------------------------------------------------------------------- main
def main():
    print("reading forever-db ...")
    fdb = json.load(gzip.open(os.path.join(RAW, "forever.json.gz"), "rt", encoding="utf-8"))
    print("reading cMaNGOS ...")
    cm = sqldump.read_tables(os.path.join(RAW, "cmangos.sql.gz"), [
        "creature_template", "creature", "item_template", "creature_loot_template", "item_loot_template",
        "reference_loot_template", "skinning_loot_template", "creature_spawn_entry", "pool_creature",
        "pool_creature_template", "pool_template", "pool_pool", "spawn_group", "spawn_group_spawn",
        "spawn_group_entry"])
    ctpl = {r["Entry"]: r for r in cm["creature_template"]}
    citem = {r["entry"]: r for r in cm["item_template"]}
    cspawns = spawn_weights(cm)
    spawn_z = {(r["map"], round(r["position_x"], 1), round(r["position_y"], 1)): r["position_z"]
               for r in cm["creature"]}
    loot = Loot(cm["creature_loot_template"], cm["reference_loot_template"], cm["skinning_loot_template"],
                cm["item_loot_template"])

    print("reading VMaNGOS ...")
    vm = sqldump.read_tables(os.path.join(RAW, "vmangos.sql.gz"), [
        "creature_template", "creature_loot_template", "reference_loot_template", "skinning_loot_template",
        "item_loot_template"])

    def patch_ok(rows):  # VMaNGOS keeps every patch's version; take patch 1.12 (10)
        return [r for r in rows if r.get("patch_min", 0) <= 10 <= r.get("patch_max", 10)]
    vtpl = {}
    for r in vm["creature_template"]:
        if r["patch"] <= 10 and (r["entry"] not in vtpl or r["patch"] > vtpl[r["entry"]]["patch"]):
            vtpl[r["entry"]] = r
    vloot = Loot(patch_ok(vm["creature_loot_template"]), patch_ok(vm["reference_loot_template"]),
                 patch_ok(vm["skinning_loot_template"]), patch_ok(vm["item_loot_template"]))
    del vm

    print("reading EG Link Forever loot ...")
    eg_win = defaultdict(int)                          # npc -> loot windows
    eg_qty = defaultdict(lambda: defaultdict(int))     # npc -> item -> quantity looted
    eg_kill = defaultdict(lambda: [0, 0, 0])           # npc -> deaths, empty, unknown (solo keys)
    for f in glob.glob(os.path.join(RAW, "eg", "data", "wowf", "*", "loot.json")):
        d = json.load(open(f, encoding="utf-8"))
        for key, v in d.get("sources", {}).items():
            if not key.startswith("npc:") or "|spell" in key:
                continue
            npc = int(key.split("|")[0][4:])
            eg_win[npc] += v.get("windows", 0)
            for i, it in v.get("items", {}).items():
                if not it.get("quest"):
                    eg_qty[npc][int(i)] += it.get("quantity", it.get("drops", 0))
        for key, v in d.get("kills", {}).items():
            if key.startswith("npc:") and "|spell" not in key and "|group" not in key:
                k = eg_kill[int(key.split("|")[0][4:])]
                k[0] += v.get("deaths", 0); k[1] += v.get("empty", 0); k[2] += v.get("unknown", 0)

    print("reading EG Link combat-log HP ...")
    eg_hp = defaultdict(list)  # npc -> [hp values]
    eg_cls = defaultdict(set)
    for f in glob.glob(os.path.join(RAW, "eg", "data", "wowf", "*", "creatures.json")):
        for k, v in json.load(open(f, encoding="utf-8"))["creatures"].items():
            eg_cls[int(k)].update(v.get("classifications", []))
            for lvl, vals in v.get("combatLog", {}).get("maxHealth", {}).items():
                eg_hp[int(k)].extend(int(x) for x in vals if x)
    # Forever max HP = base HP for the level x the creature's hpMultiplier. Learn the base per level
    # from mobs with both, so mobs never seen in a combat log (most of Mount Hyjal) still get HP.
    eg_mult, eg_type = {}, {}  # (creature type: same ids as cMaNGOS, used for mobs cMaNGOS lacks)
    for f in sorted(glob.glob(os.path.join(RAW, "eg", "data", "wowf", "*", "creature_details.enUS.json"))):
        for k, v in json.load(open(f, encoding="utf-8"))["creatures"].items():
            if v.get("hpMultiplier"):
                eg_mult[int(k)] = v["hpMultiplier"]
            if v.get("type"):
                eg_type[int(k)] = v["type"]
    lvl_base = defaultdict(list)
    for f in glob.glob(os.path.join(RAW, "eg", "data", "wowf", "*", "creatures.json")):
        for k, v in json.load(open(f, encoding="utf-8"))["creatures"].items():
            mult = eg_mult.get(int(k))
            for lvl, vals in v.get("combatLog", {}).get("maxHealth", {}).items():
                vals = [int(x) for x in vals if x]
                if mult and vals:
                    lvl_base[int(lvl)].append(sorted(vals)[len(vals) // 2] / mult)
    lvl_base = {l: sorted(v)[len(v) // 2] for l, v in lvl_base.items() if len(v) >= 3}

    # forever-db drop table: item -> [[npc, chance/10000]] ; invert for mobs we keep
    fdrops = defaultdict(dict)
    fdrops_all = defaultdict(dict)  # including 0 = "drops here, rate unknown" (raw chance per 10000)
    for item, lst in fdb["drop"].items():
        for npc, ch in lst:
            fdrops_all[npc][int(item)] = ch
            if ch:
                fdrops[npc][int(item)] = ch / 10000.0
    fskin = defaultdict(dict)
    for item, lst in fdb.get("skin", {}).items():
        for npc, ch in lst:
            if ch:
                fskin[npc][int(item)] = ch / 10000.0

    # Wowhead's WoW Forever loot tables, used with permission (sources/README.md). Optional: without the
    # file the build uses the open sources only.
    # npc -> {"drops"/"skinning": (kills, {item: (quantity looted, out of how many kills)})}
    wh = {}
    if os.path.exists(WOWHEAD):
        print("reading Wowhead loot tables ...")
        whf = json.load(gzip.open(WOWHEAD, "rt", encoding="utf-8"))
        for sid_, tables in whf["npc"].items():
            wh[int(sid_)] = {t: (v["kills"], {i: (n * (lo + hi) / 2, of) for i, n, of, lo, hi in v["items"] if of})
                             for t, v in tables.items() if v["kills"]}
        wh_items = whf.get("item", {})
    else:
        wh_items = {}

    umap = fdb.get("umap", {})
    # uiMap world bounds: [uiMap, continent, area, ..., minX, minY, minZ, maxX, maxY, maxZ]
    bounds = [v for v in fdb.get("umaa", {}).values()]
    bounds_by_map = {str(b[0]): b for b in bounds}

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

    all_pools = {}
    shared = shared_spawn_groups(fdb, ctpl, cspawns)
    spot_pts = defaultdict(list)  # map -> [(x, y, npc, weight)] for mixed spots
    mob_umap = {}  # npc -> uiMap holding most of its WoW Forever map spots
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
        ctype = CREATURE_TYPES.get(t["CreatureType"] if t else eg_type.get(npc), "Other") \
            if t or npc in eg_type else None
        if ctype in ("Critter", "Totem"):
            continue
        # ---- rank: take the rarer label when sources disagree (forever-db, cMaNGOS, Forever recordings)
        rank = rank or 0
        if rank == 0 and t and t["Rank"]:
            rank = t["Rank"]
        cls = eg_cls.get(npc, set())
        if rank in (0, 1) and "rareelite" in cls:
            rank = 2
        elif rank == 0 and "rare" in cls:
            rank = 4
        elif rank == 0 and "elite" in cls and "normal" not in cls:
            rank = 1

        # ---- spawns: cMaNGOS spawn points weighted by how often each is up (pools, shared spawn
        # points, spawn groups). forever-db's merged list repeats one spawn from several sources, so it
        # is only used, de-duplicated, for mobs cMaNGOS doesn't have (WoW Forever additions). Where
        # forever-db shows several mobs sharing one spawn list, they share all their cMaNGOS points.
        sp_by_map = defaultdict(list)  # map -> [(x, y, weight, respawn)]
        src_spawn = "C"
        group = shared.get(npc) if rank in (0, 1) else None
        own = shared_spawns(group, cspawns) if group else cspawns.get(npc, [])
        for m, x, y, w, rs in own:
            sp_by_map[m].append((x, y, w, rs))
        # ---- under water: share of the mob's open-world spawns (weighted) at least 2 yd under water
        wet = [(w, liquid.submerged(m, x, y, spawn_z[k]))
               for m, x, y, w, _ in own
               if m in liquid.WDT and (k := (m, round(x, 1), round(y, 1))) in spawn_z]
        uw = sum(w for w, s in wet if s) / sum(w for w, _ in wet) if wet and sum(w for w, _ in wet) else None
        if not sp_by_map:
            src_spawn = "F"
            pts = defaultdict(list)
            for chunk in fdb["spw"].get("c" + sid, []):
                m, coords = chunk[0], chunk[1:]
                for i in range(0, len(coords) - 1, 2):
                    pts[m].append((coords[i], coords[i + 1]))
            for m, lst in pts.items():
                sp_by_map[m] = [(x, y, 1.0, None) for x, y in dedupe(lst, 25.0)]
        if not sp_by_map:
            # Some WoW Forever additions (all of Mount Hyjal) only have map spots: x%, y% x 10 per
            # uiMap. Turn them back into world yards with the uiMap's bounds (median error ~1.5 yd
            # against mobs that have both).
            src_spawn = "M"
            pts = defaultdict(list)
            for um, coords in (fdb.get("spz", {}).get("c" + sid) or {}).items():
                b = bounds_by_map.get(um)
                if not b:
                    continue
                minx, miny, maxx, maxy = b[7], b[8], b[10], b[11]
                for i in range(0, len(coords) - 1, 2):
                    px, py = coords[i] / 1000.0, coords[i + 1] / 1000.0
                    pts[b[1]].append((maxx - py * (maxx - minx), maxy - px * (maxy - miny)))
            for m, lst in pts.items():
                sp_by_map[m] = [(x, y, 1.0, None) for x, y in dedupe(lst, 25.0)]
        if rank in (2, 4) or rank == 3:
            # rares and bosses: one up at a time however many spawn points they rotate through
            for m, lst in sp_by_map.items():
                tot = sum(w for _, _, w, _ in lst) or 1
                sp_by_map[m] = [(x, y, w / tot, rs) for x, y, w, rs in lst]
            if len(sp_by_map) > 1:
                tot = sum(sum(w for _, _, w, _ in l) for l in sp_by_map.values())
                sp_by_map = {m: [(x, y, w / tot, rs) for x, y, w, rs in l] for m, l in sp_by_map.items()}
        if not sp_by_map and "c" + sid not in ind:
            continue
        main_map = max(sp_by_map, key=lambda m: sum(w for _, _, w, _ in sp_by_map[m])) if sp_by_map else None
        spawns_total = sum(w for l in sp_by_map.values() for _, _, w, _ in l)
        camp = camp_stats(sp_by_map[main_map]) if main_map is not None else None
        on_map = sum(w for _, _, w, _ in sp_by_map[main_map]) if main_map is not None else 0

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
        resp = sorted(rs for l in sp_by_map.values() for _, _, _, rs in l if rs)
        respawn = round(camp["resp"]) if camp and camp["resp"] else (round(resp[len(resp) // 2]) if resp else None)

        # ---- HP
        hp, hp_src = None, None
        if eg_hp.get(npc):
            vals = sorted(eg_hp[npc])
            hp, hp_src = vals[len(vals) // 2], "F"
        elif t and t["MinLevelHealth"]:
            hp, hp_src = round((t["MinLevelHealth"] + t["MaxLevelHealth"]) / 2), "C"
        elif npc in eg_mult and lmin in lvl_base and lmax in lvl_base:
            hp, hp_src = round((lvl_base[lmin] + lvl_base[lmax]) / 2 * eg_mult[npc]), "E"

        # ---- loot prior: average of the two emulators (each expanded with vanilla loot rules)
        vt = vtpl.get(npc)
        emus = []
        if t:
            emus.append((loot, "c", t["LootId"], t["SkinningLootId"], (t["MinLootGold"] + t["MaxLootGold"]) / 2))
        if vt:
            emus.append((vloot, "v", vt["loot_id"], vt["skinning_loot_id"], (vt["gold_min"] + vt["gold_max"]) / 2))
        prior, pools, skin = defaultdict(float), defaultdict(float), defaultdict(float)
        pooled_items = set()
        per_emu = []
        for L, tag, lid, sid_, _ in emus:
            acc, pl = L.creature(lid)
            per_emu.append(acc)
            for i, e in acc.items():
                prior[i] += e / len(emus)
            for ref, rolls in pl.items():
                pools[tag + str(ref)] += rolls / len(emus)
                pooled_items.update(L.pools.get(ref, {}))
                all_pools[tag + str(ref)] = L.pools.get(ref, {})
            for i, e in L.skinning(sid_).items():
                skin[i] += e / len(emus)
        emu_gold = sum(e[4] for e in emus) / len(emus) if emus else 0
        if not emus:  # WoW Forever-only mob: forever-db's rates are the prior
            for item, ch in fdrops.get(npc, {}).items():
                prior[item] = ch
        disagree = len(per_emu) == 2 and any(
            abs(per_emu[0].get(i, 0) - per_emu[1].get(i, 0)) > 0.15 for i in set(per_emu[0]) | set(per_emu[1]))
        for item, ch in fskin.get(npc, {}).items():
            skin[item] = ch
        wsk = wh.get(npc, {}).get("skinning")
        if wsk and wsk[0] >= PRIOR_KILLS:  # Wowhead skinning counts are per skinned corpse
            skin = defaultdict(float, {i: q / of for i, (q, of) in wsk[1].items()})

        # ---- blend with what WoW Forever players actually looted (EG Link):
        # rate = (looted + PRIOR_KILLS × emulator rate) ÷ (Forever kills + PRIOR_KILLS)
        # Evidence: whichever has the most kills of Wowhead's WoW Forever loot table (when
        # sources/wowhead_drops.json.gz exists), EG Link's own counts, or forever-db's rates, which switch
        # to Drop Tables' WoW Forever counts once a mob has 20+ recorded kills.
        g = fdb.get("gold", {}).get(sid)
        n_dt = (g[3] or 0) if g else 0
        W = eg_win.get(npc, 0)
        wdr = wh.get(npc, {}).get("drops")
        obs_qty, obs_n, unknown, loot_src = {}, {}, set(), "F"  # obs_n: an item's own sample, if not fk
        if wdr and wdr[0] > max(W, n_dt):  # Wowhead has the most WoW Forever kills
            obs_qty = {i: q for i, (q, _) in wdr[1].items()}
            obs_n = {i: of for i, (_, of) in wdr[1].items()}
            fk = wdr[0]
            loot_src = "W"
        elif W >= n_dt and W:
            dk, de, du = eg_kill.get(npc, [0, 0, 0])
            share = (dk - de - du) / (dk - du) if dk - du >= 10 else 1.0  # corpses that had loot
            obs_qty = {i: q * share for i, q in eg_qty[npc].items()}
            fk = W
        elif n_dt >= PRIOR_KILLS:  # (for Forever-only mobs these rates are also the prior: same rate, now labelled F)
            for i, ch in fdrops_all.get(npc, {}).items():
                if ch:
                    obs_qty[i] = ch / 10000.0 * n_dt
                else:
                    unknown.add(i)  # "drops here, rate unknown": no evidence either way
            fk = n_dt
        else:
            fk = W
        # With enough Wowhead kills the world drops it recorded are better than the pool estimate (the
        # pools are Classic's, and WoW Forever changed some of them), so they count like any drop.
        wh_full = loot_src == "W" and fk >= WH_FULL
        if wh_full:
            pools, pooled_items = defaultdict(float), set()
        drops = {}
        for item in set(prior) | set(obs_qty):
            if item in pooled_items and item not in prior:
                continue  # random world drop: handled by the pool maths
            if fk and item not in unknown:
                n_obs = obs_n.get(item, fk)
                rate = (obs_qty.get(item, 0) + PRIOR_KILLS * prior.get(item, 0)) / (n_obs + PRIOR_KILLS)
            else:
                rate = prior.get(item, 0)
            drops[item] = [rate, loot_src if obs_n.get(item, fk) >= PRIOR_KILLS and item not in unknown else "C"]

        # ---- coin: emulator average blended with forever-db's Forever coin per kill (Drop Tables)
        gold, gold_src, gold_n = round(emu_gold), "C", 0
        if g and g[0] is not None and (g[3] or 0) > 0:
            n_g = g[3]
            gold = round((n_g * g[0] + PRIOR_KILLS * emu_gold) / (n_g + PRIOR_KILLS)) if emus else g[0]
            gold_n = n_g
            gold_src = "F" if n_g >= PRIOR_KILLS else "C"
        fk = max(fk, gold_n)

        # Keep every drop Wowhead recorded (tens of thousands of kills make rare items like Darkmoon
        # cards real); elsewhere, rates under 0.05% are noise from small samples or emulator tables.
        drops = {i: v for i, v in drops.items() if v[0] > 0 and (loot_src == "W" or v[0] >= 0.0005)}
        if not drops and not gold and not pools:
            continue
        used_items.update(drops)
        used_items.update(skin)
        used_pools.update(pools)

        rec = {
            "id": npc, "n": name, "l": [lmin, lmax], "r": rank,
            "t": ctype or "", "f": fdb.get("nfac", {}).get(sid, ""),
            "z": zone or "", "i": inst[1] if inst else "",
            "hp": hp, "hs": hp_src, "g": gold, "gs": gold_src, "gn": gold_n, "fk": fk,
            "em": len(emus), "dis": 1 if disagree else 0, "ls": loot_src, "wf": 1 if wh_full else 0,
            "d": [[i, round(v[0], 5), v[1]] for i, v in sorted(drops.items(), key=lambda kv: -kv[1][0])],
            "p": [[ref, round(rolls, 5)] for ref, rolls in pools.items() if rolls > 0],
            "s": [[i, round(c, 4)] for i, c in skin.items()],
            "sp": round(spawns_total, 1), "rs": respawn, "ss": src_spawn,
        }
        if uw:
            rec["uw"] = round(uw, 2)  # share of spawns under water
        if group:
            rec["sh"] = [g for g in group if g != npc]  # shares its spawn points with these mobs
        if best:
            mob_umap[npc] = best
        if inst:
            rec["ni"] = round(on_map, 1)  # expected up per instance
        if camp:
            rec["c"] = {"n": round(camp["n"], 1), "a": camp["area"], "k": camp["clusters"], "pt": camp["points"]}
            if loc:  # camp centre in map % (like in-game / Wowhead coordinates)
                rec["c"]["x"], rec["c"]["y"] = loc[1], loc[2]
        mobs.append(rec)
        if not inst and rank in (0, 1):  # open-world normal and elite mobs go into mixed spots
            for m, lst in sp_by_map.items():
                if m not in INSTANCES:
                    for x, y, w, _ in lst:
                        spot_pts[m].append((x, y, npc, w))

    borrow_world_drops(mobs, all_pools, used_pools)

    # pools: keep only used ones, and their items
    pools_out = {}
    for ref in sorted(used_pools):
        p = all_pools.get(ref, {})
        pools_out[ref] = [[i, round(e, 6)] for i, e in p.items() if e > 0]
        used_items.update(i for i, _ in pools_out[ref])

    # ---- containers: openable drops (Oozing Bag, Scum Covered Bag ...) carry no sell price of their
    # own; the page values them by what's inside, averaged over the emulators that have a loot table.
    containers = {}
    todo = sorted(used_items)
    while todo:
        i = todo.pop()
        if i in containers:
            continue
        found = [c for c in (loot.container(i), vloot.container(i)) if c is not None]
        if not found:
            continue
        acc = defaultdict(float)
        for c in found:
            for j, e in c.items():
                acc[j] += e / len(found)
        contents = [[j, round(e, 6)] for j, e in sorted(acc.items(), key=lambda kv: -kv[1]) if round(e, 6) > 0]
        if contents:
            containers[i] = contents
            for j, _ in contents:
                if j not in used_items:
                    used_items.add(j)
                    todo.append(j)  # a container inside a container

    # ---- items
    fitem = fdb["item"]
    items = {}
    for i in sorted(used_items):
        f = fitem.get(str(i))
        c = citem.get(i)
        w = wh_items.get(str(i))
        name = (f[0] if f else None) or (c["name"] if c else None) or (w[0] if w else None)
        if not name:
            continue
        quality = f[1] if f and f[1] is not None else (c["Quality"] if c else w[1] if w and w[1] is not None else 1)
        sell = c["SellPrice"] if c else None
        bop = 1 if c and c["bonding"] == 1 else 0
        klass = f[4] if f and len(f) > 4 and f[4] is not None else (c["class"] if c else None)
        items[i] = [name, quality, sell, bop, klass]

    os.makedirs(OUT, exist_ok=True)
    meta = {
        "built": fdb.get("meta", {}).get("build"),
        "mobs": len(mobs), "items": len(items), "pools": len(pools_out), "containers": len(containers),
    }
    with open(os.path.join(OUT, "mobs.json"), "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "mobs": mobs, "pools": pools_out, "bags": containers}, f, separators=(",", ":"))
    with open(os.path.join(OUT, "items.json"), "w", encoding="utf-8") as f:
        json.dump(items, f, separators=(",", ":"))
    print(json.dumps(meta))
    if liquid.failed:
        print(f"warning: {len(liquid.failed)} map tiles could not be downloaded; mobs there read as dry")

    print("building mixed spots ...")
    spots = build_spots(spot_pts, to_map, umap, mob_umap)
    with open(os.path.join(OUT, "spots.json"), "w", encoding="utf-8") as f:
        json.dump({"built": meta["built"], "radii": SPOT_RADII, **spots}, f, separators=(",", ":"))
    print(f"{len(spots['spots'])} candidate spots")


if __name__ == "__main__":
    main()
