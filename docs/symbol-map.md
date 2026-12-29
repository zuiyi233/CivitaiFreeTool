# 符号地图（Symbol Map）

> 由 `python scripts/symbol-map.py --write` 生成，**勿手改**：手改会在下次 `--write` 时被整片覆盖。
> 用途：查「这个常量 / 服务名 / 表 / 端口在哪、改了会牵动谁」先查本表，不要一上来就全仓 grep。
> **本文件是唯一带行号的地方**，行号会随源码漂移；正文与 `AGENTS.md` 的摘要块都不依赖行号。

三条命令：

```
python scripts/symbol-map.py --write    # 重新生成（提交前钩子会自动跑）
python scripts/symbol-map.py --verify   # 只判语义：符号在不在、镜像同不同步（行号漂移只警告）
python scripts/symbol-map.py --check    # 严格比对：行号漂移、符号增删都会退出码 1
python scripts/symbol-map.py --audit    # 候选符号排名，给人工挑选进表
```

钩子不是自动装的：每台机器跑一次 `git config core.hooksPath .githooks`。

## 判据与生成方式

- **人工判据**：哪些符号算「改它要同步别处」（下方一～七节的条目清单、每组镜像的比对侧与已知缺口记录），
  写在 `scripts/symbol-map.py` 的 `ENTRIES` / `MIRRORS` 里。
- **自动生成**：行号与位置、关联文件（真实 import / 引用边 / 字面量出处）、§1.1 每组的 ✓/⚠ 结论、
  §2.1 环境变量、§三 端口扩散点、§6.1 表清单、§7.1 数据文件扩散点、§八 高引用导出索引。
- 不进表：普通工具函数、单文件内部变量、`reference/` 与 `.tools/` 的第三方与构建产物。

## 怎么让这张表不过时

1. **改了源码**（增删常量、改取值、挪代码）→ 跑 `--write`：行号、关联文件、镜像结论全部重算；提交时钩子会自动跑。
2. **表在骗人**（符号改名、镜像某侧取不到值）→ `--verify` 退 1 并点名是哪一条，`--audit` 同样会列出来。
3. **让表长出新判据** → 跑 `--audit` 看「表外候选 A/B」：A 是还没进表的枚举型清单，B 是跨语言扩散的字符串契约。
    judged 值得管就写进 `scripts/symbol-map.py`：加一行 `ENTRIES`（判据）或一组 `MIRRORS`（比对，选 sync/subset/pinned），再 `--write`。
4. **刻意要让两边不一样** → 该组改成 `expect="pinned"` 并把两侧取值记进 `expected`：结论仍显示 ⚠，
   但只有再动它才会红——已知差异是被看住的，不是被忽略的。

## 扫描范围

| 指标 | 数量 |
| --- | --- |
| Python 产品文件（定义域） | 124 |
| Python 引用方文件（含 tests/scripts/skills） | 373 |
| JS 文件（TypeScript AST） | 110 |
| CSS / HTML 文件 | 55 / 8 |
| 模块级符号总数 | 2956 |
| 表内条目（人工判据） | 43 |
| 手工镜像组 | 12（其中 ⚠ 1 组，断裂/漂移 0 组，未验 0 组） |
| 第八节自动索引行 | 70 |

## 一、单一事实源

「出处」由 Python ast 定位；「关联文件」是真实 import/引用边，不是全文出现次数。

| 变量名 | 出处文件 | 行号/位置 | 关联文件 | 用途说明 |
| --- | --- | --- | --- | --- |
| DEFAULTS | config.py | 37-248（`config#DEFAULTS`） | `automation_api.py:1995`(_schema)、`test_browser_bridge.py:585`(setUp)、`tests/test_browser_ext_state.py:314`(test_switches_live_in_user_config_not_a_new_file)、`tests/test_completed_location.py:18`(test_global_target_change_never_moves_finished_models)、`tests/test_direct_downloads.py:261`(make_api)、`tests/test_display_font.py:29`(test_old_override_is_removed_without_reading_file)、`tests/test_download_extras.py:11`(test_saved_concurrency_increase_starts_extra_workers)、`tests/test_download_paid_gate.py:36`(api)、`tests/test_download_queue_state.py:11`(manager)、`tests/test_download_routing.py:149`(make_app) …共 37 个文件 | 全部设置项的默认值唯一清单——没进这里的键在新配置里根本不存在（靠 _merge 原样保留用户写过的那一次才活着）。加键要同时补三处：normalize 里的取值范围、web/app.js#SETTING_FIELDS 的面板字段、browser_bridge#AUTOMATION_CONFIG_KEYS 的 AI 可写白名单，少一处就是半成品设置（archive_root 就是现例子） |
| EXT_CONFIG_DEFAULTS / EXT_CONFIG_ENUMS / EXT_CONFIG_INTS / EXT_CONFIG_BOOLS | config.py | 515-526（`config#EXT_CONFIG_DEFAULTS`） | `tests/test_browser_ext_state.py:83`(test_get_returns_the_ten_switches)、`tests/test_ext_state.py:29`(test_defaults_are_complete) | 浏览器扩展十个开关的权威默认值与校验域；sanitize_ext_config 与 normalize_ext_config 只认这里，桌面端是唯一真值源，扩展的 chrome.storage 只是缓存 |
| TOOLS | ai_contract.py | 848-848（`ai_contract#TOOLS`） | `ai_tools.py:815`(capabilities_payload)、`automation_api.py:2141`(_vision_query_args)、`cft_cli.py:657`(cmd_doctor)、`mcp_server.py:840`(handle_call_tool)、`tests/test_ai_contract.py:16`(test_public_counts_are_pinned) | 45 个 AI 工具的注册表（由 _build_tools 产出），MCP 服务、OpenAPI 投影、CLI 与技能文档都从这里取；少注册一处，四种传输里就有一种看不见这个能力 |
| EVENTS / EVENT_TYPES / DOMAIN_EVENT_TYPES | ai_contract.py | 885-950（`ai_contract#EVENTS`） | `ai_tools.py:778`(capabilities_payload)、`browser_bridge.py:1892`(_automation_sse)、`cft_cli.py:651`(cmd_doctor)、`openapi_projection.py:103`(_event_catalog)、`tests/test_ai_cli.py:158`(caps)、`tests/test_ai_contract.py:17`(test_public_counts_are_pinned)、`tests/test_ai_openapi.py:89`(test_event_catalog_is_advertised)、`webhook_dispatch.py:37` | 21 个 SSE 事件名的清单，automation_events 的发布闸和 webhook 事件筛选都按它判；新增事件不写进这里就永远发不出去 |
| TOOLSETS / PROFILES | ai_contract.py | 856-861（`ai_contract#PROFILES`） | `ai_tools.py:774`(capabilities_payload)、`automation_api.py:2032`(_tools)、`cft_cli.py:334`(cmd_tools)、`openapi_projection.py:110`(build_document)、`tests/test_ai_cli.py:155`(caps) | 工具分组与模型档位（text/vision/admin/all）的裁剪表；改它决定哪类 agent 能看到哪些工具——MCP 侧按 TOOLSETS 投（mcp_server 用 tools_for_toolsets），OpenAPI 与能力清单按 PROFILES 投，两条路不一样 |
| LIMITS / AGENT_TRANSPORT_LIMITS / WEBHOOK_LIMITS | ai_contract.py | 17-28（`ai_contract#LIMITS`） | `ai_tools.py:806`(capabilities_payload)、`automation_api.py:2042`(_tools)、`mcp_server.py:531`(_tool_timeout)、`openapi_projection.py:181`(build_document)、`tests/test_mcp_server.py:81`(do_GET)、`vision_api.py:30` | 请求体上限、批量条数、订阅连接数等护栏数值；browser_bridge 拿它们回 413/429，调大要一起看磁盘与内存，调小会把现成批次打挂 |
| ERROR_CODES | ai_contract.py | 1033-1053（`ai_contract#ERROR_CODES`） | `ai_tools.py:130`(_err)、`automation_api.py:2962`(dispatch)、`mcp_server.py:273`(check_app)、`tests/test_ai_contract.py:147`(test_error_normalization_is_stable) | 统一错误码表（{ok:false,msg,hint} 的 code 取值）。外部几乎都经 normalize_error 间接读，技能文档生成器用 getattr 取全表，所以改 code 名不会有静态引用报错，只会让 agent 的重试判断和文档错位 |
| MODEL_TYPE_TO_FOLDER / COMFYUI_TYPE_DIRS | model_routing.py | 66-94（`model_routing#MODEL_TYPE_TO_FOLDER`） | `tests/test_model_manager_type_tables.py:78`(test_comfyui_table_is_a_copy_of_the_routing_table)、`tests/test_model_routing.py:68`(test_all_23_authoritative_types_have_a_decision) | ComfyUI 类型 → 落点目录的唯一分流表（COMFYUI_TYPE_DIRS 由它 dict() 派生）；改这里等于改用户的目录形状，存量已下载的文件不会跟着搬 |
| CIVITAI_MODEL_TYPES / NON_MODEL_TYPES / FILE_TYPE_TO_FOLDER | model_routing.py | 109-113（`model_routing#CIVITAI_MODEL_TYPES`） | `tests/test_model_manager_type_tables.py:27`、`tests/test_model_routing.py:65`(test_all_23_authoritative_types_have_a_decision) | C 站类型与文件类型的归类清单，决定「算不算模型本体」；改它会连带影响 model_manager 的 KNOWN_TYPES 与扩展的类型筛选 |
| AUTOMATION_CONFIG_KEYS | browser_bridge.py | 296-318（`browser_bridge#AUTOMATION_CONFIG_KEYS`） | `tests/test_reference_library.py:299`(test_whitelist_includes_reference_dir)、`tests/test_webhook.py:228`(test_config_keys_are_writable_and_defaulted) | AI/自动化能改的配置键白名单；不在名单里的键写入会被拒，加白名单等于放开一只写用户配置的手，要和 config#DEFAULTS 对齐（见 §1.1 M11） |

### 1.1 手工镜像清单（每组都给一致性结论）

漂移不报错、只会静默少一个键的那类。结论由脚本比对得出，不是手写判词。
`sync`＝各侧必须相等（不等就 --verify 失败）；`subset`＝第一侧必须是第二侧的子集；`pinned`＝本来就允许不等，但每侧取值被钉住，动了就必须显式改判据。

