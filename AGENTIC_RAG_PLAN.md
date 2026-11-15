# 企业智能客服 Agentic RAG 改造实施清单

> 创建日期：2026-09-21  
> 2026-10-20 全项目复核：当前完整回归195项通过，来源清单和固定资产离线预检通过；新增核查结论、已复现缺陷及后续实施顺序见第13节。本次为检查与规划，未修复生产代码、未新增真实模型调用。以下第16批状态保留为历史记录。  
> 状态：分批实施中，最近核对日期 2026-09-22。第16批完整回归195项通过，包含全部13项索引测试。新增20轮技术类来源审校，累计26轮source_checked、3轮needs_business_review、1轮behavior_only，剩余16轮未审校；来源清单第2版绑定整个案例。第15批classic改进及7轮真实对照保留，本批未改变生产问答逻辑、未新增远程调用。新数据集/代码指纹不能与旧报告混算。完整业务质量验收/生产验收未完成，默认classic。Chroma历史单次错误与DLL拦截本批未复现，根因未确认。  
> 用途：后续按阶段修改代码、记录决策和核对验收结果。

## 1. 改造目标与范围

将当前固定的「问题改写 → 向量检索 → 重排 → 生成」流程，改为「理解问题 → 选择动作 → 检索 → 检查证据 → 按需补查或追问 → 有依据地回答」的闭环。

第一版采用单 Agent、受程序约束的状态图，复用 FastAPI、Streamlit、Chroma、Embedding、Reranker 和现有模型接口，建议使用 LangGraph 编排。无需为了此次改造更换向量数据库或引入多 Agent。

第一版必须具备：

- [ ] 结合历史理解指代和省略。
- [ ] 判断是否需要检索、追问或直接回复问候。
- [ ] 拆解跨文档问题，并检查各子问题的证据覆盖情况。
- [ ] 根据证据缺口调整查询并再次检索。
- [ ] 回答引用可定位到真实片段。
- [ ] 在证据不足、超时或达到预算时停止。
- [ ] 与旧流程进行同数据集对比，可通过配置切回旧流程。

后续扩展：订单、物流、工单等业务工具；生产环境身份认证与权限隔离。第一版不接入实际写操作，也不默认使用互联网内容回答企业政策问题。

## 2. 当前代码与需要修复的问题

| 文件 | 当前情况 | 目标修改 |
| --- | --- | --- |
| `backend/rag/qa_chain.py` | 改写问题时未传入历史；历史仅参与最终生成 | 先读历史，再补全问题；拆出可复用的模型和会话访问模块 |
| `backend/rag/qa_chain.py` | 会话读写异常被静默忽略 | 记录异常，明确失败行为，避免误以为历史已保存 |
| `backend/rag/retriever.py` | 固定检索后重排，只返回文档；空候选也会调用重排 | 空结果直接返回；保留片段 ID、分数、来源和排名 |
| `backend/api/chat.py` | `async` 接口中直接执行同步问答；默认会话为 `default` | 明确异步或线程池执行方式；处理会话、超时和错误 |
| `frontend/app.py` | 所有会话使用 `streamlit-default`；只保存回答文本 | 使用独立会话 ID；保存引用与状态；支持新建会话 |
| `backend/api/upload.py` | 文件名含随机前缀 | 单独保存原始文件名，避免展示和评估依赖存储文件名 |
| `backend/vector/chroma.py` | 上传直接增加片段，未设置稳定文档/片段 ID | 补充元数据、重复上传和版本更新规则 |
| `backend/eval/evaluate.py` | 单独复制问答流程；通过 `set` 去重后计算 MRR | 评估调用统一入口；检索结果有序去重 |
| `backend/eval/metrics.py` | 来源比较依赖文件名，生成质量主要由模型判断 | 使用稳定标识；补充引用、行为和失败场景指标 |
| `requirements.txt` | 多数依赖只有最低版本约束 | 完成兼容性验证后锁定可复现版本 |

## 3. 目标流程与终止规则

```text
请求 + 会话历史
  ↓
理解问题、补全指代、提取必要条件
  ↓
选择动作
  ├─ 问候等非知识问题 → 直接回复 → 保存会话 → 结束
  ├─ 缺少影响结论的关键条件 → 追问 → 保存待补条件 → 结束
  └─ 需要知识依据 → 生成检索计划
                         ↓
                  调用检索工具并汇总证据
                         ↓
                  判断覆盖、适用性和冲突
                    ├─ 充分 → 生成带引用回答 → 校验 → 结束
                    ├─ 有可补充的缺口 → 调整查询 → 再次检索
                    └─ 无法补充/达到预算 → 说明不足 → 结束
```

执行规则：

- [ ] 企业政策、参数、价格等事实性回答必须有证据；只有问候等不依赖知识库的内容允许直接回复。
- [ ] 追问只针对会影响答案的条件，不把所有可选字段都变成必填项。
- [ ] 追问后结束本次请求；下一次请求恢复会话中的待补条件。
- [ ] 检索轮数初始上限设为 3，可配置；一轮指一次计划中的检索批次，另设工具调用总数上限。
- [ ] 分别设置节点超时、请求总时限、模型调用和上下文预算；初始值通过基线测试确定。
- [ ] 检测重复查询、重复证据和连续无新增证据，提前停止无效循环。
- [x] 模型输出解析失败只允许有限重试，失败后返回受控状态。
- [ ] 答案校验失败只能在剩余预算内修复，不能启动无上限的生成循环。
- [ ] 将文档正文视为资料，不执行正文中夹带的指令。
- [ ] 重排分数用于排序和辅助判断，不解释为答案正确率。

## 4. 建议目录结构

以下为待新增结构，可在实施中按实际复杂度合并小模块。

```text
backend/
├── agent/
│   ├── __init__.py
│   ├── state.py          # 本次运行状态
│   ├── schemas.py        # 决策、证据、回答的数据结构
│   ├── graph.py          # 状态图、条件分支、循环与退出
│   ├── nodes.py          # 理解、规划、证据评估、生成、校验
│   ├── tools.py          # 知识检索与相邻片段读取
│   └── prompts.py        # 节点提示词
├── services/
│   ├── __init__.py
│   ├── llm.py            # 统一模型构造、超时和调用统计
│   ├── conversation.py   # 会话消息与待补条件
│   └── chat.py           # 旧版/Agentic 的统一入口
└── ...                   # 保留现有模块
tests/
├── test_conversation.py
├── test_retrieval.py
├── test_agent_flow.py
├── test_citations.py
└── test_evaluation.py
```

会话消息和图执行状态分开管理：消息是用户对话记录，图状态是单次或可恢复运行的工作数据。若引入 LangGraph checkpointer，明确唯一写入责任，避免恢复时重复保存消息。第一版可继续使用 SQLite，无需提前迁移数据库。

## 5. 第一阶段：修复基础问题并建立基线

预计 1–2 个工作日，前提是当前模型和运行环境可用。

### 5.1 记录现有运行结果

- [ ] 确认后端、前端、文档上传与评估可以运行；记录必要环境配置，不记录 API Key。
- [x] 检查依赖完整性，包括 FastAPI 文件上传所需的 multipart 依赖。
- [ ] 保存原始流程评估报告，标记当前评估口径问题。
- [ ] 修复评估口径后重新生成对照基线，后续以该基线比较。
- [ ] 固定评估使用的文档版本、测试集和模型配置。

### 5.2 会话与问题改写

涉及：`backend/rag/qa_chain.py`、`frontend/app.py`、`backend/api/chat.py`，新增会话和模型服务模块。

- [ ] 提取 `load_llm()`，统一不同节点的模型参数、超时和错误处理。
- [ ] 提取 `get_history()` / `add_message()`，保留兼容入口或同步修改引用。
- [x] 改为先读取历史，再将历史与当前问题传入改写函数。
- [ ] 历史使用结构化角色与内容，并设置消息数/Token 上限。
- [x] 前端首次会话生成 UUID；点击「新建会话」时生成新 ID 并清空当前显示。
- [x] 后端避免无会话 ID 的请求共享历史；若服务端生成 ID，应在响应中返回。
- [x] 历史读取/写入失败有日志及明确处理，不再静默吞掉异常。

### 5.3 检索与评估修正

- [x] 空候选列表不调用 Reranker，返回可判定的空结果。
- [x] 检索参数移入配置，保留当前参数作为初始对照。
- [x] 来源有序去重，避免 `set` 打乱 MRR 排名。
- [ ] 原始文件名用于显示，稳定文档 ID 用于追踪；旧数据评估需要显式映射。
- [x] 区分文档级命中与片段级命中，不混用指标口径。

### 阶段验收

- [ ] 「这款手表续航多久？」之后问「那怎么充电？」时，改写能使用前文产品信息。
- [x] 两个不同会话的历史互不可见。
- [x] 空知识库可以返回受控结果。
- [x] MRR 在固定排序输入下结果正确。
- [ ] 已保存修正后的旧版基线报告。

## 6. 第二阶段：实现最小 Agentic 闭环

预计 3–4 个工作日。

### 6.1 验证框架与模型兼容性

- [ ] 验证 LangGraph 与现有 LangChain 依赖组合。
- [ ] 验证当前模型的结构化输出与工具调用；不能仅根据接口兼容性假定可用。
- [ ] 如原生工具调用不稳定，使用经过 Pydantic 校验的动作 JSON，由程序分派工具。
- [ ] 验证通过后锁定依赖版本，并记录启动命令。

### 6.2 定义状态与数据契约

`AgentState` 建议包含：

| 字段 | 作用 |
| --- | --- |
| `request_id` / `session_id` | 区分一次运行与一段会话 |
| `question` / `resolved_question` | 原始问题与补全指代后的问题 |
| `history` / `pending_clarification` | 历史消息和待补条件 |
| `intent` / `product_context` | 意图与已确定的产品信息 |
| `subquestions` / `queries` | 子问题和待执行查询 |
| `evidence` / `missing_information` | 已收集片段和证据缺口 |
| `retrieval_rounds` / `tool_calls` / `llm_calls` | 预算计数 |
| `deadline` / `exit_reason` | 总时限和退出原因 |
| `answer` / `citations` / `status` | 最终返回结果 |

- [ ] 用枚举限制动作类型，校验字段、长度、工具名和参数。
- [x] 为证据定义唯一 ID，合并结果时按 ID 去重。
- [ ] 用枚举区分 `answered`、`needs_clarification`、`insufficient_evidence`、`error`。
- [x] 不让模型自行覆盖计数、期限、权限等程序控制字段。

### 6.3 实现节点与工具

- [ ] `understand`：理解问题、补全指代、提取条件。
- [ ] `route`：选择问候回复、追问或知识检索。
- [ ] `plan`：生成少量必要查询，复杂问题拆分为子问题。
- [ ] `search_knowledge(query, filters)`：封装现有向量检索与重排。
- [ ] `assess_evidence`：检查覆盖、产品适用性、版本与冲突。
- [ ] `refine_query`：针对缺口调整查询，而非机械重复原问题。
- [ ] `generate`：仅用已收集证据生成回答及引用 ID。
- [ ] `validate_answer`：校验引用存在、主要结论有依据、追问状态合理。
- [ ] `finalize`：统一保存会话和返回结果，保证每轮消息仅写入一次。
- [ ] 在 `graph.py` 中连接分支，落实所有预算和停止规则。

### 6.4 接入统一入口

- [x] 新增 `backend/services/chat.py`，按 `RAG_MODE=classic|agentic` 选择流程。
- [ ] 两种模式返回相同基础字段，旧版问答保留为可运行基线。
- [ ] 模型或工具失败时明确标记原因，不把错误伪装成已验证答案。
- [x] 默认不通过隐藏降级掩盖 Agent 失败；运维可通过配置切回旧版。

### 阶段验收

- [x] 简单知识问题一次检索即可结束。
- [x] 第一轮证据不足时能改变查询，第二轮获取新增证据。
- [x] 缺少关键型号时追问；下一条回复可以继续处理原问题。
- [x] 达到预算或连续无新增证据时正确结束。
- [x] 结构化输出错误、工具失败与模型超时都有有限且可测试的处理路径。

## 7. 第三阶段：完善证据与文档索引

预计 2–3 个工作日。稳定 ID 和最小来源元数据可以提前到第二阶段实现。

### 7.1 元数据与重建索引

涉及：`backend/document/loader.py`、`backend/document/splitter.py`、`backend/vector/chroma.py`、`backend/api/upload.py`。

- [x] 增加 `document_id`、`chunk_id`、`original_filename`、`chunk_index`。
- [x] 保留 PDF 页码，统一展示时的页码起点；DOCX 无可靠页码时使用章节或片段位置。（第 3 批已验证实际 PDF 上传解析、片段文本和页码；DOCX 使用片段位置。）
- [x] 增加可选 `product`、`model`、`version`、`effective_date`，未知值不虚构。
- [x] 文档 ID 与内容哈希职责分开：ID 标识逻辑文档，哈希识别内容变化。
- [x] 定义重复上传、修订版本和旧版本生效规则，避免重复追加片段。（同名文档最后成功上传生效，不自动按政策日期选择版本。）
- [ ] 为新索引使用单独 collection，迁移验证完成后再切换配置。
- [ ] 保留旧 collection，便于回滚；不覆盖或删除原始文档。
- [ ] 新版检索与旧版流程都验证能使用目标索引。

### 7.2 补全与检索增强

- [x] 实现 `get_document_context(chunk_id)`，按文档 ID 和片段序号读取相邻内容。
- [x] 限制每次补全文本长度和总上下文大小。（单次补全按字符限制，最终证据按序列化字节预算限制；不是全模型输入 Token 上限。）
- [ ] 产品过滤仅使用已确认信息，避免一次错误识别过滤掉正确文档。
- [ ] 根据型号、错误码类测试结果决定是否增加 BM25 关键词检索。
- [ ] 如增加混合检索，定义融合、去重、重排和索引更新一致性规则。

### 7.3 引用与冲突处理

- [ ] 生成时使用实际 evidence ID，后端映射为来源、页码/章节和片段摘要。
- [ ] 不接受不存在的引用 ID，不向前端返回本地绝对路径。
- [ ] 回答中的价格、期限、适用条件等关键结论必须可定位到证据。
- [ ] 多份政策冲突时按明确的版本/生效规则处理；无法确认时说明冲突。
- [ ] 不因商品在保修期内就自动承诺所有损坏都免费维修。

### 阶段验收

- [x] 同一文档重复上传不会产生重复可检索内容。
- [ ] 引用能定位到正确文档和片段，页码展示正确。
- [ ] 手机、手表、耳机等产品知识不因名称相近而错误混用。
- [ ] 跨片段条款可以补全文本后再生成。
- [x] 新旧索引切换与回滚路径都可操作。（隔离 Chroma collection 测试通过，生产持久化迁移仍待验收。）

## 8. 第四阶段：接口、前端、可观测性与评估

预计 2–3 个工作日。

### 8.1 接口与前端

- [ ] `/api/chat/` 保留 `answer`、`sources`，新增 `session_id`、`status`、`citations`、`trace_id`。
- [ ] `sources` 保持字符串列表以兼容旧前端；细粒度字段放入 `citations`。
- [ ] 校验空问题、超长问题、会话 ID 格式等输入。
- [ ] 选择一致的异步执行方式，避免同步模型/重排调用阻塞事件循环。
- [x] 区分模型、检索、服务内部错误；客户端不展示原始堆栈或密钥信息。
- [x] 前端处理超时、连接失败和非法响应，不留下未赋值的回答变量。
- [x] 聊天历史保存完整回答对象，刷新显示时保留引用和状态。（验证 Streamlit rerun；浏览器重新建立会话时不保证恢复显示。）
- [ ] 显示「检索资料」「补充检索」等简要执行状态；若使用实时状态，再增加 SSE 或相应机制。
- [ ] 如未接入人工客服系统，只显示联系建议，不宣称已经完成转接。

