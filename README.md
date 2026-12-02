# 社区种子交换会纸签物料验收

梅堤社区居民种子交换会的四人入口验收台的纯后端工作流。验收员记录外层纸签、纸袋印刷与封口情况，复盘哪些字段能区分包装放行与返写纸签。过去每个摊位都测全套，背景较深的纸签容易被误判，跨摊复用的字段也缺少对照。向入口验收台发布经留出摊位检验的字段、判别方向和按现场工具工位预算安排的测量卡。

## 本机启动

```bash
cp .env.example .env
python3 -c 'import pathlib,secrets; p=pathlib.Path(".env"); s=p.read_text(); p.write_text(s.replace("replace-with-a-random-string-of-32-or-more-characters",secrets.token_hex(32))); p.chmod(0o600)'
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18302/healthz
curl --fail http://127.0.0.1:18302/api/workflow
```

直接访问 API 使用端口 19302，通过网关使用 18302，PostgreSQL 映射至 17802。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `meidi-exchange-paper-labels-a17.json` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-seed-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物；开班登记代判纸签 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物；处理投诉、交回执与盲复核 |
| reader | 查看观测、运行摘要和已发布产物；回读抽查区间 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/exchange-packaging-checks` 定位 `meidi-exchange-paper-labels-a17.json`。自有批次通过 `POST /api/exchange-packaging-checks` 以名称和 JSON 行导入。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。该结果的 `handoff.review_ids` 列出待复核项。
5. 审核员检查 Fisher 单变量判别评分 指标 `holdout_balanced_accuracy`。门槛为 ≥ 0.75，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18302/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-seed-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

代判抽查与盲复核的班次流程见下方「代判抽查与盲复核」。

## 容量约束交接

审批通过后，`GET /api/runs/{id}/release/label-checklist?capacity=5` 生成本班次计划。
容量接受 0–500 的整数。容量为 0 时交接项为空，同时保留本批的需求摘要。下游可用返回的输入 SHA-256 定位源批次。

数据只记录普通交换会的纸签、封口和纸袋物料历史验收动作。留出摊位不参与 Fisher 排名和阈值。每项 Fisher 分数为类别间加权平方和除以类别内平方和，类内方差为零且组均值不同单独标记为训练集完全分离，输出空分数。组中心的中点只提供纸签复测名义界线。领先字段的判别方向、名义界线和字段排序均由训练摊位确定，再检查完全留出的摊位平衡准确率和 AUC。

容量单位是一次工具准备时间块。两张需要同一把划线尺的测量卡可以共用一次工具准备，入选卡也不得多于本班可办理的容量。组合从通过摊位检验的候选字段里，以留出平衡准确率超出 0.5 的合计收益排序，并结算各工具准备块数。输出纸签复测动作、待人工复查字段和本班省略字段。

样本来自十二个模拟摊位。颜色对比、剩余可写宽度与马克笔晕染不同程度地影响历史验收。可核对组内/组间平方和、摊位隔离、恒定字段和共享工具只结算一次。

## 代判抽查与盲复核

验收台要知道代判放行的纸签里有多少本该返写。每个摊位在开班时定好一个抽样概率，`POST /api/audit/shifts` 记录该概率并固定抽样种子；之后每张代判纸签用 `POST /api/audit/items` 登记，按该概率独立抽取，抽中就留一张盲复核单。

| 动作 | 路由 | 说明 |
|---|---|---|
| 开班 | `POST /api/audit/shifts` | `desk` 与 `sampling_rate`（0–1），概率随班固定 |
| 登记代判 | `POST /api/audit/items` | `shift_id`、`item_ref`、`proxy_verdict`；抽中即生成盲复核单 |
| 投诉 | `POST /api/audit/items/{id}/complaint` | 照常看代判结论，记一条投诉单与查看确认 |
| 看过结论 | `POST /api/audit/items/{id}/view` | 复核人确认已看过代判结论 |
| 领取盲复核 | `POST /api/audit/slips/{id}/claim` | 领取因改派而暂时无人持有的盲复核单 |
| 交回执 | `POST /api/audit/slips/{id}/receipt` | 带 `Idempotency-Key`，重试不重复计入 |
| 回读错放率 | `GET /api/audit/reading?shift_id=&desk=` | 分别返回放行与返写层的加权区间 |

规则：

- **投诉照常看结论。** 记投诉即写入一条 `complaint` 来源的查看确认。
- **两单撞上时。** 若持有盲复核单的复核人已看过结论，投诉照常办理，盲复核单改派给另一位未看过结论的复核人；原抽中纸签照算，权重不变。
- **查看与回执并发。** 二者共享一条确认日志，按日志中的确认先后认定是否看过，而不按到达时间。回执在查看之后确认的盲复核结果视为已污染：仍记入日志但不结算，盲复核单改派他人。
- **回执重试不重复计入。** 同一 `Idempotency-Key` 返回同一确认，不新增记录。
- **加权。** 每张抽中纸签按开班概率的倒数加权（`1/p`）。未结清纸签全部计入上界；结清后仅“放行层中确认应返写”的权重抬高下界，其余结清项只会因不再未决而不再抬高上界。放行层与返写层分别给出 `lower`/`upper` 两个错放率下、上界。

`sampling_rate` 为 0 时本班不抽签，`reading` 的区间为空（`lower`/`upper` 为 `null`）。抽取由固定种子对 `item_ref` 做确定性哈希，可重放同一班次。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `desk` | 类别字符串 |
| `verdict` | 类别字符串 |
| `label_contrast` | 0–100 |
| `label_blank_mm` | 0–70 |
| `closure_overlap_mm` | 0–30 |
| `marker_smear_mm` | 0–25 |
| `paper_gsm` | 50–210 |
| `bag_width_mm` | 30–190 |

调优字段为 `recommended_fields`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本；`audit.py` 定义抽查加权与错放率区间。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。代判抽查使用 `audit.py` 系列模块，`models/audit_store.py` 与 `models/audit.py`（审计事件）分开。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`；`002_audit_sampling.sql` 定义抽查表、确认日志及幂等唯一索引。
- `backend/tests/` 提供针对嵌入式 PostgreSQL 的接口级测试（`pytest`）。

本地开发使用 Python 3.11.2，容器构建时验证补丁版本。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
