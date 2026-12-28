# CivitaiFreeTool

<p align="center">
  <a href="https://zuiyi233.github.io/CivitaiFreeTool/">
    <img src="docs/assets/repository-cover.png" alt="CivitaiFreeTool — 模型收藏，从这里开始。下载、归档、反向解析与工作流分析。" width="100%">
  </a>
</p>

> 免费的 Civitai / HuggingFace 模型下载与本地模型管理工作台；本仓库是保留本地功能并同步上游兼容改进的 fork。

![Version](https://img.shields.io/badge/version-2.17.0-blue) ![Chrome](https://img.shields.io/badge/Chrome-2.11.1-green) ![Firefox](https://img.shields.io/badge/Firefox-1.9.3-orange) ![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey) ![CI](https://github.com/zuiyi233/CivitaiFreeTool/workflows/tests/badge.svg)

[下载最新版](https://github.com/zuiyi233/CivitaiFreeTool/releases/latest) · [v2.17.0](https://github.com/zuiyi233/CivitaiFreeTool/releases/tag/v2.17.0) · [更新日志](CHANGELOG.md) · [问题反馈](https://github.com/zuiyi233/CivitaiFreeTool/issues) · [Linux / macOS](LINUX.md) · [软件官网](https://zuiyi233.github.io/CivitaiFreeTool/)

## 当前工作台

**本地稳定轨：桌面 2.17.0 · Chrome 扩展 2.11.1 · Firefox 扩展 1.9.3。** 已吸收上游 v3.0.10–v3.0.29 的兼容改进，但不采用上游 3.0.29 版本号或三形态默认发布清单；上游逐版说明保留在 `docs/releases/`。

| 能力 | 当前功能 |
| --- | --- |
| 收集与归档 | 批量链接、任意 HTTP(S) 直链下载、新建下载对话框、抓取页面链接、拖放/导入导出链接、剪贴板监控、完成后关机/睡眠/休眠、单任务限速与速度曲线、断点续传、并发下载、SHA256 校验、多文件版本选择、自动分类与下载历史；下载管理支持按状态/失败原因/批次筛选、按类多选移除/归档与批量重试（大量 429 自动错峰放行），历史支持跨页多选与批量清理；资产真相账本区分“已校验/有文件/失败” |
| 图片归档 | 扩展 SAVE 单图/视频保存到 `<归档根目录或下载目录>/Images`，桌面端独立页展示保存位置、缩略图、提示词与模型信息，支持搜索、打开图片、在文件夹中显示与打开目录；保存成功提示真实落盘路径 |
| 模型管理 | 多目录扫描、瀑布流/方格/列表、收藏筛选、改名翻译、移动整理、更新检查/白名单/订阅；新版本只通知，不自动下载 |
| 关联发现与模型目录 | 从模型/合集/作者/图片页链接发现作者系列、合集与推荐资源（VAE 默认勾选），按底模白名单（Krea 2 / Anima / MOSS Image / Qwen 2.1 / MiniMax H3 及 Turbo 变体）生成下载计划；工作流模型落到 `Workflows` 子目录；本地模型目录记录发现与决策，支持稍后找回、关注同步、重新评估与找替代 |
| 空间与检索 | 存储中心按内容哈希预览跨目录重复副本，回收走系统回收站并可整批撤销；统一离线 FTS 覆盖模型提示词、媒体标签、工作流文本与下载失败原因，结果解释命中字段 |
| 工作流复现 | 工作流环境锁记录节点包/节点 class/模型版本与 SHA256；导入只做差异预览，哈希不符不静默替换；迁移包可选保存工作流文件 |
| 参考图库 | 收藏 C 站单图及生成元数据，两级集合、搜索/比例/底模/星标筛选、提示词与模型跳转；支持粘贴链接导入与按作者批量导入（分页抓取、NSFW 过滤、张数上限、后台作业与停止） |
| 资源库与 ComfyUI | 索引本地图片/视频和生成参数，查看队列、设备、历史与工作流就绪度；只读分析，不执行节点 |
| ComfyUI 选图 / LoRA | [图像选择器](comfyui_plugins/cft-image-picker/README.md)从参考图库/资源库选图；[LoRA 选择器](comfyui_plugins/cft-lora-picker/README.md)可视化搜索、多选和展开标准链 |
| 模型处置 | 持久标记永久买断（¥）与 Early Access 未解锁（E），扩展列表/徽章/弹层同步显示，EA 到期自动回落 |
| 工作流分析 | 解析 ComfyUI JSON/PNG、Forge/A1111 参数、提示词和模型引用；2D 连线与 3D 沙盘只读展示 |
| 扩展工作台 | 当前页/批量标签页提交、本机下载状态、侧栏、更新检查、完成通知、归档与参考图收藏；可接管浏览器 HTTP(S) 下载并交给桌面端直链下载（默认关闭），链接右键可「用 CivitaiFreeTool 下载此链接」；单图 SAVE 提示真实保存路径并支持点击定位；模型列表每张可见卡片显示下载状态徽章，底部聚合条可一键发送本页未下载；多模型标签页隐藏时停表、心跳只查过期模型；资源库按 80 条服务端分页 |
| AI 接入 | MCP、OpenAPI、SSE、CLI、webhook、Skill 与 HTTP；本机桥接、最小权限和显式确认边界 |
| 外观与性能 | 亮暗主题、字体回退、卡片外观、快捷键、四档性能、前后台降占用与缓存 |

上游同步还带入独立查重页、模型详情/分享、翻译协议扩展、提示词解析修复、响应式瀑布流、渲染与封面缓存、官网和更新检测降级等改进；本地参考图、ComfyUI、模型处置、扩展状态与归档能力均保留。

## 界面示例

截图使用隔离示例数据，不包含用户模型、账号、API Key 或真实任务。

![模型管理工作台](docs/screenshots/overview-models-v3-light.png)

![工作流分析](docs/screenshots/overview-workflow-v3-light.png)

![检查更新](docs/screenshots/overview-updates-v3-light.png)

## 快速开始（Windows）

1. 从 [fork Releases](https://github.com/zuiyi233/CivitaiFreeTool/releases) 下载版本号 EXE 或 Windows 便携 ZIP。
2. 解压到个人可写目录，运行 `CivitaiFreeToolWeb.exe`。默认启动软件窗口，失败才按兜底开关打开浏览器；也可在设置中改为浏览器启动。便携 ZIP 同目录带 `CivitaiFreeToolCLI.exe` 与 `CivitaiFreeToolMCP.exe`。
3. 设置下载目录、模型管理目录；如需要，在 C 站账户中申请 API Key 后填写。它不是使用本地模型管理的前提。
4. 粘贴 Civitai / HuggingFace / 任意 HTTP(S) 直链进行下载，或扫描已有模型。

**更新已有安装只替换 EXE，保留配置、任务、历史和缓存。** 软件信息默认存放在 EXE 旁，可在「设置 → 目录」迁移到个人目录；不要把配置目录当作临时文件删除。

### 隐私与 Key

- `user_config.json` 可能包含 API Key、翻译密钥或代理信息，**不要上传或分享**。
- 配置、任务/历史 JSON、模型文件和运行缓存不属于发布源码/便携包。
- 示例截图与测试使用虚构数据；提供日志前仍需脱敏。运行日志与 AI 调用耗时的字段契约见 `docs/ops-log.md`。
- 客户端访问 C 站使用账户权限，不绕过付费、Early Access、浏览等级或访问限制。

## Chrome / Firefox 扩展

Release 同时附带两款扩展 ZIP，`manifest.json` 在压缩包根目录。**扩展 ZIP 文件名固定不带版本号**：`CivitaiFreeTool-ChromeExtension.zip` / `CivitaiFreeTool-FirefoxExtension.zip`；版本看 Release tag 和包内 manifest。

- **Chrome / Edge 2.10.0**：首次把 Chrome 包解压到长期保留的固定位置，在 `chrome://extensions` 启用开发者模式后「加载已解压的扩展程序」。更新时覆盖同一目录，再点扩展卡片的「重新加载」，不必移除重加。
- **固定 ID/key**：`chrome-extension/manifest.json` 的 `key` 保留，扩展 ID 始终为 `cljlgpakghbofcdjbimchcmefdfnfdii`，换目录、换机器或从源码树加载都不变；旧版无 `key` 扩展迁移那一次仍需先移除旧条目。
- **Firefox 1.9.3**：当前包未签名，通过 `about:debugging` 临时加载；长期安装需要 Mozilla 签名，不宣称已签名永久扩展。
- 软件运行后，可发送当前模型页，或从当前/全部窗口勾选模型页批量发送；状态、更新检查、通知与归档能力以两款浏览器各自权限边界为准。

详细说明：[Chrome](chrome-extension/README.md) · [Firefox](firefox-extension/README.md) · [扩展状态契约](docs/extension-model-status.md) · [弹层信息架构](docs/extension-popup-ia.md)。

## 下载、整理与安全边界

- 多链接批量解析、任意 HTTP(S) 直链下载、断点续传、并发下载、暂停/重试；直链默认按扩展名分类到子目录，同名自动改名不覆盖；SHA256 校验，拒绝把 HTML 错误页面当成模型。
- 新建下载支持保存目录、Referer/Cookie/UA 与单任务限速；抓取页面链接按类型筛选；剪贴板监控默认关闭；完成后关机/睡眠/休眠为会话级 30 秒倒计时，可取消。
- 直链下载只对 Civitai 主机附带 API Key，不向任意站点泄露；跨主机重定向剥离 Authorization/Cookie/Referer。
- 显式 `fileId` 不退回第一项；多文件弹窗可见后才开始默认选择，取消不下载。
- 多目录扫描、关键词/底模/作者/状态/文件夹筛选、列宽调整及多种排序。
- 自定义改名、文件名 → C 站名称、文件名翻译；按手动分类、tags 或自定义规则整理。
- 移动模型连同 sidecar、预览图和 `images` 目录；冲突拒绝覆盖，历史路径同步更新。
- 校验不一致文件可手动关联来源，但真实/官方 SHA256 分别保留，关联不等于校验成功。
- 显示/排除文件夹只改变筛选，不移动或删除文件；删除媒体不连带共用工作流 JSON。

## 外观与快捷键

| 操作 | 行为 |
| --- | --- |
| Ctrl + 滚轮 | 全局界面缩放 |
| Alt + 滚轮（瀑布流） | 调整模型图片大小 |
| 图片查看器普通滚轮 | 缩放当前图片 |
| 按住放大后的图片拖动 | 移动查看位置 |
| 图片查看器空白处 / Escape | 关闭大图；有右键菜单时 Escape 先关闭菜单 |
| 双击窗口拖动区 | 最大化 / 还原 |

Mica / Mica Alt 是 Windows 原生**壁纸色调材质**，不透视其他窗口；失焦、系统关闭透明或高对比度时回退纯色。内置效果需要支持的 Windows 11。设置中的四档性能从完整动效到静态工作台；非前台降低背景占用，隐藏/最小化暂停视觉动效，下载照常运行。实际帧率取决于设备与 WebView。

## 源码运行与构建

Windows 使用 Python 3.12 与现有 `requirements.txt`：

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python main_web.py --window
# 默认桌面发布配置
.\.venv\Scripts\python -m pip install pyinstaller
.\.venv\Scripts\python -m PyInstaller -y CivitaiFreeToolWeb.spec
# CLI 客户端（stdlib-only）：与桌面端同版本构建
.\.venv\Scripts\python -m PyInstaller -y CivitaiFreeToolCLI.spec
# MCP 侧车：额外的 mcp / uvicorn / starlette 依赖
.\.venv\Scripts\python -m pip install -r requirements-mcp.txt
.\.venv\Scripts\python -m PyInstaller -y CivitaiFreeToolMCP.spec
```

`CivitaiFreeToolWeb-onedir.spec` 仅用于启动速度对比实验，不替换默认发布配置。原生辅助代码由 Windows 自带 .NET Framework C# 编译器构建；Linux/macOS 的源码运行与限制见 [LINUX.md](LINUX.md)，不声称其他平台已完成原生窗口复测。

## 测试、贡献与发布

- 后端/桥服务回归与隔离前端测试位于 `tests/`；需要真实窗口的改动另做原生检查。
- 改常量、端口、表名或事件名前先看[符号地图](docs/symbol-map.md)（摘要见 `AGENTS.md`）。生成器 `python scripts/symbol-map.py --write`，契约校验 `python scripts/symbol-map.py --verify`；提交钩子每台机器需安装一次 `git config core.hooksPath .githooks`。
- GitHub Actions 状态以实际运行结果为准；本地测试通过不等于远端 CI 已通过，官方仓库绿灯也不能代替 fork 结果。
- **六附件统一由 `python scripts/build_release_assets.py --version <版本> --assets-dir <目录>` 生成**：版本号 EXE、Windows 便携 ZIP、两款不带版本号的扩展 ZIP、源码 ZIP、SHA256SUMS.txt。脚本校验扩展版本/关键文件/逐字节内容、便携包同源、版本与提交绑定。
- 本 fork **只发布到 `zuiyi233/CivitaiFreeTool`**，不发布到官方仓库；完整流程见 [docs/RELEASING.md](docs/RELEASING.md)。

详细历史见 [CHANGELOG.md](CHANGELOG.md)，本地逐版说明见 `docs/releases/`。

## 反馈

[GitHub Issues](https://github.com/zuiyi233/CivitaiFreeTool/issues) · [作者 B 站](https://space.bilibili.com/273101122) · 粉丝群：909810278
