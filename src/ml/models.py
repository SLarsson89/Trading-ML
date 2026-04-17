"""Thin wrappers around sklearn classifiers."""
from __future__ import annotations

from typing import Any


MODEL_NAMES = ["random_forest", "gradient_boosting", "logistic_regression"]


def build_model(name: str, **kwargs) -> Any:
    name = name.lower()
    if name == "random_forest":
        from sklearn.ensemble import RandomForestClassifier

        return RandomForestClassifier(
            n_estimators=kwargs.get("n_estimators", 100),
            max_depth=kwargs.get("max_depth", 6),
            random_state=42,
            n_jobs=1,
        )
    if name == "gradient_boosting":
        from sklearn.ensemble import GradientBoostingClassifier

        return GradientBoostingClassifier(
            n_estimators=kwargs.get("n_estimators", 100),
            max_depth=kwargs.get("max_depth", 3),
            random_state=42,
        )
    if name == "logistic_regression":
        from sklearn.linear_model import LogisticRegression

        return LogisticRegression(
            max_iter=kwargs.get("max_iter", 1000), random_state=42
        )
    raise ValueError(f"unknown model: {name}")
