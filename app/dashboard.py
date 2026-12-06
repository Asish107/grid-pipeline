"""US grid dashboard: hourly demand vs forecast vs generation, from the dbt tables in Athena.

Run from the repo root:
    uv run streamlit run app/dashboard.py
"""

import os

import altair as alt
import pandas as pd
import streamlit as st
from pyathena import connect
from pyathena.pandas.cursor import PandasCursor

WORKGROUP = "grid-pipeline"  # carries the 1 GB per-query cost guard
REGION = "us-east-1"
PROVISIONAL_HOURS = 3  # the newest hours are partial and get revised later
CACHE_SECONDS = 600  # new data only lands hourly; don't pay Athena on every click

# Categorical slots 1-3 of the validated reference palette (light mode).
SERIES = ["Demand", "Day-ahead forecast", "Net generation"]
SERIES_COLORS = ["#257de0", "#f47230", "#00b894"]
BAR_COLOR = "#257de0"
PROVISIONAL_FILL = "#9c9c9c"

# EIA reports two kinds of "respondent": ~60 real balancing authorities (PJM, ERCO, ...)
# and 14 roll-ups that add those up (US48 = whole lower 48, TEX = Texas, ...).
# Ranking them together double-counts, so the dashboard keeps them apart.
AGGREGATES = {
    "US48", "CAL", "CAR", "CENT", "FLA", "MIDA", "MIDW",
    "NE", "NW", "NY", "SE", "SW", "TEN", "TEX",
}


# ---------------------------------------------------------------- data access


@st.cache_resource
def athena():
    return connect(
        work_group=WORKGROUP,
        region_name=REGION,
        profile_name=os.getenv("AWS_PROFILE", "rag"),
        cursor_class=PandasCursor,
    )


@st.cache_data(ttl=CACHE_SECONDS, show_spinner="Querying Athena...")
def query(sql: str, params: dict | None = None) -> pd.DataFrame:
    return athena().cursor().execute(sql, params or {}).as_pandas()


NOW_UTC = "cast(current_timestamp at time zone 'UTC' as timestamp)"


def load_regions() -> pd.DataFrame:
    """Every region with its latest *settled* demand (newest hour minus the provisional window)."""
    return query(f"""
        with d as (
            select region_code, region_name, period_utc, demand_mwh
            from grid.fct_grid_hourly
            where period_utc >= {NOW_UTC} - interval '3' day
              and demand_mwh is not null
        ),
        newest as (
            select region_code, max(period_utc) as newest_hour
            from d group by region_code
        )
        select d.region_code, d.region_name, d.demand_mwh, d.period_utc, n.newest_hour
        from d
        join newest n on n.region_code = d.region_code
        where d.period_utc = n.newest_hour - interval '{PROVISIONAL_HOURS}' hour
        order by d.demand_mwh desc
    """)


def load_region_series(region_code: str, days: int) -> pd.DataFrame:
    return query(
        f"""
        select period_utc, demand_mwh, demand_forecast_mwh, net_generation_mwh
        from grid.fct_grid_hourly
        where region_code = %(region)s
          and period_utc >= {NOW_UTC} - interval '{int(days)}' day
        order by period_utc
        """,
        {"region": region_code},
    )


# ---------------------------------------------------------------- charts


def utc_x(field: str = "t") -> alt.X:
    # Timestamps are sent as ISO strings ending in Z and drawn on a UTC scale,
    # so the browser doesn't shift them into the viewer's local time zone.
    return alt.X(
        f"{field}:T",
        title="Hour (UTC)",
        scale=alt.Scale(type="utc"),
        axis=alt.Axis(format="%b %d %H:%M", labelAngle=0, grid=False, tickCount=6),
    )


