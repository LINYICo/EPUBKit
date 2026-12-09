# EPUBKit ROADMAP

macOS Agent-First EPUB 工具集。唯一写入目标为 EPUB 3.3（OPF version 3.0），EPUB 2 仅作为迁移输入。Agent 负责理解、判断和编辑决策；Python 提供查询、显式操作、安全检查、验证和原子发布。

- [x] 已实现并有回归证据（不表示所有真实书籍均验收）。
- [ ] 未完成、部分支持或专项验收待完成。
- **P0**：正确性、安全与核心兼容；**P1**：主要通用能力；**P2**：后续功能。

## 当前开发顺序

1. 真实书籍兼容性与复杂 NAV/NCX 同步（P0）。
2. 跨节点文本范围编辑、跨文档节点移动及引用迁移（P1）。
3. Inline CSS 声明、静态层叠与继承（P1）。
4. 字体、资源、创建与导入导出功能补齐（P1）。
5. SQLite 新书工作区另行授权，见 [SQLite.md](SQLite.md)。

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
- [ ] P1：跨段落内容、脚注与复杂正文的实际编辑验收。

### 章节与导航管理

- [x] 决定章节顺序、标题、拆分边界、合并范围及导航内容。
- [ ] P1：复杂多层目录和章节变更的真实书籍任务验收。

### CSS 与排版管理

- [x] Agent 自主选择字体、字号、间距、行高、颜色、布局及样式修改；没有默认排版。
- [ ] P1：真实书籍排版任务、样式分析与阅读器外观验收。

### 字体管理

- [x] 查询字体许可、覆盖范围，决定替换、嵌入、子集化及保留文字。
- [ ] P1：真实中英混排书籍的字体优化、缺字及渲染验收。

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
- [ ] P1：已有标准字体混淆时的 Identifier 变更及关联重算。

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
- [ ] P1：任意嵌套块范围编辑。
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
- [ ] P1：其余复杂规则语法与安全覆盖。
- [x] Inline Style 整属性和静态 Head style 元素 CRUD。
- [x] Inline Style 独立声明 CRUD 及 External/Embedded/Inline CSS 统一样式清单。
- [x] 12 项受限属性的静态作者样式层叠候选及继承查询。
- [x] 静态伪类、命名空间及显式媒体环境分析。
- [x] 顶层命名 Cascade Layers 及普通/important 优先级。
- [x] 嵌套、点分隔命名及匿名层；Linux 完整回归通过。
- [ ] P1：无条件命名/匿名 import layer 已提交，待回归；条件层顺序仍待完善。
- [x] 受限 font/background/all 简写及自定义变量解析；Linux 完整回归通过。
- [ ] P1：选择器静态依赖与未匹配规则查询、Embedded CSS 独立规则/声明 CRUD 已提交，待回归。
- [ ] P1：显式跨文档 Head 样式复制及 URI 重定位已提交，待回归；复杂样式依赖迁移仍待完善。
- [ ] P1：其他 CSS 语法及复杂依赖；不开发浏览器排版引擎。
- [x] 普通非 URI 属性选择器的静态引用覆盖改善；不确定属性仍拒绝。
- [ ] P1：动态 CSS 及复杂 URL 表达式的安全诊断。

### 字体管理

- [x] TTF、OTF、WOFF、WOFF2 单字体检查、字体信息和 Unicode 覆盖。
- [x] 静态 TrueType 保守子集化，许可证确认、字形覆盖校验。
- [x] 同格式字体替换、显式嵌入、支持的字体包装格式转换。
- [x] 显式 @font-face 添加，不自动应用排版。
- [x] 标准 IDPF 字体混淆识别及授权解除。
- [ ] P1：Adobe 字体混淆、重新混淆及保留混淆的编辑；不处理商业 DRM。
- [ ] P1：受限静态 CFF1 子集化及可变字体轴/命名实例查询已提交，待回归。
- [ ] P1：受限 TrueType 可变字体子集化及完整轴实例化已提交，待回归。
- [ ] P1：CID/CFF2、复杂变体度量表及 TTC/OTC 字体集合支持。
- [x] 已有嵌入字体包装格式转换及未引用字体移除。
- [x] 指定节点 font-family 候选、加载的 @font-face 及字体 cmap 字符覆盖联合查询。
- [x] 字体引用诊断与 Unicode 范围、逐字体声明字符覆盖（Linux 完整回归）。
- [x] font.convert 可选静态 @font-face 引用同步（Linux 专项回归）。
- [x] 字体声明精确兼容性和分页联合覆盖（macOS 与 Linux 各 350 项完整回归通过）。
- [x] 普通/斜体候选最近匹配、字体族顺序覆盖及复合字体定义顺序。
- [ ] P1：复杂倾斜角、字体合成及真实渲染分析。
- [x] font.subset 可选 Unicode Range 同步（242 项 Linux 专项回归通过）。
- [x] 中英混排合成字体优化流水线通过 EPUBCheck、macOS 与 Linux 完整回归。
- [ ] P1：字形 shaping/复杂脚本的实际兼容性与渲染验证。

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
- [ ] P1：丰富结构 JSON。
- [ ] 后续：SQLite 新书创建、编辑及持久化工作区，详见 [SQLite.md](SQLite.md)；当前只记录规划，暂不开发。
- [x] 全固定版式 XHTML 创建及每页显式 viewport。
- [ ] P2：混合版式、SVG spine 及阅读器外观验收。
- [x] TXT、单文档 HTML/XHTML、JSON 内容导出及损失报告。
- [ ] P2：带素材的完整导出。
- [ ] P2：Markdown、DOCX 导入/导出（后续评估，不引入未经授权依赖）。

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
- Calibre 依赖、自动清理决策、默认排版、独立 LLM 调度框架、现有 EPUB 的持久化索引、插件框架。SQLite 新书工作区是另行排期的未来功能。
- 保留原有数据；不因排除专项功能主动删除对应合法内容。

## 验收基线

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
