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

# Generation mix: stack order (bottom -> top) and colours. Baseload at the bottom,
# weather-driven sources on top. This exact order was run through the palette
# validator: every adjacent pair passes colour-blind and normal-vision separation.
FUELS = ["Nuclear", "Coal", "Hydro", "Natural gas", "Wind", "Solar", "Other"]
FUEL_COLORS = ["#6a4ce2", "#ee7fac", "#257de0", "#f47230", "#00b894", "#f2a600", "#008a17"]
LOW_CARBON = {"Nuclear", "Hydro", "Wind", "Solar"}

# EIA reports two kinds of "respondent": ~60 real balancing authorities (PJM, ERCO, ...)
# and 14 roll-ups that add those up (US48, TEX, ...). dbt labels each row with
# region_type ('balancing_authority' or 'rollup'), so the dashboard reads it from the data.


# ---------------------------------------------------------------- data access


def aws_credentials() -> dict:
    """Which AWS login to use.

    Streamlit Community Cloud: the read-only user's keys from the app's Secrets,
    passed in explicitly. Explicit keys stop boto3 from mixing in anything else
    it finds in the host's environment (e.g. a stray AWS_SESSION_TOKEN, which
    makes AWS reject the request as "security token ... is invalid").
    Your laptop: no secrets file, so use the `rag` profile.
    """
    try:
        if "AWS_ACCESS_KEY_ID" in st.secrets:
            return {
                "aws_access_key_id": st.secrets["AWS_ACCESS_KEY_ID"].strip(),
                "aws_secret_access_key": st.secrets["AWS_SECRET_ACCESS_KEY"].strip(),
            }
    except Exception:  # no secrets.toml on this machine
        pass
    return {"profile_name": os.getenv("AWS_PROFILE", "rag")}


@st.cache_resource
def athena():
    return connect(
        work_group=WORKGROUP,
        region_name=REGION,
        cursor_class=PandasCursor,
        **aws_credentials(),
    )


@st.cache_data(ttl=CACHE_SECONDS, show_spinner="Querying Athena...")
def query(sql: str, params: dict | None = None) -> pd.DataFrame:
    return athena().cursor().execute(sql, params or {}).as_pandas()


NOW_UTC = "cast(current_timestamp at time zone 'UTC' as timestamp)"


def load_regions() -> pd.DataFrame:
    """Every region with its latest *settled* demand (newest hour minus the provisional window)."""
    return query(f"""
        with d as (
            select region_code, region_name, region_type, period_utc, demand_mwh
            from grid.fct_grid_hourly
            where period_utc >= {NOW_UTC} - interval '3' day
              and demand_mwh is not null
        ),
        newest as (
            select region_code, max(period_utc) as newest_hour
            from d group by region_code
        )
        select d.region_code, d.region_name, d.region_type, d.demand_mwh, d.period_utc, n.newest_hour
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


def load_mix(region_code: str, days: int) -> pd.DataFrame:
    return query(
        f"""
        select period_utc, fuel_group, value_mwh
        from grid.fct_generation_mix_hourly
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


def mix_chart(mix: pd.DataFrame) -> alt.LayerChart:
    """Stacked area of generation by fuel group, one crosshair + tooltip per hour."""
    order = {f: i for i, f in enumerate(FUELS)}
    long = mix.assign(stack_order=mix["fuel_group"].map(order))
    color = alt.Color(
        "fuel_group:N",
        scale=alt.Scale(domain=FUELS, range=FUEL_COLORS),
        sort=FUELS,
        legend=alt.Legend(title=None, orient="top", direction="horizontal"),
    )
    areas = alt.Chart(long).mark_area(
        interpolate="monotone", stroke="white", strokeWidth=1  # thin surface gap between layers
    ).encode(
        x=utc_x(),
        y=alt.Y("mwh:Q", stack="zero", title="MWh", axis=alt.Axis(format=",.0f", gridOpacity=0.15)),
        color=color,
        order=alt.Order("stack_order:Q", sort="ascending"),
    )

    wide = long.pivot_table(index=["t", "hour_label"], columns="fuel_group", values="mwh", aggfunc="sum").reset_index()
    present = [f for f in FUELS if f in wide.columns]
    wide["Total"] = wide[present].sum(axis=1)
    hover = alt.selection_point(fields=["t"], nearest=True, on="pointerover", empty=False, clear="pointerout")
    rule = alt.Chart(wide).mark_rule(color="#666666", strokeWidth=1).encode(
        x=utc_x(),
        opacity=alt.condition(hover, alt.value(0.6), alt.value(0)),
        tooltip=[alt.Tooltip("hour_label:N", title="Hour (UTC)")]
        + [alt.Tooltip(f"{f}:Q", format=",.0f", title=f"{f} MWh") for f in reversed(present)]
        + [alt.Tooltip("Total:Q", format=",.0f", title="Total MWh")],
    ).add_params(hover)
    return (areas + rule).properties(height=340)


def regions_chart(regions: pd.DataFrame, top_n: int = 15) -> alt.Chart:
    top = regions[regions["region_type"] == "balancing_authority"].head(top_n).copy()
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
rollups = set(regions.loc[regions["region_type"] == "rollup", "region_code"])
labels = {
    r.region_code: f"{r.region_code} · {r.region_name}" + (" (region total)" if r.region_code in rollups else "")
    for r in regions.itertuples()
}
codes = sorted(labels, key=lambda c: (c not in rollups, c != "US48", c))  # US48, roll-ups, then BAs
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

# ---- generation mix
mix = load_mix(region, days)
st.subheader("Where the power comes from")
if mix.empty:
    st.info("No fuel-type data for this region in the selected window.")
else:
    mix["period_utc"] = pd.to_datetime(mix["period_utc"])
    mix["t"] = mix["period_utc"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    mix["hour_label"] = mix["period_utc"].dt.strftime("%b %d %H:00")
    # Storage is negative while charging; a stacked area can't show below-zero layers,
    # so clip at 0 here and say so in the caption.
    mix["mwh"] = mix["value_mwh"].clip(lower=0)

    last_24 = mix[mix["period_utc"] > mix["period_utc"].max() - pd.Timedelta(hours=24)]
    by_fuel = last_24.groupby("fuel_group")["mwh"].sum()
    total = by_fuel.sum()
    m1, m2, m3 = st.columns(3)
    if total > 0:
        m1.metric(
            "Low-carbon share, last 24 h of data",
            f"{by_fuel[by_fuel.index.isin(LOW_CARBON)].sum() / total:.0%}",
            help="Nuclear + hydro + wind + solar, as a share of all generation.",
        )
        top = by_fuel.idxmax()
        m2.metric("Largest source", f"{top} ({by_fuel[top] / total:.0%})", help="Share of generation over the same 24 hours.")
    m3.metric(
        "Mix data through",
        mix["period_utc"].max().strftime("%b %d %H:00 UTC"),
        help="Fuel-type data arrives about a day after demand, so this chart ends earlier.",
    )
    st.altair_chart(mix_chart(mix), width="stretch")
    st.caption(
        "Net generation by fuel, stacked. Batteries and pumped storage are negative while charging; "
        "those negative values are shown as 0 here and are grouped under Other."
    )
    with st.expander("Generation mix table"):
        st.dataframe(
            mix.pivot_table(index="hour_label", columns="fuel_group", values="value_mwh", aggfunc="sum", sort=False)
            .reindex(columns=[f for f in FUELS if f in set(mix["fuel_group"])]),
            width="stretch",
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
