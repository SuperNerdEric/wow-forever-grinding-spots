"""Extract WoW Forever NPC loot tables from saved Wowhead NPC pages into sources/wowhead_drops.json.

Used with Wowhead's permission (see sources/README.md). Everything taken from Wowhead lives in that one
file: delete it and rebuild, and the site is back to the open sources only.

Run:  python tools/extract_wowhead.py <folder of saved npc-<id>.html pages>
"""
import datetime
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "sources", "wowhead_drops.json")
TABLES = ("drops", "skinning")  # Wowhead listview ids -> our keys
# Every item is kept, whatever its class: Wowhead files Darkmoon cards and junkboxes under class 12
# ("Quest"), and real quest items are harmless since they have no sell or auction price.


def loot_table(page, table_id):
    """(kills, [{item}]) for one listview on the page, or None if the page has no such table."""
    m = re.search(r"new Listview\(\{template: 'item', id: '%s'[^\n]*?_totalCount: (\d+)" % table_id, page)
    if not m:
        return None
    start = page.find("data:[", m.start()) + len("data:")
    data, _ = json.JSONDecoder().raw_decode(page, start)  # JSON only: nothing on the page is run
    return int(m.group(1)), data


def main(folder):
    npcs, items = {}, {}
    pages = sorted(f for f in os.listdir(folder) if re.fullmatch(r"npc-\d+\.html", f))
    for f in pages:
        npc = f[4:-5]
        page = open(os.path.join(folder, f), encoding="utf-8", errors="replace").read()
        if '"id":%s,' % npc not in page:
            print("skipped", f, "(page is not for this NPC)")
            continue
        rec = {}
        for table in TABLES:
            got = loot_table(page, table)
            if not got:
                continue
            kills, data = got
            rows = []
            for d in data:
                if not d.get("count"):
                    continue
                smin, smax = (d.get("stack") or [1, 1])[:2]
                rows.append([d["id"], d["count"], smin, smax])
                items[str(d["id"])] = [d.get("name"), d.get("quality")]
            rec[table] = {"kills": kills, "items": sorted(rows)}
        if rec:
            npcs[npc] = rec
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    out = {
        "meta": {"source": "Wowhead (wowhead.com/forever), used with permission", "pages": len(pages),
                 "npcs": len(npcs), "extracted": datetime.date.today().isoformat()},
        "npc": dict(sorted(npcs.items(), key=lambda kv: int(kv[0]))),
        "item": dict(sorted(items.items(), key=lambda kv: int(kv[0]))),
    }
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(out, fh, separators=(",", ":"))
    print(json.dumps(out["meta"]))


if __name__ == "__main__":
    main(sys.argv[1])
