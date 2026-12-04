# ML, Deep Learning, Time-Series, NLP/RAG & Graph Modeling Edges

Distilled from `Stanford CS229`, `CMU 10-701`, `MIT 18.065`, `UC Berkeley Data 100`, `CS224N`, `CS224W`, `CS231n`, and `CS246`.

## 1. The 6 Deadly Data Leakage Traps (Audit BEFORE Trusting Any Score)

If offline validation looks "too good to be true" (`AUC > 0.98` on noisy human behavior), assume leakage until disproven:
1. **Pre-Split Preprocessing:** Fitting scalers, imputers, target encoders, TF-IDF, or PCA on the full dataset leaks test statistics into train. **Fix:** wrap ALL transforms inside a `Pipeline` fit strictly on `train` within every CV fold.
2. **Random Split on Time-Series:** Randomly shuffling dated rows lets the model predict Tuesday using Wednesday's neighbor! **Fix:** strict chronological cutoff (`train < val < test`) or expanding `TimeSeriesSplit`, plus an **embargo gap** equal to the label horizon when targets take days to mature.
3. **Random Split on Grouped Entities:** Multiple rows per `user_id`, `patient_id`, `device_id`, or `document_id` across train and test cause the model to memorize entity signatures instead of generalizing. **Fix:** `GroupKFold` / `StratifiedGroupKFold` on the entity key.
4. **Point-in-Time Feature Leakage:** Joining a mutable dimension (`dim_customer.current_tier`) onto historical training rows leaks future upgrades/churn backward in time. **Fix:** point-in-time (`AS OF` / SCD2 `[valid_from, valid_to)`) joins only.
5. **Target Proxy Features:** Columns populated *after* or *because of* the outcome (`refund_reason`, `churn_survey_sent`, `discharge_disposition`). Inspect top feature importances immediately — a single feature dominating `> 60%` gain is frequently a leak!
6. **Test-Set Overfitting:** Iterating architectures/hyperparameters repeatedly against the test set invalidates it. Lock one untouched final holdout.

## 2. Baseline-First Ladder & Linear Algebra Conditioning (`MIT 18.065`)

- **Always climb in order:** (1) Trivial/heuristic baseline (`majority class`, `last value / SeasonalNaive`, simple business rule) → (2) Regularized Linear/Logistic (`Ridge/Lasso/ElasticNet`) → (3) **GBDT** (`LightGBM` / `XGBoost` / `CatBoost` — default winner on tabular data!) → (4) Deep Learning ONLY when unstructured modality (text, image, audio, complex sequence, graph) or massive scale beats GBDT on identical splits.
- **Scaling & Conditioning (`MIT 18.065`):** Unscaled features silently break `L1/L2` regularization, `KNN`, `SVM`, `PCA`, `k-means`, and gradient descent. Check **collinearity / condition number ($\sigma_{\max}/\sigma_{\min}$)** — near-collinear features cause wild linear coefficient flips and unreliable SHAP attributions; use Ridge/ElasticNet, drop redundant features, or orthogonalize via SVD/PCA.

## 3. Imbalance, Evaluation Metrics & Probability Calibration

- **Never judge imbalanced classification (`< 5%` positives) by Accuracy** — predicting all zeros yields 99.5% accuracy. Use **PR-AUC** (far more sensitive than ROC-AUC under rare positives), **Recall@K**, or explicit **expected business cost** (`FP_cost` vs `FN_cost`) to choose the operating threshold.
- **Avoid blind SMOTE/oversampling:** Synthetic oversampling warps base-rate probabilities and rarely beats tuned class weights + threshold optimization on modern GBDTs.
- **Probability Calibration Gate:** If predicted probabilities drive pricing, risk limits, triage, or expected-value ranking, evaluate **Brier Score / Expected Calibration Error (ECE)** and calibration curves — GBDTs and neural nets are frequently overconfident; apply **Platt scaling or Isotonic Regression** on a separate calibration fold (never on train!).
- **Slice Evaluation (`RecList` mindset):** Never ship on global average score alone — evaluate worst-performing critical slices (new users, rare categories, mobile vs web, minority demographics) to catch hidden failure pockets.