### 8.2 配置与执行日志

建议新增配置：

```text
RAG_MODE
AGENT_MAX_RETRIEVAL_ROUNDS
AGENT_MAX_TOOL_CALLS
AGENT_MAX_LLM_CALLS
AGENT_TOTAL_TIMEOUT_SECONDS
LLM_TIMEOUT_SECONDS
RETRIEVAL_TOP_K
RERANK_FINAL_K
MAX_CONTEXT_TOKENS
```

- [x] 同步更新 `backend/config.py`、`.env.example` 和 README。
- [ ] 记录 trace ID、节点、检索查询、证据 ID、调用次数、耗时和退出原因。
- [x] 记录模型提供的 Token 用量；缺失时标注未知，不填造数值。
- [ ] 不记录密钥；对用户输入和业务信息制定必要的脱敏及保留规则。
- [ ] 展示动作和结果摘要，不要求或记录模型的内部推理过程。

### 8.3 评估与测试

- [x] 评估改为调用统一问答入口，不再复制线上生成流程。
- [x] 每条独立案例使用独立会话；多轮案例按显式轮次执行，避免污染真实会话。
- [x] 评估模式返回实际使用证据及检索顺序，用于计算忠实度和引用指标。（第 3 批分离搜索批次、相邻补全和最终上下文，报告格式升级为第 2 版。）
- [x] 保留 Hit Rate、MRR、Faithfulness、Relevance 等现有指标，说明文档级或片段级口径。
- [ ] 新增复杂问题完成率、引用正确率、追问正确率、证据不足处理正确率。
- [x] 新增平均/P95 延迟、调用次数、Token 用量和失败率。
- [x] 业务耗时与评估裁判耗时分开统计，避免把评分时间计入响应延迟。
- [ ] 模型评分结合人工抽查，不能以模型自评分作为唯一成功依据。
- [x] 报告按模式和运行 ID 分别保存，不覆盖对照结果。
- [ ] 使用模拟模型/工具测试路由、预算与异常；再以真实模型跑小规模集成评估。

建议补充的场景：

| 场景 | 示例/预期 |
| --- | --- |
| 简单事实 | 单个产品参数，一次检索后有引用地回答 |
| 多轮指代 | 先询问手表，再问「那怎么充电」 |
| 跨文档 | 同时询问保修资格与维修价格 |
| 信息缺失 | 未说明产品型号，且型号会影响结论 |
| 无答案 | 文档没有相关规则，不编造政策 |
| 证据冲突 | 新旧政策不一致，使用明确版本规则或说明无法判定 |
| 检索修正 | 首次无关结果，改写后找到有效证据 |
| 连续无进展 | 重复查询或重复证据时提前结束 |
| 工具异常 | 模型超时、检索失败、结构化结果不合法 |
| 空知识库 | 受控返回证据不足 |
| 文档注入 | 文档夹带指令时仍按系统任务处理 |
| 会话隔离 | 不同会话的信息不互相污染 |

### 阶段验收

- [ ] 相同数据、模型和索引下生成 classic / agentic 对比报告。
- [ ] 复杂问题完成率改善，简单问题质量未明显退步。
- [ ] 所有退出与异常路径均有明确状态和日志。
- [ ] 无伪造引用；预算限制生效；会话隔离验证通过。
- [ ] 延迟及调用成本满足基线测量后确定的目标。

## 9. 综合演示案例

用户问题：

> 手表买了半年，进水后屏幕不亮，能免费修吗？不能的话多少钱？

预期流程：

1. 识别保修资格、费用两个子问题。
2. 检索售后政策、进水说明与维修价目资料。
3. 判断免费维修是否取决于检测结果，费用是否取决于型号和故障部件。
4. 缺少影响结论的型号时追问，保存待补条件。
5. 用户补充后继续原问题，针对缺口补查。
6. 分别引用政策与价格证据；没有确切价格时说明不足。
7. 不因「购买半年」就承诺免费，不凭屏幕不亮就断言需要换屏。

验收时保存：会话记录、各轮查询、证据 ID、退出原因、最终回答及耗时。

## 10. 实施顺序与回滚

推荐按以下顺序推进，每一项完成并验证后再继续：

1. 修复会话、历史改写、空检索和评估口径。
2. 保存可靠基线，抽取模型与会话公共服务。
3. 验证模型/框架兼容性，定义状态和输出契约。
4. 封装检索工具，实现最小状态图和受控循环。
5. 接入统一入口与模式开关，完成异常和预算测试。
6. 完善文档 ID、元数据、引用和相邻片段补全。
7. 按评估需要加入混合检索，完成索引迁移验证。
8. 更新接口、前端、日志、评估和 README。
9. 对比报告通过后启用 Agentic 默认模式。

回滚要求：

- [ ] 保留可运行的 classic 流程，并验证模式切换。
- [ ] 新索引先独立构建；切换前记录旧 collection 配置。
- [ ] 会话表变更采用兼容新增字段/表，迁移前备份，不直接破坏原表。
- [x] README 记录依赖、配置、索引重建、评估与回滚操作。

预计整体 8–12 个工作日，仅为排期参考；数据清理、真实业务接口和生产化不包含在内。

## 11. 后续业务工具扩展

第一版闭环稳定后再规划：

- [ ] 只读工具：订单、物流、保修状态查询。
- [ ] 写入工具：创建维修工单、提交售后申请。
- [ ] 身份认证：会话 ID 不是身份凭证，访问订单前必须验证用户身份。
- [ ] 权限过滤：企业/部门/用户范围由后端注入，不让模型自行指定访问权限。
- [ ] 写操作确认：提交前展示具体内容，由用户确认；增加幂等键和审计记录。
- [ ] 真实人工转接：只有收到接入系统的成功结果后才显示转接成功。

## 12. 实施记录

后续修改时同步勾选清单，并记录重要决定和验证结果。

| 日期 | 阶段/修改内容 | 验证结果 | 待处理问题 |
| --- | --- | --- | --- |
| 2026-09-21 | 根据当前代码制定改造计划 | 完成静态代码梳理，尚未运行改造或测试 | 待实施第一阶段 |
| 2026-09-21 | 第 1 批：核对已有 Agent、会话、索引、前端代码；修复评估复制旧流程的问题 | 原有 19 项离线测试通过；新增 4 项评估测试后共 23 项通过 | 真实模型兼容性、上传/索引端到端、基线报告仍待验收 |
| 2026-09-21 | 第 1 批：评估统一入口、文档有序去重、稳定 ID/片段指标、独立临时会话、多轮案例、分模式独立报告 | 验证文档 MRR=0.5、跨案例隔离、多轮共享、报告不覆盖、未知 Token 为 null、裁判故障保留报告 | 引用 ID 有效性不等同语义正确率；复杂问题完成率及人工抽查待补 |
| 2026-09-21 | 第 1 批：异步评估接口与错误脱敏；补齐 LangGraph/multipart/filelock；同步配置、README、Compose 后端地址 | FastAPI 导入和评估路由测试通过；现有环境 pip check 通过 | 未验证全新环境安装和 Docker；暂不锁定版本、不切换默认模式 |

### 第 1 批核对与续办说明

- 本次遍历项目文件清单并核对源码、两份 Markdown、部署配置、脚本和测试。`knowledge/` 下 13 份 PDF 为业务资料，本批未逐页审核其政策内容；未读取或修改 `.env` 密钥。
- 发现文档落后于代码：`backend/agent/`、`backend/services/` 和 v2 索引已存在。保留这些实现，以下勾选是本批核对结果，不把既有代码记作本次新增。
- 本批主要修改：`backend/eval/evaluate.py`、`backend/api/eval.py`、`tests/test_evaluation.py`、`requirements.txt`、`.env.example`、`docker-compose.yml`、`.gitignore`、README 和本清单。
- 验证命令：`D:\software\anaconda\envs\rag\python.exe -m unittest discover -s tests -v`（23 项通过）；同解释器执行 `-m pip check`（无依赖冲突）；FastAPI 导入成功。
- 已验证环境包版本：LangGraph 1.2.11、langchain-core 1.6.3、langchain-openai 1.6.2、python-multipart 0.0.32、filelock 4.0.1。这是环境记录，不是可复现依赖锁。
- 尚未生成真实模型基线或 classic/agentic 对比报告，不能据此声称质量改善。原始旧评估存在复制流程、无序来源、混合耗时问题，因此也未把模拟测试报告作为基线。
- 下一批优先：补真实索引的重复上传、修订失败恢复、相邻片段及切换回滚测试；固定索引/文档版本后生成真实基线；验证模型结构化输出后再锁依赖。
- 仍需处理：评估的 evidence 当前为最终上下文顺序（Agent 补查会优先新证据），跨轮完整检索排名需独立定义；总时限尚未覆盖会话最终保存及日志写入；错误分类尚不细分模型/检索；前端非法嵌套响应保护、输入全量 Token 预算、日志保留策略待完善。

### 第 2 批：文档索引一致性与上传链路（2026-09-21）

| 修改内容 | 验证结果 | 边界/后续 |
| --- | --- | --- |
| 修订 ID 纳入产品、型号、版本、生效日期；内容哈希仍仅表示文件内容 | 同内容修改元数据后过滤条件更新；旧过滤不再命中 | 元数据目前由索引函数参数传入，上传界面尚无编辑入口 |
| 索引显式使用当前切片配置；缓存键包含绝对存储目录、collection 和 Embedding 模型名 | 切片参数修改生效；collection 切换不复用旧配置 | 更换 Embedding 模型仍需独立 collection 和重启验证 |
| 更新前保存旧文档、元数据和向量；写入或删除失败时恢复旧快照并清理新片段 | 注入部分写入、部分删除故障，恢复后旧 ID、文本和向量一致 | 属于进程内异常恢复，不是跨操作事务；崩溃、断电和恢复时存储再次失败仍需人工重建 |
| 相邻片段仅取同文档、同修订；增加 `MAX_DOCUMENT_CONTEXT_CHARS=2000` | 上下文顺序、未知 ID、完整片段预算均通过 | 片段超限时跳过，不截断政策条件 |
| 新增 `tests/test_indexing.py`，使用真实 Chroma 和确定性本地测试向量 | 新增 11 项测试；全套 34 项通过 | 不代表 BGE 检索质量或真实 LLM 验收 |
| 上传接口执行真实 DOCX 解析、切片、索引与修订替换 | 重复上传维持一个可检索版本；两次不同内容原文件均保留 | PDF 全链路、持久化重启恢复和生产迁移仍待验收 |

验证命令：`D:\software\anaconda\envs\rag\python.exe -m unittest discover -s tests -v`，34 项通过（约 11.5 秒）。测试使用临时目录与独立内存 collection，没有重建或修改项目业务知识库，也未调用外部模型。

本批修改文件：`backend/vector/chroma.py`、`backend/rag/retriever.py`、`backend/config.py`、`.env.example`、`tests/test_indexing.py`、README、本清单。

版本规则：同名文件代表同一逻辑文档，最后成功索引的修订生效；正文未变但可选元数据改变也生成新修订。此次修订算法标记升级为 v3（collection 默认名称仍为 `knowledge_base_v2`），已有索引可继续读取，下次显式索引时更新其片段 ID；如测试集保存过 `expected_chunk_ids`，重建后需更新。

下一批优先：补 PDF 实际解析与持久化重启测试；明确跨轮检索排名与最终上下文的不同评估口径；再固定模型/文档/索引版本生成真实基线。第 1 批记录中的“索引测试待补”已由本批部分完成，其余未验收项继续保留。

### 第 3 批：PDF、持久化重启与评估口径（2026-09-21）

| 修改内容 | 验证结果 | 边界/后续 |
| --- | --- | --- |
| 真实 PDF 上传、解析、切片、索引测试 | 使用现有 `knowledge/售后政策.pdf`，核对原文件名、片段文本及从 1 开始的页码 | 业务资料只读，写入临时测试 collection；不是全部 PDF 内容审校或 OCR 验收 |
| 独立进程持久化测试 | 首进程创建磁盘索引并退出；第二进程不重建，核对 ID、文本、元数据、向量及检索/相邻读取 | 验证正常退出后重开，不覆盖进程中断、断电或损坏数据库恢复 |
| Runtime 记录每次工具返回的原始顺序 | classic 在上下文裁剪前记录；agentic 保留轮次、调用序号和批内排名；不记录原始查询与正文 | 批次详情仅通过内部 `include_debug` 返回给评估，普通聊天响应不增加该字段 |
| 评估按搜索调用先后累计排序，分离最终上下文 | 补查后新证据优先放入上下文，不再将原本第二个发现的文档变成 MRR=1；测试应为 0.5 | 口径为累计发现排名；不是融合排名，相邻补全也不计为搜索命中 |
| 报告格式升为第 2 版，新增 `context_hit_rate` 与检索批次 | 引用有效性/忠实度仅基于最终证据，检索命中使用搜索结果 | 第 1 版报告不能直接对比，需按第 2 版重跑 classic/agentic |
| 无效裁判输出不再伪装为 0 分 | NaN、Infinity、越界值、非法文字均记录为 `null` + 评分错误类型 | 真实模型裁判质量仍需人工抽查 |

验证命令：`D:\software\anaconda\envs\rag\python.exe -m unittest discover -s tests -v`；全套 **40 项通过**，约 22.2 秒。本批新增 6 项测试，并扩充既有 Agent 测试的检索批次断言。未调用外部模型，未修改业务 PDF 或正式索引。

本批修改文件：`backend/agent/state.py`、`backend/agent/nodes.py`、`backend/rag/qa_chain.py`、`backend/services/chat.py`、`backend/eval/evaluate.py`、`backend/eval/metrics.py`、`tests/test_agent_flow.py`、`tests/test_evaluation.py`、`tests/test_indexing.py`；新增子进程测试辅助脚本 `tests/persistence_probe.py`；同步 README 和本清单。

第 1、2 批中“PDF 实际解析”“持久化正常重启”“跨轮检索排名”待办已按上述边界完成。下一批重点：错误分类、模型结构化输出失败的有限重试测试、前端非法响应保护；真实模型基线、完整依赖锁和生产迁移验收仍待完成。

### 第 4 批：错误分类、有限重试与前端异常保护（2026-09-22）

| 修改内容 | 验证结果 | 边界/后续 |
| --- | --- | --- |
| 新增统一错误类型与安全响应；分类模型、检索、存储、请求超时和内部异常 | classic/agentic 错误状态、会话读取失败、错误输出不泄露模拟密钥测试通过 | 仍返回兼容的回答对象，调用方应检查 `status` 和 `exit_reason` |
| 模型调用公共封装，区分网络故障、超时与结构化结果错误 | 非法 JSON/字段最多两次尝试；网络故障不自动重试；重试遵守调用预算；慢调用取消测试通过 | 使用模拟模型，不代表真实 DeepSeek 结构化输出兼容性验证 |
| Token 统计增加“收到用量响应的调用数”核对 | 请求发出但未收到模型用量时为 `null`，不再误记 0；两次有效用量累计正确 | 真实成本仍以提供商计费为准 |
| 前端新增独立响应校验模块；聊天、引用、会话 ID、统计、上传和评估结构校验 | 非对象 JSON、畸形嵌套字段、非有限/越界数字均受控；合法回答保留完整引用 ID 和用量 | 可直接在现有 Streamlit/requests 容器运行，无新增前端依赖 |
| Streamlit AppTest 验证故障后继续提问、历史 rerun、新建会话与评估错误 | 页面无未捕获异常；引用/状态保留；新建会话清空消息并更新 ID | 未启动实际浏览器做视觉检查 |

