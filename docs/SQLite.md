# SQLite 专项设计

状态：新书工作区主要功能已实施。c22d41a Linux 四项任务全部通过，415 项全量回归；独立恢复/性能复测及 macOS 最终验收尚待完成。通用功能见 [ROADMAP.md](ROADMAP.md)。

## 架构

单书单个 .epubkit SQLite 文件。标准库 sqlite3、STRICT 表、DELETE journal、短连接、BEGIN IMMEDIATE、外键、application_id 与 user_version。草稿数据库为唯一持久化事实来源；XHTML 为唯一正文表示，CSS 与素材原始字节保存在 resources BLOB 中。五表 book、metadata、chapters、resources、revisions 分别管理标识/布局/版本、基础元数据、稳定章节 ID 与顺序、资源和操作摘要。初期全局 revision 每次成功编辑递增；尚无逐版内容历史或撤销。

## 第一批实现

- draft.create：建立空白书稿，稳定标识，流式或固定布局。
- draft.query：概况、分页章节/资源及分段文本查询；返回 revision、资源哈希。
- draft.edit：原子批次，expected_revision；章节写入/替换/删除/排序、基础元数据更新、图片/CSS 写入/替换、封面声明。章节使用固定文件名、稳定 ID、现有输入转换及可选 viewport。未完成书稿可保存，引用完整性在出版时检查。
- draft.publish：读取一致性指定版本快照，临时材料化为现有 CreateRequest，沿用原构建、静态引用检查、严格 EPUBCheck 和原子发布。数据库不受出版成败影响。现有 CreateRequest 已扩展显式许可字体及额外 Dublin Core 字段；不引入第二个出版引擎。
- 每次事务自动保存并关闭连接。数据库大小 256 MiB，草稿资源总量 64 MiB，单资源 32 MiB，最多 1000 章节/3000 资源；创建仍受现有构建限额约束。未知 schema 拒绝，尚不支持迁移旧 schema。

## 后续开发与验收

- [ ] 已接入原生文本范围、节点、属性、外部/内联/嵌入 CSS 操作，以及单资源 content/nodes/styles/rules 查询和全书引用诊断；等待 CI。
- [ ] 已实现显式许可字体导入/替换、字体查询、额外 Dublin Core 字段、显式素材删除及现有引用扫描复用，待 CI。草稿可暂时存在断链，出版必须拒绝未解决引用；删除封面素材前须清除封面声明。扩展 refinements、草稿字体转换/子集化仍待评估；受限跨文档编辑见下节。
- [ ] 已接入一致性备份、恢复到新文件、完整性诊断、出版预览与版本/文件摘要绑定，待 CI。未知 schema 拒绝打开；目前只有 schema 1，尚无实际版本迁移需求。
- [ ] 验证关闭重开、回滚、版本冲突、真实 EPUBCheck 出版及固定版式。
- [ ] 验证大素材、长期修订与真实性能；按证据评估历史撤销、WAL 或索引。

现有 EPUB 继续使用原生 ZIP/XML/CSS 事务，禁止强制导入 SQLite。Agent 决定编辑内容、样式和资源；Python 提供显式操作、校验、持久化及出版。未经授权不上传书稿。

