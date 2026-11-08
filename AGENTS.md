# 项目提示词

<!-- SYMBOL-MAP:BEGIN 由 scripts/symbol-map.py 生成，勿手改 -->
**符号地图（`docs/symbol-map.md`）：查「某常量/服务名/表/端口在哪、改了影响谁」先看它，别先 grep。**
- 单源：`config.py#DEFAULTS`（143 个设置默认值）· `ai_contract.py#TOOLS`（33 个工具）/`#EVENTS`（21 个事件）· `model_routing.py#MODEL_TYPE_TO_FOLDER`（分流落点）· `media_library.py` 建表段 + `#SCHEMA_VERSION`（库版本）· `app_state.py#STATE_FILES`（状态文件清单）· `browser_bridge.py` 的 GET/POST 分发链（没有路由表，路径是 if 链）
- 镜像 M1 界面主题名：✓ ｜ `config.py#THEMES` ↔ `web/app.js#SETTING_FIELDS[theme]` ↔ `style.css + preferences.css 的 [data-theme=…]` ↔ `web/appearance.js#SETTING_FIELDS[theme]`
- 镜像 M2 扩展九个开关：✓ ｜ `config.py#EXT_CONFIG_DEFAULTS` ↔ `chrome-extension/lib/config.js#CONFIG_DEFAULTS`
- 镜像 M3 资源库排序键：✓ ｜ `media_library.py#SORT_SQL 键` ↔ `smart_albums.py#SORT_KEYS` ↔ `web/index.html #libSort`
- 镜像 M6 AI 工具名（契约 ↔ 技能文档）：✓ ｜ `ai_contract.py#TOOLS 工具名` ↔ `skills/…/references/tools.md`
- 镜像 M8 数据文件清单（状态快照 ↔ 迁移白名单）：✓ ｜ `app_state.py#STATE_FILES` ↔ `data_storage.py#JSON_NAMES`
- 其余手工镜像 M4、M5、M7、M9、M10、M11、M12：逐组结论见 `docs/symbol-map.md` §1.1；漂移不报错，只会静默少一个键
- 端口 47531 / 47532 / 8188 与 APP_ID、`/api/…` 路径都是字符串契约，改一侧不会报错，扩散点在 §三 与 §二
- 命令：`python scripts/symbol-map.py --write`（改完源码跑）· `--verify`（契约测试跑这个）· `--check`（判行号漂移）；钩子需每台机器装一次 `git config core.hooksPath .githooks`
<!-- SYMBOL-MAP:END -->
