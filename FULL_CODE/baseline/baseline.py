#!/usr/bin/env python3
"""R2 baseline: two simple, transparent rules. It's NOT a good model, just a valid submission you can have running in minute one.

A return is sent to `inspect` if ANY rule fires, otherwise `auto_approve`. The baseline never escalates
(wrongly blocking a genuine customer costs 10x a missed fraud).

  R1 repeated reason   : this customer already typed (almost) the same reason text at least twice before
  R2 empty / used claim: reason says the box was empty or the item was used, order worth Rs 2,000+, account < 60 days old

Size-chart top 5: NOT solved here. The baseline writes a placeholder (the first five product IDs in products.csv)
so the file is valid. Working out which products really need their size guidance fixed is your job (TODO).

Writes (relative to the package folder, wherever you run it from):
  submission/R2_predictions.csv      predictions for EVERY train and test row (the scorer ignores rows it has no truth for)
  submission/R2_size_chart_top5.csv
"""

import re
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = ROOT / "submission"

EMPTY_USED = r"empty|khali|khaali|nothing was there|kuch nahi tha|kuch bhi nahi|used product|already worn|pehna hua|istemal"


def normalise(text: str) -> str:
    """Lower-case, letters only, drop very short words. Used to spot copy-pasted reasons."""
    s = re.sub(r"[^a-z ]", " ", str(text).lower())
    return " ".join(w for w in s.split() if len(w) > 2)[:60]


def main() -> None:
    train = pd.read_csv(DATA / "return_requests_train.csv")
    test = pd.read_csv(DATA / "return_requests_test.csv")
    df = pd.concat([train.drop(columns=["label"]), test], ignore_index=True)
    df["customer_reason"] = df["customer_reason"].fillna("")

    # R1: how many times has this customer used the same (normalised) text BEFORE this request?
    df["text_key"] = df["customer_reason"].map(normalise)
    df = df.sort_values(["customer_id", "return_request_date", "return_id"])
    df["same_text_before"] = df.groupby(["customer_id", "text_key"]).cumcount()
    r1 = (df["same_text_before"] >= 2) & (df["text_key"].str.len() >= 15)

    claim = df["customer_reason"].str.lower().str.contains(EMPTY_USED, regex=True)
    r2 = claim & (df["order_value_inr"] >= 2000) & (df["customer_tenure_days"] < 60)

    flag = r1 | r2
    just = []
    for a, c, row in zip(r1, r2, df.itertuples(index=False)):
        why = []
        if a:
            why.append(f"reason text matches {int(row.same_text_before)} earlier requests from this customer")
        if c:
            why.append(f"empty/used-item claim on Rs {int(row.order_value_inr):,} order from a {int(row.customer_tenure_days)}-day-old account")
        just.append("; ".join(why) if why else "no risk rule fired")
    sub = pd.DataFrame({
        "return_id": df["return_id"],
        "decision": np.where(flag, "inspect", "auto_approve"),
        "confidence": np.where(flag, 0.55, 0.06),   # crude P(abusive)
        "justification": just,
    }).sort_values("return_id")
    OUT.mkdir(exist_ok=True)
    sub.to_csv(OUT / "R2_predictions.csv", index=False)

    # TODO (your job): replace this placeholder with the 5 products whose size guidance causes the most fit returns
    products = pd.read_csv(DATA / "products.csv")
    placeholder = sorted(products["product_id"])[:5]
    pd.DataFrame({"rank": range(1, 6), "product_id": placeholder}).to_csv(OUT / "R2_size_chart_top5.csv", index=False)
    print(f"wrote {OUT / 'R2_predictions.csv'} ({len(sub):,} rows; {int(flag.sum()):,} sent to inspect)")
    print(f"wrote {OUT / 'R2_size_chart_top5.csv'} (PLACEHOLDER: first five product IDs; TODO: do the size-chart analysis)")


if __name__ == "__main__":
    main()
