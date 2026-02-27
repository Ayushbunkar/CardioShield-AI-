"""
CardioShield AI — Improved Model Training Script
=================================================
Key improvements over original cardio.py:
  1. Feature engineering: BMI, Pulse Pressure, MAP, age_years
  2. Outlier removal (extreme BP, height, weight values)
  3. Wider hyperparameter search grids
  4. Better Neural Network architecture
  5. Better Stacking Ensemble (XGB + LGB + NN → LR)
  6. Saves all models + scaler + metrics to models/ folder

Run: python retrain_models.py
"""
import os, sys, time, json, warnings
import numpy as np
import pandas as pd
import joblib

warnings.filterwarnings("ignore")

# ── scikit-learn ────────────────────────────────────────────────────────────
from sklearn.model_selection import train_test_split, GridSearchCV, cross_val_score
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import (
    accuracy_score, precision_score, recall_score, f1_score,
    roc_auc_score, classification_report, confusion_matrix,
    average_precision_score
)
from sklearn.ensemble import StackingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.neural_network import MLPClassifier

import xgboost as xgb
import lightgbm as lgb

# ── Paths ───────────────────────────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CSV_PATH = os.path.join(BASE_DIR, "cardio_train.csv")
MODELS_DIR = os.path.join(BASE_DIR, "models")
os.makedirs(MODELS_DIR, exist_ok=True)

# ── Step 1: Load and clean data ────────────────────────────────────────────
print("=" * 60)
print("  Step 1: Loading and cleaning data")
print("=" * 60)

df = pd.read_csv(CSV_PATH, sep=";")
print(f"  Raw dataset: {len(df)} rows, {df.shape[1]} columns")

df.drop_duplicates(inplace=True)
print(f"  After dedup: {len(df)} rows")

# ── Step 2: Outlier removal ────────────────────────────────────────────────
print("\n" + "=" * 60)
print("  Step 2: Removing outliers")
print("=" * 60)

before = len(df)

# Remove impossible/extreme blood pressure values
df = df[(df["ap_hi"] > 60) & (df["ap_hi"] < 250)]
df = df[(df["ap_lo"] > 30) & (df["ap_lo"] < 200)]
# Remove cases where diastolic >= systolic (physiologically impossible)
df = df[df["ap_hi"] > df["ap_lo"]]

# Remove extreme height/weight
df = df[(df["height"] > 120) & (df["height"] < 220)]
df = df[(df["weight"] > 30) & (df["weight"] < 200)]

print(f"  Removed {before - len(df)} outlier rows")
print(f"  Clean dataset: {len(df)} rows")

# ── Step 3: Feature engineering ─────────────────────────────────────────────
print("\n" + "=" * 60)
print("  Step 3: Feature engineering")
print("=" * 60)

# Convert age from days to years
df["age_years"] = (df["age"] / 365.25).round(1)

# BMI = weight / (height_in_meters ^ 2)
df["bmi"] = df["weight"] / ((df["height"] / 100) ** 2)

# Pulse pressure = systolic - diastolic (indicator of arterial stiffness)
df["pulse_pressure"] = df["ap_hi"] - df["ap_lo"]

# Mean Arterial Pressure = diastolic + (pulse_pressure / 3)
df["map"] = df["ap_lo"] + (df["pulse_pressure"] / 3)

print(f"  Added 4 engineered features: age_years, bmi, pulse_pressure, map")

# ── Step 4: Prepare features and target ─────────────────────────────────────
# Drop original 'age' (replaced by age_years) and 'id' (not useful)
feature_cols = [
    "age_years", "gender", "height", "weight",
    "ap_hi", "ap_lo", "cholesterol", "gluc",
    "smoke", "alco", "active",
    "bmi", "pulse_pressure", "map"
]

X = df[feature_cols]
y = df["cardio"]

print(f"  Features: {X.shape[1]} columns: {feature_cols}")
print(f"  Target distribution: {dict(y.value_counts())}")

