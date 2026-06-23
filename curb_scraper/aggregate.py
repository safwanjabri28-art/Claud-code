#!/usr/bin/env python3
"""
CURB scraper - Stage 3: aggregate -> seed.json.

Input : clean_listings.jsonl (from parse_clean.py)
Output: seed.json            (matches the app's CarModel shape)

Groups cleaned rows by (make, model, year) and computes median / p25 / p75 /
sample size / avg km. Only emits a model-year when n >= --min-n (default 3);
thinner years are skipped (the app shows "low data"). Per model it also derives
a real resale curve from the year ladder - median_price(age N) / median_price
(age 0) - which is the killer feature the spec calls out. `presence`/`parts`
are NOT scraped; they're left null for in-app crowdsourcing / manual seeding.

Usage:
    python aggregate.py --in clean_listings.jsonl --out seed.json --min-n 3
"""
import argparse, json, statistics, time, sys
from collections import defaultdict

# Origin lookup so the app's Origin filter works out of the box.
ORIGIN = {
    "Toyota": "Japanese", "Lexus": "Japanese", "Nissan": "Japanese",
    "Infiniti": "Japanese", "Honda": "Japanese", "Acura": "Japanese",
    "Mazda": "Japanese", "Mitsubishi": "Japanese", "Suzuki": "Japanese",
    "Subaru": "Japanese", "Isuzu": "Japanese",
    "Kia": "Korean", "Hyundai": "Korean", "Genesis": "Korean",
    "SsangYong": "Korean",
    "Mercedes": "German", "BMW": "German", "Audi": "German",
    "Volkswagen": "German", "Porsche": "German", "Opel": "German",
    "Mini": "British", "Land Rover": "British", "Jaguar": "British",
    "Chevrolet": "American", "GMC": "American", "Ford": "American",
    "Dodge": "American", "Jeep": "American", "Chrysler": "American",
    "Cadillac": "American", "Lincoln": "American", "Tesla": "American",
    "MG": "Chinese", "Chery": "Chinese", "Geely": "Chinese",
    "Changan": "Chinese", "Haval": "Chinese", "BYD": "Chinese",
    "Exeed": "Chinese", "JAC": "Chinese", "Great Wall": "Chinese",
    "Jetour": "Chinese", "Bestune": "Chinese", "DFSK": "Chinese",
    "BAIC": "Chinese", "GAC": "Chinese", "Hongqi": "Chinese",
    "Xiaomi": "Chinese", "Wuling": "Chinese", "Avatr": "Chinese",
    "ROX": "Chinese", "IM Motors": "Chinese", "M Hero": "Chinese",
    "Voyah": "Chinese", "Zeekr": "Chinese", "Lynk & Co": "Chinese",
    "Tank": "Chinese", "Skywell": "Chinese",
    "Maserati": "Italian", "Ferrari": "Italian", "Alfa Romeo": "Italian",
    "Abarth": "Italian", "Lamborghini": "Italian",
    "Bentley": "British", "Rolls Royce": "British", "Aston Martin": "British",
    "Dacia": "Romanian", "Smart": "German", "Hummer": "American",
}

CHINESE = {m for m, o in ORIGIN.items() if o == "Chinese"}


def pct(sorted_vals, p):
    """Nearest-rank-ish percentile on an already-sorted list."""
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = k - lo
    return round(sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inp", default="clean_listings.jsonl")
    ap.add_argument("--out", default="seed.json")
    ap.add_argument("--min-n", type=int, default=3)
    ap.add_argument("--market", default="LB")
    args = ap.parse_args()

    # (make, model) -> year -> list of rows
    groups = defaultdict(lambda: defaultdict(list))
    with open(args.inp, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            if not (r.get("make") and r.get("model") and r.get("year")
                    and r.get("price_usd")):
                continue
            groups[(r["make"], r["model"])][r["year"]].append(r)

    models = []
    this_year = int(time.strftime("%Y"))

    for (make, model), by_year in sorted(groups.items()):
        prices = []
        for year, rows in sorted(by_year.items()):
            ps = sorted(p["price_usd"] for p in rows if p.get("price_usd"))
            if len(ps) < args.min_n:
                continue
            kms = [p["km"] for p in rows if p.get("km") is not None]
            prices.append({
                "year": year,
                "median": round(statistics.median(ps)),
                "p25": pct(ps, 0.25),
                "p75": pct(ps, 0.75),
                "n": len(ps),
                "avgKm": round(statistics.mean(kms)) if kms else None,
            })

        if not prices:
            continue  # whole model too thin

        # Resale curve: median(age N) / median(age 0). Age 0 = newest year we
        # actually have data for. Only emit ages we can back with real numbers.
        by_yr_median = {p["year"]: p["median"] for p in prices}
        base_year = max(by_yr_median)
        base_price = by_yr_median[base_year]
        resale = []
        for age in range(0, 8):
            yr = base_year - age
            if yr in by_yr_median and base_price:
                resale.append({"age": age,
                               "ret": round(by_yr_median[yr] / base_price, 3)})

        models.append({
            "make": make,
            "model": model,
            "origin": ORIGIN.get(make),
            "chineseWave": make in CHINESE,
            "prices": prices,
            "resaleCurve": resale,
            "sampleSize": sum(p["n"] for p in prices),
            "presence": None,   # crowdsourced in-app, not scraped
            "parts": None,      # manual importer/mechanic input, not scraped
            "ev": None,
        })

    # Most-data-first: the spec says ship ~15 high-volume models, not the catalogue.
    models.sort(key=lambda m: m["sampleSize"], reverse=True)

    out = {
        "market": args.market,
        "updated_at": time.strftime("%Y-%m-%d"),
        "min_n": args.min_n,
        "model_count": len(models),
        "models": models,
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    total_rows = sum(m["sampleSize"] for m in models)
    print(f"Wrote {len(models)} models ({total_rows} aggregated listings) "
          f"to {args.out}", file=sys.stderr)
    print("Top models by sample size:", file=sys.stderr)
    for m in models[:15]:
        yrs = f"{min(p['year'] for p in m['prices'])}-{max(p['year'] for p in m['prices'])}"
        print(f"  {m['make']} {m['model']:<16} n={m['sampleSize']:<4} years {yrs}",
              file=sys.stderr)


if __name__ == "__main__":
    main()
