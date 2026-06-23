#!/usr/bin/env python3
"""
CURB scraper - Stage 2: parse + clean.

Input : raw_listings.jsonl   (from olx_harvest.py)
Output: clean_listings.jsonl (rows good enough for aggregation)
        review_queue.jsonl    (low-confidence rows to eyeball, NOT aggregated)

OLX already hands us structured make/model/year/price/km (see harvester), so
this stage is mostly normalisation + sanity filtering rather than the heavy
free-text NLP the spec anticipated. We still:
  - normalise OLX make/model strings to canonical app names ("Mercedes-Benz"
    -> "Mercedes", "GLC-Class" -> "GLC"),
  - fall back to title regex when a structured field is missing,
  - pull trim/condition perks out of the title,
  - drop junk (placeholder prices, implausible year/mileage, dupes),
  - score confidence; low-confidence rows go to the review queue.

Usage:
    python parse_clean.py --in raw_listings.jsonl \
        --out clean_listings.jsonl --review review_queue.jsonl
"""
import argparse, json, re, sys

# --- cleaning thresholds (from SCRAPER_SPEC) -------------------------------
PRICE_MIN = 1500
PRICE_MAX = 250000
KM_MAX = 500000
YEAR_MIN = 1980
YEAR_MAX = 2027

# --- make normalisation: OLX label -> canonical app make -------------------
MAKE_CANON = {
    "mercedes-benz": "Mercedes", "mercedes": "Mercedes", "merc": "Mercedes",
    "bmw": "BMW", "volkswagen": "Volkswagen", "vw": "Volkswagen",
    "toyota": "Toyota", "lexus": "Lexus", "nissan": "Nissan",
    "infiniti": "Infiniti", "honda": "Honda", "acura": "Acura",
    "mazda": "Mazda", "mitsubishi": "Mitsubishi", "suzuki": "Suzuki",
    "kia": "Kia", "hyundai": "Hyundai", "genesis": "Genesis",
    "chevrolet": "Chevrolet", "chevy": "Chevrolet", "gmc": "GMC",
    "ford": "Ford", "dodge": "Dodge", "jeep": "Jeep", "chrysler": "Chrysler",
    "cadillac": "Cadillac", "lincoln": "Lincoln", "tesla": "Tesla",
    "audi": "Audi", "porsche": "Porsche", "volvo": "Volvo",
    "land rover": "Land Rover", "range rover": "Land Rover",
    "jaguar": "Jaguar", "mini": "Mini", "peugeot": "Peugeot",
    "renault": "Renault", "citroen": "Citroen", "fiat": "Fiat",
    "skoda": "Skoda", "seat": "Seat", "opel": "Opel",
    # Chinese wave (CURB's wedge)
    "mg": "MG", "chery": "Chery", "geely": "Geely", "changan": "Changan",
    "haval": "Haval", "byd": "BYD", "exeed": "Exeed", "jac": "JAC",
    "great wall": "Great Wall", "jetour": "Jetour", "bestune": "Bestune",
    "dfsk": "DFSK", "baic": "BAIC", "gac": "GAC", "hongqi": "Hongqi",
    "subaru": "Subaru", "isuzu": "Isuzu", "ssangyong": "SsangYong",
    "dacia": "Dacia", "smart": "Smart", "alfa romeo": "Alfa Romeo",
    "maserati": "Maserati", "bentley": "Bentley", "ferrari": "Ferrari",
    "rolls royce": "Rolls Royce", "rolls-royce": "Rolls Royce",
    "aston martin": "Aston Martin", "lamborghini": "Lamborghini",
    "hummer": "Hummer", "abarth": "Abarth",
    # newer Chinese arrivals seen in LB listings
    "xiaomi": "Xiaomi", "wuling": "Wuling", "avatr": "Avatr",
    "rox": "ROX", "im motors": "IM Motors", "m hero": "M Hero",
    "voyah": "Voyah", "zeekr": "Zeekr", "lynk & co": "Lynk & Co",
    "lynk&co": "Lynk & Co", "tank": "Tank", "skywell": "Skywell",
    # Arabic aliases
    "مرسيدس": "Mercedes", "تويوتا": "Toyota", "بي ام دبليو": "BMW",
}

# --- model cleanup: strip OLX's "-Class"/"-Series" decoration --------------
MODEL_STRIP = ["-Class", " Class", "-Series", " Series"]

# trim / perk / condition tokens worth keeping (feed the trim layer later)
PERK_PATTERNS = {
    "4MATIC": r"\b4\s*-?\s*matic\b",
    "AMG": r"\bamg\b",
    "M-Sport": r"\bm[\s-]?sport\b",
    "S-Line": r"\bs[\s-]?line\b",
    "xDrive": r"\bxdrive\b",
    "quattro": r"\bquattro\b",
    "GXR": r"\bgxr\b",
    "GT-Line": r"\bgt[\s-]?line\b",
    "Sport": r"\bsport\b",
    "Limited": r"\blimited\b",
    "Full-Options": r"\bfull\s*option",
    "Turbo": r"\bturbo\b|\b\d\.\dt\b",
    "Hybrid": r"\bhybrid\b",
    "V6": r"\bv6\b",
    "V8": r"\bv8\b",
    "AWD": r"\bawd\b|\b4wd\b|\b4x4\b",
}

CONDITION_FLAGS = {
    "clean_carfax": r"clean\s*carfax|carfax\s*clean|0\s*accident|no\s*accident",
    "company_source": r"company\s*source|from\s*company|dealer",
    "foreign_spec": r"\bajnabi|أجنبي|foreign\s*spec",
    "warranty": r"\bwarranty\b|under\s*warranty",
    "new": r"\bbrand\s*new\b|\bbrandnew\b",
}

