# app.py
# Stock Valuation App. Run it with:  streamlit run app.py
#
# This one file has four parts:
#   PART 1  SETTINGS      every assumption of the model
#   PART 2  CALCULATIONS  the formulas (industry scores, DCF, peer multiples, fair value)
#   PART 3  DATA          the Damodaran Excel file and Yahoo Finance (yfinance)
#   PART 4  PAGE LAYOUT   what you see on screen: the 4 tabs

import os

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import yfinance as yf

# Work from this file's folder, so the Excel and .md files are always found
os.chdir(os.path.dirname(os.path.abspath(__file__)))


# ##################################################################
# PART 1: SETTINGS
# ##################################################################

EQUITY_RISK_PREMIUM = 0.05   # r = risk-free rate + beta x 5%
TERMINAL_GROWTH = 0.025      # growth after year 5
GROWTH_CAP = 0.25            # analyst growth is capped at 25%
DCF_YEARS = 5
FAIR_BAND = 0.10             # within +/-10% of fair value = "fairly valued"

# Weights of the three industry scores
WEIGHT_GROWTH = 0.40
WEIGHT_PROFIT = 0.35
WEIGHT_RISK = 0.25

# Data settings
EXCEL_FILE = "data/INDUSTRY AND COMPANY COMBINED.xlsx"
if not os.path.exists(EXCEL_FILE):
    EXCEL_FILE = "INDUSTRY AND COMPANY COMBINED.xlsx"  # Excel next to app.py instead of in data/
MAX_PEERS = 8           # number of peer companies used
CACHE_SECONDS = 6 * 60 * 60


# ##################################################################
# PART 2: CALCULATIONS (formulas only, no internet)
# ##################################################################

def is_number(x):
    """True if x is a real number (not None and not NaN)."""
    return x is not None and not np.isnan(x)


def clip_score(x):
    """Keep a score between 1 and 10."""
    if not is_number(x):
        return np.nan
    return min(10, max(1, x))


# ==================================================================
# STEP 1: INDUSTRY SCORES (1 to 10)
# ==================================================================

def growth_score(growth_pct):
    """Growth = 5 + 0.28 x (g% - 8). g = ROE x retention, capped at 25%."""
    if not is_number(growth_pct):
        return np.nan
    growth_pct = min(growth_pct, 25)
    return clip_score(5 + 0.28 * (growth_pct - 8))


def risk_score(unlevered_beta):
    """Risk = 5 - 6 x (unlevered beta - 1). A lower beta gives a higher (safer) score."""
    if not is_number(unlevered_beta):
        return np.nan
    return clip_score(5 - 6 * (unlevered_beta - 1))


def profitability_score(margins_by_year):
    """Profitability = 0.7 x L + 0.3 x T.

    margins_by_year is a dictionary like {2021: 38.5, 2024: 41.0}
    holding the peer median margin (in %) for each year.
      L (level) = 5 + 0.125 x (latest margin - 35)
      T (trend) = 5 + 1.0 x (latest margin - margin 3 years earlier)
    """
    if len(margins_by_year) == 0:
        return np.nan, np.nan, np.nan

    years = sorted(margins_by_year)
    latest_year = years[-1]
    latest_margin = margins_by_year[latest_year]
    level = clip_score(5 + 0.125 * (latest_margin - 35))

    # Find the year 3 years before the latest one (or the oldest year we have)
    earlier_year = latest_year - 3
    if earlier_year not in margins_by_year:
        earlier_year = years[0]

    if earlier_year == latest_year:
        # Only one year of data: no trend, use the level alone
        return level, level, np.nan

    change = latest_margin - margins_by_year[earlier_year]
    trend = clip_score(5 + 1.0 * change)
    score = clip_score(0.7 * level + 0.3 * trend)
    return score, level, trend


