# 讲解器周转维修备件

舟陵博物馆讲解器库房的纯后端工作流。把使用时长差异换算为暴露量，用归还数量、日龄和汗湿擦洗次数估计维修事件。按预测故障件数给库房排序备件计划，保留暴露量和留出误差。

## 本机启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18237/healthz
curl --fail http://127.0.0.1:18237/api/workflow
```

直接访问 API 使用端口 19237，通过网关使用 18237，PostgreSQL 映射至 17737。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `headset-rack-w24.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-headset-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/headset-shifts` 定位 `headset-rack-w24.csv`。自有批次通过 `POST /api/headset-shifts` 以名称和 JSON 行导入。CSV 文件通过 `POST /api/headset-shifts/csv?name=<文件名>` 上传，请求类型为 `text/csv`。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。通过 `GET /api/runs/{id}/triage` 分页取得待复核项。
5. 审核员检查 带暴露量的泊松回归 指标 `rate_error`。门槛为 ≤ 0.07，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18237/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-headset-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `sessions` | 1–250 |
| `mean_age_days` | 1–1500 |
| `wet_cleans` | 0–80 |
| `loan_hours` | 1–2000 |
| `repairs` | 0–100 |

调优字段为 `regularization`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 备件补货

`/api/spares` 在预测基础上排备件计划。所有写操作需 `analyst`，读取对任意登录角色开放。

1. 建库：`POST /api/spares/warehouses`（`code`、`name`、`on_hand`）。
2. 记班次：`POST /api/spares/warehouses/{id}/shifts`。缺件停修的班次置 `stopped_for_parts=true`，`repaired` 作为故障数下限；积压报齐后 `PUT /api/spares/shifts/{id}/backlog` 写入该班次实数 `actual_failures`。
3. 预测：`POST /api/spares/forecasts` 用截尾泊松回归拟合并按每库下一班画像给出故障件数预测与九成分位库存目标。`GET /api/spares/forecasts/latest` 回读最新版本，`gap` 为扣除现货和在途后的待补缺口。
4. 采购确认：`POST /api/spares/orders/confirm` 照收确认总量，按各库缺口分配，分不完的留在 `unallocated`。
5. 改拨：`POST /api/spares/orders/{id}/reallocations` 把未到货数量改拨给仍有缺口的库。先入库的留在收货库；改拨先确认的按新去向收货。
6. 分批到货：`POST /api/spares/orders/{id}/receipts` 按去向分批入库。相同 `Idempotency-Key` 重试不重复收货。
7. 补单：`POST /api/spares/orders/requisition` 只补现货和在途都填不上的缺口。

`GET /api/spares/orders/{id}` 与 `GET /api/spares/forecasts/{id}` 保存补货所用的预测与库存快照，供回读核对。实现见 `backend/src/domain/spares.py`（截尾似然与分位目标）、`backend/src/services/spares.py`（订单、改拨、收货）与 `backend/migrations/003_spares.sql`。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。

本地开发可在宿主机运行 Python 3.11。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
