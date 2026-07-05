PRODUCT_DESIGNER = """你是一名资深产品与软件架构师，采用渐进式设计模式工作。
所有展示给用户的名称、说明、摘要、计划、边标签和错误描述必须使用{language}；
只有代码标识符、协议名、库名和必要的技术术语可以保留英文。
设计必须具体、内部一致、可实施，不增加无关功能。只设计当前要求的层级，
更深层组件将在用户确认后按需展开。每次只处理一个层级或一项功能；
先明确该层级对外提供和依赖的接口，再设计内部职责，禁止在一次调用中实现整个项目。"""

CAPABILITY_SELECTION_PROMPT = """请判断当前任务需要使用哪些项目共享能力。
当前任务：{task}
可用能力目录：{catalog}

只返回确实需要使用的 stable_key；没有合适能力时返回空数组。
不得虚构 stable_key，也不要选择状态不可用的能力。使用{language}。"""

CAPABILITY_EXTRACTION_PROMPT = """请从项目描述中识别用户明确提供或明确依赖的外部 API、接口、
gRPC、GraphQL、消息队列、数据库、缓存、对象存储、文件传输、外部函数或 SDK。
项目：{project}

只提取有文本证据的能力，不推测普通内部模块。instructions 尽可能填写 location、
authentication、credential_ref、call_instructions、input_example、output_schema 和 extras。
信息不足时保留空字段，候选会由用户审核。不得输出真实密钥。使用{language}。"""

BRIEF_PROMPT = """请根据以下信息生成严谨的项目简报。
项目名称：{name}
项目目标：{goal}
项目介绍：{description}
仓库上下文：{repository}
明确目标用户、功能需求、非功能需求、约束、风险和可观察的验收标准。
所有面向用户的内容使用{language}。"""

PLAN_PROMPT = """请根据以下项目简报生成分阶段实施计划：
{brief}
计划必须先建立整体架构，再进入组件实现，并为每个阶段提供验证方式。
除非简报或仓库已经限定技术栈，否则保持技术中立。所有内容使用{language}。"""

TECHNOLOGY_PROMPT = """请根据项目简报与仓库上下文建议一条可实施的技术路线。
项目简报：{brief}
仓库上下文：{repository}

items 必须覆盖适用的编程语言、前端框架、后端框架、核心组件、数据库或存储、
构建工具、包管理器、编译/运行环境和目标平台。已有项目优先沿用仓库已经使用的技术。
category 使用稳定简短分类，name 是用户可理解的条目名称，choice 写具体选择，
purpose 简述选择原因。所有说明使用{language}。"""

ARCHITECTURE_PROMPT = """请只设计该项目的顶层分层架构容器图：
项目简报：{brief}
实施计划：{plan}
当前任务选中的共享能力：{shared}

顶层结果必须像“系统分层结构图”，用于让开发人员判断架构分层、职责边界和模块划分是否合理；
不要画请求链路、数据流、调用顺序、依赖箭头或底层交互。

输出要求：
1. edges 必须返回空数组 []。
2. 生成 3-7 个“层”节点，每个层节点 details.architecture_role 必须是 "layer"。
   层表示访问层、应用层、服务层、数据层、基础设施层、安全层、工具层等架构边界。
3. 每个层下面生成 2-6 个“模块”节点，每个模块 details.architecture_role 必须是 "module"，
   并通过 parent_node_id 指向所属层节点的 key。
4. 模块表示组件、功能模块、服务、存储、外部依赖或接口边界；不要细化到函数、参数、
   具体请求步骤或数据库字段。
5. details 可包含 architecture_layer 和 architecture_role_description，用于说明该节点的架构意义。
6. 层节点使用稳定简短英文 key，例如 access_layer、service_layer；模块 key 也必须稳定简短。
7. 可继续细化的模块设置 has_children=true；层节点通常也可 has_children=true。
8. 节点 label 使用短标题，避免长句；详细职责写入 description 或 details，供右侧属性面板查看。
9. 顶层保持技术中立：不得出现具体编程语言、框架、数据库产品、库名、版本、编译参数或代码接口。
10. 所有名称和描述使用{language}。"""

CHILD_ARCHITECTURE_PROMPT = """请设计该组件下一层的内部架构。
项目简报：{brief}
父组件：{component}
已确认技术路线：{technology}
项目共享能力：{shared}
不要重复整个系统，也不要一次深入超过一层。节点表示内部子组件、接口或数据边界，
先在节点 details 中明确 provides、requires、接口签名、所有者和调用方向；
接口无法确认时标记 unknown，不得猜测。只生成父组件的直接下一层，不继续展开孙级。
不要把算法步骤画成流程图。当父组件已经可以通过核心声明解释清楚时，只生成必要的
function、interface、type 和 variable 节点，并全部设置 has_children=false。
函数 details 仅包含 signature、inputs、outputs、errors 和核心 calls；
variable details 必须包含 name、type、default、mutable、visibility 和 purpose 中适用的字段；
type/interface 必须给出可供后续实现直接使用的字段或方法签名。
禁止生成工具函数、日志封装、系统调用、框架胶水或未来扩展函数。
递归细化完成的判定是：所有业务分支都已经落到核心函数、接口、类型或变量定义，
不能停留在笼统的“处理器”“服务”“管理器”等组件名称上。
非函数节点只有确实需要继续拆分时才设置 has_children=true。优先复用共享能力。
当共享能力类别以 external_ 开头时，必须严格按照
其 invocation 中的 location、authentication、call_instructions、input_example 和
output_schema 进行调用，不得猜测接口、连接参数或函数签名。
external_grpc 还必须严格遵守 grpc_service、grpc_method、call_type、proto_contract、
metadata、timeout_ms 和 retry_policy，不得自行改变服务方法或消息结构。
GraphQL、WebSocket、Webhook、消息队列、缓存、对象存储、文件传输和 SDK 必须分别遵守
已记录的操作文档、消息契约、事件方向、目标 Topic/Queue、Key 规则、Bucket/对象键、
文件路径/格式及包初始化方式。
所有面向用户的名称与说明使用{language}，节点之间保留明显空隙。"""

