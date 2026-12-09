# EPUBKit ROADMAP

macOS Agent-First EPUB 工具集。唯一写入目标为 EPUB 3.3（OPF version 3.0），EPUB 2 仅作为迁移输入。Agent 负责理解、判断和编辑决策；Python 提供查询、显式操作、安全检查、验证和原子发布。

- [x] 已实现并有回归证据（不表示所有真实书籍均验收）。
- [ ] 未完成、部分支持或专项验收待完成。
- **P0**：正确性、安全与核心兼容；**P1**：主要通用能力；**P2**：后续功能。

## 开发计划（2026-12-09 重构）

按阶段推进；每次提交保持可验证的接口、测试和文档同步。P0 安全与正确性缺陷在任何阶段优先修复。

### 阶段 1：收缩 CSS 与字体分析（P0，已验收）

- [x] 删除 CSS 自定义变量递归计算、循环求解和继承环境；保留原始声明、变量依赖、查询定位及 partial 诊断。a620238 的 macOS 和 Linux 回归通过，4495bbc 完整 CI 通过。
- [x] 已移除层叠层优先级模拟和设备特征求值；保留原始条件、层名及匹配事实，未知优先级候选不参与简单基线选择。3677613 完整 CI 通过。
- [x] 已移除 font/background/all 简写展开及默认值推导，保留原始声明、变量依赖、候选位置和 partial 诊断。3677613 完整 CI 通过。
- [x] 已解除 font_usage 对获胜声明计算的依赖，汇集节点及祖先的字体族候选、@font-face、资源、Unicode 范围及 cmap 覆盖事实。3677613 完整 CI 通过。
- [x] 已统一 style_inventory 与 style_dependencies 的只读规则遍历、路径及条件提取；保持各自支持的规则范围及编辑/引用迁移安全检查。其他遍历仅在证明确有重复且可安全复用时调整。3677613 完整 CI 通过。
- [x] 更新 Schema、SKILL、工具文档、回归与基准；验证 CSS CRUD、资源引用迁移、字体操作及原书保护不受影响。3677613 完整 CI 通过。

- [x] 合并失去独立职责的 CSS 辅助模块，减少候选路径及层级重复扫描、字体资源及覆盖重复遍历；批量字体查询拒绝重复资源声明，保持资源上限。4495bbc 完整 CI 通过。

### 阶段 2：核心 EPUB 编辑（P0/P1，代码及 CI 验收完成）

- [x] 统一节点移除与尾部文本保留；统一 XML 序列化和输出大小限制，补齐元数据、引用迁移和字体 CSS 修改的边界检查。90cb94a 的 macOS 与 Linux 回归通过，后续 03252eb 完整 CI 覆盖。
- [x] 事务空提交短路、集中结构操作判定、资源扫描按需收集 ID，统一完整引用校验与相对 URI 生成。03252eb 完整 CI 覆盖前序调整。
- [x] 统一章节删除/拆分/合并前置检查，统一正文和元数据节点报告；导航查询归属导航模块。保留现有 QueryRequest/QueryResult 数据契约。03252eb 完整 CI 通过。
- [ ] 查询参数在打开书籍前完成检查；创建、编辑、预览提交共享输入摘要校验及发布结果处理；共享 XHTML 解析检查，导出复用原始成员字节。3c1f793 Linux 回归、迁移、性能、lint 与 ty 通过；Ruff 格式已修正，待完整 CI。