| 变量名 | 出处文件 | 行号/位置 | 关联文件 | 用途说明 |
| --- | --- | --- | --- | --- |
| config.py#THEMES | config.py | 见 §一 对应条目 | `web/app.js#SETTING_FIELDS[theme]`、`style.css + preferences.css 的 [data-theme=…]`、`web/appearance.js#SETTING_FIELDS[theme]` | ✓ 界面主题名（sync）：各侧取值完全相同（共 16 个） ｜ 比对规模 config.py=16 ｜ web/app.js=16 ｜ style.css=16 ｜ 14 个主题名一处增删就要三处跟改；CSS 缺规则块=切过去白底无样式，JS 下拉缺项=用户点不到。 |
| config.py#EXT_CONFIG_DEFAULTS | config.py | 见 §一 对应条目 | `chrome-extension/lib/config.js#CONFIG_DEFAULTS` | ✓ 扩展十个开关（sync）：各侧取值完全相同（共 10 个） ｜ 比对规模 config.py=10 ｜ chrome-extension/lib/config.js=10 ｜ 扩展 UI 自己声明一份默认值；未知键会被 _knownKeys 丢掉，所以加了 Python 侧忘了 JS 侧时，开关会静默失效。 |
| media_library.py#SORT_SQL 键 | media_library.py | 见 §一 对应条目 | `smart_albums.py#SORT_KEYS`、`web/index.html #libSort` | ✓ 资源库排序键（sync）：各侧取值完全相同（共 5 个） ｜ 比对规模 media_library.py=5 ｜ smart_albums.py=5 ｜ web/index.html=5 ｜ 排序键直接拼进 ORDER BY，白名单是唯一防注入的闸；SQL 侧有而 UI 没有只是少个选项，UI 有而 SQL 没有会 500。 |
| media_library.py#GROUP_KEYS | media_library.py | 见 §一 对应条目 | `smart_albums.py#GROUP_KEYS`、`web/index.html #libGroup` | ✓ 资源库分组键（sync）：各侧取值完全相同（共 4 个） ｜ 比对规模 media_library.py=4 ｜ smart_albums.py=4 ｜ web/index.html=4 ｜ 同上，分组键两处 Python 各写一遍，不共享。 |
| web/app.js#SETTING_FIELDS 全部 key | web/app.js | 见 §一 对应条目 | `config.py#DEFAULTS 键` | ✓ 设置面板字段键 ⊆ 配置默认值键（subset）：web/app.js#SETTING_FIELDS 全部 key ⊆ config.py#DEFAULTS 键 ｜ 比对规模 web/app.js=109 ｜ config.py=190 ｜ 面板字段是给 DEFAULTS 里的键做 UI；多出来的 key 没有默认值，只靠 _merge 原样保留用户写过的那一次才存在。历史上 archive_root 就是这么一个幽灵键（UI 有字段、AI 能写、DEFAULTS 没有），本轮已补进 DEFAULTS 并加裁剪。 |
| ai_contract.py#TOOLS 工具名 | ai_contract.py | 见 §一 对应条目 | `skills/…/references/tools.md` | ✓ AI 工具名（契约 ↔ 技能文档）（sync）：各侧取值完全相同（共 45 个） ｜ 比对规模 ai_contract.py=45 ｜ skills/…/references/tools.md=45 ｜ 技能文档是外部 agent 读的第二份清单；文档多写一个名字，agent 调用只会拿到未知工具错。 |
| chrome-extension/tabs-common.js | chrome-extension/tabs-common.js | 逐字节比对 | `firefox-extension/tabs-common.js`、`firefox-extension/lib/enrich.js`、`firefox-extension/lib/model-status.js`、`firefox-extension/lib/page-deps.js`、`firefox-extension/lib/tab-index.js`、`firefox-extension/lib/tabrows.js` | ✓ Chrome 与 Firefox 扩展同名文件：6 对文件逐字节相同（无构建步骤生成，纯手工克隆） ｜ 比对规模 6 对 ｜ 6 个文件两边各存一份纯手工克隆，没有构建步骤生成。 |
| app_state.py#STATE_FILES | app_state.py | 见 §一 对应条目 | `data_storage.py#JSON_NAMES` | ✓ 数据文件清单（状态快照 ↔ 迁移白名单）（sync）：各侧取值完全相同（共 31 个） ｜ 比对规模 app_state.py=31 ｜ data_storage.py=31 ｜ STATE_FILES 是备份/恢复清单，JSON_NAMES 是「换数据目录」时的迁移白名单。两边必须是同一批文件，否则备份得到的东西迁移不带、或迁移搬走了没人备份。历史上这里真丢过数据：JSON_NAMES 少 4 个（analyzed_workflows / model_archive / smart_albums / update_journal），换目录后这 4 份留在旧目录被当成空数据；另有一个已经没人写的 browser_queue.json（v2.1.1 删了队列模式）——本轮已对齐，本组从此按相等判。 |
| ai_contract.py#MIN_APP_VERSION | ai_contract.py | 见 §一 对应条目 | `chrome-extension/tabs-common.js#MIN_CFT_BRIDGE_VERSION` | ⚠ 两套最低版本门槛（刻意不同）（pinned）：各侧仍等于记录的取值（本就不同，非同步关系）；第二侧独有 `2.6.25`；第一侧独有 `2.7.0` ｜ 比对规模 ai_contract.py=1 ｜ chrome-extension/tabs-common.js=1 ｜ 两份门槛，语义不同、名字现在也不同：Python 那份是 MCP/AI 自动化接口的门槛，JS 那份是扩展依赖的归档桥与 /api/library/check 的门槛。历史上两边都叫 MIN_APP_VERSION，改一个会让人以为只有一个（本轮已把 JS 侧改名）。这两个数字各自独立演进，动任何一个都要确认另一份是不是也该动——所以这里按「钉住取值」判，改动必须显式改判据。 |
| web/index.html 的 data-page | web/index.html | 见 §一 对应条目 | `web/app.js#SETTING_FIELDS[default_page]` | ✓ 页面 id（data-page ↔ 启动默认页下拉）（sync）：各侧取值完全相同（共 11 个） ｜ 比对规模 web/index.html=11 ｜ web/app.js=11 ｜ 启动默认页下拉必须能选到所有导航页；少一个就是那个页面没法设为启动页（app.js 只做 querySelector('.nav-tab[data-page=…]')，值合法就直接生效，没有第二份白名单）。历史上少了 updates 一项，本轮已补齐。 |
| browser_bridge.py#AUTOMATION_CONFIG_KEYS | browser_bridge.py | 见 §一 对应条目 | `config.py#DEFAULTS 键` | ✓ AI 可写配置键 ⊆ 配置默认值键（subset）：browser_bridge.py#AUTOMATION_CONFIG_KEYS ⊆ config.py#DEFAULTS 键 ｜ 比对规模 browser_bridge.py=48 ｜ config.py=190 ｜ AUTOMATION_CONFIG_KEYS 是 AI 能写的白名单；白名单里的键必须先在 DEFAULTS 有默认值，否则就是个只在自动化路径下存在、连长度都不校验的幽灵配置（archive_root 的老例子，本轮已补）。 |
| model_routing.py#MODEL_TYPE_TO_FOLDER 键 | model_routing.py | 见 §一 对应条目 | `model_routing.py#COMFYUI_TYPE_DIRS 键` | ✓ ComfyUI 类型→目录表（sync）：各侧取值完全相同（共 22 个） ｜ 比对规模 model_routing.py=22 ｜ model_routing.py=22 ｜ 派生自同一处（COMFYUI_TYPE_DIRS = dict(MODEL_TYPE_TO_FOLDER)），不是手工镜像；列出是为了说明「分流表只有这一份」，改落点形状只动这里。 |

#### 逐组结论

- **M1 界面主题名** — ✓ ｜ 期望 `sync` ｜ 比对：各侧取值完全相同（共 16 个）
  - 比对侧（取不到值的自动跳过，不参与结论）：`config.py#THEMES` ↔ `web/app.js#SETTING_FIELDS[theme]` ↔ `style.css + preferences.css 的 [data-theme=…]` ↔ `web/appearance.js#SETTING_FIELDS[theme]`
- **M2 扩展十个开关** — ✓ ｜ 期望 `sync` ｜ 比对：各侧取值完全相同（共 10 个）
  - 比对侧（取不到值的自动跳过，不参与结论）：`config.py#EXT_CONFIG_DEFAULTS` ↔ `chrome-extension/lib/config.js#CONFIG_DEFAULTS`
- **M3 资源库排序键** — ✓ ｜ 期望 `sync` ｜ 比对：各侧取值完全相同（共 5 个）
  - 比对侧（取不到值的自动跳过，不参与结论）：`media_library.py#SORT_SQL 键` ↔ `smart_albums.py#SORT_KEYS` ↔ `web/index.html #libSort`
- **M4 资源库分组键** — ✓ ｜ 期望 `sync` ｜ 比对：各侧取值完全相同（共 4 个）
  - 比对侧（取不到值的自动跳过，不参与结论）：`media_library.py#GROUP_KEYS` ↔ `smart_albums.py#GROUP_KEYS` ↔ `web/index.html #libGroup`
- **M5 设置面板字段键 ⊆ 配置默认值键** — ✓ ｜ 期望 `subset` ｜ 比对：web/app.js#SETTING_FIELDS 全部 key ⊆ config.py#DEFAULTS 键
  - 比对侧（取不到值的自动跳过，不参与结论）：`web/app.js#SETTING_FIELDS 全部 key` ↔ `config.py#DEFAULTS 键`
- **M6 AI 工具名（契约 ↔ 技能文档）** — ✓ ｜ 期望 `sync` ｜ 比对：各侧取值完全相同（共 45 个）
  - 比对侧（取不到值的自动跳过，不参与结论）：`ai_contract.py#TOOLS 工具名` ↔ `skills/…/references/tools.md`
- **M7 Chrome 与 Firefox 扩展同名文件** — ✓ ｜ 期望 `sync` ｜ 比对：6 对文件逐字节相同（无构建步骤生成，纯手工克隆）
  - 比对侧（取不到值的自动跳过，不参与结论）：`chrome-extension/tabs-common.js` ↔ `firefox-extension/tabs-common.js` ↔ `chrome-extension/lib/enrich.js` ↔ `firefox-extension/lib/enrich.js` ↔ `chrome-extension/lib/model-status.js` ↔ `firefox-extension/lib/model-status.js` ↔ `chrome-extension/lib/page-deps.js` ↔ `firefox-extension/lib/page-deps.js` ↔ `chrome-extension/lib/tab-index.js` ↔ `firefox-extension/lib/tab-index.js` ↔ `chrome-extension/lib/tabrows.js` ↔ `firefox-extension/lib/tabrows.js`
- **M8 数据文件清单（状态快照 ↔ 迁移白名单）** — ✓ ｜ 期望 `sync` ｜ 比对：各侧取值完全相同（共 31 个）
  - 比对侧（取不到值的自动跳过，不参与结论）：`app_state.py#STATE_FILES` ↔ `data_storage.py#JSON_NAMES`
- **M9 两套最低版本门槛（刻意不同）** — ⚠ ｜ 期望 `pinned` ｜ 比对：各侧仍等于记录的取值（本就不同，非同步关系）；第二侧独有 `2.6.25`；第一侧独有 `2.7.0`
  - 比对侧（取不到值的自动跳过，不参与结论）：`ai_contract.py#MIN_APP_VERSION` ↔ `chrome-extension/tabs-common.js#MIN_CFT_BRIDGE_VERSION`
- **M10 页面 id（data-page ↔ 启动默认页下拉）** — ✓ ｜ 期望 `sync` ｜ 比对：各侧取值完全相同（共 11 个）
  - 比对侧（取不到值的自动跳过，不参与结论）：`web/index.html 的 data-page` ↔ `web/app.js#SETTING_FIELDS[default_page]`
- **M11 AI 可写配置键 ⊆ 配置默认值键** — ✓ ｜ 期望 `subset` ｜ 比对：browser_bridge.py#AUTOMATION_CONFIG_KEYS ⊆ config.py#DEFAULTS 键
  - 比对侧（取不到值的自动跳过，不参与结论）：`browser_bridge.py#AUTOMATION_CONFIG_KEYS` ↔ `config.py#DEFAULTS 键`
- **M12 ComfyUI 类型→目录表** — ✓ ｜ 期望 `sync` ｜ 比对：各侧取值完全相同（共 22 个）
  - 比对侧（取不到值的自动跳过，不参与结论）：`model_routing.py#MODEL_TYPE_TO_FOLDER 键` ↔ `model_routing.py#COMFYUI_TYPE_DIRS 键`

## 二、跨模块服务名与字符串契约

路由前缀、服务名、事件分组、环境变量；这些是纯字符串，改一侧不会报错。