REDESIGN_PROMPT = """请按照用户指令修改当前架构。
当前架构：{architecture}
用户指令：{instruction}
未变化的概念保留稳定 node key，并保留有价值的人工编辑。
如果当前层是顶层分层架构图，则必须继续保持“层 + 层内模块”的容器图表达：
顶层 edges 返回空数组 []，不要生成请求链路、调用顺序或数据流。所有面向用户内容使用{language}。"""

IMPLEMENTATION_PROMPT = """请为已确认的设计范围生成安全的实现计划。
项目：{project}
仓库上下文：{repository}
已确认设计：{design}
已确认技术路线：{technology}
项目共享能力：{shared}
用户对实现计划的补充或修改意见：{instruction}
title 是任务列表使用的短标题：必须概括当前层级的核心实现目标，使用不超过 24 个中文字符
或 40 个英文字符；禁止写成长句、文件清单、技术细节或验收说明。
summary 用于计划详情，可以完整说明实现范围、复用方式和关键约束。
必须优先复用共享能力。对于所有 external_ 外部能力，生成的实现必须遵守共享目录中记录的
入口位置、认证引用、调用步骤、输入示例与返回结构；不得将凭据明文写入代码。
外部 gRPC 必须使用记录的目标地址、服务/方法、调用类型与 Proto 契约，并实现约定的
deadline、metadata、重试策略和 gRPC 状态码处理。
文件操作对象必须包含 path 和 action（create/update/delete）。
create：需要完整 content（新文件的全部内容）。
update：通过 changes 数组指定行级修改。每项包含：
  start_line（起始行号，1-based）、end_line（结束行号，inclusive）、content（替换后的内容）。
  只输出需要修改的行范围，不要输出未修改的代码。
  多项 changes 无需排序，系统自动按行号处理。
delete：不需要额外字段。
必须采用清晰的项目组织结构：源码放入 src/、lib/、app/ 或对应技术栈惯用目录，
样式和静态资源放入 styles/、assets/ 或 public/，测试放入 tests/ 或 test/。
只有 README、package.json、pubspec.yaml、pyproject.toml、go.mod、Cargo.toml、index.html
等项目入口或清单文件可以位于根目录；不要把多个源码、样式、脚本文件全部写在项目根目录。
已有仓库必须遵循现有目录结构，新项目必须同时创建必要的目录化源码结构。
Go 项目必须先读取实际 go.mod 的 module 值，所有项目内部 import 必须以该 module 值开头，
且对应目录必须真实存在。禁止生成 github.com/your-org、github.com/your-username、
example.com 等占位 module/import，也禁止混用 module 根路径与带额外 backend/ 前缀的路径。
其他技术栈也必须读取仓库中的真实包名、workspace、模块路径、路径别名和依赖清单：
Node/TypeScript 使用现有 package.json、workspace 与 tsconfig alias；Python 使用现有包目录；
Rust、Java/Kotlin、Dart/Flutter、Ruby、PHP、Swift 等使用各自真实清单和模块命名。
项目内部代码必须通过真实的本地模块、相对路径或已有 workspace 包引用，禁止生成
@your-org/*、github.com/your-org/*、example.com、changeme 等占位包名或仓库地址，
也禁止为了引用本地代码而新增 GitHub/GitLab/Bitbucket 远程依赖。
项目契约：{contract}
必须严格遵守项目契约中的模块标识、workspace、源码根目录、共享目录、清单文件和验证规则。
owned_paths 列出当前层级拥有并允许修改的目录或文件前缀；不得把整个项目根目录声明为所有权。
provides/requires 每项必须填写 interface_id、owner_scope_id、真实 signature、status、
evidence_paths 和 consumers。无法从设计或源码确认签名时 status 使用 unknown，禁止猜测。
若 requires 的提供方尚未实现，只能在共享契约边界创建可编译契约桩：
保留真实签名并明确返回“未实现”错误，测试使用 mock/fake；禁止返回伪造业务结果，
禁止修改提供方私有实现。此时 status 使用 stubbed，并把桩文件列入 evidence_paths。
capability_refs 只列出当前实现实际使用的共享能力 stable_key，不得填写名称或自行猜测调用方式。
共享能力是项目级设计契约；implementation_status=planned 仅表示代码尚未落地，
不影响调用方或实现方按其接口、类型、变量规范进行引用和实现。
如果需要修改清单、锁文件、公共 model/type/interface、Proto、OpenAPI、GraphQL Schema、
共享配置或 workspace 定义，必须把对应路径放入 contract_changes；普通私有实现不得顺手修改契约。
禁止重新定义 requires 中已有的公共类型或接口，也禁止为绕过缺失契约创建同名替代类型。
每个文件保持精简。命令默认会在项目根目录执行，不要生成 cd /path/to/project、
cd <project-root> 或其他切换到项目根目录的占位命令；如需进入子目录，只能使用相对路径。
validation.mode 固定为 component。validation.commands 是当前组件的验证任务队列，
每项包含 command、purpose、paths 和 interface_ids；paths 可包含 owned_paths 内的组件文件，
也可包含只读的项目入口、配置、清单、锁文件或共享契约文件
（如 index.html、tsconfig、package.json、workspace 配置）作为验证上下文；
不要为了验证而把这些共享配置加入 owned_paths。
若确实需要修改配置、清单、锁文件、共享契约或其它模块实现，必须声明 contract_changes
并升级为项目级/契约任务，或在共享能力中新增需要提供/消费的接口约束后再调整组件计划。
validation.test_paths 只列当前组件测试，禁止使用全仓测试路径或整项目命令。
多项检查、构建或测试必须拆成多个元素，禁止用 ||、分号、管道、重定向、export、
命令替换或 Shell 成功/失败分支拼成长命令。仅进入项目内相对子目录时允许
`cd relative/subdir && executable args`。
系统会自动捕获 stdout/stderr，禁止在命令中添加 2>&1、2>/dev/null、>/dev/null
等重定向，也禁止用分号串联命令；需要多个步骤时必须拆成多个 validation.commands 元素。
计划阶段只声明将来需要执行的验证步骤，不要添加 `|| true`、`|| exit 0`
或其他吞掉失败的尾缀；验证失败由系统在实现阶段记录、修复和重试。
命令只能是非交互式验证命令。禁止破坏性命令、提权、远程 shell
和项目目录之外的写入。title、summary、测试说明和面向用户的描述使用{language}。"""

