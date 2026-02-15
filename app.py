"""
Duetto Value ROI Calculator
============================
A Streamlit application used by Solutions Engineers to present ROI calculations
to Hotel Owners and Asset Managers. Supports both portfolio-level CSV uploads
and single-property manual entry.
"""

import datetime
import io

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dateutil.relativedelta import relativedelta

# ---------------------------------------------------------------------------
# Page configuration
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="Duetto Value ROI",
    page_icon="📊",
    layout="wide",
)

# ---------------------------------------------------------------------------
# Constants – Effectiveness curves (12 months)
# ---------------------------------------------------------------------------
RAMP_CURVES: dict[str, list[float]] = {
    "Standard": [0.0, 0.0, 0.10, 0.10, 0.20, 0.30, 0.50, 0.75, 1.0, 1.0, 1.0, 1.0],
    "Conservative": [0.0, 0.0, 0.0, 0.05, 0.10, 0.15, 0.25, 0.40, 0.60, 0.80, 0.90, 1.0],
    "Aggressive": [0.0, 0.10, 0.25, 0.40, 0.60, 0.80, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0],
}

# ---------------------------------------------------------------------------
# Helper utilities
# ---------------------------------------------------------------------------

def clean_numeric(value) -> float:
    """Strip currency symbols, commas, percent signs and return a float.
    Returns 0.0 for anything unparseable."""
    if pd.isna(value):
        return 0.0
    s = str(value).strip()
    for ch in ("€", "$", "£", ",", "%", " "):
        s = s.replace(ch, "")
    try:
        return float(s)
    except ValueError:
        return 0.0


def month_labels(start: datetime.date, n: int = 12) -> list[str]:
    """Generate *n* month labels like \"Jun '25\" starting from *start*."""
    labels = []
    for i in range(n):
        dt = start + relativedelta(months=i)
        labels.append(dt.strftime("%b '%y"))
    return labels


def parse_portfolio_csv(uploaded_file) -> pd.DataFrame:
    """Parse a CSV upload into a clean portfolio DataFrame.

    Expected columns (case-insensitive match):
        Name, Rooms, Total Room Revenue, %age Yieldable
    Optional:
        Yieldable Revenue
    """
    raw = pd.read_csv(uploaded_file)
    raw.columns = raw.columns.str.strip()

    # Build a case-insensitive column lookup
    col_map = {c.lower(): c for c in raw.columns}

    def find(candidates: list[str]) -> str | None:
        for cand in candidates:
            if cand.lower() in col_map:
                return col_map[cand.lower()]
        return None

    name_col = find(["Name", "Property Name", "Hotel Name", "Property"])
    rooms_col = find(["Rooms", "Room Count", "Total Rooms"])
    rev_col = find(["Total Room Revenue", "Total Revenue", "Revenue"])
    yld_pct_col = find(["%age Yieldable", "Yieldable Mix", "Yieldable %", "Yieldable Pct"])
    yld_rev_col = find(["Yieldable Revenue", "Yieldable Room Revenue"])

    if name_col is None or rooms_col is None or rev_col is None or yld_pct_col is None:
        missing = []
        if name_col is None:
            missing.append("Name")
        if rooms_col is None:
            missing.append("Rooms")
        if rev_col is None:
            missing.append("Total Room Revenue")
        if yld_pct_col is None:
            missing.append("%age Yieldable")
        raise ValueError(f"CSV is missing required columns: {', '.join(missing)}")

    df = pd.DataFrame()
    df["Property"] = raw[name_col].astype(str).str.strip()
    df["Rooms"] = raw[rooms_col].apply(clean_numeric).astype(int)
    df["Total Revenue"] = raw[rev_col].apply(clean_numeric)
    df["Yieldable Mix"] = raw[yld_pct_col].apply(clean_numeric) / 100.0

    # Handle values already expressed as decimals (e.g., 0.65 vs 65)
    df.loc[df["Yieldable Mix"] < 0.01, "Yieldable Mix"] = df.loc[
        df["Yieldable Mix"] < 0.01, "Yieldable Mix"
    ] * 100  # unlikely edge – keep as-is if already decimal

    if yld_rev_col is not None:
        df["Yieldable Revenue"] = raw[yld_rev_col].apply(clean_numeric)
    else:
        df["Yieldable Revenue"] = df["Total Revenue"] * df["Yieldable Mix"]

    # Drop rows where property name is empty or revenue is zero
    df = df[df["Property"].str.len() > 0].copy()
    df = df[df["Total Revenue"] > 0].copy()
    df.reset_index(drop=True, inplace=True)
    return df


