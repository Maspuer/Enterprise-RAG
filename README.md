# 企业智能客服 RAG 系统

基于 RAG（检索增强生成）架构的企业售后智能客服，支持文档上传、向量检索、Reranker 重排序、多轮对话和效果评估。

改造进度见 [Agentic RAG 实施清单](AGENTIC_RAG_PLAN.md)，第 12 节记录每批修改、测试结果和后续事项。当前包含 classic 和实验性 agentic 两种模式，默认仍为 classic；尚未完成真实模型对比验收。

**2026-10-21 第30批本地复验：完整离线回归251项通过（49.747秒，含原13项索引测试及新增6项索引管理测试）。** 随后仅补身份切换回归测试，前端专项7项通过（2.037秒）；此后生产代码未变，当前共252项测试，未将该数量写成一次完整运行结果。`pip check`、来源清单、语法编译及固定模型/验收索引离线预检通过。日志与剩余边界见实施清单第30批。

当前45案例/46轮：39轮source_checked、6轮needs_business_review、1轮behavior_only，0轮未审校。F01校验漏洞及会话/追问/幂等本地修复已验证；部署身份、限额、有界工作队列、元数据和新collection备份恢复已增加离线验证。生产账号/TLS/文件权限、干净安装、容器、实际压力与生产回滚仍未验收。参见[部署记录](DEPLOYMENT.md)、[数据管理草案](DATA_GOVERNANCE.md)和[业务待决问题](backend/eval/reviews/batch22/README.md)。

用户本窗口明确要求“仅继续本地工作，暂不外发”；没有执行新增真实业务问答或额外裁判。默认classic不变，测试数量与文本核对不表示真实模型质量改善、业务批准或生产验收。

**2026-10-20 第17批：F01已修复，完整离线回归207项通过（47.811秒）。** Agentic校验使用严格布尔，任何非空issues都要求修复或拒答，探针复用同一判定；最多一次答案修复，现有预算不变。新增12项专项先失败后通过，日志见实施清单第17批。pip check、来源清单与编译通过；无真实模型调用，默认classic保留。这是控制流修复，不表示模型语义质量或生产验收通过。

