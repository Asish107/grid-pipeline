import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import boto3

EIA_URL = "https://api.eia.gov/v2/electricity/rto/region-data/data/"
PAGE_SIZE = 5000
LOOKBACK_HOURS = 72  # NG/TI arrive ~24h late, so re-pull 3 days each run

s3 = boto3.client("s3")
ssm = boto3.client("ssm")


def get_api_key():
    resp = ssm.get_parameter(Name=os.environ["EIA_KEY_PARAM"], WithDecryption=True)
    return resp["Parameter"]["Value"]


def fetch_page(api_key, start, end, offset):
    params = {
        "api_key": api_key,
        "frequency": "hourly",
        "data[0]": "value",
        "start": start,
        "end": end,
        "sort[0][column]": "period",
        "sort[0][direction]": "asc",
        "sort[1][column]": "respondent",
        "sort[1][direction]": "asc",
        "sort[2][column]": "type",
        "sort[2][direction]": "asc",
        "offset": offset,
        "length": PAGE_SIZE,
    }
    url = EIA_URL + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.load(r)["response"]


def handler(event, context):
    api_key = get_api_key()
    now = datetime.now(timezone.utc)
    start = (now - timedelta(hours=LOOKBACK_HOURS)).strftime("%Y-%m-%dT%H")
    end = now.strftime("%Y-%m-%dT%H")

    rows, offset = [], 0
    while True:
        page = fetch_page(api_key, start, end, offset)
        rows.extend(page["data"])
        offset += PAGE_SIZE
        if offset >= int(page["total"]):
            break

    # NDJSON: one JSON object per line, which is what Athena can read.
    # ingested_at lets dbt keep the newest copy of each hour later.
    ingested_at = now.isoformat()
    body = "\n".join(json.dumps({**row, "ingested_at": ingested_at}) for row in rows)

    key = f"eia/region_hourly/run_date={now:%Y-%m-%d}/run_{now:%Y%m%dT%H%M%S}Z.json"
    s3.put_object(Bucket=os.environ["RAW_BUCKET"], Key=key, Body=body)
    return {"rows": len(rows), "start": start, "end": end, "key": key}