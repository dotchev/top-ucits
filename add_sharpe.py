"""Add 1Y/3Y/5Y Sharpe ratios to the JustETF fund data.

For each period: sharpe = (annualized return - risk-free rate) / volatility.
3Y/5Y returns are cumulative in the input, so they are annualized first.

The risk-free rate of each period is the annualized return of a benchmark fund
in the same file plus its TER (returns are net of TER, so this gives the gross
cash rate, as in filter_justetf_funds.py). The default benchmark is the EUR
overnight-rate fund RISK_FREE_ISIN; --risk-free-isin picks another fund and
--risk-free sets a fixed rate instead.

A ratio is left blank when the return, the volatility or the risk-free rate is
missing or the volatility is zero. All funds are kept, in their input order.

Input: justetf-funds.csv (configurable via --input).
Output: justetf-funds-sharpe.csv (configurable via --output) with the input
columns plus `1Y_sharpe`, `3Y_sharpe` and `5Y_sharpe`.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

from filter_justetf_funds import RETURN_PERIODS, RISK_FREE_ISIN, annualized, parse_float


def gross_returns(rows: list[dict[str, str]], isin: str) -> dict[int, float | None]:
    """Annualized return plus TER (percent) of one fund per period, keyed by years."""
    for row in rows:
        if row.get("isin") == isin:
            ter = parse_float(row.get("ter_%")) or 0.0
            returns = {years: annualized(row, column, years) for column, years in RETURN_PERIODS}
            return {years: None if r is None else r + ter for years, r in returns.items()}
    raise SystemExit(f"error: risk-free fund {isin} not found in the input")


def sharpe(row: dict[str, str], column: str, years: int, rf: float | None) -> float | None:
    ret = annualized(row, column, years)
    vol = parse_float(row.get(f"{years}Y_vol_%"))
    if ret is None or rf is None or not vol:
        return None
    return round((ret - rf) / vol, 3)


def parse_args() -> argparse.Namespace:
    script_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "-i", "--input",
        type=Path,
        default=script_dir / "justetf-funds.csv",
        help="input CSV path (default: %(default)s)",
    )
    parser.add_argument(
        "-o", "--output",
        type=Path,
        default=script_dir / "justetf-funds-sharpe.csv",
        help="output CSV path (default: %(default)s)",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--risk-free-isin",
        metavar="ISIN",
        default=RISK_FREE_ISIN,
        help="fund whose return plus TER is the risk-free rate (default: %(default)s)",
    )
    group.add_argument(
        "--risk-free",
        type=float,
        metavar="PERCENT",
        help="fixed risk-free rate, percent per year, instead of a fund's return",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    with args.input.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)

    if args.risk_free is not None:
        source = "fixed"
        rates = {years: args.risk_free for _, years in RETURN_PERIODS}
    else:
        source = args.risk_free_isin
        rates = gross_returns(rows, args.risk_free_isin)

    for column, years in RETURN_PERIODS:
        name = f"{years}Y_sharpe"
        fieldnames.append(name)
        for row in rows:
            row[name] = sharpe(row, column, years, rates[years])

    with args.output.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    shown = ", ".join(f"{y}Y {'n/a' if r is None else f'{r:.2f}%'}" for y, r in rates.items())
    print(f"Risk-free return ({source}): {shown}")
    print(f"Saved rows: {len(rows)}")
    print(f"Output file: {args.output.resolve()}")


if __name__ == "__main__":
    main()
