# MAC Media Assets

医学科普舞台剧与动效公共媒体资产库（`opl.package.v2`，`identity.id=mac-media-assets`）。

## 核心边界与验证
- **单一包真源**：以根 `opl-package.json` 与 `catalog/assets.jsonl` 为主索引，不要求本地未推送资产与远端 Git `ls-tree` 强绑一致。
- **本地编辑自由**：本地微调素材或 `record.json` 记录为漂移提示，不阻断检索或包物化校验；远程下载与批量去重保留 SHA-256 完整性校验。
- **验证入口**：运行 `python3 -m unittest discover -s tests -q` 与 `python3 tools/verify_catalog.py --metadata-only`。