| 变量名 | 出处文件 | 行号/位置 | 关联文件 | 用途说明 |
| --- | --- | --- | --- | --- |
| MCP_SERVER_NAME | ai_contract.py | 12-12（`ai_contract#MCP_SERVER_NAME`） | `ai_contract.py:12`、`ai_tools.py:762`(capabilities_payload)、`mcp_server.py:204`(request)、`scripts/mcp_setup.py:102`(main)、`scripts/release_preflight.py:71`、`tests/test_extension_sidebar_manifest.py:34`(test_firefox_sidebar_action_contract)、`tests/test_mcp_http.py:215`(_http_client_roundtrip)、`tests/test_mcp_server.py:212`(_exercises)、`tests/test_mcp_setup.py:36`(test_merge_preserves_other_servers_and_backs_up) | MCP 服务对外的名字：initialize 响应、打给桌面端的 User-Agent、CLI 版本行都用它。同一字符串还在 scripts/mcp_setup.py 的 --name 默认值和技能包客户端 JSON 片段里各手写一遍——改名不会报错，但新生成的客户端配置会指着不存在的服务名，老配置也全废 |
| API_VERSION | ai_contract.py | 10-10（`ai_contract#API_VERSION`） | `ai_tools.py:760`(capabilities_payload)、`cft_cli.py:768`(main)、`mcp_server.py:315`(check_app)、`openapi_projection.py:132`(build_document)、`tests/test_ai_cli.py:153`(caps)、`tests/test_mcp_http.py:60`(do_GET)、`tests/test_mcp_server.py:78`(do_GET) | 自动化接口的版本声明，mcp_server 用它做 _version_lt 比较；升版本号是契约破坏性改动的正式信号 |
| OPENAPI_VERSION | openapi_projection.py | 14-14（`openapi_projection#OPENAPI_VERSION`） | — | 投影出的 openapi.json 里 openapi 字段取值，是 OpenAPI 规范版本而非本项目版本，别和 API_VERSION 混 |
| 路由前缀 /api/automation | automation_api.py | 2564（锚点 `if not path.startswith("/api/automation")`）；同文件还有按 path 分支的子路由链 | `ai_tools.py:787`(capabilities_payload)、`automation_api.py:381`(_manifest)、`automation_events.py:2`、`browser_bridge.py:336`(automation_state)、`cft_cli.py:324`(cmd_capabilities)、`chrome-extension/popup.js:1951`(automationTool)、`firefox-extension/popup.js:1760`(automationTool)、`mcp_server.py:247`(call_tool)、`openapi_projection.py:36`(_tool_path)、`scripts/ai_flow_audit.py:76`(discovery) …共 28 个文件 | 自动化 HTTP 面的唯一前缀；路径字符串只存在于 if 链里，没有路由表，改名要连 JS、CLI、脚本、文档一起搜 |
| 路由 /api/rpc | browser_bridge.py | 3169（锚点 `if path == "/api/rpc"`）（POST 链） | `automation_api.py:379`(_manifest)、`browser_bridge.py:402`(rpc_methods)、`chrome-extension/background.js:920`(handleQueueHudQuery)、`chrome-extension/popup.js:2187`(rpc)、`firefox-extension/background.js:439`(bridgeRpc)、`firefox-extension/popup.js:1939`(rpc)、`main_web.py:514`(_browser_mode)、`scripts/smoke_automation.py:179`(main)、`test_browser_bridge.py:1839`(test_rpc_methods_discoverable)、`tests/test_automation_api.py:847`(test_batch_rejects_foreign_path_and_nesting) …共 13 个文件 | 浏览器模式下 pywebview api 的反射通道，方法名靠 dir(api) 枚举而非清单；前端所有调用都走它，重命名 WebApi 方法等于改路由 |
| 路由 /api/health | browser_bridge.py | 1653（锚点 `if path == "/api/health"`）（GET 链） | `automation_api.py:1063`(_plan)、`browser_bridge.py:262`(set_ui_state)、`cft_cli.py:314`(cmd_health)、`chrome-extension/background.js:1860`(handleGetArchiveConfig)、`chrome-extension/popup.js:860`(health)、`firefox-extension/popup.js:749`(health)、`mcp_server.py:267`(check_app)、`scripts/ai_flow_audit.py:75`(discovery)、`scripts/smoke_agent_transports.py:206`(main)、`scripts/smoke_automation.py:47`(main) …共 18 个文件 | 桌面端存活与身份判据（返回 app 名、版本、pid）；扩展、watchdog、CLI、验收脚本都靠它，响应形状改了会影响别人的「在不在跑」判断 |
| APP_ID 字面量 CivitaiFreeTool | 多文件 | 无单源：browser_bridge.py / ai_tools.py / automation_api.py / data_storage.py 各写一遍 | `ai_contract.py:958`、`ai_tools.py:248`(_comfy_http)、`app_updates.py:11`(_primary)、`automation_api.py:378`(_manifest)、`browser_bridge.py:1654`(do_GET)、`cft_cli.py:111`(_timeout_error)、`chrome-extension/background.js:516`(applyBadge)、`chrome-extension/content/queue-hud.js:106`(ensureDom)、`chrome-extension/popup.js:848`(showConnection)、`chrome-extension/tabs-common.js:35` …共 57 个文件 | 桌面端身份标识，扩展和 watchdog 用它拒绝跟别的进程说话；没有常量只有字面量，拼错的一侧会静默「不认识」而不是报错（见 §1.1 说明） |
| 扩展↔桌面 消息 type 字符串 | chrome-extension/background.js | 2461（锚点 `onMessage.addListener`）；firefox-extension/background.js 是另一份手写实现 | `chrome-extension/background.js`、`firefox-extension/background.js`、`chrome-extension/tabs-common.js` | 扩展内部消息名（archive / archiveBatch / syncExtState / modelStatusPush 等）没有注册表，Python 侧不匹配 type 只按 HTTP 路径分派；加一种消息要在两个浏览器的 background.js 各写一遍，漏一边只在那个浏览器上静默失效 |
| 事件 group 取值（stream/task/file_choice/scan/ui/config/app/api） | ai_contract.py | 72-72（`ai_contract#WEBHOOK_DEFAULT_EVENT_GROUPS`） | `ai_tools.py:754`(capabilities_payload)、`openapi_projection.py:195`(build_document)、`tests/test_ai_contract.py:32`(test_transport_constants_are_well_formed)、`tests/test_ai_openapi.py:53`(test_transport_discovery_is_contract_derived)、`tests/test_webhook.py:143`(test_default_filter_excludes_api)、`webhook_dispatch.py:38` | 事件分组名，webhook 默认订阅按组筛；publish_event 传错组名不会报错，只会让订阅方一条都收不到 |
| 模型状态取值（downloaded/update_available/downloading/other_version/not_downloaded/unknown） | chrome-extension/lib/model-status.js | 25（锚点 `const STATES = {`）；桌面侧在 webui 的 local_view 里直接写字符串 | `chrome-extension/background.js:998`(handleExtDiagnostics)、`chrome-extension/content/list-status.js:34`、`chrome-extension/content/model-page.js:986`(renderVersionMatrix)、`chrome-extension/lib/model-status.js:29`、`chrome-extension/lib/model-status.test.cjs:123`、`chrome-extension/popup.js:613`(rowMetaText)、`firefox-extension/lib/model-status.js:29`、`firefox-extension/lib/model-status.test.cjs:123`、`firefox-extension/popup.js:484`(rowMetaText)、`tests/test_model_status.py:119`(test_other_local_version_is_reported_honestly) …共 13 个文件 | 扩展与桌面端之间的一族状态字符串，没有单源：扩展在 STATES/INFO 两张表里各写一遍（两个浏览器还是克隆），桌面端在 model_status 里就地写字面量。少对一面只会显示成「未知」，不会报错——加状态要同时改桌面写入、两份 model-status.js 与 popup 的 includes 列表 |
| 站点域名（civitai.com / civitai.red） | civitai_api.py | 582（锚点 `("civitai.com", "civitai.red")`）；默认展示域名是 config#DEFAULTS 的 site_domain | `ai_contract.py:489`(_build_tools)、`ai_tools.py:1298`(execute_tool)、`browser_bridge.py:2752`(_handle_ext_tabs_close)、`chrome-extension/background.js:1161`(handlePageDependenciesBatch)、`chrome-extension/content/image-badge.js:67`(getImageIdFromHref)、`chrome-extension/content/list-status.test.cjs:7`、`chrome-extension/content/model-page.js:92`、`chrome-extension/lib/civitai-api.js:130`(civitaiBaseUrl)、`chrome-extension/lib/enrich.js:646`(failUnit)、`chrome-extension/lib/enrich.test.cjs:221` …共 69 个文件 | C 站域名在两处各有分工：site_domain 是给用户看的默认值，这里的元组是下载 URL 的放行白名单；扩展的 content script 与 manifest.json 的 host 权限又各写一遍。加一个镜像域名要动这四类地方，漏白名单的后果是下载被判成非法地址而不是报错 |

### 2.1 环境变量（自动：只扫 `os.environ` / `getenv` 调用点）

| 变量名 | 出处文件 | 行号/位置 | 关联文件 | 用途说明 |
| --- | --- | --- | --- | --- |
| APPDATA | 多文件 | 首处 scripts/mcp_setup.py:29 | `scripts/mcp_setup.py:29` | 读取点 1 处；不设置就用代码里的默认值 |
| CFT_BRIDGE | 多文件 | 首处 cft_cli.py:689 | `cft_cli.py:689`、`scripts/smoke_agent_transports.py:193`、`scripts/verify_webhook_delivery.py:128` | 读取点 3 处；不设置就用代码里的默认值 |
| CFT_BRIDGE_PORT | 多文件 | 首处 ai_tools.py:204 | `ai_tools.py:204` | 读取点 1 处；不设置就用代码里的默认值 |
| CFT_BRIDGE_URL | 多文件 | 首处 mcp_server.py:1184 | `mcp_server.py:1184` | 读取点 1 处；不设置就用代码里的默认值 |
| CFT_GALLERY_CONFIG | 多文件 | 首处 gallery_agent.py:533 | `gallery_agent.py:533` | 读取点 1 处；不设置就用代码里的默认值 |
| CFT_MCP_LOG_LEVEL | 多文件 | 首处 mcp_server.py:47 | `mcp_server.py:47` | 读取点 1 处；不设置就用代码里的默认值 |
| CFT_MCP_TOKEN | 多文件 | 首处 mcp_server.py:964 | `mcp_server.py:964` | 读取点 1 处；不设置就用代码里的默认值 |
| CFT_NO_BROWSER_OPEN | 多文件 | 首处 main_web.py:473 | `main_web.py:473`、`main_web.py:544` | 读取点 2 处；不设置就用代码里的默认值 |
| CFT_NO_MCP_HTTP | 多文件 | 首处 mcp_autostart.py:30 | `mcp_autostart.py:30` | 读取点 1 处；不设置就用代码里的默认值 |
| CFT_PAGE_CLOSE_CONFIRM | 多文件 | 首处 main_web.py:489 | `main_web.py:489` | 读取点 1 处；不设置就用代码里的默认值 |
| CFT_PAGE_CLOSE_GRACE | 多文件 | 首处 main_web.py:487 | `main_web.py:487` | 读取点 1 处；不设置就用代码里的默认值 |
| CFT_PAGE_CLOSE_SILENCE | 多文件 | 首处 main_web.py:488 | `main_web.py:488` | 读取点 1 处；不设置就用代码里的默认值 |
| CFT_SKIP_RELEASE_BUILD_IN_TESTS | 多文件 | 首处 tests/test_build_release_assets.py:167 | `tests/test_build_release_assets.py:167` | 读取点 1 处；不设置就用代码里的默认值 |
| CFT_SSH_BIN | 多文件 | 首处 gallery_remote.py:211 | `gallery_remote.py:211` | 读取点 1 处；不设置就用代码里的默认值 |
| CFT_TESTRUN_DISABLE_WORKER | 多文件 | 首处 tests/test_plugin_testrun.py:1077 | `tests/test_plugin_testrun.py:1077`、`tests/test_plugin_testrun.py:1485` | 读取点 2 处；不设置就用代码里的默认值 |
| CFT_WD_APP_CMD | 多文件 | 首处 watchdog_ext.py:379 | `watchdog_ext.py:379` | 读取点 1 处；不设置就用代码里的默认值 |
| CFT_WD_DIR | 多文件 | 首处 watchdog_ext.py:57 | `watchdog_ext.py:57` | 读取点 1 处；不设置就用代码里的默认值 |
| CFT_WD_GRACE | 多文件 | 首处 watchdog_ext.py:589 | `watchdog_ext.py:589` | 读取点 1 处；不设置就用代码里的默认值 |
| CFT_WD_NO_MSGBOX | 多文件 | 首处 watchdog_ext.py:357 | `watchdog_ext.py:357` | 读取点 1 处；不设置就用代码里的默认值 |
| CFT_WV_DISABLE_GPU | 多文件 | 首处 main_web.py:697 | `main_web.py:697`、`main_web.py:699` | 读取点 2 处；不设置就用代码里的默认值 |
| CIVITAI_TEST_REAL_LIBRARY | 多文件 | 首处 tests/test_gallery_display_tier.py:442 | `tests/test_gallery_display_tier.py:442`、`tests/test_gallery_display_tier.py:459` | 读取点 2 处；不设置就用代码里的默认值 |
| CIVITAI_TEST_REAL_VIDEO_DIR | 多文件 | 首处 tests/test_video_thumb.py:22 | `tests/test_video_thumb.py:22`、`tests/test_video_thumb.py:308` | 读取点 2 处；不设置就用代码里的默认值 |
| GITHUB_TOKEN | 多文件 | 首处 scripts/release_verified.py:33 | `scripts/release_verified.py:33` | 读取点 1 处；不设置就用代码里的默认值 |
| LOCALAPPDATA | 多文件 | 首处 data_storage.py:26 | `data_storage.py:26`、`main_web.py:16`、`main_web.py:102`、`main_web.py:326`、`mcp_paths.py:16`、`posix_compat.py:107`、`scripts/mcp_setup.py:24`、`scripts/mcp_setup.py:25`、`watchdog_ext.py:60` | 读取点 9 处；不设置就用代码里的默认值 |
| USERPROFILE | 多文件 | 首处 scripts/mcp_setup.py:28 | `scripts/mcp_setup.py:28` | 读取点 1 处；不设置就用代码里的默认值 |
| WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS | 多文件 | 首处 main_web.py:701 | `main_web.py:701`、`main_web.py:710`、`main_web.py:712` | 读取点 3 处；不设置就用代码里的默认值 |
| WINDIR | 多文件 | 首处 model_share.py:65 | `model_share.py:65`、`model_share.py:125`、`scripts/build_native.py:12` | 读取点 3 处；不设置就用代码里的默认值 |
| XDG_DATA_HOME | 多文件 | 首处 trash_restore.py:46 | `trash_restore.py:46` | 读取点 1 处；不设置就用代码里的默认值 |

## 三、端口 / 外部服务

常量位置由 AST 定位，硬编码扩散点由字符串字面量扫描得到（下方 fan-out）。

