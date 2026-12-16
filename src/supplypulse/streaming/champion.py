"""Versioned stockout model selection scoped to the continuous synthetic workspace."""

import hashlib
import json
from datetime import timedelta

import numpy as np
import pandas as pd
try:
    from scipy.special import expit
except ImportError:
    def expit(x):
        arr = np.asarray(x, dtype=float)
        return 1.0 / (1.0 + np.exp(-np.clip(arr, -500.0, 500.0)))
from sqlalchemy import text

from supplypulse.models.monitoring import MONITORED_FEATURES
from supplypulse.streaming.erp import active


class Challenger:
    """Keep the original supplier and shipment models. Override only stockout inference."""

    def __init__(self, base, spec):
        self.base = base
        self.stock_feats = list(spec["features"])
        if self.stock_feats != list(MONITORED_FEATURES):
            raise ValueError("Unexpected stockout feature schema")
        self.mean, self.scale, self.coef = [np.asarray(spec[key], dtype=float) for key in ("mean", "scale", "coefficients")]
        self.intercept = float(spec["intercept"])
        if (
            any(a.shape != (len(self.stock_feats),) or not np.isfinite(a).all() for a in (self.mean, self.scale, self.coef))
            or not np.isfinite(self.intercept)
            or (self.scale <= 0).any()
        ):
            raise ValueError("Invalid stockout parameters")
        artifact = {k: spec[k] for k in ("features", "mean", "scale", "coefficients", "intercept", "trained_through")}
        digest = hashlib.sha256(json.dumps(artifact, sort_keys=True).encode()).hexdigest()
        self.version = "stockpoint-lr-" + digest[:20]
        self.provenance = dict(
            getattr(base, "provenance", {}),
            stockpoint=dict(
                model_version=self.version,
                model_identity="continuous_logistic_regression",
                training_id=spec["trained_through"],
                artifact_sha256={"coefficients": digest},
                parameters=artifact,
            ),
        )

    def __getattr__(self, key):
        return getattr(self.base, key)

    def contributions(self, rows):
        x = rows[self.stock_feats].to_numpy(dtype=float)
        # A missing live observation contributes zero relative to the training mean.
        x = np.where(np.isfinite(x), x, self.mean)
        return pd.DataFrame((x - self.mean) / self.scale * self.coef, index=rows.index, columns=self.stock_feats)

    def p_stock(self, rows):
        return expit(self.intercept + self.contributions(rows).sum(axis=1).to_numpy())


def selected(conn, day, base):
    if not active() or isinstance(base, Challenger):
        return base
    spec = conn.scalar(
        text("""SELECT candidate FROM serving.live_training
        WHERE as_of_date < :day AND candidate->>'decision' IN ('promote','rollback')
        AND (candidate->>'effective_from')::date <= :day
        ORDER BY as_of_date DESC LIMIT 1"""),
        {"day": day},
    )
    if not spec or spec["decision"] == "rollback":
        return base
    model = Challenger(base, spec)
    if spec["version"] != model.version:
        raise ValueError("Stockout model fingerprint mismatch")
    return model


def evaluate(candidate, frame, day, base, incumbent):
    """Compare all models on exactly the same unseen outcomes before changing the next day."""
    test = frame.dropna(subset=MONITORED_FEATURES + ["actual", "probability"])
    test = test[test.as_of_date.between(candidate["test_from"], candidate["test_through"])]
    challenger = Challenger(base, candidate)

    def brier(model):
        errors = np.asarray(model.p_stock(test)) - test.actual.to_numpy(float)
        if not np.isfinite(errors).all():
            raise ValueError("Non-finite test prediction")
        return float(np.mean(errors**2))

    original = brier(base)
    current = original if incumbent is base else brier(incumbent)
    new = brier(challenger)
    positives = int(test.actual.sum())
    decision = "retain"
    reason = "No qualifying improvement"
    if len(test) < 50 or min(positives, len(test) - positives) < 10:
        reason = "Need at least ten examples of each outcome"
    elif new <= min(current, original) - 0.001:
        decision, reason = "promote", "Improved Brier error against both alternatives by at least 0.001"
    elif incumbent is not base and original <= current - 0.001:
        decision, reason = "rollback", "Packaged model beat the active model by at least 0.001"
    candidate.update(
        decision=decision,
        reason=reason,
        promoted=decision == "promote",
        version=challenger.version,
        incumbent=incumbent.version,
        original_brier=original,
        current_brier=current,
        candidate_brier=new,
        positives=positives,
        effective_from=str(day + timedelta(days=1)),
    )
    return candidate
