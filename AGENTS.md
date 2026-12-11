# CFT 开发约定

<!-- SYMBOL-MAP:BEGIN 由 scripts/symbol-map.py 生成，勿手改 -->
**符号地图（`docs/symbol-map.md`）：查「某常量/服务名/表/端口在哪、改了影响谁」先看它，别先 grep。**
- 单源：`config.py#DEFAULTS`（166 个设置默认值）· `ai_contract.py#TOOLS`（44 个工具）/`#EVENTS`（21 个事件）· `model_routing.py#MODEL_TYPE_TO_FOLDER`（分流落点）· `media_library.py` 建表段 + `#SCHEMA_VERSION`（库版本）· `app_state.py#STATE_FILES`（状态文件清单）· `browser_bridge.py` 的 GET/POST 分发链（没有路由表，路径是 if 链）
- 镜像 M1 界面主题名：？未验 ｜ `config.py#THEMES` ↔ `web/app.js#SETTING_FIELDS[theme]` ↔ `style.css + preferences.css 的 [data-theme=…]` ↔ `web/appearance.js#SETTING_FIELDS[theme]`
- 镜像 M2 扩展九个开关：？未验 ｜ `config.py#EXT_CONFIG_DEFAULTS` ↔ `chrome-extension/lib/config.js#CONFIG_DEFAULTS`
- 镜像 M3 资源库排序键：✓ ｜ `media_library.py#SORT_SQL 键` ↔ `smart_albums.py#SORT_KEYS` ↔ `web/index.html #libSort`
- 镜像 M6 AI 工具名（契约 ↔ 技能文档）：✓ ｜ `ai_contract.py#TOOLS 工具名` ↔ `skills/…/references/tools.md`
- 镜像 M8 数据文件清单（状态快照 ↔ 迁移白名单）：✓ ｜ `app_state.py#STATE_FILES` ↔ `data_storage.py#JSON_NAMES`
- 其余手工镜像 M4、M5、M7、M9、M10、M11、M12：逐组结论见 `docs/symbol-map.md` §1.1；漂移不报错，只会静默少一个键
- 端口 47531 / 47532 / 8188 与 APP_ID、`/api/…` 路径都是字符串契约，改一侧不会报错，扩散点在 §三 与 §二
- 命令：`python scripts/symbol-map.py --write`（改完源码跑）· `--verify`（契约测试跑这个）· `--check`（判行号漂移）；钩子需每台机器装一次 `git config core.hooksPath .githooks`
<!-- SYMBOL-MAP:END -->

修改界面、按钮、文案或语言前，先阅读 `docs/UI-LANGUAGE-SPEC.md`；本文件是长期入口，详细规则以该规范和用户最新要求为准。

- 沿用共享组件、图标和主题变量；不是所有按钮都胶囊化：工具栏／标签有明确例外。
- 新按钮必须一起设计语义 key、各语言文案、图标、键盘焦点、禁用与错误状态，不得只硬编码简体中文。
- 台湾繁体使用独立在地化用词，不做全局繁简转换；用户／模型原始数据不得翻译。
- 阅读 `docs/LOCALIZATION-PLAN.md` 的真实完成范围；未完成语言包不可宣称全量完成或作为完整版本发布。
- 视觉修改验证两主题、缩放、窄窗口及截图；行为测试不能替代视觉验收。
- 不覆盖用户配置、下载队列或正在运行的桌面程序；发布参照 `docs/RELEASING.md` 和用户指定目录格式。
- 规范中的目标与当前实现分别记录；发现旧页面不符合规则时视作待修复问题，不以旧 bug 为新组件模板。
- 本 fork 保留桌面 2.13.7、Chrome 2.8.6 / Firefox 1.9.3 版本轨与固定扩展 ID/key；上游版本号和三形态发布清单不得覆盖本地契约。
