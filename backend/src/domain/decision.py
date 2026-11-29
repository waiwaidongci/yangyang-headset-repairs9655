"""Handoff criterion for 讲解器周转维修备件."""


RULE = {"metric": 'rate_error', "operator": '<=', "threshold": 0.07,
        "success_action": 'stage_headset_spares', "fallback_action": 'collect_more_loan_hours'}


def handoff(result):
    value = result["metrics"][RULE["metric"]]
    eligible = value <= RULE["threshold"]
    return {
        **RULE, "observed": value, "eligible": eligible,
        "action": RULE["success_action"] if eligible else RULE["fallback_action"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