YEAR_RE = re.compile(r"\b(19[89]\d|20[0-2]\d)\b")
KM_RE = re.compile(r"([\d,]{2,})\s*(?:km|km\.|كم)\b", re.I)
MILES_RE = re.compile(r"([\d,]{2,})\s*(?:miles|mi)\b", re.I)


def to_int(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return int(v)
    s = re.sub(r"[^\d.]", "", str(v))
    if not s:
        return None
    try:
        return int(float(s))
    except ValueError:
        return None


def canon_make(raw_make, title):
    if raw_make:
        key = str(raw_make).strip().lower()
        if key in MAKE_CANON:
            return MAKE_CANON[key], 1.0
    # fall back: scan title against the lexicon
    low = (title or "").lower()
    for key, canon in MAKE_CANON.items():
        if re.search(r"\b" + re.escape(key) + r"\b", low):
            return canon, 0.6
    return None, 0.0


# OLX placeholders sellers pick when they don't specify a real model.
MODEL_PLACEHOLDERS = {"other", "others", "other model", "غير ذلك", "أخرى"}


def canon_model(raw_model):
    if not raw_model:
        return None
    m = str(raw_model).strip()
    if m.lower() in MODEL_PLACEHOLDERS:
        return None  # treated as model_missing -> dropped, not a seed model
    for suf in MODEL_STRIP:
        if m.endswith(suf):
            m = m[: -len(suf)].strip()
            break
    return m or None


def extract_year(raw_year, title):
    y = to_int(raw_year)
    if y and YEAR_MIN <= y <= YEAR_MAX:
        return y, 1.0
    m = YEAR_RE.search(title or "")
    if m:
        return int(m.group(1)), 0.6
    return None, 0.0


def extract_km(raw_km, title):
    k = to_int(raw_km)
    if k is not None and 0 <= k <= KM_MAX:
        return k, 1.0
    m = KM_RE.search(title or "")
    if m:
        return to_int(m.group(1)), 0.5
    m = MILES_RE.search(title or "")
    if m:
        v = to_int(m.group(1))
        return int(v * 1.609) if v is not None else None, 0.5
    return None, 0.0


def extract_perks(title):
    low = (title or "").lower()
    perks = [name for name, pat in PERK_PATTERNS.items() if re.search(pat, low)]
    flags = {name: bool(re.search(pat, low)) for name, pat in CONDITION_FLAGS.items()}
    return perks, {k: v for k, v in flags.items() if v}


def clean_row(raw):
    title = raw.get("title") or ""
    reasons = []

    price = to_int(raw.get("price_usd"))
    if price is None:
        reasons.append("no_price")
    elif price < PRICE_MIN:
        reasons.append("price_below_floor")
    elif price > PRICE_MAX:
        reasons.append("price_above_ceiling")

    make, mk_conf = canon_make(raw.get("make"), title)
    if not make:
        reasons.append("make_unresolved")

    model = canon_model(raw.get("model"))
    if not model:
        reasons.append("model_missing")

    year, yr_conf = extract_year(raw.get("year"), title)
    if not year:
        reasons.append("year_missing")

    km, km_conf = extract_km(raw.get("km"), title)
    if km is not None and km > KM_MAX:
        reasons.append("km_absurd")

    perks, cond_flags = extract_perks(title)

    confidence = round((mk_conf + yr_conf + (0.0 if km is None else km_conf)) / 3.0, 2)

    row = {
        "source": raw.get("source"),
        "external_id": raw.get("external_id"),
        "make": make,
        "model": model,
        "year": year,
        "price_usd": price,
        "km": km,
        "perks": perks,
        "condition_flags": cond_flags,
        "spec_source": raw.get("spec_source"),
        "condition": raw.get("condition"),
        "location": raw.get("location"),
        "title": title,
        "url": raw.get("url"),
        "date": raw.get("date"),
        "confidence": confidence,
        "_reasons": reasons,
    }
    return row, reasons


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inp", default="raw_listings.jsonl")
    ap.add_argument("--out", default="clean_listings.jsonl")
    ap.add_argument("--review", default="review_queue.jsonl")
    args = ap.parse_args()

    seen = set()  # (make, model, year, price, km) for duplicate detection
    kept = dropped = reviewed = 0
    drop_reasons = {}

    with open(args.inp, encoding="utf-8") as f, \
            open(args.out, "w", encoding="utf-8") as out, \
            open(args.review, "w", encoding="utf-8") as rev:
        for line in f:
            line = line.strip()
            if not line:
                continue
            raw = json.loads(line)
            row, reasons = clean_row(raw)

            # hard drops: anything that fails a sanity filter
            hard = [r for r in reasons if r not in ()]
            if hard:
                dropped += 1
                for r in hard:
                    drop_reasons[r] = drop_reasons.get(r, 0) + 1
                continue

            dup_key = (row["make"], row["model"], row["year"],
                       row["price_usd"], row["km"])
            if dup_key in seen:
                dropped += 1
                drop_reasons["duplicate"] = drop_reasons.get("duplicate", 0) + 1
                continue
            seen.add(dup_key)

            row.pop("_reasons", None)
            if row["confidence"] < 0.5:
                rev.write(json.dumps(row, ensure_ascii=False) + "\n")
                reviewed += 1
            else:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                kept += 1

    print(f"kept={kept}  review={reviewed}  dropped={dropped}", file=sys.stderr)
    if drop_reasons:
        print("drop reasons:", file=sys.stderr)
        for r, c in sorted(drop_reasons.items(), key=lambda x: -x[1]):
            print(f"  {r}: {c}", file=sys.stderr)


if __name__ == "__main__":
    main()