def industry_score(growth, profit, risk):
    """Weighted average 40/35/25. A missing score is left out of the average."""
    total = 0
    weight_used = 0
    for score, weight in [(growth, WEIGHT_GROWTH), (profit, WEIGHT_PROFIT), (risk, WEIGHT_RISK)]:
        if is_number(score):
            total += score * weight
            weight_used += weight
    if weight_used == 0:
        return np.nan
    return total / weight_used


def industry_label(score):
    if not is_number(score):
        return "UNKNOWN"
    if score >= 6.5:
        return "DESIRABLE"
    if score < 4:
        return "UNDESIRABLE"
    return "NEUTRAL"


def score_word(score):
    """Word shown at the end of each bar."""
    if not is_number(score):
        return "N/A"
    if score >= 6.5:
        return "High"
    if score < 4:
        return "Low"
    return "Medium"


# ==================================================================
# STEP 2-3: FAIR VALUE
# ==================================================================

def discount_rate(risk_free, beta):
    """CAPM: r = risk-free + beta x 5%. Beta defaults to 1 if missing."""
    if not is_number(beta):
        beta = 1.0
    return risk_free + beta * EQUITY_RISK_PREMIUM


def dcf_price(fcf, growth, r, shares, net_debt, terminal_growth=TERMINAL_GROWTH):
    """Discounted cash flow value per share.

    1. Grow free cash flow for 5 years at the analyst growth rate (max 25%).
    2. Add a terminal value: FCF in year 5 x (1 + 2.5%) / (r - 2.5%).
    3. Discount everything back to today at rate r.
    4. Equity = enterprise value - debt + cash, then divide by shares.
    Returns NaN when the inputs do not allow a DCF (e.g. negative FCF).
    """
    if not (is_number(fcf) and is_number(growth) and is_number(shares)):
        return np.nan
    if fcf <= 0 or shares <= 0 or r <= terminal_growth:
        return np.nan

    growth = min(growth, GROWTH_CAP)
    present_value = 0
    for year in range(1, DCF_YEARS + 1):
        cash_flow = fcf * (1 + growth) ** year
        present_value += cash_flow / (1 + r) ** year

    last_cash_flow = fcf * (1 + growth) ** DCF_YEARS
    terminal_value = last_cash_flow * (1 + terminal_growth) / (r - terminal_growth)
    present_value += terminal_value / (1 + r) ** DCF_YEARS

    price = (present_value - net_debt) / shares
    if price <= 0:
        return np.nan
    return price


def dcf_range(fcf, growth, r, shares, net_debt):
    """Lowest and highest DCF price when r moves +/-1% and terminal growth +/-0.5%.
    Used for the DCF bar on the graph."""
    prices = []
    for r_change in [-0.01, 0, 0.01]:
        for g_change in [-0.005, 0, 0.005]:
            p = dcf_price(fcf, growth, r + r_change, shares, net_debt, TERMINAL_GROWTH + g_change)
            if is_number(p):
                prices.append(p)
    if len(prices) == 0:
        return np.nan, np.nan
    return min(prices), max(prices)


def positive_values(values):
    """Keep only the positive numbers (negative or missing multiples are skipped)."""
    return [v for v in values if is_number(v) and v > 0]


def peer_stats(values):
    """Median, 25th percentile and 75th percentile of the peers' multiples."""
    values = positive_values(values)
    if len(values) == 0:
        return np.nan, np.nan, np.nan
    return np.median(values), np.percentile(values, 25), np.percentile(values, 75)


