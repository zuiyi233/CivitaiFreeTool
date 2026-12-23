# 扩展权限矩阵（Chrome 2.10.2 / Firefox 1.9.3）

> 固定契约：Chrome 扩展 ID `cljlgpakghbofcdjbimchcmefdfnfdii`（manifest `key` 不删），
> Firefox `browser_specific_settings.gecko.id = civitai-free-tool@advicesama.github.io`。
> 两包的版本轨、ID/key 不随上游版本号变化。

## 共享源码

共享纯逻辑只维护 `chrome-extension/` 一份，`firefox-extension/` 的副本由
`python scripts/sync_extensions.py` 生成并写 `firefox-extension/shared-files.json`。
`node tests/test_extension_sources.cjs` 对清单里的每个文件做字节校验；`background.js`、
`popup.js`、`popup.html`、`popup.css`、`manifest.json` 是浏览器适配层，不参与字节同步。

## 权限边界

| 能力 | Chrome | Firefox | 用途 / 限制 |
|---|---|---|---|
| `tabs` | ✓ | ✓ | 读取标签页标题/URL/窗口，清理与批量提交；不读取页面正文 |
| `storage` | ✓ | ✓ | 扩展设置、下载状态缓存、日志环 |
| `contextMenus` | ✓ | ✓ | 右键归档/下载入口 |
| `alarms` | ✓ | ✓ | 定时刷新状态、下载状态轮询 |
| `downloads` | ✓ | — | Chrome 在软件离线时降级浏览器下载；Firefox 只提交桥，不自行下载 |
| `offscreen` | ✓ | — | MV3 归档 worker（离屏文档）；Firefox 没有等价 offscreen |
| `sidePanel` | ✓ | — | Chrome 侧栏；Firefox 使用 `sidebar_action` |
| `notifications` | ✓ | — | 归档完成桌面通知；Firefox 不申请，避免无用权限 |
| `scripting` | ✓ | — | 仅用于已声明站点的页面脚本；Firefox 用 manifest content_scripts |
| `host_permissions` | 本地桥 + C 站/图片域 | 本地桥 + C 站域 | 桥只连 `127.0.0.1` / `localhost`；不申请 `<all_urls>` |

## 日志接口

扩展环形日志（`lib/log.js`，最多 500 条）通过 `POST /api/ext/logs` 上报到桌面桥，
桌面支持包通过 `GET /api/ext/logs?limit=200` 读取。日志只包含模块名、消息、时间与错误摘要；
桥侧会截断并丢弃 URL 查询串、Cookie、请求头和密钥字段，不返回网页正文。扩展 Origin 之外的
POST 返回 403；GET 只允许回环来源。
