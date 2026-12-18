# Third-party data kept apart from the open sources

## `wowhead_drops.json.gz`: Wowhead's WoW Forever loot tables

- **Permission:** the Wowhead team agreed by email on 2026-12-14 that this site may use Wowhead's
  WoW Forever NPC drop data, starting with Mount Hyjal and extending to other WoW Forever NPCs, with
  attribution. The maintainer keeps that email.
- **Scope:** NPC loot tables only (drop and skinning counts, kill totals, item names and quality).
  Nothing else from Wowhead (quests, guides, comments) is used.
- **What it's used for:** `tools/build_data.py` uses a mob's Wowhead table whenever Wowhead has
  more kills recorded than EG Link or Drop Tables. Those mobs are tagged `"ls": "W"` in
  `docs/data/mobs.json`, their drops `"W"`, and the site says so on each one. With 1,000+ Wowhead
  kills (`"wf": 1`) the world drops Wowhead recorded replace the Classic world-drop pools; below
  that, world drops still come from the pools.
- **Attribution:** the site labels every mob and drop that uses it, and the main README credits Wowhead.
- **Made by:** `python tools/extract_wowhead.py <folder of saved npc-<id>.html pages>`. It only reads
  the pages' loot tables as JSON and runs nothing from them. The build never fetches from Wowhead.
- **To remove it:** delete `wowhead_drops.json.gz` and run `python tools/build_data.py`; the site
  goes back to the open sources only. The Wowhead labels on the site disappear with the data.
