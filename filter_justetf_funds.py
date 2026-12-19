"""Filter and rank JustETF fund data.

Reads the CSV written by fetch_justetf_funds.py, drops products that don't fit
a buy-and-hold comparison, optionally drops funds below a minimum annualized
return, and sorts the rest by a risk-adjusted score, best first.

Universe (defaults, see options):
  * "Short & Leveraged" products are dropped (--include-leveraged keeps them).
  * Funds younger than --min-years (default 1) are dropped.
  * With --min-return, a fund is kept only if every available 1Y/3Y/5Y
    annualized return is >= the threshold (3Y/5Y returns are cumulative in the
    input, so they are annualized first).

Score (see README for the reasoning):
  1. Every fund gets a coarse category from its name: Equity, Bonds,
     Commodities, Crypto, Multi-asset or Cash.
  2. Per horizon (1Y/3Y/5Y) it gets the Sharpe ratio above cash
     ((annualized return - cash return) / volatility) and the Calmar ratio above
     cash ((annualized return - cash return) / |max drawdown|), plus the worst
     discrete calendar-year return (Y1-Y4). "Cash" is the return of a EUR
     overnight-rate fund in the same file, so money-market funds score ~0
     instead of topping the list.
  3. Each measure becomes a percentile among the funds of the same category
     that have it.
  4. The percentiles are combined with HORIZON_WEIGHTS (long horizons count
     most, 1Y little) and WORST_YEAR_WEIGHT, re-weighted over the measures the
     fund actually has, so a missing 5Y figure is neither a penalty nor a bonus.
  5. The combined percentile is shrunk toward the category middle (0.5) by
     track length: factor = years / (years + SHRINK_YEARS).
  6. Small tie-breaking penalties for a high fee (relative to the category) and
     for funds under SMALL_FUND_SIZE_M.

Cash funds are listed after all others: their excess return is ~0 by
definition, so a within-category percentile says nothing useful about them.

Input: justetf-funds.csv (configurable via --input).
Output: justetf-funds-filtered.csv (configurable via --output) with the input
columns plus `category` and `score`.
"""

from __future__ import annotations

import argparse
import csv
import re
from bisect import bisect_left, bisect_right
from datetime import date
from pathlib import Path


# (return column, number of years) — 3Y/5Y returns are cumulative.
RETURN_PERIODS = [("1Y_ret_%", 1), ("3Y_ret_%", 3), ("5Y_ret_%", 5)]

# Weight of each horizon's Sharpe+Calmar pair. A backtest (May -> Dec 2026)
# found the 5Y Sharpe predictive and the 1Y Sharpe pointing the wrong way
# (momentum reversal), hence the tilt. Single period: a starting point only.
HORIZON_WEIGHTS = {5: 0.45, 3: 0.30, 1: 0.05}
# Share of a horizon's weight given to Sharpe; the rest goes to Calmar.
SHARPE_SHARE = 0.6
# Weight of the worst calendar-year return (Y1-Y4).
WORST_YEAR_WEIGHT = 0.20
# Minimum calendar years needed for the worst-year measure to count.
MIN_CALENDAR_YEARS = 2

# Cash benchmark: Xtrackers II EUR Overnight Rate Swap UCITS ETF 1C. Its TER
# is added back to get the gross cash rate. Used only if present in the input.
RISK_FREE_ISIN = "LU0290358497"
# Annualized cash returns (%) used when the benchmark fund is missing.
FALLBACK_RISK_FREE = {1: 2.0, 3: 2.5, 5: 2.0}

# Shrinkage toward the category middle: a fund with this many years of
# history keeps half of its distance from 0.5.
SHRINK_YEARS = 2.0

# Tie-breakers, in score points (score is roughly 0-1).
TER_PENALTY = 0.05          # times the fund's TER percentile in its category
SMALL_FUND_SIZE_M = 50.0    # fund size (millions) below which...
SMALL_FUND_PENALTY = 0.03   # ...this is subtracted

# Drawdowns smaller than this (in %) are floored, so near-zero drawdowns don't
# blow up the Calmar ratio.
MIN_DRAWDOWN = 1.0

LEVERAGED_STRATEGY = "Short & Leveraged"
CASH = "Cash"

