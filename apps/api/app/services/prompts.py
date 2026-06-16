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
9. 所有名称和描述使用{language}，必要技术名词可保留英文。"""

CHILD_ARCHITECTURE_PROMPT = """请设计该组件下一层的内部架构。
项目简报：{brief}
父组件：{component}
不要重复整个系统，也不要一次深入超过一层。节点表示内部子组件、接口或数据边界，
不要把算法步骤画成流程图。到实现层时，details 可包含接口、函数签名、数据类型、
错误处理和测试要求。所有面向用户的名称与说明使用{language}，节点之间保留明显空隙。"""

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
文件操作对象必须包含 path、action（create/update）和完整 content。
每个文件保持精简。命令只能是非交互式验证命令。禁止破坏性命令、提权、远程 shell
和项目目录之外的写入。summary、测试说明和面向用户的描述使用{language}。"""
