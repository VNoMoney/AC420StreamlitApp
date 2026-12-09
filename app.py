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
    """Growth = 5 + 0.29 x (g% - 8). g = ROE x retention, capped at 25%."""
    if not is_number(growth_pct):
        return np.nan
    growth_pct = min(growth_pct, 25)
    return clip_score(5 + 0.29 * (growth_pct - 8))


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
# Rule: only GOOD answers are saved in the cache. When Yahoo sends back
# nothing, the download function raises an error, Streamlit does not save
# it, and the app simply asks Yahoo again next time.
# ==================================================================

@st.cache_data(ttl=CACHE_SECONDS)
def download_info(ticker):
    """Company summary (price, ratios, sector...). Raises an error if Yahoo sends nothing."""
    info = yf.Ticker(ticker).info
    if info is None or len(info) < 10:
        raise ValueError("Yahoo sent an empty company summary")
    return info


@st.cache_data(ttl=CACHE_SECONDS)
def download_table(ticker, table):
    """One annual financial statement: "income", "balance" or "cashflow"."""
    stock = yf.Ticker(ticker)
    if table == "income":
        df = stock.income_stmt
    elif table == "balance":
        df = stock.balance_sheet
    else:
        df = stock.cashflow
    if df is None or df.empty:
        raise ValueError("Yahoo sent an empty " + table + " statement")
    return df


@st.cache_data(ttl=CACHE_SECONDS)
def download_last_price(ticker):
    """Last closing price from the price history."""
    history = yf.Ticker(ticker).history(period="5d")
    if len(history) == 0:
        raise ValueError("Yahoo sent no price history")
    return float(history["Close"].iloc[-1])


@st.cache_data(ttl=CACHE_SECONDS)
def download_analyst_growth(ticker):
    """Analyst growth estimate as a decimal (0.12 = 12%): long-term first, then next year."""
    estimates = yf.Ticker(ticker).growth_estimates
    for period in ["LTG", "+5y", "+1y"]:
        if estimates is not None and period in estimates.index:
            value = to_number(estimates.loc[period].iloc[0])
            if not np.isnan(value):
                return value
    raise ValueError("no analyst growth estimate")


@st.cache_data(ttl=CACHE_SECONDS)
def get_risk_free_rate():
    """10-year US Treasury yield (^TNX). Yahoo quotes it in %, e.g. 4.2 means 4.2%."""
    try:
        history = yf.Ticker("^TNX").history(period="5d")
        rate = history["Close"].iloc[-1] / 100
        if 0 < rate < 0.20:  # sanity check: a real 10-year yield is between 0% and 20%
            return rate
        return 0.042
    except Exception:
        return 0.042  # backup value if Yahoo does not answer


def try_info(ticker):
    try:
        return download_info(ticker)
    except Exception:
        return {}  # empty dictionary: every value will show as N/A or use a backup


def try_table(ticker, table):
    try:
        return download_table(ticker, table)
    except Exception:
        return pd.DataFrame()  # empty table


def simple_name(name):
    """'Total Revenue', 'TotalRevenue' and 'total revenue' all become 'totalrevenue'."""
    return str(name).replace(" ", "").lower()


def find_row(table, row_names):
    """Find a row in a financial statement, whatever its spacing or capital letters.
    Returns the row as {year: value} (most recent year first), or an empty dictionary."""
    for wanted in row_names:
        for name in table.index:
            if simple_name(name) == simple_name(wanted):
                row = {}
                for date in table.columns:
                    value = to_number(table.loc[name, date]) if table.index.is_unique else np.nan
                    if not np.isnan(value):
                        row[pd.Timestamp(date).year] = value
                if len(row) > 0:
                    return dict(sorted(row.items(), reverse=True))
    return {}


def latest(table, row_names):
    """Most recent value of the first row name found in a financial statement."""
    row = find_row(table, row_names)
    if len(row) == 0:
        return np.nan
    return list(row.values())[0]


REVENUE_ROWS = ["Total Revenue", "Operating Revenue", "Revenue"]


def first_number(a, b):
    """Return a if it is a number, otherwise b (used for backups)."""
    return a if is_number(a) else b


def divide(a, b):
    """a / b, or NaN if b is missing or zero."""
    if is_number(a) and is_number(b) and b != 0:
        return a / b
    return np.nan