def peer_prices(stock, peers):
    """Price the stock with each peer multiple.

    stock: dictionary of the stock's data (eps, ebitda, shares, ...)
    peers: dictionary of lists, e.g. peers["pe"] = [22.1, 30.5, ...]
    Returns a list of rows: [method, price, low, high, peer median].
    """
    rows = []
    eps = stock["eps"]
    shares = stock["shares"]
    net_debt = stock["net_debt"]

    # 1) P/E: price = peer P/E x EPS
    med, low, high = peer_stats(peers["pe"])
    if is_number(eps) and eps > 0:
        rows.append(["P/E", med * eps, low * eps, high * eps, med])
    else:
        rows.append(["P/E", np.nan, np.nan, np.nan, med])

    # 2) EV/EBITDA: price = (peer EV/EBITDA x EBITDA - net debt) / shares
    med, low, high = peer_stats(peers["ev_ebitda"])
    ebitda = stock["ebitda"]
    if is_number(ebitda) and ebitda > 0 and is_number(shares):
        price = (med * ebitda - net_debt) / shares
        price_low = (low * ebitda - net_debt) / shares
        price_high = (high * ebitda - net_debt) / shares
        rows.append(["EV/EBITDA", price, price_low, price_high, med])
    else:
        rows.append(["EV/EBITDA", np.nan, np.nan, np.nan, med])

    # 3) P/S: price = peer P/S x sales per share
    med, low, high = peer_stats(peers["ps"])
    revenue = stock["revenue"]
    if is_number(revenue) and revenue > 0 and is_number(shares):
        sales_per_share = revenue / shares
        rows.append(["P/S", med * sales_per_share, low * sales_per_share,
                     high * sales_per_share, med])
    else:
        rows.append(["P/S", np.nan, np.nan, np.nan, med])

    # 4) B/M (book-to-market = 1 / P/B): price = book value per share / peer B/M
    #    A high B/M means a cheap stock, so the 75th percentile gives the LOW price.
    book_to_market = [1 / pb for pb in positive_values(peers["pb"])]
    med, low, high = peer_stats(book_to_market)
    bvps = stock["book_value_ps"]
    if is_number(bvps) and bvps > 0:
        rows.append(["B/M", bvps / med, bvps / high, bvps / low, med])
    else:
        rows.append(["B/M", np.nan, np.nan, np.nan, med])

    # 5) PEG: price = peer PEG x growth (in %) x EPS
    med, low, high = peer_stats(peers["peg"])
    growth = stock["growth"]
    if is_number(eps) and eps > 0 and is_number(growth) and growth > 0:
        k = growth * 100 * eps
        rows.append(["PEG", med * k, low * k, high * k, med])
    else:
        rows.append(["PEG", np.nan, np.nan, np.nan, med])

    # A negative implied price is not valid: show it as N/A
    for row in rows:
        if is_number(row[1]) and row[1] <= 0:
            row[1] = np.nan
    return rows


def fair_value(dcf, relative_rows):
    """Fair value = 50% DCF + 50% median of the valid peer prices.
    If one side is missing, the other side gets 100%."""
    valid_prices = [row[1] for row in relative_rows if is_number(row[1])]
    relative = np.median(valid_prices) if len(valid_prices) > 0 else np.nan

    if is_number(dcf) and is_number(relative):
        return 0.5 * dcf + 0.5 * relative, relative, "50% DCF + 50% peer multiples"
    if is_number(relative):
        return relative, relative, "100% peer multiples (DCF not valid)"
    if is_number(dcf):
        return dcf, relative, "100% DCF (no valid peer multiples)"
    return np.nan, relative, "not enough data"


def verdict(price, fair):
    """Mispricing = (price - fair value) / fair value, with a +/-10% band."""
    if not (is_number(price) and is_number(fair)):
        return "UNKNOWN", np.nan
    mispricing = (price - fair) / fair
    if mispricing > FAIR_BAND:
        return "OVERVALUED", mispricing
    if mispricing < -FAIR_BAND:
        return "UNDERVALUED", mispricing
    return "FAIRLY VALUED", mispricing


# ##################################################################
# PART 3: DATA (Damodaran Excel + Yahoo Finance)
# @st.cache_data saves each result for 6 hours, so a ticker loads instantly the second time.
# ##################################################################

def to_number(x):
    """Turn a value from Yahoo into a float, or NaN if it is missing."""
    try:
        return float(x)
    except (TypeError, ValueError):
        return np.nan


# ==================================================================
# 1. DAMODARAN EXCEL FILE
# ==================================================================