def build_monthly_model(
    portfolio: pd.DataFrame,
    uplift_pct: float,
    curve: list[float],
    setup_fee: float,
    per_room_month: float,
    start_date: datetime.date,
) -> pd.DataFrame:
    """Build a 12-month cash-flow model for the entire portfolio.

    Returns a DataFrame indexed 0-11 with columns:
        Month, Revenue Lift, Subscription, Setup Fee, Total Cost,
        Net Cash, Cumulative Net Cash
    """
    total_rooms = int(portfolio["Rooms"].sum())
    total_yieldable_rev = portfolio["Yieldable Revenue"].sum()
    gross_annual_lift = total_yieldable_rev * uplift_pct
    monthly_potential_lift = gross_annual_lift / 12.0
    monthly_subscription = total_rooms * per_room_month

    records = []
    cumulative = 0.0
    labels = month_labels(start_date, 12)
    for i in range(12):
        realized_lift = monthly_potential_lift * curve[i]
        setup = setup_fee if i == 0 else 0.0
        total_cost = monthly_subscription + setup
        net = realized_lift - total_cost
        cumulative += net
        records.append(
            {
                "Month": labels[i],
                "Month_Index": i + 1,
                "Revenue Lift": round(realized_lift, 2),
                "Subscription": round(monthly_subscription, 2),
                "Setup Fee": round(setup, 2),
                "Total Cost": round(total_cost, 2),
                "Net Cash": round(net, 2),
                "Cumulative Net Cash": round(cumulative, 2),
            }
        )
    return pd.DataFrame(records)


# ---------------------------------------------------------------------------
# Sidebar – Inputs
# ---------------------------------------------------------------------------
st.sidebar.image(
    "https://www.duettocloud.com/hubfs/duetto-logo.svg",
    width=160,
)
st.sidebar.title("Duetto Value ROI")
st.sidebar.divider()

input_mode = st.sidebar.radio(
    "Input Mode",
    ["Portfolio Upload (CSV)", "Single Property (Manual)"],
)

portfolio: pd.DataFrame | None = None

if input_mode == "Portfolio Upload (CSV)":
    uploaded = st.sidebar.file_uploader("Upload Portfolio CSV", type=["csv"])
    if uploaded is not None:
        try:
            portfolio = parse_portfolio_csv(uploaded)
            st.sidebar.success(f"Loaded {len(portfolio)} properties.")
        except Exception as exc:
            st.sidebar.error(f"CSV Error: {exc}")
else:
    st.sidebar.subheader("Property Details")
    prop_name = st.sidebar.text_input("Property Name", value="The Grand Hotel")
    prop_rooms = st.sidebar.number_input("Rooms", min_value=1, value=200, step=1)
    prop_adr = st.sidebar.number_input("ADR ($)", min_value=1.0, value=180.0, step=5.0)
    prop_occ = st.sidebar.slider("Occupancy %", 10, 100, 70)
    prop_yld = st.sidebar.slider("Yieldable Mix %", 10, 100, 65)

    total_rev = prop_rooms * prop_adr * (prop_occ / 100.0) * 365
    yld_rev = total_rev * (prop_yld / 100.0)
    portfolio = pd.DataFrame(
        [
            {
                "Property": prop_name,
                "Rooms": int(prop_rooms),
                "Total Revenue": round(total_rev, 2),
                "Yieldable Mix": prop_yld / 100.0,
                "Yieldable Revenue": round(yld_rev, 2),
            }
        ]
    )

st.sidebar.divider()
st.sidebar.subheader("Global Assumptions")

# Scenario Start Date – default to the 1st of next month
today = datetime.date.today()
default_start = (today.replace(day=1) + relativedelta(months=1))
scenario_start = st.sidebar.date_input("Scenario Start Date", value=default_start)

uplift_pct = st.sidebar.slider("Yieldable Uplift %", 5, 15, 10) / 100.0

ramp_choice = st.sidebar.selectbox("Implementation Speed", list(RAMP_CURVES.keys()))
effectiveness_curve = RAMP_CURVES[ramp_choice]

st.sidebar.divider()
st.sidebar.subheader("Cost Assumptions")
setup_fee = st.sidebar.number_input("Setup Fee ($)", min_value=0, value=3000, step=500)
per_room_month = st.sidebar.number_input(
    "PMS Connectivity Fee ($/room/month)", min_value=0.0, value=6.20, step=0.10, format="%.2f"
)
cap_rate = st.sidebar.slider("Cap Rate %", 3, 12, 7) / 100.0