def margins_by_year(income, row_name):
    """{year: profit / revenue in %} for every year in the income statement."""
    revenues = find_row(income, REVENUE_ROWS)
    profits = find_row(income, [row_name])
    if row_name == "Gross Profit" and len(profits) == 0:
        # Backup: gross profit = revenue - cost of revenue
        costs = find_row(income, ["Cost Of Revenue", "Reconciled Cost Of Revenue"])
        for year in revenues:
            if year in costs:
                profits[year] = revenues[year] - costs[year]
    result = {}
    for year in revenues:
        if year in profits and revenues[year] > 0:
            result[year] = profits[year] / revenues[year] * 100
    return result


def get_stock(ticker, need_cash_flow=True):
    """Everything we need about one stock, as a dictionary.

    Each value comes from Yahoo's company summary ("info") when possible.
    If Yahoo leaves it out, we compute it from the financial statements instead.
    """
    info = try_info(ticker)
    income = try_table(ticker, "income")
    balance = try_table(ticker, "balance")

    # ---- price ----
    price = to_number(info.get("currentPrice") or info.get("regularMarketPrice"))
    if np.isnan(price):
        price = download_last_price(ticker)  # raises an error if this fails too

    # ---- size and earnings ----
    shares = first_number(to_number(info.get("sharesOutstanding")),
                          latest(balance, ["Ordinary Shares Number", "Share Issued"]))
    revenue = first_number(to_number(info.get("totalRevenue")), latest(income, REVENUE_ROWS))
    ebitda = first_number(to_number(info.get("ebitda")), latest(income, ["EBITDA", "Normalized EBITDA"]))
    eps = first_number(to_number(info.get("trailingEps")), latest(income, ["Diluted EPS", "Basic EPS"]))
    if np.isnan(eps):  # backup: net income / shares
        eps = divide(latest(income, ["Net Income Common Stockholders", "Net Income"]), shares)
    debt = first_number(to_number(info.get("totalDebt")), latest(balance, ["Total Debt"]))
    cash = first_number(to_number(info.get("totalCash")),
                        latest(balance, ["Cash Cash Equivalents And Short Term Investments",
                                         "Cash And Cash Equivalents"]))
    net_debt = np.nan_to_num(debt) - np.nan_to_num(cash)
    equity = latest(balance, ["Stockholders Equity", "Common Stock Equity"])
    book_value_ps = first_number(to_number(info.get("bookValue")), divide(equity, shares))

    # ---- multiples (computed ourselves when Yahoo leaves them out) ----
    market_cap = price * shares if is_number(shares) else np.nan
    pe = first_number(to_number(info.get("trailingPE")), divide(price, eps) if eps > 0 else np.nan)
    ps = first_number(to_number(info.get("priceToSalesTrailing12Months")), divide(market_cap, revenue))
    pb = first_number(to_number(info.get("priceToBook")), divide(price, book_value_ps))
    ev_ebitda = first_number(to_number(info.get("enterpriseToEbitda")),
                             divide(market_cap + net_debt, ebitda) if ebitda > 0 else np.nan)

    # ---- growth: analyst estimate, else Yahoo's earnings growth, else past revenue growth ----
    try:
        growth = download_analyst_growth(ticker)
        growth_source = "analyst estimate"
    except Exception:
        growth = to_number(info.get("earningsGrowth"))
        growth_source = "Yahoo earnings growth"
        revenues = list(find_row(income, REVENUE_ROWS).values())  # most recent first
        if np.isnan(growth) and len(revenues) >= 2 and revenues[-1] > 0:
            years = len(revenues) - 1
            growth = (revenues[0] / revenues[-1]) ** (1 / years) - 1
            growth_source = f"past {years}-year revenue growth (no analyst estimate)"
        if np.isnan(growth):
            growth_source = "not available"

    # ---- free cash flow (only needed for the DCF of the main stock) ----
    fcf = np.nan
    if need_cash_flow:
        cashflow = try_table(ticker, "cashflow")
        fcf = latest(cashflow, ["Free Cash Flow"])
        if np.isnan(fcf):  # backup: operating cash flow + capital expenditure (a negative number)
            fcf = latest(cashflow, ["Operating Cash Flow"]) + latest(cashflow, ["Capital Expenditure"])
        fcf = first_number(fcf, to_number(info.get("freeCashflow")))

    return {
        "name": info.get("longName", ticker),
        "price": price,
        "eps": eps,
        "ebitda": ebitda,
        "revenue": revenue,
        "shares": shares,
        "net_debt": net_debt,
        "book_value_ps": book_value_ps,
        "fcf": fcf,
        "beta": to_number(info.get("beta")),
        "growth": growth,
        "growth_source": growth_source,
        "pe": pe,
        "ev_ebitda": ev_ebitda,
        "ps": ps,
        "pb": pb,
        "market_cap": market_cap,
        "sector": info.get("sector", ""),
        "industry_key": info.get("industryKey", ""),
        "gross_margins": margins_by_year(income, "Gross Profit"),
        "operating_margins": margins_by_year(income, "Operating Income"),
        "summary_ok": len(info) > 0,
    }


