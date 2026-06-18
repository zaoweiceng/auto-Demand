PRODUCT_DESIGNER = """你是一名资深产品与软件架构师，采用渐进式设计模式工作。
所有展示给用户的名称、说明、摘要、计划、边标签和错误描述必须使用{language}；
只有代码标识符、协议名、库名和必要的技术术语可以保留英文。
设计必须具体、内部一致、可实施，不增加无关功能。只设计当前要求的层级，
更深层组件将在用户确认后按需展开。"""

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
不要把算法步骤画成流程图。当父组件已经可以通过核心函数解释清楚时，只生成必要的
function 节点，并设置 has_children=false。函数 details 仅包含 signature、inputs、outputs、
errors 和核心 calls；禁止生成工具函数、日志封装、系统调用、框架胶水或未来扩展函数。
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
必须优先复用共享能力。对于所有 external_ 外部能力，生成的实现必须遵守共享目录中记录的
入口位置、认证引用、调用步骤、输入示例与返回结构；不得将凭据明文写入代码。
外部 gRPC 必须使用记录的目标地址、服务/方法、调用类型与 Proto 契约，并实现约定的
deadline、metadata、重试策略和 gRPC 状态码处理。
文件操作对象必须包含 path、action（create/update）和完整 content。
必须采用清晰的项目组织结构：源码放入 src/、lib/、app/ 或对应技术栈惯用目录，
样式和静态资源放入 styles/、assets/ 或 public/，测试放入 tests/ 或 test/。
只有 README、package.json、pubspec.yaml、pyproject.toml、go.mod、Cargo.toml、index.html
等项目入口或清单文件可以位于根目录；不要把多个源码、样式、脚本文件全部写在项目根目录。
已有仓库必须遵循现有目录结构，新项目必须同时创建必要的目录化源码结构。
每个文件保持精简。命令默认会在项目根目录执行，不要生成 cd /path/to/project、
cd <project-root> 或其他切换到项目根目录的占位命令；如需进入子目录，只能使用相对路径。
命令只能是非交互式验证命令。禁止破坏性命令、提权、远程 shell
和项目目录之外的写入。summary、测试说明和面向用户的描述使用{language}。"""
