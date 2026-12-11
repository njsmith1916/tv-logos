#!/usr/bin/env python3
"""
Find and download TV channel logos from Wikimedia Commons.

Commands:
  search [--only slug,slug] [--redo]   find best-guess Commons files for rows in channels.csv
  show SLUG [--query "text"]           list the top results for one channel, with scores
  set SLUG "File:Name.svg"             pin a specific Commons file for a channel (marks approved)
  download [--all] [--force] [--png-width N]   (N saves PNG renders to logos_png/)
  index                                build logos.json and LOGO_TABLE.md

status column in channels.csv:
  approved  you checked it; download will fetch it
  auto      title contains the full channel name - probably right, still check
  weak      title only partly matches - check carefully
  missing   nothing acceptable found on Commons
Approved rows are never overwritten by search.

Requires: pip install requests
"""
import argparse
import csv
import json
import re
import sys
import time
from pathlib import Path

import requests

# Wikimedia asks for a descriptive User-Agent with contact info. EDIT THIS.
USER_AGENT = "tv-logo-repo/0.2 (https://github.com/njsmith1916/tv-logos; njustinsmith1916@gmail.com)"

API = "https://commons.wikimedia.org/w/api.php"
MANIFEST = Path("channels.csv")
CANDIDATES = Path("candidates.json")
LOGO_DIR = Path("logos")
FIELDS = ["slug", "name", "query", "commons_file", "status", "license", "attribution", "source_url"]

STOP = {"tv", "channel", "network", "television", "the"}
NEGATIVE = {  # files about shows/events/sports, not the channel itself
    "series", "film", "movie", "show", "season", "awards", "award", "festival",
    "episode", "tour", "mlb", "nba", "nfl", "nhl", "wnba", "ncaa", "olympics",
    "podcast", "game", "games", "radio", "fm", "app", "plus",
}
REGIONAL = {  # foreign/regional variants
    "india", "italia", "italy", "brasil", "brazil", "japan", "nikkei", "latino",
    "latin", "asia", "africa", "arabic", "uk", "germany", "deutschland", "france",
    "espana", "spain", "australia", "canada", "mexico", "turkey", "polska",
    "poland", "russia", "korea", "philippines", "pakistan", "indonesia",
    "portugal", "hungary", "romania", "bulgaria", "czech", "greece", "nordic",
}
OK_MIMES = {"image/svg+xml", "image/png", "image/jpeg"}

session = requests.Session()
session.headers["User-Agent"] = USER_AGENT


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def toks(s):
    return re.findall(r"[a-z0-9]+", s.lower())


def clean_query(q):
    return re.sub(r"\(.*?\)", "", q)


def key_tokens(query):
    t = toks(clean_query(query))
    return [x for x in t if x not in STOP] or t


def evaluate(c, query):
    """Return (passed, score, strong) for a candidate against a channel query."""
    title = c["title"][5:] if c["title"].startswith("File:") else c["title"]
    ttoks = toks(title)
    joined = "".join(ttoks)
    qtoks = set(toks(clean_query(query)))

    if c["mime"] not in OK_MIMES:
        return False, -99, False
    if c["mime"] == "image/jpeg" and "logo" not in ttoks:
        return False, -99, False
    for k in key_tokens(query):
        if k not in ttoks and not (len(k) >= 4 and k in joined):
            return False, -99, False

    # files about shows, sports tie-ins or foreign editions are not the channel's logo
    if (set(ttoks) & (NEGATIVE | REGIONAL)) - qtoks:
        return False, -99, False

    score = 0
    if c["mime"] == "image/svg+xml":
        score += 3
    if "logo" in ttoks:
        score += 2
    if c["license"]:
        score += 1
    phrase = " ".join(toks(clean_query(query)))
    strong = phrase in " ".join(ttoks)
    if strong:
        score += 4
    if re.search(r"(19[0-9]{2}|200[0-9])", title):
        score -= 2
    return True, score, strong


def api_get(params):
    params = {"format": "json", "formatversion": 2, **params}
    for attempt in range(6):
        r = session.get(API, params=params, timeout=30)
        if r.status_code in (429, 503):
            wait = int(r.headers.get("Retry-After", 0) or 0) or 15 * (attempt + 1)
            print(f"  rate limited, waiting {wait}s ...", flush=True)
            time.sleep(wait)
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError("Rate limited by Wikimedia too many times; try again later")


