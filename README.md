# ChronoBoxV Community Edition（免费本地分析版）

**ChronoBoxV Community Edition** 是 ChronoBoxV 开源的**纯本地、零联网、严格只读**微信 4.x 数据库解密与聊天数据分析工具。

- **100% 本地处理**：所有数据库解密、浏览、检索、统计与导出均在您本机完成，不上传任何聊天数据或密钥。
- **严格只读打开**：所有已解密 SQLite 数据库均以 `mode=ro` 只读方式读取，绝不修改原始档案。
- **永久免费核心分析能力**：
  1. **本机检测与 SQLCipher 4.0 解密**：自动检测本机微信目录，纯 Python 实现 WeChat 4.x 数据库批量解密与 WAL 合并；
  2. **聊天记录与联系人只读浏览**：支持会话筛选、联系人备注/昵称映射、zstd 压缩消息解压与分页浏览；
  3. **跨会话全文搜索**：按关键词快速检索全库或单会话聊天记录；
  4. **本地统计与热力图分析**：总消息量、收发比例、活跃天数、7×24 时段活跃热力图、高频联系人 Top 15、词频统计；
  5. **朋友圈本地只读时间线**：解析本地 `sns.db` 历史动态；
  6. **5 种格式一键导出**：支持导出独立可读 **HTML**、**Excel (`.xlsx`)**、**JSON**、**CSV**、**TXT**。

> 需要桌面完整工作台、实时在线接收或更多进阶功能，可前往 [ChronoBoxV Releases](https://github.com/ChronoBoxV/releases) 或访问官网 https://chronoboxv.github.io/。

## 快速开始

需要 Python 3.11+：

```bash
pip install -e .
python main.py
```

启动后在浏览器打开 `http://127.0.0.1:10392`（接口文档位于 `http://127.0.0.1:10392/docs`）。

可通过环境变量 `CHRONOBOXV_DATA_DIR` 指定已解密账号目录（默认为 `./output/databases`）。

## 运行测试

```bash
pip install -e ".[dev]"
pytest -q
```

## 法律与合规声明

本项目采用 MIT 许可证发布，仅限用于分析与归档您本人合法持有的本地数据。请严格遵守当地法律法规。本项目为独立非官方工具，与微信、腾讯及其关联主体不存在隶属、授权或合作关系。