# 80/20 split with same random_state for reproducibility
X_train, X_test, y_train, y_test = train_test_split(
    X, y, test_size=0.2, random_state=42
)
print(f"  Train: {len(X_train)}, Test: {len(X_test)}")

# ── Step 5: Scale features ─────────────────────────────────────────────────
scaler = StandardScaler()
X_train_scaled = scaler.fit_transform(X_train)
X_test_scaled = scaler.transform(X_test)

# ── Step 6: Train XGBoost ──────────────────────────────────────────────────
print("\n" + "=" * 60)
print("  Step 6: Training XGBoost (with expanded grid search)")
print("=" * 60)
t0 = time.time()

xgb_model = xgb.XGBClassifier(
    random_state=42,
    eval_metric="logloss",
    use_label_encoder=False,
    tree_method="hist",  # faster on large datasets
)

param_grid_xgb = {
    "n_estimators": [200, 300, 500],
    "max_depth": [4, 6, 8],
    "learning_rate": [0.01, 0.05, 0.1],
    "subsample": [0.8, 1.0],
    "colsample_bytree": [0.8, 1.0],
    "min_child_weight": [1, 3],
    "reg_alpha": [0, 0.1],
    "reg_lambda": [1, 2],
}

grid_xgb = GridSearchCV(
    xgb_model, param_grid_xgb,
    cv=5, scoring="roc_auc", n_jobs=-1,
    verbose=0
)
grid_xgb.fit(X_train, y_train)
best_xgb = grid_xgb.best_estimator_

print(f"  Best params: {grid_xgb.best_params_}")
print(f"  Best CV ROC-AUC: {grid_xgb.best_score_:.4f}")
print(f"  Time: {time.time()-t0:.1f}s")

# ── Step 7: Train LightGBM ─────────────────────────────────────────────────
print("\n" + "=" * 60)
print("  Step 7: Training LightGBM (with expanded grid search)")
print("=" * 60)
t0 = time.time()

lgb_model = lgb.LGBMClassifier(random_state=42, verbose=-1)

param_grid_lgb = {
    "n_estimators": [200, 300, 500],
    "max_depth": [-1, 6, 10],
    "learning_rate": [0.01, 0.05, 0.1],
    "num_leaves": [31, 50, 80],
    "subsample": [0.8, 1.0],
    "colsample_bytree": [0.8, 1.0],
    "min_child_samples": [10, 20, 50],
    "reg_alpha": [0, 0.1],
    "reg_lambda": [0, 1],
}

grid_lgb = GridSearchCV(
    lgb_model, param_grid_lgb,
    cv=5, scoring="roc_auc", n_jobs=-1,
    verbose=0
)
grid_lgb.fit(X_train, y_train)
best_lgb = grid_lgb.best_estimator_

print(f"  Best params: {grid_lgb.best_params_}")
print(f"  Best CV ROC-AUC: {grid_lgb.best_score_:.4f}")
print(f"  Time: {time.time()-t0:.1f}s")

# ── Step 8: Train Neural Network ───────────────────────────────────────────
print("\n" + "=" * 60)
print("  Step 8: Training Neural Network (improved architecture)")
print("=" * 60)
t0 = time.time()

nn_model = MLPClassifier(
    hidden_layer_sizes=(256, 128, 64),   # deeper: 3 layers
    activation="relu",
    solver="adam",
    alpha=0.001,                          # L2 regularization
    batch_size=256,
    learning_rate="adaptive",             # reduce LR when loss plateaus
    learning_rate_init=0.001,
    max_iter=500,
    early_stopping=True,                  # stop when validation loss stops improving
    validation_fraction=0.1,
    n_iter_no_change=20,
    random_state=42
)

nn_model.fit(X_train_scaled, y_train)