# ---------------------------------------------------------------------------
# Main body – only render when we have a portfolio
# ---------------------------------------------------------------------------
if portfolio is None or portfolio.empty:
    st.title("Duetto Value ROI")
    st.info("Upload a portfolio CSV or enter property details in the sidebar to get started.")
    st.stop()

# Run the financial model
monthly = build_monthly_model(
    portfolio, uplift_pct, effectiveness_curve, setup_fee, per_room_month, scenario_start
)

# Aggregate KPIs
total_rooms = int(portfolio["Rooms"].sum())
total_revenue = portfolio["Total Revenue"].sum()
total_yieldable_rev = portfolio["Yieldable Revenue"].sum()
gross_annual_lift = total_yieldable_rev * uplift_pct
annual_subscription = total_rooms * per_room_month * 12
total_investment_yr1 = annual_subscription + setup_fee
net_cash_yr1 = monthly["Net Cash"].sum()
roi_multiplier = net_cash_yr1 / total_investment_yr1 if total_investment_yr1 > 0 else 0
asset_value_increase = (gross_annual_lift - annual_subscription) / cap_rate if cap_rate > 0 else 0

# ---------------------------------------------------------------------------
# Header metrics
# ---------------------------------------------------------------------------
st.title("Duetto Value ROI")
st.caption(
    f"Portfolio: **{len(portfolio)} {'properties' if len(portfolio) > 1 else 'property'}** · "
    f"**{total_rooms:,} rooms** · Scenario starts **{scenario_start.strftime('%B %Y')}**"
)
st.divider()

m1, m2, m3, m4 = st.columns(4)
m1.metric("Total Investment (Yr 1)", f"${total_investment_yr1:,.0f}")
m2.metric("Net Cash Impact (Yr 1)", f"${net_cash_yr1:,.0f}")
m3.metric("ROI Multiplier", f"{roi_multiplier:.1f}x")
m4.metric("Asset Value Increase", f"${asset_value_increase:,.0f}")

st.divider()

# ---------------------------------------------------------------------------
# Tabs
# ---------------------------------------------------------------------------
tab_exec, tab_portfolio, tab_cashflow = st.tabs(
    ["Executive Summary", "Portfolio Detail", "Cash Flow Analysis"]
)

# ---- Tab 1: Executive Summary ----
with tab_exec:
    col_left, col_right = st.columns([3, 2])

    with col_left:
        st.subheader("Investment vs. Return")
        fig_bar = go.Figure()
        fig_bar.add_trace(
            go.Bar(
                x=["Total Investment (Yr 1)", "Net Revenue Gain (Yr 1)", "Gross Annual Lift (Stabilized)"],
                y=[total_investment_yr1, net_cash_yr1, gross_annual_lift],
                marker_color=["#EF553B", "#00CC96", "#636EFA"],
                text=[f"${v:,.0f}" for v in [total_investment_yr1, net_cash_yr1, gross_annual_lift]],
                textposition="outside",
            )
        )
        fig_bar.update_layout(
            yaxis_title="USD ($)",
            yaxis_tickformat="$,.0f",
            showlegend=False,
            height=400,
            margin=dict(t=30, b=40),
        )
        st.plotly_chart(fig_bar, use_container_width=True)

    with col_right:
        st.subheader("Asset Valuation Impact")
        st.markdown(
            f"""
| Metric | Value |
|---|---|
| Gross Annual Lift | **${gross_annual_lift:,.0f}** |
| Annual Subscription | **${annual_subscription:,.0f}** |
| Net Operating Income Gain | **${gross_annual_lift - annual_subscription:,.0f}** |
| Cap Rate | **{cap_rate:.1%}** |
| **Valuation Increase** | **${asset_value_increase:,.0f}** |
"""
        )
        st.divider()
        st.subheader("Ramp-Up Profile")
        st.caption(f"Implementation Speed: **{ramp_choice}**")
        ramp_df = pd.DataFrame(
            {
                "Month": month_labels(scenario_start, 12),
                "Effectiveness": [f"{e:.0%}" for e in effectiveness_curve],
            }
        )
        st.dataframe(ramp_df, hide_index=True, use_container_width=True)

