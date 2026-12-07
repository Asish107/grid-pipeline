"""Run the ingest Lambda's code on your laptop, one step at a time.

It uses the SAME functions as the real Lambda (src/ingest/handler.py), but:
  - pauses after every step so you can read what happened
  - saves the file to ./data/landing/ on your laptop instead of S3
    (so it doesn't add anything to the real pipeline)

Run from the repo root:
    uv run python scripts/walkthrough_ingest.py
Skip the pauses:
    uv run python scripts/walkthrough_ingest.py --no-pause
"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# --- Setup: pretend to be the Lambda ---------------------------------------
# In AWS, Terraform gives the Lambda these environment variables and its own
# permissions. On your laptop we set them by hand and use your `rag` profile.
os.environ.setdefault("AWS_PROFILE", "rag")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("EIA_KEY_PARAM", "/grid-pipeline/eia_api_key")

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src" / "ingest"))  # so `import handler` finds the Lambda code
import handler  # noqa: E402  (the real Lambda file)

PAUSE = "--no-pause" not in sys.argv


def step(title):
    print("\n" + "=" * 70)
    print(title)
    print("=" * 70)


def pause():
    if PAUSE:
        input("\n   [Enter] for the next step... ")


# --- Step 1 -----------------------------------------------------------------
step("STEP 1: get the EIA API key from AWS SSM Parameter Store")
print(f"   Vault entry name (from the environment): {os.environ['EIA_KEY_PARAM']}")
api_key = handler.get_api_key()
print(f"   Got a key {len(api_key)} characters long: {api_key[:4]}{'*' * (len(api_key) - 4)}")
print("   (Only the first 4 characters are shown. The key never appears in the code.)")
pause()

# --- Step 2 -----------------------------------------------------------------
step("STEP 2: work out the time window (last 72 hours, in UTC)")
now = datetime.now(timezone.utc)
start = (now - timedelta(hours=handler.LOOKBACK_HOURS)).strftime("%Y-%m-%dT%H")
end = now.strftime("%Y-%m-%dT%H")
print(f"   now   = {now:%Y-%m-%d %H:%M} UTC")
print(f"   start = {start}   (now minus {handler.LOOKBACK_HOURS} hours)")
print(f"   end   = {end}")
pause()

# --- Step 3 -----------------------------------------------------------------
dataset = handler.DATASETS["region"]
step("STEP 3: ask EIA for ONE page (the first 5,000 rows)")
print(f"   Dataset: region  ->  {handler.EIA_BASE}{dataset['route']}")
page = handler.fetch_page(api_key, dataset["route"], dataset["series_col"], start, end, offset=0)
print(f"   EIA says there are {int(page['total']):,} rows in total for this window.")
print(f"   This page has {len(page['data']):,} rows. The first one:")
print("   " + json.dumps(page["data"][0], indent=2).replace("\n", "\n   "))
pause()

# --- Step 4 -----------------------------------------------------------------
step("STEP 4: pagination, keep asking until we have every row")
rows, offset, n = [], 0, 0
while True:
    n += 1
    page = handler.fetch_page(api_key, dataset["route"], dataset["series_col"], start, end, offset)
    rows.extend(page["data"])
    print(f"   request {n}: offset={offset:>6,}  got {len(page['data']):>5,} rows  -> {len(rows):>6,} so far")
    offset += handler.PAGE_SIZE
    if offset >= int(page["total"]):
        print(f"   offset {offset:,} >= total {int(page['total']):,}  ->  stop")
        break
pause()

# --- Step 5 -----------------------------------------------------------------
step("STEP 5: look at what we downloaded")
by_type = {}
for r in rows:
    by_type[r["type"]] = by_type.get(r["type"], 0) + 1
print(f"   regions: {len({r['respondent'] for r in rows})}")
print(f"   hours:   {len({r['period'] for r in rows})}")
print(f"   rows per metric: {by_type}")
print(f"   is 'value' text or a number?  {type(rows[0]['value']).__name__}  ->  {rows[0]['value']!r}")
pause()

# --- Step 6 -----------------------------------------------------------------
step("STEP 6: turn the rows into NDJSON (one JSON object per line) + ingested_at")
ingested_at = now.isoformat()
lines = [json.dumps({**r, "ingested_at": ingested_at}) for r in rows]
print("   First 2 lines of the file:")
for line in lines[:2]:
    print("   " + line)
key = f"{dataset['prefix']}/run_date={now:%Y-%m-%d}/run_{now:%Y%m%dT%H%M%S}Z.json"
print(f"\n   In AWS this would be saved to S3 as:\n   s3://<raw bucket>/{key}")
pause()

# --- Step 7 -----------------------------------------------------------------
step("STEP 7: save it (to your laptop, not S3)")
out = REPO / "data" / "landing" / key
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text("\n".join(lines))
print(f"   Wrote {len(lines):,} lines, {out.stat().st_size / 1e6:.1f} MB")
print(f"   -> {out.relative_to(REPO)}")
print("\nDone. Open that file in your editor and scroll through it.")