**2026-10-20 项目复核（历史基准）：完整离线回归195项通过，依赖检查、来源清单和固定资产离线预检通过。** 检查与后续实施基准见[实施清单第13节](AGENTIC_RAG_PLAN.md#13-全项目复核与后续实施基准2026-10-20)；其F01原始反例保留，当前处理进度以随后批次为准。

**2026-09-22 历史验证：第 16 批完整回归 195 项全部通过**，包含全部 13 项索引测试。`pip check`、语法编译、来源清单及固定验收资产预检通过。第16批补20轮技术类来源审校，剩余16轮未审校、3轮待业务确认；来源记录新增案例内容指纹。本批没有新增真实模型调用，完整业务质量验收与生产验收仍未完成。第15批classic分项语义校验和通用收费保护的真实结果保留，仍有模型判断边界。

以下为历史记录：第 4 批完整回归 56 项中有 12 项索引测试受 Windows 应用程序控制策略阻止 PyTorch DLL 加载影响，处理记录见实施清单第 4 批。

第 5 批已继续完善模型输入预算与请求收尾时限，非索引测试 **55 项通过**。该结果是明确排除 `test_indexing.py` 的部分套件，不代表 DLL 问题已解决，也不替代完整回归。

第 6 批增加配置/评估数据校验、报告指纹及对比命令，当批不加载本地模型的部分套件 **74 项通过**；包含真实 Chroma 的分页指纹测试，当时仍排除依赖本地模型加载链路的 `test_indexing.py`。

第 7 批增加日志保留预览与显式清理命令；当批非索引部分套件 **83 项通过**（新增日志测试 9 项），`pip check` 和语法编译通过，仍排除 `test_indexing.py` 的 13 项。此前各批测试数量属于历史记录，均不表示当前完整回归通过。

第 8 批增加行为标注与评分、评分样本对齐，报告升级为第 4 版；当批非索引部分套件 **94 项通过**（新增 11 项），`pip check`、语法编译及对比 CLI 帮助检查通过。仍排除 `test_indexing.py` 的 13 项，不代表完整回归通过。

第 9 批修正部分保修参考答案，增加跨文档与多轮案例及只读来源核对命令；当批非索引部分套件 **103 项通过**（新增 9 项），依赖、编译和来源核对检查通过。当时仍排除 `test_indexing.py` 的 13 项；业务审校仍为局部完成，详见下方说明和实施清单。

第 10 批恢复索引专项与完整回归，新增 9 项必要证据覆盖测试；原 Hit Rate 保持任一来源命中口径，新指标单独检查各组必需来源是否齐全，详见“必要证据覆盖”。

第 11 批新增模型预检与显式真实接口检查，使用合成资料验证 Plan/Assessment/Draft/Verdict，详情见“模型预检与小规模真实接口检查”。当时两个 BGE 模型缓存检查均缺失；第 12 批已将固定权重下载到独立目录，未更改 `.env`，所以原默认缓存预检仍可能报告缺失。验收应使用下方新增命令指定权重根目录。

DLL 最新复测：此前 CodeIntegrity 日志确认 Smart App Control 阻止 `torch_python.dll` 本身加载；2026-09-22 重试后 `torch 2.14.0+cpu`、CPU 运算及 Embedding/Reranker 依赖导入通过，第 12 批真实 BGE 推理和完整回归也通过。助手没有重装依赖或修改系统策略，恢复原因尚未确认；不声称永久修复或业务质量验收完成。详细证据见实施清单“DLL 专题”。

第18批补充：classic改写支持search/clarify/greet，必要追问返回`needs_clarification`并保存pending；补充条件或切换模式后都读取同一待补问题，回答成功或转向新问题后替换/清空。检索后校验也可标明必要追问。旧响应字段保留；旧结构化测试适配器省略action/response_status时仍按search/answered处理。新增追问专项7项及原classic专项21项通过；动作/型号判断仍依赖模型，尚未真实评估。


第19批（2026-10-21）：Agent评估、生成和校验都传递有界角色历史及pending，提示明确区分用户确认、助手猜测和模型改写。角色反例与预算专项通过；真实模型判断准确率仍待验证。

2026-10-21第20批：第二阶段最终完整回归**228项通过（39.097秒）**，日志`.tmp/batch20-final2-unittest.log`。API新增可选`request_id`（需同时提供固定`session_id`），同会话并发返回`session_busy`；成功结果与问答原子保存，同键同问题/模式重试不再调用模型，同键异请求返回`idempotency_conflict`。前端失败后同问题沿用请求键。

该并发保证适用于共享同一本地SQLite文件的多个进程；不同文件、网络文件系统、多主机不在保证内。请求占用到原请求期限自动失效，过期持有者不能保存。重放保留原生成用量，额外`replay_usage`记录重放开销；缓存是提交前快照，`trace_status=unknown`及`usage_scope=through_generation_before_storage`不伪称最终日志或收尾耗时已知。请求键不是身份认证；F03尚未完成。

2026-10-21第21–22批资料审校：剩余16轮已逐页核对，当前**39轮source_checked、6轮needs_business_review、1轮behavior_only，0轮未审校**；不是全部业务批准。原0/4/43不变，18/22/24新增专业/业务待确认。修改前后快照、摘录、页码和案例指纹见`backend/eval/reviews/batch21-final/`及`batch22/`；具体待决问题见batch22/README.md。未修改PDF、未验证医疗有效性或产品性能。

第23批（2026-10-21）：评估支持绑定数据集哈希的选择清单和交错重复；可在原成对命令增加 --selection backend/eval/selection.proposed.json。固定资产离线预检通过，报告目录backend/eval/reports/batch23-preflight/bd964325430e4129bd7f0bbae288946a。完整离线回归232项通过（39.136秒）；未执行真实问答。独立裁判新增参考答案条件核对、单独调用/Token/延迟/失败统计；引用ID有效、执行成功与语义/复杂任务完成分列，后两项未经审阅保持未知。覆盖缺口及44次问答、440调用提案见backend/eval/SCENARIO_REVIEW.md。

部署本地改动见[DEPLOYMENT.md](DEPLOYMENT.md)：构建默认排除运行数据；前端构建时安装依赖。API新增身份、会话归属、管理员上传/评估和保守调用配额；默认local仅接受回环连接，Compose要求required认证。Docker尚不可用，镜像与容器验收受阻。用户本窗口已明确“仅继续本地工作，暂不外发”。

## 技术栈

- **后端**: Python + FastAPI
- **RAG 框架**: LangChain
- **Agent 编排**: LangGraph（有界检索、追问、证据校验）
- **向量数据库**: ChromaDB
- **Embedding**: BAAI/bge-small-zh
- **Reranker**: BAAI/bge-reranker-base
- **大模型**: DeepSeek API（兼容 OpenAI 接口）
- **对话存储**: SQLite（零依赖，无需额外服务）
- **前端**: Streamlit

## 系统架构

```
用户 → Streamlit 前端 → FastAPI 后端
                           ├── 文档上传 → PDF/DOCX 解析 → 文本切片 → Embedding → ChromaDB
                           ├── 智能问答 → Query Rewrite → 向量检索 → Reranker → LLM 生成
                           └── 效果评估 → 检索指标 + 生成质量（LLM-as-Judge）
```

## 快速开始

### 1. 安装依赖

```bash
conda create -n rag python=3.11 -y
conda activate rag
pip install -r requirements.txt
```

### 2. 配置环境变量

复制并编辑 `.env` 文件：

```bash
copy .env.example .env
```

填入你的 DeepSeek API Key：

```
DEEPSEEK_API_KEY=sk-xxxxxxxx
```

### 3. 启动后端

首次运行先显式建立索引，后端启动不会自动索引：

```bash
python -m scripts.reindex --collection knowledge_base_v2
```

默认读取 `knowledge/` 根目录的 PDF/DOCX，不扫描历史上传归档。也可以通过前端上传。相同文件名代表同一逻辑文档，内容更新会替换该文档的可检索版本；原始上传文件保留在 `knowledge/uploads/`。

最后成功索引的修订生效，系统不会自动根据政策生效日期选择版本。产品、型号、版本等元数据变化也会创建新修订。写入或删除失败时尝试用保存的向量恢复旧版本；进程崩溃或恢复时再次发生存储故障不在此恢复保证内，需要检查并重新索引该文档。

```bash
uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload
```

### 4. 启动前端

```bash
streamlit run frontend/app.py --server.port 8501
```

访问 `http://localhost:8501` 即可使用。

### 5. 运行评估

```bash
python -m backend.eval.evaluate
```

或通过 API 触发：`POST http://localhost:8000/api/eval/`

在相同模型、文档和索引下分别运行：

```bash
python -m backend.eval.evaluate --mode classic
python -m backend.eval.evaluate --mode agentic
```

报告分别保存为 `backend/eval/reports/<mode>-<run_id>.json`，不覆盖之前的报告。`--no-judge` 跳过模型裁判，但问答仍会调用模型。API 支持 `?mode=agentic&judge=false`。评估会话使用临时 SQLite，与实际用户历史隔离；报告保留问答和证据，按业务数据管理访问和保留期限。

Hit Rate / MRR 默认为文档级，按首次出现顺序去重；可以在案例中填写 `expected_document_ids` 代替文件名，片段级使用 `expected_chunk_ids`，旧索引带随机前缀的来源需显式修正测试集映射。问答耗时和裁判耗时分别记录，未取得的 Token 用量为 `null`。`citation_id_validity` 仅检查引用 ID 存在，语义正确性仍需人工抽查。

当前报告格式为第 4 版（`report_schema_version=4`），保留第 2 版的检索口径：`retrieval_batches` 保存每次搜索/相邻补全返回的顺序，Hit Rate / MRR 仅按搜索调用先后拼接、首次出现去重；这衡量累计发现顺序，不是单次搜索的融合排名。相邻补全不计入搜索命中，`context_hit_rate` 则检查最终上下文。忠实度和引用 ID 检查均使用实际最终上下文。沿用第 3 版的未标注关键词记为 `null`、`scored_counts` 及稳定 ID 精确匹配规则，文件名仍兼容路径规范化。第 4 版增加行为指标、预期/实际行为字段及 `scored_samples`（`案例索引:轮次索引`，均从 0 开始）。旧报告应按新口径重跑，不能直接混用。

报告的 `baseline` 保存运行前后的配置、代码、依赖和实际索引指纹。索引指纹覆盖片段正文、元数据和向量，并列出文档 ID、修订和内容哈希；不会将 API Key、绝对配置路径或正文写进指纹清单。知识库目录的文件并不等于当前生效索引，因此不会用文件夹哈希替代索引指纹。

```bash
python -m backend.eval.compare backend/eval/reports/classic-<run_id>.json backend/eval/reports/agentic-<run_id>.json
```

对比命令要求两份第 4 版报告具有相同数据集、配置、代码、依赖和索引指纹。条件不符时列出原因并返回退出码 2；符合时返回指标差值（agentic 减 classic），不自动宣称质量验收通过。每项指标还要求评分数量与有效样本标识一致；即使数量相同，评分成功的案例/轮次不同也不计算该指标差值，而在 `metric_warnings` 中记录原因。`comparable=true` 仅表示运行输入可比，不表示每项指标都能计算差值。索引缺失、为空、元数据不完整或读取失败时仍保存评估报告，但 `comparison_ready=false`。检测到运行前后变化时同样标记不可直接对比。

这些指纹是运行前后快照，不是整段评估的数据库隔离事务；中途修改后又恢复原状可能无法检测。正式对比期间应暂停上传/重建，固定本地模型权重；远程模型别名背后的服务版本也不由本项目冻结。

裁判只接受 0、0.5、1；非法文字、越界数字、NaN/Infinity 均作为评分失败，分数置为 `null`，错误类型写入 `judge_errors`，不会当作回答得 0 分。

多轮案例使用 `{"turns": [{"question": "手表续航多久？"}, {"question": "那怎么充电？", "expected_status": "answered"}]}`；同一案例共享会话，不同案例隔离。

### 6. 日志保留与手动清理

日志写入 `TRACE_DIR`（默认 `./logs/traces`），目前不自动清理。以下 PowerShell 命令默认只列出超过 30 天的候选文件、数量和字节数，不读取或输出日志正文：

```powershell
& D:\software\anaconda\envs\rag\python.exe -m scripts.cleanup_traces --directory ./logs/traces --keep-days 30
```

核对目录和预览后，由运维显式执行：

```powershell
& D:\software\anaconda\envs\rag\python.exe -m scripts.cleanup_traces --directory ./logs/traces --keep-days 30 --apply
```

`--directory` 必填；工具不加载 `.env`，自定义 `TRACE_DIR` 时须传入对应目录。目录不存在则报错且不创建。保留期必须为有限正数（可用小数天），以文件修改时间严格早于截止时刻为删除条件，恰好处于边界的文件保留。复制日志导致修改时间改变时，保留期也随之改变。

仅扫描顶层名称为 32 位小写十六进制 trace ID 的 `.json` 普通文件；不递归，不清理 `.tmp`、评估报告、会话数据库或其他命名的文件。拒绝目录及祖先中的符号链接/Windows junction，跳过链接文件。异常退出留下的 `.tmp` 需另行人工检查，避免误删仍在写入的文件。

`--apply` 会重新扫描并先输出本次预览，再仅删除该次候选中身份、大小和时间戳未改变的文件；此前单独运行的预览不是冻结清单。新增文件留待下次，变动/消失文件计入 `skipped`，失败项只记录文件名与异常类型。退出码：0 表示完成（可能有跳过项），1 表示存在逐文件删除错误，2 表示参数、目录或扫描/目录复查失败；出现错误前已删除的文件不会回滚。

该工具不是原子文件系统事务，应仅用于可信运维控制的日志目录，不能防御最终检查与删除之间的恶意目录替换。30 天为可调整的操作默认值，业务保留期限、访问控制和脱敏规则仍需确认；本批没有删除现有日志，也未设置后台定时清理。

### 7. 配置、验证与回滚

完整配置示例见 `.env.example`。`RAG_MODE=classic|agentic` 控制流程；`COLLECTION_NAME` 控制索引。默认检索最多 3 轮、8 次工具调用、10 次模型调用，请求处理预算 90 秒。`MAX_CONTEXT_TOKENS` 当前用于限制证据序列化的 UTF-8 字节预算，不是整个模型输入的精确 Token 计数；历史另受 `MAX_HISTORY_CHARS` 限制。

配置在导入时校验：调用数、检索数量与容量须为正整数；超时须为有限数字且至少 0.001 秒；`CHUNK_OVERLAP` 可为 0，但必须小于 `CHUNK_SIZE`；`RERANK_FINAL_K` 不得大于 `RETRIEVAL_TOP_K`。模型名/关键路径不能为空，接口地址须为无账号密码、查询串或片段的 HTTP(S) URL。错误仅指出配置项，不回显原始值。API Key 是否可用仍需真实调用验证。

`MAX_LLM_INPUT_BYTES=64000` 在统一异步问答模型入口检查完整消息及 JSON 输出格式的序列化字节数，覆盖提示词、历史、当前问题、schema、证据和重试提示。超限返回 `insufficient_evidence / input_budget`，不会调用模型或静默截断资料。该值是应用消息的 UTF-8 字节上限，不是提供商实际 Token 计数或完整网络请求大小。生成输出上限由 `LLM_MAX_OUTPUT_TOKENS=1800` 控制；独立评估裁判和旧同步改写辅助函数不属于该入口。

会话读取、最终保存和日志写入共用请求剩余时间，单次读写额外受 `STORAGE_TIMEOUT_SECONDS=5` 限制，日志受 `TRACE_TIMEOUT_SECONDS=1` 限制。超时会发出取消信号，SQLite 在写入和提交前检查期限，未提交事务回滚。已经开始的系统磁盘调用不能强行终止，因此 `storage_timeout` 表示保存结果未确认，不承诺所有情况下均未写入。日志使用临时文件发布，失败不撤销已保存回答；响应通过 `trace_status=written|timeout|error|skipped_deadline` 表明记录结果。响应耗时包含等待收尾的时间，日志内的耗时快照不包含日志自身写入。

```bash
python -m unittest discover -s tests -v
python -m pip check
```

本地模型暂不可用时，可运行明确限定范围的检查：

```bash
python -m scripts.test_lightweight
```

该命令运行 Agent、会话基础、评估契约与行为、错误处理、前端、预算和日志保留测试，不导入执行索引测试方法；完整回归仍使用上方 `unittest discover` 命令。

2026-09-21 第 3 批完成后，在现有 Python 3.11 `rag` 环境全套 **40 项测试通过**。覆盖真实 Chroma 去重、修订、异常恢复、过滤、collection 切换、PDF/DOCX 上传链路，以及独立进程从磁盘重开索引并核对片段、元数据和向量；之前的依赖一致性检查也已通过。测试向量为本地确定性数据，不衡量 BGE 检索质量，也不代表崩溃恢复、真实模型、新环境安装或 Docker 验收；依赖暂未锁定。各批历史记录见实施清单。

`MAX_DOCUMENT_CONTEXT_CHARS` 限制单次相邻补全字符数（默认 2000），超限时跳过整个片段，避免截断条款。示例 PDF 生成脚本另需 `pip install fpdf2`，正常运行不需要重新生成现有资料。

此次修订 ID 算法升级会在下次显式索引时更换片段 ID；已有索引仍可读取，但绑定旧 `expected_chunk_ids` 的评估案例需要同步更新。默认 collection 名称保持 `knowledge_base_v2`。

切换前记录原 `COLLECTION_NAME`，备份会话数据库（停止服务后复制 `database/chat_history.db`）。新索引使用独立 collection；回滚时将 `RAG_MODE` 改回 `classic`、`COLLECTION_NAME` 改回记录的旧名称并重启后端。不要删除旧 collection 或原始资料。Docker Compose 前端通过 `API_URL=http://backend:8000` 连接后端。

### 8. 模型预检与小规模真实接口检查

默认预检只读取模型配置并检查本地目录/Hugging Face 快照，不调用模型、不下载权重。兼容 `SENTENCE_TRANSFORMERS_HOME` 自定义缓存位置；目录/快照存在仅表明有缓存入口，**不证明权重完整或推理成功**：

```powershell
& D:\software\anaconda\envs\rag\python.exe -m backend.eval.model_probe
```

显式添加 `--live-llm` 后，使用当前 `.env` 配置的服务发送固定合成问题与证据，复用生产提示词、StructuredModel 和四类 schema；不发送业务 PDF、会话历史或用户问题，不访问 Chroma：

```powershell
& D:\software\anaconda\envs\rag\python.exe -m backend.eval.model_probe --live-llm --report-dir backend/eval/reports
```

检查 Plan 是否选择检索、Assessment 是否判断合成证据充分、Draft 是否使用真实测试片段 ID 并包含预期事实、Verdict 是否确认支持。最多 4 个阶段、每阶段最多 2 次 JSON 尝试；网络故障不自动重试。等待时限取请求配置与 90 秒的较小值，并遵守现有模型调用/输入预算；同步导入和底层系统调用不承诺硬实时中断。更小的项目预算可能让探针提前结束，这不必然意味着模型不支持 JSON。

未加 `--live-llm` 时，正常完成检查返回 0，即使缓存缺失也只报告 `cache_missing`；应阅读 `preflight`。启用真实检查后，只有四阶段通过才返回 0，检查失败返回 2。报告只记录状态、统计和异常类型链，不输出密钥、端点原文、原始模型输出或异常消息；`--report-dir` 可选，指定后按 `model-probe-<run_id>.json` 新建文件，不覆盖评估报告。此类报告不是 classic/agentic 对比报告。

第 11 批实测：沙箱内首次连接失败；获准沙箱外重试后，当前 `deepseek-chat` 接口四阶段通过，共 4 次调用、约 4.36 秒、提供商返回总用量 2,136 tokens。结果仅代表这次小规模结构化输出兼容性，不代表模型别名背后的版本被固定，也不验证原生工具调用或业务问答质量。当时两个 BGE 模型均为 `cache_missing`；第 12 批新增独立目录的固定权重验收，见下节。

### 9. 固定 BGE 权重与离线验收索引

版本清单为 [local_models.json](backend/eval/local_models.json)，来源为 BAAI 的官方 Hugging Face 仓库；不自动将现有 Embedding 换成 v1.5：

| 用途 | 官方模型与固定 revision | 本批文件 |
| --- | --- | --- |
| Embedding | [BAAI/bge-small-zh](https://huggingface.co/BAAI/bge-small-zh/tree/1d2363c5de6ce9ba9c890c8e23a4c72dce540ca8) / `1d2363c5de6ce9ba9c890c8e23a4c72dce540ca8` | 官方 `pytorch_model.bin` 及配置/分词文件 |
| Reranker | [BAAI/bge-reranker-base](https://huggingface.co/BAAI/bge-reranker-base/tree/2cfc18c9415c912f9d8155881c133215df768a70) / `2cfc18c9415c912f9d8155881c133215df768a70` | 官方 `model.safetensors` 及配置/分词文件，不下载重复 bin/ONNX |

18 个文件共 **1,230,830,006 字节**（约 1.23 GB）。大文件核对上游 LFS SHA-256，小文件核对 Git blob 哈希（包含 Git 对象头）；报告另记录所有文件的 SHA-256。清单固定的是下载时官方元数据，哈希一致不代替模型质量或发行方代码安全审计。

默认命令只读检查，不加载 `.env`、模型或正式索引，不联网、不创建缺失的权重目录；文件缺失/大小或哈希不符返回 2，全部验证通过返回 0：

```powershell
& D:\software\anaconda\envs\rag\python.exe -m scripts.prepare_local_models --root .tmp/bge-models --report-dir backend/eval/reports
```

首次需要下载时显式执行（网络受限环境按权限流程批准）：

```powershell
$env:HF_HUB_DISABLE_XET='1'
$env:HF_HUB_DISABLE_PROGRESS_BARS='1'
$env:HF_HUB_DOWNLOAD_TIMEOUT='60'
& D:\software\anaconda\envs\rag\python.exe -m scripts.prepare_local_models --root .tmp/bge-models --download --report-dir backend/eval/reports
```

下载固定使用 `https://huggingface.co` 和 `token=False`，不采用项目镜像默认值，不发送私有 token。已验证文件不重复下载，损坏文件不覆盖；网络失败停止当前下载批次，已完成文件保留，Hub 临时文件是否续传由库决定。拒绝符号链接/junction 和清单之外的模型文件（Hub `.cache` 元数据除外），防止未核对的其他权重改变加载结果。本批针对 Hub 1.32.0 追加 UUID 后临时路径超过 260 字符的情况使用标准 Windows 长路径表示，没有改变系统策略或已安装依赖。

以下命令须在新的 Python 进程运行，校验权重后强制离线，复用生产 Embedding/Reranker 加载器；每次都创建新 UUID 子目录，不复用或覆盖已有索引：

```powershell
& D:\software\anaconda\envs\rag\python.exe -m backend.eval.local_acceptance --model-root .tmp/bge-models --output-root .tmp/bge-acceptance --knowledge-dir knowledge
```

不传 `--knowledge-dir` 只运行合成推理与两条合成资料的持久化检索检查。传入后只读处理该目录顶层 PDF/DOCX，不扫描归档上传；业务和合成资料分别进入独立 collection。进程内覆盖 `PERSIST_DIR`、`COLLECTION_NAME`、历史/日志路径及模型路径，`.env` 不变，不调用远程 LLM、不写真实会话。缺失/未验证权重在导入模型和项目配置前停止。

第 12 批实测约 **27.28 秒**：Embedding 输出 **512 维**有限归一化向量；相关/无关合成资料的余弦相似度约 0.8990/0.6487，Reranker 输出约 0.99925/0.00003736，相关资料排序更高。业务索引为 **13 份 PDF、39 个片段**；续航问题以候选 5 / 返回 3 做检索冒烟检查，不等于默认候选 50 / 返回 5 的完整评估。独立进程重开后，合成与业务 collection 的文本、元数据、向量指纹均一致；运行前后权重哈希一致。

本次目录为 `.tmp/bge-acceptance/d8b3ec774014450eb4d5cda8c257c944/chroma`，业务 collection 为 `acceptance_d8b3ec774014450eb4d5cda8c257c944`。验收报告在该 UUID 目录，并另保留到 [local-model-acceptance-d8b3ec774014450eb4d5cda8c257c944.json](backend/eval/reports/local-model-acceptance-d8b3ec774014450eb4d5cda8c257c944.json)。固定文件校验报告与失败下载记录保存在 `backend/eval/reports/local-model-files-*.json`，均不覆盖，且不是第 4 版问答评估对比报告。

后续对照须保留本地权重和上述目录，两个模式使用相同本地模型路径、collection、检索参数、数据集与审校口径；先重新校验权重及索引指纹，再用隔离的会话/日志目录运行。不要仅修改 `COLLECTION_NAME` 后沿用正式 `PERSIST_DIR`。`.tmp` 当前承载验收资产，不应在尚需对照时清理；本批没有把它们部署为生产默认。

边界：合成排序、文件完整和检索可运行均不代表业务答案质量，重排分数不是正确率；文件/索引验证是快照，不是隔离事务，验收期间不要并发修改资料或权重。CPU 加载、推理和建库无硬时限保证（子进程重开等待上限 60 秒）。真实 classic/agentic 对照、全部参考答案审校、依赖锁定/干净环境复现和生产迁移仍未完成。

### 10. 固定资产的小规模 classic/agentic 对照

新增入口 `backend.eval.paired` 在第 12 批验收资产上运行，不重建索引。默认只核验权重、13 份输入 PDF、来源清单及实际索引指纹，并创建独立报告目录与测试子集；不加载推理模型或调用 LLM：

```powershell
& D:\software\anaconda\envs\rag\python.exe -m backend.eval.paired --model-root .tmp/bge-models --acceptance-report backend/eval/reports/local-model-acceptance-d8b3ec774014450eb4d5cda8c257c944.json --index-dir .tmp/bge-acceptance/d8b3ec774014450eb4d5cda8c257c944/chroma
```

真实对照在同一命令末尾添加 `--live`。它会将选定问题、检索到的业务文本和本次隔离会话历史发往当前配置 LLM；历史批次的授权不代表当前窗口授权。不读取原有真实会话，`.env` 和正式索引不变。`--output-root` 默认 `backend/eval/reports/paired`，每次新建 UUID 子目录，失败记录不覆盖。

固定子集为主数据集的零起始案例 **1、2、3、41、42、44，共 6 案例、7 轮**：拆机排除免费保修、保外收费、SmartWatch X1 保修期限、问候、保外换屏价格与运费、续航后续接换屏问题。保留完整两轮历史及全部原标注，记录子集到原案例的映射；每轮必须已有 source_checked 或 behavior_only 来源记录。局部来源核对不等于业务批准，未覆盖案例不据此视为通过。

两模式共用相同固定本地权重、collection、默认检索配置和预算。先用合成文本预热本地模型，单独记录预热耗时，然后按 classic → agentic 顺序执行；报告中的问答延迟不含预热、资产哈希检查或额外裁判时间。每种模式使用独立临时会话，日志写入本次 UUID 目录。关闭额外 LLM 裁判，faithfulness/answer_relevance 保持 null，该历史运行的expected_answer仅供人工审阅；第23批独立评估裁判已能对照参考条件评分，成对入口仍关闭裁判。

每个模式运行前后重新核对权重、输入 PDF、原数据集、来源清单、子集、实际索引及配置/环境/代码指纹；变化则停止成对比较，已落盘单模式报告保留。指纹检查是快照而非事务，期间不要同时修改资产。成对报告 `paired-evaluation-<run_id>.json` 引用两个原第 4 版评估报告；其中 `comparison.comparable=true` 只表示输入可比，**不是质量通过**。`completed_with_errors` 表示存在错误轮次或不满足可比条件。CLI 预检通过/无执行错误且可比返回 0，其他返回 2；返回 0 仍不能代替逐轮语义审校。

外部模型为服务别名，未固定提供商内部版本；只有一次、固定顺序的小样本运行，无法排除缓存、网络波动和生成随机性。后续应在审校后扩充追问/证据不足/歧义场景及重复交错运行，才能判断质量与时延差异。权重哈希由成对入口额外核对，单独运行旧 `evaluate`/`compare` 命令不会自动具备此层资产验证。

第 13 批真实结果：获用户明确外发批准后，两种模式各 7 轮均无执行错误，成对资产检查通过。来源 Hit Rate 均为 1.0（6 轮）；MRR 为 classic 0.917、agentic 1.0。6 轮有行为标注的样本中，联合行为为 0/6 和 6/6，主要差异是 classic 不返回结构化引用且问候仍检索；该指标不能解读为 classic 所有答案错误或 agentic 语义全部正确。

| 本次观测 | classic | agentic |
| --- | --- | --- |
| 平均问答耗时 | 9.26 秒 | 19.59 秒 |
| P95（本次只有 7 轮，等于最大值） | 10.33 秒 | 26.58 秒 |
| LLM 调用总数 | 14 | 25 |
| Token 总量 | 13,617 | 45,494 |

逐轮审阅发现两模式都在未明确型号的收费问题中列出了 X1 具体价格而未说明适用范围；classic 多轮运费回答还把资料占位电话当作联系号码展示；agentic 有未被询问的进水政策/固件版本条款扩展。这些均作为待修问题记录，未据行为满分切换默认模式。完整观察、证据位置和报告链接见 [本次审阅记录](backend/eval/reports/paired/a2ad219ec6dc44769d08169eca7dd29c/review.md)。首次沙箱连接失败的两模式报告保留在 `paired/34754415bd3846b2895b4d125cfae142`，不作为质量基线。

### 11. 回答范围与占位电话保护

第 14 批为 classic/agentic 增加共用回答规则：型号以用户本轮或已确认历史为准，不因检索到某型号资料就认定用户持有该型号；通用收费问题先解释计费结构，具体报价须在正文明确适用型号及条件。只保留当前问题所需内容与必要限制，避免额外罗列进水争议条款或在固件未知时引入版本续航增量。Agentic 的模型校验也检查这些适用性与范围问题；这部分仍依赖模型判断，不提供确定性语义保证。

对常见 400/800 电话、中国大陆手机号和区号座机中的连续 `XX`、`**`、`??` 占位串增加程序检查，兼容常见全角字符和横线。命中后不能直接作为正常答案返回：两模式均最多重新生成一次，先通过此检查才进入模型支持性判断。仍不合格时返回 `insufficient_evidence / validation_failed`。修复受原模型调用、输入字节和时间预算约束；预算可能更早结束，网络故障不额外重试。电话规则本身不额外调用模型；第 15 批 classic 新增的语义校验会增加调用，见下方说明。

引用摘要中的已匹配占位电话替换为 `[占位电话，非有效联系方式]`，然后按原长度上限截取；原始证据、片段 ID、索引以及供调试/审阅的 evidence 文本不改动。因此展示摘要可能含明确的编辑标记，不应视为逐字原文。原始业务文件中的占位内容仍需业务补全。

电话检查是窄范围格式规则，不覆盖任意国家号码、邮箱、地址、所有脱敏方式，也不验证纯数字电话是否真实可拨打。不能把“没有命中规则”当作联系方式已验证。型号与相关性修复仍须结合实际回答审阅；未改变 `RAG_MODE=classic` 默认。

两模式的调试返回与评估明细提供 `validation_feedback`，记录程序检查或模型校验的问题摘要及第几次修复，用于诊断 `validation_failed`；这不是模型内部推理过程。普通 API 不返回此字段，默认 trace 只记录 `issue_source` / `issue_count`，不增加校验问题正文。评估报告本来包含问题和证据，现在还包含这些可能涉及业务内容的摘要，应与报告一起管理。

第 14 批首次完整回归曾有 1 项 Chroma `InternalError: Error finding id`，165 项通过、1 项错误。独立索引专项 13 项及当批最终完整回归 167 项均通过；未添加索引自动重试、未跳过测试。该错误未复现，原因尚未确认，不是此前的 DLL 拦截，原始失败记录保留在实施清单。

第 14 批最终代码的同组真实复测中，两模式各 7 轮全部 answered；agentic 的通用收费首稿越界报价被模型校验拦下，一次修复后只保留通用费项与资料范围说明。当批保修期限/续航/运费回答未再附带进水示例、固件增量或快递推荐。**classic 当时仍列出未明确适用型号的价格，第 14 批未解决该问题；后续处理见第 15 批。** 两模式正文未输出占位电话，但真实调用未触发程序电话修复；该路径由专项注入测试覆盖。

本次平均问答耗时 classic 9.09 秒、agentic 18.57 秒，LLM 调用总量 14 / 27，Token 总量 16,112 / 61,824。只有 7 轮、固定顺序一次运行，不能据此宣称统计改善。最终报告和逐轮边界见 [第 14 批复测审阅](backend/eval/reports/paired/63b4bb0e59c2411eba99b35fe858ca58/review.md)。中间版本曾在通用收费问题上 validation_failed，原始记录及独立诊断保留，不用最终结果覆盖；不同代码指纹的报告不直接对比。

### 12. classic 语义校验与有限修复

第 15 批让 classic 在生成后使用生产 `StructuredModel` / `ClassicVerdict` 检查答案。输入包括原始问题、保留角色的历史、实际上下文和待检查答案；检索改写不作为用户型号确认依据。四个必填严格布尔字段分别检查事实支持、型号/范围、追问必要性、责任依据，由程序汇总；任意 false 或非空 issues 都不放行，缺字段/字符串布尔值会按无效 JSON 处理。例如不能仅由“不含运费”推出用户无条件承担运费。

原有改写阶段改用 `ClassicRewrite`，在检索前按用户问题和角色历史输出 `general_fees` / `specific_price` / `other`。通用收费结构分支禁止答案包含可识别的数字金额，原稿与修复稿均检查；具体价格问题仍可给有依据且限定型号的报价。该检查不包含固定业务型号或价格，也不增加调用；意图分类仍由模型判断，金额格式规则不覆盖所有中文大写金额或省略货币单位的写法，不能解释为全面语义保证。

语义拒绝与占位电话失败共享一次修复额度，修复稿重新检查；两次仍不合格返回 `validation_failed`，校验连接失败/超时/无效 JSON 按现有错误分类结束，不放行未校验草稿。只保存最终答案或受控退出说明，修复前正文不写入会话。

正常路径模型调用由 2 次变为 3 次（改写、生成、校验）；语义修复路径最多 5 次，结构化 JSON 无效时每阶段最多两次尝试，全部仍受总调用、输入字节和时间预算限制。classic 继续只检索一轮，仍无结构化逐条引用；必要追问文本暂沿用 classic 的 answered 返回约定，没有新增 agentic 的 pending 状态流程。

新增 21 项脚本化专项测试和最终完整回归 188 项通过，不能据模拟校验结果宣称模型语义准确；同组真实对照结果另行记录。默认仍为 classic，历史报告保留，新代码指纹下不能直接混算旧基线。

最终同组真实对照两模式各 7 轮 answered，零执行 error，运行前后资产/代码/配置核验一致。classic 通用收费首稿数字金额被程序检查拒绝，修复后仅保留费项说明；多轮运费责任扩大被模型检查修复，明确型号的299元报价正常保留。本次最终答案未出现该通用价目表、多余型号追问或运费责任扩大；单次小样本不能证明长期稳定。

本次 classic / agentic 平均耗时 **10.03 / 17.94 秒**，模型调用总量 **24 / 25**，提供商 Token **45,107 / 55,251**。详情见 [第 15 批最终复测审阅](backend/eval/reports/paired/4a07b01bd06b4589b3a38e41b7d6b460/review.md)。前两版分别漏检了追问/运费责任及修复后价目表，反例报告保留；它们与最终版代码不同，不作为最终代码重复试验。三版合计151次模型调用、309,282 Tokens，成本不能只看最后一次。

## API 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/upload/` | 上传文档并建立索引 |
| POST | `/api/chat/` | 智能问答 |
| POST | `/api/eval/` | 运行 RAG 评估 |
| GET  | `/` | 健康检查 |

启动后访问 `http://localhost:8000/docs` 查看 Swagger 文档。

聊天调用方应检查 `status`：`answered`、`needs_clarification`、`insufficient_evidence` 或 `error`。执行故障通过 `exit_reason` 区分：`model_error` / `model_timeout` / `model_output_error`、`retrieval_error` / `retrieval_timeout`、`storage_error`、`request_timeout`、`internal_error`；响应不包含上游异常原文。JSON 解析/字段校验最多尝试两次，均计入调用预算；网络故障不自动重试。未取得完整模型用量时 `total_tokens=null`。

会话读写等待超限返回 `storage_timeout`。`usage.max_input_bytes` 记录本次运行遇到的最大模型消息字节数（含被预算拒绝的输入），不等同实际计费用量。

前端在响应进入历史前校验回答、引用、会话 ID 与统计字段，非法响应显示受控错误；重新提问仍可继续。Streamlit rerun 保留回答对象中的引用和状态，新建会话会更新 ID 并清空当前消息。

## RAG 评估体系

### 检索指标

| 指标 | 说明 |
|------|------|
| **Hit Rate** | 检索结果中是否包含正确来源文档 |
| **MRR** (Mean Reciprocal Rank) | 正确文档在检索结果中的排名质量 |

### 生成质量指标（LLM-as-Judge）

| 指标 | 说明 |
|------|------|
| **Faithfulness** | 回答是否忠实于参考资料，不包含编造信息 |
| **Answer Relevance** | 回答是否准确回答了用户问题 |
| **Keyword Coverage** | 答案中是否包含期望的关键信息 |

### 评估数据集

编辑 `backend/eval/dataset.json` 添加测试用例：

文件顶层须为包含 1–1000 个案例的数组；以下为其中一条。多轮案例只能使用 `turns`，包含 1–20 轮；每轮问题为 1–4000 字符。来源、ID、关键词须为字符串列表，未知字段、重复 JSON 字段、非法状态和 NaN 等值在运行任何案例前拒绝。`expected_sources` 与 `expected_document_ids` 二选一；片段期望可另外用 `expected_chunk_ids`。未提供标注的指标保持未评分。

每轮可增加 `expected_status`、`expected_retrieval`、`expected_citations`。后两项只接受 JSON 布尔值 `true/false`（字符串或 0/1 会被拒绝）；缺失或 `null` 表示未标注。示例：`{"question":"你好","expected_status":"answered","expected_retrieval":false,"expected_citations":false}`。标注不是给模型的提示，只用于响应后的评分；多轮案例需逐轮标注。第 9 批按项目 PDF 局部修正参考答案并增加行为标签，其余案例没有批量推定标签。明确要求引用的案例会暴露 classic 不返回细粒度引用的差异，不按运行模式修改期望以提高分数。

| 明细指标（汇总键加 `avg_`） | 评分口径 |
| --- | --- |
| `status_correct` | 在有状态标注的轮次中，实际状态是否等于预期 |
| `retrieval_behavior_correct` | `usage.tool_calls > 0` 是否符合预期；包含知识搜索/相邻读取的调用尝试，失败也计入，不等于检索成功 |
| `citation_presence_correct` | 返回的 `citations` 列表是否非空符合预期；不衡量 ID 有效性或语义支持 |
| `clarification_status_correct` | 仅预期为 `needs_clarification` 的轮次是否返回该状态，属于状态召回口径 |
| `insufficient_evidence_status_correct` | 仅预期为 `insufficient_evidence` 的轮次是否返回该状态，属于状态召回口径 |
| `behavior_correct` | 同一轮已提供的状态、检索、引用有无标注是否全部满足；未标注或所需观测缺失时为 `null` |

行为指标按轮次取平均，并报告有效评分数量与样本标识。没有追问/证据不足标注时，对应汇总保持 `null`，不默认满分；遗漏的行为观测也不按“未调用”处理。错误案例若预期就是 `error` 可以行为评分通过，但仍计入 `failure_rate`。这些指标不等于多轮整体成功率、复杂问题完成率或业务答案正确率；未标注轮次不参与行为评分，引用语义和追问内容仍需审校。

### 必要证据覆盖

Hit Rate 继续表示任一期望来源命中。需要同时核对多份资料时，可为每轮显式填写 `required_evidence_groups`：**组间全部需要，组内任一来源可替代**。例如同时需要保修依据和收费依据：

```json
{
  "question": "这个问题需要同时核对保修条件和维修费用",
  "required_evidence_groups": [
    {"kind": "source", "any_of": ["售后政策.pdf"]},
    {"kind": "source", "any_of": ["维修手册.pdf"]}
  ]
}
```

`kind` 支持 `source`、`document_id`、`chunk_id`。文件名忽略路径前缀和大小写；稳定 ID 精确匹配。最多 20 组，每组 1–20 个非空字符串；非法类型、未知字段、组内完全重复的候选及完全相同的组在调用模型前拒绝。省略或空列表表示未标注，不会自动把既有 `expected_sources` 全部当作必需来源。

| 明细指标（汇总键加 `avg_`） | 口径 |
| --- | --- |
| `search_requirement_coverage` | 累计搜索结果满足的组数 / 总组数，不含相邻补全 |
| `context_requirement_coverage` | 最终上下文满足的组数 / 总组数，包含实际保留的相邻补全 |
| `search_requirements_complete` | 累计搜索是否满足全部组，1 或 0 |
| `context_requirements_complete` | 最终上下文是否满足全部组，1 或 0 |

未标注时为 `null`；已标注但没有检索结果时为 0。汇总按已标注轮次取平均，每轮权重相同，并保留 `scored_counts`、`scored_samples`；报告明细 `requirement_matches` 列出每组在搜索和上下文中匹配的标识。第 4 版报告以兼容方式新增这些字段，旧指标含义不变；新旧代码/数据集指纹不同仍不能直接比较。

第 10 批仅为已记录依据的两轮添加该标注：进水综合案例要求保修政策、维修手册、产品说明书三类来源；典型续航案例允许 FAQ 或产品说明书任一来源。来源存在不代表所需条款真的被取出，也不证明答案正确。需精确到片段时，应在冻结索引后标注 `chunk_id`；同文档不同页的价格和运费不能仅靠文档名覆盖来判定齐全。

```json
{
  "question": "智能手表进水了还能保修吗？",
  "expected_answer": "进水设备需要检测，在一年保修期内且确认为非人为因素时可免费维修；人为损坏或超出保修期需收费。",
  "expected_sources": ["售后政策.pdf"],
  "keywords": ["进水", "保修", "检测"]
}
```

### 参考答案的来源核对

当前数据集包含 **45 个案例、46 轮**。第 9 批增加问候、保外价格与运费、进水综合问题及两轮型号续接案例；修正“保修期内换屏一律免费”等遗漏条件的参考答案。维修手册总则要求人为损坏收费，价目表却简写“保修期内免费”，因此保留业务待确认记录，不自行确定保内人为损坏价格。

来源记录保存在 [dataset_review.json](backend/eval/dataset_review.json)，包含文件 SHA-256、从1开始的PDF页码、摘录、案例/轮次索引及核对说明。第16批新增20轮技术类核对后，共登记30轮：**26轮 `source_checked`、3轮 `needs_business_review`、1轮 `behavior_only`，另有16轮未审校**。`source_checked`仅表示文本依据核对，不代表业务负责人批准。健康、安全类问题尚未完成实质审校。

本批修正型号适用范围、NFC投屏Android 10+限制、官方充电器要求、固件更新条件及“最新版本”的文档时间边界等；保留原问题与行为标注，未将问题改简单以提高得分。具体20轮及前后快照见 [第16批审校记录](backend/eval/reviews/batch16/README.md)。新增样本没有调用真实LLM验收，旧报告保留，数据集/代码指纹变化后不能直接混算指标。

```powershell
& D:\software\anaconda\envs\rag\python.exe -m backend.eval.review
```

该命令不加载 `.env`、模型或正式索引，也不修改资料。它检查数据集/来源文件哈希、案例指纹、案例/轮次存在性、PDF页码和摘录；摘录比较忽略空白，诊断不输出正文。`consistent=true`/退出码0仅表示记录与文件一致，**允许仍有业务待确认或未审校案例**；结构错误、来源缺失、内容变化或摘录不符返回2。`recorded_review_counts`是一致性未必成立的登记数量；`unreviewed_positions`返回未登记案例/轮次索引。

自定义位置可传 `--dataset`、`--manifest`、`--knowledge-dir`。数据集哈希覆盖原始字节，格式调整也会使清单失效；应复核受影响记录后更新哈希，不要直接刷新哈希消除错误。每份文件各读取一次形成校验快照，但这不是跨文件隔离事务。此检查不比较正式 Chroma 索引，不能替代评估报告中的实际索引指纹。

当前清单为 `review_schema_version=2`，每条记录必填 `case_sha256`，绑定验证后的整个案例及全部标注；多轮中任何一轮变化会使该案例所有审校记录失效。只刷新数据集总哈希，仍会得到 `reviewed_case_changed`。JSON键顺序/序列化空白不影响案例内容指纹，但仍影响文件字节哈希。兼容读取第1版，输出 `case_binding_complete`说明是否每条都有案例绑定；第1版提供的绑定也会校验，不自动迁移或刷新。指纹不能证明语义审校已经完成，也不能防止人为同时刷新所有哈希。

`expected_answer` 当前用于报告记录和人工审校，尚未作为自动裁判的参考输入；`keyword_coverage` 只是字面命中，无法判断否定、保修条件和诊断是否正确。跨文档案例的 Hit Rate 仍是任一期望来源命中；第 10 批的必要证据覆盖另行检查来源/ID 是否齐全，仍不等于所有必要条款语义均已覆盖。本批没有据此宣称复杂问题或真实模型验收通过。

## 项目结构

```
enterprise_rag/
├── backend/
│   ├── main.py              # FastAPI 入口
│   ├── config.py            # 集中配置
│   ├── api/
│   │   ├── chat.py          # 聊天接口
│   │   ├── upload.py        # 文件上传接口
│   │   └── eval.py          # 评估接口
│   ├── document/
│   │   ├── loader.py        # PDF/DOCX 加载
│   │   └── splitter.py      # 文本切片
│   ├── embedding/
│   │   └── embedding.py     # Embedding 模型
│   ├── vector/
│   │   └── chroma.py        # ChromaDB 管理
│   ├── rag/
│   │   ├── retriever.py     # 检索 + Reranker
│   │   ├── prompt.py        # Prompt 模板
│   │   └── qa_chain.py      # 问答链（含 Query Rewrite + 多轮对话）
│   ├── eval/
│   │   ├── dataset.json     # 评估测试集
│   │   ├── metrics.py       # 评估指标实现
│   │   └── evaluate.py      # 评估运行器
│   └── utils/
│       └── response.py      # 统一返回格式
├── frontend/
│   └── app.py               # Streamlit 前端
├── knowledge/               # 知识库文档
├── database/                # ChromaDB + 会话历史持久化
├── Dockerfile               # 可选：容器化部署
├── docker-compose.yml       # 可选：一键部署
├── requirements.txt
└── .env
```

## 核心特性

- **Query Rewrite**: 用 LLM 将口语化问题改写为精确检索语句
- **Reranker 二次排序**: BGE Reranker 对检索结果重排序，提升准确率
- **多轮对话**: SQLite 存储会话历史，支持指代和上下文理解，无需额外数据库服务
- **安全上传**: 文件名校验、扩展名白名单、大小限制
- **RAG 评估**: 检索指标（Hit Rate / MRR）+ 生成质量（Faithfulness / Relevance），LLM-as-Judge 自动评分