# Category rules, checked in order against the fund name (case-insensitive).
CATEGORY_RULES = [
    (CASH, r"overnight|money market|ultra ?-?short|short maturity|€str|\bcash\b|"
           r"\b0-[16] ?(m|y|yr|year)?\b"),
    ("Crypto", r"bitcoin|ethereum|crypto|solana|\bxrp\b|cardano|staking"),
    # Commodity keywords, but not equity funds (miners, "Oil & Gas" sector
    # ETFs, "Goldman"): commodity products are ETCs, except UCITS ETFs that
    # say "commodit" in the name.
    ("Commodities", r"^(?!.*(miner|mining|producer|equit|compan|\bstocks?\b))"
                    r"(?!(?!.*commodit).*ucits)"
                    r".*(physical|\bgold\b|silver|platinum|palladium|rhodium|"
                    r"copper|kupfer|commodit|crude|\boil\b|brent|wti|natural gas|"
                    r"metals|agricultur|wheat|carbon|\betc\b)"),
    ("Bonds", r"bond|treasur|gilt|govt|government|aggregate|credit|corporate|"
              r"high yield|\btips\b|inflation|fixed income|\bdebt\b|sovereign|"
              r"floating rate|\bbund|t-bill|duration"),
    ("Multi-asset", r"multi.?asset|portfolio|balanced|allocation|conservative"),
]
DEFAULT_CATEGORY = "Equity"


def parse_float(value: str | None) -> float | None:
    if value is None or value.strip() == "":
        return None
    return float(value)


def annualized(row: dict[str, str], column: str, years: int) -> float | None:
    cumulative = parse_float(row.get(column))
    if cumulative is None:
        return None
    return ((1 + cumulative / 100) ** (1 / years) - 1) * 100


def annualized_returns(row: dict[str, str]) -> list[float]:
    """Annualized returns (percent) for each available 1Y/3Y/5Y period."""
    returns = [annualized(row, column, years) for column, years in RETURN_PERIODS]
    return [r for r in returns if r is not None]


def passes_filter(row: dict[str, str], min_return: float) -> bool:
    returns = annualized_returns(row)
    return bool(returns) and all(r >= min_return for r in returns)


def category(name: str) -> str:
    for label, pattern in CATEGORY_RULES:
        if re.search(pattern, name, re.IGNORECASE):
            return label
    return DEFAULT_CATEGORY


def age_years(row: dict[str, str], as_of: date) -> float | None:
    inception = row.get("inception") or ""
    try:
        start = date.fromisoformat(inception)
    except ValueError:
        return None
    return (as_of - start).days / 365.25


def risk_free_rates(rows: list[dict[str, str]]) -> dict[int, float]:
    rates = dict(FALLBACK_RISK_FREE)
    for row in rows:
        if row.get("isin") != RISK_FREE_ISIN:
            continue
        ter = parse_float(row.get("ter_%")) or 0.0
        for column, years in RETURN_PERIODS:
            value = annualized(row, column, years)
            if value is not None:
                rates[years] = value + ter
    return rates


def measures(row: dict[str, str], rf: dict[int, float]) -> dict[str, tuple[float, float]]:
    """Measure name -> (value, weight) for every measure the fund has."""
    out = {}
    for column, years in RETURN_PERIODS:
        ret = annualized(row, column, years)
        if ret is None:
            continue
        excess = ret - rf[years]
        weight = HORIZON_WEIGHTS[years]
        vol = parse_float(row.get(f"{years}Y_vol_%"))
        if vol:
            out[f"sharpe{years}"] = (excess / vol, weight * SHARPE_SHARE)
        mdd = parse_float(row.get(f"{years}Y_mdd_%"))
        if mdd is not None:
            out[f"calmar{years}"] = (excess / max(abs(mdd), MIN_DRAWDOWN),
                                     weight * (1 - SHARPE_SHARE))
    years_ret = [parse_float(row.get(f"Y{i}_ret_%")) for i in range(1, 5)]
    years_ret = [r for r in years_ret if r is not None]
    if len(years_ret) >= MIN_CALENDAR_YEARS:
        out["worst_year"] = (min(years_ret), WORST_YEAR_WEIGHT)
    return out


def percentiles(values: list[float | None]) -> list[float | None]:
    """Mid-rank percentile (0-1) of each value among the non-missing ones."""
    available = sorted(v for v in values if v is not None)
    n = len(available)
    result = []
    for value in values:
        if value is None:
            result.append(None)
        else:
            position = (bisect_left(available, value) + bisect_right(available, value)) / 2
            result.append(position / n)
    return result


