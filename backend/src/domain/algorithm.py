"""Use exposure-weighted Poisson regression to predict repair demand."""
import numpy as np
from sklearn.linear_model import PoissonRegressor
from sklearn.preprocessing import StandardScaler

from src.domain.numeric import matrix, number


def evaluate(rows, params):
    features = matrix(rows, ["sessions", "mean_age_days", "wet_cleans"])
    counts = matrix(rows, ["repairs"]).ravel()
    hours = matrix(rows, ["loan_hours"]).ravel()
    if counts.sum() == 0:
        raise ValueError("One or more shifts must have observed repairs.")
    test = np.arange(len(rows)) % 5 == 0
    if counts[~test].sum() == 0:
        raise ValueError("The training shifts must contain observed repairs.")
    scale = StandardScaler().fit(features[~test])
    data = scale.transform(features)
    model = PoissonRegressor(alpha=params.regularization, max_iter=500)
    model.fit(data[~test], counts[~test] / hours[~test], sample_weight=hours[~test])
    estimate = model.predict(data) * hours
    error = np.abs(counts[test] - estimate[test]).sum() / hours[test].sum()
    cutoff = max(1, float(np.quantile(estimate[test], 0.8)))
    return {
        "metrics": {"rate_error": number(error), "holdout_exposed_hours": number(hours[test].sum())},
        "diagnostics": {"expected_repairs_total": number(estimate[test].sum()), "rate_unit": "repair / loan-hour"},
        "records": [
            {"id": rows[i]["id"], "expected_repairs": number(estimate[i]), "observed_repairs": int(counts[i]),
             "loan_hours": number(hours[i]), "review": bool(estimate[i] >= cutoff)}
            for i in np.flatnonzero(test)
        ],
    }