cv_scores_nn = cross_val_score(nn_model, X_train_scaled, y_train, cv=5, scoring="roc_auc")
print(f"  CV ROC-AUC: {cv_scores_nn.mean():.4f} ± {cv_scores_nn.std():.4f}")
print(f"  Time: {time.time()-t0:.1f}s")

# ── Step 9: Build Stacking Ensemble ────────────────────────────────────────
print("\n" + "=" * 60)
print("  Step 9: Training Stacking Ensemble (XGB + LGB + NN → LR)")
print("=" * 60)
t0 = time.time()

# Stacking uses XGB, LGB, and NN as base learners
# Meta-learner (LogisticRegression) learns optimal combination weights
estimators = [
    ("xgb", best_xgb),
    ("lgb", best_lgb),
    ("nn", nn_model),
]

stack_model = StackingClassifier(
    estimators=estimators,
    final_estimator=LogisticRegression(max_iter=1000),
    cv=5,
    passthrough=False,   # only pass base model predictions to meta-learner
    n_jobs=-1
)

# For stacking: NN needs scaled data, trees need unscaled.
# Since StackingClassifier fits internally, we use scaled data (NN needs it)
# and tree models handle it fine.
stack_model.fit(X_train_scaled, y_train)

print(f"  Time: {time.time()-t0:.1f}s")

# ── Step 10: Evaluate all models ───────────────────────────────────────────
print("\n" + "=" * 60)
print("  Step 10: Evaluating all models on test set")
print("=" * 60)

def evaluate(name, y_true, y_pred, y_prob):
    acc = accuracy_score(y_true, y_pred)
    prec = precision_score(y_true, y_pred, average="weighted")
    rec = recall_score(y_true, y_pred, average="weighted")
    f1 = f1_score(y_true, y_pred, average="weighted")
    roc = roc_auc_score(y_true, y_prob)
    pr_auc = average_precision_score(y_true, y_prob)

    # Per-class
    prec_1 = precision_score(y_true, y_pred, pos_label=1)
    rec_1 = recall_score(y_true, y_pred, pos_label=1)
    f1_1 = f1_score(y_true, y_pred, pos_label=1)
    prec_0 = precision_score(y_true, y_pred, pos_label=0)
    rec_0 = recall_score(y_true, y_pred, pos_label=0)
    f1_0 = f1_score(y_true, y_pred, pos_label=0)

    cm = confusion_matrix(y_true, y_pred)
    tn, fp, fn, tp = cm.ravel()

    print(f"\n  {name}")
    print(f"  {'─'*50}")
    print(f"  Accuracy:  {acc:.4f}   ROC-AUC:  {roc:.4f}   PR-AUC: {pr_auc:.4f}")
    print(f"  CVD     → Prec: {prec_1:.4f}  Rec: {rec_1:.4f}  F1: {f1_1:.4f}")
    print(f"  No CVD  → Prec: {prec_0:.4f}  Rec: {rec_0:.4f}  F1: {f1_0:.4f}")
    print(f"  Weighted→ Prec: {prec:.4f}  Rec: {rec:.4f}  F1: {f1:.4f}")
    print(f"  Confusion: TN={tn} FP={fp} FN={fn} TP={tp}")

    return {
        "name": name,
        "accuracy": round(acc, 4),
        "roc_auc": round(roc, 4),
        "pr_auc": round(pr_auc, 4),
        "precision_weighted": round(prec, 4),
        "recall_weighted": round(rec, 4),
        "f1_weighted": round(f1, 4),
        "precision_cvd": round(prec_1, 4),
        "recall_cvd": round(rec_1, 4),
        "f1_cvd": round(f1_1, 4),
        "precision_no_cvd": round(prec_0, 4),
        "recall_no_cvd": round(rec_0, 4),
        "f1_no_cvd": round(f1_0, 4),
    }

# XGBoost & LightGBM: use unscaled features
xgb_pred = best_xgb.predict(X_test)
xgb_prob = best_xgb.predict_proba(X_test)[:, 1]

lgb_pred = best_lgb.predict(X_test)
lgb_prob = best_lgb.predict_proba(X_test)[:, 1]

