"""Input contract for 讲解器周转维修备件."""
from pydantic import BaseModel, ConfigDict, Field


SLUG = 'yangyang-headset-repairs'
TITLE = '讲解器周转维修备件'
METHOD = '带暴露量的泊松回归'
TEAM = '舟陵博物馆讲解器库房'
WORKFLOW = '把使用时长差异换算为暴露量，用归还数量、日龄和汗湿擦洗次数估计维修事件。'
DOWNSTREAM = '按预测故障件数给库房排序备件计划，保留暴露量和留出误差。'
RESOURCE = 'headset-shifts'
SAMPLE_FILE = 'headset-rack-w24.csv'
MIN_ROWS = 35


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    sessions: float = Field(ge=1, le=250)
    mean_age_days: float = Field(ge=1, le=1500)
    wet_cleans: float = Field(ge=0, le=80)
    loan_hours: float = Field(ge=1, le=2000)
    repairs: int = Field(ge=0, le=100)


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    regularization: float = Field(0.05, ge=0.001, le=10)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    return rows
