# AP-Url 公共资料

此目录供客户端「设置 → 更新同步 → 从 GitHub 更新公共资料」下载，不包含用户个人档案。

维护方式：本地同步 Wiki、微调分类并保存，然后在项目根目录执行：

```powershell
python scripts/fetch_avatars.py
python scripts/publish_data.py
```

审阅后将本目录推送到 `33kurumi/AP-Url` 的 `main` 分支。请同时提交 `manifest.json` 及它指向的 ZIP；不要手改 ZIP 后只提交清单。客户端会检查大小、SHA-256 和包内文件清单。

头像和 Wiki 元数据来源：[蓝色星原 BWIKI 角色一览](https://wiki.biligame.com/ap/角色一览)。图片索引保留原始图标链接；分类为作者维护的默认值，用户自定义值优先生效。

完整说明见 [开发文档](../docs/DEVELOPMENT.md)；2026-11-29 的原始记录归档于 [docs/gpt](../docs/gpt/github-data-and-statistics-2026-11-29.md)。
