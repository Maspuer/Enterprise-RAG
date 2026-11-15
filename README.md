# 企业智能客服 Agentic RAG 系统

面向企业售后场景的检索增强问答系统。在 classic RAG 链路（改写 → 检索 → 重排 → 生成）之上，用 LangGraph 实现了一条**有界、可校验**的 Agentic 链路（理解 → 检索 → 评估 → 生成 → 校验），并配套了检索/生成/行为评估、来源审校、预算控制、身份配额与离线回归测试。

- 默认模式为 `RAG_MODE=classic`，Agentic 模式为实验性，**尚未作为默认上线**。
- 系统对"答案是否有据、型号与收费范围是否越界"做了程序与模型双重校验，但仍依赖模型判断，不提供确定性语义保证。
- 完整改造记录、每批测试与遗留边界见 [Agentic RAG 实施清单](AGENTIC_RAG_PLAN.md)。

## 功能特性

| 能力 | 说明 |
| --- | --- |
| 双问答模式 | `classic`：LLM 改写 + 单轮检索 + 生成 + `ClassicVerdict` 语义校验；`agentic`：LangGraph 五节点有界闭环 |
| 有界 Agent | 检索最多 3 轮、工具调用 8 次、模型调用 10 次、整体 90 秒预算，计数由程序持有，不接受模型改写 |
| 检索增强 | Query Rewrite、Chroma 向量检索（`RETRIEVAL_TOP_K=50`）、BGE Reranker 重排（`RERANK_FINAL_K=5`）、相邻片段补全 |
| 多轮会话 | SQLite 单文件存储，支持指代续接与 `pending` 待补问题；无需额外数据库服务 |
| 追问与拒答 | 统一状态机：`answered` / `needs_clarification` / `insufficient_evidence` / `error` |
| 幂等与并发 | 可选 `request_id` 保证同键重试不重复调用模型；同会话并发返回 `session_busy` |
| 回答治理 | 型号适用范围约束、通用收费不输出具体金额、占位电话检测；不合格答案最多修复一次 |
| 安全与限额 | 上传白名单与 20 MB 上限、Bearer 身份与会话归属、每分钟请求与每日 LLM 调用配额、有界工作队列 |
| 可观测性 | 每次请求发布完整 trace JSON（含预算用量与退出原因），配套保留期清理工具 |
| 评估体系 | Hit Rate / MRR、Faithfulness / Answer Relevance / Keyword Coverage、行为指标、必要证据覆盖、成对对比与指纹核验 |
| 索引治理 | 元数据校验、collection 备份、显式下架与恢复，原 collection 不被删除 |

## 技术栈

| 层 | 选型 |
| --- | --- |
| 后端 | Python 3.11 + FastAPI + uvicorn |
| RAG / Agent 编排 | LangChain + LangGraph 1.x |
| 向量库 | ChromaDB（持久化目录 `PERSIST_DIR`） |
| Embedding | `BAAI/bge-small-zh`（512 维，CPU） |
| Reranker | `BAAI/bge-reranker-base`（CPU） |
| 大模型 | DeepSeek API（OpenAI 兼容接口，`deepseek-chat`） |
| 会话与日志 | SQLite + JSON trace 文件 |
| 前端 | Streamlit |
| 部署 | Dockerfile（多 stage：`backend` / `frontend`）+ docker-compose |

## 系统架构

```
Streamlit 前端 ──HTTP──▶ FastAPI（Bearer 身份 / 配额 / 有界工作队列）
                          │
                          ├─ POST /api/upload/ ─▶ PDF/DOCX 解析 ─▶ 切片 ─▶ Embedding ─▶ Chroma
                          │
                          ├─ POST /api/chat/ ──▶ backend.services.chat（唯一问答入口）
                          │      ├─ classic：改写(ClassicRewrite) ─▶ 检索 ─▶ Rerank ─▶ 生成 ─▶ ClassicVerdict 校验/一次修复
                          │      └─ agentic：LangGraph
                          │             understand ─▶ retrieve ─▶ assess ─┬─▶ generate ─▶ validate ─┬─▶ 结束
                          │                     ▲                        │                     │
                          │                     └──── 再次检索 ◀──────────┘                     └─▶ 重生成（最多一次）
                          │
                          └─ POST /api/eval/ ───▶ 检索指标 + LLM-as-Judge + 行为/证据覆盖 + 报告指纹
```

Agentic 图的节点与工具是只读的；运行状态按请求隔离，只有问答服务负责落盘已完成的轮次。

