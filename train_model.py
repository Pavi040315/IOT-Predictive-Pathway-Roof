"""Train and evaluate the rain prediction model for the Predictive Pathway Roof.

Run:  python train_model.py            (downloads 5 years of Penang weather, ~1 min)
      python train_model.py --csv weather_history.csv   (reuse the saved download)

Outputs: rain_model.joblib, model_report.md, model_curves.png, model_features.png
"""
import argparse
import os

import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (accuracy_score, average_precision_score, confusion_matrix,
                             f1_score, precision_recall_curve, precision_score,
                             recall_score, roc_auc_score, roc_curve)
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from rain_features import FEATURES, build_features, fetch_history

# ---------- What "rain" means ----------
RAIN_MM = 0.5          # at least this much rain...
HORIZON_H = 2          # ...within the next this many hours
TARGET_RECALL = 0.80   # catch at least 80% of rain events (missing rain is worse than a false close)

YEARS = range(2021, 2026)
TRAIN, VAL, TEST = (2021, 2022, 2023), 2024, 2025   # split by time, never at random


def load_weather(csv):
    if csv and os.path.exists(csv):
        print(f"Loading {csv}")
        df = pd.read_csv(csv, parse_dates=["time"], index_col="time")
    else:
        parts = []
        for y in YEARS:
            print(f"Downloading {y} from Open-Meteo...")
            parts.append(fetch_history(f"{y}-01-01", f"{y}-12-31"))
        df = pd.concat(parts)
        df.to_csv("weather_history.csv")
        print("Saved weather_history.csv")
    return df[~df.index.duplicated()].sort_index()


def make_dataset(df):
    X = build_features(df)
    rain = df["precipitation"]
    future = sum(rain.shift(-k) for k in range(1, HORIZON_H + 1))
    data = X.assign(y=(future >= RAIN_MM).astype(float), future=future)
    data.loc[future.isna(), "y"] = np.nan
    return data.dropna()


def candidates():
    return {
        "Logistic regression": make_pipeline(
            StandardScaler(), LogisticRegression(max_iter=2000, class_weight="balanced")),
        "Random forest": RandomForestClassifier(
            n_estimators=300, max_depth=12, min_samples_leaf=5,
            class_weight="balanced_subsample", n_jobs=-1, random_state=42),
        "Gradient boosting": HistGradientBoostingClassifier(
            max_iter=300, learning_rate=0.05, class_weight="balanced", random_state=42),
    }


def scores(y, pred, prob=None):
    out = {
        "Accuracy": accuracy_score(y, pred),
        "Precision": precision_score(y, pred, zero_division=0),
        "Recall": recall_score(y, pred, zero_division=0),
        "F1": f1_score(y, pred, zero_division=0),
    }
    if prob is not None:
        out["ROC-AUC"] = roc_auc_score(y, prob)
        out["PR-AUC"] = average_precision_score(y, prob)
    return out


def threshold_for_recall(y, prob, target):
    """Highest threshold that still reaches the target recall (best precision at that recall)."""
    prec, rec, thr = precision_recall_curve(y, prob)
    ok = np.where(rec[:-1] >= target)[0]
    return float(thr[ok[-1]]) if len(ok) else 0.5