def strip_html(s):
    return re.sub(r"<[^>]+>", "", s or "").strip()


def page_to_info(page):
    ii = (page.get("imageinfo") or [{}])[0]
    meta = ii.get("extmetadata", {})
    return {
        "title": page["title"],
        "url": ii.get("url"),
        "thumburl": ii.get("thumburl"),
        "mime": ii.get("mime"),
        "description_url": ii.get("descriptionurl"),
        "license": strip_html(meta.get("LicenseShortName", {}).get("value")),
        "attribution": strip_html(meta.get("Artist", {}).get("value")),
        "index": page.get("index", 0),
    }


def raw_search(text, limit=20):
    data = api_get({
        "action": "query",
        "generator": "search",
        "gsrsearch": text,
        "gsrnamespace": 6,
        "gsrlimit": limit,
        "prop": "imageinfo",
        "iiprop": "url|mime|extmetadata",
    })
    return [page_to_info(p) for p in data.get("query", {}).get("pages", [])]


def search(query, extra_query=None):
    """Run several query phrasings, merge, filter and rank."""
    phrasings = [extra_query] if extra_query else [
        f"{query} logo",
        clean_query(query).strip(),
        f"{' '.join(key_tokens(query))} logo svg",
    ]
    merged = {}
    for text in phrasings:
        for c in raw_search(text):
            merged.setdefault(c["title"], c)
        time.sleep(1.0)
    out = []
    for c in merged.values():
        passed, score, strong = evaluate(c, query)
        out.append({**c, "passed": passed, "score": score, "strong": strong})
    out.sort(key=lambda c: (not c["passed"], -c["score"], c["index"]))
    return out


def file_info(title, width=None):
    params = {
        "action": "query",
        "titles": title if title.startswith("File:") else f"File:{title}",
        "prop": "imageinfo",
        "iiprop": "url|mime|extmetadata",
    }
    if width:
        params["iiurlwidth"] = width
    pages = api_get(params).get("query", {}).get("pages", [])
    if not pages or "missing" in pages[0]:
        return None
    return page_to_info(pages[0])


def read_manifest():
    with MANIFEST.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        for k in FIELDS:
            if r.get(k) is None:
                r[k] = ""
        if not r["slug"]:
            r["slug"] = slugify(r["name"])
        if not r["query"]:
            r["query"] = r["name"]
    return rows


def write_manifest(rows):
    with MANIFEST.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def find_row(rows, slug):
    for r in rows:
        if r["slug"] == slug:
            return r
    sys.exit(f"No row with slug '{slug}' in channels.csv")


def cmd_search(args):
    rows = read_manifest()
    only = set(args.only.split(",")) if args.only else None
    all_cands = json.loads(CANDIDATES.read_text()) if CANDIDATES.exists() else {}
    for r in rows:
        if only is not None and r["slug"] not in only:
            continue
        if r["status"] == "approved":
            continue
        if only is None and r["commons_file"] and not args.redo:
            continue
        print(f"Searching: {r['name']} ...", flush=True)
        try:
            cands = search(r["query"])
        except Exception as e:
            print(f"  error: {e}")
            continue
        all_cands[r["slug"]] = cands
        good = [c for c in cands if c["passed"]]
        if good:
            best = good[0]
            r["commons_file"] = best["title"]
            r["license"] = best["license"]
            r["attribution"] = best["attribution"]
            r["source_url"] = best["description_url"] or ""
            r["status"] = "auto" if best["strong"] else "weak"
            print(f"  -> [{r['status']}] {best['title']}")
        else:
            for k in ("commons_file", "license", "attribution", "source_url"):
                r[k] = ""
            r["status"] = "missing"
            print("  -> nothing acceptable on Commons")
        write_manifest(rows)
        CANDIDATES.write_text(json.dumps(all_cands, indent=2))
        time.sleep(1.5)
    print("\nDone. Review rows marked weak/auto, set good ones to approved.")