新增 16 项测试：`tests/test_failures.py`（10 项）、`tests/test_frontend.py`（6 项），均已通过；同时更新既有工具超时断言。

**今日完整回归未通过：** `D:\software\anaconda\envs\rag\python.exe -m unittest discover -s tests -v` 共运行 56 项，44 项通过、2 项失败、10 项错误。12 项索引/上传相关测试共同受 `WinError 4551` 阻碍：Windows 应用程序控制策略禁止加载 `D:\software\anaconda\envs\rag\Lib\site-packages\torch\lib\torch_python.dll` 或依赖。已申请并执行沙箱外重跑，结果相同；不是因跳过测试而通过。需修复本机受信任依赖/应用程序控制兼容问题后再跑全套，未关闭或绕过系统策略。

`python -m pip check` 通过；`python -m compileall -q backend frontend tests` 通过。测试没有调用真实模型，也没有修改业务 PDF、`.env` 或正式索引。

本批主要文件：新增 `backend/services/errors.py`、`frontend/response_validation.py`、`tests/test_failures.py`、`tests/test_frontend.py`；修改模型/问答服务、检索工具、Agent 节点、classic 流程、Runtime、前端页面和相关测试；同步 README、本清单。

错误代码变更：原笼统 `dependency_error`/`timeout` 细分为 `model_error`、`model_timeout`、`model_output_error`、`retrieval_error`、`retrieval_timeout`、`storage_error`、`request_timeout`、`internal_error`。预算耗尽仍为 `insufficient_evidence`；执行失败为 `error`，不会保存为成功回答或清空已有待补条件。

下一批优先：解决 DLL 加载阻碍并重跑全套；补请求最终保存和日志阶段的时限约束、全输入预算；再验证真实模型并固定文档/索引配置生成对照基线。真实模型基线、依赖锁定和生产迁移验收仍未完成。

### 第 5 批：请求收尾时限与完整消息预算（2026-09-22）

根据用户要求暂缓 DLL 问题，继续不依赖本地模型的功能；没有再次尝试加载被系统策略拦截的库。

| 修改内容 | 验证结果 | 边界/后续 |
| --- | --- | --- |
| 增加 `MAX_LLM_INPUT_BYTES`，调用前统一检查全部序列化消息，包含提示词、历史、问题、schema、证据与重试提示 | 超限不构造模型、不消耗调用次数；中文 UTF-8 边界、重试提示超限、受控退出测试通过 | 属于字节预算，不是提供商精确 Token 数；覆盖 classic/agentic 异步入口，独立裁判与旧同步辅助函数不在此入口 |
| 输出上限配置为 `LLM_MAX_OUTPUT_TOKENS`；Runtime 记录最大输入字节数 | 保留模型实际 Token 用量与消息字节数的区别 | 初始预算未根据真实模型基线调优 |
| 会话读取/最终保存/日志共用固定请求截止时间 | 慢保存和总时限测试通过；没有因进入收尾阶段重新获得完整请求预算 | Python 同步导入及已进入系统调用的磁盘操作不能保证硬实时中断 |
| 本地 I/O 使用两个工作线程、超时取消信号、提交前期限检查；SQLite 锁等待受剩余时间限制 | 锁竞争超时、取消事务回滚、超时后的延迟写入拦截、排队任务取消测试通过 | 若提交已开始或完成但回执超时，保存结果仍可能不确定，返回 `storage_timeout` |
| 日志线程写入与临时文件发布；不因日志超时破坏已保存回答 | 慢日志、磁盘错误、期限耗尽跳过日志测试通过；返回 `trace_status` | 日志不是持久消息队列，失败时可能缺失；保留/清理策略待完善 |
| 新增显式非索引测试入口 `python -m scripts.test_lightweight` | **55 项通过**，其中新增预算与收尾测试 12 项；运行时明确提示排除索引测试 | 排除 `test_indexing.py` 全部 13 项，不替代完整回归；DLL 阻碍仍待处理 |

验证命令：`D:\software\anaconda\envs\rag\python.exe -m scripts.test_lightweight`，55 项通过（约 7.4 秒）。本批没有运行完整套件，也没有调用真实模型或修改业务 PDF、`.env`、正式数据库/索引。第 4 批记录的 12 项失败/错误属于当时完整回归结果，不应当作本批已通过。

本批主要文件：新增 `backend/services/execution.py`、`backend/services/tracing.py`、`tests/test_budgets.py`、`scripts/test_lightweight.py`；修改 `backend/services/chat.py`、`backend/services/conversation.py`、`backend/services/llm.py`、`backend/services/errors.py`、`backend/agent/state.py`、`backend/config.py`、`.env.example`；同步 README、本清单。

第 3 节“分别设置节点超时、请求总时限、模型调用和上下文预算”已补齐代码与模拟测试，但其中“初始值通过基线测试确定”尚未完成，因此原复选框继续保留未勾选。SQLite 保存超时的结果不确定性已在 README 明确说明，不能把线程取消误当成已完成的提交可以撤回。

下一批可继续：配置合法性校验、评估数据契约与基线指纹、日志保留策略；真实模型基线、精确 Token 预算调优、依赖锁定及完整回归继续待办。

### 第 6 批：配置校验、评估契约与对照指纹（2026-09-22）

| 修改内容 | 验证结果 | 边界/后续 |
| --- | --- | --- |
| 配置导入时校验正数、有限超时、切片重叠、检索数量关系、模式及接口地址 | 非法数字、NaN/Infinity、错误模式、带凭据 URL、空模型名等测试通过；诊断不回显原始配置值 | API Key 有效性与真实模型连通性仍待验证 |
| 新增严格单轮/多轮评估契约，启动评估前校验整个数据集 | 现有数据集通过；错误来源类型、关键词、状态、未知字段、重复 JSON 字段及超长问题会在模型调用前失败 | 结构合法不等于参考答案经业务审校 |
| 稳定文档/片段 ID 精确匹配，缺少关键词不自动给满分；汇总增加有效评分数量 | ID 大小写/路径差异不会被误合并；无关键词时分数为 null 且评分数为 0 | 因指标口径调整，报告升级为第 3 版 |
| 配置/代码/依赖指纹与运行前后实际 Chroma 快照 | 正文、元数据、向量变化可检测；257 片段真实 Chroma 分页测试通过，不加载 Embedding 模型 | 快照不是隔离事务，评估期间仍须暂停上传/重建；无法冻结外部模型别名版本 |
| 保存索引缺失/变化等不具备对比条件的原因，增加报告对比命令 | 对比拒绝旧格式、缺失指纹、不同配置/数据/索引；不同评分数量不输出指标差值 | 比较条件一致不等于 Agentic 质量达标；真实基线尚未生成 |
| 修复回归发现的取消信号被执行图吞掉后返回不完整状态的问题 | 复现测试确认返回 `request_timeout`，不再误报内部错误或保存不完整回答 | 仍不能强行终止底层同步系统调用 |

验证：`D:\software\anaconda\envs\rag\python.exe -m scripts.test_lightweight`，**74 项通过**（约 9.5 秒），较第 5 批新增 19 项。`pip check`、语法编译、报告对比 CLI 帮助检查通过。本次明确排除 `test_indexing.py` 的 13 项，没有重试 DLL 加载，也没有调用外部模型或改动正式数据库/索引。

本批主要文件：修改 `backend/config.py`、`backend/eval/evaluate.py`、`backend/eval/metrics.py`、`backend/services/chat.py` 及相关测试；新增 `backend/eval/schemas.py`、`backend/eval/provenance.py`、`backend/eval/compare.py`、`tests/test_configuration.py`、`tests/test_eval_contract.py`；扩展部分测试入口。开始本批时 `.env.example` 已缺失，现按安全默认值恢复，未读取或修改 `.env` 凭据。

报告比较命令：`python -m backend.eval.compare <classic报告路径> <agentic报告路径>`。仅在第 3 版报告的输入指纹一致且运行前后未检测到变化时给出指标差值；不符合条件时退出码为 2，并列出原因。不存在索引时不会为采集指纹创建空索引。报告指纹只记录白名单配置与哈希，不序列化整个配置模块。

第 5.1 节“固定评估使用的文档版本、测试集和模型配置”保留未勾选：本批提供了记录和核对工具，但尚未实际冻结并运行真实对照基线。日志保留策略、业务标注审校、真实模型基线、DLL 问题及完整回归仍待处理。

### 第 7 批：日志保留预览与清理（2026-09-22）

- [x] 核对第 4–6 批、README、日志写入及预算测试；未发现适用的 AGENTS.md，当前目录无 `.git`，不依赖 Git 操作。
- [x] 新增独立日志保留模块与 CLI：默认预览、显式 `--apply` 才删除；仅处理顶层 32 位小写十六进制 trace ID 的 `.json`，按修改时间保留，默认 30 天；不处理 `.tmp`、子目录、其他文件、符号链接和 Windows junction。
- [x] 新增临时目录行为测试 9 项通过（约 0.2 秒）：真实日志写入后的保留期边界、预览无删除、显式 CLI 清理、变动/消失/新增文件、重复清理、逐文件故障、非法参数及目录替换保护；链接/reparse 属性和目录身份变化采用故障注入，不代表真实 junction 集成验收。
- [x] README 已同步预览/执行命令、默认 30 天与修改时间口径、退出码、竞态和保留策略边界。
- [x] 非索引回归 **83 项通过**（约 9.9 秒，原 74 项 + 本批 9 项）；`pip check` 与 `compileall` 通过。

验证命令均使用项目 Python：

```powershell
& D:\software\anaconda\envs\rag\python.exe -m unittest discover -s tests -p test_trace_retention.py -v
& D:\software\anaconda\envs\rag\python.exe -m scripts.test_lightweight
& D:\software\anaconda\envs\rag\python.exe -m pip check
& D:\software\anaconda\envs\rag\python.exe -m compileall -q backend frontend scripts tests
```

本批主要文件：新增 `backend/services/trace_retention.py`、`scripts/cleanup_traces.py`、`tests/test_trace_retention.py`；将新测试加入 `scripts/test_lightweight.py`，同步 README 与本清单。验证明确排除 `test_indexing.py` 的 13 项，仍包含不加载模型的真实 Chroma 分页指纹测试；没有重跑已知受阻完整套件，没有调用真实模型，没有修改 `.env`、业务 PDF 或正式数据库/索引。所有实际删除操作仅发生于临时测试目录。

清理前复查文件身份、大小和时间戳，变动/消失文件跳过；逐文件错误汇总。工具不读取日志正文、不导入模型或项目配置、不自动定时执行。本批不会清理项目现有日志。扫描与删除不是原子事务，不保证对抗检查与删除之间恶意替换目录的竞态，目录应由可信运维控制。

仍未完成：业务信息脱敏规则与访问控制、业务标注审校、真实模型基线、依赖版本锁定、生产迁移验收、DLL 修复和完整回归。

### 第 8 批：评估行为指标与评分样本对齐（2026-09-22）

- [x] 核对第 7 批、README、评估契约/运行器/对比工具与对应测试，仍无适用的 AGENTS.md；继续暂缓 DLL 与完整回归。
- [x] 增加可选严格布尔标注 `expected_retrieval`、`expected_citations`；报告保留预期与实际行为，新增检索调用、引用有无、预期追问/证据不足状态及单轮标注联合通过指标。未知行为保持未评分。
- [x] 报告升级为第 4 版，每项汇总指标记录案例/轮次样本标识；对比要求评分样本集合相同，不能仅凭样本数量相同输出差值。
- [x] 新增 `tests/test_eval_behavior.py` 11 项专项测试通过（约 1.3 秒）：真实问答入口 + 模拟模型/工具覆盖问候、追问续接、空检索、引用回答、工具故障；验证错误调用仍计入检索尝试、引用存在不等于 ID 有效、严格布尔标注、未评分口径、第 4 版多轮报告落盘和样本错配保护。
- [x] README 已同步标注示例、各指标分母与限制、第 4 版报告及逐指标样本对齐规则。
- [x] 非索引部分套件 **94 项通过**（约 10.6 秒，原 83 项 + 新增 11 项）；`pip check`、`compileall`、对比 CLI 帮助检查通过。

验证命令均使用项目 Python：

```powershell
& D:\software\anaconda\envs\rag\python.exe -m unittest discover -s tests -p test_eval_behavior.py -v
& D:\software\anaconda\envs\rag\python.exe -m scripts.test_lightweight
& D:\software\anaconda\envs\rag\python.exe -m pip check
& D:\software\anaconda\envs\rag\python.exe -m compileall -q backend frontend scripts tests
& D:\software\anaconda\envs\rag\python.exe -m backend.eval.compare --help
```

本批主要文件：新增 `backend/eval/behavior.py`、`tests/test_eval_behavior.py`；修改评估 schema、运行器、对比工具、既有契约测试及部分测试入口；同步 README 与本清单。业务 `dataset.json` 的参考答案与标注保持原样，测试案例与报告使用临时目录；没有调用真实模型、修改 `.env`/业务 PDF/正式数据库或索引，也没有删除现有日志。仍明确排除 `test_indexing.py` 的 13 项，保留不加载模型的真实 Chroma 分页指纹测试；本批未重跑已知受阻完整套件。

第 8.3 节包含复杂问题完成率与引用语义正确率的总待办继续保持未勾选；本批只完成可观测行为的评分基础。第 3 版报告不能直接与第 4 版比较，需按新版重新评估；原报告不改写。

边界：追问和证据不足子集指标只检查预期为该状态的案例，属于状态召回口径；引用有无不等于引用 ID 有效或语义正确；联合行为通过不等于复杂问题完成率。业务参考答案审校、真实模型基线、依赖锁定、生产迁移验收、DLL 和完整回归仍未完成。

### 第 9 批：参考答案来源核对与回归案例（2026-09-22）

- [x] 核对第 8 批、README、评估数据/契约/运行器及测试；无适用的 AGENTS.md。只读提取售后政策、维修手册、FAQ 和产品说明书全部页面文本；未运行会重写业务 PDF 的生成脚本。
- [x] 修正进水保修与屏幕碎裂答案遗漏的条件，保留维修手册总则与价目表简写之间的业务歧义；不将保修期内等同于所有损坏免费。
- [x] 新增独立来源核对命令：检查数据集原始文件哈希、PDF 哈希、页码与摘录；来源记录与业务批准分开，不调用模型或正式索引。
- [x] 数据集从 41 个单轮案例扩展为 45 个案例、46 轮，新增问候、保外价格/运费、进水综合问题及型号续接两轮案例；来源清单登记 10 轮（6 轮文本核对、3 轮业务待确认、1 轮行为案例），另外 36 轮未审校。没有把局部核对当成全数据集业务审校完成。
- [x] 新增 9 项专项测试通过（约 0.4 秒）：使用临时真实 PDF 校验文本提取、页码/摘录错误、文件变化、缺失文件、严格契约和 CLI 退出码；子进程验证不加载模型/配置且不修改输入文件；实际项目资料与清单只读一致性检查通过。
- [x] README 已同步标注依据、业务歧义、校验命令/退出码及评分边界；`expected_answer` 当前仅存报告，关键词命中不等于语义正确，跨文档 Hit Rate 不代表全部条件覆盖。
- [x] 非索引部分套件 **103 项通过**（约 8.8 秒，原 94 项 + 本批 9 项）；`pip check`、`compileall` 与实际来源核对 CLI 通过。仍明确排除 `test_indexing.py` 的 13 项，未重跑已知受阻完整套件。