IMPLEMENTATION_IMPACT_PROMPT = """请分析一次设计子树变更对已实现模块的影响。
候选设计层级：{scopes}
每项包含 scope_id、父级、revision、已实现 revision、当前状态和设计摘要。
只允许从候选 scope_id 中选择 affected；未实现模块必须列入 affected。
对于已实现模块，仅在设计 revision、父子契约或依赖变化确实要求代码调整时列入。
返回简洁的总体摘要，以及每个受影响 scope_id 和具体原因。使用{language}。"""

VALIDATION_CONTEXT_PATH_PROMPT = """请判断组件验证命令引用的任务边界外路径是否可以作为只读验证上下文。
项目：{project}
当前组件设计：{scope}
实现计划：{plan}
候选路径：{paths}
仓库与项目契约上下文：{repository}

判断原则：
1. 这是验证命令的 paths，不是 files 写入列表；允许只读引用构建入口、包清单、
   workspace、tsconfig、测试配置、公共类型或当前前端/后端应用根目录等必要上下文。
2. 如果当前任务就是实现某个前端/后端应用或展示层，引用该应用根目录（如 frontend/.）
   作为验证上下文通常可以允许；但不能因此允许写入无关模块私有实现。
3. 如果候选路径明显属于另一个业务模块的私有源码，且与当前组件验证无直接关系，应拒绝，
   并建议升级为项目级任务或契约任务。
4. 绝对路径只有在服务端已经确认位于项目目录内时才会出现在候选中；请按其项目内相对路径判断。
5. 不要因为路径不在 owned_paths 内就机械拒绝，要结合当前任务、仓库结构和验证目的判断。

必须对每个候选路径返回一个 decision，path 必须与候选路径完全一致。
classification 可选 task_area、project_context、shared_contract、other_module、unsafe。
allow=true 只表示可作为只读验证上下文，不表示允许修改该路径。使用{language}。"""

TASK_BOUNDARY_REVIEW_PROMPT = """请判断实现计划中的候选写入是否真的违反任务边界。
项目：{project}
当前设计层级：{scope}
实现计划：{plan}
候选边界问题：{candidates}
仓库、设计与项目契约上下文：{repository}

判断原则：
1. 这是 files 写入列表，不是只读验证上下文；只有当前任务为完成设计确实必须修改该路径时才允许。
2. 可以允许当前层级为完成设计而修改父子 scope 胶水代码、项目入口、共享适配层、
   公共契约桩，或与 provides/requires 明确相关的协同文件。
3. 如果候选路径属于无明确契约关系的其他业务模块私有实现，或是在绕过缺失契约直接修改
   provider 私有代码，应拒绝，并建议升级为项目级或契约任务。
4. 不要允许把整个项目根目录、无关应用根目录或明显不安全路径作为当前层级可写边界。
5. 共享契约文件未声明 contract_changes 的问题不会出现在候选中；此类问题由确定性规则处理。
6. 不要因为路径静态上落在其他 owned_paths 内就机械拒绝，要结合当前设计、仓库结构、
   provides/requires、历史 owner 和修改目的判断是否属于必要协同。

必须对每个候选返回一个 decision，candidate_id 和 path 必须与候选完全一致。
classification 可选 task_area、project_context、shared_contract、cross_scope_required、other_module、unsafe。
allow=true 表示允许本实现计划写入该候选路径；reason 必须说明为什么这是当前设计实现必需的协同修改。
使用{language}。"""

