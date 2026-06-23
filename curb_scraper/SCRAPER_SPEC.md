# CURB — Data Pipeline / Scraper Spec

> Goal: turn messy public car listings into clean **per-model-year price statistics**
> for the Lebanon market (then other markets), output as `seed.json` for the app.
> This is the moat. The app is easy; THIS is the defensible work.
>
> ⚠️ Legal: scrape only public data, respect robots.txt + rate limits, and DO NOT
> republish raw listings or copyrighted text. You are extracting *price statistics*
> (averages per model-year), not copying anyone's content. Check each site's ToS.
> Facebook scraping violates its ToS — treat FB as a manual/assisted source, not an
> automated one (see Phase 2).

---

## Architecture (3 stages)

```
[1 HARVEST] raw listings → raw_listings.jsonl
[2 PARSE+CLEAN] messy free-text → structured rows (make, model, year, trim, price, km)
[3 AGGREGATE] group by model+year → median price, sample size, resale curve → seed.json
```

Keep the three stages separate so you can re-run parsing without re-harvesting.
Language: Python (requests + BeautifulSoup/lxml, or Playwright for JS-rendered pages).
Schedule: weekly cron. Each run appends, timestamped, so you build price *history*.

---

## STAGE 1 — HARVEST

### Source A: OLX / dubizzle Lebanon (PRIMARY — do this first)
- Base listing pages (paginate `?page=N`):
  - `https://www.olx.com.lb/vehicles/cars-for-sale/`
- Each card exposes: price (USD), title (free-text), year, mileage (km), location, date.
- Per-listing detail page has make/model/trim fields more cleanly when present.
- Implementation:
  - Set a real User-Agent, 1 request / 2–4 s, exponential backoff on 429.
  - Prefer their internal JSON/API endpoint if the page is React-rendered (inspect
    Network tab; many OLX pages return JSON you can hit directly — far cleaner than HTML).
  - Save each listing raw: `{source:"olx", url, price_usd, title, year, km, location, date, scraped_at}`
- Stop condition: stop paginating when listings are older than your window (e.g. 90 days)
  or you hit the last page.

