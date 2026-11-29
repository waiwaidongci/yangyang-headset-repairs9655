"""Forecast next-shift repair demand and size spare stock.

A shift stopped for missing parts reports ``repaired`` only as a *lower bound*
on its true failure count. Until its backlog is fully reported it contributes a
right-censored observation (``P(Y >= repaired)``) to the fit; once the real count
is reported it contributes the exact figure for that same shift and the model is
refitted. Warehouses stock to the 90th percentile of the next shift's predicted
failure count, so the stock target is a Poisson quantile rather than a point
estimate.
"""
from dataclasses import dataclass

import numpy as np
from scipy.optimize import minimize
from scipy.special import gammaln
from scipy.stats import poisson
from sklearn.linear_model import PoissonRegressor
from sklearn.preprocessing import StandardScaler

from src.domain.numeric import number


FEATURES = ("sessions", "mean_age_days", "wet_cleans")
STOCK_QUANTILE = 0.9
_BOUND = 30.0


@dataclass(frozen=True)
class Model:
    intercept: float
    coefficients: tuple[float, float, float]
    scaler: StandardScaler
    diagnostics: dict

    def expected(self, covariates: dict, loan_hours: float) -> float:
        vector = np.asarray([[float(covariates[name]) for name in FEATURES]], dtype=float)
        row = self.scaler.transform(vector)[0]
        eta = self.intercept + float(np.dot(self.coefficients, row)) + float(np.log(loan_hours))
        return float(np.exp(np.clip(eta, -_BOUND, _BOUND)))


def _outcomes(shifts):
    outcome = np.empty(len(shifts), dtype=float)
    censored = np.empty(len(shifts), dtype=bool)
    for index, shift in enumerate(shifts):
        if shift["actual_failures"] is not None:
            outcome[index] = shift["actual_failures"]
            censored[index] = False
        else:
            outcome[index] = shift["repaired"]
            censored[index] = bool(shift["stopped_for_parts"])
    return outcome, censored


def _design(shifts):
    features = np.asarray(
        [[float(shift[name]) for name in FEATURES] for shift in shifts], dtype=float
    )
    scaler = StandardScaler().fit(features)
    return np.column_stack([np.ones(len(shifts)), scaler.transform(features)]), scaler


def _negative_log_likelihood(beta, design, outcome, hours, censored, regularization):
    eta = np.clip(design @ beta + np.log(hours), -_BOUND, _BOUND)
    mean = np.exp(eta)
    observed = ~censored
    likelihood = float(
        np.sum(outcome[observed] * eta[observed] - mean[observed] - gammaln(outcome[observed] + 1))
    )
    if censored.any():
        # Only the lower bound of a censored count is known: P(Y >= repaired).
        likelihood += float(np.sum(poisson.logsf(outcome[censored] - 1, mean[censored])))
    penalty = regularization * float(np.sum(beta[1:] ** 2))
    return -likelihood + penalty


def _initial(design, outcome, hours, regularization):
    rate = outcome / hours
    if float(rate.sum()) <= 0:
        return np.zeros(design.shape[1])
    starter = PoissonRegressor(alpha=max(regularization, 1e-6), max_iter=1000)
    starter.fit(design[:, 1:], rate, sample_weight=hours)
    return np.concatenate([[starter.intercept_], starter.coef_])


def fit(shifts, regularization):
    if not shifts:
        raise ValueError("At least one shift is required to forecast demand.")
    outcome, censored = _outcomes(shifts)
    if float(outcome.sum()) <= 0:
        raise ValueError("At least one shift must report a repaired or actual failure count.")
    hours = np.asarray([float(shift["loan_hours"]) for shift in shifts], dtype=float)
    design, scaler = _design(shifts)
    start = _initial(design, outcome, hours, regularization)
    result = minimize(
        _negative_log_likelihood, start,
        args=(design, outcome, hours, censored, regularization),
        method="L-BFGS-B",
        bounds=[(-_BOUND, _BOUND)] * design.shape[1],
        options={"maxiter": 2000},
    )
    if not result.success or not np.all(np.isfinite(result.x)):
        raise ValueError("Demand model did not converge; report outstanding backlogs and retry.")
    diagnostics = {
        "shifts": int(len(shifts)),
        "censored_shifts": int(censored.sum()),
        "reported_backlog": int(sum(1 for shift in shifts if shift["actual_failures"] is not None)),
        "iterations": int(result.nit),
    }
    return Model(float(result.x[0]), tuple(float(value) for value in result.x[1:]), scaler, diagnostics)


def targets(shifts, regularization):
    """Return per-warehouse next-shift forecasts and 90% stock targets.

    The most recent shift of each warehouse supplies the operating profile for
    the next shift (sessions, mean age, wet cleans and loan hours), so the
    forecast reflects the current exposure.
    """
    model = fit(shifts, regularization)
    latest = {}
    for shift in shifts:
        key = str(shift["warehouse_id"])
        current = latest.get(key)
        if current is None or (shift["shift_date"], shift["created_at"]) > (
            current["shift_date"], current["created_at"]
        ):
            latest[key] = shift
    warehouses = []
    for key, shift in sorted(latest.items()):
        expected = model.expected(shift, float(shift["loan_hours"]))
        target = int(poisson.ppf(STOCK_QUANTILE, expected))
        warehouses.append({
            "warehouse_id": str(key),
            "expected_failures": number(expected),
            "target": target,
            "profile_shift_id": str(shift["id"]),
            "profile_shift_key": shift["shift_key"],
            "profile_shift_date": shift["shift_date"].isoformat(),
        })
    return {
        "parameters": {"regularization": regularization, "quantile": STOCK_QUANTILE},
        "diagnostics": model.diagnostics,
        "warehouses": warehouses,
    }