def cmd_show(args):
    rows = read_manifest()
    r = find_row(rows, args.slug)
    cands = search(r["query"], extra_query=args.query)
    print(f"Results for {r['name']} (query: {args.query or r['query']})\n")
    for c in cands[:15]:
        flag = "OK " if c["passed"] else "-- "
        print(f"{flag}{c['score']:>4}  {c['title']}  [{c['license'] or '?'}]")
    print(f"\nTo pin one:  python fetch_logos.py set {r['slug']} \"File:Name.svg\"")


def cmd_set(args):
    rows = read_manifest()
    r = find_row(rows, args.slug)
    info = file_info(args.file)
    if not info:
        sys.exit(f"File not found on Commons: {args.file}")
    r["commons_file"] = info["title"]
    r["license"] = info["license"]
    r["attribution"] = info["attribution"]
    r["source_url"] = info["description_url"] or ""
    r["status"] = "approved"
    write_manifest(rows)
    print(f"{r['name']} -> {info['title']} [{info['license'] or 'license unknown'}] (approved)")


def cmd_download(args):
    rows = read_manifest()
    # With --png-width, every logo (SVGs included) is saved as a PNG in logos_png/
    out_dir = Path("logos_png") if args.png_width else LOGO_DIR
    out_dir.mkdir(exist_ok=True)
    for r in rows:
        if not r["commons_file"]:
            continue
        if r["status"] != "approved" and not args.all:
            continue
        existing = [f for f in out_dir.glob(f"{r['slug']}.*") if f.name != ".gitkeep"]
        if existing and not args.force:
            print(f"skip (already have): {existing[0]}")
            continue
        info = file_info(r["commons_file"], width=args.png_width)
        if not info:
            print(f"MISSING on Commons: {r['commons_file']} ({r['name']})")
            continue
        is_svg = info["mime"] == "image/svg+xml"
        if args.png_width and info["thumburl"]:
            url, ext = info["thumburl"], ".png"
        else:
            url = info["url"]
            ext = ".svg" if is_svg else Path(info["url"]).suffix.lower() or ".png"
        dest = out_dir / f"{r['slug']}{ext}"
        if dest.exists() and not args.force:
            print(f"skip (exists): {dest}")
        else:
            resp = session.get(url, timeout=60)
            resp.raise_for_status()
            dest.write_bytes(resp.content)
            print(f"saved {dest}")
            time.sleep(1.5)
        r["license"] = info["license"]
        r["attribution"] = info["attribution"]
        r["source_url"] = info["description_url"] or ""
        write_manifest(rows)


def cmd_index(args):
    rows = read_manifest()
    index = []
    lines = ["| Channel | Logo | License | Source |", "|---|---|---|---|"]
    for r in rows:
        files = [f for f in LOGO_DIR.glob(f"{r['slug']}.*") if f.name != ".gitkeep"]
        files += [f for f in Path("logos_png").glob(f"{r['slug']}.*")] if not files else []
        if not files:
            continue
        f = files[0]
        index.append({
            "name": r["name"], "slug": r["slug"], "file": f.as_posix(),
            "license": r["license"], "source": r["source_url"],
            "attribution": r["attribution"],
        })
        src = f"[link]({r['source_url']})" if r["source_url"] else "-"
        lines.append(f"| {r['name']} | <img src=\"{f.as_posix()}\" height=\"32\"> | {r['license'] or '?'} | {src} |")
    Path("logos.json").write_text(json.dumps(index, indent=2))
    Path("LOGO_TABLE.md").write_text("\n".join(lines) + "\n")
    print(f"Wrote logos.json and LOGO_TABLE.md ({len(index)} logos)")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search")
    s.add_argument("--only", help="comma-separated slugs to (re)search")
    s.add_argument("--redo", action="store_true", help="re-search all non-approved rows")
    s.set_defaults(fn=cmd_search)
    sh = sub.add_parser("show")
    sh.add_argument("slug")
    sh.add_argument("--query", help="custom Commons search text")
    sh.set_defaults(fn=cmd_show)
    st = sub.add_parser("set")
    st.add_argument("slug")
    st.add_argument("file")
    st.set_defaults(fn=cmd_set)
    d = sub.add_parser("download")
    d.add_argument("--all", action="store_true", help="include rows not yet approved")
    d.add_argument("--force", action="store_true")
    d.add_argument("--png-width", type=int, default=None)
    d.set_defaults(fn=cmd_download)
    i = sub.add_parser("index")
    i.set_defaults(fn=cmd_index)
    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