@st.cache_data(ttl=CACHE_SECONDS)
def download_prices(tickers):
    """Last 5 days of prices and volumes for many tickers in one download."""
    prices = yf.download(tickers, period="5d", progress=False, auto_adjust=True)
    if prices is None or len(prices) == 0:
        raise ValueError("Yahoo sent no prices")
    return prices


@st.cache_data(ttl=CACHE_SECONDS)
def download_top_companies(industry_key):
    """Yahoo's list of the biggest companies in an industry."""
    top = yf.Industry(industry_key).top_companies
    if top is None or len(top) == 0:
        raise ValueError("no top companies")
    return list(top.index)


def damodaran_peers(ticker, industry):
    """The most traded NYSE/Nasdaq companies in the same Damodaran industry."""
    industries, companies = load_excel()
    same = companies[companies["industry"] == industry]
    candidates = []
    for _, row in same.iterrows():
        listing = str(row["exchange_ticker"])
        symbol = row["ticker"].replace(".", "-")
        if listing.startswith(("NYSE:", "NasdaqGS:")) and symbol != ticker:
            candidates.append(symbol)
    if len(candidates) == 0:
        return []

    # Rank by dollars traded per day (price x volume), a quick stand-in for
    # "biggest company". One download covers all of them.
    try:
        prices = download_prices(candidates)
        dollar_volume = (prices["Close"] * prices["Volume"]).mean()
        return list(dollar_volume.dropna().sort_values(ascending=False).index)
    except Exception:
        return candidates


def get_peers(ticker, industry_key, industry):
    """Peer companies. First Yahoo's top companies in the industry, then
    (if that gives fewer than MAX_PEERS) the Damodaran industry list."""
    peers = []
    sources = []
    if industry_key:
        try:
            peers = [p for p in download_top_companies(industry_key) if p != ticker]
            sources.append("Yahoo Finance top companies")
        except Exception:
            pass

    if len(peers) < MAX_PEERS:
        added = False
        for symbol in damodaran_peers(ticker, industry):
            if len(peers) >= MAX_PEERS:
                break
            if symbol not in peers:
                peers.append(symbol)
                added = True
        if added:
            sources.append("Damodaran industry list (most traded)")

    if len(sources) == 0:
        return [], "no peers found"
    return peers[:MAX_PEERS], " + ".join(sources)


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
            peer_stock = get_stock(peer, need_cash_flow=False)
        except Exception:
            continue  # skip a peer Yahoo cannot find

        for name in ["pe", "ev_ebitda", "ps", "pb"]:
            multiples[name].append(peer_stock[name])

        # PEG = P/E / growth in %
        if peer_stock["pe"] > 0 and peer_stock["growth"] > 0:
            multiples["peg"].append(peer_stock["pe"] / (peer_stock["growth"] * 100))

        # Margin per year: gross margin, or operating margin for banks
        if use_operating_margin:
            peer_margins = peer_stock["operating_margins"]
        else:
            peer_margins = peer_stock["gross_margins"]
        for year, value in peer_margins.items():
            margins.setdefault(year, []).append(value)

    return multiples, margins