| 变量名 | 出处文件 | 行号/位置 | 关联文件 | 用途说明 |
| --- | --- | --- | --- | --- |
| DEFAULT_PORT | browser_bridge.py | 53-53（`browser_bridge#DEFAULT_PORT`） | `main_web.py:469`(_activate_browser_ui)、`webui.py:2368`(open_in_browser) | 桌面端 HTTP 桥端口 47531；扩展与脚本读不到 Python 常量所以各自硬写（见 §三 的 fan-out 列表），换端口要按那张表逐处改 |
| DEFAULT_MCP_HTTP_PORT | ai_contract.py | 15-15（`ai_contract#DEFAULT_MCP_HTTP_PORT`） | `ai_tools.py:766`(capabilities_payload)、`mcp_autostart.py:25`(build_args)、`mcp_server.py:1179`(_build_parser)、`openapi_projection.py:187`(build_document) | MCP HTTP 侧车端口 47532（Bearer 鉴权）；冻结版随桌面端自启，冒烟脚本起的侧车会占住这个端口把正式版的自启弄坏，验收时要专门判活 |
| DEFAULT_BRIDGE | ai_contract.py | 14-14（`ai_contract#DEFAULT_BRIDGE`） | `ai_tools.py:770`(capabilities_payload)、`cft_cli.py:27`、`mcp_server.py:191`(__init__)、`openapi_projection.py:32`(server_url)、`scripts/smoke_mcp.py:80`(main)、`tests/test_ai_openapi.py:79`(test_servers_only_trust_loopback_host) | CLI/MCP 找桌面端的默认地址，可被 CFT_BRIDGE 环境变量覆盖；跨机器用要看 LAN 访问契约 |
| comfyui_url（8188） | config.py | 37-248（`config#DEFAULTS`） | `ai_tools.py:234`(_comfy_base)、`comfy_install.py:162`(execute)、`comfy_runtime.py:418`(runtime_status)、`comfy_service.py:46`(_url)、`config.py:480`(normalize_ui_preferences)、`scripts/cft_health_cli.py:56`(main)、`tests/plugin_harness/server.py:249`(do_POST)、`tests/test_comfy_history.py:144`(test_fetch_builds_url_and_parses_json)、`tests/test_comfy_runtime.py:115`(test_object_info_is_authoritative_when_available)、`tests/test_comfy_runtime_api.py:17`(status_fixture) …共 20 个文件 | ComfyUI 运行前体检地址；8188 在 config.py 出现两次、comfy_runtime.py 又写一次，多实例并跑时要按这三处一起改 |

### 3.1 端口 / 地址的字面量扩散点（自动，含脚本与扩展）

| 变量名 | 出处文件 | 行号/位置 | 关联文件 | 用途说明 |
| --- | --- | --- | --- | --- |
| 47531 | 见上方常量 | 全仓字面量 | `ai_contract.py:14`、`ai_tools.py:197`(_bridge_port)、`chrome-extension/background.js:1656`(interceptBrowserDownload)、`chrome-extension/popup.js:849`(showConnection)、`firefox-extension/background.js:9`、`firefox-extension/popup.js:738`(showConnection)、`main_web.py:206`(_activate_existing_instance)、`mcp_server.py:143`(_app_not_running)、`scripts/ai_flow_audit.py:3`、`scripts/ai_ui_audit.py:3`、`scripts/build_release_assets.py:50`、`scripts/dev_extension.py:29`、`scripts/mcp_setup.py:22`、`scripts/smoke_agent_transports.py:193`(main) …共 28 个文件 | 桌面端 HTTP 桥：JS 与脚本读不到 Python 常量所以各自硬写，换端口按这列表逐处改（共 28 个文件） |
| 47532 | 见上方常量 | 全仓字面量 | `mcp_server.py:1058`(_watch_bridge)、`scripts/build_release_assets.py:51`、`scripts/mcp_setup.py:23`、`tests/test_ai_tools.py:45`(test_capabilities_reports_extension_and_mcp_http)、`tests/test_build_release_assets.py:227`(test_usage_text_only_swaps_version)、`tests/test_mcp_autostart.py:18`(test_build_args_uses_all_toolsets_and_watchdog)、`tests/test_mcp_setup.py:26`(test_http_entry_has_type_for_claude_only) | MCP HTTP 侧车：JS 与脚本读不到 Python 常量所以各自硬写，换端口按这列表逐处改（共 7 个文件） |
| 8188 | 见上方常量 | 全仓字面量 | `ai_tools.py:234`(_comfy_base)、`comfy_install.py:162`(execute)、`comfy_runtime.py:418`(runtime_status)、`comfy_service.py:46`(_url)、`config.py:480`(normalize_ui_preferences)、`scripts/cft_health_cli.py:56`(main)、`tests/plugin_harness/server.py:249`(do_POST)、`tests/test_comfy_history.py:142`(test_fetch_builds_url_and_parses_json)、`tests/test_comfy_runtime.py:115`(test_object_info_is_authoritative_when_available)、`tests/test_comfy_runtime_api.py:17`(status_fixture)、`tests/test_comfy_runtime_install.py:92`(setUp)、`tests/test_comfy_status.py:110`(test_get_json_rejects_oversize)、`tests/test_plugin_testrun.py:549`(test_nodes_register_and_online)、`tests/test_workflow_bundle.py:19`(status_fixture) …共 22 个文件 | ComfyUI 默认端口：JS 与脚本读不到 Python 常量所以各自硬写，换端口按这列表逐处改（共 22 个文件） |

## 四、运行时单例

同一进程内必须唯一、禁止复制的对象与锁。

| 变量名 | 出处文件 | 行号/位置 | 关联文件 | 用途说明 |
| --- | --- | --- | --- | --- |
| _hub / get_hub / configure | automation_events.py | 492-492（`automation_events#_hub`） | `automation_api.py:2092`(_webhook_action)、`browser_bridge.py:1904`(_automation_sse)、`tests/test_automation_sse.py:485`(test_ready_snapshot_and_live_event) | SSE 事件枢纽的进程内单例，_hub_lock 保护、configure 会销毁重建；只有 browser_bridge 在启动时建，别处再 new 一个就等于丢历史环和订阅者 |
| _api / set_api | browser_bridge.py | 72-72（`browser_bridge#_api`） | `main_web.py:467`(_activate_browser_ui)、`test_browser_bridge.py:1823`(setUpClass)、`tests/test_automation_sse.py:425`(setUpClass)、`tests/test_reference_bridge.py:145`(setUpClass)、`webui.py:1295`(__init__) | WebApi 实例的桥侧单例引用；只有 webui 与 main_web 能调 set_api，多处赋值会让 /api/rpc 反射到不同的对象上 |
| _ui_state / set_ui_state | browser_bridge.py | 76-76（`browser_bridge#_ui_state`） | `main_web.py:404`(_watchdog_log_only) | 界面启动形态与窗口可见性（mode/window/pid/started_at）的共享单例；只有 main_web 写，/api/health（看门狗与诊断）和 automation_state 的 AI 状态投影读。复制一份会让看门狗误判页面死活，也会让 AI 读到两套界面状态 |
| _EXT_STATE | browser_bridge.py | 453-455（`browser_bridge#_EXT_STATE`） | — | 扩展下载/归档计数的进程内账本，只有 note_extension_download / note_extension_archive 写、extension_status 读；新增写入点要走这两个函数，否则计数会漏 |
| data_storage.LOCK | data_storage.py | 10-10（`data_storage#LOCK`） | `config.py:253`、`webui.py:3112`(migrate_data_storage) | 换数据目录时的迁移互斥锁（模块级 RLock）；迁移会动用户的全部状态文件，绕开这把锁并发跑会留下半搬的目录 |
| _EVENT_SEQ / _EVENTS | automation_api.py | 51-51（`automation_api#_EVENT_SEQ`） | — | 自动化 API 自己的调用记录环（deque maxlen=200，记 method/path/status/耗时），和 automation_events 的 SSE hub 是两套账；查「我的请求到没到、返回什么状态」读的是这个 |
| self._lib_scan_lock / self._lib_thumb_sem / self._hash_index_lock | webui.py | 1408（锚点 `self._lib_scan_lock = threading.Lock()`）（WebApi 实例属性，不是模块级；_hash_index_lock 还是懒建的） | — | 资源库扫描、缩略图并发、哈希索引三把闸；因为 WebApi 本身是进程内单例，它们事实上全局唯一。新增长任务要选对应那把，自造锁会让扫描和哈希互相踩 |

## 五、配置段的顶层键

默认值、校验范围、UI 字段三套真相的关系。

| 变量名 | 出处文件 | 行号/位置 | 关联文件 | 用途说明 |
| --- | --- | --- | --- | --- |
| THEMES | config.py | 20-22（`config#THEMES`） | `tests/test_ui_config.py:33`(test_legacy_defaults_and_themes) | 界面主题白名单，非法值在 config.py 的 normalize 里被拒；真正的一致性靠 §1.1 M1 三处比对 |
| normalize_ui_preferences 的内联取值范围 | config.py | 405（锚点 `def normalize_ui_preferences`）（枚举元组 + (key,默认,下限,上限) 行表内联在函数里） | — | 桌面配置没有逐字段的类型/范围声明，校验规则和默认值分家写在 normalize 里；加一个数值设置要在行表里补一行，否则越界值直接进盘 |
| SETTING_FIELDS | web/app.js | 7376（JS AST） | `web/app.js:7556`(applyCustomUi)、`web/appearance.js:94`(applyTextAndWindowAppearance)、`web/endfield-controls.js:67`、`web/endfield-models.js:64`(setup)、`web/endfield-settings.js:84`、`web/endfield-unsaved.js:49`、`web/endfield.js:26`、`web/i18n-catalog.js:280`、`web/i18n-onboarding.js:35`、`web/i18n.js:9`(refresh) …共 17 个文件 | 设置面板字段清单（组/key/标签/类型/选项），只被 UI 渲染读取，校验完全不经它；所以它和 config#DEFAULTS 是两套真相，字段名写错不会报错，只会多出一条没有默认值的配置（见 §1.1 M5） |
| EXT_CONFIG_PREFIX_DEFAULT / EXT_CONFIG_PREFIX_MAX | config.py | 531-531（`config#EXT_CONFIG_PREFIX_DEFAULT`） | `tests/test_browser_ext_state.py:113`(test_escaping_dir_prefix_is_replaced_not_written)、`tests/test_ext_state.py:84`(test_prefix_that_escapes_dir_is_replaced_by_default_with_warning) | 扩展归档目录前缀的默认值与长度上限；is_safe_dir_prefix 靠它判定，改动会让存量目录名和新写入的前缀对不上 |

## 六、数据库表

表名由建表 SQL 字面量解析，跨模块裸 SQL 访问单独列出。

| 变量名 | 出处文件 | 行号/位置 | 关联文件 | 用途说明 |
| --- | --- | --- | --- | --- |
| SCHEMA_VERSION | media_library.py | 59-59（`media_library#SCHEMA_VERSION`） | `tests/test_media_library.py:206`(test_spec_numbers_are_written_as_contracted) | 资源库 SQLite 的 PRAGMA user_version 值（当前 3），同时镜像进 meta 表的 db_version；加表/改列必须递增，否则老库不会跑迁移也不会报错 |
| _SCHEMA_SQL（建表段） | media_library.py | 85（锚点 `_SCHEMA_SQL = (`）（items/tags/item_tags/collections/collection_items/meta；FTS 虚表与触发器在同文件后段） | `media_library.py:409`(_ensure_schema)、`tests/test_media_library.py:152`(test_schema_version_wal_indexes_and_kind_check) | 全部 DDL 只在这一个模块里，library_db.py 只做维护不建表；跨模块直接写表名的只有 app_state.py 的两条 COUNT 查询 |

### 6.1 表清单（自动：从建表 SQL 字面量解析）

| 变量名 | 出处文件 | 行号/位置 | 关联文件 | 用途说明 |
| --- | --- | --- | --- | --- |
| `collection_items` | media_library.py | 135 | `tests/test_collections.py:129`(test_add_remove_idempotent_and_missing_rejected) | 跨模块裸 SQL 访问见「关联文件」；建表与迁移都在这个模块里 |
| `collections` | media_library.py | 132 | `reference_library.py:416`(ReferenceLibrary)、`tests/test_collections.py:104`(test_collection_cap) | 跨模块裸 SQL 访问见「关联文件」；建表与迁移都在这个模块里 |
| `item_tags` | media_library.py | 130 | `tests/test_library_missing.py:81`(db_rows)、`tests/test_media_library.py:1009`(test_save_rename_parent_and_delete_cascade)、`tests/test_tag_health.py:77`(link)、`tests/test_tag_hierarchy.py:75`(link) | 跨模块裸 SQL 访问见「关联文件」；建表与迁移都在这个模块里 |
| `items` | media_library.py | 86 | `app_state.py:201`(_audit_sqlite)、`reference_library.py:407`(ReferenceLibrary)、`scripts/media_benchmark.py:52`(seed)、`tests/test_app_state.py:54`(setUp)、`tests/test_collections.py:79`(test_v2_database_gets_collection_tables_without_losing_items)、`tests/test_library_missing.py:79`(db_rows)、`tests/test_media_library.py:98`(raw)、`tests/test_reference_library.py:515`(test_loras_json_corruption_does_not_break_listing)、`tests/test_storage_report.py:103`(setUp) | 跨模块裸 SQL 访问见「关联文件」；建表与迁移都在这个模块里 |
| `items_fts` | media_library.py | 188 | — | 只有 owner 模块访问；改列只需同步 FTS 触发器与查询 |
| `meta` | media_library.py | 137 | `local_search.py:162`(rebuild)、`model_index.py:70`(_ensure)、`reference_library.py:450`(_ensure_schema)、`tests/test_media_library.py:1520`(test_migration_is_idempotent_on_reopen)、`tests/test_reference_library.py:485`(test_db_and_meta_table) | 跨模块裸 SQL 访问见「关联文件」；建表与迁移都在这个模块里 |
| `tags` | media_library.py | 128 | `app_state.py:205`(_audit_sqlite)、`tests/test_app_state.py:55`(setUp)、`tests/test_media_library.py:1419`(build_v1)、`tests/test_tag_health.py:70`(add_tag)、`tests/test_tag_hierarchy.py:68`(add_tag) | 跨模块裸 SQL 访问见「关联文件」；建表与迁移都在这个模块里 |