def table(rows):
    cols = []
    for r in rows.values():
        cols += [c for c in r if c not in cols]
    lines = ["| Model | " + " | ".join(cols) + " |", "|---" * (len(cols) + 1) + "|"]
    for name, r in rows.items():
        cells = [f"{r[c]:.3f}" if c in r else "—" for c in cols]
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="weather_history.csv")
    args = ap.parse_args()

    data = make_dataset(load_weather(args.csv))
    year = data.index.year
    tr, va, te = data[year.isin(TRAIN)], data[year == VAL], data[year == TEST]
    print(f"Rows: train {len(tr)}, validation {len(va)}, test {len(te)}")
    print(f"Hours followed by rain: {data.y.mean():.1%} overall")

    # 1) Pick the model and threshold on the validation year
    val_rows, fitted = {}, {}
    for name, model in candidates().items():
        model.fit(tr[FEATURES], tr.y)
        p = model.predict_proba(va[FEATURES])[:, 1]
        val_rows[name] = {"ROC-AUC": roc_auc_score(va.y, p), "PR-AUC": average_precision_score(va.y, p)}
        fitted[name] = p
        print(f"  validation {name}: PR-AUC {val_rows[name]['PR-AUC']:.3f}")
    best = max(val_rows, key=lambda n: val_rows[n]["PR-AUC"])
    thr = threshold_for_recall(va.y, fitted[best], TARGET_RECALL)
    print(f"Best: {best}, threshold {thr:.3f} (for {TARGET_RECALL:.0%} recall on validation)")

    # 2) Refit every model on train + validation, judge once on the unseen test year
    trva = pd.concat([tr, va])
    test_rows, test_probs, final = {}, {}, None
    for name, model in candidates().items():
        model.fit(trva[FEATURES], trva.y)
        p = model.predict_proba(te[FEATURES])[:, 1]
        t = thr if name == best else threshold_for_recall(va.y, fitted[name], TARGET_RECALL)
        test_rows[name] = scores(te.y, (p >= t).astype(int), p)
        test_probs[name] = p
        if name == best:
            final = model
    test_rows["Baseline: always dry"] = scores(te.y, np.zeros(len(te), dtype=int))
    test_rows["Baseline: raining now"] = scores(te.y, (te.rain_now > 0.1).astype(int))

    # 3) The hard case: it is dry right now, will rain start soon?
    dry = te.rain_now <= 0.1
    pb = test_probs[best]
    onset = scores(te.y[dry], (pb[dry.values] >= thr).astype(int), pb[dry.values])
    cm = confusion_matrix(te.y, (pb >= thr).astype(int))

    # 4) Plots for the report
    fig, ax = plt.subplots(1, 2, figsize=(11, 4.5))
    for name, p in test_probs.items():
        fpr, tpr, _ = roc_curve(te.y, p)
        pr, rc, _ = precision_recall_curve(te.y, p)
        ax[0].plot(fpr, tpr, label=f"{name} (AUC {roc_auc_score(te.y, p):.2f})")
        ax[1].plot(rc, pr, label=f"{name} (AP {average_precision_score(te.y, p):.2f})")
    ax[0].plot([0, 1], [0, 1], "--", color="grey")
    ax[0].set(title=f"ROC, test year {TEST}", xlabel="False positive rate", ylabel="True positive rate")
    ax[1].axhline(te.y.mean(), ls="--", color="grey", label="Always-rain baseline")
    ax[1].set(title=f"Precision-recall, test year {TEST}", xlabel="Recall", ylabel="Precision")
    for a in ax:
        a.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig("model_curves.png", dpi=150)

    sample = te.sample(min(3000, len(te)), random_state=0)
    imp = permutation_importance(final, sample[FEATURES], sample.y, scoring="average_precision",
                                 n_repeats=5, random_state=0, n_jobs=-1)
    order = np.argsort(imp.importances_mean)[-12:]
    fig, ax = plt.subplots(figsize=(7, 5))
    ax.barh(np.array(FEATURES)[order], imp.importances_mean[order])
    ax.set(title=f"What the {best.lower()} relies on", xlabel="Drop in PR-AUC when shuffled")
    fig.tight_layout()
    fig.savefig("model_features.png", dpi=150)

    # 5) Save the model bundle the decision engine loads
    joblib.dump({
        "model": final, "name": best, "features": FEATURES, "threshold": round(thr, 4),
        "rain_mm": RAIN_MM, "horizon_h": HORIZON_H, "trained_years": list(TRAIN) + [VAL],
    }, "rain_model.joblib")

    report = f"""# Rain prediction model report

Question: will at least {RAIN_MM} mm of rain fall in the next {HORIZON_H} hours? (USM Penang, hourly ERA5 data from Open-Meteo)

Split by time: train {TRAIN[0]}-{TRAIN[-1]}, validation {VAL}, test {TEST} (never seen during training or tuning).
Rain follows {te.y.mean():.1%} of test-year hours, so accuracy alone is misleading.

Chosen model: **{best}**, threshold {thr:.3f}, picked on {VAL} to reach {TARGET_RECALL:.0%} recall,
because leaving people in the rain costs more than closing the roof unnecessarily.

## Validation ({VAL})
{table(val_rows)}

## Test ({TEST})
{table(test_rows)}

## Test, only hours that are dry right now (rain onset)
{table({best: onset})}

Confusion matrix (test, rows = actual dry/rain, columns = predicted dry/rain): {cm.tolist()}

Plots: model_curves.png, model_features.png
"""
    with open("model_report.md", "w") as fh:
        fh.write(report)
    print(report)
    print("Saved rain_model.joblib, model_report.md, model_curves.png, model_features.png")


if __name__ == "__main__":
    main()
