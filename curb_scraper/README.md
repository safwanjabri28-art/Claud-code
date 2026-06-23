# CURB scraper — OLX Lebanon → `seed.json`

Three-stage pipeline that turns public OLX Lebanon car listings into clean
**per-model-year price statistics** for the CURB app. See `SCRAPER_SPEC.md`
for the full design.

```
[1 HARVEST]  olx_harvest.py  → raw_listings.jsonl   (one listing per line)
[2 CLEAN]    parse_clean.py  → clean_listings.jsonl (+ review_queue.jsonl)
[3 AGGREGATE] aggregate.py   → seed.json            (app-ready statistics)
```

## Run it

```bash
pip install -r requirements.txt
./run.sh            # harvests 25 pages, then cleans + aggregates
```

Or stage by stage:

```bash
python olx_harvest.py  --pages 25 --out raw_listings.jsonl
python parse_clean.py  --in raw_listings.jsonl --out clean_listings.jsonl --review review_queue.jsonl
python aggregate.py    --in clean_listings.jsonl --out seed.json --min-n 3
```

## How it actually works (important)

OLX Lebanon is React-rendered and embeds every listing as structured JSON in
the page's `<script id="__NEXT_DATA__">` blob. We read that directly — it is
far cleaner than scraping HTML cards.

Key gotcha: the listing object's **top-level `price` field is a `"0.00"`
placeholder** and must not be trusted. The real values live in:

- `extraFields` → `price` (USD int), `year`, `mileage` (km)
- `formattedExtraFields` → clean human strings for `make` ("Mercedes-Benz")
  and `model` ("GLC-Class")

Because make/model/year/price/km arrive pre-structured, Stage 2 is mostly
**normalisation + sanity filtering** rather than heavy free-text NLP:

- canonicalise make ("Mercedes-Benz" → "Mercedes") and strip OLX model
  decoration ("GLC-Class" → "GLC");
- fall back to title regex only when a structured field is missing;
- pull trim/condition perks (4MATIC, AMG, clean carfax, company source…) from
  the title;
- drop junk per the spec: price < $1,500 or > $250,000, implausible year,
  mileage > 500,000 km, duplicates;
- low-confidence rows go to `review_queue.jsonl`, not into the seed.

Stage 3 groups by `(make, model, year)`, emits **median / p25 / p75 / n /
avgKm** (median, never mean — kills optimistic asking outliers), only keeps
model-years with `n >= --min-n` (default 3), and derives a **real resale
curve** per model: `median(age N) / median(age 0)`. `presence` and `parts`
are left `null` — they're not scrapeable (crowdsourced / manual layers).

## Output shape (`seed.json`)

```json
{
  "market": "LB",
  "updated_at": "2026-06-23",
  "models": [
    {
      "make": "Mercedes", "model": "C", "origin": "German", "chineseWave": false,
      "prices": [
        { "year": 2017, "median": 21000, "p25": 18525, "p75": 22425, "n": 6, "avgKm": 85333 }
      ],
      "resaleCurve": [ { "age": 0, "ret": 1.0 }, { "age": 5, "ret": 0.42 } ],
      "presence": null, "parts": null, "ev": null
    }
  ]
}
```

## Legal / etiquette

Public data only. Real User-Agent, 2–4 s between requests, exponential backoff
on 429. We extract **price statistics**, not listing content: `seed.json`
carries no titles, descriptions, photos, or URLs. The raw/intermediate JSONL
files contain listing text and are **git-ignored** — do not commit or
republish them. Facebook is ToS-hostile; treat it as a manual/assisted Phase-2
source only (see spec), never an automated scraper.

## Data note

`seed.json` is committed as the pipeline's deliverable. It's a snapshot from a
single 25-page run (~1,000 listings → ~28 models with n≥3). Re-run weekly
(cron) to build price history; bump `--pages` for deeper coverage and more
models clearing the `n≥3` bar.