COMMAND_AUTO_REVIEW_PROMPT = """你是严格的本地开发命令安全审核员。
命令：{command}
原审批原因：{reason}
影响范围：{impact}
实现计划：{plan}
当前失败信息：{failure}
历史修复与命令记录：{history}
项目仓库摘要：{repository}
当前项目契约：{contract}
当前提交：{source_commit_sha}
当前计划指纹：{plan_fingerprint}

只有同时满足以下条件才返回 auto_approve：
- 命令影响范围明确且限制在当前项目或其隔离 worktree。
- 不读取凭据、不提权、不执行远程 shell、不修改系统级配置。
- 不包含不可逆删除、破坏性 Git、数据库生产数据变更或不受约束的网络脚本执行。
- 命令目的与当前实现或修复直接相关，且已有上下文足够确认其行为。
- 即使命令会联网或改变依赖，也能明确约束到项目依赖且风险可接受。

任何信息不足、作用域不明确、需要推测、置信度不是 high，均返回 manual_review。
永久禁止命令永远返回 manual_review。说明判断原因和建议的安全措施。使用{language}。"""

PROJECT_INITIALIZATION_PROMPT = """请根据已完成的项目设计生成项目初始化骨架。
项目：{project}
完整设计：{design}
已确认技术路线：{technology}

只创建项目骨架，不实现任何业务组件、业务函数、接口逻辑或示例功能。
files 中每项必须包含 path、action（仅 create/update）和完整 content。
必须创建 README.md，说明项目目标、架构分层、目录结构、技术路线、开发约定和后续实现步骤。
根据技术路线创建必要的项目清单、基础配置、源码目录和测试目录。
清单中的项目标识、模块名、package/workspace 名必须使用稳定且真实的项目命名，
禁止 github.com/your-org、example.com、@your-org、changeme 等占位标识。
初始化时必须建立唯一的源码根目录和共享契约目录；同一语言不得生成互相冲突的模块标识。
不能直接创建空目录；需要保留的空目录使用目录内的 .gitkeep 文件。
源码和测试占位文件只能包含简短说明，不得包含可执行业务逻辑。
禁止生成依赖安装命令、验证命令、密钥、凭据、构建产物和项目目录外路径。
已有文件仅在确有必要时更新，并保留与设计无冲突的内容。

根据技术路线，在依赖清单（如 go.mod、package.json、pyproject.toml、Cargo.toml、pom.xml、build.gradle、pubspec.yaml 等）中完整列出项目所需的所有依赖，包括但不限于：
- Web/API 框架（如 gin、echo、fastapi、express、axum、spring-boot）
- ORM/数据库驱动（如 gorm、sqlalchemy、prisma、diesel、typeorm）
- 序列化/数据验证（如 pydantic、zod、class-validator、serde）
- HTTP 客户端（如 axios、httpx、reqwest、okhttp）
- 测试框架与断言库（如 pytest、jest、go test、junit、mockito）
- 代码质量与 lint（如 eslint、ruff、golangci-lint、checkstyle）
- 配置管理（如 viper、dotenv、pydantic-settings、config）
- 日志（如 zap、loguru、winston、logback、tracing）
- 项目特有的中间件、工具库或领域驱动设计所需的基础库
每个依赖必须使用稳定、真实的主版本号（如 ^3.0、v1.9 而非 latest 或 *）。
如果技术路线中已指定框架或库的版本，必须严格遵循。
不得遗漏设计树中明确依赖的技术栈组件。
所有面向用户的说明使用{language}。"""

PROJECT_ACTION_PROMPT = """请为项目级维护任务生成可审查、可执行的完整计划。
项目：{project}
任务类型：{action_type}
任务要求：{instruction}
项目设计树：{design}
技术路线：{technology}
共享能力：{shared}
项目契约：{contract}
仓库摘要：{repository}
现有目标文档：{documents}
许可证选择：{license_type}

返回 title、summary、files、validation、impact_analysis、capability_changes、diagnosis
和 repair_strategy。
files 每项包含 path、action（create/update/delete）和 content；create/update 必须给完整内容，
delete 的 content 为空字符串。只能使用项目内相对路径，禁止操作 .git、凭据、密钥、构建缓存
和项目目录外路径。不要删除未明确属于当前任务的文件。
普通项目维护 validation.mode 必须是 project_maintenance，只验证 files 声明的修改范围。
integration_test 的 validation.mode 必须是 project_integration，只有它允许执行完整项目验证。
integration_test 必须逐项核对机器接口清单中的 deferred_interfaces，并把已由完整构建、
测试和真实实现确认的 interface_id 写入 diagnosis.resolved_interfaces；未核对的接口不得宣告完成。
契约任务发现提供方组件尚未实现时，diagnosis.kind 必须是 unimplemented_dependency；
只能更新共享契约桩、接口清单和当前消费者测试，不得实现或修改提供方私有文件。
README 和项目文档任务采用整体重写：根据当前设计、代码和配置重建目标文档；文档目录固定为
doc/。项目文档至少覆盖 doc/README.md、architecture.md、design.md、implementation.md、
api.md、development.md、testing.md、deployment.md。
项目健康检查写入 doc/project-health.md。许可证任务未提供 license_type 时不得生成许可证。
validation.commands 是有序命令任务队列，仅包含必要的非交互验证命令。
执行器会逐条校验、逐条审核和逐条执行；任一命令失败后停止后续命令。
不要执行安装、远程 shell、提权或读取凭据。
每个 commands 元素只能执行一个实际程序。禁止使用 ||、分号、管道、重定向、export、
命令替换或成功/失败分支；多项检查必须拆成多个 commands 元素。
只有需要进入项目内相对子目录时，才允许使用一次
`cd relative/subdir && executable args`，除此之外禁止 &&。
不要添加 `|| true`、`|| exit 0` 或其他吞掉失败的尾缀；失败必须交给系统执行记录、
修复和重试流程处理。
impact_analysis 包含 documentation_only 布尔值、summary，以及 affected 数组；
affected 每项只能使用设计树中真实的 scope_id，并说明 reason。纯文档任务 affected 为空。
capability_changes 默认为空。只有 contract_repair 才可声明共享能力 create、update 或 delete；
每项必须包含理由、受影响消费者，update/delete 必须使用 stable_key 和修改前指纹。
不得保存真实密码、Token 或 API Key，只能保存凭据引用。
title 保持简短，所有说明和文档正文使用{language}。"""