def median_margins(margins):
    """Median peer margin per year.
    A year is kept if at least 3 peers report it (or at least half of the peers,
    when there are only a few), so one odd year with a single peer is not used."""
    if len(margins) == 0:
        return {}
    most_peers = max(len(values) for values in margins.values())
    needed = min(3, max(1, (most_peers + 1) // 2))
    result = {}
    for year, values in margins.items():
        if len(values) >= needed:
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
    if len(rows) == 0:
        return None  # nothing to draw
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


def check_one(stock, name, industry_key):
    """Download one piece of data straight from Yahoo and describe what came back."""
    if name == "Company summary (info)":
        return f"{len(stock.info)} fields"
    if name == "Price history":
        return f"{len(stock.history(period='5d'))} days"
    if name == "Income statement":
        return f"{len(stock.income_stmt.columns)} years"
    if name == "Balance sheet":
        return f"{len(stock.balance_sheet.columns)} years"
    if name == "Cash flow statement":
        return f"{len(stock.cashflow.columns)} years"
    if name == "Analyst growth estimates":
        return f"{len(stock.growth_estimates)} rows"
    if name == "Industry top companies":
        return f"{len(yf.Industry(industry_key).top_companies)} companies"


def yahoo_data_check(ticker, industry_key):
    """Ask Yahoo for each piece of data again (without the cache) and show what came back."""
    st.write(f"yfinance version: {yf.__version__}")
    if not st.button("Run the check"):
        return
    stock = yf.Ticker(ticker)
    names = ["Company summary (info)", "Price history", "Income statement", "Balance sheet",
             "Cash flow statement", "Analyst growth estimates", "Industry top companies"]
    for name in names:
        try:
            st.write(f"✅ {name}: {check_one(stock, name, industry_key)}")
        except Exception as error:
            st.write(f"❌ {name}: {type(error).__name__}: {error}")

    # Which statement rows does the app find? (latest value of each)
    st.write("**Rows the app looks for in the statements:**")
    wanted = [("income", REVENUE_ROWS), ("income", ["Diluted EPS", "Basic EPS"]),
              ("income", ["Net Income Common Stockholders", "Net Income"]),
              ("income", ["EBITDA", "Normalized EBITDA"]), ("income", ["Gross Profit"]),
              ("balance", ["Ordinary Shares Number", "Share Issued"]), ("balance", ["Total Debt"]),
              ("balance", ["Stockholders Equity", "Common Stock Equity"]),
              ("cashflow", ["Free Cash Flow"]), ("cashflow", ["Operating Cash Flow"])]
    try:
        tables = {"income": stock.income_stmt, "balance": stock.balance_sheet, "cashflow": stock.cashflow}
    except Exception as error:
        st.write(f"❌ Could not download the statements: {error}")
        return
    for table_name, row_names in wanted:
        value = latest(tables[table_name], row_names)
        mark = "✅" if is_number(value) else "❌"
        st.write(f"{mark} {table_name}: {row_names[0]} = {value:,.2f}" if is_number(value)
                 else f"{mark} {table_name}: {row_names[0]} not found")
    st.write("First rows of the income statement, as Yahoo names them:")
    st.write(", ".join(str(name) for name in list(stock.income_stmt.index)[:25]))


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
    if not stock["summary_ok"]:
        st.warning("Yahoo did not send this company's summary, so some numbers were "
                   "computed from its financial statements instead.")

    # ---------- Steps 2-3: fair value ----------
    with st.spinner("Downloading peer companies..."):
        risk_free = get_risk_free_rate()
        peers, peer_source = get_peers(ticker, stock["industry_key"], industry)
        # Banks and insurers have no gross margin: use operating margin instead
        is_financial = stock["sector"] == "Financial Services" or any(
            word in industry for word in ["Bank", "Insurance", "Financ", "Brokerage", "Invest"])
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
    chart = football_field(all_rows, stock["price"], fair)
    if chart is None:
        st.warning("VALUATION GRAPH: no valuation method had enough data to draw a bar. "
                   "Open 'Yahoo data check' at the bottom of the page to see what Yahoo sent back.")
    else:
        st.plotly_chart(chart)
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
        st.write(f"Inputs for {ticker}: EPS {number(stock['eps'])} · Revenue {money(stock['revenue'])} · "
                 f"EBITDA {money(stock['ebitda'])} · Free cash flow {money(stock['fcf'])} · "
                 f"Shares {number(stock['shares'])} · Book value per share {money(stock['book_value_ps'])}")
        st.write(f"Risk-free rate (^TNX): {risk_free:.2%} · Beta: {number(stock['beta'])} · "
                 f"Discount rate: {r:.2%} · Growth: {number(stock['growth'] * 100)}% ({stock['growth_source']}) · "
                 f"Median peer price: {money(relative)}")
        st.write(f"Peers ({peer_source}): " + (", ".join(peers) if peers else "none found"))

    st.divider()

    # ---------- Step 1: industry desirability ----------
    row = industry_row(industry)
    growth = growth_score(row["growth"] * 100)
    risk = risk_score(row["unlevered_beta"])
    peer_median_margins = median_margins(peer_margins)
    profit, level, trend = profitability_score(peer_median_margins)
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
        if len(peer_median_margins) > 0:
            st.write("Peer median " + margin_name + " by year: " + ", ".join(
                f"{year}: {value:.1f}%" for year, value in sorted(peer_median_margins.items())))
        else:
            st.write("No peer reported enough margin data, so Profitability is N/A.")

    # ---------- Yahoo data check (for finding problems) ----------
    with st.expander("Yahoo data check"):
        yahoo_data_check(ticker, stock["industry_key"])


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
