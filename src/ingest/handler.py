import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import boto3

EIA_BASE = "https://api.eia.gov/v2/electricity/rto/"
PAGE_SIZE = 5000
LOOKBACK_HOURS = 72  # NG/TI and fuel data arrive ~24h late, so re-pull 3 days each run

# Each EIA dataset we pull: API route, the column that identifies a series
# within a region (used for stable paging order), and where it lands in S3.
DATASETS = {
    "region": {
        "route": "region-data/data/",
        "series_col": "type",  # D, DF, NG, TI
        "prefix": "eia/region_hourly",
    },
    "fuel_type": {
        "route": "fuel-type-data/data/",
        "series_col": "fueltype",  # NG, COL, NUC, WND, SUN, ...
        "prefix": "eia/fuel_type_hourly",
    },
}

s3 = boto3.client("s3")
ssm = boto3.client("ssm")


def get_api_key():
    resp = ssm.get_parameter(Name=os.environ["EIA_KEY_PARAM"], WithDecryption=True)
    return resp["Parameter"]["Value"]


def fetch_page(api_key, route, series_col, start, end, offset):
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
        "sort[2][column]": series_col,
        "sort[2][direction]": "asc",
        "offset": offset,
        "length": PAGE_SIZE,
    }
    url = EIA_BASE + route + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.load(r)["response"]


def pull(api_key, dataset, start, end):
    rows, offset = [], 0
    while True:
        page = fetch_page(api_key, dataset["route"], dataset["series_col"], start, end, offset)
        rows.extend(page["data"])
        offset += PAGE_SIZE
        if offset >= int(page["total"]):
            return rows


def land(rows, prefix, now):
    # NDJSON: one JSON object per line, which is what Athena can read.
    # ingested_at lets dbt keep the newest copy of each hour later.
    ingested_at = now.isoformat()
    body = "\n".join(json.dumps({**row, "ingested_at": ingested_at}) for row in rows)
    key = f"{prefix}/run_date={now:%Y-%m-%d}/run_{now:%Y%m%dT%H%M%S}Z.json"
    s3.put_object(Bucket=os.environ["RAW_BUCKET"], Key=key, Body=body)
    return key


def trigger_dbt():
    """Start the dbt workflow on GitHub right after new data lands.

    Uses GitHub's workflow_dispatch API (the same thing as clicking "Run workflow").
    The token can only start workflows in this one repo; it lives in SSM, not in code.
    """
    token = ssm.get_parameter(Name=os.environ["GITHUB_TOKEN_PARAM"], WithDecryption=True)["Parameter"]["Value"]
    url = (
        f"https://api.github.com/repos/{os.environ['GITHUB_REPO']}"
        f"/actions/workflows/{os.environ['GITHUB_WORKFLOW']}/dispatches"
    )
    req = urllib.request.Request(
        url,
        data=json.dumps({"ref": "main"}).encode(),
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.status  # 204 = accepted


def handler(event, context):
    api_key = get_api_key()
    now = datetime.now(timezone.utc)
    start = (now - timedelta(hours=LOOKBACK_HOURS)).strftime("%Y-%m-%dT%H")
    end = now.strftime("%Y-%m-%dT%H")

    # One dataset failing must not stop the other from landing,
    # but the run as a whole must still fail so the error shows up in Lambda metrics.
    results, errors = {}, {}
    for name, dataset in DATASETS.items():
        try:
            rows = pull(api_key, dataset, start, end)
            results[name] = {"rows": len(rows), "key": land(rows, dataset["prefix"], now)}
        except Exception as exc:
            errors[name] = repr(exc)

    # Chain the next step: if any new data landed, ask GitHub to run dbt now.
    if results and os.environ.get("GITHUB_TOKEN_PARAM"):
        try:
            results["dbt_trigger"] = {"status": trigger_dbt()}
        except Exception as exc:
            errors["dbt_trigger"] = repr(exc)

    summary = {"start": start, "end": end, "results": results, "errors": errors}
    print(json.dumps(summary))
    if errors:
        raise RuntimeError(f"Ingest run failed for: {sorted(errors)}")
    return summary
