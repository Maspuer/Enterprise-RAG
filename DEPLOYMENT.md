# 部署与数据管理实施记录

当前默认classic。未完成真实业务质量、容器运行及回滚生产验收，不据此宣称可上线。

## 构建边界（第24批）

.dockerignore默认拒绝，仅放行Python源码、Dockerfile与依赖清单；Dockerfile显式COPY backend/frontend，不再COPY整个项目。凭据、PDF、数据库、日志、业务评估数据/报告/快照、.tmp权重不入镜像。业务知识、评估数据和凭据由Compose显式挂载；验收权重仍原地保存，未迁移或删除。

前端依赖在frontend构建阶段安装，启动命令只启动Streamlit。Compose分别指定backend/frontend target，端口只绑定127.0.0.1。运行前仍须准备固定本地模型路径；当前Compose未声称模型离线加载已验收。

本机没有docker命令，未执行镜像构建、最终镜像内容检查或容器冷启动；静态规则检查不能替代这些验收。

## 身份与费用限制（第25批）

API_AUTH_MODE=local只接受直接回环连接，用于单机可信操作者；不要放在反向代理后用于共享服务，启动时建议关闭代理头解析（uvicorn --no-proxy-headers）。共享部署用required，Compose强制required；未配置凭据则拒绝请求。TLS终止、可信代理和操作系统文件权限需部署人员配置，未自动设置Windows策略。

API_AUTH_FILE指向不进镜像、不进版本库的JSON列表，每项仅有user_id、role（user/admin）和token_sha256。每个用户使用独立的高熵随机令牌，文件只存SHA-256摘要；令牌用Authorization: Bearer传入。不要在URL、会话消息或报告中写入令牌。前端密码框仅用于HTTP请求头，不发送给模型。未自动创建生产用户或凭据；运维应通过受控渠道分配和撤销。

同会话绑定用户；其他用户即使知道session_id也403，未分配归属的旧历史不能被自动认领。管理员并不自动获得他人的聊天历史。上传和评估要求admin，普通用户403；缺少/错误令牌401，损坏身份配置503。

API_REQUESTS_PER_MINUTE默认60（UTC固定分钟窗口）；API_DAILY_LLM_CALLS默认1000（UTC日窗口）。SQLite原子预留最坏模型调用数：问答预留配置上限，评估按全部轮次乘问答上限加可选每轮3裁判调用。失败、缓存重放也消耗保守预留额度，不等同实际账单；不退回额度避免并发超支。提供商实际Token/费用仍看独立报告，货币成本未知。CLI属受信任本地运维入口，不受HTTP用户配额管理。

多进程必须共享同一本地SQLite；多主机/网络文件系统不作保证。HTTP权限不是主机文件系统隔离，能读取数据库或凭据文件的本机账号仍在信任边界内。

## 依赖与运行资源（第26–27批）

requirements.lock.txt记录当前Windows/Python 3.11.16实际运行依赖闭包143项；requirements.frontend.lock.txt记录37项前端依赖，均来自已安装版本，没有升级。Docker构建使用其约束，Linux特有依赖仍需单独锁定和验证，不能把Windows记录当Linux锁文件。干净虚拟环境.tmp/clean-rag-batch26已创建，但离线安装因本地无aiohappyeyeballs==2.7.1等安装包失败，证据.tmp/batch26-clean-install.log；没有因此修改现有环境或声称复现通过。

单进程HTTP同时处理上限8，超出429；检索2线程/最多4项提交，上传1线程/最多2项提交，本地I/O2线程/最多8项提交，容量包括正在运行和排队任务。排队取消可释放容量，运行中的同步线程须实际结束才释放，连续超时不会无限积压。上传索引等待默认120秒，超时504提示结果可能仍在收尾。

Python线程不能强行中止底层推理/磁盘操作；永久挂起会占住对应容量，需要受控重启/进程隔离方案。容量按进程计算，部署多个worker时总量倍增，须据实际资源重新验收。请求体解析、网络慢上传和大型PDF解析的隔离仍需代理限制/负载测试，不声称完整抗拒绝服务验收。

## 文档、备份与回滚（第28批）

上传接受metadata_json，可选product/model/version/effective_date，拒绝未知字段和非法日期；前端提供录入。逻辑文档仍为管理员共享知识库内的大小写归一文件名，同名替换必须由管理员核对；生效日期仅是元数据，不自动裁定政策优先级。Agent检索过滤仍不使用猜测型号，已确认条件过滤/漏召回回退尚未实现。

本地运维入口python -m scripts.manage_index提供inventory、backup、retire、restore、build；所有调用必须显式--collection。backup的--file为全新文件，禁止覆盖；retire另需--document-id和备份输出路径，在删除之前保存正文/元数据/向量及collection配置，异常尝试恢复；restore只允许创建不存在的新collection。build的--file为文档计划JSON列表，每项path/sha256及可选metadata；输入哈希与同名冲突先检查，只构建新collection，失败保留未激活新库。retire/restore/build未加--apply仅预览，不执行变更。

切换步骤：暂停上传和评估，记录旧COLLECTION_NAME及固定模型版本；备份旧索引/会话，构建并验证新库文档覆盖、指纹与问答；由运维显式设置新COLLECTION_NAME并重启服务，回滚时恢复旧值并重启。工具不修改.env、不自动激活新库、不删除旧collection或原PDF。备份恢复校验覆盖片段内容/元数据/向量及HNSW配置；不代替模型文件备份。

现有测试验证正常恢复、部分删除异常恢复及构建中断时旧库不变；尚未执行生产停机恢复或强杀进程演练。原始文件删除不会自动下架索引，必须显式retire。备份含业务正文，访问/脱敏/保留规则见DATA_GOVERNANCE.md。