@st.cache_data
def load_excel():
    """The sheet holds two tables side by side:
    columns A-G = one row per industry, columns I-L = one row per company."""
    sheet = pd.read_excel(EXCEL_FILE)

    industries = sheet.iloc[:, 0:7].dropna(how="all")
    industries.columns = ["industry", "firms", "roe", "retention", "growth",
                          "levered_beta", "unlevered_beta"]

    companies = sheet.iloc[:, 8:12].dropna(how="all")
    companies.columns = ["company", "exchange_ticker", "ticker", "industry"]
    companies["ticker"] = companies["ticker"].astype(str).str.upper()
    return industries, companies


def find_industry(ticker):
    """Look up the ticker's industry in the Excel company list."""
    industries, companies = load_excel()
    # Yahoo writes BRK-B, the Excel writes BRK.B
    matches = companies[companies["ticker"].isin([ticker, ticker.replace("-", ".")])]
    if len(matches) == 0:
        return None
    # The same ticker can be listed on several exchanges: prefer a US one
    for _, row in matches.iterrows():
        if str(row["exchange_ticker"]).startswith(("NYSE", "Nasdaq")):
            return row["industry"]
    return matches.iloc[0]["industry"]


def industry_row(industry):
    """Return the Excel row of one industry as a dictionary."""
    industries, companies = load_excel()
    row = industries[industries["industry"] == industry]
    if len(row) == 0:
        return None
    return row.iloc[0].to_dict()


# ==================================================================
# 2. YAHOO FINANCE
# ==================================================================

@st.cache_data(ttl=CACHE_SECONDS)
def get_risk_free_rate():
    """10-year US Treasury yield (^TNX). Yahoo quotes it in %, e.g. 4.2 means 4.2%."""
    try:
        history = yf.Ticker("^TNX").history(period="5d")
        return history["Close"].iloc[-1] / 100
    except Exception:
        return 0.042  # backup value if Yahoo does not answer


@st.cache_data(ttl=CACHE_SECONDS)
def get_analyst_growth(ticker):
    """Analyst growth estimate as a decimal (0.12 = 12%).
    Order of preference: long-term growth, next-year growth, past earnings growth."""
    stock = yf.Ticker(ticker)
    try:
        estimates = stock.growth_estimates
        for period in ["LTG", "+5y", "+1y"]:
            if period in estimates.index:
                value = to_number(estimates.loc[period].iloc[0])
                if not np.isnan(value):
                    return value
    except Exception:
        pass
    return to_number(stock.info.get("earningsGrowth"))


@st.cache_data(ttl=CACHE_SECONDS)
def get_stock(ticker):
    """Everything we need about one stock, as a dictionary."""
    stock = yf.Ticker(ticker)
    info = stock.info
    price = to_number(info.get("currentPrice") or info.get("regularMarketPrice"))

    # Backup: if Yahoo left the price out of "info", take the last closing price
    if np.isnan(price):
        history = stock.history(period="5d")
        if len(history) > 0:
            price = to_number(history["Close"].iloc[-1])

    # Still no price: stop with an error. An error is NOT saved in the cache,
    # so the app tries Yahoo again next time instead of remembering the failure.
    if np.isnan(price):
        raise ValueError("Yahoo Finance sent back no price for this ticker.")

    # Free cash flow from the latest annual cash flow statement
    try:
        fcf = to_number(stock.cashflow.loc["Free Cash Flow"].dropna().iloc[0])
    except Exception:
        fcf = to_number(info.get("freeCashflow"))

    debt = to_number(info.get("totalDebt"))
    cash = to_number(info.get("totalCash"))
    net_debt = np.nan_to_num(debt) - np.nan_to_num(cash)

    return {
        "name": info.get("longName", ticker),
        "price": price,
        "eps": to_number(info.get("trailingEps")),
        "ebitda": to_number(info.get("ebitda")),
        "revenue": to_number(info.get("totalRevenue")),
        "shares": to_number(info.get("sharesOutstanding")),
        "net_debt": net_debt,
        "book_value_ps": to_number(info.get("bookValue")),
        "fcf": fcf,
        "beta": to_number(info.get("beta")),
        "growth": get_analyst_growth(ticker),
        "pe": to_number(info.get("trailingPE")),
        "ev_ebitda": to_number(info.get("enterpriseToEbitda")),
        "ps": to_number(info.get("priceToSalesTrailing12Months")),
        "pb": to_number(info.get("priceToBook")),
        "sector": info.get("sector", ""),
        "industry_key": info.get("industryKey", ""),
    }


