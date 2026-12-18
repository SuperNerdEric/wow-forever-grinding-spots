# Forever Grinding Spots

A static GitHub Pages site that ranks WoW Forever mobs for a fresh level 60 by:

- **value per kill** (coin + expected item drops, including world-drop pools and the expected contents of openable bags such as Oozing Bag, plus optional skinning),
- **value per 1,000 HP** (how well your damage turns into gold),
- **gold per hour**, which takes camp density and a 5-minute respawn into account (formula below).

It has filters for level, rank (normal/elite/rare/boss), open world/dungeon/raid, zone, creature type, faction, under water or on land, and camp size, and settings for class DPS, downtime, respawn time and price source.

## How gold per hour is worked out

For each mob, the build groups its spawn points into camps (spawns within 80 yd of each other) and takes the biggest one: *N* spawns over *A* square yards.

```
kill time      = HP ÷ DPS
walk per kill  = √(A ÷ N) ÷ run speed
your pace      = 3600 × (1 − downtime) ÷ (kill time + walk + loot time)
respawn cap    = N × 3600 ÷ respawn          (open world; rares: 1 up at a time, ≥ 2 h)
kills / hour   = min(your pace, respawn cap)
gold / hour    = value per kill × kills / hour
```

## Spots view

Camps are usually mixed, so the **Spots** view ranks places instead of mob types. The build writes `spots.json`: one candidate per 60 yd grid cell with spawns, holding each open-world normal or elite mob's spawns (weighted as above) within 30, 45, 60, 80, 100, 125 and 150 yd of the cell's spawn centroid, plus each disc's buffered hull area. The page then:

1. counts only mobs that pass the rank, level and faction filters, and averages kill time, resting, respawn and value per kill over them, weighted by how many of each are up. Mob types are added best value per second first and the set with the most gold per hour is kept, so cheap mobs get walked past. Mobs that share spawn points go in or out together, since a point you walk past keeps its mob;
2. runs the same gold-per-hour formula for every radius and keeps the smallest radius that gets 95% of the best (past that, more mobs don't keep you busier), so no fixed distance decides which mobs share a spot;
3. lists spots best first, leaving out any whose centre is closer than 0.75 × (r₁ + r₂) to a better one.

A single distance link across all mob types doesn't work: at 80 yd it chains whole zones into one 3 km "spot".

Each spot is labelled with the zone map most of its nearby mobs are seen on in WoW Forever, because zone maps overlap at their edges (Mount Hyjal's covers the north of Felwood).

## Shared spawn points

cMaNGOS often fixes each spawn point of a mixed camp to one mob, while in WoW Forever those points can spawn either mob: forever-db then gives all of them the same spawn list (Warpwood Moss Flayer and Shredder, Ember Worg and Venomtip Scorpid, ...). For those open-world normal and elite mobs, the build pools the group's cMaNGOS points and counts each point as 1 ÷ (group size) of each mob, as it already does for cMaNGOS's own random-entry spawns. Dungeon and raid packs keep their fixed spawns.

## Data

| What | Source | Licence |
|---|---|---|
| WoW Forever NPCs, ranks, spawn points, zones, dungeons, coin per kill, drop rates (Forever counts after 20 kills) | [forever-db](https://github.com/foreverfraddons/forever-db) | GPL-3.0 (Drop Tables data CC BY-SA 4.0) |
| Loot mechanics, world-drop pools, bag contents, stack sizes, HP, respawn timers, vendor prices, BoP flags | [cMaNGOS classic-db](https://github.com/cmangos/classic-db) | GPL-3.0 |
| WoW Forever combat-log max HP | [EG Link output](https://github.com/JIVESCORP/eg-link-output-wowf), Data from Efficient Games, CC BY 4.0 | CC BY 4.0 |
| Water surface heights (which spawns are under water) | WoW Classic Era map tiles (ADT MH2O), via [wago.tools](https://wago.tools), cached in `raw/adt/` | Blizzard game files |
| Auction prices, Forever vendor prices | Blizzard Battle.net API (`dynamic-forever-*`, `static-forever-*`) | Blizzard API terms |
| WoW Forever loot tables (drop and skinning counts) where Wowhead has the most kills | [Wowhead](https://www.wowhead.com/forever), kept apart in `sources/wowhead_drops.json.gz` | Used with Wowhead's permission (see `sources/README.md`) |

The site uses Wowhead's official tooltip script and links to Wowhead pages. Wowhead loot data is used with Wowhead's permission and is labelled on the site wherever it is used. Booty Bay Broker has no public web API, so prices come from the Blizzard auction feed it's built on, and the site links to Booty Bay Broker for price history.

Because the merged mob data is derived from GPL-3.0 sources, `docs/data/` is GPL-3.0.

## Layout

```
docs/               the site (GitHub Pages serves this folder)
  index.html, app.js, style.css
  data/mobs.json    built mob data
  data/spots.json   candidate mixed spots (Spots view)
  data/items.json   item names, quality, Classic sell price, BoP
  data/prices-*.json, data/forever_items.json   written by the price Action
tools/
  download_sources.py   fetch forever-db, cMaNGOS dump, EG Link creature files into raw/
  build_data.py         raw/ -> docs/data/mobs.json + items.json + spots.json
  fetch_prices.py       Blizzard API -> docs/data/prices-<region>.json + forever_items.json
  sqldump.py            MySQL dump reader used by build_data.py
  liquid.py             water surface heights from Classic Era map tiles (under-water spawns)
  extract_wowhead.py    saved Wowhead NPC pages -> sources/wowhead_drops.json.gz
sources/
  wowhead_drops.json.gz Wowhead's WoW Forever loot tables, used with permission (optional; see README there)
.github/workflows/
  prices.yml   hourly auction prices (needs Blizzard API secrets)
  data.yml     daily mob-data rebuild
```

## Setup

1. Push this folder to a GitHub repository.
2. **Settings → Pages**: deploy from branch `main`, folder `/docs`.
3. Create a Battle.net API client at <https://develop.battle.net/access/clients>, then add repository secrets
   `BLIZZARD_CLIENT_ID` and `BLIZZARD_CLIENT_SECRET` (**Settings → Secrets and variables → Actions**).
   Optional variable `REGIONS` (default `us,eu`).
4. **Actions → Update auction prices → Run workflow** once. After that it runs every hour.

## Local development

```powershell
python tools/download_sources.py
python tools/build_data.py
python -m http.server 8080 --directory docs
```

`fetch_prices.py` needs `BLIZZARD_CLIENT_ID` / `BLIZZARD_CLIENT_SECRET` set in the environment.