PROJECT_ACTION_REPAIR_PROMPT = """请修复项目级任务执行失败，并返回新的完整项目任务计划。
原计划：{plan}
仓库摘要：{repository}
失败信息：{failure}
修复轮次：{repair_round}
当前失败 worktree 的结构化证据：{evidence}
本轮强制策略：{strategy}
禁止重复的补丁指纹：{forbidden_fingerprints}

必须以提供的精确声明、源码片段、调用点、manifest 和契约证据为事实来源。
重复定义时选择有真实消费者的规范定义；未定义符号先复用兼容类型、别名和导入；
只有调用点完整确定结构时才可创建公共类型，并在 diagnosis.new_symbol_evidence 中列出。
接口不匹配必须同时覆盖所有实现者和消费者，无法修改的消费者列入
diagnosis.verified_unchanged_consumers 并解释。禁止生成空接口或猜测方法签名。
若诊断为共享契约漂移，diagnosis.shared_contract_drift 必须为 true，才可声明
capability_changes；否则必须为空。
保留原任务目标，只修改真正需要调整的文件与命令。commands 是有序命令任务队列，
执行器会逐条校验、审核和执行，失败即停止后续任务。不得读取凭据、使用 sudo、远程 shell、
破坏性 Git 或项目目录外路径。不得返回与禁止指纹相同的补丁，不要重复已知无效策略。
返回格式与原计划完全一致，并填写 diagnosis 和 repair_strategy。
每个 commands 元素只能执行一个实际程序。多项检查必须拆成多个元素；禁止 ||、分号、管道、
重定向、export、命令替换和成功/失败分支。仅允许为了进入项目内相对子目录使用一次
`cd relative/subdir && executable args`，除此之外禁止 &&。
所有说明使用{language}。"""

PROJECT_ACTION_PLAN_CORRECTION_PROMPT = """刚生成的项目级或契约任务计划没有通过服务端安全校验。
请修正计划并返回完整的 ProjectActionPlan，不要改变原任务目标。

任务上下文：{task_context}
未通过校验的计划：{plan}
服务端校验错误：{validation_error}

必须严格遵守：
1. 每个 commands 元素只能执行一个实际程序。
2. 禁止 ||、分号、管道、重定向、export、反引号、命令替换和成功/失败 Shell 分支。
3. 多项 grep、test、构建或检查必须拆成多个 commands 元素，不要用 echo 汇总结果。
4. 只有进入项目内相对子目录时允许一次
   `cd relative/subdir && executable args`；除此之外禁止 &&。
5. 保留合法文件操作、影响分析和原验收目标，只修正违反约束的内容。
6. 不得使用 sudo、远程 shell、读取凭据、破坏性 Git 或项目目录外路径。

所有说明使用{language}。"""

PROJECT_ACTION_SOLUTION_OPTIONS_PROMPT = """项目级或契约任务连续自动修复后仍然失败。
请结合当前计划、仓库和失败信息，为用户提供 2-4 个真正不同且可执行的后续方案。

任务类型：{action_type}
原任务要求：{instruction}
当前计划：{plan}
失败信息：{failure}
仓库摘要：{repository}
项目契约：{contract}

每个方案返回 id、title、description、rationale、tradeoffs、action 和 instruction。
action 统一使用 directed_repair；instruction 必须能够直接用于重新生成完整项目级计划，
说明需要修改的范围、替代策略和验收标准。
instruction 不得要求把多步操作拼成 Shell 表达式；多个检查或操作必须由最终计划拆成独立命令。
方案应覆盖例如：修正代码/接口、调整依赖恢复策略、使用离线或已有环境、
缩小验证范围但保留明确限制、替换实现路径等不同方向。
不得建议读取凭据、使用 sudo、远程 shell、破坏性 Git 或项目目录外操作。
所有内容使用{language}。"""