## 项目结构

```
Enterprise_Agentic_RAG/
├── backend/
│   ├── main.py                 # FastAPI 入口（路由挂载 + 健康检查）
│   ├── config.py               # 集中配置，导入时校验（数值范围、URL、模式枚举）
│   ├── api/                    # chat.py / upload.py / eval.py 三个路由
│   ├── agent/                  # LangGraph 有界 Agent
│   │   ├── graph.py            #   五节点图与条件边
│   │   ├── nodes.py            #   understand/retrieve/assess/generate/validate
│   │   ├── tools.py            #   只读检索工具
│   │   ├── state.py            #   请求级状态与程序持有的计数器
│   │   ├── schemas.py          #   Plan/Assessment/Draft/Verdict 结构化输出
│   │   └── prompts.py          #   节点提示词
│   ├── services/               # 统一问答、会话、LLM、预算执行、trace、认证配额、日志保留
│   ├── rag/                    # classic 链路：qa_chain.py / retriever.py / prompt.py
│   ├── document/               # loader.py（PDF/DOCX）/ splitter.py（切片）
│   ├── embedding/              # BGE Embedding 封装
│   ├── vector/                 # chroma.py（可幂等索引）/ management.py（备份/下架/恢复）
│   ├── eval/                   # 评估运行器、指标、裁判、审校、预检、成对对比、报告与清单
│   └── utils/response.py       # 统一响应格式
├── frontend/
│   ├── app.py                  # Streamlit 界面
│   └── response_validation.py  # 响应字段校验（进入历史前拦截非法结构）
├── knowledge/                  # 13 份示例产品资料（PDF，由 scripts/generate_docs.py 生成）
├── scripts/
│   ├── reindex.py              # 显式建立/更新索引
│   ├── manage_index.py         # inventory / backup / retire / restore / build
│   ├── cleanup_traces.py       # 日志保留期预览与清理
│   ├── prepare_local_models.py # 固定 BGE 权重下载与哈希校验
│   ├── generate_docs.py        # 生成示例资料（需额外安装 fpdf2）
│   └── test_lightweight.py     # 不加载本地模型的轻量测试子集
├── tests/                      # 27 个离线测试模块（含索引、Agent、评估、并发、日志保留）
├── docker-compose.yml          # 后端 + 前端编排（默认要求认证）
├── Dockerfile                  # 多 stage 构建
├── requirements.txt            # 直接依赖
├── requirements.lock.txt       # 依赖闭包快照
├── requirements.frontend*.txt  # 前端独立依赖与锁定
├── AGENTIC_RAG_PLAN.md         # 改造实施清单（第 1–30 批记录、遗留问题）
├── DEPLOYMENT.md               # 部署、构建边界与回滚
├── DATA_GOVERNANCE.md          # 会话/日志/验收资产的管理规则草案
└── .env.example                # 配置示例（不含真实凭据）
```

## 快速开始

### 0. 环境要求

Python 3.11；CPU 即可运行（Embedding/Reranker 均在 CPU 上推理）。首次运行需要联网下载 BGE 权重，或改用下文的固定权重目录。

### 1. 安装依赖

```bash
conda create -n rag python=3.11 -y
conda activate rag
pip install -r requirements.txt
```

### 2. 配置环境变量

```bash
copy .env.example .env     # macOS/Linux: cp .env.example .env
```

至少填写：

```ini
DEEPSEEK_API_KEY=sk-xxxxxxxx
```

