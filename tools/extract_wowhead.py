"""Extract WoW Forever NPC loot tables from saved Wowhead NPC pages into sources/wowhead_drops.json.gz.

Used with Wowhead's permission (see sources/README.md). Everything taken from Wowhead lives in that one
file: delete it and rebuild, and the site is back to the open sources only.

Run:  python tools/extract_wowhead.py <folder of saved npc-<id>.html pages>
"""
import datetime
import gzip
import json
import os
import re
import sys
from collections import Counter
from multiprocessing import Pool

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "sources", "wowhead_drops.json.gz")
TABLES = ("drops", "skinning")  # Wowhead listview ids -> our keys
# Every item is kept, whatever its class: Wowhead files Darkmoon cards and junkboxes under class 12
# ("Quest"), and real quest items are harmless since they have no sell or auction price.


def loot_table(page, table_id):
    """(kills, [{item}]) for one listview on the page, or None if the page has no such table."""
    m = re.search(r"new Listview\(\{template: 'item', id: '%s'[^\n]*?_totalCount: (\d+)" % table_id, page)
    if not m:
        return None
    end = page.find("new Listview(", m.end())  # the data list must belong to this listview
    at = page.find("data:[", m.start(), end if end > 0 else len(page))
    if at < 0:
        return None  # e.g. a skinning tab with no rows
    data, _ = json.JSONDecoder().raw_decode(page, at + len("data:"))  # JSON only: nothing on the page is run
    return int(m.group(1)), data


def read_page(path):
    """(npc, {table: {kills, items}}, {item: [name, quality]}, problem or None) for one saved page."""
    npc = os.path.basename(path)[4:-5]
    try:
        page = open(path, encoding="utf-8", errors="replace").read()
    except OSError as e:
        return npc, None, {}, f"unreadable ({e})"
    if '"id":%s,' % npc not in page:
        return npc, None, {}, "page is not for this NPC"
    rec, items, problem = {}, {}, None
    for table in TABLES:
        try:
            got = loot_table(page, table)
        except ValueError as e:
            problem = f"{table} table did not parse ({e}); kept the other tables"
            continue
        if not got:
            continue
        total, data = got
        rows = []
        for d in data:
            if not d.get("count"):
                continue
            smin, smax = (d.get("stack") or [1, 1])[:2]
            # Each row's own "outof" is its sample size: _totalCount is sometimes something else (1 on
            # pages with 12,000 kills), and items tracked since a later patch have a smaller sample.
            rows.append([d["id"], d["count"], d.get("outof") or total, smin, smax])
            items[str(d["id"])] = [d.get("name"), d.get("quality")]
        if not rows:
            continue
        kills = Counter(r[2] for r in rows).most_common(1)[0][0]  # the page's main sample
        rec[table] = {"kills": kills, "items": sorted(rows)}
    return npc, rec, items, problem


def main(folder):
    pages = sorted(os.path.join(folder, f) for f in os.listdir(folder) if re.fullmatch(r"npc-\d+\.html", f))
    npcs, items, problems = {}, {}, []
    with Pool(min(8, os.cpu_count() or 1)) as pool:
        for n, (npc, rec, its, problem) in enumerate(pool.imap_unordered(read_page, pages, chunksize=16), 1):
            if problem:
                problems.append(f"npc-{npc}.html: {problem}")
            if rec:
                npcs[npc] = rec
                items.update(its)
            if n % 1000 == 0:
                print(f"{n}/{len(pages)} pages", flush=True)
    for p in problems:
        print("problem:", p)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    out = {
        "meta": {"source": "Wowhead (wowhead.com/forever), used with permission", "pages": len(pages),
                 "npcs": len(npcs), "skipped": len(problems), "extracted": datetime.date.today().isoformat()},
        "npc": dict(sorted(npcs.items(), key=lambda kv: int(kv[0]))),
        "item": dict(sorted(items.items(), key=lambda kv: int(kv[0]))),
    }
    # mtime=0 keeps the gzip bytes the same when the data is, so unchanged extracts make no git diff
    with gzip.GzipFile(OUT, "wb", compresslevel=9, mtime=0) as fh:
        fh.write(json.dumps(out, separators=(",", ":")).encode("utf-8"))
    print(json.dumps(out["meta"]))


if __name__ == "__main__":
    main(sys.argv[1])