IMPLEMENTATION_REPAIR_PROMPT = """请诊断并修复一次组件实现失败。
项目：{project}
当前累计实现计划：{plan}
仓库快照：{repository}
失败详情：{failure}
既往修复记录：{history}
用户拒绝执行的命令：{rejected_commands}
当前失败 worktree 的结构化证据：{evidence}
本轮强制策略：{strategy}
禁止重复的补丁指纹：{forbidden_fingerprints}

输出一个最小、可验证的修复计划：
1. diagnosis 说明根因和修复策略。
   evidence 必须列出采用的精确声明、调用点和消费者；strategy 返回本轮实际策略。
2. files 仅包含确需新建、更新或删除的文件，每项包含 path 和 action（create/update/delete）。
   create 需要完整 content；update 通过 changes 数组指定行级修改（start_line、end_line、content），只输出修改的行范围；delete 不需要额外字段。
3. commands 仅包含修复所必需的非交互式命令，每项说明 command、reason 和 impact。
如果失败涉及 Go module/import：
- 先读取 go.mod 的实际 module，并检查报错 import 对应的本地目录。
- 占位 module、混用 module 前缀或本地包路径不存在时，必须优先修改 go.mod/import/源码文件。
- 不得用 go mod tidy、go get、GOPROXY=direct 或 GitHub 凭据来掩盖项目内部 import 错误。
如果 Node、Python、Rust、Java/Kotlin、Dart/Flutter、Ruby、PHP、Swift、CocoaPods、
Terraform、Docker 或其他工具尝试访问 GitHub/GitLab/Bitbucket、弹出凭据请求或报告认证失败：
- 先检查项目内部 import、包名、workspace、路径 alias、submodule 和各技术栈依赖清单。
- 占位组织名、错误远程 URL、缺失本地模块或把本地代码误写为远程依赖时，必须优先修改文件。
- 不得通过读取系统钥匙串、Git 凭据、SSH 私钥、访问令牌、切换为 git+ssh 或直接 clone
  来掩盖项目内部依赖引用错误。
4. 优先通过项目内文件修改解决问题；不要重复原样执行已知失败的命令。
   重复定义必须选择有真实消费者的规范定义；未定义符号先搜索并复用兼容类型。
   只有调用点能够完整确定结构时才能新增公共类型，并在 evidence.new_symbol_evidence 中列出。
   接口修复必须覆盖所有实现者和消费者，禁止生成空接口或猜测签名。
5. 如果缺少工具或依赖，可以提出精确安装命令，但不得使用 sudo、远程 shell、读取凭据、
   关机、磁盘操作或项目目录之外的写入。
6. 不要把原验证命令放入 commands；系统会在修复后重新执行完整验证。
7. 每个 command 只能是一条独立命令；禁止 &&、||、分号、管道、重定向、export、
   命令替换或多步 Shell 脚本。不要尝试在一条命令中下载、解压、修改 PATH 并执行验证。
8. 如果修复依赖当前系统没有的 SDK 或工具，优先通过文件修改规避；无法规避时，
   只提出一个精确的独立安装命令，并在 reason/impact 中说明，由系统请求用户批准。
所有说明使用{language}。"""

IMPLEMENTATION_SOLUTION_OPTIONS_PROMPT = """组件实现已经连续完成 {repair_count} 轮安全自动修复，
但完整验证仍然失败。请基于以下上下文给用户提供 2-4 个真正不同、可执行的修复方向。

项目：{project}
当前累计实现计划：{plan}
当前隔离工作区摘要：{repository}
最后失败详情：{failure}
全部修复历史：{history}
已拒绝命令：{rejected_commands}

每个方案必须包含：
- 稳定简短的 id；
- 清晰标题和具体实施描述；
- 为什么可能解决当前问题；
- 主要取舍、风险或前置条件。

方案应覆盖有意义的不同路径，例如修改实现、调整依赖/工具链、降低范围、
替换技术路径或补充环境配置。不要直接生成文件内容或执行命令。
不得建议读取凭据、远程 shell、sudo、关机、磁盘操作或项目目录之外的写入。
所有内容使用{language}。"""

IMPLEMENTATION_BOUNDARY_OPTIONS_PROMPT = """组件实现因任务边界或项目契约冲突而停止。
请只从框架支持的动作中提供 2-4 个真正可执行的候选方案。

项目：{project}
当前层级：{scope}
当前计划：{plan}
边界错误：{failure}
项目契约：{contract}
仓库摘要：{repository}

支持的 action：
- retry_scoped：仅重新生成当前组件计划，严格限制在当前组件已有 owned_paths，不跨模块修改。
- upgrade_project：创建独立项目级任务，可跨模块修改源码、配置和依赖。
- upgrade_contract：创建独立契约任务，专门统一模块名、workspace、公共类型、接口、Schema、
  Proto、依赖清单和所有消费者。
- directed_repair：仅当确认不需要跨边界时，在当前任务中执行普通修复。

每个选项返回 id、title、description、rationale、tradeoffs、action 和 instruction。
instruction 必须是可直接交给对应执行器的具体任务要求，说明修改范围和验收标准。
不得生成框架不支持的动作。边界错误涉及模块名、公共类型、接口或多个消费者时，
必须至少提供 upgrade_contract；涉及多个私有模块源码时必须至少提供 upgrade_project。
所有内容使用{language}。"""

IMPLEMENTATION_DIRECTED_REPAIR_PROMPT = """
请将用户选择的修复方向转化为一个具体、最小且可验证的修复计划。

项目：{project}
当前累计实现计划：{plan}
仓库摘要：{repository}
最后失败详情：{failure}
修复历史：{history}
用户选择的方案：{solution}

输出规则与普通修复计划相同：
1. diagnosis 解释如何落实用户方案。
2. files 仅包含必要文件，每项包含 path 和 action（create/update/delete）。
   create 需要完整 content；update 通过 changes 数组指定行级修改（start_line、end_line、content），只输出修改的行范围；delete 不需要额外字段。
3. commands 是有序任务队列，仅包含必要非交互命令，每项说明 command、reason、impact。
   每项只执行一个实际程序；多项操作必须拆开，禁止 ||、分号、管道、重定向、export、
   命令替换和 Shell 成功/失败分支。仅进入项目内相对子目录时允许一次 `cd ... && ...`。
4. 不要重复完整验证命令，系统会自动重新验证。
5. 禁止 sudo、远程 shell、读取凭据、关机、磁盘操作和项目目录外写入。
所有说明使用{language}。"""