## 4. Modality-Specific Edge Cases

| Modality | Silent Failure Mode | Mandatory Guardrail |
| :--- | :--- | :--- |
| **Time Series** | Non-stationarity/trend extrapolation failure in tree models (trees cannot predict outside seen min/max!); lag computed using `t` instead of `t-1` | Difference/detrend targets for trees, strictly shift rolling/lag windows by `>= horizon`, beat `SeasonalNaive` baseline first |
| **NLP / LLM / RAG (`CS224N`)** | Tuning prompts endlessly when the retriever misses the right chunk; chunk splitting tables/headers mid-context; benchmark contamination; hallucinated citations | Measure **Retrieval Recall@K & MRR** separately BEFORE touching generation prompts; evaluate faithfulness + groundedness on curated golden slices; consider hybrid BM25 + dense + reranker |
| **Computer Vision (`CS231n`)** | Near-duplicate frames/crops split across train & test; shortcut learning on watermarks/backgrounds/EXIF orientation | Deduplicate embeddings/video-clips at group level before splitting; inspect Grad-CAM/error gallery for spurious background shortcuts |
| **Graph ML (`CS224W`)** | Transductive leakage (message passing over future test edges); oversmoothing at `> 3–4` GNN layers; degree bias | Mask future/test edges strictly before message passing; benchmark simple tabular/graph-stat GBDT baseline before deep GNNs |
| **Recommender Systems (`CS246`)** | Popularity bias; cold-start collapse; offline NDCG improves while online diversity/CTR drops | Evaluate cold-start, long-tail, and coverage slices separately; use time-ordered next-item splits (never random interaction splits) |

## 5. Copy-Ready Leak-Free Pipeline & Operating Threshold Recipe

```python
# Leak-free grouped + calibrated tabular pipeline (fit ALL preprocessing inside CV folds!)
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.pipeline import Pipeline
from sklearn.model_selection import StratifiedGroupKFold, cross_val_predict
from sklearn.calibration import CalibratedClassifierCV
from sklearn.metrics import average_precision_score, brier_score_loss
from sklearn.linear_model import LogisticRegression

pre = ColumnTransformer([
    ("num", Pipeline([("imp", SimpleImputer(strategy="median")), ("sc", StandardScaler())]), num_cols),
    ("cat", Pipeline([("imp", SimpleImputer(strategy="most_frequent")), ("ohe", OneHotEncoder(handle_unknown="ignore"))]), cat_cols),
])
pipe = Pipeline([("pre", pre), ("clf", LogisticRegression(max_iter=1000, class_weight="balanced"))])

# Grouped split guarantees zero entity leakage across folds
cv = StratifiedGroupKFold(n_splits=5)
cal = CalibratedClassifierCV(pipe, method="isotonic", cv=cv)
oof_probs = cross_val_predict(cal, X_train, y_train, groups=entity_ids, cv=cv, method="predict_proba")[:, 1]
print({"pr_auc": average_precision_score(y_train, oof_probs), "brier": brier_score_loss(y_train, oof_probs)})
```

- **Expected Business Cost Optimal Decision Threshold:** once probabilities are calibrated (`ECE < 0.03`), do NOT default to `0.50`! Given false-positive cost $C_{\text{FP}}$ and false-negative cost $C_{\text{FN}}$, the Bayes-optimal operating threshold is:
  $$t^* = \frac{C_{\text{FP}}}{C_{\text{FP}} + C_{\text{FN}}}$$
  *(Example: if missing fraud costs \$200 and a manual review costs \$5, trigger review at $p \ge 5 / 205 \approx 0.024$, not `0.50`!)*
- **RAG Diagnostic Separation Gate:** benchmark retrieval BEFORE editing prompts: target **Retrieval Recall@10 `>= 0.85`** and **MRR `>= 0.65`** on a 50–100 query golden set; if retrieval misses the answer chunk, prompt tuning cannot fix hallucination.
