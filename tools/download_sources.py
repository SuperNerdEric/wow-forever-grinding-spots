"""Download the open data sources into raw/ (used locally and by the daily data workflow).

  forever-db  latest release forever.json.gz   (GPL-3.0)      github.com/foreverfraddons/forever-db
  cMaNGOS     classic-db Full_DB dump           (GPL-3.0)      github.com/cmangos/classic-db
  EG Link     wowf creatures.json per build     (CC BY 4.0)    github.com/JIVESCORP/eg-link-output-wowf
"""
import json
import os
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = os.path.join(ROOT, "raw")
UA = {"User-Agent": "wow-grinding-spots-data-build"}


def fetch(url, dest):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=300) as r, open(dest, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    print("saved", os.path.relpath(dest, ROOT))


def gh_json(url):
    headers = dict(UA)
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
        return json.load(r)


def main():
    rel = gh_json("https://api.github.com/repos/foreverfraddons/forever-db/releases/tags/latest")
    asset = next(a for a in rel["assets"] if a["name"] == "forever.json.gz")
    fetch(asset["browser_download_url"], os.path.join(RAW, "forever.json.gz"))

    tree = gh_json("https://api.github.com/repos/cmangos/classic-db/contents/Full_DB")
    dump = next(f for f in tree if f["name"].endswith(".sql.gz"))
    fetch(dump["download_url"], os.path.join(RAW, "cmangos.sql.gz"))

    tree = gh_json("https://api.github.com/repos/JIVESCORP/eg-link-output-wowf/git/trees/main?recursive=1")
    for t in tree["tree"]:
        p = t["path"]
        if p.startswith("data/wowf/") and p.endswith("/creatures.json"):
            fetch("https://raw.githubusercontent.com/JIVESCORP/eg-link-output-wowf/main/" + p,
                  os.path.join(RAW, "eg", *p.split("/")))


if __name__ == "__main__":
    main()