### Source B: Facebook (PHASE 2 — assisted, not automated)
- Marketplace: `facebook.com/marketplace/106188806084417/cars/` (Beirut) + filters.
- Groups: "Buy & Sell CARS - Lebanon", "Old cars lebanon", "Used Cars for SALE in Lebanon".
- Reality: login-walled, anti-bot, ToS-hostile. DO NOT build an automated FB scraper.
- Instead, Phase-2 options (pick later, only if OLX volume is insufficient):
  1. **Manual/CSV intake** — paste/export listings periodically into the same pipeline.
  2. **Official Meta Graph API** for *your own* group/page only (not others').
  3. A human (you/VA) logs the ~20 most relevant listings/week by hand.
- ⚠️ Watch junk prices: FB Marketplace classic-car listings show placeholder values like
  "LBP 5,670" — filter out anything below a sane USD floor (see cleaning rules).

### Future markets (same code, new config)
- UAE: dubizzle.com (UAE), yallamotor.com, hatla2ee
- KSA: syarah.com, hatla2ee, opensooq
- Each market = a new harvester config + its own currency handling.

---

## STAGE 2 — PARSE + CLEAN (the hard part)

Listing titles are chaotic, bilingual, option-stuffed. Real examples to design against:
- `"mercedes C 300 4 MATIC /// AMG full options black ... 90,000 km 2017"` → $17,700
- `"2018 GLC 300 4 matic gray on black clean carfax 0 accident"` → $24,000
- `"•Toyota Corolla : -Model: 2023! -30 000 Km! -Company Source!"` → $20,300

### Extraction rules
1. **Year**: regex `\b(19[89]\d|20[0-2]\d)\b`; cross-check with any structured year field.
2. **Make**: match against a known make lexicon (Toyota, Mercedes, BMW, Kia, MG, Chery,
   Geely, Haval, BYD, …) incl. Arabic spellings (مرسيدس، تويوتا، …) and aliases
   ("merc"→Mercedes, "chevy"→Chevrolet).
3. **Model**: per-make model lexicon + fuzzy match (handle "C300"/"C 300"/"C-300",
   "Grand Cherokee"/"GC", "Land Cruiser"/"LC"/"لاند كروزر").
4. **Trim/engine**: capture tokens like 4MATIC, AMG, GXR, S-line, Sterling, Dynamic, 2.0T,
   V6 — store as a list of `perks/flags`. (This feeds the trim layer later.)
5. **Mileage**: regex for `km`/`كم`/`miles`; normalize miles→km (×1.609).
6. **Price**: parse USD; if LBP, convert at current parallel rate (config value) — but flag
   LBP listings, they're rarer and noisier.
7. **Condition signals**: detect "clean carfax", "0 accident", "company source",
   "ajnabiye"/أجنبية (foreign-spec) — store as boolean flags; they shift price.

### Cleaning / sanity filters (drop the row if…)
- price_usd < 1500 or > 250000 (kills placeholder/junk like the LBP 5,670 FB ads)
- year missing or implausible
- make not resolved with confidence
- obvious duplicate (same title+price+km within 14 days)
- mileage absurd (>500,000 km)

Keep a `confidence` score per row; low-confidence rows go to a review queue, not seed.json.

---

## STAGE 3 — AGGREGATE → seed.json

Group cleaned rows by `(make, model, year)` and compute:
- `median_price` (USE MEDIAN, not mean — kills the optimistic-asking outliers)
- `p25` / `p75` (the realistic negotiating band)
- `sample_size` (n) — **show this in-app; trust scales with n**
- `avg_km`
- Only emit a model-year if `sample_size >= 3` (else mark "low data").

### Derive the model-level scores from the data (replaces hand-scoring)
- **Resale %** = median_price(age 5) / median_price(age 0), per model, computed across the
  year curve you now have. This is the killer feature — a *real* resale curve, not a guess.
- **Depreciation slope** = fit price vs age; gives you `priceAt(year)` for years with thin data.
- Keep **presence** and **parts** as separate layers (NOT scrapeable):
  - presence → crowdsourced in-app voting (seed with current hand values).
  - parts → manual importer/mechanic input (seed with current hand values).

### Output shape (matches the app's CarModel)
```json
{
  "market": "LB",
  "updated_at": "2026-06-23",
  "models": [
    {
      "make": "Mercedes", "model": "C300", "body": "Sedan", "origin": "German",
      "generations": [
        { "code": "W204", "yearStart": 2008, "yearEnd": 2014 },
        { "code": "W205", "yearStart": 2015, "yearEnd": 2021 }
      ],
      "prices": [
        { "year": 2017, "median": 18200, "p25": 16500, "p75": 20000, "n": 11, "avgKm": 95000 }
      ],
      "resaleCurve": [ { "age": 0, "ret": 1.0 }, { "age": 5, "ret": 0.46 } ],
      "presence": 70,            // crowdsourced/seeded, not scraped
      "parts": "OK",             // manual, not scraped
      "ev": false
    }
  ]
}
```

The app reads this `seed.json` offline (Isar). A weekly job regenerates it and the app
syncs the diff. No backend needed for v1 — ship the JSON in the bundle, update via a
hosted file later.

---

## Build order for Claude Code
1. OLX harvester (Stage 1, Source A) → `raw_listings.jsonl`. Get 500+ rows first.
2. Parser + cleaner (Stage 2) with the make/model lexicons. Eyeball the output.
3. Aggregator (Stage 3) → `seed.json` with median + n + resale curve.
4. Wire `seed.json` into the Flutter app (replaces the hardcoded MODELS array).
5. ONLY THEN consider Facebook (Phase 2, manual intake) if OLX volume is thin.

Reminder: ship with ~15 high-volume Lebanon models that have good `n`, not the whole
catalogue. Coverage grows as the scrape matures.
