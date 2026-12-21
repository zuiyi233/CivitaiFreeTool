# Fork 发布流程（桌面 2.13.14）

维护约定：本 fork 只发布到 `zuiyi233/CivitaiFreeTool`，不向官方 `ADVICEsama/CivitaiFreeTool` 或 `upstream` 发布。每次修复后，在隔离目录完成回归检查，提交并安全推送当前源码，再发布对应版本 Release，附带 Chrome 与 Firefox 扩展。

1. 在隔离目录运行后端、桥服务与前端回归检查；涉及原生窗口时另做实际窗口验证。
2. 同步版本号、更新日志与 `docs/releases/v<版本>.md`。本地版本轨为桌面 2.13.14、Chrome 2.10.1、Firefox 1.9.3；吸收上游改进不采用上游版本号。保留现有下载任务、历史及模型数据。
3. Windows 使用 Python 3.12，安装 `requirements.txt` 与 PyInstaller，执行 `python -m PyInstaller -y CivitaiFreeToolWeb.spec`；同一版本还必须执行 `python -m PyInstaller -y CivitaiFreeToolCLI.spec`（生成 `dist/CivitaiFreeToolCLI.exe`，stdlib-only 的命令行客户端）与 `python -m PyInstaller -y CivitaiFreeToolMCP.spec`（生成 `dist/CivitaiFreeToolMCP.exe`，需先装 `requirements-mcp.txt`）——这两个 EXE 都要进便携 ZIP。Web Spec 自动用 Windows 自带 .NET Framework 编译器编译 `native/CftChrome.cs`。`CivitaiFreeToolWeb-onedir.spec` 只作为启动速度对比实验，不替换默认 Spec，也不进入正式发布门禁。
4. 校验 EXE 中的页面、后端版本、原生 DLL、托盘与 Tcl/Tk。备份旧 EXE 后替换本机安装，确认原生窗口启动。
5. 只提交应用源码、长期测试与发布文档；**不能上传 API Key、用户配置、任务/历史 JSON、图片缓存或用户模型/素材目录**。
6. 正常推送 `origin/main`，不强推，也不推送 `upstream`。附件清单须绑定这次提交的完整 SHA。
7. Release 固定为六附件：版本号 EXE、Windows 便携 ZIP、Chrome 扩展 ZIP、Firefox 扩展 ZIP、源码 ZIP、SHA256SUMS.txt；扩展 ZIP 的 `manifest.json` 必须位于根目录，不嵌套旧 ZIP。
   - **六个附件一律由 `python scripts/build_release_assets.py --version <版本> --assets-dir <目录>` 生成，不要手工复制。** 事故记录：v2.6.32 的 Release 里两份扩展 ZIP 实际是旧包，而 `release_verified.py` 的哈希校验全绿——它只保证“上传的文件 == 清单里的文件”，不问“这个 ZIP 是不是当前源码树打的”。
   - 脚本门禁（任一不满足直接失败，不落半成品）：ZIP 内 `manifest.json` 的 version 必须等于源码 manifest 的 version；关键文件必须在场；条目必须都能在源码树里找到且**逐字节相同**；不许有目录项、不许嵌套 ZIP；便携 ZIP 里的扩展必须与独立 ZIP 同源；`APP_VERSION` 与 `--version` 对不上就中止；`SHA256SUMS.txt` 为 5 行 CRLF 且与磁盘哈希一致；`release_assets.json` 绑定 `git rev-parse HEAD`。**所以要在提交之后再跑**，否则清单里的 commit 不是最终 HEAD。
   - `更新说明.md` 直接取 `docs/releases/v<版本>.md` 全文；`使用说明.txt` 的文案在脚本里，只有版本号随 `--version` 变。
   - 测试：`tests/test_build_release_assets.py`（旧包、缺文件、多文件、改过一个字节及整套 build 自洽性）。
   - **两份扩展 ZIP 的文件名固定不带版本号**：`CivitaiFreeTool-ChromeExtension.zip` / `CivitaiFreeTool-FirefoxExtension.zip`。版本只在 Release tag、包内 `manifest.json` 和更新说明里；固定文件名让 Windows“全部提取”原地覆盖，扩展管理页点一次“重新加载”即可，不丢 `chrome.storage` 与 IndexedDB 记录。
   - `chrome-extension/manifest.json` 的 `"key"`（公钥 SPKI DER 的 base64，非机密）**不得删除**：它把 ID 固定为 `cljlgpakghbofcdjbimchcmefdfnfdii`，换目录、换机器、从源码树加载都不变。旧版无 `key` 扩展迁移那一次仍需先移除旧条目，此后原地重载。
   - 便携 ZIP 用 `CivitaiFreeTool/` 单层根目录，内含 `CivitaiFreeToolWeb.exe`、`CivitaiFreeToolCLI.exe`、`CivitaiFreeToolMCP.exe`、`更新说明.md`、`使用说明.txt`、`chrome-extension/**`、`firefox-extension/**`；只放文件不放目录项，全部 deflate。CLI 与 MCP 不单独占顶层发布资产，但在便携 ZIP 里必须存在且与输入逐字节一致；缺了脚本直接失败。源码 ZIP 用 `git archive HEAD`（不加前缀）；`SHA256SUMS.txt` 为 5 行 `<64位哈希>␣␣<文件名>`、按文件名排序、CRLF、无 BOM。