2026-12-09 核查：[Python sqlite3](https://docs.python.org/3.15/library/sqlite3.html)、[SQLite STRICT](https://www.sqlite.org/stricttables.html)、[SQLite PRAGMA](https://www.sqlite.org/pragma.html)、[SQLite foreign keys](https://www.sqlite.org/foreignkeys.html)。

## 备份与出版审批

使用 draft.backup 或 draft.restore，指定 source、expected_revision 和新 .epubkit output；两者使用 SQLite Backup API 复制一致性版本，并检查源和目标的数据库结构、外键、修订序列、资源路径及内容摘要。恢复不覆盖当前工作区。draft.query kind=integrity 检查持久化数据，不代表 EPUB 合规。draft.publish prepare=true 生成未出版候选，使用现有 transaction.commit/abort/prune 审批。审批绑定草稿版本、数据库文件 SHA-256 和候选摘要；草稿变更后重新准备。DELETE journal 模式是当前受支持的工作区模式。直接出版仍使用明确版本的一致性快照。

2026-12-10 核查：[SQLite Backup API](https://www.sqlite.org/backup.html)、[SQLite PRAGMA integrity_check/foreign_key_check](https://www.sqlite.org/pragma.html)、[Python sqlite3.Connection.backup](https://docs.python.org/3/library/sqlite3.html#sqlite3.Connection.backup)。

## 跨章节结构编辑

新增 content.node_move_between、chapter.split、chapter.merge，复用原生章节与引用迁移逻辑。通过未出版的一致性快照执行，变化的原生资源在同一个 SQLite 事务写回，并重新检查引用。章节分合使用稳定草稿 ID 顺序作为 expected_order，仅支持无封面、平面 TOC、流式章节，拆分目标固定 EPUB/text/；合并暂不支持 migrate_references=true（现有草稿 TOC 无法表示合并后的片段导航）。跨文档节点移动复用原有锚点及引用约束。结构编辑要求当前全书引用完整；普通草稿编辑仍可暂时不完整。新增测试待 CI。

## CI 验收记录

- [be47023 Linux](https://github.com/LINYICo/EPUBKit/actions/runs/48341820621)：400 项全量回归通过，迁移及性能通过；静态类型与格式问题在后续提交修正。
- [5843a4a Linux](https://github.com/LINYICo/EPUBKit/actions/runs/48343065141)：402 项全量回归通过，迁移及性能通过；格式问题在后续提交修正。
- [0d68a45 Linux](https://github.com/LINYICo/EPUBKit/actions/runs/48344002845)：406 项全量回归通过，迁移及性能通过；导入排序已在 8eea190 修正。
- [8eea190 Linux](https://github.com/LINYICo/EPUBKit/actions/runs/48344763016)：lint、ty 及性能通过；Ruff format 仅一处折行差异已修复，迁移及回归尚待最终结果。macOS 仍待验收。

## 异常中断恢复

普通只读查询遇到 SQLite hot rollback journal 返回 DRAFT_RECOVERY_REQUIRED，保留数据库及日志。经用户授权使用 draft.recover（source、expected_revision），通过 SQLite 自身锁与 rollback journal 完成恢复，在写事务内检查已提交修订及完整性，不增加业务修订，不手动删除日志。活动锁返回 DRAFT_BUSY。预期版本不符时停止；SQLite 可能已完成必要的物理回滚，未执行新的业务修改。测试证据待 CI。核查 2026-12-10：[SQLite locking and hot journals](https://www.sqlite.org/lockingv3.html)。

独立验收 1cd51bf：22 章新书、500 次小事务与 1000 章规模通过；大事务中断后的只读恢复为 P1 发布阻塞。恢复代码已实施，仍需新 CI 及独立复测，不宣称已解决交付阻塞。

### 引用查询 I/O 优化

Dots 996 章草稿引用查询检测到每次重复写入约 4.4 MB。只读 references 查询现复用出版资源构建逻辑，以受限内存中的原生字节及 ArchiveView 扫描，避免临时输入文件与 ZIP 压缩。仍检查资源摘要、大小、结构和引用；出版及结构编辑保留正式候选流程。新的无临时物化回归待 CI，性能改善幅度待同环境测量。

## 代码组织调整

SQLite 草稿代码按契约、持久化、原生资源操作、快照及应用调度拆分至 `src/epubkit/draft/`。保留原有导入接口、schema 1、事务与恢复逻辑；本次为结构重构，不涉及数据库迁移。重构后的回归验收以对应提交的 CI 为准。

Structural draft editing now reuses bounded in-memory publication snapshots for reference inspection and chapter split, merge and movement. The SQLite transaction still validates the resulting reference graph before committing. Large structural snapshots retain a temporary ZIP fallback; actual publication and preview still use the verified atomic output path.