def demand_chart(wide: pd.DataFrame, provisional_from: pd.Timestamp) -> alt.LayerChart:
    long = wide.melt(
        id_vars=["t", "hour_label", "status"],
        value_vars=SERIES,
        var_name="series",
        value_name="mwh",
    ).dropna(subset=["mwh"])

    color = alt.Color(
        "series:N",
        scale=alt.Scale(domain=SERIES, range=SERIES_COLORS),
        legend=alt.Legend(title=None, orient="top", direction="horizontal"),
    )
    # The forecast is dashed, so identity never rests on color alone.
    dash = alt.StrokeDash(
        "series:N",
        scale=alt.Scale(domain=SERIES, range=[[1, 0], [6, 4], [1, 0]]),
        legend=None,
    )
    y = alt.Y(
        "mwh:Q",
        title="MWh",
        scale=alt.Scale(zero=False),
        axis=alt.Axis(grid=True, gridOpacity=0.15, format=",.0f"),
    )

    end = wide["t"].max()
    band_df = pd.DataFrame(
        [{"start": provisional_from.strftime("%Y-%m-%dT%H:%M:%SZ"), "end": end, "label": "provisional"}]
    )
    band = alt.Chart(band_df).mark_rect(color=PROVISIONAL_FILL, opacity=0.15).encode(
        x=alt.X("start:T", scale=alt.Scale(type="utc")), x2="end:T"
    )
    band_label = alt.Chart(band_df).mark_text(
        align="right", baseline="top", dx=-4, dy=4, fontSize=11, color="#666666"
    ).encode(x=alt.X("end:T", scale=alt.Scale(type="utc")), y=alt.value(0), text="label:N")

    lines = alt.Chart(long).mark_line(strokeWidth=2, interpolate="monotone").encode(
        x=utc_x(), y=y, color=color, strokeDash=dash
    )

    # Hover: one crosshair for all series, one tooltip with every value at that hour.
    hover = alt.selection_point(fields=["t"], nearest=True, on="pointerover", empty=False, clear="pointerout")
    rule = alt.Chart(wide).mark_rule(color="#666666", strokeWidth=1).encode(
        x=utc_x(),
        opacity=alt.condition(hover, alt.value(0.6), alt.value(0)),
        tooltip=[
            alt.Tooltip("hour_label:N", title="Hour (UTC)"),
            alt.Tooltip("Demand:Q", format=",.0f", title="Demand MWh"),
            alt.Tooltip("Day-ahead forecast:Q", format=",.0f", title="Forecast MWh"),
            alt.Tooltip("Net generation:Q", format=",.0f", title="Net generation MWh"),
            alt.Tooltip("status:N", title="Status"),
        ],
    ).add_params(hover)
    points = alt.Chart(long).mark_point(size=70, filled=True, stroke="white", strokeWidth=2).encode(
        x=utc_x(),
        y=y,
        color=alt.Color("series:N", scale=alt.Scale(domain=SERIES, range=SERIES_COLORS), legend=None),
        opacity=alt.condition(hover, alt.value(1), alt.value(0)),
    ).transform_filter(hover)

    return (band + band_label + lines + rule + points).properties(height=380)


def regions_chart(regions: pd.DataFrame, top_n: int = 15) -> alt.Chart:
    top = regions[~regions["region_code"].isin(AGGREGATES)].head(top_n).copy()
    top["label"] = top["region_code"] + " · " + top["region_name"].str.slice(0, 34)
    return alt.Chart(top).mark_bar(color=BAR_COLOR, cornerRadiusEnd=4, height=14).encode(
        x=alt.X("demand_mwh:Q", title="Demand MWh (latest settled hour)", axis=alt.Axis(format=",.0f", gridOpacity=0.15)),
        y=alt.Y("label:N", sort="-x", title=None, axis=alt.Axis(labelLimit=320, labelOverlap=False)),
        tooltip=[
            alt.Tooltip("region_code:N", title="Region"),
            alt.Tooltip("region_name:N", title="Name"),
            alt.Tooltip("demand_mwh:Q", format=",.0f", title="Demand MWh"),
        ],
    ).properties(height=alt.Step(26))


# ---------------------------------------------------------------- page

st.set_page_config(page_title="US grid: demand vs generation", layout="wide")
st.title("US grid: demand vs generation")
st.caption(
    "Hourly EIA-930 data for every US balancing authority. "
    "Pipeline: Lambda → S3 → Athena → dbt, refreshed every hour."
)