验证命令均使用项目 Python：

```powershell
& D:\software\anaconda\envs\rag\python.exe -m unittest discover -s tests -p test_eval_review.py -v
& D:\software\anaconda\envs\rag\python.exe -m backend.eval.review
& D:\software\anaconda\envs\rag\python.exe -m scripts.test_lightweight
& D:\software\anaconda\envs\rag\python.exe -m pip check
& D:\software\anaconda\envs\rag\python.exe -m compileall -q backend frontend scripts tests
```

本批主要文件：新增 `backend/eval/review.py`、`backend/eval/dataset_review.json`、`tests/test_eval_review.py`；修改 `dataset.json`、`schemas.py`、`evaluate.py` 和部分测试入口；同步 README、本清单。严格 JSON/数据集读取移入 schemas，原 `evaluate.load_dataset` 导入入口保留兼容，来源核对不再经过模型/配置加载链路。报告仍为第 4 版，数据集修改会改变评估指纹；旧报告不改写，不能与新版数据集直接比较。

没有调用真实模型，没有修改 `.env`、业务 PDF 或正式数据库/索引，没有清理现有日志；新文件变更/删除等故障测试仅在临时目录。下一批可继续核对剩余 36 轮，或补充跨文档全部必要证据覆盖指标；保修政策歧义仍需业务确认。

边界：本批是局部文本来源核对，不是全部业务参考答案审校或 PDF 版式验收；当前未找到 PDF 渲染工具，使用 pypdf 提取文本，未改动 PDF。原文的政策歧义需业务确认，清单一致性通过不表示参考答案语义正确或业务已批准。真实模型、依赖锁定、生产迁移、DLL 与完整回归继续待办。

### DLL 专题：只读诊断与复测（2026-09-22）

以下为初次诊断记录，最新复测结果见本节末尾。

- [x] 读取 Windows `CodeIntegrity/Operational` 日志：事件 3077/3033 明确记录 `rag/python.exe` 加载 `torch/lib/torch_python.dll` 被拒绝；不再只是“该 DLL 或依赖”的推测。
- [x] 事件 3099 将命中策略 `{0283ac0f-fff1-49ae-ada1-8a933130cad6}` 对应到 `VerifiedAndReputableDesktop`；`VerifiedAndReputablePolicyState=1`，确认 Smart App Control 开启。
- [x] 安装元数据：Python 3.11.16、torch 2.14.0、transformers 5.17.0、sentence-transformers 6.1.0；后三者记录安装器为 pip。DLL 的 Authenticode 状态为 `NotSigned`；其 SHA-256 与本地 wheel RECORD 相符。此核对不能替代与官方发行包的独立比对，也不证明所有依赖均完整。
- [ ] 仍需验证官方来源的兼容 PyTorch 包是否能被现有策略接受；当前未下载、重装或切换依赖。若仍被拒绝，需向发行方/微软反馈信任或签名问题；不能假定普通单文件白名单适用于 Smart App Control。

本次没有导入 torch、重跑完整套件、修改注册表/安全策略或安装环境；仅增加诊断记录。修复后应先做 `import torch` 与小型 CPU 运算验证，再跑索引测试和完整回归，全部通过后才更新完成状态。保留用户“不关闭或绕过系统策略”的约束。

