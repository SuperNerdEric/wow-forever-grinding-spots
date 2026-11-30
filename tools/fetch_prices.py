"""Fetch WoW Forever auction prices and vendor sell prices from Blizzard's official API.

Needs a Battle.net API client (https://develop.battle.net/access/clients):
  BLIZZARD_CLIENT_ID, BLIZZARD_CLIENT_SECRET   (GitHub repo secrets in the Action)

Writes:
  docs/data/prices-<region>.json  {updated, houses: [{id, name, auctions}], items: {houseId: {itemId: [min, p20, qty]}}}
  docs/data/forever_items.json    {itemId: sell_price | null}   (cache; null = not in Forever item data)

The WoW Forever API is undocumented by Blizzard; endpoints follow the community notes at
https://blizzard.pinta.land/forever/ (namespace dynamic-forever-<region>, rulesets replace realms).
Only the standard library is used, so the Action needs no pip install.
"""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "docs", "data")
REGIONS = [r.strip() for r in os.environ.get("REGIONS", "us,eu").split(",") if r.strip()]
RULESET = int(os.environ.get("RULESET", "2"))         # houses are shared across rulesets
ITEM_LOOKUPS_PER_RUN = int(os.environ.get("ITEM_LOOKUPS_PER_RUN", "4000"))


def token():
    cid, sec = os.environ.get("BLIZZARD_CLIENT_ID"), os.environ.get("BLIZZARD_CLIENT_SECRET")
    if not cid or not sec:
        sys.exit("Set BLIZZARD_CLIENT_ID and BLIZZARD_CLIENT_SECRET")
    req = urllib.request.Request(
        "https://oauth.battle.net/token",
        data=b"grant_type=client_credentials",
        headers={"Authorization": "Basic " + base64.b64encode(f"{cid}:{sec}".encode()).decode()},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)["access_token"]


def get(region, path, namespace, tok, retries=3):
    url = f"https://{region}.api.blizzard.com{path}?" + urllib.parse.urlencode(
        {"namespace": f"{namespace}-{region}", "locale": "en_US"})
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {tok}", "Accept-Encoding": "identity"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise
        except urllib.error.URLError:
            if attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise


def summarize(listings):
    """listings: [(unit_price, qty)] -> [min, p20, total qty]; p20 = price at 20% of listed units."""
    listings.sort()
    total = sum(q for _, q in listings)
    cut = max(1, total * 0.2)
    run = 0
    p20 = listings[-1][0]
    for price, q in listings:
        run += q
        if run >= cut:
            p20 = price
            break
    return [listings[0][0], p20, total]


def fetch_region(region, tok, wanted):
    idx = get(region, f"/data/wow/ruleset/{RULESET}/auctions/", "dynamic-forever", tok)
    if not idx:
        print(f"[{region}] no auction house index (404)", file=sys.stderr)
        return None
    listed = idx.get("auctions", []) or idx.get("auction_houses", [])
    if not listed:
        print(f"[{region}] unexpected index shape: keys={list(idx)} sample={json.dumps(idx)[:600]}", file=sys.stderr)
        return None
    print(f"[{region}] index entry sample: {json.dumps(listed[0])[:300]}")
    houses = []
    for h in listed:
        hid = h.get("id")
        if hid is None and "key" in h:
            hid = int(h["key"]["href"].split("/auctions/")[1].split("?")[0])
        houses.append({"id": hid, "name": h.get("name") or f"House {hid}"})
    out_items = {}
    for h in houses:
        per = defaultdict(list)
        n = 0
        for suffix in ("", "/commodities"):
            data = get(region, f"/data/wow/ruleset/{RULESET}/auctions/{h['id']}{suffix}", "dynamic-forever", tok) or {}
            for a in data.get("auctions", []):
                item = a.get("item", {}).get("id")
                if item not in wanted:
                    continue
                qty = a.get("quantity", 1) or 1
                if "unit_price" in a:
                    unit = a["unit_price"]
                elif a.get("buyout"):
                    unit = a["buyout"] / qty
                else:
                    continue  # bid-only
                per[item].append((unit, qty))
                n += 1
        h["auctions"] = n
        out_items[str(h["id"])] = {str(i): [round(x) for x in summarize(v)] for i, v in per.items()}
        print(f"[{region}] {h['name']} ({h['id']}): {n} relevant auctions, {len(per)} items")
    return {"updated": int(time.time()), "region": region, "ruleset": RULESET,
            "houses": houses, "items": out_items}


def refresh_sell_prices(region, tok, wanted):
    path = os.path.join(DATA, "forever_items.json")
    cache = json.load(open(path)) if os.path.exists(path) else {}
    todo = [i for i in sorted(wanted) if str(i) not in cache][:ITEM_LOOKUPS_PER_RUN]
    for k, i in enumerate(todo):
        d = get(region, f"/data/wow/item/{i}", "static-forever", tok)
        if k == 0:
            print(f"item sample {i}: {json.dumps(d)[:400] if d else '404'}")
        sp = d.get("sell_price") if d else None
        if isinstance(sp, dict):  # some APIs return {"value": copper, ...}
            sp = sp.get("value")
        cache[str(i)] = sp
        if k % 500 == 0:
            print(f"item lookups {k}/{len(todo)}")
    with open(path, "w") as f:
        json.dump(cache, f, separators=(",", ":"), sort_keys=True)
    print(f"sell prices: {len(todo)} looked up, {len(cache)} cached")


def main():
    wanted = {int(k) for k in json.load(open(os.path.join(DATA, "items.json")))}
    tok = token()
    for region in REGIONS:
        res = fetch_region(region, tok, wanted)
        if res:
            with open(os.path.join(DATA, f"prices-{region}.json"), "w") as f:
                json.dump(res, f, separators=(",", ":"))
    refresh_sell_prices(REGIONS[0], tok, wanted)


if __name__ == "__main__":
    main()
