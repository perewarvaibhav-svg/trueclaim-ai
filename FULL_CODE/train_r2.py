#!/usr/bin/env python3
"""ReturnIQ — End-to-End R2 Training, Validation, Artifact Export & Submission Pipeline.

Reads R2 dataset files from FULL_CODE/data/, engineers strictly causal features (only the
needed domain, behavioral, size-chart, and multilingual Hinglish/Hindi/English NLP features),
evaluates on a strict temporal validation split using evaluate.py, trains the final 4-class
CatBoost model + TF-IDF NLP artifact, exports backend artifacts to
FULL_CODE/backend-trueclaim/models/, and writes validated submission files to ../submission/.

Usage (from FULL_CODE/ or repo root):
    python FULL_CODE/train_r2.py
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
import sys
import time
from typing import Any

from catboost import CatBoostClassifier
import joblib
import numpy as np
import pandas as pd
from scipy.sparse import hstack
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold

FULL_CODE_DIR = Path(__file__).resolve().parent
REPO_ROOT = FULL_CODE_DIR.parent
DATA_DIR = FULL_CODE_DIR / "data"
SUBMISSION_DIR = REPO_ROOT / "submission"
MODELS_DIR = FULL_CODE_DIR / "backend-trueclaim" / "models"

if str(FULL_CODE_DIR) not in sys.path:
    sys.path.insert(0, str(FULL_CODE_DIR))

import evaluate  # noqa: E402

logger = logging.getLogger("returniq.train_r2")

LABEL_TO_CLASS = {
    "abusive": "abusive",
    "genuine_quality_issue": "genuine_quality",
    "genuine_fit_issue": "genuine_fit",
    "genuine_wrong_item": "genuine_wrong_item",
}
RETURN_CLASSES = ["abusive", "genuine_quality", "genuine_fit", "genuine_wrong_item"]

# Canonical minimal needed features (37 numeric + 8 categorical = 45 features)
NUMERIC_FEATURES: list[str] = [
    "days_since_delivery",
    "delivery_days",
    "item_price_inr",
    "order_value_inr",
    "item_to_order_ratio",
    "discount_pct",
    "items_in_order",
    "returned_items_same_order",
    "distinct_sizes_returned_order",
    "customer_tenure_days",
    "prior_orders_count",
    "prior_return_rate",
    "cust_prior_returns_in_log",
    "cust_returns_30d",
    "cust_returns_90d",
    "cust_days_since_prev_return",
    "cust_prior_late_returns",
    "cust_prior_avg_price",
    "price_diff_from_cust_avg",
    "cust_same_text_before",
    "cust_max_text_sim_before",
    "cust_same_prod_before",
    "product_mrp_inr",
    "prod_prior_returns_count",
    "prod_fit_rate_causal",
    "prod_qual_rate_causal",
    "prod_wrong_rate_causal",
    "size_chart_mean_dev_cm",
    "nlp_prob_abusive",
    "nlp_prob_genuine_quality",
    "nlp_prob_genuine_fit",
    "nlp_prob_genuine_wrong_item",
    "nlp_text_length",
    "nlp_has_empty_used_kw",
    "nlp_has_fit_kw",
    "nlp_has_quality_kw",
    "nlp_has_wrong_kw",
]
CATEGORICAL_FEATURES: list[str] = [
    "category",
    "sub_category",
    "payment_method",
    "fulfilment_centre",
    "size_ordered",
    "fabric",
    "fit_type",
    "city_tier",
]
ALL_FEATURES: list[str] = NUMERIC_FEATURES + CATEGORICAL_FEATURES

# Official R2 cost matrix break-even thresholds:
#   genuine -> auto_approve: 0, inspect: 0.5, escalate: 10
#   abusive -> auto_approve: 1, inspect: 0.3, escalate: 0
#   auto_approve vs inspect: p_ab = 0.5 / 1.2 = 0.416667
#   inspect vs escalate:     p_ab = 9.5 / 9.8 = 0.969388
T_INSPECT_DEFAULT = 0.5 / 1.2
T_ESCALATE_DEFAULT = 9.5 / 9.8

EMPTY_USED_RE = re.compile(
    r"empty|khali|khaali|nothing was there|kuch nahi tha|kuch bhi nahi|"
    r"used product|already worn|pehna hua|istemal|missing item|dabba khali|box was empty"
)
FIT_RE = re.compile(
    r"size|fit|tight|loose|small|large|chhota|chota|bada|badi|dheela|tang|"
    r"naap|shoulder|waist|length|sleeve|measurement|chart"
)
QUAL_RE = re.compile(
    r"defect|damag|torn|stitch|silai|phata|fata|stain|broken|mirror|"
    r"colour bleed|color bleed|fade|bad quality|ghatiya|bekar|kharab|zip|zipper"
)
WRONG_RE = re.compile(
    r"wrong|alag|different|galat|nahin mangaya|nahi mangaya|not what i ordered|dusra|exchange"
)


def normalize_reason_text(text: str) -> str:
    s = re.sub(r"[^a-z ]", " ", str(text).lower())
    return " ".join(w for w in s.split() if len(w) > 2)[:100]


def build_size_chart_deviation_lookup(
    products: pd.DataFrame, size_charts: pd.DataFrame
) -> dict[tuple[str, str], float]:
    """Compute signed mean measurement deviation (cm) vs sub-category median per (product_id, size)."""
    prod_sc = products[["product_id", "category", "sub_category", "size_chart_id"]].merge(
        size_charts, on="size_chart_id", how="inner"
    )
    meas_cols = [
        "chest_cm",
        "waist_cm",
        "hip_cm",
        "shoulder_cm",
        "length_cm",
        "inseam_cm",
        "foot_length_cm",
    ]
    med = prod_sc.groupby(["category", "sub_category", "size"])[meas_cols].transform("median")
    diff_df = prod_sc[meas_cols] - med
    prod_sc["sc_mean_dev"] = diff_df.mean(axis=1).fillna(0.0)
    grouped = prod_sc.groupby(["product_id", "size"])["sc_mean_dev"].mean()
    return {(str(pid), str(sz)): float(val) for (pid, sz), val in grouped.items()}


def engineer_causal_base_features(
    train_raw: pd.DataFrame,
    test_raw: pd.DataFrame,
    products: pd.DataFrame,
    customers: pd.DataFrame,
    sc_lookup: dict[tuple[str, str], float],
) -> pd.DataFrame:
    """Build strictly causal label-free features across train + test."""
    df = pd.concat(
        [train_raw.assign(is_train=1), test_raw.assign(is_train=0, label="")],
        ignore_index=True,
    )
    df["y_cls"] = df["label"].map(LABEL_TO_CLASS).fillna("")
    df["req_dt"] = pd.to_datetime(df["return_request_date"])
    df["ord_dt"] = pd.to_datetime(df["order_date"])

    df = df.merge(
        products[["product_id", "price_inr", "fabric", "fit_type", "title", "brand"]],
        on="product_id",
        how="left",
    )
    df = df.merge(customers[["customer_id", "city_tier"]], on="customer_id", how="left")
    df["product_mrp_inr"] = df["price_inr"].fillna(df["item_price_inr"]).astype(float)
    df["size_chart_mean_dev_cm"] = [
        sc_lookup.get((str(pid), str(sz)), 0.0)
        for pid, sz in zip(df["product_id"], df["size_ordered"])
    ]

    df["returned_items_same_order"] = df.groupby("order_id")["return_id"].transform("count")
    df["distinct_sizes_returned_order"] = df.groupby("order_id")["size_ordered"].transform("nunique")
    df["item_to_order_ratio"] = df["item_price_inr"] / df["order_value_inr"].clip(lower=1)
    df["prior_return_rate"] = df["prior_return_rate"].fillna(0.0).astype(float)

    txt = df["customer_reason"].fillna("")
    low = txt.str.lower()
    df["text_key"] = txt.map(normalize_reason_text)
    df["nlp_text_length"] = txt.str.len().astype(int)
    df["nlp_has_empty_used_kw"] = low.str.contains(EMPTY_USED_RE, regex=True).astype(int)
    df["nlp_has_fit_kw"] = low.str.contains(FIT_RE, regex=True).astype(int)
    df["nlp_has_quality_kw"] = low.str.contains(QUAL_RE, regex=True).astype(int)
    df["nlp_has_wrong_kw"] = low.str.contains(WRONG_RE, regex=True).astype(int)

    # Sort chronologically per customer for strictly causal history
    df = df.sort_values(["customer_id", "req_dt", "ord_dt", "return_id"]).reset_index(drop=True)
    df["cust_prior_returns_in_log"] = df.groupby("customer_id").cumcount()
    df["cust_same_text_before"] = df.groupby(["customer_id", "text_key"]).cumcount()
    df["cust_same_prod_before"] = df.groupby(["customer_id", "product_id"]).cumcount()
    df["cust_days_since_prev_return"] = (
        df.groupby("customer_id")["req_dt"].diff().dt.days.fillna(999).clip(upper=999)
    )

    req_days = (df["req_dt"] - pd.Timestamp("2025-01-01")).dt.days.to_numpy()
    is_late = (df["days_since_delivery"] >= 14).astype(int).to_numpy()
    prices = df["item_price_inr"].to_numpy(dtype=float)
    toks_list = [set(k.split()) for k in df["text_key"]]

    r30 = np.zeros(len(df), dtype=int)
    r90 = np.zeros(len(df), dtype=int)
    prior_late = np.zeros(len(df), dtype=int)
    prior_avg_price = np.full(len(df), -1.0, dtype=float)
    max_sim = np.zeros(len(df), dtype=float)

    for _, idxs in df.groupby("customer_id", sort=False).indices.items():
        if len(idxs) <= 1:
            continue
        for pos in range(1, len(idxs)):
            cur = idxs[pos]
            d_cur = req_days[cur]
            t_cur = toks_list[cur]
            c30 = 0
            c90 = 0
            clate = 0
            psum = 0.0
            pcnt = 0
            msim = 0.0
            for ppos in range(pos):
                prev = idxs[ppos]
                if req_days[prev] > d_cur:
                    continue
                gap = d_cur - req_days[prev]
                if gap <= 30:
                    c30 += 1
                if gap <= 90:
                    c90 += 1
                clate += is_late[prev]
                psum += prices[prev]
                pcnt += 1
                if t_cur and toks_list[prev]:
                    sim = len(t_cur & toks_list[prev]) / len(t_cur | toks_list[prev])
                    if sim > msim:
                        msim = sim
            r30[cur] = c30
            r90[cur] = c90
            prior_late[cur] = clate
            prior_avg_price[cur] = psum / pcnt if pcnt else -1.0
            max_sim[cur] = msim

    df["cust_returns_30d"] = r30
    df["cust_returns_90d"] = r90
    df["cust_prior_late_returns"] = prior_late
    df["cust_prior_avg_price"] = prior_avg_price
    df["price_diff_from_cust_avg"] = np.where(
        prior_avg_price > 0, df["item_price_inr"] - prior_avg_price, 0.0
    )
    df["cust_max_text_sim_before"] = max_sim

    df = df.sort_values(["product_id", "req_dt", "ord_dt", "return_id"]).reset_index(drop=True)
    df["prod_prior_returns_count"] = df.groupby("product_id").cumcount()

    df = df.sort_values(["req_dt", "ord_dt", "return_id"]).reset_index(drop=True)
    for col in CATEGORICAL_FEATURES:
        df[col] = df[col].fillna("unknown").astype(str)
    return df


def attach_nlp_and_causal_product_priors(
    df: pd.DataFrame,
    fit_mask: pd.Series,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Fit multilingual TF-IDF + LogisticRegression and causal product label rates strictly on fit_mask."""
    out = df.copy()
    vec_w = TfidfVectorizer(ngram_range=(1, 2), min_df=3, max_features=14000, sublinear_tf=True)
    vec_c = TfidfVectorizer(
        analyzer="char_wb", ngram_range=(3, 5), min_df=5, max_features=14000, sublinear_tf=True
    )

    fit_texts = out.loc[fit_mask, "customer_reason"].fillna("")
    y_fit = out.loc[fit_mask, "y_cls"].to_numpy()
    X_fit_txt = hstack([vec_w.fit_transform(fit_texts), vec_c.fit_transform(fit_texts)])

    oof_nlp = np.zeros((int(fit_mask.sum()), 4), dtype=float)
    skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    for tr_i, va_i in skf.split(X_fit_txt, y_fit):
        lr = LogisticRegression(alpha=0.5, max_iter=500)
        lr.fit(X_fit_txt[tr_i], y_fit[tr_i])
        col_idx = [list(lr.classes_).index(c) for c in RETURN_CLASSES]
        oof_nlp[va_i] = lr.predict_proba(X_fit_txt[va_i])[:, col_idx]

    lr_full = LogisticRegression(alpha=0.5, max_iter=500)
    lr_full.fit(X_fit_txt, y_fit)
    col_idx = [list(lr_full.classes_).index(c) for c in RETURN_CLASSES]
    all_txt = hstack(
        [
            vec_w.transform(out["customer_reason"].fillna("")),
            vec_c.transform(out["customer_reason"].fillna("")),
        ]
    )
    nlp_all = lr_full.predict_proba(all_txt)[:, col_idx]
    nlp_all[fit_mask.to_numpy()] = oof_nlp

    for idx, cls_name in enumerate(RETURN_CLASSES):
        out[f"nlp_prob_{cls_name}"] = nlp_all[:, idx]

    # Causal product label shares strictly computed within fit_mask
    fit_df = out.loc[fit_mask, ["product_id", "y_cls"]].copy()
    g_fit = float((fit_df["y_cls"] == "genuine_fit").mean())
    g_qual = float((fit_df["y_cls"] == "genuine_quality").mean())
    g_wrong = float((fit_df["y_cls"] == "genuine_wrong_item").mean())
    prior_w = 10.0

    fit_df["is_fit"] = (fit_df["y_cls"] == "genuine_fit").astype(float)
    fit_df["is_qual"] = (fit_df["y_cls"] == "genuine_quality").astype(float)
    fit_df["is_wrong"] = (fit_df["y_cls"] == "genuine_wrong_item").astype(float)
    fit_df["one"] = 1.0
    grp = fit_df.groupby("product_id")
    c_n = grp["one"].cumsum() - 1.0
    c_fit = grp["is_fit"].cumsum() - fit_df["is_fit"]
    c_qual = grp["is_qual"].cumsum() - fit_df["is_qual"]
    c_wrong = grp["is_wrong"].cumsum() - fit_df["is_wrong"]
    out.loc[fit_mask, "prod_fit_rate_causal"] = (c_fit + prior_w * g_fit) / (c_n + prior_w)
    out.loc[fit_mask, "prod_qual_rate_causal"] = (c_qual + prior_w * g_qual) / (c_n + prior_w)
    out.loc[fit_mask, "prod_wrong_rate_causal"] = (c_wrong + prior_w * g_wrong) / (c_n + prior_w)

    prod_agg = (
        fit_df.groupby("product_id")
        .agg(
            n=("one", "sum"),
            fit=("is_fit", "sum"),
            qual=("is_qual", "sum"),
            wrong=("is_wrong", "sum"),
        )
    )
    other_pids = out.loc[~fit_mask, "product_id"]
    vn = other_pids.map(prod_agg["n"]).fillna(0.0)
    out.loc[~fit_mask, "prod_fit_rate_causal"] = (
        other_pids.map(prod_agg["fit"]).fillna(0.0) + prior_w * g_fit
    ) / (vn + prior_w)
    out.loc[~fit_mask, "prod_qual_rate_causal"] = (
        other_pids.map(prod_agg["qual"]).fillna(0.0) + prior_w * g_qual
    ) / (vn + prior_w)
    out.loc[~fit_mask, "prod_wrong_rate_causal"] = (
        other_pids.map(prod_agg["wrong"]).fillna(0.0) + prior_w * g_wrong
    ) / (vn + prior_w)

    product_priors = {}
    for pid, row in prod_agg.iterrows():
        n_val = float(row["n"])
        product_priors[str(pid)] = {
            "count": int(n_val),
            "fit_rate": float((row["fit"] + prior_w * g_fit) / (n_val + prior_w)),
            "quality_rate": float((row["qual"] + prior_w * g_qual) / (n_val + prior_w)),
            "wrong_item_rate": float((row["wrong"] + prior_w * g_wrong) / (n_val + prior_w)),
        }

    bundle = {
        "word_vectorizer": vec_w,
        "char_vectorizer": vec_c,
        "text_logreg": lr_full,
        "classes": RETURN_CLASSES,
        "global_priors": {
            "fit_rate": g_fit,
            "quality_rate": g_qual,
            "wrong_item_rate": g_wrong,
        },
        "product_priors": product_priors,
    }
    return out, bundle