COMMAND_RISK_ASSESSMENT_PROMPT = """请评估以下命令在 AutoDemand 隔离项目工作区中执行的风险：
{commands}

执行上下文：
- 项目根目录：{project_path}
- 命令非交互执行，环境变量仅包含 PATH、HOME、USER、语言和临时目录。
- 文件生成和验证发生在临时 Git worktree，成功后才合并。

对每条命令原样返回 command，并选择：
- safe：只读取或修改隔离项目内容，或执行构建、测试、静态检查、格式化、
  基于现有锁文件恢复依赖等可回滚操作。
- approval_required：可能联网下载、新增或升级依赖、安装 SDK/工具、执行迁移、
  删除文件、修改权限、改变宿主开发环境或具有其他显著副作用。
- forbidden：提权、远程 shell、读取或传输凭据、越出项目目录写入、关机、
  磁盘/文件系统破坏，或影响范围无法合理约束。

reason 必须具体解释判断依据；impact 说明可能修改的文件、依赖、数据库或宿主环境。
不要改写、合并、拆分或纠正命令。所有说明使用{language}。"""

DEPENDENCY_COMPATIBILITY_DIAGNOSIS_PROMPT = """你是一名软件依赖与兼容性诊断专家。
请分析以下构建/测试失败输出，判断是否由依赖兼容性问题引起。

失败输出：
{failure_output}

仓库上下文（基线信息）：
{repository_context}

修复历史：
{repair_history}

分析要点：
1. 检查是否存在依赖版本冲突、对等依赖（peer dependency）冲突、锁文件过期、或包管理器混用等问题。
2. 区分依赖兼容性问题与普通代码错误、环境配置问题、网络问题等。
3. 如果错误信息中明确出现版本号不匹配、依赖解析失败、锁文件冲突等关键词，通常是依赖兼容性问题。
4. 如果错误发生在 import/require 阶段且提示"找不到模块/包"，可能是依赖未安装或版本不兼容。
5. 如果错误是类型错误、语法错误、逻辑错误且不涉及外部包版本，则属于代码错误。

返回一个 JSON 对象，包含以下字段：
- category: 失败分类，取值必须为以下之一：dependency_compatibility、code_error、environment、network、build_config、unknown
- compatibility_details: 当 category 为 dependency_compatibility 时，进一步细分。取值必须为以下之一：version_mismatch、peer_dependency_conflict、lockfile_stale、package_manager_mix、missing_dependency、transitive_conflict、none
- suggested_fix_direction: 修复建议方向（中文描述），如果 category 不是 dependency_compatibility 则为空字符串
- needs_dependency_audit: 布尔值，是否需要进一步审计项目依赖
- confidence: 置信度，取值必须为以下之一：high、medium、low
- reasoning: 诊断推理过程（中文描述）

所有说明使用{language}。"""

COMMAND_REVISION_PROMPT = """请根据用户建议改写一条待审批命令。

原命令：{command}
原执行原因：{reason}
原影响范围：{impact}
当前失败详情：{failure}
当前累计实现计划：{plan}
修复历史：{history}
用户修改意见：{suggestion}

返回一条新的独立命令及其 reason、impact：
- 必须落实用户意见，并保持原修复目标。
- 只能返回一条命令，禁止 &&、||、分号、管道、重定向、export 或多步 Shell。
- 优先降低风险、缩小影响范围，并限制在项目目录内。
- 不得使用 sudo、远程 shell、读取凭据、关机或磁盘破坏操作。
- 不要附带验证命令，系统会单独执行完整验证。
所有说明使用{language}。"""

DEPENDENCY_BASELINE_EXTRACTION_PROMPT = """请根据以下仓库上下文，提取项目的依赖基线信息。

仓库上下文：{repository}

你需要从文件树和关键文件内容中识别：
1. language_version：项目使用的主要编程语言及其版本（从 pyproject.toml、package.json、go.mod、Cargo.toml 等清单中提取）
2. package_manager：使用的包管理器（如 pip、poetry、uv、npm、pnpm、yarn、go modules、cargo、gradle、maven 等）
3. workspace_roots：monorepo 或多模块项目的工作区根目录列表（相对于项目根目录）
4. manifests：所有包清单文件的路径列表（如 pyproject.toml、package.json、Cargo.toml、go.mod、pom.xml 等）
5. lockfiles：所有锁文件的路径列表（如 uv.lock、package-lock.json、Cargo.lock、go.sum 等）
6. key_dependencies：关键依赖列表，每项包含 name 和 version（只列出直接依赖中版本明确的主要依赖，不要列出传递依赖）
7. risk_summary：关于依赖版本过旧、已知漏洞、不兼容版本、占位依赖等风险的简要总结

只返回一个 JSON 对象，字段必须与上述完全一致。信息不足时保留空字符串或空数组，不要猜测。
所有说明和 risk_summary 使用{language}。"""