@st.cache_data(ttl=CACHE_SECONDS)
def get_peers(ticker, industry_key):
    """The top companies of the stock's industry, according to Yahoo Finance."""
    try:
        top = yf.Industry(industry_key).top_companies
        peers = [p for p in top.index if p != ticker]
        return peers[:MAX_PEERS]
    except Exception:
        return []


@st.cache_data(ttl=CACHE_SECONDS)
def get_peer_data(peers, use_operating_margin):
    """For each peer: its multiples and its margin for each year.

    Returns:
      multiples: {"pe": [...], "ev_ebitda": [...], "ps": [...], "pb": [...], "peg": [...]}
      margins:   {year: [margin of peer 1, margin of peer 2, ...]}
    """
    multiples = {"pe": [], "ev_ebitda": [], "ps": [], "pb": [], "peg": []}
    margins = {}

    for peer in peers:
        try:
            stock = yf.Ticker(peer)
            info = stock.info
        except Exception:
            continue

        pe = to_number(info.get("trailingPE"))
        multiples["pe"].append(pe)
        multiples["ev_ebitda"].append(to_number(info.get("enterpriseToEbitda")))
        multiples["ps"].append(to_number(info.get("priceToSalesTrailing12Months")))
        multiples["pb"].append(to_number(info.get("priceToBook")))

        # PEG = P/E / growth in %
        growth = get_analyst_growth(peer)
        if pe > 0 and growth > 0:
            multiples["peg"].append(pe / (growth * 100))

        # Margin per year = gross profit (or operating income for banks) / revenue
        try:
            income = stock.income_stmt
            profit_row = "Operating Income" if use_operating_margin else "Gross Profit"
            for date in income.columns:
                revenue = to_number(income.loc["Total Revenue", date])
                profit = to_number(income.loc[profit_row, date])
                if revenue > 0 and not np.isnan(profit):
                    margins.setdefault(date.year, []).append(profit / revenue * 100)
        except Exception:
            pass

    return multiples, margins


def median_margins(margins):
    """Median peer margin per year. Years with fewer than 3 peers are dropped."""
    result = {}
    for year, values in margins.items():
        if len(values) >= 3:
            result[year] = float(np.median(values))
    return result


# ##################################################################
# PART 4: PAGE LAYOUT
# ##################################################################

st.set_page_config(page_title="Stock Valuation", layout="centered")

RED = "#e0463c"
GREEN = "#3fb27f"
YELLOW = "#e0b03c"
COLORS = {"OVERVALUED": RED, "UNDERVALUED": GREEN, "FAIRLY VALUED": YELLOW,
          "UNDESIRABLE": RED, "DESIRABLE": GREEN, "NEUTRAL": YELLOW, "UNKNOWN": "gray"}


# ------------------------------------------------------------------
# Small helpers for the page
# ------------------------------------------------------------------
def money(x):
    return f"${x:,.2f}" if is_number(x) else "N/A"


def number(x):
    return f"{x:.2f}" if is_number(x) else "N/A"


def big_text(text, size=26, align="left"):
    """Write bold text. Words can be colored with <span style='color:...'>."""
    st.markdown(f"<p style='font-size:{size}px; font-weight:800; text-align:{align}'>{text}</p>",
                unsafe_allow_html=True)


def colored(word, color):
    return f"<span style='color:{color}'>{word}</span>"