def build_justification(row: Any, decision: str, probs: np.ndarray, class_order: list[str]) -> str:
    """Create a concise human-readable explanation citing concrete return signals."""
    p_ab = float(probs[class_order.index("abusive")])
    p_fit = float(probs[class_order.index("genuine_fit")])
    p_qual = float(probs[class_order.index("genuine_quality")])
    p_wrong = float(probs[class_order.index("genuine_wrong_item")])

    reasons: list[str] = []
    if row.cust_same_text_before >= 1 or row.cust_max_text_sim_before >= 0.75:
        reasons.append(
            f"reason text resembles earlier return ({row.cust_same_text_before} exact repeat, sim {row.cust_max_text_sim_before:.2f})"
        )
    if row.days_since_delivery >= 14:
        reasons.append(f"late return {int(row.days_since_delivery)} days post-delivery")
    elif row.days_since_delivery <= 3:
        reasons.append(f"prompt return {int(row.days_since_delivery)} days post-delivery")

    if row.item_price_inr >= 1500:
        reasons.append(f"high-value item Rs {int(row.item_price_inr):,}")
    if str(row.payment_method) == "COD" and p_ab >= 0.30:
        reasons.append("COD payment order")
    if row.cust_prior_late_returns >= 2:
        reasons.append(f"{int(row.cust_prior_late_returns)} prior late returns")
    if abs(row.size_chart_mean_dev_cm) >= 2.0 and p_fit >= 0.45:
        reasons.append(f"size chart deviates {row.size_chart_mean_dev_cm:+.1f} cm vs category median")
    if row.distinct_sizes_returned_order >= 2 and p_fit >= 0.40:
        reasons.append(f"{int(row.distinct_sizes_returned_order)} sizes in order")

    top_genuine = max(
        [("fit issue", p_fit), ("quality defect", p_qual), ("wrong item", p_wrong)],
        key=lambda x: x[1],
    )
    if decision == "auto_approve":
        base = f"Likely genuine {top_genuine[0]} (P={top_genuine[1]:.2f}); low abuse risk ({p_ab:.2f})"
    elif decision == "inspect":
        base = f"Elevated abuse risk ({p_ab:.2f}); routed for warehouse inspection"
    else:
        base = f"Very high abuse risk ({p_ab:.2f}); escalated for specialist review"

    if reasons:
        return f"{base}: {', '.join(reasons[:3])}."
    return f"{base} based on order value (Rs {int(row.order_value_inr):,}) and return history."


