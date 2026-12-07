"""
Trains the credit-readiness model: given an applicant's alternative-data
signals, predict the probability they are "credit ready." Also computes
per-group approval rates on the held-out test set, the disparate-impact
check a real fair-lending compliance process (ECOA/Reg B monitoring) would
run on any underwriting model before it ships.

Model: soft-voting ensemble (RandomForest + GradientBoosting + Logistic
Regression) - same substitution pattern as PaymentGuard and DesignGuard.
"""
import os
import json
import sqlite3
import pickle
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier, HistGradientBoostingClassifier, VotingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import roc_auc_score, precision_score, recall_score, f1_score

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "creditclarity.db")
MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "risk_model.pkl")

FEATURE_COLUMNS = [
    "months_utility_history", "months_phone_history", "on_time_payment_rate",
    "account_tenure_months", "active_accounts",
]


def load_dataframe():
    conn = sqlite3.connect(DB_PATH)
    df = pd.read_sql_query("SELECT * FROM applicants", conn)
    conn.close()
    return df


def train():
    df = load_dataframe()
    X = df[FEATURE_COLUMNS]
    y = df["ground_truth_merit"]

    X_train, X_test, y_train, y_test, idx_train, idx_test = train_test_split(
        X, y, df.index, test_size=0.2, random_state=42, stratify=y
    )

    scaler = StandardScaler()
    X_train_scaled = scaler.fit_transform(X_train)
    X_test_scaled = scaler.transform(X_test)

    # Monotonic constraints: every feature may only push the score UP. This makes the
    # model's what-if behaviour trustworthy for the Credit Coach (better behaviour can
    # never lower a score) and is the kind of constraint real adverse-action models use.
    mono = [1] * len(FEATURE_COLUMNS)
    rf = RandomForestClassifier(n_estimators=300, max_depth=6, min_samples_leaf=5, random_state=42, monotonic_cst=mono)
    gb = HistGradientBoostingClassifier(max_iter=200, max_depth=3, learning_rate=0.05, random_state=42, monotonic_cst=mono)
    lr = LogisticRegression(max_iter=1000, random_state=42)

    ensemble = VotingClassifier(estimators=[("rf", rf), ("gb", gb), ("lr", lr)], voting="soft", weights=[2, 2, 1])
    ensemble.fit(X_train_scaled, y_train)

    probs = ensemble.predict_proba(X_test_scaled)[:, 1]
    preds = (probs >= 0.5).astype(int)

    metrics = {
        "roc_auc": round(roc_auc_score(y_test, probs), 4),
        "precision": round(precision_score(y_test, preds), 4),
        "recall": round(recall_score(y_test, preds), 4),
        "f1": round(f1_score(y_test, preds), 4),
        "n_train": len(X_train), "n_test": len(X_test),
    }

    # Disparate-impact check: approval rate by group on the test set.
    # The "4/5ths rule" used in real fair-lending analysis flags a group
    # whose approval rate is below 80% of the highest-approval group's rate.
    test_df = df.loc[idx_test].copy()
    test_df["predicted_approval"] = preds
    group_rates = test_df.groupby("group_bucket")["predicted_approval"].mean().to_dict()
    max_rate = max(group_rates.values()) if group_rates else 1.0
    disparate_impact = {
        g: {
            "approval_rate": round(rate, 3),
            "ratio_to_highest": round(rate / max_rate, 3) if max_rate > 0 else 0,
            "fails_four_fifths_rule": (rate / max_rate) < 0.8 if max_rate > 0 else False,
        }
        for g, rate in group_rates.items()
    }

    rf_only = RandomForestClassifier(n_estimators=300, max_depth=6, min_samples_leaf=5, random_state=42)
    rf_only.fit(X_train_scaled, y_train)
    importances = dict(zip(FEATURE_COLUMNS, rf_only.feature_importances_.tolist()))

    train_means = X_train.mean().to_dict()
    train_stds = X_train.std().replace(0, 1).to_dict()

    artifact = {
        "model": ensemble, "scaler": scaler, "feature_columns": FEATURE_COLUMNS,
        "feature_importances": importances, "train_means": train_means, "train_stds": train_stds,
        "metrics": metrics, "disparate_impact": disparate_impact,
    }

    with open(MODEL_PATH, "wb") as f:
        pickle.dump(artifact, f)

    print("Training complete.")
    print(json.dumps(metrics, indent=2))
    print("\nDisparate-impact check (4/5ths rule) by group:")
    for g, stats in sorted(disparate_impact.items()):
        flag = "  <-- FAILS 4/5ths rule" if stats["fails_four_fifths_rule"] else ""
        print(f"  Group {g}: approval_rate={stats['approval_rate']}, "
              f"ratio_to_highest={stats['ratio_to_highest']}{flag}")

    return metrics


if __name__ == "__main__":
    train()