def score_bar(name, score):
    """One bar from 1 to 10, like in the sketch."""
    width = 0 if not is_number(score) else (score - 1) / 9 * 100
    st.markdown(
        f"""<div style='display:flex; align-items:center; gap:12px; font-weight:700; margin:6px 0'>
              <div style='width:220px'>{name}</div>
              <div style='flex:1; height:14px; background:#4a4a4a; border-radius:4px'>
                <div style='width:{width}%; height:14px; background:#eeeeee; border-radius:4px'></div>
              </div>
              <div style='width:110px'>{number(score)} {score_word(score)}</div>
            </div>""",
        unsafe_allow_html=True)


def football_field(rows, price, fair):
    """Step 4: one horizontal bar per method (low to high), plus lines at market price and fair value."""
    rows = [r for r in rows if is_number(r[2]) and is_number(r[3])]
    methods = [r[0] for r in rows]
    lows = [max(r[2], 0) for r in rows]
    highs = [r[3] for r in rows]
    widths = [high - low for high, low in zip(highs, lows)]
    hover = [f"{money(low)} to {money(high)}" for low, high in zip(lows, highs)]

    fig = go.Figure()
    fig.add_trace(go.Bar(y=methods, x=widths, base=lows, orientation="h", marker_color="#8fb3d9",
                         text=hover, textposition="none", hovertemplate="%{y}: %{text}<extra></extra>"))
    fig.add_vline(x=price, line_color="white", line_width=2,
                  annotation_text=f"Market {money(price)}", annotation_position="top")
    if is_number(fair):
        fig.add_vline(x=fair, line_color=RED, line_width=2, line_dash="dash",
                      annotation_text=f"Fair value {money(fair)}", annotation_position="bottom")
    fig.update_layout(title="VALUATION GRAPH", paper_bgcolor="#5f5f5f", plot_bgcolor="#5f5f5f",
                      font_color="white", showlegend=False, height=420,
                      xaxis_title="Price per share ($)", yaxis_autorange="reversed")
    return fig


