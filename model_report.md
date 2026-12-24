# Rain prediction model report

Question: will at least 0.5 mm of rain fall in the next 2 hours? (USM Penang, hourly ERA5 data from Open-Meteo)

Split by time: train 2021-2023, validation 2024, test 2025 (never seen during training or tuning).
Rain follows 21.1% of test-year hours, so accuracy alone is misleading.

Chosen model: **Random forest**, threshold 0.352, picked on 2024 to reach 80% recall,
because leaving people in the rain costs more than closing the roof unnecessarily.

## Validation (2024)
| Model | ROC-AUC | PR-AUC |
|---|---|---|
| Logistic regression | 0.787 | 0.662 |
| Random forest | 0.822 | 0.701 |
| Gradient boosting | 0.820 | 0.698 |

## Test (2025)
| Model | Accuracy | Precision | Recall | F1 | ROC-AUC | PR-AUC |
|---|---|---|---|---|---|---|
| Logistic regression | 0.768 | 0.463 | 0.601 | 0.523 | 0.785 | 0.549 |
| Random forest | 0.757 | 0.456 | 0.772 | 0.573 | 0.839 | 0.626 |
| Gradient boosting | 0.759 | 0.458 | 0.751 | 0.569 | 0.839 | 0.619 |
| Baseline: always dry | 0.789 | 0.000 | 0.000 | 0.000 | — | — |
| Baseline: raining now | 0.814 | 0.558 | 0.579 | 0.568 | — | — |

## Test, only hours that are dry right now (rain onset)
| Model | Accuracy | Precision | Recall | F1 | ROC-AUC | PR-AUC |
|---|---|---|---|---|---|---|
| Random forest | 0.809 | 0.289 | 0.464 | 0.356 | 0.761 | 0.296 |

Confusion matrix (test, rows = actual dry/rain, columns = predicted dry/rain): [[5197, 1709], [422, 1430]]

Plots: model_curves.png, model_features.png
