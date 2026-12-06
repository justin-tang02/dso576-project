"""Apply the existing V3 ranking eligibility rules and weights."""

import argparse
from pathlib import Path

import pandas as pd

from build_v3_periods import V3_DIR


def score(df):
    # Eligible artists: at least 5 listeners in both periods,
    # with no more than 200 October listeners.
    df = df[
        (df["sep_listeners"] >= 5)
        & (df["oct_listeners"].between(5, 200))
    ].copy()

    # Growth: balance percentage growth and absolute listener gains.
    relative_growth = df["audience_growth_pct"].rank(pct=True) * 100
    absolute_growth = df["audience_change"].rank(pct=True) * 100

    df["growth_score"] = (
        0.5 * relative_growth + 0.5 * absolute_growth
    )

    # Retention: adjust for small September audiences.
    prior = df["recurring_listeners"].sum() / df["sep_listeners"].sum()

    df["adjusted_retention"] = (
        df["recurring_listeners"] + 10 * prior
    ) / (df["sep_listeners"] + 10)

    df["retention_score"] = (
        df["adjusted_retention"].rank(pct=True) * 100
    )

    # Listening depth: cap extreme listening activity.
    depth_cap = df["oct_depth"].quantile(0.95)

    df["depth_score"] = (
        df["oct_depth"]
        .clip(upper=depth_cap)
        .rank(pct=True) * 100
    )

    # Audience breadth: reward lower concentration.
    df["breadth_score"] = (
        df["oct_top_listener_share"]
        .rank(pct=True, ascending=False) * 100
    )

    # Final weighted V3 score.
    df["v3_score"] = (
        0.35 * df["growth_score"]
        + 0.30 * df["retention_score"]
        + 0.20 * df["depth_score"]
        + 0.15 * df["breadth_score"]
    ).round(1)

    df = df.sort_values("v3_score", ascending=False)

    return df


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=V3_DIR / "artist_period_metrics.parquet")
    parser.add_argument("--out", type=Path, default=V3_DIR / "artist_scores.parquet")
    args = parser.parse_args()
    scored = score(pd.read_parquet(args.input))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    scored.to_parquet(args.out, index=False)
    print(f"Wrote {len(scored):,} scored artists to {args.out}")


if __name__ == "__main__":
    main()