# ==================================================================
# TAB 1: PROJECT
# ==================================================================
def project_tab():
    left, right = st.columns(2)
    with left:
        big_text("ENTER STOCK TICKER HERE:", 22)
    with right:
        ticker = st.text_input("Ticker", "AAPL", label_visibility="collapsed").strip().upper()

    try:
        with st.spinner("Downloading data from Yahoo Finance..."):
            stock = get_stock(ticker)
    except Exception as error:
        st.error(f"Could not load {ticker}. Yahoo Finance said: {error}")
        st.write("Check the ticker. If it is correct, Yahoo may be limiting requests: "
                 "wait a few minutes and press R to try again.")
        return

    # ---------- which industry? (from the Damodaran Excel) ----------
    industries, companies = load_excel()
    industry = find_industry(ticker)
    if industry is None:
        industry = st.selectbox("Ticker not in the Damodaran file. Pick its industry:",
                                sorted(industries["industry"]))
    st.caption(f"{stock['name']} · Industry: {industry}")

    # ---------- Steps 2-3: fair value ----------
    with st.spinner("Downloading peer companies..."):
        risk_free = get_risk_free_rate()
        peers = get_peers(ticker, stock["industry_key"])
        is_financial = stock["sector"] == "Financial Services"
        peer_multiples, peer_margins = get_peer_data(peers, is_financial)

    r = discount_rate(risk_free, stock["beta"])
    dcf = dcf_price(stock["fcf"], stock["growth"], r, stock["shares"], stock["net_debt"])
    dcf_low, dcf_high = dcf_range(stock["fcf"], stock["growth"], r, stock["shares"], stock["net_debt"])
    relative_rows = peer_prices(stock, peer_multiples)
    fair, relative, blend = fair_value(dcf, relative_rows)
    result, mispricing = verdict(stock["price"], fair)

    # ---------- headline ----------
    color = COLORS[result]
    if result == "UNKNOWN":
        big_text("NOT ENOUGH DATA TO VALUE THIS STOCK")
    elif result == "FAIRLY VALUED":
        big_text(f"THIS STOCK IS {colored('FAIRLY VALUED', color)} ({mispricing:+.1%})")
    else:
        big_text(f"THIS STOCK IS {colored(result, color)} BY {colored(f'{abs(mispricing):.1%}', color)}")

    left, right = st.columns(2)
    with left:
        big_text(f"Market Price: {money(stock['price'])}", 20)
    with right:
        big_text(f"Fair Valued Price: {colored(money(fair), color)}", 20, "right")

    # ---------- Step 4: graph ----------
    all_rows = [["DCF", dcf, dcf_low, dcf_high, np.nan]] + relative_rows
    st.plotly_chart(football_field(all_rows, stock["price"], fair))
    st.caption(f"Fair value = {blend}. Bars show the peer 25th-75th percentile; "
               "the DCF bar shows discount rate ±1% and terminal growth ±0.5%.")

    # ---------- metrics row ----------
    peg = np.nan
    if stock["pe"] > 0 and stock["growth"] > 0:
        peg = stock["pe"] / (stock["growth"] * 100)
    left, right = st.columns(2)
    with left:
        big_text(f"DCF: {money(dcf)}", 20)
    with right:
        big_text(f"PEG: {number(peg)}", 20, "right")

    with st.expander("Valuation details"):
        table = pd.DataFrame(all_rows, columns=["Method", "Price", "Low", "High", "Peer median"])
        st.dataframe(table.round(2), hide_index=True)
        st.write(f"Risk-free rate (^TNX): {risk_free:.2%} · Beta: {number(stock['beta'])} · "
                 f"Discount rate: {r:.2%} · Analyst growth: {number(stock['growth'] * 100)}% · "
                 f"Median peer price: {money(relative)}")
        st.write("Peers: " + (", ".join(peers) if peers else "none found"))

    st.divider()

    # ---------- Step 1: industry desirability ----------
    row = industry_row(industry)
    growth = growth_score(row["growth"] * 100)
    risk = risk_score(row["unlevered_beta"])
    profit, level, trend = profitability_score(median_margins(peer_margins))
    total = industry_score(growth, profit, risk)
    label = industry_label(total)
    article = "AN" if label in ["UNDESIRABLE", "UNKNOWN"] else "A"

    big_text(f"THIS STOCK IS OPERATING IN {article} {colored(label, COLORS[label])} INDUSTRY", 22)
    st.caption(f"Score {number(total)} / 10 = 40% Growth + 35% Profitability + 25% Risk "
               "(6.5 or more = desirable, below 4 = undesirable)")
    score_bar("Growth (40%)", growth)
    score_bar("Profitability (35%)", profit)
    score_bar("Risk, higher = safer (25%)", risk)

    with st.expander("How the industry scores were built"):
        margin_name = "operating margin" if is_financial else "gross margin"
        st.write(f"Growth: g = ROE × retention = {row['growth']:.2%} (Damodaran)")
        st.write(f"Risk: unlevered beta = {row['unlevered_beta']:.2f} (Damodaran)")
        st.write(f"Profitability: level L = {number(level)}, trend T = {number(trend)}, "
                 f"from the peers' median {margin_name}")

    # ---------- Step 5 ----------
    st.divider()
    st.info("Step 5: to be added.")


# ==================================================================
# TABS 2-4
# ==================================================================
def source_code_tab():
    st.header("Source Code")
    file_name = st.selectbox("File", ["app.py", "requirements.txt"])
    with open(file_name, encoding="utf-8") as f:
        st.code(f.read(), language="python", line_numbers=True)


def markdown_tab(title, file_name):
    st.header(title)
    with open(file_name, encoding="utf-8") as f:
        st.markdown(f.read())


tab1, tab2, tab3, tab4 = st.tabs(["Project", "Source Code", "Bibliography", "Additional Notes"])
with tab1:
    project_tab()
with tab2:
    source_code_tab()
with tab3:
    markdown_tab("Bibliography", "bibliography.md")
with tab4:
    markdown_tab("Additional Notes", "notes.md")
