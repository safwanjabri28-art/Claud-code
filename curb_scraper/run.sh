#!/usr/bin/env bash
# CURB data pipeline — run from your terminal (where olx.com.lb is reachable).
set -e
pip install -r requirements.txt
python olx_harvest.py --pages 25 --out raw_listings.jsonl
python parse_clean.py --in raw_listings.jsonl --out clean_listings.jsonl --review review_queue.jsonl
python aggregate.py --in clean_listings.jsonl --out seed.json --min-n 3
echo "Done. Check seed.json, and eyeball review_queue.jsonl for parser misses."
