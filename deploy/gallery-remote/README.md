# CFT Gallery 远端采集节点部署

适用于 3 台独立公网 IP 的 Linux 服务器（Python 3.10+，仅标准库，无 pip 依赖）。agent 不监听任何公网端口，桌面端只通过 SSH 调用 CLI 与 rsync 拉取产物。

## 安装

```bash
sudo bash deploy/gallery-remote/install.sh
```

安装脚本会：

- 创建受限用户 `cft`（登录 shell 为 bash，便于本机用 SSH 密钥调用 CLI；请只允许密钥登录并禁用密码）及目录：
  - 程序：`/opt/cft-gallery/`
  - 数据：`/var/lib/cft-gallery/`（`queue.sqlite3`、`index.json`、`state.json`、`artifacts/`）
- 复制 `gallery_agent.py`、`gallery_agent_store.py`、`gallery_pipeline.py` 及 Gallery 依赖闭包（`gallery_archive.py`、`gallery_download.py`、`civitai_api.py`、`http_retry.py`、`image_gallery.py`、`comfy_metadata.py`、`example_media.py`）
- 生成 `/opt/cft-gallery/config.json`，属主 `cft:cft`，权限强制 `600`
- 安装 `cft-gallery.service` 并设置开机自启；`api_key` 为空时只 enable 不启动
- 创建 `/usr/local/bin/cft-gallery` 与 `/usr/local/bin/cft-gallery-agent`

升级时重新执行 `install.sh` 即可：会替换 `/opt/cft-gallery/` 程序文件，保留已有 `config.json` 与 `/var/lib/cft-gallery/` 数据。

## 配置

编辑 `/opt/cft-gallery/config.json`，至少填写 `server_id`（如 `srv-a`）和 `api_key`。默认合规参数：

- `gallery_download_connections`：64（每台独立连接预算）
- `gallery_download_workers`：24（条目并发）
- `gallery_meta_workers`：4（元数据并发）
- `gallery_download_workers` / connections / meta 均会在管线内钳制到允许区间
- `min_free_gb`：200（磁盘剩余低于此值暂停认领新任务）

`config.json` 权限必须保持 `600`，不要写入仓库或同步到桌面端。完成后：

```bash
systemctl start cft-gallery
systemctl status cft-gallery --no-pager
journalctl -u cft-gallery -f
```

## CLI（通过 SSH 调用）

```bash
# 提交任务（stdin JSON 数组或 {"tasks":[...]}）
ssh cft@SERVER 'cft-gallery submit --json -' < tasks.json

# 查看状态
ssh cft@SERVER 'cft-gallery status --json'

# 查看产物摘要（--verify 会额外逐文件校验 sha256）
ssh cft@SERVER 'cft-gallery artifacts --json'

# 取消当前任务并清空 pending 队列
ssh cft@SERVER 'cft-gallery cancel --json'
```

状态机：`pending → running → done`；失败按指数退避回 `pending`，尝试次数耗尽转 `failed`；`done` 重复提交幂等忽略，`failed/cancelled` 重新提交会重置为 `pending`。取消不写 manifest，并清理 `.tmp` / `.tmp.segN`。

## 产物目录

```
/var/lib/cft-gallery/artifacts/<mid>_<vid>/
  bundle.json
  m<mid>_v<vid>_gallery.json
  m<mid>_v<vid>_gallery_001.jpg
  m<mid>_v<vid>_gallery_002.mp4
```

`bundle.json`：`{contract_version, source, server_id, model_id, version_id, manifest, site_base, created_at, files: [{name, size, sha256}]}`（契约版本 `contract_version = 1`，完整字段与来源字段见 `docs/gallery-remote-artifact-contract.md`）。拉取端按 `bundle.json` 逐文件校验大小与 sha256；`bundle.json` 不回传到桌面 manifest。

## 安全与合规

- 服务器零公网入站端口；SSH 建议仅密钥登录、禁用密码；不要安装/开放任何 HTTP 监听
- API Key 只存在于本地 `config.json`（600），日志/状态/错误信息会脱敏
- 只接受数字 `model_id/version_id`，文件名由 `gallery_archive.gallery_filename` 生成
- 只对 `image.civitai.com` 归一化静态 URL 走 Range；429/5xx 按 `http_retry` 退避并尊重 `Retry-After`
- 图片超 20MB 降级显示档，仍超限失败；视频超 100MB 直接失败
- 取消/任务级失败不保留 manifest；产物目录只增不删