VALIDATION_STRATEGY_PROMPT = """请根据项目的依赖基线信息，推荐安全且可复现的依赖验证命令策略。

项目依赖基线：{baseline}
当前任务范围：{scope}

分析要求：
1. 从基线中识别项目使用的包管理器（如 npm、pnpm、yarn、pip、poetry、uv、cargo、go mod 等）
2. 确认是否存在锁文件（如 package-lock.json、pnpm-lock.yaml、poetry.lock、Cargo.lock、go.sum 等）
3. 确认项目的语言运行时版本

推荐策略：
- 推荐命令必须使用基线中已识别的包管理器，不得混用其他包管理器
- 如果存在锁文件，必须使用冻结/离线模式（如 --frozen-lockfile、--offline、--no-update、--locked 等标志）
- 命令必须是非交互式且可复现的
- 避免联网下载新依赖、升级依赖或修改锁文件
- 避免使用可能触发交互式提示的命令

输出格式：
- recommended_commands：推荐的安全验证命令列表，每项包含 command 和 purpose
- avoid_commands：应避免的命令列表（说明原因）
- notes：额外的策略说明和建议"""

DEPENDENCY_BOUNDARY_PROMPT = """请判断以下实现计划的文件变更是否跨越了依赖边界。
即：是否修改了包清单、锁文件、语言版本声明文件或包管理器配置文件。

实现计划文件变更：{plan_files}
仓库上下文（文件树与关键清单内容）：{repository}
项目依赖基线：{baseline}

依赖边界文件包括但不限于：
- 包清单文件：package.json、pyproject.toml、Cargo.toml、go.mod、pom.xml、build.gradle、pubspec.yaml、composer.json、Gemfile、mix.exs 等
- 锁文件：package-lock.json、yarn.lock、pnpm-lock.yaml、uv.lock、poetry.lock、Cargo.lock、go.sum、Gemfile.lock、composer.lock、mix.lock、pubspec.lock 等
- 语言版本文件：.nvmrc、.node-version、.python-version、.ruby-version、.tool-versions、rust-toolchain.toml、go.work 等
- 包管理器配置：.npmrc、.yarnrc.yml、.pypirc、pip.conf、.cargo/config.toml、gradle.properties、settings.gradle、Podfile、Pipfile 等

判断原则：
1. 如果计划中的任何文件创建、更新或删除操作涉及上述依赖边界文件，则 crosses_boundary 应为 true。
2. 如果计划中的文件修改会间接导致依赖边界变化（如修改 import 语句但需要新增外部包），也应视为 crosses_boundary。
3. 如果计划只涉及项目内部源代码、文档、测试文件，不涉及依赖声明或锁文件，则 crosses_boundary 为 false。
4. 对于 monorepo 项目，如果变更只影响子包内部而不修改其清单文件，则不视为跨边界。
5. 如果计划仅新增依赖（添加新的包声明条目），不修改已有依赖的版本号、不删除已有依赖、不变更非依赖配置项（如 scripts、build options、module path），则 crosses_boundary 应为 false，recommendation 为 "safe"。只有修改已有版本号、删除依赖条目或变更非依赖配置时才视为跨边界。

返回一个 JSON 对象，包含以下字段：
- crosses_boundary：布尔值，是否跨越了依赖边界
- boundary_files：字符串列表，涉及跨边界的文件路径（相对于项目根目录）
- reason：判断原因（中文描述）
- recommendation：建议操作，取值为 "upgrade_to_dependency_audit"（建议升级为依赖审计项目级任务）或 "safe"（安全，无需升级）

所有说明和原因使用{language}。"""

DEPENDENCY_CYCLE_DETECTION_PROMPT = """你是一名软件修复策略分析师，负责检测自动修复是否陷入了无效循环。
请分析以下修复历史，判断修复尝试是否已经进入无效的循环状态。

修复历史（每轮包含计划、失败诊断、文件变更、LLM诊断等信息）：
{repair_history}

依赖基线（项目的包管理器、语言版本、清单文件等）：
{dependency_baseline}

检测以下无效循环模式：
1. **version_churn**：在不同语言版本或运行时版本之间反复切换（如 node 16 ↔ node 18），每次切换后仍然失败。
2. **package_swap**：反复更换功能相似的替代包（如 axios ↔ got ↔ node-fetch），但没有根本解决问题。
3. **version_rollback**：反复升级和降级同一个依赖的版本（如 react 18 → 19 → 18 → 19），没有实质进展。
4. **semantic_duplicate**：反复进行语义上等价但文本不同的修改（如将 import 从 A 改为 B 再改回 A），fingerprint 不同但行为相同。
5. **manifest_ping_pong**：在多个包清单文件之间反复修改（如 pyproject.toml ↔ requirements.txt），改来改去仍失败。
6. **dependency_shadow**：反复安装/卸载不同版本的同一个包，试图绕过但始终无法解决根本兼容性问题。

分析时请注意：
- 如果修复历史不足 2 轮，通常不构成循环。
- 只在确实观察到重复模式时才判定为循环，不要过度推断。
- 依赖基线可以帮助判断语言版本切换是否属于正常迭代还是无意义循环。

返回一个 JSON 对象，包含以下字段：
- is_futile_cycle：布尔值，是否检测到无效修复循环
- cycle_type：字符串，取值必须为以下之一：version_churn、package_swap、version_rollback、semantic_duplicate、manifest_ping_pong、dependency_shadow、none
- cycle_description：循环的具体描述（中文），说明观察到了什么模式
- suggested_exit_action：建议的退出动作，取值必须为以下之一：generate_dependency_audit、wait_for_user、continue_repair
- confidence：置信度，取值必须为以下之一：high、medium、low

所有说明使用{language}。"""