## 七、数据文件（JSON 等非代码单源）

文件名与路径常量的出处和扩散点。

| 变量名 | 出处文件 | 行号/位置 | 关联文件 | 用途说明 |
| --- | --- | --- | --- | --- |
| STATE_FILES | app_state.py | 30-62（`app_state#STATE_FILES`） | `state_schema.py:22`、`tests/test_browser_ext_state.py:308`(test_history_file_is_in_backup_and_migration_lists)、`tests/test_state_schema.py:35`(test_manifest_covers_all_non_secret_state_files)、`webui.py:2967`(storage_report) | 应用状态自检与备份/恢复处理的文件清单（含形状 dict/list）；必须和 data_storage#JSON_NAMES 一致（见 §1.1 M8）。新增状态 JSON 不登记就既不会备份也不会迁移 |
| 可选备份件（model_hash_index.json / media_posters） | app_state.py | 325（锚点 `if include_hash_index:`）（不在 STATE_FILES 里，按开关单独打包） | `ai_contract.py:816`(_build_tools)、`app_state.py:326`(_write_backup)、`tests/test_app_state.py:127`(test_backup_optional_hash_index_is_streamed_and_hashed)、`tests/test_cleanup_plan.py:208`(test_plan_uses_index_without_hashing)、`tests/test_download_integrity_ingest.py:44`(load)、`tests/test_download_routing.py:1396`(test_duplicate_hash_index_hit_skips)、`tests/test_model_conflicts.py:125`(api)、`tests/test_model_integrity.py:108`(test_index_write_is_atomic_and_stays_in_roots)、`tests/test_model_toolbox_api.py:51`(api)、`tests/test_next_iteration_api.py:45`(api) …共 11 个文件 | 哈希索引与海报缓存目录走 include_hash_index / include_posters 两个开关，各自带体积上限与符号链接检查；audit() 不覆盖它们，所以别指望进 STATE_FILES 能顺带备份到 |
| JSON_NAMES / DATA_NAMES | data_storage.py | 12-19（`data_storage#JSON_NAMES`） | `tests/test_browser_ext_state.py:311`(test_history_file_is_in_backup_and_migration_lists) | 换数据目录时的迁移白名单（DATA_NAMES 由它派生 .bak 与目录名）；不在名单里的状态文件会留在旧目录，新目录里当成空数据（见 §1.1 M8） |
| CONFIG_PATH / TASKS_PATH / HISTORY_PATH | config.py | 250-250（`config#CONFIG_PATH`） | `tests/test_browser_ext_state.py:92`(test_patch_persists_into_user_config)、`tests/test_data_storage.py:95`(test_api_rejects_busy_work_and_switches_paths_when_idle)、`tests/test_download_extras.py:84`(test_legacy_chinese_preference_migrates_without_enabling_version)、`tests/test_ext_state.py:144`(test_patch_persists_to_user_config)、`tests/test_history_cleanup.py:156`(test_persisted_deletion_does_not_come_back)、`tests/test_model_list_size.py:11`(test_default_and_legacy_keep_current_maximum)、`tests/test_startup_watchdog.py:122`(test_grace_bounds_and_legacy_config) | 三个主状态文件的路径拼接点（APP_DIR 下）；config.py 里同类字面量还另写了一遍，改数据目录布局要认这一处而不是抄字符串 |
| HISTORY_NAME | ext_state.py | 15-15（`ext_state#HISTORY_NAME`） | `tests/test_browser_ext_state.py:309`(test_history_file_is_in_backup_and_migration_lists)、`tests/test_ext_state.py:359`(test_history_path_follows_data_directory_move) | 扩展归档历史文件名，测试断言它必须同时出现在 data_storage#JSON_NAMES 里；改名会让存量历史读不到 |

### 7.1 状态数据文件的扩散点（自动：按文件名字面量找）

| 变量名 | 出处文件 | 行号/位置 | 关联文件 | 用途说明 |
| --- | --- | --- | --- | --- |
| user_config.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:313`(_write_backup)、`config.py:258`(use_data_directory)、`data_storage.py:12`、`scripts/build_release_assets.py:52`、`secret_store.py:2`、`state_schema.py:17`、`test_browser_bridge.py:587`(setUp)、`tests/test_ai_tools.py:629`(app_state_restore_preview) …共 24 个文件 | 设置（dict）；被 24 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| download_tasks.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:32`、`config.py:259`(use_data_directory)、`data_storage.py:12`、`tests/test_app_state.py:41`(setUp)、`tests/test_data_storage.py:73`(test_memory_snapshot_is_used_instead_of_stale_disk)、`tests/test_download_routing.py:189`(_no_persistence)、`tests/test_gallery_archive.py:2`、`tests/test_gallery_backfill.py:2` …共 12 个文件 | 下载队列（list）；被 12 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| download_history.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:33`、`config.py:260`(use_data_directory)、`data_storage.py:12`、`tests/test_app_state.py:42`(setUp)、`tests/test_data_storage.py:19`(setUp)、`tests/test_download_routing.py:189`(_no_persistence)、`tests/test_media_rpc.py:692`(test_init_survives_bridge_without_set_media_roots)、`webui.py:2707`(app_state_restore) | 下载历史（list）；被 8 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| model_updates.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:34`、`data_storage.py:12`、`tests/test_workflow_forge_sync.py:61`(test_sync_removes_stale_cache_only)、`webui.py:8532`(_status_update_view) | 更新检查缓存（dict）；被 4 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| update_whitelist.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:35`、`data_storage.py:13`、`webui.py:16056`(_wl_path) | 更新白名单（list）；被 3 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| update_journal.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:36`、`data_storage.py:13`、`tests/test_update_safety.py:160`(test_journal_records_and_backfills_task_status)、`webui.py:17183`(_update_journal_path) | 更新记录（list）；被 4 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| analyzed_workflows.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:37`、`data_storage.py:13`、`tests/test_app_state.py:43`(setUp)、`tests/test_model_usage.py:218`(test_analyze_workflow_remembers_json_path)、`webui.py:9737`(_analyzed_workflows_path) | 分析历史（list）；被 5 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| todo_downloads.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:38`、`data_storage.py:14`、`tests/test_backup_health.py:46`(setUp) | 到期提醒（list）；被 3 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| organize_log.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:39`、`data_storage.py:14`、`model_manager.py:382`(_log_move)、`tests/test_model_toolbox_api.py:164`(test_rules_apply_moves_bundle_and_logs)、`webui.py:18313`(mm_restore_organize) | 整理日志（list）；被 5 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| model_archive.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:40`、`data_storage.py:14`、`tests/test_model_archive.py:47`(setUp)、`webui.py:19065`(_archive_manifest_file) | 模型归档清单（dict）；被 4 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| smart_albums.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:41`、`data_storage.py:15`、`smart_albums.py:289`(save_album)、`tests/test_app_state.py:44`(setUp)、`tests/test_smart_albums.py:80`(setUp)、`webui.py:19574`(lib_smart_albums) | 智能相册（dict）；被 6 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| ext_archive_history.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:42`、`data_storage.py:15`、`ext_state.py:15` | 扩展归档历史（list）；被 3 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| tab_cleanup.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:43`、`browser_bridge.py:690`、`data_storage.py:15`、`state_schema.py:14`、`tab_cleanup.py:2`、`test_browser_bridge.py:193`(setUp)、`tests/test_browser_tabs_close.py:89`(setUp)、`tests/test_image_archive.py:73`(test_lists_media_with_sidecar_and_ledger_and_skips_noise) …共 10 个文件 | 标签页清理账本（dict）；被 10 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| tab_pending.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:44`、`data_storage.py:15`、`tab_pending.py:13`、`tests/test_tab_pending.py:72`(test_load_save_roundtrip) | 新标签页待确认队列（dict）；被 4 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| asset_state.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:45`、`browser_bridge.py:691`、`data_storage.py:15`、`state_schema.py:14`、`tests/test_asset_state.py:18`(setUp)、`tests/test_state_schema.py:66`(test_file_versions_registry_covers_new_state_files)、`webui.py:3992`(_asset_state_path) | 资产真相账本（dict）；被 7 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| download_batches.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:46`、`data_storage.py:15`、`state_schema.py:14`、`tests/test_download_batch_queue.py:70`(test_batch_submit_records_each_url_and_dedupes)、`webui.py:7459`(_download_batches_path) | 下载批次账本（dict）；被 5 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| model_watch.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:47`、`data_storage.py:15`、`state_schema.py:15`、`tests/test_model_watch.py:23`(setUp)、`tests/test_model_watch_api.py:30`(setUp)、`webui.py:1376`(__init__) | 模型更新订阅（dict）；被 6 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| extension_logs.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:48`、`data_storage.py:15`、`ext_logs.py:11`、`state_schema.py:15` | 扩展诊断日志（dict）；被 4 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| model_dispositions.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:49`、`data_storage.py:15`、`model_dispositions.py:2`、`webui.py:7369`(_note_paid_skipped) | 模型处置标记（dict）；被 4 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| model_trial_marks.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:50`、`data_storage.py:15`、`model_trials.py:2`、`tests/test_model_trials.py:42`(test_set_lookup_unset_and_persist) | 模型试跑标记（dict）；被 4 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| jobs.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:51`、`data_storage.py:16`、`diagnostics.py:130`(build_support_package)、`job_store.py:2`、`state_schema.py:101`(_migrate_v1)、`tests/test_app_state.py:226`(test_webui_restore_mentions_jobs_restart)、`tests/test_job_scheduler.py:20`(setUp)、`tests/test_job_store.py:22`(setUp) …共 10 个文件 | 作业中心（dict）；被 10 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| repair_sessions.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:52`、`comfy_repair.py:14`、`data_storage.py:16` | 修复会话勾选（dict）；被 3 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| storage_move_journal.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:53`、`data_storage.py:16`、`storage_center.py:258`、`tests/test_next_iteration_api.py:185`(_move_batch) | 迁移日志（dict）；被 4 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| operation_journal.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:54`、`data_storage.py:17`、`diagnostics.py:132`(build_support_package)、`state_schema.py:25`、`tests/test_operation_journal.py:21`(setUp)、`webui.py:1362`(__init__) | 操作历史（dict）；被 6 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| saved_searches.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:55`、`data_storage.py:17`、`state_schema.py:102`(_migrate_v1)、`tests/test_search_extras.py:68`(setUp)、`webui.py:1363`(__init__) | 保存的搜索（dict）；被 5 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| recent_searches.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:56`、`data_storage.py:17`、`state_schema.py:26`、`webui.py:1364`(__init__) | 最近搜索（dict）；被 4 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| comfy_install_journal.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:57`、`comfy_install.py:2`、`data_storage.py:18`、`state_schema.py:26` | ComfyUI 安装记录（dict）；被 4 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| app_trash.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:58`、`app_trash.py:14`、`data_storage.py:18`、`state_schema.py:26` | 应用回收站索引（dict）；被 4 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| state_schema.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:59`、`data_storage.py:18`、`state_schema.py:13` | 状态版本（dict）；被 3 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| storage_history.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:60`、`data_storage.py:19`、`storage_center.py:371` | 存储容量历史（dict）；被 3 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |
| gallery_archive_index.json | app_state.py#STATE_FILES | 文件名 | `app_state.py:61`、`data_storage.py:19`、`tests/test_gallery_backfill.py:495`(test_gallery_index_helpers)、`webui.py:1930`(_gallery_index_path) | 社区 Gallery 去重索引（dict）；被 4 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移 |

## 八、高引用导出符号索引（自动，只收 ≥2 个进口方）

`进口方`＝有真实 import 边并且引用了该符号的文件数。「关联文件」带的是首处引用位置与所在函数/类。
本节的「用途说明」是自动生成的 kind 摘要，不是人工判词；需要人工判词的符号请用 `--audit` 挑进上方各节。

