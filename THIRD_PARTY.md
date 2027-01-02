# 第三方组件和许可证

本项目自己的代码按 **GNU GPL v3 或更高版本**发布（见 [LICENSE](LICENSE)）。下面这些组件仍按各自的许可证，都和 GPL-3.0 兼容。
完整清单见 `frontend/package-lock.json` 和 `backend/requirements.txt`。

| 组件 | 用途 | 许可证 |
|---|---|---|
| LibreDWG（`@mlightcad/libredwg-web`、`@mlightcad/libredwg-converter`） | 读 DWG 图纸 | GPL-3.0 |
| `@mlightcad/cad-simple-viewer` 等、three.js | 显示 DXF / DWG | MIT |
| PyMuPDF（`pymupdf`） | 图纸翻译：在 PDF 原位置换字 | AGPL-3.0（可以和 GPL-3.0 一起用；系统改了再给别人通过网络使用时，要能拿到源码——本仓库是公开的） |
| pdf.js | 显示 PDF | Apache-2.0 |
| Vue、Element Plus、axios、FastAPI、SQLAlchemy 等 | 页面和后端框架 | MIT / BSD / Apache-2.0 |
| psycopg | 连接 PostgreSQL | LGPL-3.0 |
| lark-oapi（飞书官方开发包）及它用到的 requests、pycryptodome 等 | 飞书问答长连接 | MIT；Apache-2.0；BSD / 公有领域 |
| SheetJS、JSZip（`frontend/public/topology-app/lib/`） | 拓扑图读写 Excel / ZIP | Apache-2.0；MIT 或 GPL-3.0 |
| Droid Sans Fallback（`frontend/public/cad/fonts/`） | CAD 图里的中文 | Apache-2.0 |
| Liberation Sans（`frontend/public/cad/fonts/`、`backend/app/fonts/`） | CAD 图里的拉丁字母、PDF 图纸的译文 | SIL OFL 1.1（见同目录 LICENSE_LIBERATION） |

加新组件前先看它的许可证能不能和 GPL-3.0 一起用。AutoCAD 自带的 SHX 字体、Windows 的宋体等有版权，不能放进仓库。