8. `python scripts/release_github.py <版本> docs/releases/v<版本>.md --assets-dir <附件目录> --repo zuiyi233/CivitaiFreeTool --remote origin` 只发布完整、哈希匹配的附件：先草稿，上传并验证远端 SHA256/大小，全部通过后才公开。出错保持草稿，不把“建了 Release”当作完成。
9. `release_verified.py` 默认且只接受 `zuiyi233/CivitaiFreeTool`，并强制“发布目标与源码推送的仓库是同一个”；对不上或指向官方仓库会在取凭据之前中止。上游三形态（Standalone / Setup / Portable）必需清单不是本 fork 的默认发布契约。
10. 发布后逐项核对，别把“脚本退出 0”当成完成：Release 的 `tag/draft/published_at/target_commitish` 与资产数、远端重新下载的 `SHA256SUMS.txt` 与本地逐字节一致、目标仓库上这次提交的 Actions 是否真的跑过。**fork 的 push 事件不产生工作流运行**，要核对就 `gh workflow run tests --repo zuiyi233/CivitaiFreeTool --ref main` 手动触发一次；工作流只跑 `test_browser_bridge`，绿灯不等于全量门禁，全量仍是本机 `python -m pytest tests test_browser_bridge.py -q`，以实际输出为准。不能拿官方仓库的历史绿灯代替发布仓库的结果。

认证使用环境变量或 Git Credential Manager，认证信息不写日志、源码、清单或聊天。Firefox 包未签名，仅支持临时加载；永久安装需要 Mozilla 签名。

## 项目说明与首页

应用功能变化时同步维护根 README.md 与 docs/index.html；不要在首页叠加旧版本教程。历史细节放 CHANGELOG.md 和 docs/releases/。首页按功能合并上游兼容改进与本地参考图、资源库、ComfyUI、模型处置及扩展能力。首页截图由 scripts/capture_public_docs.cjs 使用隔离示例生成，不能发布用户模型、凭据和个人路径。docs/ 通过 fork 的 main 分支 GitHub Pages 发布；提交后核对 Pages 构建和线上内容。仅文档变更不重打或覆盖已发布的应用二进制附件。

本机发布目录遵循 `发布\v<版本号>`：`CivitaiFreeToolWeb-<版本号>.exe`、`CivitaiFreeTool-Windows-v<版本号>.zip`、`CivitaiFreeTool-ChromeExtension.zip`、`CivitaiFreeTool-FirefoxExtension.zip`、`CivitaiFreeTool-Source-v<版本号>.zip`、`SHA256SUMS.txt`。保留旧版本目录。
