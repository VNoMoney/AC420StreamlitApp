*Template: prefilled with the methodology as built. Edit freely. Every number below lives in Part 1 (Settings) at the top of `app.py`.*

### Purpose

This app estimates whether a stock is overpriced or underpriced, and whether it operates in an attractive industry. It combines an intrinsic value (DCF) with a relative value (peer multiples), then scores the industry on growth, profitability and risk.

### Project steps

1. **Industry desirability**: score the industry on Growth, Profitability and Risk (1–10).
2. **Stock valuation metrics**: DCF, PEG, and peer-median P/E, EV/EBITDA, P/S and Book-to-Market.
3. **Fair value**: blend the DCF and the peer-implied prices into one fair value and a mispricing %.
4. **Valuation graph**: a football field chart of every method's range against the market price.
5. **[Step 5 — to be written.]**

### Methodology

**Fair value** = 50% × DCF + 50% × median of the valid peer-implied prices. If the DCF is invalid (for example, negative free cash flow), the relative value gets 100%, and the reverse.

**Mispricing** = (Market price − Fair value) ÷ Fair value. Within ±10% the stock is *fairly valued*; above is *overvalued*; below is *undervalued*.

**DCF**
- Starting point: the latest annual free cash flow (operating cash flow − capital expenditure).
- Growth: the analyst long-term EPS growth estimate (next-year estimate if missing), capped at 25%, for 5 years.
- Discount rate: r = rf + β × 5%, with rf = the 10-year Treasury yield (^TNX) and β from Yahoo Finance (1.0 if missing).
- Terminal growth: 2.5% (Gordon growth model).
- Equity value = Enterprise value − debt + cash, divided by shares outstanding.
- Chart range: discount rate ±1 pp and terminal growth ±0.5 pp.

**Peer-implied prices** (peers = up to 8 of Yahoo Finance's top companies in the stock's industry)
| Method | Implied price |
|---|---|
| P/E | peer median P/E × EPS |
| EV/EBITDA | (peer median EV/EBITDA × EBITDA − net debt) ÷ shares |
| P/S | peer median P/S × sales per share |
| B/M | book value per share ÷ peer median B/M (B/M = 1 ÷ P/B) |
| PEG | peer median PEG × growth (%) × EPS, with PEG = P/E ÷ analyst growth (%) |

Negative or missing multiples are skipped and shown as N/A. Chart ranges use the peer 25th–75th percentiles.

**Industry desirability** (each score clipped to 1–10)
- Growth = 5 + 0.28 × (g% − 8), with g = ROE × retention from Damodaran, capped at 25%.
- Risk = 5 − 6 × (unlevered beta − 1). A higher score means lower risk.
- Profitability = 0.7 × L + 0.3 × T, with L = 5 + 0.125 × (peer median gross margin % − 35) and T = 5 + 1.0 × (change in peer median gross margin, latest year vs 3 years earlier, in pp). Financial-sector companies use operating margin instead.
- Composite = 40% Growth + 35% Profitability + 25% Risk. ≥ 6.5 is *desirable*; < 4 is *undesirable*; otherwise *neutral*.

### Assumptions

- The equity risk premium is a flat 5%.
- Yahoo Finance data is accurate and current; Yahoo results are cached for 6 hours.
- The Damodaran file reflects the latest annual update; tickers not in the file can be mapped to an industry by hand.

### Limitations

- Analyst growth estimates are not available for every stock, and Yahoo's "trailing earnings growth" fallback can be noisy.
- The DCF is sensitive to the discount rate and terminal growth; the chart shows that range.
- Peer groups come from Yahoo's industry classification, which can differ from Damodaran's.
- Yahoo shows only about 4 years of annual statements, so the 3-year margin trend is the longest available.
- The 35% gross margin baseline was set for gross margins; for financials, operating margins are compared against the same baseline.
- Banks and insurers have little meaningful FCF or EBITDA, so their fair value often relies on P/E, P/B and PEG only.
- This is an educational tool, not investment advice.

### Future work

- [Your notes here]
