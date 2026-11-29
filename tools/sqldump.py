"""Minimal reader for MySQL dump files (gzip) — yields rows of chosen tables as dicts.

No MySQL needed: parses CREATE TABLE for column order and INSERT ... VALUES tuples.
"""
import gzip
import re

_CREATE = re.compile(r"CREATE TABLE `(\w+)`")
_COL = re.compile(r"^\s*`(\w+)`")
_INSERT = re.compile(r"INSERT INTO `(\w+)`(?: \(([^)]*)\))? VALUES\s*")


def _parse_values(s, i):
    """Parse '(a,b,'c'),(...)...;' starting at s[i]. Yields lists of python values."""
    n = len(s)
    while i < n:
        while i < n and s[i] in " ,\n\r\t":
            i += 1
        if i >= n or s[i] == ";":
            return
        assert s[i] == "(", s[i:i + 40]
        i += 1
        row = []
        while True:
            c = s[i]
            if c == "'":
                i += 1
                buf = []
                while True:
                    c = s[i]
                    if c == "\\":
                        nxt = s[i + 1]
                        buf.append({"n": "\n", "r": "\r", "t": "\t", "0": "\0"}.get(nxt, nxt))
                        i += 2
                    elif c == "'":
                        if i + 1 < n and s[i + 1] == "'":
                            buf.append("'")
                            i += 2
                        else:
                            i += 1
                            break
                    else:
                        buf.append(c)
                        i += 1
                row.append("".join(buf))
            else:
                j = i
                while s[j] not in ",)":
                    j += 1
                tok = s[i:j].strip()
                if tok == "NULL":
                    row.append(None)
                else:
                    try:
                        row.append(int(tok))
                    except ValueError:
                        row.append(float(tok))
                i = j
            if s[i] == ",":
                i += 1
                continue
            if s[i] == ")":
                i += 1
                break
        yield row


def read_tables(path, wanted):
    """Return {table: [dict rows]} for tables in `wanted`."""
    wanted = set(wanted)
    cols = {}
    out = {t: [] for t in wanted}
    cur_create = None
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            m = _CREATE.search(line)
            if m:
                cur_create = m.group(1)
                cols[cur_create] = []
                continue
            if cur_create:
                if line.startswith(")"):
                    cur_create = None
                    continue
                cm = _COL.match(line)
                if cm:
                    cols[cur_create].append(cm.group(1))
                continue
            if not line.startswith("INSERT INTO"):
                continue
            m = _INSERT.match(line)
            if not m or m.group(1) not in wanted:
                continue
            t = m.group(1)
            names = [c.strip(" `") for c in m.group(2).split(",")] if m.group(2) else cols[t]
            for row in _parse_values(line, m.end()):
                out[t].append(dict(zip(names, row)))
    return out