| 变量名 | 出处文件 | 行号/位置 | 关联文件 | 用途说明 |
| --- | --- | --- | --- | --- |
| Api | webui.py | 1266-1266 | `main_web.py:537`(_browser_mode)、`test_browser_bridge.py:592`(setUp)、`tests/test_api_access_lora.py:11`(api)、`tests/test_app_state.py:220`(test_webui_restore_mentions_jobs_restart)、`tests/test_app_trash.py:48`(test_webui_reports_platform_and_records)、`tests/test_asset_state.py:183`(test_api_reconcile_and_read)、`tests/test_automation_api.py:70`(FakeApi)、`tests/test_backup_health.py:216`(test_health_api_is_read_only)、`tests/test_browser_ext_state.py:55`(setUpClass)、`tests/test_civitai_site_base.py:69`(test_webui_site_base_normalizes_and_defaults) …共 127 个文件 | 类，127 个进口方；改签名/形状要回看这些调用点 |
| DEFAULTS | config.py | 37-37 | `automation_api.py:1995`(_schema)、`test_browser_bridge.py:585`(setUp)、`tests/test_browser_ext_state.py:314`(test_switches_live_in_user_config_not_a_new_file)、`tests/test_completed_location.py:18`(test_global_target_change_never_moves_finished_models)、`tests/test_direct_downloads.py:261`(make_api)、`tests/test_display_font.py:29`(test_old_override_is_removed_without_reading_file)、`tests/test_download_extras.py:11`(test_saved_concurrency_increase_starts_extra_workers)、`tests/test_download_paid_gate.py:36`(api)、`tests/test_download_queue_state.py:11`(manager)、`tests/test_download_routing.py:149`(make_app) …共 37 个文件 | 模块级数据，37 个进口方；改签名/形状要回看这些调用点 |
| Downloader | downloader.py | 322-322 | `gui.py:89`(__init__)、`scripts/download_throughput_benchmark.py:74`(run_one)、`scripts/queue_benchmark.py:60`(main)、`scripts/reliability_benchmark.py:176`(run_download)、`test_browser_bridge.py:590`(setUp)、`tests/conftest.py:13`(_stop_background_persisters)、`tests/test_completed_location.py:42`(test_explicit_retry_allows_new_completion_processing)、`tests/test_data_storage.py:87`(test_api_rejects_busy_work_and_switches_paths_when_idle)、`tests/test_direct_downloads.py:175`(setUp)、`tests/test_download_autotune.py:24`(setUp) …共 24 个文件 | 类，24 个进口方；改签名/形状要回看这些调用点 |
| ST_DONE | downloader.py | 48-48 | `gui.py:37`、`scripts/download_throughput_benchmark.py:91`(run_one)、`scripts/queue_benchmark.py:33`(task_row)、`scripts/reliability_benchmark.py:163`(wait_terminal)、`test_browser_bridge.py:629`(test_handle_dl_done_generates_metadata)、`tests/test_completed_location.py:19`(test_global_target_change_never_moves_finished_models)、`tests/test_direct_downloads.py:198`(test_direct_download_accepts_html_and_renames_conflict)、`tests/test_download_batches.py:22`(test_round_trip_and_history_keep_batch)、`tests/test_download_history.py:42`(finish)、`tests/test_download_job_engine.py:52`(test_completion_records_evidence_without_signed_url) …共 24 个文件 | 模块级数据，24 个进口方；改签名/形状要回看这些调用点 |
| DownloadTask | downloader.py | 245-245 | `gui.py:349`(work)、`scripts/download_throughput_benchmark.py:82`(run_one)、`scripts/reliability_benchmark.py:184`(run_download)、`tests/test_completed_location.py:19`(test_global_target_change_never_moves_finished_models)、`tests/test_data_storage.py:91`(test_api_rejects_busy_work_and_switches_paths_when_idle)、`tests/test_direct_downloads.py:187`(direct_task)、`tests/test_download_batches.py:16`(test_round_trip_and_history_keep_batch)、`tests/test_download_binding.py:21`(setUp)、`tests/test_download_extras.py:20`(test_start_only_selected_ids)、`tests/test_download_history.py:40`(task) …共 23 个文件 | 类，23 个进口方；改签名/形状要回看这些调用点 |
| normalize_ui_preferences | config.py | 405-405 | `tests/test_display_font.py:25`(test_old_override_is_removed_without_reading_file)、`tests/test_download_queue_state.py:89`(test_concurrent_setting_is_bounded)、`tests/test_download_routing.py:206`(test_normalize_rejects_dirty_route_values)、`tests/test_download_selection.py:30`(test_default_policy_and_normalization)、`tests/test_font_script_preferences.py:7`(test_groups_and_order)、`tests/test_gallery_archive.py:500`(test_config_defaults_and_normalization_for_gallery)、`tests/test_gallery_cache_favorites.py:101`(test_frame_and_cache_limits_and_invalid_favorites)、`tests/test_images_autofill.py:819`(test_defaults_and_clamps)、`tests/test_masonry_preferences.py:15`(test_valid_options_and_invalid_fallback)、`tests/test_media_rpc.py:639`(test_defaults_and_clamp) …共 17 个文件 | 函数，17 个进口方；改签名/形状要回看这些调用点 |
| load | config.py | 312-312 | `diagnostics.py:109`(_config_digest)、`ext_state.py:50`(patch_config)、`gui.py:74`(__init__)、`main_web.py:578`(main)、`tests/test_browser_ext_state.py:58`(setUpClass)、`tests/test_download_extras.py:84`(test_legacy_chinese_preference_migrates_without_enabling_version)、`tests/test_ext_state.py:142`(test_patch_persists_to_user_config)、`tests/test_media_rpc.py:649`(test_roundtrip)、`tests/test_model_list_size.py:11`(test_default_and_legacy_keep_current_maximum)、`tests/test_secret_store.py:34`(test_config_save_does_not_write_plaintext_key) …共 14 个文件 | 函数，14 个进口方；改签名/形状要回看这些调用点 |
| ST_ERROR | downloader.py | 50-50 | `gui.py:39`、`scripts/reliability_benchmark.py:163`(wait_terminal)、`tests/test_download_history.py:101`(test_error_and_cancel_details_survive)、`tests/test_download_job_engine.py:67`(test_failed_then_retry_reopens_job)、`tests/test_download_manager_batch.py:37`(test_task_row_exposes_error_metadata)、`tests/test_download_queue_state.py:74`(attempt)、`tests/test_download_resume.py:174`(once)、`tests/test_download_segmented.py:139`(test_segment_429_carries_retry_after)、`tests/test_download_task_actions.py:64`(test_retry_only_failed_or_canceled)、`tests/test_history_cleanup.py:96`(test_failed_task_partial_is_cleaned_with_its_record) …共 13 个文件 | 模块级数据，13 个进口方；改签名/形状要回看这些调用点 |
| CivitaiAPI | civitai_api.py | 207-207 | `gallery_pipeline.py:668`(new_client)、`gui.py:79`(__init__)、`main_web.py:794`(verify_bundle)、`tests/test_civitai_file_types.py:64`(listable)、`tests/test_civitai_site_base.py:16`(test_api_and_trpc_follow_site_domain)、`tests/test_download_paid_gate.py:42`(api)、`tests/test_download_routing.py:161`(make_app)、`tests/test_download_selection.py:52`(test_diffusion_models_and_future_weight_types_not_dropped)、`tests/test_image_gallery.py:34`(test_image_metadata_api_uses_with_meta_and_checks_returned_id)、`tests/test_ssl_bundle.py:51`(test_api_https_initialization_stays_offline_and_strict) …共 12 个文件 | 类，12 个进口方；改签名/形状要回看这些调用点 |
| ST_DOWNLOADING | downloader.py | 46-46 | `gui.py:36`、`tests/test_direct_downloads.py:331`(test_power_action_countdown_and_cancel)、`tests/test_download_history.py:114`(test_interrupted_does_not_auto_start)、`tests/test_download_job_engine.py:81`(test_crashed_download_is_requeued_and_resumed)、`tests/test_download_manager_batch.py:100`(test_retry_skips_non_failed_states_and_reports_items)、`tests/test_download_queue_state.py:27`(test_active_task_never_preempted_or_requeued)、`tests/test_download_task_actions.py:50`(test_cancel_running_task_removes_queue_row)、`tests/test_folder_picker_actions.py:51`(test_downloading_model_cannot_be_moved)、`tests/test_history_cleanup.py:70`(test_active_task_is_skipped)、`tests/test_model_status.py:126`(test_active_exact_task_is_downloading) …共 12 个文件 | 模块级数据，12 个进口方；改签名/形状要回看这些调用点 |
| MediaLibrary | media_library.py | 369-369 | `scripts/media_benchmark.py:74`(main)、`tests/test_collections.py:36`(setUp)、`tests/test_comfy_history.py:185`(setUp)、`tests/test_library_missing.py:47`(setUp)、`tests/test_media_duplicates.py:348`(setUp)、`tests/test_media_library.py:69`(setUp)、`tests/test_media_similar.py:183`(setUp)、`tests/test_smart_albums.py:192`(setUp)、`tests/test_storage_report.py:98`(setUp)、`tests/test_tag_health.py:41`(setUp) …共 12 个文件 | 类，12 个进口方；改签名/形状要回看这些调用点 |
| CivitaiError | civitai_api.py | 85-85 | `gui.py:315`(work)、`related_api.py:683`(_resolve_enqueue_item)、`reverse_parse.py:62`(reverse_by_hash)、`tests/test_civitai_file_types.py:65`(listable)、`tests/test_civitai_site_base.py:52`(test_foreign_host_still_rejected)、`tests/test_download_routing.py:491`(test_download_url_unavailable_degrades_to_type_only)、`tests/test_download_selection.py:56`(test_only_attachments_fail_closed_not_download_primary)、`tests/test_reference_import.py:295`(test_api_forbidden_sets_error_code)、`tests/test_related_models.py:474`(get_model)、`tests/test_trpc_comments.py:48`(__call__) …共 11 个文件 | 类，11 个进口方；改签名/形状要回看这些调用点 |
| ST_PAUSED | downloader.py | 49-49 | `gui.py:38`、`scripts/queue_benchmark.py:33`(task_row)、`tests/test_data_storage.py:93`(test_api_rejects_busy_work_and_switches_paths_when_idle)、`tests/test_direct_downloads.py:300`(test_dl_action_allows_direct_without_api_key_but_blocks_civitai)、`tests/test_download_history.py:123`(test_interrupted_does_not_auto_start)、`tests/test_download_job_engine.py:100`(test_paused_job_stays_paused_across_restart)、`tests/test_download_manager_batch.py:111`(test_start_only_touches_startable_states)、`tests/test_download_segmented.py:168`(test_pause_keeps_segments_and_resume_completes)、`tests/test_download_task_actions.py:35`(pause_task)、`webui.py:2691`(app_state_restore) | 模块级数据，10 个进口方；改签名/形状要回看这些调用点 |
| save | config.py | 636-636 | `download_hud.py:182`(position)、`ext_state.py:52`(patch_config)、`gui.py:1190`(_apply_folders_settings)、`related_api.py:1072`(_save_related_settings)、`tests/test_media_rpc.py:648`(test_roundtrip)、`tests/test_model_list_size.py:15`(test_three_sizes_round_trip)、`tests/test_secret_store.py:30`(test_config_save_does_not_write_plaintext_key)、`tests/test_ui_config.py:23`(test_new_themes_round_trip)、`webui.py:1275`(__init__) | 函数，9 个进口方；改签名/形状要回看这些调用点 |
| ST_PENDING | downloader.py | 45-45 | `gui.py:35`、`tests/test_download_history.py:114`(test_interrupted_does_not_auto_start)、`tests/test_download_job_engine.py:71`(test_failed_then_retry_reopens_job)、`tests/test_download_manager_batch.py:112`(test_start_only_touches_startable_states)、`tests/test_download_routing.py:695`(test_two_tasks_routed_to_same_bundle_do_not_write_concurrently)、`tests/test_download_task_actions.py:31`(retry_task)、`tests/test_model_history.py:81`(test_archive_rejects_unfinished_task)、`tests/test_model_status.py:23`(make_task)、`webui.py:2690`(app_state_restore) | 模块级数据，9 个进口方；改签名/形状要回看这些调用点 |
| EVENTS | ai_contract.py | 885-885 | `ai_tools.py:778`(capabilities_payload)、`browser_bridge.py:1892`(_automation_sse)、`cft_cli.py:651`(cmd_doctor)、`openapi_projection.py:103`(_event_catalog)、`tests/test_ai_cli.py:158`(caps)、`tests/test_ai_contract.py:17`(test_public_counts_are_pinned)、`tests/test_ai_openapi.py:89`(test_event_catalog_is_advertised)、`webhook_dispatch.py:37` | 模块级数据，8 个进口方；改签名/形状要回看这些调用点 |
| norm_path | model_integrity.py | 48-48 | `tests/test_cleanup_plan.py:37`(write)、`tests/test_download_integrity_ingest.py:49`(test_verified_hash_is_written_to_index)、`tests/test_model_conflicts.py:120`(api)、`tests/test_model_integrity.py:110`(test_index_write_is_atomic_and_stays_in_roots)、`tests/test_model_toolbox_api.py:47`(api)、`tests/test_next_iteration_api.py:41`(api)、`tests/test_reclaim_api.py:42`(setUp)、`webui.py:13623`(_hash_index_ingest) | 函数，8 个进口方；改签名/形状要回看这些调用点 |
| API_VERSION | ai_contract.py | 10-10 | `ai_tools.py:760`(capabilities_payload)、`cft_cli.py:768`(main)、`mcp_server.py:315`(check_app)、`openapi_projection.py:132`(build_document)、`tests/test_ai_cli.py:153`(caps)、`tests/test_mcp_http.py:60`(do_GET)、`tests/test_mcp_server.py:78`(do_GET) | 模块级数据，7 个进口方；改签名/形状要回看这些调用点 |
| tools_for_profile | ai_contract.py | 864-864 | `ai_tools.py:773`(capabilities_payload)、`automation_api.py:2038`(_tools)、`cft_cli.py:648`(cmd_doctor)、`openapi_projection.py:112`(build_document)、`tests/test_ai_cli.py:64`(do_GET)、`tests/test_ai_contract.py:54`(test_profiles_are_ordered_and_expected_sizes)、`tests/test_ai_openapi.py:39`(test_document_counts_and_schema_identity) | 函数，7 个进口方；改签名/形状要回看这些调用点 |
| CONFIG_PATH | config.py | 250-250 | `tests/test_browser_ext_state.py:92`(test_patch_persists_into_user_config)、`tests/test_data_storage.py:95`(test_api_rejects_busy_work_and_switches_paths_when_idle)、`tests/test_download_extras.py:84`(test_legacy_chinese_preference_migrates_without_enabling_version)、`tests/test_ext_state.py:144`(test_patch_persists_to_user_config)、`tests/test_history_cleanup.py:156`(test_persisted_deletion_does_not_come_back)、`tests/test_model_list_size.py:11`(test_default_and_legacy_keep_current_maximum)、`tests/test_startup_watchdog.py:122`(test_grace_bounds_and_legacy_config) | 模块级数据，7 个进口方；改签名/形状要回看这些调用点 |
| collect | example_media.py | 121-121 | `automation_api.py:267`(_example_media_report)、`library_health.py:46`(scan)、`model_manager.py:205`(rename_model_bundle)、`tests/test_download_routing.py:1053`(test_sidecars_and_preview_follow_the_routed_dir)、`tests/test_example_media.py:65`(test_both_shapes_and_precedence)、`tests/test_images_autofill.py:217`(test_legacy_images_junction_is_neither_read_nor_written)、`webui.py:718`(_images_fill_targets) | 函数，7 个进口方；改签名/形状要回看这些调用点 |
| is_legacy_images_dir | example_media.py | 103-103 | `media_cache.py:144`(orphan_images_dirs)、`media_library.py:595`(_skip_dir)、`model_archive.py:209`(_check_sidecar)、`model_deps.py:228`(build_walk_index)、`model_integrity.py:407`(_prune_dirs)、`vision_api.py:403`(_frame_index_of)、`webui.py:6204`(cleanup_img_cache) | 函数，7 个进口方；改签名/形状要回看这些调用点 |
| parse | example_media.py | 59-59 | `image_gallery.py:248`(frame_write_reason)、`media_cache.py:136`(orphan_images_dirs)、`media_library.py:306`(is_owned_frame)、`model_archive.py:157`(sidecar_sources)、`model_deps.py:352`(is_example_frame)、`model_integrity.py:640`(_frame_stems)、`tests/test_example_media.py:48`(test_greedy_stem_does_not_misparse) | 函数，7 个进口方；改签名/形状要回看这些调用点 |
| generation | image_gallery.py | 435-435 | `tests/test_civitai_site_base.py:63`(test_generation_uses_site_base_for_image_page)、`tests/test_comfy_metadata.py:148`(test_ui_only_gallery_fallback_identical)、`tests/test_image_gallery.py:11`(test_saved_civitai_meta_and_resources_retained)、`tests/test_novelai_metadata.py:119`(test_gallery_and_workflow_agree_and_never_modify_source)、`tests/test_workbench_commands.py:52`(test_civitai_resource_ids_preferred_over_plain_names)、`vision_api.py:1524`(_inspect_image)、`webui.py:5826`(_get_model_detail_uncached) | 函数，7 个进口方；改签名/形状要回看这些调用点 |
| DEFAULT_BRIDGE | ai_contract.py | 14-14 | `ai_tools.py:770`(capabilities_payload)、`cft_cli.py:27`、`mcp_server.py:191`(__init__)、`openapi_projection.py:32`(server_url)、`scripts/smoke_mcp.py:80`(main)、`tests/test_ai_openapi.py:79`(test_servers_only_trust_loopback_host) | 模块级数据，6 个进口方；改签名/形状要回看这些调用点 |
| LIMITS | ai_contract.py | 17-17 | `ai_tools.py:806`(capabilities_payload)、`automation_api.py:2042`(_tools)、`mcp_server.py:531`(_tool_timeout)、`openapi_projection.py:181`(build_document)、`tests/test_mcp_server.py:81`(do_GET)、`vision_api.py:30` | 模块级数据，6 个进口方；改签名/形状要回看这些调用点 |
| WEBHOOK_DEFAULT_EVENT_GROUPS | ai_contract.py | 72-72 | `ai_tools.py:754`(capabilities_payload)、`openapi_projection.py:195`(build_document)、`tests/test_ai_contract.py:32`(test_transport_constants_are_well_formed)、`tests/test_ai_openapi.py:53`(test_transport_discovery_is_contract_derived)、`tests/test_webhook.py:143`(test_default_filter_excludes_api)、`webhook_dispatch.py:38` | 模块级数据，6 个进口方；改签名/形状要回看这些调用点 |
| dispatch | automation_api.py | 2955-2955 | `browser_bridge.py:2087`(_automation)、`tests/test_ai_http.py:125`(call)、`tests/test_ai_openapi.py:27`(call)、`tests/test_automation_api.py:400`(test_unknown_path_returns_none)、`tests/test_history_cleanup.py:258`(call)、`tests/test_webhook.py:318`(test_status_redacts_and_probe_delivers) | 函数，6 个进口方；改签名/形状要回看这些调用点 |
| WEIGHT_SUFFIXES | comfy_metadata.py | 163-163 | `image_gallery.py:217`、`media_cache.py:22`、`media_library.py:29`、`media_meta.py:142`(_field_fallback)、`model_deps.py:21`、`model_integrity.py:33` | 模块级数据，6 个进口方；改签名/形状要回看这些调用点 |
| use_data_directory | config.py | 255-255 | `scripts/queue_benchmark.py:54`(main)、`scripts/reliability_benchmark.py:174`(run_download)、`tests/test_browser_ext_state.py:52`(setUpClass)、`tests/test_ext_state.py:121`(setUp)、`tests/test_history_cleanup.py:157`(test_persisted_deletion_does_not_come_back)、`webui.py:3114`(migrate_data_storage) | 函数，6 个进口方；改签名/形状要回看这些调用点 |
| ST_CANCELED | downloader.py | 51-51 | `gui.py:40`、`scripts/reliability_benchmark.py:163`(wait_terminal)、`tests/test_download_history.py:97`(test_remove_pending_records_cancel_without_file_deletion)、`tests/test_download_manager_batch.py:98`(test_retry_skips_non_failed_states_and_reports_items)、`tests/test_model_history.py:84`(test_error_and_cancel_schedule_cache_once_per_status)、`webui.py:1444`(_on_dl_update) | 模块级数据，6 个进口方；改签名/形状要回看这些调用点 |
| MANIFEST_SUFFIX | gallery_archive.py | 28-28 | `gallery_agent.py:103`(_seed_index_from_artifacts)、`gallery_agent_store.py:191`(artifact_names)、`gallery_pipeline.py:647`(run_archive)、`gallery_remote.py:329`(verify_artifact)、`tests/test_gallery_remote.py:31`(make_artifact)、`tests/test_gallery_remote_agent.py:46`(write_manifest) | 模块级数据，6 个进口方；改签名/形状要回看这些调用点 |
| cache_store | image_gallery.py | 303-303 | `tests/test_comfy_metadata.py:169`(test_parser_revision_invalidates_metadata_but_preserves_original)、`tests/test_gallery_cache_favorites.py:29`(test_disable_does_not_read_or_write_cache)、`tests/test_gallery_display_tier.py:199`(test_tier_keys_isolated_and_no_cross_hits)、`tests/test_gallery_reuse_startup.py:62`(test_previously_viewed_online_original_restores_hd_and_information_offline)、`tests/test_v314_repairs.py:14`(test_default_cache_reuse_and_set_cover)、`webui.py:5965`(get_gallery_metadata) | 函数，6 个进口方；改签名/形状要回看这些调用点 |
| is_reparse_path | image_gallery.py | 194-194 | `gallery_pipeline.py:77`(_is_reparse_path)、`storage_locations.py:68`(_check)、`tests/test_image_gallery.py:203`(test_junction_nest_rejected_even_though_islink_says_no)、`tests/test_video_thumb.py:134`(test_refuses_reparse_point_output_simulated)、`video_thumb.py:242`(_guarded)、`webui.py:559`(_is_reparse_path) | 函数，6 个进口方；改签名/形状要回看这些调用点 |
| preview | image_gallery.py | 682-682 | `tests/test_comfy_metadata.py:162`(test_gallery_and_workflow_same_result_and_source_unchanged)、`tests/test_gallery_cache_favorites.py:20`(test_original_and_preview_survive_offline_restart)、`tests/test_gallery_display_tier.py:320`(test_video_preview_attempt_rejected_without_network)、`tests/test_gallery_reuse_startup.py:62`(test_previously_viewed_online_original_restores_hd_and_information_offline)、`tests/test_image_gallery.py:18`(test_original_preview_reads_png_metadata_before_conversion)、`webui.py:1186`(_gallery_preview) | 函数，6 个进口方；改签名/形状要回看这些调用点 |
| JobEngine | job_engine.py | 63-63 | `gui.py:85`(__init__)、`scripts/queue_benchmark.py:58`(main)、`scripts/reliability_benchmark.py:175`(run_download)、`tests/test_download_job_engine.py:33`(setUp)、`tests/test_job_engine.py:19`(setUp)、`webui.py:1278`(__init__) | 类，6 个进口方；改签名/形状要回看这些调用点 |
| build_index | model_deps.py | 201-201 | `model_usage.py:250`(build_report)、`tests/test_model_deps.py:55`(test_exact_name_stem_and_sidecar_hash)、`tests/test_name_alias.py:118`(test_english_reference_hits_renamed_chinese_file)、`tests/test_workflow_env_lock.py:168`(setUp)、`tests/test_workflow_library.py:82`(test_library_readiness_filters_and_pagination)、`webui.py:9515`(_model_index) | 函数，6 个进口方；改签名/形状要回看这些调用点 |
| save_index | model_integrity.py | 120-120 | `tests/test_cleanup_plan.py:208`(test_plan_uses_index_without_hashing)、`tests/test_model_conflicts.py:125`(api)、`tests/test_model_integrity.py:113`(test_index_write_is_atomic_and_stays_in_roots)、`tests/test_model_toolbox_api.py:51`(api)、`tests/test_next_iteration_api.py:45`(api)、`webui.py:13643`(_hash_index_ingest) | 函数，6 个进口方；改签名/形状要回看这些调用点 |
| find_info_file | model_manager.py | 345-345 | `gui.py:890`(work)、`model_integrity.py:336`(sidecar_claim)、`model_usage.py:267`(build_report)、`tests/test_download_binding.py:42`(test_explicit_binding_not_hash_success)、`tests/test_model_manager_type_tables.py:252`(test_dot_civitai_info_is_found)、`webui.py:1525`(_annotate_modelspec) | 函数，6 个进口方；改签名/形状要回看这些调用点 |
| rename_to_civitai | model_manager.py | 254-254 | `gui.py:1101`(work)、`tests/test_comment_sidecar_rename.py:44`(test_cft_alias_sidecar_moves_with_bundle)、`tests/test_download_extras.py:67`(test_rename_preview_same_version_policy)、`tests/test_model_manager_type_tables.py:230`(test_files_fallback_skips_attachment_names)、`tests/test_model_operation_safety.py:20`(test_civitai_version_rename_keeps_image_folder)、`webui.py:6067`(rename_detail_to_civitai) | 函数，6 个进口方；改签名/形状要回看这些调用点 |
| CLI_EXIT_CODES | ai_contract.py | 45-45 | `ai_tools.py:797`(capabilities_payload)、`cft_cli.py:168`(_exit_code)、`openapi_projection.py:200`(build_document)、`tests/test_ai_contract.py:21`(test_transport_constants_are_well_formed)、`tests/test_ai_openapi.py:54`(test_transport_discovery_is_contract_derived) | 模块级数据，5 个进口方；改签名/形状要回看这些调用点 |
| MIN_APP_VERSION | ai_contract.py | 11-11 | `ai_tools.py:764`(capabilities_payload)、`automation_api.py:634`(_ui_dismiss)、`browser_bridge.py:1908`(_automation_sse)、`mcp_server.py:281`(check_app)、`openapi_projection.py:123`(build_document) | 模块级数据，5 个进口方；改签名/形状要回看这些调用点 |
| PROFILES | ai_contract.py | 856-856 | `ai_tools.py:774`(capabilities_payload)、`automation_api.py:2032`(_tools)、`cft_cli.py:334`(cmd_tools)、`openapi_projection.py:110`(build_document)、`tests/test_ai_cli.py:155`(caps) | 模块级数据，5 个进口方；改签名/形状要回看这些调用点 |
| TOOLS | ai_contract.py | 848-848 | `ai_tools.py:815`(capabilities_payload)、`automation_api.py:2141`(_vision_query_args)、`cft_cli.py:657`(cmd_doctor)、`mcp_server.py:840`(handle_call_tool)、`tests/test_ai_contract.py:16`(test_public_counts_are_pinned) | 模块级数据，5 个进口方；改签名/形状要回看这些调用点 |
| public_tool | ai_contract.py | 1173-1173 | `ai_tools.py:815`(capabilities_payload)、`automation_api.py:2038`(_tools)、`mcp_server.py:773`(handle_read_resource)、`tests/test_ai_cli.py:63`(do_GET)、`tests/test_ai_contract.py:137`(test_public_projection_shapes) | 函数，5 个进口方；改签名/形状要回看这些调用点 |
| port | browser_bridge.py | 492-492 | `main_web.py:469`(_activate_browser_ui)、`test_browser_bridge.py:38`(boot_bridge)、`tests/test_automation_sse.py:422`(setUpClass)、`tests/test_reference_bridge.py:141`(setUpClass)、`webui.py:2368`(open_in_browser) | 函数，5 个进口方；改签名/形状要回看这些调用点 |
| set_api | browser_bridge.py | 280-280 | `main_web.py:467`(_activate_browser_ui)、`test_browser_bridge.py:1823`(setUpClass)、`tests/test_automation_sse.py:425`(setUpClass)、`tests/test_reference_bridge.py:145`(setUpClass)、`webui.py:1295`(__init__) | 函数，5 个进口方；改签名/形状要回看这些调用点 |
| start | browser_bridge.py | 3247-3247 | `test_browser_bridge.py:41`(boot_bridge)、`tests/test_automation_sse.py:422`(setUpClass)、`tests/test_cover_cache.py:45`(setUpClass)、`tests/test_reference_bridge.py:141`(setUpClass)、`webui.py:1416`(__init__) | 函数，5 个进口方；改签名/形状要回看这些调用点 |
| build_opener | civitai_api.py | 132-132 | `downloader.py:178`(probe_direct_url)、`gallery_pipeline.py:221`(download_image_limited)、`gui.py:2324`(_download_image)、`image_gallery.py:587`(_fetch)、`webui.py:3897`(grab_page_links) | 函数，5 个进口方；改签名/形状要回看这些调用点 |
| discover_root | comfy_runtime.py | 51-51 | `comfy_history.py:65`(output_dir_for)、`comfy_install.py:157`(execute)、`comfy_service.py:134`(log_tail)、`storage_locations.py:125`(inspect)、`tests/test_comfy_runtime.py:128`(test_root_is_derived_from_models_root_and_workflow_dirs) | 函数，5 个进口方；改签名/形状要回看这些调用点 |
| TASKS_PATH | config.py | 251-251 | `downloader.py:975`(_task_info_sidecar_path)、`scripts/queue_benchmark.py:56`(main)、`tests/test_download_history.py:149`(test_invalid_entries_skip_and_backup_recovery)、`tests/test_history_cleanup.py:156`(test_persisted_deletion_does_not_come_back)、`webui.py:7401`(download_queue_stats) | 模块级数据，5 个进口方；改签名/形状要回看这些调用点 |
| IMAGE | example_media.py | 21-21 | `tests/test_download_routing.py:1267`(test_enqueue_blocks_too_long_path)、`tests/test_example_media.py:65`(test_both_shapes_and_precedence)、`tests/test_images_autofill.py:1193`(test_solid_color_left_by_older_build_is_replaced)、`vision_api.py:536`(_match_info_entry)、`webui.py:763`(_images_fill_targets) | 模块级数据，5 个进口方；改签名/形状要回看这些调用点 |
| IMAGE_EXTS | example_media.py | 33-33 | `automation_api.py:237`(_countable_frame_rows)、`image_gallery.py:216`、`media_cache.py:134`(orphan_images_dirs)、`model_archive.py:124`(frame_suffixes)、`model_deps.py:23` | 模块级数据，5 个进口方；改签名/形状要回看这些调用点 |
| LEGACY_DIR_SUFFIX | example_media.py | 29-29 | `media_cache.py:147`(orphan_images_dirs)、`model_archive.py:24`、`model_integrity.py:795`(cleanup_plan)、`vision_api.py:401`(_frame_index_of)、`webui.py:431`(_legacy_video_file) | 模块级数据，5 个进口方；改签名/形状要回看这些调用点 |
| VIDEO_EXTS | example_media.py | 34-34 | `automation_api.py:237`(_countable_frame_rows)、`image_gallery.py:216`、`media_cache.py:134`(orphan_images_dirs)、`model_archive.py:124`(frame_suffixes)、`model_deps.py:23` | 模块级数据，5 个进口方；改签名/形状要回看这些调用点 |
| frame_name | example_media.py | 44-44 | `model_manager.py:208`(rename_model_bundle)、`tests/test_download_routing.py:1267`(test_enqueue_blocks_too_long_path)、`tests/test_example_media.py:35`(test_frame_name_keeps_two_digit_index_tail)、`vision_api.py:461`(_find_local_frame)、`webui.py:421`(_frame_file) | 函数，5 个进口方；改签名/形状要回看这些调用点 |
| retry_after | http_retry.py | 51-51 | `civitai_api.py:242`(_request)、`downloader.py:2278`(run)、`gallery_download.py:39`(_retry_after)、`gallery_pipeline.py:188`(_open_with_retry)、`tests/test_http_retry.py:31`(test_retry_after_seconds_and_date) | 函数，5 个进口方；改签名/形状要回看这些调用点 |
| open_exclusive_tmp | image_gallery.py | 288-288 | `gallery_pipeline.py:232`(download_image_limited)、`gui.py:2348`(_download_image)、`tests/test_video_thumb.py:96`(test_tmp_goes_through_the_shared_exclusive_helper)、`video_thumb.py:190`(_write_atomic)、`webui.py:6347`(save_model_video_poster) | 函数，5 个进口方；改签名/形状要回看这些调用点 |
| read_bytes | image_gallery.py | 614-614 | `tests/test_gallery_cache_favorites.py:23`(test_original_and_preview_survive_offline_restart)、`tests/test_gallery_display_tier.py:68`(test_video_bytes_never_enter_pil_path)、`tests/test_image_gallery.py:72`(test_original_bytes_preserved_and_preview_does_not_write)、`tests/test_v314_repairs.py:16`(test_default_cache_reuse_and_set_cover)、`webui.py:6039`(save_gallery_image) | 函数，5 个进口方；改签名/形状要回看这些调用点 |
| match_ref | model_deps.py | 266-266 | `model_usage.py:314`(build_report)、`tests/test_model_deps.py:56`(test_exact_name_stem_and_sidecar_hash)、`tests/test_name_alias.py:119`(test_english_reference_hits_renamed_chinese_file)、`webui.py:12054`(library_dependency_report)、`workflow_env_lock.py:329`(diff_lock) | 函数，5 个进口方；改签名/形状要回看这些调用点 |
| COMFYUI_TYPE_DIRS | model_routing.py | 119-119 | `automation_api.py:2015`(_schema)、`model_manager.py:50`、`tests/test_model_manager_type_tables.py:77`(test_comfyui_table_is_a_copy_of_the_routing_table)、`tests/test_model_routing.py:161`(test_derived_tables_are_the_single_source_for_model_manager)、`webui.py:2565`(detect_comfy_root) | 模块级数据，5 个进口方；改签名/形状要回看这些调用点 |
| recent | ops_log.py | 102-102 | `automation_api.py:1358`(_logs)、`diagnostics.py:103`(_ops_snapshot)、`tests/test_ops_log.py:35`(test_summary_percentiles_and_recent_order)、`tests/test_structured_translation.py:104`(test_ai_batch_records_latency_without_text)、`webui.py:2668`(diagnostics_ops_summary) | 函数，5 个进口方；改签名/形状要回看这些调用点 |
| translate | translator.py | 263-263 | `gui.py:326`(work)、`model_naming.py:29`(download_name)、`reverse_parse.py:88`(reverse_by_hash)、`tests/test_structured_translation.py:20`(test_api_protocols_and_credentials)、`webui.py:17692`(mm_rename_preview) | 函数，5 个进口方；改签名/形状要回看这些调用点 |
| DEFAULT_MCP_HTTP_PORT | ai_contract.py | 15-15 | `ai_tools.py:766`(capabilities_payload)、`mcp_autostart.py:25`(build_args)、`mcp_server.py:1179`(_build_parser)、`openapi_projection.py:187`(build_document) | 模块级数据，4 个进口方；改签名/形状要回看这些调用点 |
| EVENT_TYPES | ai_contract.py | 952-952 | `automation_events.py:394`(publish)、`browser_bridge.py:1891`(_automation_sse)、`tests/test_verify_webhook_script.py:85`(test_probe_and_download_requirements_differ)、`webhook_dispatch.py:36` | 模块级数据，4 个进口方；改签名/形状要回看这些调用点 |
| MCP_SERVER_NAME | ai_contract.py | 12-12 | `ai_tools.py:762`(capabilities_payload)、`mcp_server.py:204`(request)、`tests/test_mcp_http.py:215`(_http_client_roundtrip)、`tests/test_mcp_server.py:212`(_exercises) | 模块级数据，4 个进口方；改签名/形状要回看这些调用点 |
| TOOLSETS | ai_contract.py | 850-850 | `ai_tools.py:772`(capabilities_payload)、`mcp_server.py:1130`(_parse_toolsets)、`openapi_projection.py:141`(build_document)、`tests/test_ai_contract.py:40`(test_tool_names_unique_and_toolsets_cover_all) | 模块级数据，4 个进口方；改签名/形状要回看这些调用点 |
| WEBHOOK_LIMITS | ai_contract.py | 60-60 | `automation_api.py:2099`(_webhook_action)、`openapi_projection.py:196`(build_document)、`tests/test_ai_contract.py:25`(test_transport_constants_are_well_formed)、`webhook_dispatch.py:209`(normalize_config) | 模块级数据，4 个进口方；改签名/形状要回看这些调用点 |
| normalize_error | ai_contract.py | 1084-1084 | `ai_tools.py:130`(_err)、`automation_api.py:2962`(dispatch)、`mcp_server.py:273`(check_app)、`tests/test_ai_contract.py:147`(test_error_normalization_is_stable) | 函数，4 个进口方；改签名/形状要回看这些调用点 |
| STATE_FILES | app_state.py | 30-30 | `state_schema.py:22`、`tests/test_browser_ext_state.py:308`(test_history_file_is_in_backup_and_migration_lists)、`tests/test_state_schema.py:35`(test_manifest_covers_all_non_secret_state_files)、`webui.py:2967`(storage_report) | 模块级数据，4 个进口方；改签名/形状要回看这些调用点 |

共扫描模块级符号 2956 个，其中 553 个有 ≥2 个进口方，表里列出前 70 个。

## 解析限制

- Python：标准库 `ast`，出处行号与引用边都是解析结果。
- JS：`.tools/node_modules/typescript` 的 `createSourceFile` AST，字符串字面量与结构化的选项表都按节点取，不用正则猜导出。
- CSS / HTML / Markdown：没有解析器，取值集合用带锚定的正则（`[data-theme="…"]`、`<option value="…">`、`data-page="…"`、`cft_\w+`），只用于集合比对不用于定位。
- 环境变量：锚定正则扫 `os.environ` / `getenv` 调用点，只算读取点不算提及。
- 同名符号：同一文件里有多处定义时取**模块级第一次赋值**（后文重新赋值不另立行）；跨文件同名一律用 `文件#符号` 区分，例如 `GROUP_KEYS` 在 media_library.py 与 smart_albums.py 各一份，§1.1 里它们是两条独立侧而不是一个条目。