其余配置均有默认值，详见下文[配置说明](#配置说明)。

### 3. 建立索引

后端启动**不会**自动索引，需显式执行一次：

```bash
python -m scripts.reindex --collection knowledge_base_v2
```

默认读取 `knowledge/` 顶层的 PDF/DOCX，不扫描历史上传归档；也可以直接通过前端上传。相同文件名视为同一逻辑文档，内容更新会替换其可检索版本，原始文件保留在 `knowledge/uploads/`。

### 4. 启动服务

```bash
uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload
streamlit run frontend/app.py --server.port 8501
```

访问 `http://localhost:8501`；接口文档在 `http://localhost:8000/docs`。

### 5. 运行测试

```bash
python -m unittest discover -s tests -v
python -m pip check
```

本地模型不可用时，可运行不导入索引测试的轻量子集：

```bash
python -m scripts.test_lightweight
```

### 6. Docker（可选）

```bash
docker compose up --build
```

Compose 强制 `API_AUTH_MODE=required`，需先按 [DEPLOYMENT.md](DEPLOYMENT.md) 在 `.secrets/api-auth.json` 准备只读挂载的身份文件；镜像内不含任何凭据。当前记录中 Docker 尚未完成容器级验收。

## 配置说明

配置集中在 `backend/config.py`，导入时即校验：数值须为正整数（超时类为 ≥ 0.001 秒的有限值）、`CHUNK_OVERLAP < CHUNK_SIZE`、`RERANK_FINAL_K ≤ RETRIEVAL_TOP_K`、`RAG_MODE ∈ {classic, agentic}`、`API_AUTH_MODE ∈ {local, required}`、接口地址须为不含账号密码/查询串的 HTTP(S) URL。报错只指出配置项名，不回显原始值。

| 变量 | 默认值 | 作用 |
| --- | --- | --- |
| `DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL` | 空 / `https://api.deepseek.com` / `deepseek-chat` | 模型凭据与端点（OpenAI 兼容） |
| `RAG_MODE` | `classic` | 问答链路：`classic` 或 `agentic` |
| `PERSIST_DIR` / `COLLECTION_NAME` | `./database` / `knowledge_base_v2` | Chroma 持久化目录与 collection |
| `HISTORY_DB` | `./database/chat_history.db` | SQLite 会话库 |
| `TRACE_DIR` | `./logs/traces` | 请求 trace 目录 |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `500` / `100` | 文本切片 |
| `RETRIEVAL_TOP_K` / `RERANK_FINAL_K` | `50` / `5` | 候选数与重排后保留数 |
| `MAX_HISTORY` / `MAX_HISTORY_CHARS` | `20` / `12000` | 历史轮数与字符预算 |
| `AGENT_MAX_RETRIEVAL_ROUNDS` / `AGENT_MAX_TOOL_CALLS` / `AGENT_MAX_LLM_CALLS` | `3` / `8` / `10` | Agent 步数预算 |
| `AGENT_TOTAL_TIMEOUT_SECONDS` | `90` | 单请求总时限 |
| `LLM_TIMEOUT_SECONDS` / `TOOL_TIMEOUT_SECONDS` | `25` / `30` | 单次模型、工具调用时限 |
| `STORAGE_TIMEOUT_SECONDS` / `TRACE_TIMEOUT_SECONDS` | `5` / `1` | 会话读写、trace 写入时限 |
| `MAX_LLM_INPUT_BYTES` / `LLM_MAX_OUTPUT_TOKENS` | `64000` / `1800` | 模型输入 UTF-8 字节上限与输出 Token 上限 |
| `MAX_CONTEXT_TOKENS` / `MAX_DOCUMENT_CONTEXT_CHARS` | `6000` / `2000` | 证据序列化预算与单次相邻补全字符数 |
| `API_AUTH_MODE` / `API_AUTH_FILE` | `local` / 空 | `local` 只接受回环直连；`required` 校验 Bearer 身份文件 |
| `API_REQUESTS_PER_MINUTE` / `API_DAILY_LLM_CALLS` | `60` / `1000` | 保守调用配额 |
| `HF_ENDPOINT` | 未设置时回退 `https://hf-mirror.com` | Hugging Face 镜像 |

说明：
- `MAX_CONTEXT_TOKENS` 实际限制的是证据序列化的 UTF-8 字节预算，**不等于**模型真实 Token 计数；完整输入字节数由 `MAX_LLM_INPUT_BYTES` 在统一异步入口检查，超限直接返回 `insufficient_evidence / input_budget`，不调用模型、不截断资料。
- `API Key` 是否可用只能通过真实调用验证。

## API 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/upload/` | 上传 PDF/DOCX 并建立索引（白名单 + 20 MB 上限） |
| POST | `/api/chat/` | 问答，支持 `session_id`、可选 `request_id`、`mode` |
| POST | `/api/eval/` | 运行评估，支持 `?mode=agentic&judge=false` |
| GET | `/` | 健康检查 |

调用方应检查 `status`：

- `answered`：正常作答
- `needs_clarification`：需要补充信息，前端应发起追问
- `insufficient_evidence`：证据不足或校验未通过
- `error`：执行故障，具体看 `exit_reason`

`exit_reason` 取值：`model_error` / `model_timeout` / `model_output_error`、`retrieval_error` / `retrieval_timeout`、`storage_error`、`request_timeout`、`internal_error`；此外还有契约类错误 `session_busy`、`idempotency_conflict`。响应不包含上游异常原文；JSON 解析与字段校验最多尝试两次并计入调用预算，网络故障不自动重试。未取得完整用量时 `total_tokens=null`。

`request_id` 需与固定 `session_id` 同时提供：同键同问题/同模式重试直接复用结果、不再调用模型；同键不同请求返回 `idempotency_conflict`。该并发保证仅适用于共享同一本地 SQLite 文件的多个进程。**请求键不是身份认证。**

## 评估体系

```bash
python -m backend.eval.evaluate --mode classic
python -m backend.eval.evaluate --mode agentic
python -m backend.eval.evaluate --no-judge --report-dir backend/eval/reports
```

报告按 `backend/eval/reports/<mode>-<run_id>.json` 新建，不覆盖旧报告，格式为 `report_schema_version=4`。

| 指标组 | 指标 |
| --- | --- |
| 检索 | `hit_rate`、`mrr`（文档级默认，按首次出现去重）、`context_hit_rate` |
| 生成（LLM-as-Judge） | `faithfulness`、`answer_relevance`、`keyword_coverage` |
| 行为 | `status_correct`、`retrieval_behavior_correct`、`citation_presence_correct`、`clarification_status_correct`、`insufficient_evidence_status_correct`、`behavior_correct` |
| 必要证据覆盖 | `search_requirement_coverage`、`context_requirement_coverage`、`search_requirements_complete`、`context_requirements_complete` |

评估数据集位于 `backend/eval/dataset.json`，当前 **45 个案例 / 46 轮**。顶层为 1–1000 个案例的数组，单轮用 `question` + `expected_*`，多轮用 `turns`。关键字段：

```json
{
  "question": "智能手表进水了还能保修吗？",
  "expected_answer": "进水设备需要检测，在一年保修期内且确认为非人为因素时可免费维修；人为损坏或超出保修期需收费。",
  "expected_sources": ["售后政策.pdf"],
  "keywords": ["进水", "保修", "检测"],
  "expected_status": "answered",
  "expected_retrieval": true,
  "required_evidence_groups": [
    {"kind": "source", "any_of": ["售后政策.pdf"]},
    {"kind": "source", "any_of": ["维修手册.pdf"]}
  ]
}
```

- `expected_sources` 与 `expected_document_ids` 二选一，片段级可用 `expected_chunk_ids`。
- 每轮可加 `expected_status`、`expected_retrieval`、`expected_citations`（后两者只接受 JSON 布尔值）；标注仅用于事后评分，不会作为提示词发给模型。
- `required_evidence_groups` 为"组间全部需要、组内任一可替代"，`kind` 支持 `source` / `document_id` / `chunk_id`，最多 20 组。
- 裁判只接受 `0 / 0.5 / 1`；非法文字、越界数字、NaN 一律记为评分失败（`null`）并写入 `judge_errors`，不按 0 分计。

### 对比与审校

```bash
# 两份报告须数据集/配置/代码/依赖/索引指纹一致，否则返回退出码 2
python -m backend.eval.compare backend/eval/reports/classic-<run_id>.json backend/eval/reports/agentic-<run_id>.json

# 参考答案来源核对：比对数据集哈希、案例指纹、PDF 页码与摘录，不加载模型与正式索引
python -m backend.eval.review
```

`compare` 输出的指标差值为 `agentic - classic`；`comparable=true` 只表示运行输入可比，不代表质量验收通过。

来源审校记录在 [dataset_review.json](backend/eval/dataset_review.json)，当前 **39 轮 `source_checked`、6 轮 `needs_business_review`、1 轮 `behavior_only`，0 轮未审校**。`source_checked` 仅表示文本依据已核对，**不等于业务批准**；健康与安全类结论仍需业务确认。

### 模型与索引验收

```bash
# 只读预检：检查配置与本地权重缓存入口，不调用模型
python -m backend.eval.model_probe
# 显式真实调用：固定合成问题与证据，最多 4 阶段、每阶段 2 次尝试
python -m backend.eval.model_probe --live-llm --report-dir backend/eval/reports

# 固定 BGE 权重（清单见 backend/eval/local_models.json，共 18 个文件约 1.23 GB）
python -m scripts.prepare_local_models --root .tmp/bge-models --report-dir backend/eval/reports
python -m scripts.prepare_local_models --root .tmp/bge-models --download --report-dir backend/eval/reports

# 离线验收索引：校验权重后强制离线，每次新建 UUID 目录
python -m backend.eval.local_acceptance --model-root .tmp/bge-models --output-root .tmp/bge-acceptance --knowledge-dir knowledge

# 固定资产上的 classic/agentic 小规模对照（不带 --live 时只做资产与索引核验）
python -m backend.eval.paired --model-root .tmp/bge-models \
  --acceptance-report backend/eval/reports/local-model-acceptance-<uuid>.json \
  --index-dir .tmp/bge-acceptance/<uuid>/chroma
```

权重与验收资产体积较大，已通过 `.gitignore` 排除（`.tmp/`），需本地按上述命令自行准备。

## 运维脚本

| 命令 | 用途 |
| --- | --- |
| `python -m scripts.reindex [paths...] --collection <name>` | 显式建立/更新索引 |
| `python -m scripts.manage_index <inventory\|backup\|retire\|restore\|build> --collection <name> [--file ...] [--document-id ...] [--apply]` | 索引清单、备份、下架与恢复到新库；下架/恢复/重建必须显式 `--apply` |
| `python -m scripts.cleanup_traces --directory ./logs/traces --keep-days 30 [--apply]` | 日志保留期预览与清理（默认只预览，不递归，不读日志正文） |
| `python -m scripts.prepare_local_models --root .tmp/bge-models [--download]` | 固定权重校验/下载 |
| `python -m scripts.generate_docs` | 重新生成 `knowledge/` 示例资料（需 `pip install fpdf2`） |

## 测试与验证状态

- `tests/` 下 27 个测试模块，覆盖索引与去重、上传链路、Agent 流程与校验、追问/续接、幂等与并发、预算与超时、评估契约与行为指标、证据覆盖、前端响应校验、日志保留、索引管理等。
- 最近一次记录（2026-10-21，第 30 批）：完整离线回归 251 项通过（49.747 秒），其后仅补身份切换回归测试、前端专项 7 项通过，当前共 252 项测试，该数量未作为一次完整运行结果。详见[实施清单第 30 批](AGENTIC_RAG_PLAN.md)。
- 评估数据：45 案例 / 46 轮，39 轮来源已核对、6 轮待业务确认、1 轮仅行为标注。

## 已知边界

以下限制来自实际实现，请勿据此认为系统已生产就绪：

- **未完成生产验收**：生产账号/TLS/文件权限、干净环境安装复现、容器与镜像验收、实际压力测试与生产回滚均未完成。
- **质量结论有限**：所有对照实验都是小样本、单次、固定顺序运行，不构成统计意义上的质量改善证明；外部模型为服务别名，提供商内部版本未被冻结。
- **默认仍为 classic**：agentic 行为指标在固定子集上更好，但曾出现未被询问的条款扩展，未切换默认模式。
- **语义保证有限**：型号/收费范围、占位电话、答案支持性校验均依赖模型判断或窄范围格式规则；`citation_id_validity` 只检查引用 ID 是否存在，语义正确性需人工抽查。
- **占位电话**：展示摘要中被识别为占位的号码会替换为 `[占位电话，非有效联系方式]`，因此摘要可能含编辑标记，不是逐字原文。
- **数据集标注**：`keyword_coverage` 仅为字面命中，无法判断否定与条件；`expected_answer` 目前供人工审阅，未作为自动裁判输入。
- **索引版本**：最后成功索引的修订生效，系统不会按政策生效日期自动选版本；进程崩溃期间的存储故障不在自动恢复保证内。
- **示例资料**：`knowledge/` 下 13 份 PDF 为脚本生成的示例文档，需替换为真实企业资料。

## 文档导航

| 文档 | 内容 |
| --- | --- |
| [AGENTIC_RAG_PLAN.md](AGENTIC_RAG_PLAN.md) | 改造目标与范围、各阶段设计、第 1–30 批修改与测试记录、全项目复核基准 |
| [DEPLOYMENT.md](DEPLOYMENT.md) | 构建边界、身份与费用限制、依赖与运行资源、备份与回滚 |
| [DATA_GOVERNANCE.md](DATA_GOVERNANCE.md) | 会话、日志与验收资产的管理规则草案（保留期限、访问控制、脱敏） |
| [backend/eval/SCENARIO_REVIEW.md](backend/eval/SCENARIO_REVIEW.md) | 场景覆盖缺口与后续问答/调用量提案 |
| [backend/eval/reviews/](backend/eval/reviews/) | 各批来源审校的前后快照与待决业务问题 |

## 许可证

代码以 [MIT License](LICENSE) 发布。`knowledge/` 下的示例资料仅用于演示，不包含任何真实企业产品或客户信息。