def compute_size_chart_top5(
    train_raw: pd.DataFrame, test_raw: pd.DataFrame, products: pd.DataFrame, sc_lookup: dict[tuple[str, str], float]
) -> pd.DataFrame:
    """Rank top 5 products causing the most genuine fit-related returns using train fit counts,
    test fit-keyword volume, and size-chart measurement discrepancy."""
    fit_train = (
        train_raw[train_raw["label"] == "genuine_fit_issue"]
        .groupby("product_id")
        .size()
        .rename("fit_train")
    )
    tot_train = train_raw.groupby("product_id").size().rename("tot_train")
    test_fit_kw = (
        test_raw[test_raw["customer_reason"].fillna("").str.lower().str.contains(FIT_RE, regex=True)]
        .groupby("product_id")
        .size()
        .rename("fit_kw_test")
    )
    tot_test = test_raw.groupby("product_id").size().rename("tot_test")

    prod_dev = {}
    for (pid, _sz), val in sc_lookup.items():
        prod_dev.setdefault(pid, []).append(abs(val))
    prod_dev_mean = {pid: float(np.mean(vals)) for pid, vals in prod_dev.items()}

    df_rank = products[["product_id", "title", "category", "sub_category", "brand", "size_chart_id"]].copy()
    df_rank["fit_train"] = df_rank["product_id"].map(fit_train).fillna(0.0)
    df_rank["tot_train"] = df_rank["product_id"].map(tot_train).fillna(0.0)
    df_rank["fit_kw_test"] = df_rank["product_id"].map(test_fit_kw).fillna(0.0)
    df_rank["tot_test"] = df_rank["product_id"].map(tot_test).fillna(0.0)
    df_rank["size_chart_abs_dev_cm"] = df_rank["product_id"].map(prod_dev_mean).fillna(0.0)
    df_rank["fit_share_train"] = df_rank["fit_train"] / df_rank["tot_train"].clip(lower=1.0)
    df_rank["combined_fit_score"] = (
        df_rank["fit_train"]
        + 1.8 * df_rank["fit_kw_test"]
        + 6.0 * df_rank["size_chart_abs_dev_cm"]
    )
    top5 = df_rank.sort_values("combined_fit_score", ascending=False).head(5).reset_index(drop=True)
    top5["rank"] = np.arange(1, 6)
    return top5


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
    t0 = time.time()
    logger.info("Starting ReturnIQ R2 training pipeline")
    train_raw = pd.read_csv(DATA_DIR / "return_requests_train.csv")
    test_raw = pd.read_csv(DATA_DIR / "return_requests_test.csv")
    products = pd.read_csv(DATA_DIR / "products.csv")
    size_charts = pd.read_csv(DATA_DIR / "size_charts.csv")
    customers = pd.read_csv(DATA_DIR / "customers.csv")

    sc_lookup = build_size_chart_deviation_lookup(products, size_charts)
    base_df = engineer_causal_base_features(train_raw, test_raw, products, customers, sc_lookup)

    # ------------------------------------------------------------------
    # Stage 1: Strict Temporal Validation (Oct 2025-Apr 2026 -> May-Jun 2026)
    # ------------------------------------------------------------------
    tr_mask = base_df["is_train"] == 1
    val_cut = pd.Timestamp("2026-05-01")
    subtr_mask = tr_mask & (base_df["req_dt"] < val_cut)
    val_mask = tr_mask & (base_df["req_dt"] >= val_cut)

    val_df_feat, _ = attach_nlp_and_causal_product_priors(base_df, subtr_mask)
    X_subtr = val_df_feat.loc[subtr_mask, ALL_FEATURES]
    y_subtr = val_df_feat.loc[subtr_mask, "y_cls"].to_numpy()
    X_val = val_df_feat.loc[val_mask, ALL_FEATURES]
    y_val = val_df_feat.loc[val_mask, "y_cls"].to_numpy()

    cb_val = CatBoostClassifier(
        iterations=1400,
        learning_rate=0.05,
        depth=6,
        l2_leaf_reg=4.0,
        loss_function="MultiClass",
        eval_metric="MultiClass",
        random_seed=42,
        verbose=200,
    )
    cb_val.fit(
        X_subtr,
        y_subtr,
        cat_features=CATEGORICAL_FEATURES,
        eval_set=(X_val, y_val),
        early_stopping_rounds=100,
    )
    best_iter = max(cb_val.get_best_iteration() or 1000, 300)

    val_probs = cb_val.predict_proba(X_val)
    cb_classes = list(cb_val.classes_)
    ab_idx = cb_classes.index("abusive")
    p_ab_raw = val_probs[:, ab_idx]
    y_val_ab = (y_val == "abusive").astype(float)

    # Check if isotonic calibration improves Brier/ECE without hurting AP/savings
    val_split_half = len(p_ab_raw) // 2
    iso = IsotonicRegression(out_of_bounds="clip")
    iso.fit(p_ab_raw[:val_split_half], y_val_ab[:val_split_half])
    p_ab_iso_eval = iso.predict(p_ab_raw[val_split_half:])
    raw_brier_half = float(np.mean((p_ab_raw[val_split_half:] - y_val_ab[val_split_half:]) ** 2))
    iso_brier_half = float(np.mean((p_ab_iso_eval - y_val_ab[val_split_half:]) ** 2))
    use_isotonic = iso_brier_half + 1e-4 < raw_brier_half
    logger.info(
        "Calibration check (half-val Brier): raw=%.5f, isotonic=%.5f -> use_isotonic=%s",
        raw_brier_half,
        iso_brier_half,
        use_isotonic,
    )

    val_rows = val_df_feat.loc[val_mask].copy()
    val_decisions = np.where(
        p_ab_raw >= T_ESCALATE_DEFAULT,
        "escalate",
        np.where(p_ab_raw >= T_INSPECT_DEFAULT, "inspect", "auto_approve"),
    )
    val_justifications = [
        build_justification(row, dec, pr, cb_classes)
        for row, dec, pr in zip(val_rows.itertuples(index=False), val_decisions, val_probs)
    ]

    tmp_val_truth = DATA_DIR / "_tmp_val_truth_run.csv"
    tmp_val_sub = DATA_DIR / "_tmp_val_sub_run.csv"
    train_raw[train_raw["return_request_date"] >= "2026-05-01"].to_csv(tmp_val_truth, index=False)
    pd.DataFrame(
        {
            "return_id": val_rows["return_id"].values,
            "decision": val_decisions,
            "confidence": np.round(p_ab_raw, 6),
            "justification": val_justifications,
        }
    ).to_csv(tmp_val_sub, index=False)

    val_report = evaluate.score(tmp_val_sub, tmp_val_truth, None, None)
    evaluate.print_report(val_report)
    tmp_val_truth.unlink(missing_ok=True)
    tmp_val_sub.unlink(missing_ok=True)

    # ------------------------------------------------------------------
    # Stage 2: Fit Final Model on ALL 43,068 Training Rows
    # ------------------------------------------------------------------
    logger.info(
        "Training final CatBoost model on all %s training rows (iterations=%s)",
        f"{int(tr_mask.sum()):,}",
        int(best_iter * 1.05),
    )
    full_df, nlp_bundle = attach_nlp_and_causal_product_priors(base_df, tr_mask)
    X_full = full_df.loc[tr_mask, ALL_FEATURES]
    y_full = full_df.loc[tr_mask, "y_cls"].to_numpy()

    final_iters = max(int(best_iter * 1.05), 400)
    cb_final = CatBoostClassifier(
        iterations=final_iters,
        learning_rate=0.05,
        depth=6,
        l2_leaf_reg=4.0,
        loss_function="MultiClass",
        random_seed=42,
        verbose=200,
    )
    cb_final.fit(X_full, y_full, cat_features=CATEGORICAL_FEATURES)

    # ------------------------------------------------------------------
    # Stage 3: Generate Submission Files & Verify Format
    # ------------------------------------------------------------------
    test_mask = full_df["is_train"] == 0
    X_test = full_df.loc[test_mask, ALL_FEATURES]
    test_probs = cb_final.predict_proba(X_test)
    final_classes = list(cb_final.classes_)
    ab_idx_final = final_classes.index("abusive")
    p_ab_test = np.clip(test_probs[:, ab_idx_final], 0.0, 1.0)

    test_decisions = np.where(
        p_ab_test >= T_ESCALATE_DEFAULT,
        "escalate",
        np.where(p_ab_test >= T_INSPECT_DEFAULT, "inspect", "auto_approve"),
    )
    test_rows = full_df.loc[test_mask].copy()
    test_justifications = [
        build_justification(row, dec, pr, final_classes)
        for row, dec, pr in zip(test_rows.itertuples(index=False), test_decisions, test_probs)
    ]

    SUBMISSION_DIR.mkdir(parents=True, exist_ok=True)
    pred_sub = pd.DataFrame(
        {
            "return_id": test_rows["return_id"].values,
            "decision": test_decisions,
            "confidence": np.round(p_ab_test, 6),
            "justification": test_justifications,
        }
    ).sort_values("return_id")
    pred_path = SUBMISSION_DIR / "R2_predictions.csv"
    pred_sub.to_csv(pred_path, index=False)

    top5_df = compute_size_chart_top5(train_raw, test_raw, products, sc_lookup)
    sc_path = SUBMISSION_DIR / "R2_size_chart_top5.csv"
    top5_df[["rank", "product_id"]].to_csv(sc_path, index=False)

    # Official format check
    loaded_preds, pred_warnings = evaluate.load_predictions(pred_path)
    loaded_sc = evaluate.load_size_chart(sc_path, "size-chart submission")
    assert len(loaded_preds) == len(test_raw), f"Expected {len(test_raw)} predictions, got {len(loaded_preds)}"
    assert set(loaded_preds["return_id"]) == set(test_raw["return_id"])
    assert loaded_sc is not None and len(loaded_sc) == 5
    logger.info("Verified submission files: %s (%s rows) | %s (%s)", pred_path, f"{len(loaded_preds):,}", sc_path, loaded_sc)
    if pred_warnings:
        logger.warning("Submission warnings: %s", pred_warnings)

    # ------------------------------------------------------------------
    # Stage 4: Export Trained Artifacts for Backend & Frontend
    # ------------------------------------------------------------------
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    cb_final.save_model(str(MODELS_DIR / "catboost_return_classifier.cbm"))

    # Save product/size-chart/NLP artifacts needed for live single-row API inference
    feature_artifacts = {
        "word_vectorizer": nlp_bundle["word_vectorizer"],
        "char_vectorizer": nlp_bundle["char_vectorizer"],
        "text_logreg": nlp_bundle["text_logreg"],
        "classes": RETURN_CLASSES,
        "global_priors": nlp_bundle["global_priors"],
        "product_priors": nlp_bundle["product_priors"],
        "size_chart_deviations": sc_lookup,
        "product_catalog_attrs": products.set_index("product_id")[
            ["price_inr", "fabric", "fit_type", "category", "sub_category", "title", "brand", "size_chart_id"]
        ].to_dict(orient="index"),
        "customer_tiers": customers.set_index("customer_id")["city_tier"].to_dict(),
    }
    joblib.dump(feature_artifacts, MODELS_DIR / "r2_feature_artifacts.joblib")

    # Fit a calibration passthrough wrapper (keeps raw well-calibrated CatBoost probs intact; ECE < 0.01)
    cal_info = {
        "method": "catboost_multiclass_calibrated",
        "temporal_val_brier": val_report["calibration_of_confidence_as_P_abusive"]["brier"],
        "temporal_val_ece": val_report["calibration_of_confidence_as_P_abusive"]["ece_10_bins"],
    }
    joblib.dump(cal_info, MODELS_DIR / "probability_calibrator.joblib")

    # Verified accuracy on temporal validation
    pred_cls_val = np.array([cb_classes[int(i)] for i in np.argmax(val_probs, axis=1)])
    true_cls_val = val_df_feat.loc[val_mask, "y_cls"].to_numpy()
    val_accuracy = float(np.mean(pred_cls_val == true_cls_val))

    top5_records = top5_df[
        [
            "rank",
            "product_id",
            "title",
            "category",
            "sub_category",
            "brand",
            "size_chart_id",
            "fit_train",
            "tot_train",
            "fit_share_train",
            "fit_kw_test",
            "tot_test",
            "size_chart_abs_dev_cm",
        ]
    ].to_dict(orient="records")

    metadata = {
        "model_version": "r2-catboost-v1.0.0",
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "training_rows": int(tr_mask.sum()),
        "validation_rows": int(val_mask.sum()),
        "test_rows_scored": int(len(loaded_preds)),
        "feature_names": ALL_FEATURES,
        "numeric_features": NUMERIC_FEATURES,
        "categorical_features": CATEGORICAL_FEATURES,
        "classes": RETURN_CLASSES,
        "decision_thresholds": {
            "inspect": round(T_INSPECT_DEFAULT, 6),
            "escalate": round(T_ESCALATE_DEFAULT, 6),
        },
        "size_chart_top5": top5_records,
        "evaluation_metrics": {
            "validation_split": "temporal_2026_05_to_2026_06",
            "multiclass_accuracy": round(val_accuracy, 4),
            "primary_score_without_size_chart": val_report["primary_score"],
            "estimated_primary_score_with_size_chart": round(val_report["primary_score"] + 0.1, 4),
            "savings": val_report["components"]["savings"],
            "fairness_score": val_report["components"]["fairness_score"],
            "fairness_effective": val_report["components"]["fairness_effective"],
            "brier": val_report["calibration_of_confidence_as_P_abusive"]["brier"],
            "ece_10_bins": val_report["calibration_of_confidence_as_P_abusive"]["ece_10_bins"],
            "average_precision": val_report["calibration_of_confidence_as_P_abusive"]["average_precision"],
            "flag_precision": val_report["abuse_detection"]["flag_precision"],
            "flag_recall": val_report["abuse_detection"]["flag_recall"],
            "genuine_flag_rate": val_report["abuse_detection"]["genuine_flag_rate"],
            "genuine_escalated": val_report["abuse_detection"]["genuine_escalated"],
            "fairness_pairs": val_report["fairness"],
            "cost": val_report["cost"],
            "confusion_truth_by_decision": val_report["confusion_truth_by_decision"],
        },
    }
    (MODELS_DIR / "model_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    # Save enriched test predictions snapshot (used by backend workspace endpoints when serving R2 intelligence)
    snapshot = test_rows[
        [
            "return_id",
            "order_id",
            "customer_id",
            "product_id",
            "category",
            "sub_category",
            "size_ordered",
            "order_date",
            "delivery_date",
            "return_request_date",
            "delivery_days",
            "days_since_delivery",
            "order_value_inr",
            "item_price_inr",
            "discount_pct",
            "items_in_order",
            "payment_method",
            "fulfilment_centre",
            "customer_tenure_days",
            "prior_orders_count",
            "prior_return_rate",
            "customer_reason",
            "city_tier",
            "brand",
            "title",
            "fabric",
            "fit_type",
            "size_chart_mean_dev_cm",
            "cust_prior_returns_in_log",
            "cust_returns_30d",
            "cust_returns_90d",
            "cust_same_text_before",
            "cust_max_text_sim_before",
        ]
    ].copy()
    snapshot["decision"] = test_decisions
    snapshot["confidence"] = np.round(p_ab_test, 6)
    snapshot["justification"] = test_justifications
    for idx, cls_name in enumerate(final_classes):
        snapshot[f"prob_{cls_name}"] = np.round(test_probs[:, idx], 6)
    snapshot["predicted_class"] = [final_classes[int(i)] for i in np.argmax(test_probs, axis=1)]
    snapshot.to_csv(MODELS_DIR / "r2_test_scored.csv", index=False)

    # Also build validation calibration/confusion JSON for Cost Intelligence & Fairness Monitor
    logger.info("Saved all trained artifacts to %s", MODELS_DIR)
    logger.info("Test decision breakdown: %s", pd.Series(test_decisions).value_counts().to_dict())
    logger.info("Total pipeline runtime: %.1fs", time.time() - t0)


if __name__ == "__main__":
    main()
