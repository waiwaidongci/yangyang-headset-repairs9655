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

SPARES_RESOURCE = 'spares'
SPARES_STOCK_QUANTILE = 0.9
SPARES_RULES = {
    'censored_shift': '缺件停修的班次只报已修数，作为故障数下限；积压报齐后按该班次实数重估。',
    'stock_target': '各库按下一班故障件数的九成分位备货。',
    'confirmation': '采购确认的总量照收，未到货的先改拨给有缺口的库。',
    'concurrency': '分批到货与改拨并发：先入库的留在收货库，改拨先确认的按新去向收货。',
    'requisition': '新单只补现货和在途都填不上的缺口。',
    'idempotency': '重试不重复收货，回读能查到补货用的预测和库存。',
}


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