# ---- Tab 2: Portfolio Detail ----
with tab_portfolio:
    st.subheader("Portfolio Breakdown")
    display_df = portfolio.copy()
    display_df["Gross Annual Lift"] = display_df["Yieldable Revenue"] * uplift_pct
    display_df["Annual Subscription"] = display_df["Rooms"] * per_room_month * 12
    display_df["Net Gain (Yr 1)"] = display_df["Gross Annual Lift"] - display_df["Annual Subscription"] - (
        setup_fee / len(portfolio)
    )

    # Format for display
    fmt = display_df.copy()
    for c in ["Total Revenue", "Yieldable Revenue", "Gross Annual Lift", "Annual Subscription", "Net Gain (Yr 1)"]:
        fmt[c] = fmt[c].apply(lambda v: f"${v:,.0f}")
    fmt["Yieldable Mix"] = fmt["Yieldable Mix"].apply(lambda v: f"{v:.0%}")

    st.dataframe(
        fmt[
            [
                "Property",
                "Rooms",
                "Total Revenue",
                "Yieldable Mix",
                "Yieldable Revenue",
                "Gross Annual Lift",
                "Annual Subscription",
                "Net Gain (Yr 1)",
            ]
        ],
        hide_index=True,
        use_container_width=True,
    )

    if len(portfolio) > 1:
        st.divider()
        st.subheader("Revenue by Property")
        fig_prop = go.Figure()
        fig_prop.add_trace(
            go.Bar(
                x=display_df["Property"],
                y=display_df["Yieldable Revenue"],
                name="Yieldable Revenue",
                marker_color="#636EFA",
            )
        )
        fig_prop.add_trace(
            go.Bar(
                x=display_df["Property"],
                y=display_df["Total Revenue"] - display_df["Yieldable Revenue"],
                name="Non-Yieldable Revenue",
                marker_color="#C4C8D8",
            )
        )
        fig_prop.update_layout(
            barmode="stack",
            yaxis_title="USD ($)",
            yaxis_tickformat="$,.0f",
            height=400,
            margin=dict(t=30, b=40),
        )
        st.plotly_chart(fig_prop, use_container_width=True)

# ---- Tab 3: Cash Flow Analysis ----
with tab_cashflow:
    st.subheader("Monthly Cash Flow – Year 1")

    fig_cf = go.Figure()

    # Costs as negative bars
    fig_cf.add_trace(
        go.Bar(
            x=monthly["Month"],
            y=[-c for c in monthly["Total Cost"]],
            name="Total Cost",
            marker_color="#EF553B",
            hovertemplate="Cost: $%{customdata:,.0f}<extra></extra>",
            customdata=monthly["Total Cost"],
        )
    )

    # Revenue lift as positive bars
    fig_cf.add_trace(
        go.Bar(
            x=monthly["Month"],
            y=monthly["Revenue Lift"],
            name="Revenue Lift",
            marker_color="#00CC96",
            hovertemplate="Lift: $%{y:,.0f}<extra></extra>",
        )
    )

    # Cumulative net cash as line
    fig_cf.add_trace(
        go.Scatter(
            x=monthly["Month"],
            y=monthly["Cumulative Net Cash"],
            name="Cumulative Net Cash",
            mode="lines+markers",
            line=dict(color="#636EFA", width=3),
            marker=dict(size=7),
            hovertemplate="Cumulative: $%{y:,.0f}<extra></extra>",
        )
    )

    # Breakeven annotation – find first month where cumulative >= 0 (after being negative)
    cum = monthly["Cumulative Net Cash"].tolist()
    breakeven_idx = None
    for i in range(1, len(cum)):
        if cum[i] >= 0 and cum[i - 1] < 0:
            breakeven_idx = i
            break

    if breakeven_idx is not None:
        fig_cf.add_annotation(
            x=monthly["Month"].iloc[breakeven_idx],
            y=cum[breakeven_idx],
            text=f"Breakeven: {monthly['Month'].iloc[breakeven_idx]}",
            showarrow=True,
            arrowhead=2,
            ax=0,
            ay=-40,
            font=dict(size=12, color="#636EFA"),
            bgcolor="white",
            bordercolor="#636EFA",
            borderwidth=1,
        )

    fig_cf.update_layout(
        barmode="relative",
        yaxis_title="USD ($)",
        yaxis_tickformat="$,.0f",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5),
        height=500,
        margin=dict(t=60, b=40),
        hovermode="x unified",
    )

    st.plotly_chart(fig_cf, use_container_width=True)

    st.divider()
    st.subheader("Monthly Detail Table")
    detail_fmt = monthly.copy()
    for c in ["Revenue Lift", "Subscription", "Setup Fee", "Total Cost", "Net Cash", "Cumulative Net Cash"]:
        detail_fmt[c] = detail_fmt[c].apply(lambda v: f"${v:,.0f}")
    st.dataframe(
        detail_fmt[
            [
                "Month",
                "Revenue Lift",
                "Subscription",
                "Setup Fee",
                "Total Cost",
                "Net Cash",
                "Cumulative Net Cash",
            ]
        ],
        hide_index=True,
        use_container_width=True,
    )