regions = load_regions()
if regions.empty:
    st.error("No data in grid.fct_grid_hourly. Has dbt run in the last 3 days?")
    st.stop()

# Filters: one row above everything they control.
labels = {
    r.region_code: f"{r.region_code} · {r.region_name}" + (" (region total)" if r.region_code in AGGREGATES else "")
    for r in regions.itertuples()
}
codes = sorted(labels, key=lambda c: (c not in AGGREGATES, c != "US48", c))  # US48, roll-ups, then BAs
f1, f2, _ = st.columns([2, 1, 2])
region = f1.selectbox(
    "Region", codes, index=codes.index("PJM") if "PJM" in codes else 0, format_func=labels.get
)
days = f2.select_slider("Window", options=[1, 2, 3, 5, 7], value=3, format_func=lambda d: f"{d} days")

series = load_region_series(region, days)
if series.empty:
    st.warning("No hours for this region in the selected window.")
    st.stop()

wide = series.rename(
    columns={
        "demand_mwh": "Demand",
        "demand_forecast_mwh": "Day-ahead forecast",
        "net_generation_mwh": "Net generation",
    }
)
wide["period_utc"] = pd.to_datetime(wide["period_utc"])
newest_demand_hour = wide.loc[wide["Demand"].notna(), "period_utc"].max()
provisional_from = newest_demand_hour - pd.Timedelta(hours=PROVISIONAL_HOURS - 1)
wide["status"] = (wide["period_utc"] >= provisional_from).map({True: "provisional", False: "settled"})
wide["t"] = wide["period_utc"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
wide["hour_label"] = wide["period_utc"].dt.strftime("%b %d %H:00")

# ---- headline numbers (settled hours only)
settled = wide[wide["status"] == "settled"]
last = settled.dropna(subset=["Demand"]).tail(1)
both = settled.dropna(subset=["Demand", "Net generation"]).tail(1)
last24 = settled.dropna(subset=["Demand", "Day-ahead forecast"]).tail(24)
now_utc = pd.Timestamp.now(tz="UTC").tz_localize(None)

k1, k2, k3, k4 = st.columns(4)
if not last.empty:
    k1.metric("Demand, latest settled hour", f"{last['Demand'].iloc[0]:,.0f} MWh", help=f"Hour {last['hour_label'].iloc[0]} UTC")
if not last24.empty:
    mape = ((last24["Demand"] - last24["Day-ahead forecast"]).abs() / last24["Demand"]).mean() * 100
    k2.metric("Forecast error, last 24 h", f"{mape:.1f}%", help="Mean absolute % error of EIA's day-ahead forecast")
if not both.empty:
    net = both["Net generation"].iloc[0] - both["Demand"].iloc[0]
    k3.metric(
        "Generation minus demand",
        f"{net:+,.0f} MWh",
        help=f"Positive = exporting to neighbours, negative = importing. Hour {both['hour_label'].iloc[0]} UTC "
        "(generation arrives ~1 day after demand).",
    )
age_h = (now_utc - newest_demand_hour).total_seconds() / 3600
k4.metric(
    "Data freshness",
    f"{age_h:.0f} h old",
    help=f"Newest demand hour: {newest_demand_hour:%b %d %H:00} UTC. Over 6 h means the pipeline has stalled.",
)

# ---- main chart
st.subheader(f"{labels[region]}: hourly demand, forecast, generation")
st.altair_chart(demand_chart(wide, provisional_from), width="stretch")
st.caption(
    f"Shaded = the last {PROVISIONAL_HOURS} hours. Regions often report a partial number first and correct "
    "it later, so these values may still change. Net generation arrives about a day after demand."
)

# ---- regions ranking
st.subheader("Largest balancing authorities by demand")
st.caption("Roll-up regions such as US48 and TEX are left out here, because they add up the authorities below.")
st.altair_chart(regions_chart(regions), width="stretch")

with st.expander("Table view"):
    st.dataframe(
        wide[["hour_label", "Demand", "Day-ahead forecast", "Net generation", "status"]].rename(
            columns={"hour_label": "Hour (UTC)"}
        ),
        hide_index=True,
        width="stretch",
    )
