"""Check the fatigue score against your check-ins and tune it.

  python calibrate.py                         # all recorded days
  python calibrate.py --days 2026-11-25 2026-11-26
  python calibrate.py --save                  # write fitted weights + threshold into baseline.json

For each check-in it takes the features from the window just BEFORE the check-in
(the test itself would wake you up), then:
  1. Spearman correlation of the score with KSS and PVT reaction time   -> does it track fatigue?
  2. Best threshold for "fatigued" (KSS >= 7) by Youden's J             -> where to set SCORE_THRESHOLD
  3. Logistic regression on the per-feature z-scores                   -> which signals matter for you
Treat the numbers with caution until you have ~20+ check-ins across several days.
"""
import argparse
import json

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

import config
from fatigue import fatigue_score, load_baseline
from features import load_day, window_features


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", nargs="*")
    ap.add_argument("--kss-cut", type=int, default=7)
    ap.add_argument("--save", action="store_true")
    args = ap.parse_args()
    days = args.days or sorted(p.name for p in config.DATA_DIR.iterdir() if p.is_dir())
    baseline = load_baseline()

    rows = []
    for day in days:
        d = load_day(day)
        if d["checkins"].empty:
            continue
        for _, c in d["checkins"].iterrows():
            feats = window_features(d["ecg"], d["face"], c.t - 5)
            score, zs = fatigue_score(feats, baseline)
            rows.append({"day": day, "t": c.t, "kss": c.kss, "pvt_ms": c.pvt_median_ms,
                         "mental_fatigue": c.get("mental_fatigue", float("nan")),
                         "lapses": c.pvt_lapses, "score": score, **{f"z_{k}": v for k, v in zs.items()}})
    df = pd.DataFrame(rows).dropna(subset=["score"])
    if len(df) < 5:
        raise SystemExit(f"Only {len(df)} usable check-ins - collect more first.")
    print(f"{len(df)} check-ins across {df.day.nunique()} day(s)\n")

    for col in ["kss", "mental_fatigue", "pvt_ms", "lapses"]:
        sub = df[["score", col]].dropna()
        if len(sub) < 5:
            print(f"score vs {col:14s} (only {len(sub)} check-ins with this measure)")
            continue
        r, p = spearmanr(sub.score, sub[col])
        print(f"score vs {col:14s} rho={r:+.2f}  p={p:.3f}  n={len(sub)}")

    y = (df.kss >= args.kss_cut).astype(int)
    result = {}
    if y.nunique() < 2:
        print(f"\nAll check-ins on one side of KSS {args.kss_cut} - need both rested and tired samples.")
    else:
        best = max(np.unique(df.score), key=lambda th: ((df.score >= th) & (y == 1)).sum() / y.sum()
                   - ((df.score >= th) & (y == 0)).sum() / (1 - y).sum())
        tpr = ((df.score >= best) & (y == 1)).sum() / y.sum()
        fpr = ((df.score >= best) & (y == 0)).sum() / (1 - y).sum()
        print(f"\nBest threshold for KSS>={args.kss_cut}: score >= {best:.2f}  (hit rate {tpr:.0%}, false alarms {fpr:.0%})")
        result["threshold"] = float(best)

        zcols = [c for c in df if c.startswith("z_")]
        X = df[zcols].fillna(0)
        if len(df) >= 12:
            from sklearn.linear_model import LogisticRegression
            from sklearn.model_selection import cross_val_score
            clf = LogisticRegression(C=0.5, class_weight="balanced")
            auc = cross_val_score(clf, X, y, cv=min(5, int(y.sum()), int((1 - y).sum())), scoring="roc_auc")
            clf.fit(X, y)
            print(f"\nLogistic regression cross-validated AUC: {auc.mean():.2f} ± {auc.std():.2f}")
            coefs = dict(zip([c[2:] for c in zcols], clf.coef_[0]))
            for k, v in sorted(coefs.items(), key=lambda kv: -kv[1]):
                print(f"  {k:11s} {v:+.2f}")
            # Use only positive coefficients as weights (a negative one means the sign assumption was wrong
            # for you - worth discussing in the report rather than silently flipping it)
            result["weights"] = {k: round(max(v, 0.0), 3) for k, v in coefs.items()}
        else:
            print("\n(need 12+ check-ins for the logistic regression)")

    out_csv = config.DATA_DIR / "calibration_points.csv"
    df.to_csv(out_csv, index=False)
    print(f"\nPer-check-in table saved to {out_csv}")

    if args.save and result:
        b = json.loads(config.BASELINE_FILE.read_text())
        b.update(result)
        config.BASELINE_FILE.write_text(json.dumps(b, indent=2))
        print("Saved threshold and weights to baseline.json - monitor.py and the dashboard will use them.")


if __name__ == "__main__":
    main()