def score_rows(rows: list[dict[str, str]], all_rows: list[dict[str, str]],
               as_of: date) -> list[float | None]:
    rf = risk_free_rates(all_rows)
    cats = [category(row["name"]) for row in rows]
    fund_measures = [measures(row, rf) for row in rows]
    names = sorted({m for fm in fund_measures for m in fm} | {"ter"})

    # Percentile of every measure within the fund's category.
    pct: list[dict[str, float]] = [{} for _ in rows]
    for cat in set(cats):
        idx = [i for i, c in enumerate(cats) if c == cat]
        for name in names:
            if name == "ter":
                values = [parse_float(rows[i].get("ter_%")) for i in idx]
            else:
                values = [fund_measures[i].get(name, (None,))[0] for i in idx]
            for i, p in zip(idx, percentiles(values)):
                if p is not None:
                    pct[i][name] = p

    scores: list[float | None] = []
    for i, row in enumerate(rows):
        fm = fund_measures[i]
        total_weight = sum(w for _, w in fm.values())
        if not total_weight:
            scores.append(None)
            continue
        raw = sum(pct[i][name] * w for name, (_, w) in fm.items()) / total_weight
        years = age_years(row, as_of) or 0.0
        shrink = years / (years + SHRINK_YEARS)
        score = 0.5 + (raw - 0.5) * shrink
        score -= TER_PENALTY * pct[i].get("ter", 0.5)
        size = parse_float(row.get("size_m"))
        if size is not None and size < SMALL_FUND_SIZE_M:
            score -= SMALL_FUND_PENALTY
        scores.append(score)
    return scores


def rank(rows: list[dict[str, str]], all_rows: list[dict[str, str]],
         as_of: date) -> list[dict[str, str]]:
    """Return rows sorted best first, with `category` and `score` filled in."""
    scores = score_rows(rows, all_rows, as_of)
    for row, score in zip(rows, scores):
        row["category"] = category(row["name"])
        row["score"] = "" if score is None else f"{score:.4f}"

    def key(i: int) -> tuple[bool, bool, float]:
        return (rows[i]["category"] == CASH, scores[i] is None, -(scores[i] or 0.0))

    return [rows[i] for i in sorted(range(len(rows)), key=key)]


def parse_args() -> argparse.Namespace:
    script_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "-i", "--input",
        type=Path,
        default=script_dir / "justetf-funds.csv",
        help="input CSV (default: %(default)s)",
    )
    parser.add_argument(
        "-o", "--output",
        type=Path,
        default=script_dir / "justetf-funds-filtered.csv",
        help="output CSV (default: %(default)s)",
    )
    parser.add_argument(
        "-m", "--min-return",
        type=float,
        default=None,
        help="minimum annualized 1Y/3Y/5Y return in percent (default: no return filtering)",
    )
    parser.add_argument(
        "--min-years",
        type=float,
        default=1.0,
        help="drop funds younger than this many years (default: %(default)s)",
    )
    parser.add_argument(
        "--include-leveraged",
        action="store_true",
        help=f"keep '{LEVERAGED_STRATEGY}' products (default: drop them)",
    )
    parser.add_argument(
        "-c", "--category",
        action="append",
        help="keep only this category (Equity, Bonds, Commodities, Crypto, Multi-asset, Cash); repeatable",
    )
    parser.add_argument(
        "--as-of",
        type=date.fromisoformat,
        default=date.today(),
        help="date for fund ages, YYYY-MM-DD (default: today)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    with args.input.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames or []) + ["category", "score"]
        rows = list(reader)

    kept = rows
    if not args.include_leveraged:
        kept = [r for r in kept if LEVERAGED_STRATEGY not in (r.get("strategy") or "")]
    if args.min_years > 0:
        kept = [r for r in kept if (age_years(r, args.as_of) or 0.0) >= args.min_years]
    if args.min_return is not None:
        kept = [r for r in kept if passes_filter(r, args.min_return)]
    if args.category:
        wanted = {c.lower() for c in args.category}
        kept = [r for r in kept if category(r["name"]).lower() in wanted]
    kept = rank(kept, rows, args.as_of)

    with args.output.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(kept)

    print(f"Input rows: {len(rows)}")
    print(f"Leveraged/inverse: {'kept' if args.include_leveraged else 'dropped'}")
    print(f"Min age: {args.min_years} years (as of {args.as_of})")
    if args.min_return is None:
        print("Min annualized return: none (no return filtering)")
    else:
        print(f"Min annualized return: {args.min_return}%")
    if args.category:
        print(f"Categories: {', '.join(args.category)}")
    print(f"Saved rows: {len(kept)}")
    print(f"Output file: {args.output.resolve()}")


if __name__ == "__main__":
    main()
