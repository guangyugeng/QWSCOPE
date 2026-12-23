# AgentOps 内网服务版

用户端新增可选的单次提问、模型调用明细和本地检索优化。参见 [openEuler 6.6 离线准备与用户验收](USER-OFFLINE.md)。

管理端 R4 的 openEuler Linux 6.6 预检、SQLite 一致备份与回滚、缓存边界及离线回放见 [Token 治理](TOKEN_GOVERNANCE.md)。

**企业多租户版**　请先阅读[三级管理、部署与旧库迁移](TENANCY.md)。本版包含[Token 治理](TOKEN_GOVERNANCE.md)。新租户默认独立建库，存量租户保留原有共享库，升级前请完整备份。平台运营入口为 [/platform](http://127.0.0.1:8800/platform)，账号切换入口为 [/account](http://127.0.0.1:8800/account)。

**AgentScope 工作区**　部署前阅读 [SANDBOX.md](SANDBOX.md)。代码沙箱始终走官方管理器，办公文档可按租户启用独立远程镜像。

**办公文档沙箱**　安装、依赖和验收请先读 [OFFICE.md](OFFICE.md)。入口为用户端「办公文档」。此版本已整合应用广场业务模板与 Token Core。执行 sh install.sh 即可在项目私有目录安装 LibreOffice、中文字体和中文 OCR。推荐 glibc 2.36+。离线整包内含 wheels 和 office-dist，源码包不含这两个依赖目录。

管理端「管理配置 → SOP 与夜间调度」支持版本发布、按会话运行、夜间计划和执行追踪。升级说明与验收步骤见 [SOP 与夜间调度](CONSOLE.md#管理端-sop-与夜间调度)。使用前请阅读[控制台操作和边界](CONSOLE.md)，特别是首次启用 MCP 策略的影响。

## 合并版升级检查

- 停止服务后同时备份目录库、WAL、整个 `.tenants/` 目录和服务配置。只启动一个调度进程。存量租户迁移前先停用，迁移后核对办公文档及版本、夜间计划、任务记录与用量。
- 办公文档需要角色的文件权限。办公草稿还需要模型和知识权限。私有办公组件安装介质另行准备，远程工作区按租户的 CPU、内存及沙箱并发限额执行。
- 用户端单次提问跳过历史与知识检索，仍受平台预算和租户策略约束。新缓存键区分单次提问、连续对话和办公任务，升级前的缓存将自然过期。

## 集成版说明

服务端依赖 ReMe、OpenJudge、OpenTelemetry SDK 和 AgentLoop 官方 Python 客户端。默认不启用外部控制面及 OTLP 导出。未包含内网大模型、AgentLoop 服务端、Grafana、Collector 和容器集群。所有实际调用均需配好对应内网服务。JEV 本轮未接入。已移除 Piccolo，未引入 AgentTeams。

**升级**　先停旧服务，独立备份旧的 SQLite 数据库及配置。在新目录全新安装，确认旧库完成 checkpoint 后再使用副本。启动会自动为 spans 表增加三个字段。保留 gateway、sandbox 和 MCP 的内网配置，删除旧的 ReMe 和 OpenJudge HTTP 占位项。旧版 RSI 桥接地址不适用，请按新模板重新登记并验证。旧版已排队和夜间 RSI 任务须逐一复查，取消不符合新协议的任务后再开通。回滚时使用未迁移的备份。

## 第一次启动

交付目标为 Linux x86_64、glibc 2.34 或更新版本、CPython 3.12，系统预装 venv 和 pip。前端已构建，运行无需 Node、npm 或外部 CDN。当前是单主机多租户服务。没有内置账号、模型权重、外部服务密钥、容器镜像或公网回退。无需访问之前的在线原型。

仓库不含依赖安装包。先按 locked.txt 在上述目标平台准备全套 wheel 文件（含自行构建的 wheel），放入仓库根目录下的 wheels/，或用 AGENTOPS_WHEEL_DIR 指定本地目录。安装脚本不会访问公网。可用 `sha256sum -c SHA256SUMS` 校验仓库文件。

在仓库根目录执行以下命令。请在受控终端生成令牌，命令会输出新令牌，同名重签会撤销旧令牌。

```sh
PIP_CONFIG_FILE=/dev/null sh install.sh
sh start.sh platform ops
sh start.sh admin demo owner
sh start.sh user demo analyst
sh start.sh
```

浏览器打开 [管理端](http://127.0.0.1:8800/admin) 或 [用户端](http://127.0.0.1:8800/user)。令牌仅在当前标签页保存。租户和权限由服务端关联。管理员进入用户视图后仍持有管理员身份，验证权限隔离请使用独立的普通用户令牌。将 demo 换为不同租户名可继续开通租户。内网多人访问应在前面部署内网 HTTPS 反向代理，限制请求大小和速率，不公开数据库、项目目录及环境变量。默认 SQLite 位于当前目录，DB、PORT、WORKERS 可覆盖默认值。只有 static 目录对外提供静态文件。

安装只扫描指定的本地依赖目录。前端源码编辑器取自 agentscope-ai/agentscope 提交 ce79252b7de4b648dc9d76918045637eda342a4a 的 examples/web_ui/frontend/src/components/chat/artifacts/ArtifactEditor.tsx，适配翻译和布局。依赖许可见 editor/LICENSE-AgentScope 和 notices。editor 中的 npm 项目仅用于二次构建，需要自行准备内网 npm 镜像。不要在隔离区执行外部 npm 下载。

## 先做本地验收

1. 用户端进入知识库，保存标题“周报”、正文“周五汇总”。回首页选择检索，输入“周报”，检查任务详情的输出、Memory 和 Knowledge 耗时。新建会话后仍可检索，同租户其他用户无法看到文档。
2. 在评测页选择 OpenJudge，将实际和期望均填 42，提交后应通过。管理员可在人工评审页打开该任务，退回或通过并填写意见。审计日志保留结论变更。
3. 代码沙箱中编辑 Python、Node.js 或 Java，保存草稿并从草稿页打开。只有配置 OpenSandbox 才能执行。未连接时会在 Sandbox 层报错，不会在平台进程中运行代码。
4. 使用 .venv/bin/python -m unittest -v 复测。测试服务器仅绑定回环地址，自动生成临时本地 TLS 证书。安装 Node 后可选执行 node test_ui.cjs 检查导航渲染。此测试使用内存数据，非浏览器端到端测试。

## 接入企业内网模型

services.json 初始为空。以 services.example.json 为参考，为每个租户单独配置，未启用的服务请删除。只需要内网大模型时保留以下结构，替换内网域名、模型 ID 和证书路径。凭证从受管环境变量读取。无认证的独立测试网关可去掉 tokenEnv，使用系统信任库时可去掉 ca。服务账号应只有该租户需要的权限。

```json
{"demo":{"gateway":{"url":"https://llm.corp.internal/v1","tokenEnv":"MODEL_TOKEN","ca":"certs/intranet.pem","models":{"Qwen-Fast-local":"chat-id","Qwen-Coder-local":"coder-id","Qwen-Reason-local":"reason-id"}}}}
```

使用 sh config-check.sh demo 预检。它检查地址、文件及变量存在性，不发送业务内容。再在首页分别选择模型与 AgentScope，发送非敏感测试问题，核验实际返回。网关使用 HTTPS POST /v1/chat/completions。配置中的别名只代表路由能力，右侧为实际部署的兼容模型名。若仅部署一个全能模型，可只配 Qwen-Reason-local，支持 chat、plan、code、review。自动分类按关键词和复杂度匹配，成本等级在 router.py，不代表真实报价。管理端模型路由可启停别名，若全部停用，任务失败。没有向公网厂商发送请求的备用路径。

- Harness 载入智能体模板与技能，使用真实 AgentScope 2.0.13 Agent.reply，默认不授予本机文件或命令执行工具。对话输入包括该会话近期历史、本人记忆和匹配知识片段。记忆来自手工新增及用户主动勾选保存的模型答复，按租户和成员持久化，调用 ReMe 的 BM25 排序后注入会话。
- SOP 每个非空行一个步骤，忽略空白行，最多十步，按顺序调用模型并将前一步输出加入后续上下文。已完成任务可保存指令为 SOP。夜间任务按北京时间每日入队一次，跨午夜沿用前日窗口。负载采用 1 分钟系统 load average 除以逻辑 CPU 数，不能代替集群 GPU 利用率。入队后按租户并发和会话互斥执行。超过 30 分钟仍未完成标记 unknown，不自动重发有副作用的调用。任务调度为单机多 Worker。
- 精确缓存默认关闭。默认按租户、成员、会话、模型、请求上下文、方式、网关和策略版本隔离，最长一小时。管理员可为普通简单问答开启同成员跨会话精确复用。空白答复会报错，缺少有效用量的答复仍可查看，两者均不写入缓存。普通对话的历史变化会导致未命中。可用同一会话连续运行相同单步 SOP 复测。节省量采用命中记录的历史用量作为估算，没有实测数据不计入。计费页只做内部单价换算。
- 批量评测的下框使用 JSON 数组，例如 [{"input":"1+1","expected":"2"},{"input":"2+2","expected":"4"}]，每批最多六条。提示词优化用首条作训练样例，其他样例比较原始与候选提示词。仅计算严格一致率，结果不自动上线。该功能独立于 AgentLoop 服务。
- 内网 MCP 接入使用 Streamable HTTP，仅允许配置中的工具名。管理员可直接测试。用户在首页选 MCP 并输入 {"name":"catalog_lookup","arguments":{}}。工具侧仍须执行授权、限额和租户隔离。
- 每个任务通过 Trace ID 关联运行时、网关选择、模型、记忆、知识库、工具或沙箱的本地耗时和异常类型。/metrics 需租户管理员 Bearer 身份，使用专用受控账号并限制采集端访问。仅导入 Grafana-AgentOps.json 到内网 Grafana，选择该租户的 Prometheus 数据源。外部服务内部跨度和完整跨进程追踪需另行集成。

## 沙箱与制品源

平台运维先在 services.json 中登记 OpenSandbox HTTPS 域名、密钥变量名、内网 CA 以及可选源地址。OCI 需填完整私库镜像名并锁定真实 sha256 摘要。示例全零摘要不可用。管理员从沙箱制品源选择各项并保存，新会话绑定新策略。撤销源时应从运维允许清单移除，旧会话运行也会重新校验。

同一会话在相同语言和网络权限下复用工作区，默认申请 1 CPU、1 GiB，每条命令最多 180 秒。空闲 90 秒请求暂停，保留上限默认 30 分钟。镜像需预装 sh、base64、mkdir、touch 和对应解释器或 JDK、Maven，并允许写入 /workspace/agentops。PyPI 仅装二进制轮子，npm 禁止安装脚本，Maven 使用内网镜像。私库认证由内网只读代理及镜像拉取服务承担，不把密钥放进用户代码。当前使用 OpenSandbox 1.3.1 的 server proxy 兼容路径，SDK 已提示此路径进入维护模式。正式接入时应验证集群版本、网络策略、权限隔离、资源限制和 ingress。没有随包安装 OpenSandbox 服务端。

## 四个组件的启用和核验

### ReMe 0.4.2.3

进入记忆库添加记录，或在首页选择模型或 AgentScope，勾选“回复存入记忆库”。换会话后在记忆库中检索。通过 reme-ai 的 BM25Index 和 RegexTokenizer 对用户独立的记录集建索引，返回最多五项及分数，默认不对外连接。索引按请求在内存中重建，长期资料保留在原 SQLite。没有部署 ReMe CLI 服务、向量召回或自动抽取全量历史。数据量大时需评估索引开销。

### OpenJudge 0.2.5

评测页选择 OpenJudge，上框填实际答复，下框填参考答复，选择精确匹配、字符重叠或词项重叠。原生 StringMatchGrader.aevaluate 输出得分。批量评测也使用 OpenJudge，样例格式见上。重叠度不是语义正确性。没有调用外部裁判或自动下载语料。默认保留旧版单条文本比较选项。

### 优化和人工确认

管理端 AgentLoop RSI 页提供以下独立路径。

1. 本地迭代不需要 AgentLoop 服务端。至少两条样例，前半训练，后半留作最终验证，最多三轮。使用启用的内网聊天模型和复核模型，依据 OpenJudge 满分数保留能改善训练结果的候选。查看结果后需在人工评审通过，且验证结果有提升，才能保存为新智能体模板。原模板保持不变。此路径是本项目的优化算法。
2. 官方 AgentLoop 路径依赖可访问的企业内网控制面及已建立的 RSIOptimize 任务。客户端 alibabacloud-agentloop20260520 2.11.0 调用 GetOptimizeTask、CreateOptimizeRun 和 GetOptimizeRun。参照 services.example.json，删除不用的选项。url 填企业私有 HTTPS 根地址，配置实际 region、workspace、task、ca。idEnv 和 secretEnv 指定受管环境变量名。模型、数据集、评估器、Local Gym 及执行网络由实际任务配置管理。确认控制面和下游服务不回源公网后方可由运维设置 privateVerified。默认 requireSandbox=true 时先在管理端绑定四种制品源，启用 RSI 并创建新会话。该校验不代替远端执行环境配置。仅当实际任务独立管理沙箱时才可设为 false。
3. 选择官方预运行，在上框输入真实任务约定的 JSON 对象，支持低峰提交。固定 preview=true，任务 ID 用作 clientToken。提交成功只代表取得运行 ID，点击查询进度查看远端状态。不会自动创建线上任务或发布候选。未确认有内网控制面时请保持关闭。预置 run_agent.py 和 apply_hook.sh 仅供对接既有的 Local Gym 暂存环境。
4. 参考资料可在有网络的开发环境中阅读，运行时不访问文档。阿里云 API 概览 https://help.aliyun.com/zh/agentloop/developer-reference/api-agentloop-2026-05-20-overview ，Local Gym https://help.aliyun.com/zh/agentloop/use-cases/local-gym-rsi 。

### OpenTelemetry 1.46.2

默认由专用 TracerProvider 生成跨度，详情页可查 Trace ID、Span ID、父 ID、耗时及状态。任务 ID 与 Trace ID 对齐。内网模型及 MCP 请求传播 W3C traceparent。旧数据无父子标识，页面显示横线。追加查询为同一任务下独立根跨度。仅启用本地记录时不要求 Collector。

将环境变量 AGENTOPS_OTLP_URL 设为实际内网 HTTPS Collector 的完整 /v1/traces 地址，将 AGENTOPS_OTLP_CA 设为内部 CA PEM 文件路径，重启服务即可启用批量 OTLP/HTTP protobuf 导出。只设置常规 OTEL_EXPORTER_OTLP_ENDPOINT 不会启用导出。跨度属性使用任务标识、租户摘要、模式及计数，不写入正文或服务凭证。远端需配置 Collector、追踪存储及 Grafana 数据源才能跨服务展示。导出异常时仍保留本地跨度。当前指标接口和 Grafana 面板沿用旧版。

### 验证范围

测试覆盖 ReMe 跨会话召回、删除和隔离，OpenJudge 打分、本地候选审核，OTLP 序列化与 HTTPS 接收，AgentLoop 官方客户端向本机 TLS 模拟控制面提交并查询。模拟测试不代表客户内网环境真实运行。依赖锁文件为 locked.txt。目标系统需兼容包内 manylinux 轮子。测试用临时密钥和证书在本机生成，不要求云凭证。

没有生产集群调度、SSO、真实财务账单或向量数据库。当前调度、权限和审计适用于内网试验，生产前需单独验收。

## 离线环境要求

安装时 pip 禁用索引。运行时只使用本地静态文件，页面连接限制同源。服务端校验内网地址，允许 RFC1918、IPv6 ULA 和回环，拒绝公网和混合解析，关闭代理继承。应用检查不能替代网络隔离。请在内网主机、DNS、网关、沙箱、镜像仓库及下游服务统一禁用公网出口和外部回源，只开放批准的内网目的地址。禁止将真实内网信息输入在线演示页面。任务正文、代码和结果存于 SQLite，需按企业要求配置磁盘加密、权限、备份和数据保留。
