# Forever Grinding Spots

A static GitHub Pages site that ranks WoW Forever mobs for a fresh level 60 by:

- **value per kill** (coin + expected item drops, including world-drop pools, plus optional skinning),
- **value per 1,000 HP** (how well your damage turns into gold),
- **gold per hour**, which takes camp density and a 5-minute respawn into account (formula below).

It has filters for level, rank (normal/elite/rare/boss), open world/dungeon/raid, zone, creature type, faction and camp size, and settings for class DPS, downtime, respawn time and price source.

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

## Data

| What | Source | Licence |
|---|---|---|
| WoW Forever NPCs, ranks, spawn points, zones, dungeons, coin per kill, drop rates (Forever counts after 20 kills) | [forever-db](https://github.com/foreverfraddons/forever-db) | GPL-3.0 (Drop Tables data CC BY-SA 4.0) |
| Loot mechanics, world-drop pools, stack sizes, HP, respawn timers, vendor prices, BoP flags | [cMaNGOS classic-db](https://github.com/cmangos/classic-db) | GPL-3.0 |
| WoW Forever combat-log max HP | [EG Link output](https://github.com/JIVESCORP/eg-link-output-wowf), Data from Efficient Games, CC BY 4.0 | CC BY 4.0 |
| Auction prices, Forever vendor prices | Blizzard Battle.net API (`dynamic-forever-*`, `static-forever-*`) | Blizzard API terms |

Wowhead isn't scraped: the site uses Wowhead's official tooltip script and links to Wowhead pages. Booty Bay Broker has no public web API, so prices come from the Blizzard auction feed it's built on, and the site links to Booty Bay Broker for price history.

Because the merged mob data is derived from GPL-3.0 sources, `docs/data/` is GPL-3.0.

## Layout

```
docs/               the site (GitHub Pages serves this folder)
  index.html, app.js, style.css
  data/mobs.json    built mob data
  data/items.json   item names, quality, Classic sell price, BoP
  data/prices-*.json, data/forever_items.json   written by the price Action
tools/
  download_sources.py   fetch forever-db, cMaNGOS dump, EG Link creature files into raw/
  build_data.py         raw/ -> docs/data/mobs.json + items.json
  fetch_prices.py       Blizzard API -> docs/data/prices-<region>.json + forever_items.json
  sqldump.py            MySQL dump reader used by build_data.py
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
