#!/usr/bin/env python3
"""
CURB scraper - Stage 1: OLX Lebanon harvester.

Output: raw_listings.jsonl (one JSON object per line).

OLX Lebanon is React-rendered and ships the listing data inside the
<script id="__NEXT_DATA__"> blob. That JSON is FAR cleaner than the HTML:
every listing object carries an `extraFields` block (price/year/mileage as
real numbers) and a `formattedExtraFields` list (clean make/model strings).
We extract those structured fields directly - no fragile title regex needed
at the harvest stage. The visible top-level `price` is often "0.00" (a
placeholder), so it must NOT be trusted; the real price is extraFields.price.

Usage:
    python olx_harvest.py --pages 25 --out raw_listings.jsonl

Be a good citizen: real User-Agent, 2-4s between requests, backoff on 429.
Scrape public data only; you are extracting price STATISTICS, not republishing
listings.
"""
import argparse, json, time, random, re, sys
import requests

BASE = "https://www.olx.com.lb/vehicles/cars-for-sale/"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9,ar;q=0.8",
}


def fetch(url, tries=4):
    for i in range(tries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=20)
            if r.status_code == 429:
                wait = (2 ** i) + random.random()
                print(f"  429, backing off {wait:.1f}s", file=sys.stderr)
                time.sleep(wait); continue
            r.raise_for_status()
            return r.text
        except requests.RequestException as e:
            print(f"  retry {i+1}: {e}", file=sys.stderr)
            time.sleep((2 ** i) + random.random())
    return None


def extract_listings(html):
    """Pull listing objects out of __NEXT_DATA__. A real listing object is a
    dict carrying `externalID`, an `extraFields` block and a `title` - that's
    how we tell listings apart from the many other dicts in the blob."""
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(1))
    except json.JSONDecodeError:
        return None
    found = []
    seen_ids = set()

    def walk(o):
        if isinstance(o, dict):
            if "externalID" in o and isinstance(o.get("extraFields"), dict) \
                    and "title" in o:
                ext = str(o.get("externalID"))
                if ext not in seen_ids:
                    seen_ids.add(ext)
                    found.append(o)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(data)
    return found or None


def _fmt_lookup(formatted):
    """formattedExtraFields is a list of {attribute, formattedValue}; turn it
    into a flat {attribute: formattedValue} dict of clean human strings."""
    out = {}
    if isinstance(formatted, list):
        for item in formatted:
            if isinstance(item, dict) and item.get("attribute"):
                out[item["attribute"]] = item.get("formattedValue")
    return out


def normalize(raw):
    """Coerce an OLX listing object into one flat raw record carrying the real
    structured fields. We keep both the raw extraFields numbers and the
    human-readable formatted make/model so Stage 2 can pick the best source."""
    ef = raw.get("extraFields") or {}
    fmt = _fmt_lookup(raw.get("formattedExtraFields"))

    slug = raw.get("slug") or ""
    ext = raw.get("externalID")
    url = f"https://www.olx.com.lb/ad/{slug}-ID{ext}.html" if slug and ext else ""

    loc = raw.get("location")
    if isinstance(loc, list):
        location = ", ".join(
            l.get("name") for l in loc if isinstance(l, dict) and l.get("name")
        )
    else:
        location = ""

    created = raw.get("createdAt")
    try:
        date = time.strftime("%Y-%m-%d", time.gmtime(int(created))) if created else ""
    except (ValueError, TypeError, OSError):
        date = ""

    return {
        "source": "olx",
        "external_id": str(ext) if ext is not None else "",
        "title": str(raw.get("title") or "")[:300],
        # Real numeric price from extraFields - NOT the "0.00" top-level field.
        "price_usd": ef.get("price"),
        "price_type": ef.get("price_type"),         # "price" vs negotiable etc.
        "year": ef.get("year"),
        "km": ef.get("mileage"),
        "make": fmt.get("make"),                    # clean: "Mercedes-Benz"
        "model": fmt.get("model"),                  # clean: "GLC-Class"
        "version": ef.get("version") or fmt.get("version"),  # trim free-text
        "fuel": fmt.get("petrol"),
        "transmission": fmt.get("transmission"),
        "condition": fmt.get("new_used"),           # New / Used
        "spec_source": ef.get("source"),            # canada / company / gcc ...
        "color": fmt.get("color"),
        "location": location,
        "url": url,
        "date": date,
        "scraped_at": time.strftime("%Y-%m-%d"),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=25)
    ap.add_argument("--out", default="raw_listings.jsonl")
    args = ap.parse_args()

    seen = set()
    n = 0
    empty_pages = 0
    with open(args.out, "w", encoding="utf-8") as f:
        for page in range(1, args.pages + 1):
            url = f"{BASE}?page={page}"
            print(f"[{page}/{args.pages}] {url}", file=sys.stderr)
            html = fetch(url)
            if not html:
                print("  no html, stopping", file=sys.stderr)
                break
            rows = extract_listings(html)
            if not rows:
                print("  0 listings parsed - selectors may need updating",
                      file=sys.stderr)
                empty_pages += 1
                if empty_pages >= 2:
                    print("  two empty pages in a row, stopping", file=sys.stderr)
                    break
                continue
            empty_pages = 0
            page_new = 0
            for raw in rows:
                rec = normalize(raw)
                key = rec["external_id"] or (rec["title"], rec["price_usd"])
                if key in seen:
                    continue
                seen.add(key)
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                n += 1
                page_new += 1
            print(f"  +{page_new} new ({n} total)", file=sys.stderr)
            time.sleep(2 + random.random() * 2)
    print(f"\nWrote {n} listings to {args.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
