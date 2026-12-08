"""Filter and rank JustETF fund data.

Reads the CSV written by fetch_justetf_funds.py, optionally drops funds whose
trailing 1Y, 3Y or 5Y return is below a minimum annualized return, and sorts
the rest by return/risk ratio in descending order.

Filtering (only with --min-return; without it every fund is kept and just
ranked): JustETF's 3Y and 5Y returns are cumulative, so they are annualized
before comparison. A fund is kept only if every available 1Y/3Y/5Y annualized
return is >= the threshold; missing periods (e.g. a fund younger than 5 years)
are skipped. Funds with none of the three returns are dropped.

Sorting: return/risk ratios from different periods are not on the same scale
(1Y ratios run much higher than 5Y ones), so each of 1Y_rr, 3Y_rr and 5Y_rr is
converted to a percentile among the kept funds that have that period. A fund's
score is the weighted sum of its percentiles (RATIO_WEIGHTS); a missing period
counts as MISSING_PERCENTILE. Rows are sorted by score, descending.

Input: justetf-funds.csv (configurable via --input).
Output: justetf-funds-filtered.csv (configurable via --output), same columns.
"""

from __future__ import annotations

import argparse
import csv
from bisect import bisect_left, bisect_right
from pathlib import Path


# (return column, number of years) — 3Y/5Y returns are cumulative.
RETURN_PERIODS = [("1Y_ret_%", 1), ("3Y_ret_%", 3), ("5Y_ret_%", 5)]

# Score weight per return/risk column. Periods overlap (5Y contains the last
# 3Y and 1Y), so the most recent year already counts in all three; these
# weights lean on the long period to offset that. Adjust to taste.
RATIO_WEIGHTS = {"5Y_rr": 0.5, "3Y_rr": 0.3, "1Y_rr": 0.2}

# Percentile (0-1) assumed for a period a fund doesn't have yet. 0.5 is
# neutral; lower values penalize short track records harder.
MISSING_PERCENTILE = 0.5


def parse_float(value: str | None) -> float | None:
    if value is None or value.strip() == "":
        return None
    return float(value)


def annualized_returns(row: dict[str, str]) -> list[float]:
    """Annualized returns (percent) for each available 1Y/3Y/5Y period."""
    returns = []
    for column, years in RETURN_PERIODS:
        cumulative = parse_float(row.get(column))
        if cumulative is None:
            continue
        returns.append(((1 + cumulative / 100) ** (1 / years) - 1) * 100)
    return returns


def passes_filter(row: dict[str, str], min_return: float) -> bool:
    returns = annualized_returns(row)
    return bool(returns) and all(r >= min_return for r in returns)


def rank(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    """Sort rows by weighted per-period percentile score, descending."""
    scores = [0.0] * len(rows)
    for column, weight in RATIO_WEIGHTS.items():
        values = [parse_float(row.get(column)) for row in rows]
        available = sorted(v for v in values if v is not None)
        for i, value in enumerate(values):
            if value is None:
                percentile = MISSING_PERCENTILE
            else:
                # Mid-rank, so ties get the same percentile.
                position = (bisect_left(available, value) + bisect_right(available, value)) / 2
                percentile = position / len(available)
            scores[i] += weight * percentile
    order = sorted(range(len(rows)), key=lambda i: scores[i], reverse=True)
    return [rows[i] for i in order]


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
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    with args.input.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames
        rows = list(reader)

    if args.min_return is None:
        kept = rank(rows)
    else:
        kept = rank([row for row in rows if passes_filter(row, args.min_return)])

    with args.output.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(kept)

    print(f"Input rows: {len(rows)}")
    if args.min_return is None:
        print("Min annualized return: none (no return filtering)")
    else:
        print(f"Min annualized return: {args.min_return}%")
    print(f"Saved rows: {len(kept)}")
    print(f"Output file: {args.output.resolve()}")


if __name__ == "__main__":
    main()
