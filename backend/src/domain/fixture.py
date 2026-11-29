"""Generate the deterministic synthetic observation batch."""
import numpy as np


def observation(i, rng):
    sessions = rng.integers(12, 155)
    age = rng.uniform(35, 680)
    cleans = rng.integers(0, 37)
    hours = sessions * rng.uniform(1.4, 3.8)
    rate = np.exp(-5.1 + age * 0.0024 + cleans * 0.019 + sessions * 0.001)
    return {"sessions": sessions, "mean_age_days": age, "wet_cleans": cleans,
            "loan_hours": hours, "repairs": min(100, rng.poisson(rate * hours))}


def sample_rows():
    rng = np.random.default_rng(558)
    rows = []
    for i in range(180):
        measurements = observation(i, rng)
        values = {key: value.item() if isinstance(value, np.generic) else value for key, value in measurements.items()}
        rows.append({"id": f"headset-{i + 1:03d}", **values})
    return rows
