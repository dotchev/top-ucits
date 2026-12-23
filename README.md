# JustETF Fund Data

Fetches the full ETF/ETC universe from [justetf.com](https://www.justetf.com)
and saves it as one CSV row per unique fund, then optionally filters and ranks it.

| Script | Purpose |
| --- | --- |
| [fetch_justetf_funds.py](fetch_justetf_funds.py) | Fetches all funds from JustETF → `justetf-funds.csv` (no filtering or sorting) |
| [filter_justetf_funds.py](filter_justetf_funds.py) | Sorts by return/risk, optionally filtering by minimum annualized return → `justetf-funds-filtered.csv` |
| [add_sharpe.py](add_sharpe.py) | Adds 1Y/3Y/5Y Sharpe ratios for every fund → `justetf-funds-sharpe.csv` |

## What it does

1. Loads the JustETF search page and parses a dynamic [Wicket](https://wicket.apache.org/)
   counter that the screener endpoint requires.
2. Queries the screener endpoint once per **strategy category**:
   - `epg-longOnly` → *Long-only* (passive buy-and-hold ETFs/ETCs)
   - `epg-activeEtfs` → *Active* (actively managed ETFs)
   - `epg-shortAndLeveraged` → *Short & Leveraged* (leveraged/inverse products)
3. Merges results by ISIN. If the same ISIN appears in more than one category,
   the strategy labels are combined (e.g. `Long-only, Active`).
4. Writes every unique fund to [justetf-funds.csv](justetf-funds.csv), in the
   order returned by JustETF.

Exactly **4 HTTP requests** are made per run: 1 `GET` for the page + counter,
and 3 `POST`s to the screener (one per strategy). There are no local input
files — all data is fetched live.

## Usage

Create a virtual environment and install dependencies (first time only):

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt    # requests, pandas
```

Then, in each new shell, activate the venv and run the script:

```bash
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python3 fetch_justetf_funds.py
```

On completion it overwrites `justetf-funds.csv` and prints a summary:

```
Fetched rows: <raw rows across all strategies>
Unique funds: <after merging by ISIN>
Saved rows: <written to CSV>
Output file: <absolute path to justetf-funds.csv>
```

A typical run fetches ~4,800 raw rows and writes ~4,200 unique funds.

## Filtering and ranking

[filter_justetf_funds.py](filter_justetf_funds.py) reads the fetched CSV
locally (no HTTP requests) and writes a filtered, ranked copy with the input
columns plus `category` and `score`:

```bash
python3 filter_justetf_funds.py                      # defaults → justetf-funds-filtered.csv
python3 filter_justetf_funds.py -c Equity            # rank equity funds only
python3 filter_justetf_funds.py --min-return 10      # keep only funds with ≥ 10%/year over every available 1Y/3Y/5Y period
python3 filter_justetf_funds.py --as-of 2026-12-08   # fund ages as of the fetch date
python3 filter_justetf_funds.py -i in.csv -o out.csv # custom input/output files
```

| Option | Default | Meaning |
| --- | --- | --- |
| `-m`, `--min-return` | none | Minimum annualized 1Y/3Y/5Y return, in percent per year; omit to skip return filtering |
| `--min-years` | `1` | Drop funds younger than this (years since inception) |
| `--include-leveraged` | off | Keep *Short & Leveraged* products (dropped by default) |
| `-c`, `--category` | all | Keep only this category (`Equity`, `Bonds`, `Commodities`, `Crypto`, `Multi-asset`, `Cash`); repeatable |
| `--as-of` | today | Date used to compute fund ages |
| `-i`, `--input` | `justetf-funds.csv` | Input CSV (next to the script) |
| `-o`, `--output` | `justetf-funds-filtered.csv` | Output CSV (next to the script) |

- **Filter:** leveraged/inverse products and funds younger than `--min-years`
  are dropped. With `--min-return`, JustETF's cumulative `3Y_ret_%` and
  `5Y_ret_%` are annualized (`(1 + r)^(1/n) - 1`) and a fund is kept only if
  *every available* 1Y/3Y/5Y annualized return is ≥ the threshold.
- **Score:** a fund is compared only with funds of the same `category`
  (guessed from its name), on these measures:
  - **Sharpe above cash** per horizon: (annualized return − cash) / volatility.
    "Cash" is the return of the Xtrackers EUR Overnight Rate Swap fund in the
    same file (plus its TER). Plain return/volatility, used before, put
    money-market funds with ~0.2% volatility at the top.
  - **Calmar above cash** per horizon: (annualized return − cash) / |max drawdown|.
  - **Worst calendar year** among `Y1`–`Y4`.

  Each measure becomes a percentile within the category. The percentiles are
  averaged with `HORIZON_WEIGHTS` (5Y 0.45, 3Y 0.30, 1Y 0.05; Sharpe 60% and
  Calmar 40% of each) and `WORST_YEAR_WEIGHT` 0.20, **re-weighted over the
  measures the fund has** — a 3-year-old fund is judged on 1Y/3Y and its
  calendar years, with no stand-in for the missing 5Y. The result is then
  **shrunk toward the category middle** by track length
  (`years / (years + SHRINK_YEARS)`, `SHRINK_YEARS = 2`, with years capped at
  `MAX_TRACK_YEARS = 5` since no measure looks back further), so short records
  count less. Funds under €100M lose 0.03 for closure and liquidity risk.
  There is no fee penalty: JustETF returns are already net of TER.

  Cash-category funds are listed last: their excess return is ~0 by design.
  Because scores are within-category percentiles, the overall list mixes the
  best of each category (e.g. gold ETCs next to equity funds); use
  `-c Equity` for a single-asset-class ranking.

  Why these weights: in a test that ranked funds with the May 2026 snapshot
  (`archive/`) and looked at the next 6 months, the 5Y Sharpe and the worst
  calendar year predicted best, while the 1Y Sharpe and 1Y momentum pointed
  the wrong way. That is one period, so treat the constants at the top of the
  script as a starting point.

It prints a summary of the filters, saved rows and the output path.

## Sharpe ratios

[add_sharpe.py](add_sharpe.py) reads the fetched CSV locally and writes a copy
with all funds in the same order plus `1Y_sharpe`, `3Y_sharpe` and `5Y_sharpe`:

```bash
python3 add_sharpe.py                               # justetf-funds.csv → justetf-funds-sharpe.csv
python3 add_sharpe.py --risk-free 4                 # fixed 4%/year risk-free rate
python3 add_sharpe.py --risk-free-isin LU0335044896 # use another fund's return
python3 add_sharpe.py -i in.csv -o out.csv          # custom input/output files
```

Each ratio is `(annualized return − risk-free return) / volatility`. By default
the risk-free return is that of the EUR overnight-rate fund `LU0290358497`
(XEON) over the same period, plus its TER (returns are net of TER). A ratio is
blank when the return or volatility is missing. Cash-like funds can get extreme values because their
volatility is close to zero.

## Output columns

In `justetf-funds.csv` rows are in JustETF's native order; `justetf-funds-filtered.csv` adds `category` and `score` (see above). Column names use compact abbreviations
(periods: `1W`/`1M`/`3M`/`6M`/`YTD`/`1Y`/`3Y`/`5Y`; metrics: `_ret_%` return,
`_rr` return/risk, `_vol_%` volatility, `_mdd_%` max drawdown, `_yield_%`
dividend yield). `Y1`–`Y4` are discrete calendar-year returns (most recent
first), distinct from the trailing `1Y` window.

All `_ret_%` columns are **total returns**: they include dividends, so
distributing and accumulating funds can be compared directly.

| Column | Meaning |
| --- | --- |
| `ticker`, `name` | Exchange ticker and fund name |
| `isin`, `wkn`, `valor` | Security identifiers (ISIN, German WKN, Swiss Valor) |
| `ccy` | Fund base currency |
| `ter_%` | Total expense ratio (% per year) |
| `dist` | Distribution policy (distributing / accumulating) |
| `repl` | Replication method (physical / synthetic) |
| `size_m` | Fund size (millions) |
| `holdings` | Number of holdings |
| `inception` | Inception date (ISO 8601) |
| `domicile` | Country of domicile |
| `sec_lending` | Whether the fund engages in securities lending |
| `sustainable` | Whether classified as sustainable / ESG |
| `1W_ret_%` … `YTD_ret_%` | Trailing returns over 1W/1M/3M/6M and year-to-date |
| `1Y_ret_%`, `1Y_rr`, `1Y_vol_%`, `1Y_mdd_%`, `1Y_yield_%` | Trailing 1-year return, return/risk, volatility, max drawdown, dividend yield |
| `Y1_ret_%` … `Y4_ret_%` | Discrete calendar-year returns, most recent first |
| `3Y_ret_%`, `3Y_rr`, `3Y_vol_%`, `3Y_mdd_%` | Trailing 3-year metrics |
| `5Y_ret_%`, `5Y_rr`, `5Y_vol_%`, `5Y_mdd_%` | Trailing 5-year metrics |
| `mdd_%` | Max drawdown since inception |
| `yield_%` | Current dividend yield |
| `strategy` | JustETF strategy category/categories |

Full per-column descriptions live next to `OUTPUT_COLUMNS` in
[fetch_justetf_funds.py](fetch_justetf_funds.py).

## Notes for coding agents

- **Single source of truth for the schema** is `OUTPUT_COLUMNS` in the script.
  `output_row()` maps raw JustETF JSON keys (e.g. `threeYearReturnPerRiskCUR`)
  to these output names — when changing columns, keep both in sync or
  `csv.DictWriter` will raise on the mismatch.
- The screener endpoint requires the dynamic Wicket counter from the page; don't
  hard-code it. See `fetch_counter()` / `COUNTER_RE`.
- `parse_number`, `clean_text`, and `parse_date` normalize values: strip `%` and
  thousands separators, remove embedded HTML (e.g. `<br />`), and convert
  JustETF `dd/mm/yyyy` dates to ISO `yyyy-mm-dd`.
- Be polite to the API — this is live third-party data. Avoid extra requests for
  fields derivable from data already in hand.