# NN & Stacking: use scaled features
nn_pred = nn_model.predict(X_test_scaled)
nn_prob = nn_model.predict_proba(X_test_scaled)[:, 1]

stack_pred = stack_model.predict(X_test_scaled)
stack_prob = stack_model.predict_proba(X_test_scaled)[:, 1]

# Weighted ensemble
W_STACK, W_XGB, W_LGB, W_NN = 0.40, 0.25, 0.20, 0.15
ensemble_prob = W_STACK * stack_prob + W_XGB * xgb_prob + W_LGB * lgb_prob + W_NN * nn_prob
ensemble_pred = (ensemble_prob >= 0.5).astype(int)

results = {}
results["xgboost"] = evaluate("XGBoost", y_test, xgb_pred, xgb_prob)
results["lightgbm"] = evaluate("LightGBM", y_test, lgb_pred, lgb_prob)
results["neural_net"] = evaluate("Neural Network", y_test, nn_pred, nn_prob)
results["stacking"] = evaluate("Stacking Ensemble", y_test, stack_pred, stack_prob)
results["ensemble"] = evaluate("Weighted Ensemble", y_test, ensemble_pred, ensemble_prob)

# ── Step 11: Save models ───────────────────────────────────────────────────
print("\n" + "=" * 60)
print("  Step 11: Saving models")
print("=" * 60)

# Backup old models
import shutil
backup_dir = os.path.join(BASE_DIR, "models_backup")
if os.path.exists(MODELS_DIR) and not os.path.exists(backup_dir):
    shutil.copytree(MODELS_DIR, backup_dir)
    print(f"  Backed up old models to {backup_dir}")

joblib.dump(best_xgb, os.path.join(MODELS_DIR, "xgb_model.pkl"))
joblib.dump(best_lgb, os.path.join(MODELS_DIR, "lgb_model.pkl"))
joblib.dump(nn_model, os.path.join(MODELS_DIR, "nn_model.pkl"))
joblib.dump(stack_model, os.path.join(MODELS_DIR, "stack_model.pkl"))
joblib.dump(scaler, os.path.join(MODELS_DIR, "scaler.pkl"))

print(f"  ✓ xgb_model.pkl")
print(f"  ✓ lgb_model.pkl")
print(f"  ✓ nn_model.pkl")
print(f"  ✓ stack_model.pkl")
print(f"  ✓ scaler.pkl")

# Save metrics as JSON for easy reference
metrics_out = {
    "models": results,
    "ensemble_weights": {"stacking": W_STACK, "xgboost": W_XGB, "lightgbm": W_LGB, "neural_net": W_NN},
    "feature_columns": feature_cols,
    "test_set_size": len(y_test),
    "class_distribution": {"no_cvd": int((y_test == 0).sum()), "cvd": int((y_test == 1).sum())},
}

metrics_path = os.path.join(BASE_DIR, "real_metrics.json")
with open(metrics_path, "w") as f:
    json.dump(metrics_out, f, indent=2)
print(f"  ✓ real_metrics.json")

# Also save as metrics.pkl for model_loader.py
ens = results["ensemble"]
metrics_pkl = {
    "accuracy": ens["accuracy"],
    "auc": ens["roc_auc"],
    "precision": ens["precision_weighted"],
    "recall": ens["recall_weighted"],
    "f1": ens["f1_weighted"],
    "threshold": 0.50,
}
joblib.dump(metrics_pkl, os.path.join(MODELS_DIR, "metrics.pkl"))
print(f"  ✓ metrics.pkl")

print("\n" + "=" * 60)
print("  TRAINING COMPLETE")
print("=" * 60)
print(f"  Ensemble accuracy: {ens['accuracy']}")
print(f"  Ensemble ROC-AUC:  {ens['roc_auc']}")
print(f"  Ensemble F1:       {ens['f1_weighted']}")
print("=" * 60)