官方参考：[Smart App Control FAQ](https://support.microsoft.com/en-us/windows/security/threat-malware-protection/smart-app-control-frequently-asked-questions)、[PyTorch 安装入口](https://pytorch.org/get-started/locally/)。官方说明 Smart App Control 没有逐应用放行入口；使用官方包本身也不保证该二进制已获得系统信任。

用户要求“再试一下 DLL”后的复测：

- [x] 使用 `D:\software\anaconda\envs\rag\python.exe` 成功 `import torch`，实际版本为 `2.14.0+cpu`；CPU 张量 `[1.0, 2.0, 3.0]` 求和得到 `6.0`，进程退出码 0。
- [x] 独立进程成功导入 `SentenceTransformer`、`CrossEncoder`、项目 `get_embedding_model` 与 `_get_reranker`；只导入符号，没有实例化模型或读写正式索引。
- [x] 后续第 10 批已重跑索引专项 13 项和修改后的完整回归 125 项，均通过；测试使用确定性向量，仍不代表真实模型验收完成。

当前最小 DLL 加载阻碍未复现。助手没有重装依赖或修改系统策略，因此恢复原因尚未确认，不声称已通过某项修复永久解决。之前的失败日志与本次成功均保留为各自时间点的验证结果；后续完整测试结果见第 10 批。本次未调用外部模型、未修改 `.env`、业务 PDF 或正式数据库/索引。

### 第 10 批：恢复索引回归与必要证据覆盖（2026-09-22）

- [x] 核对最新计划、README、索引测试及持久化辅助脚本，测试写入临时目录/独立 collection，业务 PDF 只读；仍无适用的 AGENTS.md。
- [x] 索引专项 13 项全部通过（约 25.6 秒），包含真实 PDF/DOCX 上传、重复上传/修订恢复、相邻上下文、collection 切换与独立进程持久化重开。本次 DLL 拦截未复现；使用确定性测试向量，不是 BGE 模型质量验收。
- [x] 新增 `required_evidence_groups` 严格标注：组间全部要求，组内任一可替代；按搜索累计结果和最终上下文分别计算覆盖比例/全部满足，保留逐组匹配明细。缺少标注不评分，原 Hit Rate/MRR 口径不变。
- [x] 新增 9 项覆盖指标专项测试通过（约 0.4 秒）：严格契约、可替代来源、稳定 ID 精确匹配、未标注/空结果、旧 Hit Rate 不等于全部覆盖、跨轮搜索与相邻补全/裁剪分离、评分样本对齐及实际报告落盘/对比。
- [x] 两轮来源标注已依据第 9 批清单复核，并更新清单说明与数据集哈希；只读来源校验通过，业务待确认/未审校数量不变。README 已补充标注示例、指标分母和文档级覆盖局限。
- [x] 修改后完整回归 **125 项全部通过**（约 28.5 秒，103 项既有非索引测试 + 13 项索引测试 + 本批新增 9 项）；没有排除索引测试。`pip check`、`compileall` 与实际来源清单核对通过。

验证命令均使用项目 Python：

```powershell
& D:\software\anaconda\envs\rag\python.exe -m unittest discover -s tests -p test_indexing.py -v
& D:\software\anaconda\envs\rag\python.exe -m unittest discover -s tests -p test_evidence_coverage.py -v
& D:\software\anaconda\envs\rag\python.exe -m unittest discover -s tests -v
& D:\software\anaconda\envs\rag\python.exe -m pip check
& D:\software\anaconda\envs\rag\python.exe -m compileall -q backend frontend scripts tests
& D:\software\anaconda\envs\rag\python.exe -m backend.eval.review
```

本批主要文件：修改 `backend/eval/schemas.py`、`metrics.py`、`evaluate.py`、`dataset.json`、`dataset_review.json`、`scripts/test_lightweight.py`；新增 `tests/test_evidence_coverage.py`；同步 README 和本清单。完整套件已恢复通过，无需重复运行部分套件作为替代证明；仍保留部分测试入口供故障定位使用。

测试中出现 `langchain-community` 和 Starlette/AnyIO 的弃用提示，不影响本次通过；后续依赖兼容性整理时再评估迁移，不在本批顺带升级。没有修改 `.env`、业务 PDF、正式数据库/索引或安全策略；业务资料只读，写入及异常清理发生在临时测试目录/独立 collection。

边界：匹配的是来源/稳定 ID，不自动判断条款语义、适用性或答案完整性。报告以第 4 版兼容新增字段；代码与数据集指纹变化仍使新旧运行不能直接对比。未加载真实 BGE 权重或调用外部模型；真实模型基线、依赖锁定、剩余业务审校及生产验收继续待办。

### 第 11 批：模型验收预检与结构化输出检查（2026-09-22）

- [x] 核对第 10 批、README、模型服务与四类 Agent schema；完整回归历史结果仍为 125 项通过，无适用的 AGENTS.md。只核对 API Key 是否配置，不输出凭据；默认 Hugging Face 缓存扫描报告 CacheNotFound，尚不能据此断言所有自定义缓存均缺失。
- [x] 新增模型预检命令，默认仅检查配置/离线缓存；显式 `--live-llm` 才发送固定合成资料，复用生产 StructuredModel、提示词、输入/调用预算和有限重试，检查 Plan/Assessment/Draft/Verdict。最多 8 次模型尝试，总等待上限为配置请求时限与 90 秒的较小值。
- [x] 新增专项测试 9 项通过（约 1.2 秒）：默认不调用远程、报告不覆盖、四类 schema 和行为检查、虚构引用拦截、真实解析器最多 8 次尝试、总时限、异常类型链脱敏、离线/自定义缓存和缺 Key 的受控退出。
- [x] 默认预检完成，当前模型配置对应的 Embedding/Reranker 快照均报告 `cache_missing`，没有下载权重；该结果限定为当前模型名及本机解析的缓存位置，不宣称其他位置不存在副本。
- [x] 沙箱内真实调用首次因连接错误失败；经批准沙箱外重跑通过：Plan、Assessment、Draft、Verdict 全部成功，共 4 次 LLM 调用、约 4.36 秒、模型返回 2,136 tokens。仅发送固定合成数据，没有发送业务 PDF 或真实会话。
- [x] README 已同步默认检查/显式真实调用、缓存及退出码口径、调用上限和验收边界。
- [x] 修改后完整回归 **134 项全部通过**（约 36.6 秒，原 125 项 + 本批 9 项）；包含全部 13 项索引测试。`pip check`、`compileall`、来源清单校验和预检 CLI 帮助检查通过。单元/集成回归本身不调用真实接口，真实接口探针单独执行并记录。

验证命令均使用项目 Python：

```powershell
& D:\software\anaconda\envs\rag\python.exe -m unittest discover -s tests -p test_model_probe.py -v
& D:\software\anaconda\envs\rag\python.exe -m backend.eval.model_probe --report-dir backend/eval/reports
& D:\software\anaconda\envs\rag\python.exe -m backend.eval.model_probe --live-llm --report-dir backend/eval/reports
& D:\software\anaconda\envs\rag\python.exe -m unittest discover -s tests -v
& D:\software\anaconda\envs\rag\python.exe -m pip check
& D:\software\anaconda\envs\rag\python.exe -m compileall -q backend frontend scripts tests
& D:\software\anaconda\envs\rag\python.exe -m backend.eval.review
```

本批主要文件：新增 `backend/eval/model_probe.py`、`tests/test_model_probe.py`；扩展部分测试入口，同步 README/本清单。没有修改 `.env`、业务 PDF、正式数据库/索引或 Windows 策略，没有自动下载 BGE 权重。下一步应准备可信且固定版本的本地模型权重，先验证推理，再用隔离索引生成 classic/agentic 对照基线；保留当前 classic 默认。

本批实际探针报告：`backend/eval/reports/model-probe-68566111ce694d03b303d91988a99cbb.json`（默认预检）、`model-probe-f8735d89b33a4e29adecb702c43441f1.json`（沙箱内连接失败）、`model-probe-3b2f567c9d9246df9637d681945b17ce.json`（沙箱外真实接口通过）。失败记录保留，不用成功报告覆盖。API Key 未打印或改动；缓存检查与探针不写业务数据库/索引。

第 6.1 节“验证当前模型的结构化输出与工具调用”包含两部分，本批只完成当前配置接口的四类 JSON 小规模验证，原生工具调用与更广场景仍未验收，因此不整体勾选。真实模型对比基线继续待办。

预检报告与评估报告分开命名，不写会话数据库、不访问 Chroma 或业务 PDF。缓存目录存在不等于模型权重完整或推理通过；结构化输出探针通过不等于 classic/agentic 业务对比验收，真实 BGE 推理、真实基线、依赖锁定和生产迁移仍待完成。

### 第 12 批：固定本地模型与隔离验收索引（2026-09-22，已完成本批范围）

- [x] 重新读取计划第 9–11 批、DLL 专题、README、模型/索引实现及对应测试；检查项目及上级目录，未发现适用的 AGENTS.md，当前无 `.git`。
- [x] 当前模型仍为 `BAAI/bge-small-zh` / `BAAI/bge-reranker-base`；六项常见缓存环境变量未设置。检查用户 `.cache`、项目树及常见 D 盘模型目录，没有发现权重副本；并非全盘扫描，不排除其他位置的副本。
- [x] 项目 Python 再次成功导入 `torch 2.14.0+cpu`，CPU 求和为 6.0；DLL 拦截未复现，未修改依赖或系统策略。
- [x] 沙箱网络请求因 WinError 10013 失败；按权限流程获准后，从 `https://huggingface.co/api/models/BAAI/...` 读取官方仓库元数据。Embedding 固定 `1d2363c5de6ce9ba9c890c8e23a4c72dce540ca8`，Reranker 固定 `2cfc18c9415c912f9d8155881c133215df768a70`。保留原模型型号，不顺带更换 v1.5。
- [x] 新增 `backend/eval/local_models.json` 固定 commit、大小和上游哈希；`scripts.prepare_local_models` 默认只读验证，显式 `--download` 从官方源下载，禁用隐式 token；拒绝损坏文件覆盖、链接路径和可能改变加载选择的额外文件。每次报告独立命名。
- [x] Embedding 11 个文件已取得并通过上游哈希核对。Reranker 下载两次在临时文件创建时失败；复查库代码发现路径检查后再追加 UUID，使本例路径长达 263 字符，已增加标准 Windows 长路径表示后继续下载。没有改变系统策略或依赖，失败报告保留。
- [x] 新增 `backend.eval.local_acceptance`：校验权重后在全新 UUID 目录离线运行生产模型加载器、合成推理和持久化索引检查；可选只读业务 PDF/DOCX 建库，独立子进程核对索引完整指纹。此工具未调用远程 LLM。
- [x] 新增专项测试 12 项通过（约 0.53 秒），覆盖固定下载参数、哈希/大小/损坏、额外文件、链接属性注入、长路径、离线隔离、有限数值/归一化/排序、缺权重提前退出和报告不覆盖。尚不能用这些模拟测试代替真实 BGE 推理结果。
- [x] 两个模型共 18 个文件下载完成并通过上游哈希校验，成功报告 `backend/eval/reports/local-model-files-585f1a1f97b3467599e4a0d4f326f451.json`；此前失败报告 `6f345bc74fc2423689fcb9ec9bd04e8e`、`4b7651a7d2394e4987ac18facdfee863` 保留。Embedding 为官方 `.bin`，Reranker 选用官方 safetensors，不下载重复的 bin/ONNX。
- [x] 真实离线推理通过：生产加载器读取本地固定权重，Embedding 输出 512 维有限归一化向量，相关/无关合成文本余弦相似度为 0.899022/0.648670；Reranker 为 0.999246/0.00003736，相关文本排序更高。复用既有编码方式，没有在本批改变查询指令或业务检索策略；分数不是正确率。
- [x] 只读解析 `knowledge/` 顶层 13 份业务 PDF，独立业务 collection 生成 39 个片段。另建 2 条合成资料 collection；业务查询用候选 5 / 返回 3 做检索冒烟检查，返回 FAQ、用户使用手册、售后政策来源，不据此断言条款语义完整。独立子进程重开两个 collection 后，文本/元数据/向量完整指纹一致；运行前后模型文件哈希一致。整个真实验收耗时约 27.28 秒，期间 DLL 拦截未复现。
- [x] 修改后完整回归 **146 项全部通过**（约 38.93 秒，既有 134 项 + 新增 12 项），包含全部 13 项索引测试。`pip check`、`compileall`、来源清单核对和新验收 CLI 帮助检查通过。完整回归本身未下载权重/调用真实模型；真实 BGE 验收另行执行。
- [x] README 已同步版本来源、默认只读/显式下载、文件大小与哈希口径、长路径处理、离线验收命令、资产位置及剩余边界。来源清单仍为 6 轮 source_checked、3 轮 needs_business_review、1 轮 behavior_only、36 轮未审校；数据集和来源清单未改动。

本批主要文件：新增 `backend/eval/local_models.json`、`scripts/prepare_local_models.py`、`backend/eval/local_acceptance.py`、`tests/test_local_models.py`；将专项测试加入 `scripts/test_lightweight.py`；同步 README、本清单；新增独立文件校验/验收报告。未修改生产模型加载器、默认 classic 模式、`.env`、业务 PDF、正式索引或数据库，未安装/升级依赖或修改 Windows 策略。

验收资产（请在对照完成前保留，虽然位于 `.tmp` 下也不要随意清理）：

- 权重根目录 `.tmp/bge-models`，下分 `BAAI--bge-small-zh/<完整 revision>` 和 `BAAI--bge-reranker-base/<完整 revision>`；18 个文件合计 **1,230,830,006 字节**。下载以官方上游 LFS SHA-256 / Git blob 哈希校验，另记录全部文件 SHA-256；哈希一致不代替安全审计或质量验收。
- 索引目录 `.tmp/bge-acceptance/d8b3ec774014450eb4d5cda8c257c944/chroma`；业务 collection 为 `acceptance_d8b3ec774014450eb4d5cda8c257c944`，合成 collection 为 `synthetic_d8b3ec774014450eb4d5cda8c257c944`，两者分开。
- 业务索引指纹 `b9ca0d2fe0fa58cb54da76a447c4c720f2c873ef56c32fa7132d8f603c0b2586`。
- 验收报告 `.tmp/bge-acceptance/d8b3ec774014450eb4d5cda8c257c944/local-model-acceptance-d8b3ec774014450eb4d5cda8c257c944.json`，同内容独立保留在 `backend/eval/reports/local-model-acceptance-d8b3ec774014450eb4d5cda8c257c944.json`。报告记录文件哈希、输入 PDF 哈希、依赖版本、推理统计及索引快照，不保存业务正文。

验证命令（均使用项目 Python）：

```powershell
& D:\software\anaconda\envs\rag\python.exe -m unittest discover -s tests -p test_local_models.py -v
& D:\software\anaconda\envs\rag\python.exe -m scripts.prepare_local_models --root .tmp/bge-models --download --report-dir backend/eval/reports
& D:\software\anaconda\envs\rag\python.exe -m backend.eval.local_acceptance --model-root .tmp/bge-models --output-root .tmp/bge-acceptance --knowledge-dir knowledge
& D:\software\anaconda\envs\rag\python.exe -m unittest discover -s tests -v
& D:\software\anaconda\envs\rag\python.exe -m pip check
& D:\software\anaconda\envs\rag\python.exe -m compileall -q backend frontend scripts tests
& D:\software\anaconda\envs\rag\python.exe -m backend.eval.review
```

下载时另在该命令进程设置 `HF_HUB_DISABLE_XET=1`、`HF_HUB_DISABLE_PROGRESS_BARS=1`、`HF_HUB_DOWNLOAD_TIMEOUT=60`；验收进程强制 `HF_HUB_OFFLINE=1`、`TRANSFORMERS_OFFLINE=1`，不调用远程 LLM。原第 11 批预检使用默认缓存位置，因 `.env` 未改而仍可能显示 cache_missing；新权重必须以本批根目录验证，不能把两个不同检查范围混为一谈。

边界与未完成事项：本批完成权重准备、真实离线推理和业务索引技术检查，不是 classic/agentic 问答对照或业务批准；第 7.1 节生产索引迁移总待办不勾选。模型/输入文件/索引哈希是快照，不是隔离事务，期间不要并发修改；CPU 加载/推理/建库没有硬时限保证，子进程重开等待上限 60 秒。真实业务基线、剩余 36 轮审校与 3 轮业务确认、依赖锁定/干净环境复现、生产迁移仍未完成。下一批可复核权重和现有验收索引后，在同一组本地模型路径、collection、检索参数与数据集下运行两种模式，使用隔离会话/日志并逐步扩大真实对照样本；不要仅切换 collection 名而沿用正式数据库目录。

### 第 13 批：固定资产的小规模真实对照（2026-09-22，已完成本批范围）

- [x] 复核第 12 批、README、评估/对比/来源清单/隔离验收代码和对应测试；再次检查未发现适用 AGENTS.md。
- [x] 新增 `backend.eval.paired`，默认预检，`--live` 才运行真实问答。复核固定模型文件、13 份输入与验收索引，选择固定 6 案例/7 轮并保留完整多轮与原案例映射；不改主数据集。两种模式前后重新核验资产/配置/代码，拒绝变化后继续比较；日志隔离，复用评估器临时会话。预热使用合成资料，不计入问答延迟。
- [x] 新增 8 项专项测试通过（约 0.42 秒）：选择/多轮映射、未审校/待确认样本拒绝、权重/来源/索引变更、缺失资产受控退出、两模式同条件/关闭裁判、核验失败提前停止、可比但有执行错误时不标成功。默认预检通过，报告目录 `backend/eval/reports/paired/4d75a6f59c584a9285cb7b8c5a4bab81`。
- [x] 使用同一组已预热本地模型和检索配置执行真实 classic/agentic，各 7 轮全部 answered、零执行错误；前后及两模式资产/配置/代码指纹一致，成对状态 completed、comparison.comparable=true。逐轮审阅已完成，记录为助手文本检查而非业务批准。
- [x] 沙箱内首次运行两种模式各 7 轮均为 model_error，trace 记录 OpenAIConnectionError；报告目录 `backend/eval/reports/paired/34754415bd3846b2895b4d125cfae142` 原样保留。成对运行状态为 completed_with_errors，输入可比不代表有效质量基线。
- [x] 沙箱外重跑首次被自动审批拒绝：缺少将业务资料发送当前 DeepSeek 接口的明确授权。随后用户明确回复“批准本次业务对照外发”，再按原范围申请并执行；未绕过拒绝，没有扩大案例或数据用途。
- [x] 修改后完整回归 **154 项全部通过**（约 37.36 秒，原 146 + 本批 8），包括全部 13 项索引测试；pip check、compileall、来源清单核对通过。
- [x] README/本清单补齐实际对照结果和剩余边界；原始两模式报告、成对报告和逐轮 `review.md` 已保存。

范围：首批使用原案例 1、2、3、41、42、44（从 0 开始），全部轮次已有 source_checked 或 behavior_only 记录；不纳入仍待业务确认的进水/保内人为损坏歧义案例，不修改主数据集或来源清单。关闭额外 LLM 裁判，保留未评分 null。真实问答会向当前配置 LLM 发送问题、检索到的业务资料及本次隔离会话历史；不发送原有真实会话。

本次成功报告目录：`backend/eval/reports/paired/a2ad219ec6dc44769d08169eca7dd29c`。

- `classic-f5c38584e0904a6dae2d0a81f6d3325a.json`、`agentic-502efcbe11e44267b8640147b2695a06.json`：两个原第 4 版报告，包含实际回答/证据/统计。
- `paired-evaluation-a2ad219ec6dc44769d08169eca7dd29c.json`：资产哈希、原案例映射、比较结果；`dataset.json` 为本次未改变标注的子集；`traces/` 为本次隔离日志。
- `review.md`：7 轮逐项文本审阅、指标分母、待修问题及原始报告链接。不是业务负责人签字，也没有回写来源审校状态。

| 指标 | classic | agentic | 口径 |
| --- | --- | --- | --- |
| 执行错误 | 0/7 | 0/7 | 全部轮次 |
| 来源 Hit Rate | 1.0 | 1.0 | 6 轮来源标注 |
| MRR | 0.9167 | 1.0 | 6 轮来源标注 |
| 联合行为 | 0/6 | 6/6 | classic 无结构化引用、问候仍检索；不能等同答案正确率 |
| 平均耗时 | 9.259 秒 | 19.587 秒 | 本地模型预热约 14.234 秒单列，不计入 |
| P95 | 10.328 秒 | 26.578 秒 | 7 轮最近秩法，本次等于最大值 |
| LLM 调用总数 | 14 | 25 | 不包含额外裁判，裁判未运行 |
| 工具调用总数 | 7 | 15 | 含相邻片段读取 |
| 提供商 Token 总量 | 13,617 | 45,494 | 用量统计，不等于货币成本 |

发现的未修问题：两模式都对原案例 2 的无型号收费问题列出 X1 价目表，回答未明确型号适用范围；classic 在原案例 44 第 2 轮推荐资料中的占位电话 `400-XXX-XXXX`；agentic 在保修期限/续航问题中扩展未被询问的进水政策/软件版本说明。后者部分有文本依据但适用性及必要性仍需控制；已知进水歧义没有因本次不选该问题而自动消失。行为、来源、引用 ID 指标未捕捉这些问题，不宣称 Agentic 质量全面达标。

本批主要文件：新增 `backend/eval/paired.py`、`tests/test_paired_evaluation.py`；更新部分测试入口、README、本清单，新增独立报告和审阅记录。未改变生产流程/提示词、默认 classic、`.env`、业务 PDF、主数据集/来源清单、正式数据库或索引；本地验收索引仅用于读取检索，前后指纹一致。本批无依赖升级或安全策略修改。

验证命令为项目 Python 下 `-m unittest discover -s tests -p test_paired_evaluation.py -v`、完整 `-m unittest discover -s tests -v`、`-m pip check`、`-m compileall -q backend frontend scripts tests`、`-m backend.eval.review`。预检/真实运行命令见 README 第 10 小节；`--live` 真实调用已获本次明确外发批准，失败与成功报告均保留。

边界与下一批：仅 6 个案例、7 轮、classic 先/agentic 后的一次运行，没有交错重复，没有追问/证据不足标注子集；模型别名版本仍不能冻结。第 5.1/8.3 全业务基线与质量改进的总待办仍不整体勾选。下一批优先为上述具体缺陷补回归样例并修复，然后在新代码版本下重新运行两模式，不能忽略代码指纹差异强行比较旧报告。剩余 36 轮审校、3 轮业务确认、依赖锁定与生产迁移仍未完成。

### 第 14 批：回答范围约束、占位电话保护与复测（2026-09-22，本批代码与验证完成）

- [x] 重新核对第 13 批、README、真实报告及生产生成/校验代码；再次检查无适用 AGENTS.md。
- [x] 增加两模式共用的回答范围规则：未知型号先给通用收费结构，具体报价明示型号及条件；使用已确认历史，不从检索结果猜型号；压缩无必要的进水政策/固件增量扩展，同时保留当前问题的必要限制。
- [x] 增加窄范围占位电话检测：生成回答命中后最多修复一次，仍不合格返回 validation_failed；classic 修复继续使用既有调用/输入/时间预算，agentic 复用原有一次修复。引用摘要对匹配到的占位电话做明确标记，不修改原始证据或索引。
- [x] 新增 12 项专项测试通过（约 2.44 秒）：常见占位电话/全角字符/正常号码与 Markdown、引用截断前标记、两模式一次修复与失败退出、正常回答无额外调用、修复调用预算和网络故障、仅保存修复后正文、语义 verdict 问题传递与版本词不硬屏蔽。初次测试发现加粗数字电话误判与紧邻文字漏检，已修复并复测通过。
- [x] 完整回归及最终代码真实复测完成；中间失败与最终结果分别保留，见本节记录。
- [x] 索引专项 13 项独立复测通过（约 40.41 秒），此前 Chroma 错误未复现，原因尚未确认，未给索引操作添加自动重试或忽略失败。
- [x] 首轮真实复测保留在 `paired/bdfebc60576b4f1983b22bbf45f6fd37`：classic 7 轮 answered；agentic 6 轮 answered、1 轮 validation_failed（原案例 2 通用收费），无执行 error 不等于所有问题回答成功。此前无型号价目表/占位号码未在正文复现，但仍有快递建议及进水示例扩展，不能宣称范围问题全部解决。
- [x] 为诊断真实校验失败，新增仅 debug/评估报告返回的 `validation_feedback`（来源、修复轮次、问题摘要）；默认 API 与默认 trace 不落问题正文，只记录来源及数量。payload 增加原始 user_question，保留 resolved question；避免只靠可能扩展过的子问题判断答复范围。新增相关隔离测试后专项合计 13 项通过（约 2.65 秒）。
- [x] 在同一授权范围内单独重放通用收费问题，诊断报告 `.tmp/bge-diagnostics/bd03fefe5f8b441a8f5985ccd6a9882c/result.json`：首稿仍列型号价目表；修复稿又加入未获证据支持的型号差异和不必要追问，验证器另对无具体报价的答复要求型号。基于实际反馈修正提示：通用问题仅保留资料范围内费项、删除无关 claim 后不再添加推断/追问；区分具体价格与通用结构的校验要求，明确原始问题而非扩展子问题是范围边界。另明确只问运费时不推荐快递、只问非人为保修期限时不枚举人为损坏示例。保留此失败诊断，不宣称旧失败通过。
- [x] 最终代码修改后独立完整回归 **167 项全部通过**（约 39.53 秒，原 154 + 本批 13），含全部 13 项索引测试；pip check、compileall、来源清单校验再次通过。此前 Chroma 单次错误未复现，根因尚未确认，不称已永久修复。单元/集成回归与真实模型复测分开记录。
- [x] 首次完整回归运行 166 项，165 通过、1 错误（约 39.44 秒）：`test_separate_collections_allow_switch_and_rollback` 的 Chroma get 返回 `InternalError: Error finding id`。不是 DLL 拦截；新加 12 项均通过。后续独立索引专项及最终完整回归通过，未复现该错误，未据首次运行宣称完整通过。pip check、compileall、来源清单与固定资产预检通过，预检目录 `paired/786c098ce08a4de29566cbe1b65c2bfa`。
- [x] 在此前已批准的同一 6 案例/7 轮与相同目标接口下复测两个模式，逐轮核对实际缺陷；旧报告保留，不忽略代码指纹变化强行比较。最终两模式均 7 轮 answered、零 error，成对输入可比；只是小样本结果，不是业务质量整体通过。
- [x] README 和本清单记录结果、原始报告位置和未完成事项。
- [ ] classic 的无型号通用收费问题仍可能展开具体价目表，需要进一步可测的语义/适用性检查，不能当作本批已解决。

边界：型号适用性、必要条款与问题相关性依赖模型理解，本批提示词不能提供确定性语义保证；电话检测仅覆盖已定义的常见电话格式和连续占位字符，不是完整联系方式验证器。

最终报告目录 `backend/eval/reports/paired/63b4bb0e59c2411eba99b35fe858ca58`：

- `classic-bdd160466cf640e3ad213bb4f475f098.json`、`agentic-c1e230b44fb9472080ed1e0b8b8e3928.json` 和 `paired-evaluation-63b4bb0e59c2411eba99b35fe858ca58.json`；`review.md` 为助手逐轮文本审阅，非业务批准。
- 最终平均问答耗时 classic 9.094 秒、agentic 18.569 秒；P95 10.266 / 27.219 秒（7 轮最近秩法，本次等于最大值）；LLM 调用 14 / 27，工具 7 / 14，提供商 Token 16,112 / 61,824。预热约 14.968 秒单列。两模式来源 Hit Rate 均为 1.0（6 轮）；未运行额外裁判，相关指标 null。
- Agentic 通用收费首稿仍越界列价目，模型校验指出问题，一次修复后只保留收费项目与资料范围内运费说明；本次其它案例未再出现进水例子、固件增量或快递建议扩展。不能用单次成功声称稳定语义保证。
- classic 最终通用收费再次列出具体价格，未明确 X1，仅称“现有手表维修资料”，型号适用范围问题仍在；其它回答本次未出现占位电话和上述扩展。运费“由您承担”比原文“不含运费”更强，也应避免排除条款被扩写成无条件责任承诺。
- 两模式本次未在最终正文输出占位电话；真实调用没有触发程序电话修复，电话修复路径以专项注入测试验证。实际 Agentic 的一次修复属于语义范围校验，二者不混淆。

本批主要文件：新增 `backend/services/answer_policy.py`、`tests/test_answer_policy.py`；修改 `backend/agent/prompts.py`、`nodes.py`、`schemas.py`、`state.py`、`backend/rag/qa_chain.py`、`backend/services/chat.py`、`backend/eval/evaluate.py`、部分测试入口、README、本清单。诊断重放脚本为 `.tmp/diagnose_scope.py`，诊断副本已保留在首轮报告目录。原文保留的旧 `backend/rag/prompt.py` 模板没有线上引用，本批未顺带重写该历史辅助模块。

验证均使用项目 Python；专项 `-m unittest discover -s tests -p test_answer_policy.py -v`、索引专项、最终完整回归、pip check、compileall、来源清单检查通过。未升级依赖、修改 `.env`/业务 PDF/主数据集/来源清单/正式索引或 Windows 策略。真实调用沿用此前明确批准的同一业务数据范围和同一接口；验收索引只读检索，前后指纹一致。

下一批优先：为 classic 增加有限的适用性校验并测量成本，补充未知型号/已知型号/多轮型号/通用规则的对照，防止过度追问或拒答。默认 classic 未切换，剩余 36 轮来源审校、3 轮业务确认、真实对照扩展与重复运行、依赖锁定/干净环境复现和生产迁移仍未完成。

### 第 15 批：classic 有限语义校验与通用收费保护（2026-09-22，本批代码与验证完成）

- [x] 复核最新文档、classic/agentic 生成校验、预算和测试；重新检查项目祖先及项目内未发现适用 AGENTS.md。
- [x] classic 增加基于原问题、角色历史和实际证据的 Verdict 校验，检查型号来源、报价适用范围与扩大承诺；占位电话与语义问题共用最多一次修复，修复稿再次校验。问题摘要仅 debug/评估返回，默认 trace 仅记录来源和数量。
- [x] 新增 13 项专项测试通过（约 1.64 秒），覆盖未知/当前/历史型号、角色历史、通用说明、运费责任、共享修复次数、保存隔离、调用/输入预算、JSON 上限、超时与连接故障。使用脚本化 Verdict 验证控制流，不将模拟通过等同实际语义准确。
- [x] 完整回归 **180 项全部通过**（约 39.67 秒，原 167 + 新增 13），含全部 13 项索引测试；pip check、compileall、来源清单校验通过。来源清单仍为 36 轮未审校、3 轮待业务确认。Chroma 历史单次错误与 DLL 拦截本次未复现，不声称根因已解决。
- [x] 在原已授权 6 案例/7 轮范围内完成三版真实对照，逐轮记录成本和缺陷；旧报告均保留。最终版结果见下方，不将不同代码版本混为重复运行。
- [x] 首轮 classic 7 轮 answered，目录 `paired/08b46007631c42cbb9e2f2954d41cfa7`；通用收费首稿被语义校验拒绝并修复，不再列价目表。但修复稿追加了无必要型号追问，多轮运费仍写成自行承担，二者被总 Verdict 放行。保留报告，不能把运行完成解释为范围缺陷全部解决；待同轮 agentic 完成后再调整代码。
- [x] 首轮成对运行已 completed 后再修改：classic 改为 `ClassicVerdict` 四个必填严格布尔检查（事实支持、型号/范围、追问必要性、责任支持）。程序汇总，任意 false 或非空 issues 均不放行；遗漏字段、字符串布尔或额外总 supported 字段视为结构化输出错误。为 false 且未写 issues 提供明确修复要求。不增加校验调用次数，仍需真实复测而非保证模型判断可靠。
- [x] 第二版专项 **16 项通过**（约 1.60 秒，新增 3 项契约测试）；该版完整回归 **183 项全部通过**（约 40.37 秒），含全部 13 项索引测试；pip check、compileall、来源清单再次通过。180/183 项均为中间版本结果；183 项日志 `.tmp/batch15-final-unittest.log` 保留。
- [x] 第二轮 `paired/3bb3c47103c94c8891db8233868a824a` 已完成，两模式各 7 轮 answered。四项校验实际修复了多余型号追问和运费责任扩大，但通用收费修复稿又列数字价目表并被放行。保留这一反例，不把分项布尔当作语义正确保证。
- [x] 第三版在原改写调用中增加 `ClassicRewrite.pricing_intent` 必填枚举，只依据原问题及角色历史、在检索前分类 general_fees / specific_price / other。通用收费分支增加数字金额格式检查，原稿/修复稿均执行，命中后与其他失败共享一次修复；具体价格分支不受此格式规则阻断，仍需语义校验。默认 trace 仅新增枚举，不存原问题。
- [x] 第三版专项 **21 项通过**（约 1.90 秒）；新增 5 项覆盖定价意图契约、跨币种数字金额、通用分支拦截、修复稿不能重引报价、具体价格保留。意图判断仍依赖模型，金额规则有格式边界，不能声称任意金额文本都能识别。
- [x] 第三版最终完整回归 **188 项全部通过**（约 38.30 秒，原 167 + 新增 21），含全部 13 项索引测试；pip check、compileall、来源清单校验再次通过。日志 `.tmp/batch15-v3-unittest.log`。未修改生产索引、业务资料、依赖或安全策略。
- [x] 最终成对运行 `paired/4a07b01bd06b4589b3a38e41b7d6b460` completed，两模式各 7 轮 answered，零 error，comparison.comparable=true；资产/代码/配置运行前后核验一致，最终逐轮审阅已写 `review.md`。
- [x] 更新 README 与本清单，保存最终结果及前两轮反例。默认 classic 不变，主数据集/业务 PDF/正式索引不修改。

边界：模型语义检查不提供确定性正确保证；正常 classic 增加一次校验调用，最多两次生成、两次语义校验，另有一次查询改写；结构化 JSON 修复仍受既有最多两次尝试及总预算约束。不新增检索循环，不因校验不可用而放行未验证答案。

最终报告目录 `backend/eval/reports/paired/4a07b01bd06b4589b3a38e41b7d6b460`：

- `classic-a646c48019574bd19831d16b27723ad9.json`、`agentic-bed22da1103546e6b40a2a964860c458.json`、`paired-evaluation-4a07b01bd06b4589b3a38e41b7d6b460.json`，以及逐轮 `review.md`。
- classic 通用收费被正确分类为 general_fees，首稿数字价目被程序检查拦下，一次修复后只保留收费结构及资料范围说明，不再追问型号。多轮 X1 换屏保持299元，模型校验拒绝“运费需另行承担”，修复后说明资料未明确承担方。其余5轮无失败反馈。
- agentic 本次7轮均无失败反馈，通用费用未展开价目表；本批没有将 classic 的新定价意图/金额规则移植到 agentic，不把本次未复现当作稳定保证。
- 平均耗时 classic **10.027 秒**、agentic **17.940 秒**；P95 **11.329 / 26.578 秒**；模型调用 **24 / 25**，工具 **7 / 14**，提供商 Token **45,107 / 55,251**；预热15.125秒单列。来源 Hit Rate 均1.0（6轮），MRR为0.9167/1.0，联合行为0/6与6/6；classic无逐条引用且问候仍检索，不能将行为分数等同答案正确率。额外裁判关闭，语义质量评分仍null。
- 本批三版共42次问答、151次模型调用，提供商总计309,282 Tokens；上述最终版指标只统计最终14次问答，不将试错费用隐藏成一次运行用量。未查询货币价格，不将Token直接换算成金额。

本批文件：新增 `tests/test_classic_validation.py`（21项）；修改 `backend/rag/qa_chain.py`、`backend/services/answer_policy.py`、`backend/agent/schemas.py`、相关旧测试与部分套件入口、README、本清单及独立报告。未改 `.env`、业务PDF、主数据集/来源清单、正式数据库/索引、依赖或Windows策略；无Git仓库。金额检查不写死业务产品或金额，仅在模型声明的通用收费分支执行，可能漏掉中文金额或无币种单位报价，词法也有歧义；意图错分仍可能导致漏检或过度限制。

下一批：优先推进剩余36轮来源审校与3轮业务政策确认，在审校完成范围内扩大未知/明确/历史型号、追问及证据不足真实评估，并在同一最终代码版本交错重复测量稳定性和成本。classic必要追问仍为 answered 文本而无pending，需另行设计状态兼容；agentic仍依赖语义模型检查。依赖锁定/干净环境复现、日志脱敏与访问管理、生产迁移尚未完成。默认模式不切换；本批助手文本审阅不代表业务批准。

### 第 16 批：技术类参考答案审校与案例指纹（2026-09-22，本批完成）

- [x] 复核第15批、README、来源清单、校验代码及相关测试；重新检查未发现适用AGENTS.md，无Git仓库。
- [x] 只读提取9份技术文档的逐页文本，核对计划审校的20轮：原案例5、8、15、19、21、25–36、38–40。发现型号泛化、投屏Android条件、无线充电器要求、固件更新步骤及“最新版本”时间范围等遗漏，准备修正并记录精确来源。
- [x] 来源清单增加第2版，每条审校记录绑定整个案例（包括多轮上下文与全部标注）的语义内容哈希；任何同案例变更使对应记录失效，即使整体数据集哈希被刷新也会发现。第1版兼容读取并显式报告绑定完整性；不提供自动刷新哈希消除错误的命令。
- [x] 完成20轮参考答案修正与逐页摘录，问题文字/案例顺序/行为标签不变；案例26和34新增一份补充expected_sources以覆盖充电器及降噪限制。原有10轮所在案例经结构比较均未改变，状态/摘录保留后绑定案例指纹。校验consistent=true：26轮source_checked、3轮needs_business_review、1轮behavior_only，剩余16轮。修改前后原始文件独立保存在 `backend/eval/reviews/batch16/`。
- [x] 新增7项测试，来源校验专项16项全部通过（约0.93秒）：第2版必填指纹、仅刷新总哈希仍拒绝已变答案、前后轮上下文变更、无关案例不失效、标注/排序变化、格式变化和第1版兼容。完整回归 **195项全部通过**（约40.31秒，原188+7），含全部13项索引测试；pip check、compileall、来源清单一致性通过。
- [x] 原固定6案例/7轮离线预检通过，报告目录 `backend/eval/reports/paired/45a03be6582546a6969e494aab27c7db`；权重、13份原始输入和独立验收索引仍符合第12批记录。未调用LLM、未扩大选择范围，没有将新审校数据当成真实问答已经通过。
- [x] README与本清单记录最新195项、审校数量、案例指纹边界和剩余事项；`backend/eval/reviews/batch16/README.md`逐项记录本批20轮修改及修改前后快照。

边界：本批是项目文档文本依据核对，不是设备参数的外部真实性验证或业务批准；健康/安全类问题不纳入本批实质审校。案例指纹检测陈旧绑定，不证明审校人员实际完成语义检查，不能防止同时人为改写记录和所有哈希。原始PDF、正式数据库和索引不修改。

数据集SHA-256从 `20851cf5c26436cd2469610c6583f8bdd861b0156fdbdc9f4c09e3284efe74b4` 变为 `22c47b056072489dec6ec27409f16bccc55c929d44728f496b7570245addc199`。逐案例比较确认仅20个expected_answer变化，案例26/34各补充expected_sources；所有问题、顺序、keywords和行为标注不变。旧10条审校记录除新增case_sha256外逐字段相同。来源清单引用11份PDF；摘录按文件哈希、1起算页码和文本核验，未渲染做版式审校。

主要修正：手机/电视/耳机答案限定资料型号；NFC投屏补Android 10+；充电补官方充电器条件；固件更新补连接/开机步骤；V2.3.1只称资料中最新记录，不宣称线上当前最新；降噪补低频/人声边界；耳塞价格只在型号确认后条件性使用。source_checked仅为来源文本核对，尚未获得业务批准。

代码修改为 `backend/eval/review.py`，测试为 `tests/test_eval_review.py`。第2版case_sha256覆盖验证后整个案例，所有多轮和标注均纳入；同案例任一轮改动会保守地使所有该案例记录失效。第1版仍只读兼容，输出review_schema_version、case_binding_complete及unreviewed_positions；第1版若提供案例哈希也校验它。不自动重写清单。一次性迁移脚本 `.tmp/review_batch16.py` 校验原数据集固定哈希、暂存文件验证后写入；审计快照独立保留，不能作为自动批准工具。

验证全部使用项目Python。完整日志 `.tmp/batch16-unittest.log`，预检日志 `.tmp/batch16-preflight.log`；此前测试数量保留为历史，不冒充当前结果。依赖与Windows策略未修改，已知弃用提示未顺带升级；DLL/Chroma历史故障本次未复现。

未审校原案例索引为6、7、9、10、11、12、13、14、16、17、18、20、22、23、24、37；原0、4、43继续待业务确认。下一批可先核对其余一般操作8轮，再单独处理进水/防水、划伤、心率和健康安全类8轮，政策歧义需业务决定。新增样本真实评估尚未运行，扩大业务外发范围不能沿用原6案例授权；先完成可审阅的本地样本选择再处理相应授权。依赖锁定/干净环境复现、classic追问状态兼容、交错重复评估、日志脱敏/访问管理及生产迁移仍未完成。

参考：

- [LangGraph 官方 API 概览](https://reference.langchain.com/python/langgraph/overview)
- [LangGraph 官方文档](https://docs.langchain.com/oss/python/langgraph/overview)

### 第 17 批：严格校验与矛盾结果拒绝放行（2026-10-20）

- 核对祖先/项目内无适用AGENTS.md、无Git仓库；阅读README、第13节及相关第4/5/14–16批，确认F01仍存在。
- 先增加 `tests/test_agent_verdict.py` 12项回归，未改生产代码时实际运行失败（19个含子测试失败断言），证据 `.tmp/batch17-red.log`。
- 修改 `backend/agent/schemas.py`：Verdict.supported使用StrictBool；failure_issues统一非空issues及false的失败判定。`nodes.py`与`backend/eval/model_probe.py`共用判定。不要求issues必填，保留原空列表默认；supported仍必填。缺字段/非法布尔由已有结构化解析最多尝试两次处理，不把JSON重试等同答案修复。
- 专项12项通过（3.742秒），包含非法字符串/数值布尔、缺字段、正常通过、JSON纠正、矛盾结果一次修复成功/重复失败、false缺issues回退、调用/输入/时间预算耗尽、探针拒绝矛盾结果。正常答案4次调用，修复路径6次；失败不会返回未验证正文或引用。
- 完整离线回归 **207项通过，47.811秒**，包含13项索引测试。日志 `.tmp/batch17-green.log`、`.tmp/batch17-unittest.log`；pip check无冲突，compileall通过，来源校验consistent=true（26/3/1，16轮未审校）。
- 本批生产代码指纹（run_identity的code_sha256）：`e57772fd4e2610a3e426c6f29740c24812ea36593063b95cb209b1ec17b9ed45`。后续修改会改变指纹，不把不同版本测量混用。

边界：F01代码与离线回归已关闭；未调用远端模型，未复跑固定资产预检，未修改数据集、凭据、PDF、权重、索引、依赖或安全策略。严格契约不能保证模型语义判断正确。按用户指定顺序，下一批独立处理F04，再F05、F06；默认classic保留。

### 第 18 批：classic追问状态与续接（2026-10-20）

- F04小批：修改schemas、answer_policy、qa_chain、chat，新增test_clarification；不增加正常路径调用数、不改Agent图、不扩大修复次数。
- ClassicRewrite在现有改写调用中提供search/clarify/greet和clarification；必要追问保存与Agent相同的question/clarification pending。ClassicVerdict增加response_status，让检索后发现必要条件缺失也能创建pending。默认值兼容旧适配器，但模型提示要求显式输出；旧HTTP字段完整保留。
- 两模式读取同一pending：补条件续原问题，新问题替换待办，成功回答/问候清空；模型/存储错误不清空。pending的resolved query属于解释上下文，不是用户确认事实。
- 专项7项通过（1.443秒，`.tmp/batch18-clarification.log`），覆盖未知型号、明确型号续接、通用收费、检索后追问、双向切换模式、问候清空及非法契约；既有classic专项21项通过（1.898秒，`.tmp/batch18-classic.log`），含当前/历史型号、助手猜测、一次修复和预算。
- 尚未重测真实模型语义；脚本模型只证明状态传递和受控分支，不能保证任意问题意图识别正确。未新增检索循环，未切默认模式。下一批F05补后续节点角色历史，再F06会话并发与客户端重试。

### 第 19 批：Agent后续节点核对角色历史（2026-10-21）

- 恢复时重新核对实际代码与第17/18批日志，修复README中重复的第18批摘要。第18批恢复检查214项通过（62.873秒，`.tmp/batch18-resume-20261021-unittest.log`）；该运行期间开始了F05改动，不作为最终F05版本的完整证明，随后另跑全套。
- F05修改仅为nodes.payload传递已有有界history/pending，prompts区分用户明确陈述、助手猜测、改写与pending；用户最新纠正优先。评估/生成/校验均能独立核对用户型号来源，不再只有改写结果。
- `tests/test_agent_history.py`两项（含三组角色反例）通过，1.426秒，日志`.tmp/batch19-history.log`；覆盖改写擅加型号、助手猜测、真实用户确认、历史字符限制与全输入预算，默认trace不落历史正文。
- 边界：传递有界角色历史不等于确定性型号抽取或语义正确保证；历史被截断时仍需模型必要追问，不把pending当已确认事实。未新增模型调用、未改正式会话、无业务外发。

第19批最终完整回归216项通过（40.521秒，`.tmp/batch19-unittest.log`），此版本后再开始F06。

### 第 20 批：同会话并发与客户端重试（2026-10-21）

- 修改conversation/chat/api.chat/errors/frontend.app及测试入口；SQLite新增session_requests和request_results，不改旧历史表。模型调用前短事务占用会话，冲突返回session_busy；成功结果、pending及两条历史同事务提交。占用有效期不超过原请求预算；save核对owner及期限，过期请求不能写入，也不能释放新请求的占用。没有持有长事务等待模型。
- 可选request_id需稳定session_id，绑定问题/模式/debug口径；同键异请求冲突，同键已完成请求重放。前端失败后再输入同一问题沿用键，新问题/新会话生成新键。错误未缓存成功；失败后重试可能重新产生外部调用成本，未获得的提供商Token仍未知。
- 重放返回原trace_id和生成阶段usage，以及本次replay_usage；缓存生成后、提交前快照，trace_status=unknown且显式标记usage_scope，不声称重放有最终收尾统计。身份、访问与留存控制仍待F03/F13；不把客户端键当用户身份。
- 首轮9项专项通过（2.341秒，`.tmp/batch20-session.log`）；预算12项通过（3.842秒）。完整首次227项有1错误（`.tmp/batch20-unittest.log`）：原50ms模型超时测试实际超在新建DB，随后临时文件清理遇WinError32。预建表并用200ms且断言进入模型后测试预算，不忽略失败或放宽生产期限。旧MagicMock存储也补reserve_request接口返回值。
- 中间227项通过（39.826秒，`.tmp/batch20-final-unittest.log`）；补充并发拒绝时debug评估字段完整性后，最终 **228项通过，39.097秒**（`.tmp/batch20-final2-unittest.log`，含13项索引）。会话专项现12项，覆盖独立进程、并发条件、丢失提交回执、超时重试、键冲突、事务回滚、旧入口和过期owner。
- 多进程保证仅针对共享同一本地SQLite文件的服务进程，系统时间调整可能影响占用时长，但owner栅栏仍拒绝旧请求写入。多主机/网络文件系统、恰好一次远端计费、进程崩溃后恢复原模型响应不作保证。低层save_turn兼容旧调用；所有在线请求须经answer_question。

### 第 21–22 批：续接第16批完成剩余来源文本核对（2026-10-21）

- 第21批先核对一般操作7/10/12/13/16/17/20/23，补型号、必要步骤、原装底座和适当回答范围；第22批再核对6/9/11/14/18/22/24/37，处理防水、进水、心率、胶圈、起搏器、孕妇、划伤及耳机防水。
- 修改仅dataset.json/dataset_review.json及审计记录；原问题/顺序/keywords保留，新增16轮状态与检索目标，11轮必要来源组。一般操作8轮标answered；安全类18/22/24仍待专业/业务确认，22/24暂定insufficient_evidence目标，不当成已批准样本。
- 最终来源检查consistent=true、case_binding_complete=true：39轮source_checked、6轮needs_business_review、1轮behavior_only，0轮未审校。原0/4/43案例与审校记录完全保留，所有旧已审案例记录未刷新哈希。来源新增真实核对的配件指南与安全须知；没有只刷新总哈希来通过校验。
- 第21批初次暂存缺来源登记被校验拒绝，失败快照保留`reviews/batch21`；最终快照在`reviews/batch21-final`，专项16项通过0.803秒。第22批快照在`reviews/batch22`；changes.json列逐字段前后差异，来源记录含页码/摘录/文件及案例哈希。一次性脚本`.tmp/review_batch21.py`、`review_batch22.py`绑定旧版本并先检查暂存后发布，不是自动批准工具。
- 具体业务/专业问题已列`backend/eval/reviews/batch22/README.md`，涉及保内进水/免费简写/运费、植入设备、孕妇合规材料、抛光膏适用性。未作业务决定，也未向外部发送资料。
- 环境没有pdftoppm、fitz或pypdfium2；本批只读完整页文本并校验摘录，没有修改PDF或做版式验收，不将文本一致称为医疗有效性、产品性能或生产质量验收。

第22批来源专项首次因旧测试强制要求“仍有未审校案例”失败（.tmp/batch22-review-tests.log）；更新为明确核对0轮未审校、6个待决案例集合，增加与第16批快照对比原0/4/43未变。最终16项通过0.797秒（.tmp/batch22-review-final-tests.log），不削弱指纹与来源校验。

### 第 23 批：本地选择、交错重复与独立裁判记账（2026-10-21）

- 新增selection.py/selection.proposed.json，修改paired.py：可配置案例、1–5次重复、起始模式及保守模型调用预算，绑定数据集哈希；保留完整多轮案例及来源准入限制。每组反转先后顺序，分别核对同一配置/代码/索引/资产指纹，保留每组报告与失败；未知用量不补0。
- 提案10案例11轮×两模式×2次=44问答，最多440模型调用、792000输出Token，额外裁判关闭；输入Token与货币费用未知。固定模型、13份原始PDF及验收索引预检通过，目录backend/eval/reports/batch23-preflight/bd964325430e4129bd7f0bbae288946a；日志.tmp/batch23-preflight.log。预检不是问答执行。
- 新增judge.py：独立最多3次/60秒裁判，受现有输入与配置请求期限限制，reference_correctness核对参考主张/条件/责任；调用、Token、逐项耗时和失败分别记录。evaluate.py分列执行成功、validation_failed、引用ID、语义及复杂任务完成，人工未审后两项保持null。旧同步评分辅助保留，但新评估入口不再使用。
- 评估专项52项通过4.802秒，成对专项8项通过0.400秒；完整232项通过39.136秒（.tmp/batch23-unittest.log，含13项索引）。新增4项检查交错顺序、失败保留/未知成本、清单契约、参考条件进入裁判及裁判输入/超时预算。
- 已向本窗口提出具体外发授权问题（目标api.deepseek.com/deepseek-chat，全部13份PDF可能检索到的片段及隔离评估问题/历史，44问答/440调用上限）；尚未收到批准，不调用业务模型。历史授权不得沿用。
- 未完成边界逐项见backend/eval/SCENARIO_REVIEW.md：真实未知型号追问/无答案/冲突/注入/工具故障覆盖仍需扩展，不能以离线脚本或10案例提案冒充完整真实质量验收。业务待决6轮不自动纳入正常通过样本。继续不依赖外发授权的部署本地工作。

第23批授权结论：用户明确选择“仅继续本地工作，暂不外发”；后续不再把待答授权当作可继续真实评估，所有业务外发未执行。

### 第 24 批：构建上下文隔离（2026-10-21）

- 新增.dockerignore默认拒绝，仅允许源码/依赖；Dockerfile显式COPY并增加frontend target，Compose前端不再启动时pip安装，端口改回环绑定。知识/评估数据/身份文件通过运行时挂载。
- 静态检查显式COPY和无现场安装通过。docker --version实际失败（命令未安装），没有构建镜像或检验最终镜像内容；F02/F09仅本地配置完成，部署验收受阻。

### 第 25 批：HTTP身份、会话归属和配额（2026-10-21）

- 新增services/access.py，修改config、三个API路由、前端、Compose、.env.example及测试。未编辑.env，未创建/显示生产密钥。local只接受回环，required校验独立用户令牌摘要；Compose强制required。
- 会话所有权及分钟请求/每日最坏调用额度用SQLite事务管理，未分配的旧会话拒绝自动认领；普通用户不能上传/评估。客户端重试键不是身份。配额是保守调用预算，非实际费用，不把未知Token估成已知。
- 身份专项7项通过0.459秒（.tmp/batch25-access.log），含未认证、错令牌、跨用户session、旧历史、普通用户管理拒绝、管理员正常评估、请求/调用额度、远端伪造转发头和损坏配置。索引/评估旧API测试改用临时安全数据库和回环客户端，避免碰正式数据库。
- 配置、边界及尚需运维落实的TLS/文件访问控制记录在DEPLOYMENT.md。未建立生产用户、未迁移真实会话归属，未验证公网部署。

第25批完整首次239项有1失败（.tmp/batch25-unittest.log）：同一评估接口测试先后预留460和598调用，达到1000日额度，实际返回429而非其原预期的注入故障500。该测试将隔离测试额度设10000，生产额度未放宽；最终239项通过43.011秒（.tmp/batch25-final-unittest.log）。

### 第 26 批：记录依赖闭包与干净环境尝试（2026-10-21）

- 新增requirements.lock.txt（143项）与requirements.frontend.lock.txt（37项），只从已安装元数据与当前平台依赖闭包提取精确版本；Docker安装使用约束。未升级或替换模型。记录为Windows/Python3.11.16环境组合，不是假称已验证的Linux锁。
- 创建.tmp/clean-rag-batch26并执行pip install --no-index -r requirements.lock.txt，因无本地aiohappyeyeballs==2.7.1安装包失败；.tmp/batch26-clean-install.log保留。不以空环境pip check代替完整安装，不联网下载。Docker未安装，干净安装/容器验收仍受阻。

### 第 27 批：有界任务提交与超时后容量回收（2026-10-21）

- 新增services/workers.py；检索2线程4容量、上传1线程2容量、本地IO2线程8容量，容量含队列及运行任务；异步超时不提前释放仍在运行的线程占用。检索首次导入移入工作线程；HTTP每进程并发上限8，满载429；上传索引等待120秒且明确超时结果未确认。
- 专项2项通过0.175秒，连续超时后10次新提交拒绝、排队取消和后续任务恢复；原预算12项通过3.932秒。完整242项通过48.795秒（.tmp/batch27-unittest.log）。无实际长期负载或永久挂起强杀验收；线程无法强停，多进程容量累加，详见DEPLOYMENT.md。

### 第 28 批：元数据、显式下架与新库恢复（2026-10-21）

- 新增vector/management.py、scripts/manage_index.py、test_index_management.py，上传及前端增加有验证的元数据录入；管理员权限沿用第25批。
- 支持清单、独立备份、先备份下架、异常恢复、恢复到新collection、带来源哈希/元数据计划构建新collection。输出保留文档覆盖和指纹，不自动激活或删除旧库；拒绝覆盖备份及已有恢复目标。快照包含正文、元数据、向量及检索配置。
- 专项6项初版通过0.336秒；补检索距离配置恢复后6项通过0.333秒（.tmp/batch28-management-final.log）。仅临时Chroma测试，未执行正式下架/迁移/恢复；手动切换与回滚步骤见DEPLOYMENT.md。旧库不变的异常测试不是强杀进程或生产回滚验收。
- 元数据不自动决定冲突政策，Agent已确认条件过滤及召回回退仍待实现；同名逻辑文档仍为管理员共享命名空间，未引入数据库或多Agent。

### 第 29 批：数据管理规则草案（2026-10-21）

- 新增DATA_GOVERNANCE.md，分别规定会话/幂等结果、trace、评估正文与审校快照、上传原件、备份、身份文件、固定验收资产的访问和脱敏边界及保留提案。
- 未自动删除任何数据或改系统权限；具体期限/负责人/备份加密与恢复目标仍须业务确认。重要.tmp资产原地保护，未迁移；没有将默认trace规则套用于全部报告。无真实外发。

### 第 30 批：本地复验、身份切换及验收边界汇总（2026-10-21）

- 同步model_probe的user_question/history/pending输入，使模型探针与实际Agent提示契约一致；前端访问令牌变更时清空旧消息、会话ID与重试键，防止界面继续显示前一身份的历史。修改model_probe.py、frontend/app.py及对应测试。
- 补管理员上传元数据端到端测试，以及两项离线对抗控制流：注入资料不进入system指令，非法工具字段不能执行；结构化评估已报告政策冲突时返回insufficient_evidence。后者不证明真实模型能识别冲突或注入，不新增来源政策决定。
- 完整回归 **251项通过，49.747秒**：`.tmp/final-20261021-unittest.log`，含原13项索引、6项索引管理及本轮3项新增行为测试。随后只新增身份切换测试，前端专项 **7项通过，2.037秒**：`.tmp/final-20261021-frontend.log`。当前测试总数252，不把两次结果拼称252项完整回归；完整运行后生产代码未再变。
- `pip check`无依赖冲突（`.tmp/final-20261021-pip-check.log`）；来源清单consistent=true/case_binding_complete=true，39来源核对、6业务待决、1行为、0未审校（`.tmp/final-20261021-review.log`）；compileall backend/frontend/scripts/tests退出0。
- 固定资产离线预检`preflight_passed`：`backend/eval/reports/final-20261021-preflight/fb3513cda0a9413d813dcdc2efa2f973/`，日志`.tmp/final-20261021-preflight.log`。没有--live，没有远程模型问答；保护原权重/验收索引，未改.env或PDF。
- 本批后端源码指纹（run_identity code_sha256）：`6715a4e2f51c46cbe3b4820e03d2259ddb8966ac1b019baf3de00cf2365fcc0e`。该字段覆盖backend Python源码，不代表前端、依赖、资料或部署文件的统一哈希；预检分别保存其他资产与配置身份。
- README去除重复第20/23批说明并更新最新结果，SCENARIO_REVIEW明确用户拒绝本轮外发及新离线反例的能力边界。历史失败日志、报告与第13节原始发现均保留；第13节是2026-10-20历史基准，当前进度以第17–30批证据为准。

| 状态 | 已取得证据或仍需完成的事项 |
| --- | --- |
| 已完成本地修改及验证 | F01严格校验；F04–06追问续接/角色历史/同会话并发和客户端幂等；剩余16轮来源审校与快照；配置化交错评估和独立裁判统计；构建隔离配置、API身份/归属/管理权限/保守预算、有界任务、元数据上传和新库备份恢复 |
| 待业务/运维确认 | 原0/4/43及新增18/22/24共6轮的具体问题见batch22/README；真实身份配置和旧会话归属、TLS/OS访问权限；DATA_GOVERNANCE保留期限/负责人/加密备份与恢复目标，未擅自定案或清理 |
| 环境受阻 | Docker命令不可用，未构建或运行镜像；干净Python离线安装缺本地安装包，未验证可复现安装及Linux依赖闭包 |
| 按用户决定未执行 | 所有新增真实业务问答及远程裁判；44次问答只是本地可审阅提案，不是实测结果 |
| 仍未执行/完成 | 真实未知型号追问、无答案、冲突、注入与工具故障扩展评估；元数据已确认条件过滤与漏召回回退；强杀/永久挂起/长期负载、正式索引迁移与切换回滚；重要验收资产管理位置迁移；F14按真实错误分布优化与F15版本管理/CI。未引入多Agent、换数据库或订单/工单写操作 |

默认classic保留；实现、离线回归、真实质量、业务批准与生产验收分开记录，不宣称整个项目已完成。

## 13. 全项目复核与后续实施基准（2026-10-20）

### 13.1 本次检查范围与结论

当前项目已经具备可运行的 classic / agentic 双流程和较完整的离线测试基础，下一步应优先收紧回答校验、补齐数据审校和真实评估覆盖，再完成部署与运维验收。继续保留默认 classic；现有结果不足以支持切换默认模式或宣称可生产上线。

本次完成目录清点，阅读本清单第1–16批实施记录、README、生产主链路、索引/上传、评估及模型验收工具、前端、部署配置和关键测试；对全部73个Python文件（6755行，含测试、空初始化文件）做AST解析和测试方法清点。13份知识PDF共25页均可提取文本，检查了文本结构及已有审校记录；未做PDF版式验收，也未将一般阅读升级为逐条业务批准。评估目录JSON均可解析，核对了历史成对运行状态和第15批最终逐轮审阅。模型权重按固定清单验证，不把二进制文件当源码阅读。

目录中没有Git仓库，未发现适用AGENTS.md。本次未输出凭据、未修改`.env`、业务PDF、主数据集、模型权重、生产源码或正式索引。新增检查辅助脚本/日志位于`.tmp`，长期决策记录在本节；历史报告与快照保留。

| 本次验证 | 实际结果 | 能证明的范围 |
| --- | --- | --- |
| 完整 `unittest discover -s tests -v` | **195项全部通过，81.074秒**，包含全部13项索引测试 | 当前环境的既有离线回归；不代表真实模型语义正确 |
| `pip check` | 无依赖冲突 | 当前安装环境的依赖元数据一致；不代表干净环境可复现 |
| `backend.eval.review` | `consistent=true`，案例绑定完整 | 26轮source_checked、3轮needs_business_review、1轮behavior_only，16轮未审校 |
| 固定资产成对评估预检，不加`--live` | `preflight_passed` | 固定模型文件、13份输入、现有独立验收索引与记录相符；未执行问答 |
| 合成校验器反例 | 矛盾Verdict被放行，见F01 | 确定性控制流缺陷；没有调用真实模型 |
| 源码/数据清点 | 73个Python文件可解析；评估目录JSON解析无错误 | 语法及文件结构，不等同全分支或业务验收 |

证据文件：

- `.tmp/audit-20261020-unittest.log`：本次完整回归日志。
- `.tmp/audit_20261020.py`、`.tmp/audit-20261020-findings.json`：源码清点、PDF统计、历史成对报告状态及合成缺陷复现。
- `.tmp/audit-20261020-pdf-text.txt`：本地只读提取结果，按业务资料管理，不作为新的权威来源。
- `.tmp/audit-20261020-preflight/d8eafcff714a4155b4303f4ea225746e/`：本次离线预检报告及固定子集。

### 13.2 原清单的当前解释

第2节“当前情况”是初始问题快照，不能直接作为当前缺陷列表。第1–11节未勾选项混有代码未实现、已实现但未做真实验收、生产验收未完成三种情况；后续按下面的证据状态推进，不因找到对应函数就整体勾选验收。

| 原清单领域 | 当前状态 | 后续边界 |
| --- | --- | --- |
| 5.2 会话与模型公共服务 | `services/llm.py`、`conversation.py`已存在；历史先读、UUID会话、成对落库已有测试 | 字符/字节限制不是精确Token限制；并发会话和客户端重试尚需处理 |
| 6.2–6.4 Agent契约、图与统一入口 | 已有Plan/Assessment/Draft/Verdict，图中合并了部分计划节点；预算、补查、追问续接和有限修复已实现 | 不需要为了匹配原目录示意再拆一套节点；F01及真实语义验收仍未完成 |
| 7.1–7.2 索引与相邻补全 | 稳定ID、修订替换、异常恢复、页码及相邻读取已有实现和13项索引测试 | 生产迁移、崩溃恢复、元数据管理和实际检索质量仍待验收 |
| 7.3 引用 | Agentic按claim映射真实ID；classic仅返回来源列表 | ID存在不代表语义支持；classic不具备逐条引用 |
| 8.1 接口及前端 | 输入校验、异步入口、完整回答对象、引用展示和请求结束后的步骤摘要已实现 | 当前不是实时进度；classic追问语义与状态仍不一致 |
| 8.2 日志 | 有trace、调用/耗时、哈希查询及显式保留清理工具 | 会话/评估报告的访问与保留策略尚未完成，不应只看默认trace |
| 8.3 评估 | 统一入口、隔离会话、指纹对照、行为及来源覆盖指标已实现；存在7轮真实对照 | 不等于全量业务质量验收，缺追问/证据不足真实样本和交错重复 |
| 6.1、10 部署与回滚 | 当前环境能运行，模式及collection切换已有隔离测试 | 依赖锁、干净安装、容器验收、生产数据备份恢复仍待完成 |

### 13.3 需要修复或补齐的问题

优先级说明：P0为下一批应先解决的正确性问题或部署前必须关闭的缺口；P1为质量验收与稳定性工作；P2为有测量依据后再实施的增强。下表除F01明确复现外，其余区分静态证据和待验证风险，不把风险推断记成线上事故。

| 编号/优先级 | 发现与证据 | 修改范围及验收要求 |
| --- | --- | --- |
| **F01 / P0** | `agent/schemas.py`的`Verdict.supported`使用普通bool；`nodes.py:validate`仅在supported为false时处理issues。合成输入`true + 非空issues`返回`answered`且修复0次；字符串`"true"`及整数1也被转换为true | 改为严格布尔，并规定任何非空issues均不放行；覆盖矛盾结果、非法布尔、缺字段、一次修复及预算耗尽。同步`model_probe.py`的通过判定。不能只修改提示词 |
| **F02 / P0（构建/部署前）** | `Dockerfile`使用`COPY . .`，项目根目录无`.dockerignore`；当前存在`.env`、1.23GB左右的本地权重及带业务内容的评估报告。`.gitignore`不控制Docker复制 | 明确构建文件范围，排除凭据、运行数据、临时权重和不需入镜像的报告；模型/知识资料显式挂载或独立准备。检查最终镜像内容，不能只检查忽略规则文本。本次未构建镜像，无证据表明已经泄露 |
| **F03 / P0（共享部署前）** | 三个API路由未配置身份/角色校验；会话按客户端session_id读取；上传及全量评估也没有管理权限边界，Compose发布8000/8501端口 | 加入身份及会话归属校验，上传/评估限定管理员；增加请求与费用限制。验收未登录、跨用户同session_id、普通用户上传/评估拒绝，正常用户路径继续可用 |
| **F04 / P1** | `run_classic`所有校验通过文本统一标记answered，未生成pending；经典模式对纯问候仍检索 | 先设计兼容契约，再增加明确的追问/续接行为；保留旧字段，验证已知型号不重复追问、未知型号必要追问、通用收费不强制型号、切换模式时pending策略。改动后重新生成当前classic基线 |
| **F05 / P1** | `Nodes.payload`给评估/生成/校验传递原问题、改写问题和证据，但不传角色历史；后续节点难以独立核对“用户确认型号”和改写猜测 | 为已确认产品/型号保存可核查来源，或传入有界角色历史；新增模型在改写阶段擅加型号、助手历史猜测型号、真实用户历史确认型号的反例。当前为静态发现，未声称已测出真实模型错误率 |
| **F06 / P1** | `ConversationStore`保证单次写入事务，但整个load→生成→save没有同会话并发顺序约束；每个HTTP请求新建trace_id，completed_turns仅对同内部ID幂等 | 加入同会话串行/版本冲突控制及客户端幂等键；测试两个并发补充条件、超时后重试、同键不同请求。多进程部署不能仅用进程内锁解决 |
| **F07 / P1** | 46轮中40轮未标expected_status，仅6轮标answered；真实成对入口硬编码6案例/7轮，顺序固定classic→agentic。没有真实追问/证据不足状态子集，必要证据组仅标2轮 | 补齐16轮审校及3轮业务决策；按语义标注状态/证据/多轮目标，扩展可配置且可审阅的选择清单；同一版本交错重复运行并保留全部失败与成本 |
| **F08 / P1** | expected_answer目前仅写入报告，自动裁判不使用它；关键词、来源齐全、引用ID有效均不能证明条件及结论正确；failure_rate仅统计error | 增加关键主张/条件/责任的语义审阅与多轮完成率，区分执行错误、校验失败、合理拒答；裁判统计调用与Token/超时预算，额外裁判成本与问答分列；建立人工抽查规则 |
| **F09 / P1** | requirements大多为最低版本，Compose前端每次启动现场安装依赖；当前pip check不能证明从零安装成功 | 从已验证组合建立可复现依赖锁，区分运行/测试/示例文档生成依赖；固定前端镜像，验证全新Python3.11环境及容器冷启动、离线模型配置、服务就绪检查 |
| **F10 / P1** | 检索线程池限制为2个工作线程，但运行中同步推理超时后可能继续；上传使用默认to_thread且无独立任务总时限。两者未建立端到端有界队列/背压，首次依赖导入也不全在线程内 | 对入队数、运行数、等待时限和拒绝策略单独设限；按实际耗时考虑上传后台任务/可查询状态；测试连续超时后的资源占用、并发上传和后续请求可用性 |
| **F11 / P1** | 文档ID基于同名文件；产品/型号/版本仅索引函数参数可设置，上传无编辑入口；当前Agent调用search时filters始终为空；修订按最后成功写入生效 | 明确逻辑文档命名及权限命名空间，增加有验证的元数据管理，给政策冲突定义可审计规则；过滤只用已确认信息并测试漏召回回退，不能从文件名猜业务规则 |
| **F12 / P1** | 索引有进程内失败恢复及正常重启测试，尚无进程中断恢复验收；重建脚本按文件逐个更新；删除源文件不会自动使旧片段失效 | 用新collection完整构建/校验后切换；增加显式下架、变更清单、备份及恢复演练，验证中断时旧索引可用。保留原资料和旧collection |
| **F13 / P1** | trace清理只覆盖顶层trace JSON；SQLite会话、评估正文/证据、上传归档及模型验收资产各有不同生命周期；核心验收资产仍放`.tmp` | 制定访问/保留/脱敏规则并迁移重要资产到明确管理的位置；任何迁移更新路径配置和哈希验证。不要因目录名为.tmp就清空它 |
| **F14 / P2** | `MAX_CONTEXT_TOKENS`实际限制证据JSON的UTF-8字节；新证据优先可能挤掉旧条件；目前没有混合检索 | 先明确字节配置名并提供兼容迁移，分析多来源条款被裁剪的案例；只有型号/错误码召回测量显示收益时再引入BM25与融合，明确双索引更新一致性 |
| **F15 / P2** | README项目结构/架构图和部分历史表述落后于当前代码；保留旧同步辅助函数/模板；没有Git和CI配置 | 梳理公共入口与弃用边界，统一状态/配置/文档；建立版本管理后在CI跑离线回归、审校一致性和部署检查。保留历史对照证据，不能用新结果覆盖反例 |

### 13.4 建议实施顺序与每批交付

1. **下一批：F01校验器收紧。** 先固化已复现反例，再修改Agent契约、判定和探针；专项及全套回归通过，记录新代码指纹。将F02的构建隔离作为独立小批完成；如准备共享部署，F03是阻断条件。
2. **资料与标注批：F07。** 续接第16批：先一般操作8轮，再单独处理另外8轮进水/防水/划伤/健康安全内容；原0、4、43保留业务待确认，只有有依据的决策才能变更状态。保留修改前后快照及引用，不能只刷新哈希让检查通过。
3. **会话与适用性批：F04–F06。** 分别处理classic状态契约、Agent已确认信息传递、并发与重试；每项给出请求/响应例子与兼容测试，避免一次重写两个模式。
4. **评估验收批：F07–F08。** 增加已知/未知/历史型号、追问续接、无答案、冲突、跨页条件、文档注入、工具故障场景。生成具体本地选择清单与调用预算后，再处理扩大业务资料外发所需的授权；清单里的历史批准记录不能代替本次授权。离线测试和本地审校可先完成。
5. **部署稳定性批：F02–F03、F09–F13。** 验证干净安装、镜像、模型准备、身份隔离、压力与故障恢复、索引迁移和备份恢复。没有这些证据，不将“API能启动”当作生产验收通过。
6. **收益明确后：F14–F15及业务扩展。** 根据真实错误分布选择检索/切片/展示优化；第一版继续单Agent，不因为改造而更换数据库。订单/工单写入及真实人工转接按第11节另立范围。

### 13.5 默认模式切换及后续修改约束

- 先确定要改善的具体缺陷、影响文件、验收案例及回滚方式，再开始每批修改；记录“代码实现、离线回归、真实小样本、业务验收、生产验收”五种不同证据状态。
- Agentic默认启用至少要求：F01关闭；审校范围及业务争议处理明确；两模式同一版本下的交错重复对照支持复杂问题改善且简单问题无明显退步；无伪造引用及越权；延迟/调用预算达到事先确定的目标；完成部署与回滚演练。数值目标需要依据测量和业务需求确定，本次不虚构达标阈值。
- 保留classic作为回退路径，但它已增加语义校验，不再等同最初两调用的历史基线；新代码/数据/模型/索引条件下重新测量，不跨指纹混算。
- 既有195项通过是回归起点，不是覆盖完整证明。F01正是已有套件全通过时仍可复现的反例；后续新增测试应验证真实行为缺口，不能仅复制实现。
- 不执行`scripts/generate_docs.py`来“修正”权威业务资料，它是示例资料生成脚本，会写入knowledge目录；不清理现有验收权重/索引，不绕过Windows安全策略。

本次只形成后续实施基准，F01–F15均未在本次宣称修复完成。
