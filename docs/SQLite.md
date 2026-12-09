# SQLite 专项设计

状态：已授权开发。首批 Linux 回归、迁移及性能通过；静态格式和类型问题已修正，增量精细编辑待完整 CI。通用功能见 [ROADMAP.md](ROADMAP.md)。

## 架构

单书单个 .epubkit SQLite 文件。标准库 sqlite3、STRICT 表、DELETE journal、短连接、BEGIN IMMEDIATE、外键、application_id 与 user_version。草稿数据库为唯一持久化事实来源；XHTML 为唯一正文表示，CSS 与素材原始字节保存在 resources BLOB 中。五表 book、metadata、chapters、resources、revisions 分别管理标识/布局/版本、基础元数据、稳定章节 ID 与顺序、资源和操作摘要。初期全局 revision 每次成功编辑递增；尚无逐版内容历史或撤销。

## 第一批实现

- draft.create：建立空白书稿，稳定标识，流式或固定布局。
- draft.query：概况、分页章节/资源及分段文本查询；返回 revision、资源哈希。
- draft.edit：原子批次，expected_revision；章节写入/替换/删除/排序、基础元数据更新、图片/CSS 写入/替换、封面声明。章节使用固定文件名、稳定 ID、现有输入转换及可选 viewport。未完成书稿可保存，引用完整性在出版时检查。
- draft.publish：读取一致性指定版本快照，临时材料化为现有 CreateRequest，沿用原构建、静态引用检查、严格 EPUBCheck 和原子发布。数据库不受出版成败影响。现有 CreateRequest 已扩展显式许可字体及额外 Dublin Core 字段；不引入第二个出版引擎。
- 每次事务自动保存并关闭连接。数据库大小 256 MiB，草稿资源总量 64 MiB，单资源 32 MiB，最多 1000 章节/3000 资源；创建仍受现有构建限额约束。未知 schema 拒绝，尚不支持迁移旧 schema。

## 后续开发与验收

- [ ] 已接入原生文本范围、节点、属性、外部/内联/嵌入 CSS 操作，以及单资源 content/nodes/styles/rules 查询；等待 CI。后续增加引用诊断，支持中间未完成引用。
- [ ] 已实现显式许可字体导入/替换、字体查询、额外 Dublin Core 字段、显式素材删除及现有引用扫描复用，待 CI。草稿可暂时存在断链，出版必须拒绝未解决引用；删除封面素材前须清除封面声明。扩展 refinements、字体转换/子集化、跨文档编辑仍待评估。
- [ ] 一致性备份、恢复、完整性诊断、schema 升级、预览审批与版本绑定。
- [ ] 验证关闭重开、回滚、版本冲突、真实 EPUBCheck 出版及固定版式。
- [ ] 验证大素材、长期修订与真实性能；按证据评估历史撤销、WAL 或索引。

现有 EPUB 继续使用原生 ZIP/XML/CSS 事务，禁止强制导入 SQLite。Agent 决定编辑内容、样式和资源；Python 提供显式操作、校验、持久化及出版。未经授权不上传书稿。

2026-12-09 核查：[Python sqlite3](https://docs.python.org/3.15/library/sqlite3.html)、[SQLite STRICT](https://www.sqlite.org/stricttables.html)、[SQLite PRAGMA](https://www.sqlite.org/pragma.html)、[SQLite foreign keys](https://www.sqlite.org/foreignkeys.html)。