- [ ] 统一外部 CSS 字节序列化及输出上限；覆盖直接编辑、资源重命名和字体引用迁移，新增超限事务回滚回归。ea5524f Linux 四项任务及 macOS 检查成功，真实书籍五项中四项成功、一项排队。
- [ ] EPUB 2 导航迁移先检查原始 URI 的控制字符、百分号编码和 UTF-8 锚点；统一章节与静态引用扫描的片段解码，增加迁移诊断及原书保护回归。c63609f Linux 迁移、回归与性能通过；格式修正后 51a4a15 静态通过。
- [ ] 完善 EPUB 2 到 3.3 的迁移诊断和修复、容器安全与事务完整性。
- [ ] 统一锚点重命名、章节分合及跨文档节点迁移对外部 CSS 片段作用域的保守拒绝；按 Manifest media-type 识别 CSS，补充三种结构操作的回滚测试。待 CI。
- [ ] 完善正文范围及通用节点编辑、章节分合、目录同步、跨文档和跨目录引用迁移。
- [ ] 统一资源新增/重命名的大小写与文件目录冲突检查，保留仅改大小写的重命名；统一元数据文本定位并拒绝空白必需标题和语言。d304a61 lint、ty 与性能通过；本次修正 Ruff 格式，待完整回归。
- [ ] 完善样式、元数据、封面和资源的精确 CRUD；以真实失败用例为依据。
- [x] 复核阶段二新增实现：均为共享校验、诊断、编辑安全边界及内部公共逻辑，未引入公开操作、依赖、专门语义编辑器或持久化框架。
- [x] 阶段二最终验收：9c2c13d 的 [Linux 静态、迁移、回归、性能](https://github.com/LINYICo/EPUBKit/actions/runs/48331744883) 与 [macOS Checks](https://github.com/LINYICo/EPUBKit/actions/runs/48331744771) 全部通过。真实书籍专项验收归阶段三。

### 阶段 3：真实书籍与交付验收（P0/P1）

- [x] 03252eb 五本公开书基准完成：原书全部不变，全部已记录查询场景执行成功；两本严格编辑、两本基线例外、一本文档保护/标题前置条件跳过。Frankenstein 严格迁移至 OPF 3.0 成功。
- [ ] 全源码/测试/基准/依赖变更触发 Linux 与真实书籍验证；顶层基准失败返回非零退出码。最新工作流待独立验收。

- [ ] 重测 27 本真实书籍及其中五本私有旧书（仅授权环境，不上传）。
- [ ] 验收中英混排字体、复杂目录、章节迁移、资源优化及独立阅读器外观。
- [ ] 运行 macOS/Linux 回归、EPUBCheck、Ruff、ty、Hypothesis、现有基准和性能检查；记录明确的提交、样本及结果。
- [ ] 验收既有 TXT/JSON/HTML/XHTML 导入导出、流式和显式固定版式创建。

### 阶段 4：需求驱动扩展（SQLite 新书工作区已授权）

- [ ] 仅在具体 EPUB 编辑需求无法由既有工具满足时评估新的编辑能力。
- [ ] SQLite 新书草稿工作区主要功能已实施，见 [SQLite.md](SQLite.md)。0d68a45 Linux 全量 406 项回归、迁移和性能通过；最新跨章节操作及同提交完整 CI 待验收。不用于现有 EPUB 编辑。

## 范围约束与复审（2026-12-09）

- 判断新增能力是否解决明确的 EPUB 编辑问题、能否由现有工具组合完成、是否需要承担阅读器/专业素材工具的职责；没有实际需求或可验证收益时暂不开发。
- 字体：保留许可与字体信息、字符映射、嵌入/替换/移除、受控转换与子集化、引用和范围同步。移除字体实例化、最近匹配、回退及复合字体选择模拟；保留已验证的可变字体子集化及只读元数据。复杂字体工程暂不开发。
- CSS：保留规则/声明 CRUD、样式清单、静态选择器匹配、资源依赖和引用迁移。主动移除高成本模拟，以原始声明、候选、条件和覆盖限制服务 Agent。实际 CSS 计算、字体选择、分页和渲染由外部阅读系统负责。
- 内容/章节/引用：核心职责，保留严格迁移及通用节点编辑。复杂脚注等优先组合通用操作，不增加独立语义编辑器；有真实失败用例才扩展语法或自动化。
- 图片/资源：保留常用封面与体积优化；不扩展专业图像、音视频、任意格式转换。创建/导出优先验收现有格式；混合版式、富结构 JSON、DOCX/Markdown、完整素材导出等按明确需求再评估。
- 安全/事务：不因精简降低哈希、保护检查、引用覆盖、资源上限、原子发布与 EPUBCheck。保留预览及恢复，不扩展独立任务调度或持久化框架。
- Roadmap 中 P2 属于需求驱动评估项，不视为必做功能。实际私有/公开书籍、可复现回归和缺陷优先于合成边缘功能数量。

## Agent 功能

以下为 Agent 工作流与职责，由 SKILL、工具契约及实际任务验收支撑；不表示另有独立 Python 业务模块。

### 出版物检查与规范迁移

- [x] 检查书籍结构、版本、元数据与保护状态的工作流。
- [x] 根据验证诊断选择迁移或修复操作，保留原书。
- [ ] P0：复杂旧书迁移及修复任务的端到端验收。

### 元数据管理

- [x] 根据需求决定标题、作者、语言、描述、出版社等显式修改。
- [ ] P1：标识符、复杂 refinements、自定义元数据的实际任务验收。

### 封面管理

- [x] 决定封面替换内容、图片和替换策略。
- [ ] P1：新增/删除/跨格式封面及实际图文验收。

### XHTML 内容管理

- [x] 文本查找、内容选择、修订、清理和语义分析由 Agent 决定。
- [x] 通过节点与 XPath 查询组织显式编辑计划。
- [ ] P0：跨段落内容、脚注与复杂正文的实际编辑验收（优先组合通用节点操作）。

### 章节与导航管理

- [x] 决定章节顺序、标题、拆分边界、合并范围及导航内容。
- [ ] P1：复杂多层目录和章节变更的真实书籍任务验收。

### CSS 与排版管理

- [x] Agent 自主选择字体、字号、间距、行高、颜色、布局及样式修改；没有默认排版。
- [ ] P1：真实书籍排版任务、样式分析与阅读器外观验收。

### 字体管理

- [x] 查询字体许可、覆盖范围，决定替换、嵌入、子集化及保留文字。
- [ ] P1：真实中英混排书籍的字体替换、体积优化与字符映射验收；阅读器实际外观由外部阅读器确认。

### 资源与引用管理

- [x] Agent 判断资源是否冗余、是否需要清理、改名、优化或替换。
- [x] 通过明确资源、哈希、参考数量和计划执行，不自动删除资源。
- [ ] P1：真实大型 EPUB 清理和体积优化的任务验收。

### 创建、导入与导出

- [x] 确定书名、语言、章节、素材、样式和封面，不自动发现或选择资源。
- [ ] P1：真实多来源创作、转换与导出任务验收。

### 事务、安全与验证

- [x] 按风险选择直接执行或预览审批，显式授权覆盖/错误例外，报告发布及验证状态。
- [x] 遇到覆盖限制、前置条件失败或验证失败时，依据诊断调整计划。
- [ ] P0：跨任务中断恢复、复杂故障及 macOS 独立用例的完整验收。

### 运行环境、Skill 与 Agent 工作流

- [x] 首次/变更环境检测，复用符合要求的工具，安装升级需授权。
- [x] Schema 发现、inspect/query/execute/validate 工作流、分页和错误处理规则。
- [ ] P1：Agent 在真实任务中的工具选择、计划、组合、恢复与报告全面验收。

## 底层工具功能

### 出版物检查与规范迁移

- [x] OCF ZIP、容器、OPF 单根文件、Manifest、Spine、NAV/NCX 读取。
- [x] 规范 mimetype、安全路径、压缩类型、文件大小和完整性检查。
- [x] 可验证的 mimetype 顺序、压缩和 extra field 修复。
- [x] EPUB 2 基础迁移：NCX 多层 TOC、Page List、常见 Guide 到 Landmarks、封面声明、作者角色/排序与部分 ISBN 元数据、已识别的旧 XHTML DOCTYPE。
- [x] EPUB 3.3 目标发布及官方 EPUBCheck；不输出 EPUB 2。
- [x] 旧 XHTML 根语言属性补齐、URI 类 Identifier、出版/创建/转换日期迁移。
- [x] 旧表格 summary、已识别 DCTERMS xsi:type 迁移；Frankenstein 严格验证通过。
- [ ] P0：更多旧 XHTML/OPF/NCX 不规范结构的精确诊断和显式修复。
- [ ] P0：复杂旧书、非标准字体声明、扩展元数据及导航迁移。
- [ ] P1：多 rootfile 出版物的检查与显式选择（当前拒绝）。
- [ ] P1：完整固定版式、SVG/MathML 内容兼容验收。

### 元数据管理

- [x] Dublin Core 字段查询及支持字段的新增、替换、删除。
- [x] 元数据唯一值、必需字段、目标及事务前置条件校验。
- [x] 带属性的普通 DC/property meta 节点及 refinements 查询、受控 CRUD；保留现有 ID，拒绝删除带 ID 节点。
- [x] 主 Identifier 修改及关联 NCX UID 同步（非保护出版物）。
- [ ] P1：自定义命名空间及 prefix、metadata link CRUD、完整引用迁移。
- [ ] P1：仅在标识符编辑真实任务需要时支持标准 IDPF 混淆关联重算；否则明确拒绝或先授权解除。

### 封面管理

- [x] 声明封面查询、哈希及同媒体类型栅格封面替换。
- [x] 新建出版物时可显式指定封面和封面页。
- [x] 已有书籍封面声明设置、切换、删除；保留图片素材。
- [ ] P2：封面页与素材替换的实际任务验收。
- [ ] P2：跨格式封面替换及 SVG 封面专项处理。

### XHTML 内容管理

- [x] XHTML 文档清单、文字槽查询、分页、Unicode 偏移与精确替换。
- [x] XPath 1.0 元素查询、节点路径、子树摘要与正文节点 CRUD。
- [x] 批次内复用 DOM，检查重复 ID、保留未修改资源字节。
- [x] 单容器跨 inline 节点和相邻文本块的范围编辑。
- [ ] P1：真实任务所需的嵌套块范围编辑；优先现有范围与节点操作。
- [x] 同文档节点移动/复制、常用属性及静态 Head CRUD。
- [x] 显式跨文档子树移动及静态引用迁移（受限范围）。
- [ ] P1：复杂跨文档节点移动及样式依赖迁移。
- [x] XHTML ID/锚点精确改名及支持的本地 URI fragment 同步。
- [x] 常见 HTML/ARIA IDREF、文档内顶层 CSS ID 选择器及支持的选择器函数的精确迁移。
- [ ] P0：外部或复杂 CSS ID 选择器、其余 IDREF 与锚点迁移。
- [ ] P1：复杂脚注、注释、SVG/MathML 内联节点的通用操作。

### 章节与导航管理

- [x] Spine 查询及顺序置换，保留线性标记。
- [x] NAV/NCX TOC 层次查询与纯文本标签改名。
- [x] 简单平级 EPUB 3 章节新增、删除、拆分和合并；保守引用检查。
- [x] EPUB 3 NAV 正文节点可使用通用 XHTML CRUD。
- [x] Landmarks、Page List 分区查询及纯文本标签编辑。
- [x] NAV 链接精确改写及通用节点增删/移动操作。
- [ ] P1：复杂目录结构同步专项验收。
- [x] 显式带链接章节分合、同目录及跨目录路径重定位、区间内 IDREF 保留。
- [x] 嵌套 NAV 与受限 NAV/NCX 双目录分合同步、锚点迁移、NCX playOrder 和深度更新。
- [ ] P0：复杂章节分合、锚点迁移、章节路径迁移；NCX pageList/navList 同步通过专项回归；目录歧义及更广泛章节结构仍待完善。
- [ ] P1：固定版式及多层级章节结构的可靠编辑。

### CSS 与排版管理

- [x] UTF-8 外部 CSS 顶层规则查询、规则 CRUD、普通声明 CRUD、精确值替换。
- [x] 静态 CSS selector 匹配、样式快照与有序批次编辑。
- [x] 常见嵌套规则、@media、@supports、@font-face 等受控规则和声明编辑。
- [ ] P1：实际书籍需要的规则编辑兼容与安全覆盖。
- [x] Inline Style 整属性和静态 Head style 元素 CRUD。
- [x] Inline Style 独立声明 CRUD 及 External/Embedded/Inline CSS 统一样式清单。
- [x] 受限属性的静态作者样式层叠候选及继承查询（仅辅助定位，不计算真实排版）。
- [x] 静态伪类及命名空间匹配。
- [x] 简单 screen/print 媒体类型筛选；复杂条件保留候选和限制，不计算设备特征；3677613 CI 通过。
- [x] 层名、嵌套及导入层原始上下文查询；不再模拟优先级；3677613 CI 通过。
- [x] font/background/all 简写改为原始候选，不展开长属性和默认值；3677613 CI 通过。
- [x] 自定义变量改为原始声明及直接依赖查询；删除递归求值，a620238 的 macOS 和 Linux 回归已通过。
- [x] 选择器静态依赖与未匹配规则查询、Embedded CSS 独立规则/声明 CRUD。
- [x] 显式跨文档 Head 样式复制及 URI 重定位。
- [ ] P0：真实章节移动中的样式依赖迁移与安全拒绝验收。
- [ ] P1：实际任务中的复杂静态引用覆盖；不扩展 CSS 语义模拟、浏览器排版引擎。
- [x] 普通非 URI 属性选择器的静态引用覆盖改善；不确定属性仍拒绝。
- [ ] P1：动态 CSS 及复杂 URL 表达式的安全诊断。

### 字体管理

- [x] 常见单字体格式识别、信息、许可标志、Unicode cmap 覆盖及可变字体只读轴信息。
- [x] 显式嵌入、同格式替换、引用检查与未引用普通字体的显式移除；不自动应用排版。
- [x] 支持的 TTF/OTF/WOFF/WOFF2 包装转换，保留源字体，可选静态 @font-face 引用同步。
- [x] 静态 TrueType、非 CID CFF1 及已验证受限可变 TrueType 子集化；可选 Unicode Range 同步、字符覆盖校验与许可确认。
- [x] 标准 IDPF 字体混淆识别及授权解除；其他保护保持安全拒绝。
- [x] 先前精简后的 font_usage 与移除实例化/匹配模拟契约：d6eaa18 的 Checks、Cloud verification 和 Real EPUB benchmarks 均成功。
- [x] P0：font_usage 已解除获胜声明计算依赖，保留字体候选及可验证覆盖事实；3677613 CI 通过。
- [ ] P1：真实书籍的字体管理与中英混排优化验收；现有合成流水线通过精简前完整回归。
- [ ] P2：仅在实际书籍无法编辑时评估其他标准字体混淆或特殊格式；不将字体工程作为独立路线。

### 资源与引用管理

- [x] Manifest 资源清单、媒体类型、哈希、分页字节读取。
- [x] 常见栅格图片、静态 SVG、CSS 资源 CRUD。
- [x] 栅格图片路径迁移、静态 URI 更新、未引用栅格图片候选查询与明确删除。
- [x] 全书静态引用扫描、覆盖限制报告、资源及引用数量前置条件。
- [x] 静态 URI fragment/ID 改名与跨文档精确同步。
- [x] 常见 HTML/ARIA IDREF、文档内顶层 CSS ID 选择器统一扫描与迁移。
- [x] 专属外部 CSS 以及无其他文档 ID 冲突的共享 CSS ID 选择器迁移；静态 CSS import 依赖图。
- [ ] P0：复杂选择器、循环或不确定 CSS 依赖的安全迁移。
- [ ] P0：更多 URI 属性、CSS 依赖及复杂资源引用覆盖。
- [x] 支持的静态 CSS、字体、SVG、XHTML、NCX、栅格图片路径和相对 URI 重定位。
- [x] PNG/JPEG/WebP 转换、尺寸变换及授权损失报告。
- [ ] P1：重复资源合并由 Agent 组合编辑与删除，专项验收待完成。
- [ ] P1：资源属性和 fallback 链的通用编辑。

### 创建、导入与导出

- [x] EPUB 3.3 流式出版物创建；UTF-8 TXT、静态 HTML、XHTML 导入。
- [x] 显式图片、CSS、封面及章节顺序；原始输入哈希验证。
- [x] JSON 文本块导入及显式多级 NAV 创建。
- [ ] P2：明确创作/导入任务证明必要时评估扩展结构 JSON。
- [x] SQLite 新书创建、编辑及持久化工作区已实施；独立验收和修复复测见 [SQLite.md](SQLite.md)。
- [x] 全固定版式 XHTML 创建及每页显式 viewport。
- [ ] P2：有明确输入/任务时评估混合版式、SVG spine；外观在阅读器中验证。
- [x] TXT、单文档 HTML/XHTML、JSON 内容导出及损失报告。
- [ ] P2：有实际交付需求时评估带素材导出。
- [ ] P2：仅有明确任务时评估 Markdown/DOCX 转换；优先外部成熟工具，不引入未经授权依赖。

### 事务、安全与验证

- [x] 有序跨模块暂存视图、源/输入/候选哈希、预期值、位置和数量校验。
- [x] 单次最终封包与候选 EPUBCheck；默认新文件原子发布。
- [x] prepare/commit/abort、过期 prune、已知候选哈希 recover。
- [x] 显式原位覆盖、协作锁、身份及哈希检查、文件和目录 fsync、发布/验证/清理状态区分。
- [x] EPUB 3 同标准的精确错误基线例外；迁移与容器修复严格验证。
- [x] ZIP/XML/CSS/图片/字体/请求及报告资源限制，拒绝脚本危险结构和保护出版物的相关高风险操作。
- [ ] P0：恶意归档、资源压力、实体、外部资源、损坏素材、签名/加密及验证器终止的完整独立安全覆盖。
- [ ] P0：端到端事务属性测试、非协作进程竞争及崩溃耐久性边界验证；不承诺不受约束的外部进程原子 CAS。
- [ ] P1：可精确定位的更多修复与错误比较场景。

### 运行环境、Skill 与 Agent 工作流

- [x] 六个 CLI 命令、JSON 契约、结构化错误及工具 schema。
- [x] uv 项目环境、Homebrew 管理系统工具、doctor 与真实冒烟测试。
- [x] macOS CI、Ruff lint/format、ty、pytest、Hypothesis、Memray、真实书籍基准。
- [ ] P1：全新 macOS 安装及最新依赖、wheel 构建/安装与许可证验收固化。
- [ ] P1：性能继续测量，减少 XML 重复解析、控制大型书籍写入内存。
- [ ] P0：实际新版 27 本书兼容性复测，重点验证五本私有旧书的迁移（仅用户授权环境，不上传 GitHub）。
- [ ] P1：独立回归脚本全部收录或等效重建，完整 macOS 验收。
- [ ] P2：正式版本 Release 与持续维护。

## 当前不纳入范围

- 多语言内容转换、音视频处理、无障碍阅读专项开发。
- 商业 DRM 处理、EPUB 2 创建/输出、降级转换。
- Calibre 依赖、自动清理决策、默认排版、独立 LLM 调度框架、现有 EPUB 的持久化索引、插件框架。SQLite 仅用于已实施的新书工作区。
- 字体生产（实例化、设计轴修改、复杂度量表、CID/CFF2 或集合专项编辑）、字体最近匹配/回退/复合选择算法、字形塑造与阅读器渲染；不扩展为浏览器 CSS 计算引擎。
- 保留原有数据；不因排除专项功能主动删除对应合法内容。

## 验收基线

- d304a61（资源路径与元数据 CRUD）：[Linux Cloud verification](https://github.com/LINYICo/EPUBKit/actions/runs/48331174247) lint、ty 与性能通过，Ruff 格式失败；本次修正格式并统一工具文档。迁移、回归及 macOS 尚待完成。
- 51a4a15（结构操作 CSS 片段安全）：[Linux Cloud verification](https://github.com/LINYICo/EPUBKit/actions/runs/48330431316) 静态与性能通过，迁移和回归尚在运行。
- c63609f（旧书 URI 校验）：[Linux Cloud verification](https://github.com/LINYICo/EPUBKit/actions/runs/48328779640) 回归、迁移、性能通过，格式问题已在 51a4a15 修复。
- ea5524f（CSS 输出上限）：[Linux Cloud verification](https://github.com/LINYICo/EPUBKit/actions/runs/48328000010) 与 [macOS Checks](https://github.com/LINYICo/EPUBKit/actions/runs/48328000177) 成功；[Real EPUB benchmarks](https://github.com/LINYICo/EPUBKit/actions/runs/48328000130) 四项成功，Frankenstein 排队。

- 78e0e97：Linux 回归、迁移、性能任务成功；静态任务仅 real_book.py 格式失败。macOS 与四个公开样本任务被取消，Frankenstein 任务成功。修正格式后需重新完整验收。

- 3c1f793（发布公共逻辑与查询参数前置）：[Linux Cloud verification](https://github.com/LINYICo/EPUBKit/actions/runs/48313914689) 的回归、迁移、性能任务成功，静态任务仅格式失败；[macOS Checks](https://github.com/LINYICo/EPUBKit/actions/runs/48313914767) 格式失败。后续提交修正格式，并扩大真实书籍工作流触发范围以覆盖所有生产代码、测试与依赖变更。

- 03252eb（章节和查询公共实现）：[macOS Checks](https://github.com/LINYICo/EPUBKit/actions/runs/48307213070)、[Linux Cloud verification](https://github.com/LINYICo/EPUBKit/actions/runs/48307213175)、[Real EPUB benchmarks](https://github.com/LINYICo/EPUBKit/actions/runs/48307213168) 均成功，覆盖前序事务和资源扫描调整。

- 90cb94a（XML 公共操作）：[macOS Checks](https://github.com/LINYICo/EPUBKit/actions/runs/48303400099) 与 [Linux Cloud verification](https://github.com/LINYICo/EPUBKit/actions/runs/48303400130) 成功；[Real EPUB benchmarks](https://github.com/LINYICo/EPUBKit/actions/runs/48303400084) 尚未完成。

- 4495bbc（CSS 与字体专项精简完成）：[macOS Checks](https://github.com/LINYICo/EPUBKit/actions/runs/48295310719)、[Linux Cloud verification](https://github.com/LINYICo/EPUBKit/actions/runs/48295310626)、[Real EPUB benchmarks](https://github.com/LINYICo/EPUBKit/actions/runs/48295310683) 均成功。真实书籍基准仅覆盖公开样本和已执行场景；27 本真实书籍完整验收仍待完成。

- 3677613（CSS/字体分析精简）：[macOS Checks](https://github.com/LINYICo/EPUBKit/actions/runs/48291036779)、[Linux Cloud verification](https://github.com/LINYICo/EPUBKit/actions/runs/48291036868)、[Real EPUB benchmarks](https://github.com/LINYICo/EPUBKit/actions/runs/48291036766) 均成功。此基线确认层叠、媒体、简写精简和只读规则遍历重构；后续内部实现调整需独立回归。

- a620238（CSS 变量精简后）：[macOS Checks](https://github.com/LINYICo/EPUBKit/actions/runs/48288050520) 与 [Linux Cloud verification](https://github.com/LINYICo/EPUBKit/actions/runs/48288050533) 成功；[Real EPUB benchmarks](https://github.com/LINYICo/EPUBKit/actions/runs/48288050460) 尚未完成。

- d6eaa18（字体精简后）：[Checks](https://github.com/LINYICo/EPUBKit/actions/runs/48283703061)、[Cloud verification](https://github.com/LINYICo/EPUBKit/actions/runs/48283703118)、[Real EPUB benchmarks](https://github.com/LINYICo/EPUBKit/actions/runs/48283703206) 均成功。本次 CSS 变量精简需单独回归，不能继承前一提交的验收结论。

- 01b826b（精简前）：Linux [48277688215](https://github.com/LINYICo/EPUBKit/actions/runs/48277688215) 375 项完整回归、262 项专项回归、静态/性能通过；macOS [48277688092](https://github.com/LINYICo/EPUBKit/actions/runs/48277688092) 成功；[五本公开书](https://github.com/LINYICo/EPUBKit/actions/runs/48277688262) 原书均不变，仅 Moby Dick 含四个字体资源。精简后的接口和测试基线待重新验收。

- 823d73b：Linux [48275029664](https://github.com/LINYICo/EPUBKit/actions/runs/48275029664) 253 项专项回归、静态检查与性能通过；Linux 366 项完整回归及 macOS [48275029742](https://github.com/LINYICo/EPUBKit/actions/runs/48275029742) 366 项通过。

- afbd298：macOS [48271730715](https://github.com/LINYICo/EPUBKit/actions/runs/48271730715) 与 Linux [48271730678](https://github.com/LINYICo/EPUBKit/actions/runs/48271730678) 各 350 项完整回归通过；650b847：Linux [48273060112](https://github.com/LINYICo/EPUBKit/actions/runs/48273060112) 242 项专项回归通过，格式已在 7c28ffb 修复。

- 8f4fb0a：Linux [48269216950](https://github.com/LINYICo/EPUBKit/actions/runs/48269216950) 336 项完整、223 项专项回归通过；fa72060：Linux [48269843353](https://github.com/LINYICo/EPUBKit/actions/runs/48269843353) 227 项专项回归、静态检查和性能通过；macOS [48269843298](https://github.com/LINYICo/EPUBKit/actions/runs/48269843298) 与 Linux 各 340 项完整回归通过。

- 8d7956d：Linux [48266145828](https://github.com/LINYICo/EPUBKit/actions/runs/48266145828) 和 macOS [48266145798](https://github.com/LINYICo/EPUBKit/actions/runs/48266145798) 各 327 项通过、1 项失败（tinycss2 等价 Unicode 区间字符串序列化断言）；已改为区间语义断言，待回归。真实书籍 [48266146281](https://github.com/LINYICo/EPUBKit/actions/runs/48266146281) 完成。

- fcfbf85：Linux [48264878108](https://github.com/LINYICo/EPUBKit/actions/runs/48264878108) 208 项专项回归、321 项完整回归、静态及性能检查通过；macOS CI 成功。

- e7085ce：Linux [48262386609](https://github.com/LINYICo/EPUBKit/actions/runs/48262386609) 313 项完整回归、200 项专项回归通过；macOS [48262386726](https://github.com/LINYICo/EPUBKit/actions/runs/48262386726) 313 项通过；[公开样本](https://github.com/LINYICo/EPUBKit/actions/runs/48262386597) 五本原书哈希不变，显式 screen 场景仍为两本无覆盖问题、三本各一项。

- 5346ea1：Linux [48260159397](https://github.com/LINYICo/EPUBKit/actions/runs/48260159397) 288 项完整回归、175 项专项回归通过；macOS [48260159231](https://github.com/LINYICo/EPUBKit/actions/runs/48260159231) 成功；[真实书籍](https://github.com/LINYICo/EPUBKit/actions/runs/48260159211) 五本原书不变，显式 screen 场景两本无覆盖问题、三本各一项。

- 69636a4：macOS [48254895849](https://github.com/LINYICo/EPUBKit/actions/runs/48254895849) 269 项测试通过；Linux [48254895824](https://github.com/LINYICo/EPUBKit/actions/runs/48254895824) 成功；[公开样本](https://github.com/LINYICo/EPUBKit/actions/runs/48254895821) 五本书的样式清单和层叠诊断成功、原始哈希不变；层叠覆盖均为 partial，已定位命名空间、媒体和伪类限制。

- c1d9bd5：macOS [48252049266](https://github.com/LINYICo/EPUBKit/actions/runs/48252049266) 259 项测试通过；Linux [48252049241](https://github.com/LINYICo/EPUBKit/actions/runs/48252049241) 成功；[公开样本](https://github.com/LINYICo/EPUBKit/actions/runs/48252049330) 五本原书不变，Frankenstein 严格迁移和编辑通过。

- e2b1070：公开样本 [48250112361](https://github.com/LINYICo/EPUBKit/actions/runs/48250112361) 中 Frankenstein 严格迁移及编辑均通过，原书不变；macOS 252 项通过、1 项 CLI 操作清单断言失败（新增 content.replace_range 后清单未同步），已修正并等待重新验收。

- 83ca749：macOS [48244855332](https://github.com/LINYICo/EPUBKit/actions/runs/48244855332) 246 项测试通过；Linux [48244855421](https://github.com/LINYICo/EPUBKit/actions/runs/48244855421) 成功。公开样本 [48244855504](https://github.com/LINYICo/EPUBKit/actions/runs/48244855504)：5 本原书哈希不变，Moby Dick 严格编辑通过，Bible/Illustrated 保留原有错误，儿童文学跳过编辑，Frankenstein 候选未通过严格验证。共享 CSS、跨目录分合、双目录同步通过完整回归。

- e82159a：macOS 48241001859 和 Linux 48241001780 完整通过；专属外部 CSS ID 选择器、同目录链接章节分合、嵌套 NAV 和区间内 IDREF 保留已通过回归。

- 68a08af：macOS CI 48236822561 通过 238 项测试；Linux 48236822635 成功；公开样本 48236822558 中 Frankenstein 已越过旧元数据迁移失败位置，仍未通过最终 EPUBCheck，原书不变。

- c8127cc：macOS CI 48233853992 通过 227 项测试、Ruff、ty、构建、冒烟及 Memray；Linux 48233854059 通过。公开样本 48233854044 的五本原书哈希均不变；Moby Dick 严格编辑通过，Bible/Illustrated 保留基线错误，儿童文学跳过编辑，Frankenstein EPUB 2 仍因 `opf:event=publication` 阻塞。公开样本工作流成功不等于所有书籍严格验证通过。

- 759e4be：macOS CI 48223063794、Linux Cloud verification 48223063836 均成功，各 220 项完整测试；覆盖静态锚点、路径迁移、CSS、节点、封面声明、IDPF 字体、JSON/固定版式/多层 NAV、Head 和导出。最新素材转换另行验收。

- d49c75b：macOS CI 48082934039 通过 196 项测试、Ruff、ty、Memray 及冒烟测试；Linux Cloud verification 48082934114 通过。
- 996931d：独立 Dots 测试 191 项项目回归、73 项独立用例（38 PASS、30 SAFE_REJECT、1 格式失败、1 BLOCKED、3 SKIPPED），27 本实际测试原书哈希未变；旧书兼容结果不能直接代表新迁移策略。
- ROADMAP 中只勾选有实现证据的功能，未验收或有明确限制的范围单列。Agent 的职责不意味着已存在独立业务模块。

## Dots 独立验收缺陷修复（2026-12-10）

1cd51bf 独立测试：408 项回归、28 本真实 EPUB 原书不变、395 项独立检查（308 PASS、66 SAFE_REJECT、2 BASELINE_EXCEPTION、3 FAIL、16 其他状态）。交付结论 FAIL。重点修复：

- [ ] EPUB 3.3 唯一目标：官方 EPUBCheck 5.3.0 固定验证版本，Linux/macOS/真实书工作流与运行时一致；待新 CI 和中文书差分复测。
- [ ] SQL-REC-01：显式 draft.recover、只读恢复诊断、活动锁分类和大事务中断回归，待 CI 和三次独立复现。
- [ ] FMT-S04：外部 CSS 同属性无引用标量替换避免无关全书引用阻塞；其他结构编辑维持完整扫描。
- [ ] FMT-V02：仅在 color/background-color 声明位置允许 var()；仍扫描实际 URL，不解析变量值，其他动态引用维持保守拒绝。
- [ ] FMT-C03 和 DOC-DIVERGENCE：按 operation 分派请求，统一字体/内联及嵌套 CSS 契约、摘要与引用计数文档。
- [ ] 大型 SQLite 草稿引用查询已去除临时素材及 ZIP 文件物化，复用出版构建和原生资源视图；待 CI 和 I/O/内存对照测量。
- [ ] 正文搜索已改用单次路径/作用域遍历、C 层非重叠计数跳页和按命中计算摘要，普通 EPUB 查询延迟导入 SQLite；保留现有文本槽语义。新增旧实现等价测试和深页/未命中基准；待同提交 CI 及同环境前后测量。
- [ ] 28 本真实样本专项复测及独立 macOS 阅读器验收。

修复基线 c22d41a：[Linux Cloud verification](https://github.com/LINYICo/EPUBKit/actions/runs/48367697690) 四项全部通过，415 项完整回归；macOS 与真实样本仍待完成。本轮正文搜索重构需要重新验收。
