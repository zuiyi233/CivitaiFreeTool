# 按模型分组落点契约（route_model_group）

> **⚠️ 窝内又压了一层（2026-10-29）**：示例媒体从 `<主干>.images/` 子目录搬进窝根，改名
> `<主干>_image_NN.jpg` / `<主干>_video_NN.mp4`。本文的形状示例已按新落点改写；**存量 `.images/`
> 目录不搬家**，读取侧两种形状一起认。判据与验收见 docs/example-media-flatten-contract.md。
> 分组本身（`<类型key>\<模型窝>\<文件>`）一字未动。

> 状态：已实施（两层压平形状）。起因是 2026-10-27 的实战调演：C 站模型 2947136「鲸鱼娘-DeepSeek Whalegirl」
> 一个模型挂 7 个版本（底座 MOSS Image / Anima / Krea 2 / Qwen 2.1，风格「鲸鱼娘」「年轻鲸鱼娘」），
> 每个版本恰好 1 个权重文件。按当时的分流，7 次下载会在 `models\loras\` 下产生 7 个互不相干的平行目录，
> 同一个模型被摊平进整个 loras 库；用户实际的手工库（`loras\Anima\`、`loras\Krea2-风格\`、`loras\moss加速\`）
> 是成组的。
>
> 同日第一次落地成了**三层**（`loras\<模型名>\<文件名主干>\<文件>`），用户当场否掉：
> 「双重包装的一个格式，它就非常的麻烦……图片我甚至得再点击一次，它并不和模型放在一起」。
> 本契约现在锁的是**两层**形状，只改**落点形状**，不改任何下载判定、防重复、校验与能力协商。

## 1. 目标与非目标

### 1.1 目标

1. 分流落点是「一个模型一个窝」，**窝内不再按文件套目录**：权重与它的附属文件同窝同级。
2. 附属产物（`.civitai.info` / `.json` / 封面 / `_评论.txt` / 示例帧 `<主干>_image_NN.*`、
   `<主干>_video_NN.*`（存量库里的 `<名>.images/` 目录仍按旧形状读） / 扩展写的 `example.json`、
   `评论.txt`、`模型名.txt`）继续跟着**各自的文件**走，并且**点一次模型就能看到图**。
3. 两个版本恰好用了同一个文件名时**谁也不覆盖谁**：唯一性守卫（§2.1）。
4. 中文/长名不再撞 Windows 路径上限：总长度守卫，收缩顺序确定、可解释。
5. 判定语义一个字都不动：safetensors 头 > C 站 `model.type` > 文件类型 > 底座兜底，
   判不出照样不分流，`<类型key>` 目录不存在照样不新建。
6. 选择权交给用户：`route_model_group` 开关，关掉即逐字退回「一文件一目录」的旧形状。

### 1.2 非目标

- 不按 `baseModel`（模型种类）分窝。底座信息已经由 C 站作者写进文件名主干。
- 不改多文件选择（`multi_file_download`）、不改 SHA256 校验、不改 bundle 令牌的签发/校验/撤销规则。
- 不静默下载、不覆盖已有文件、不删除任何目录。
- 搬家（§7）只做**同一批 2.9.0 三层窝的压平**，不重排用户的其他库、不接管「模型管理 → 整理」。

## 2. 落点形状

```
关分组（旧形状，逐字保留）：<comfyui_models_root>\<类型key>\<文件名主干>\<文件名>.safetensors
开分组（本契约）        ：<comfyui_models_root>\<类型key>\<模型名>\<文件名>.safetensors
```

以调演模型为例（`route_by_type` 开、`route_model_group` 开）：

```
models\loras\鲸鱼娘-DeepSeek Whalegirl\Anima-年轻鲸鱼娘.safetensors
models\loras\鲸鱼娘-DeepSeek Whalegirl\Anima-年轻鲸鱼娘.civitai.info
models\loras\鲸鱼娘-DeepSeek Whalegirl\Anima-年轻鲸鱼娘.preview.png
models\loras\鲸鱼娘-DeepSeek Whalegirl\Anima-年轻鲸鱼娘_image_01.jpg
models\loras\鲸鱼娘-DeepSeek Whalegirl\moss-鲸鱼娘.safetensors
…（7 个版本 = 1 个模型窝 + 7 组同名主干的附属文件，全在同一层）
```

- 模型窝段 = `bundle_name_for(model_obj["name"], "", max_bytes=80)`；拿不到模型名（老数据、只有版本载荷）
  → **退回不分流**，不编造段名。
- 窝内文件名 = 现有 `model_naming.download_name` 的结果，规则逐字不变（本契约不碰文件名）。
- ComfyUI 下拉里显示成 `鲸鱼娘-DeepSeek Whalegirl\Anima-年轻鲸鱼娘.safetensors`——一窝一行，
  比三层形状少一次点击，这是成组的代价，已知并接受。

### 2.1 唯一性守卫（窝内撞名才多一层）

权重文件名本身**不允许**由分流改写成 `_v2` 这种后缀（那是 `model_naming` 的事），所以撞名时
唯一能动的是「要不要给它套一层目录」。判据只看窝内一层、只翻 `<权重主干>` 相关的那几个名字
（`<主干><扩展名>`、`<主干>.civitai.info`、`<主干>.json`、`<主干>.preview.{png,jpg,webp}`、
`<主干>_评论.txt`、`<主干>_image_NN.*` / `<主干>_video_NN.*` 这些摊平的示例帧，以及存量
`<主干>.images/`），绝不递归扫盘：

示例帧也算占位：帧文件没有 `versionId` 可判「是不是同一版」，同主干的两个版本都往窝里写
`<主干>_image_01.jpg` 会互相覆盖，所以一律当占位、让守卫去开单独一层。

| 窝里 `<主干>` 相关名字的现状 | 落点 |
|---|---|
| 一个都没有，窝里也没有「模型级共享名」的附属文件 | 平铺进窝 |
| 侧车（`.civitai.info` / `.json`）登记的 `versionId` == 本次 | 平铺（「已存在就跳过、不重下」照旧生效）|
| 侧车登记的是**别的版本** | 退回 `<窝>\<主干>_<版本名>\`（终局，不再比字节） |
| 没侧车，但权重在，且字节数 == `sizeKB × 1024` | 平铺（关了「生成元数据」的用户照旧跳过）|
| 没侧车、字节数不等、或 C 站没给 `sizeKB` | 退回 `<窝>\<主干>_<版本名>\` |
| 本次连 `versionId` 都不知道（离线/老载荷）| 只能靠字节数那一行，判不出来就退回多一层 |
| 主干名字全空，但窝里躺着 `评论.txt` / `example.json` / `<模型名>.txt` | 退回 `<窝>\<主干>_<版本名>\` |

最后那行为**扩展归档通道**而设：它写进令牌目录的这三份附属文件**不带权重主干**（名字是整个模型共用
一个），而评论与提示词样例是**按版本**抓的。三层形状里每版都有自己的目录，所以从没撞过；
压平后第二个版本平铺进去就会把第一版那三份覆盖掉。桌面端自己写的对应物是 `<主干>_评论.txt`，
天生带主干，不参与这条判定。反过来，只要主干侧车或字节数能证明窝里那份就是**本次这个版本**，
仍然平铺——不然同版本重归档会凭空多出第二份权重。

**侧车的判决是终局的，字节数不许翻案。** 字节数那一行只在「一个版本都读不出来」时才走：
2026-10-28 真机踩到模型 1333749「Add Detail - Slider」——SDXL 与 Pony 两个版本的权重**同名且同大小**
（`Add_Details_v1.2.safetensors`，两份都是 5448608 字节，实际连内容都一样）。当时字节数兜底排在
侧车之后，于是第二版被判成「已经在窝里了」，响应 `skipped=exists`、一个字节都不下：用户以为拿到
的是 Pony，手里其实是 SDXL。现在侧车登记的是别的 `versionId` 就直接另开一层，不再看大小。

- 多出来的那一层目录名带**版本名**（`bundle_name_for(文件名主干, 版本名)`），所以 v1 与 v2 同名时
  各自得到 `model_v1`、`model_v2`，不会互相顶掉。
- 判据是「证明是同一版本才平铺」，**未知一律当占位**：宁可多一层目录，也不覆盖来源不明的文件。
- 归属守卫（§3）先跑，所以「别的模型占着这个窝名」不会被误读成「别的版本占着这个文件名」。

## 3. 归属守卫（同名的两个模型不许共用一个窝）

`model_routing` 只看「目录名合不合法、父目录在不在」，不看「这个窝是谁的」。而 `bundle_name_for`
的截断会把两个不同模型算成同一个窝名（≤80 字节时连哈希都不加）。规则：

1. 目标模型窝**不存在** → 直接当本模型的窝（`<类型key>` 已存在才允许建，照旧绝不新建类型目录）。
2. 目标模型窝**已存在** → 读窝内一层（不递归深扫，最多翻 16 个侧车）的 `.civitai.info` / `.json`
   取 `modelId`：
   - `modelId` 与本次相同，或窝内根本没有侧车（空窝、用户手建的空目录）→ 复用。
   - 侧车指向**别的** `modelId` → 窝名追加 `_<modelId>` 再走一次合法性与长度校验。
3. 追加后仍撞名 → 判「不分流」，落回现有目录，原因文案写清楚。**绝不动已有文件。**

> 压平之后这条守卫才**真的开始工作**：三层形状里侧车躺在文件目录里，窝内一层根本没有可读的
> 侧车，归属判定实际拿不到 modelId。

## 4. 长度守卫

1. 先算 `os.path.join(root, 类型key, 模型段, 文件名)` 的字符数；`<= 259` 直接用。
2. 超了按 `_ROUTE_BUDGETS = ((80,140), (80,96), (48,64), (24,24))` 成对收缩（窝段, 文件段）：
   文件段只有在撞名那一支才用得上，平铺时它根本不存在；每次收缩都保留 `_cheap_hash8` 后缀，
   保证同前缀的不同模型不会并成同一个目录。
3. 收缩到下限仍超限 → 不分流，`route_reason` 写
   「未分流：落点路径过长（ComfyUI models 根目录太深或模型名过长），保持现有落盘」。
4. 少了一层目录后，同一个模型名在同样的根目录下比三层多约 40 字符余量，长名模型更容易分流成功。

## 5. 配置与开关

| 键 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `route_model_group` | bool | `True` | 开=类型目录下再分一层模型窝，权重与附属文件同窝同级；关=一文件一目录 |
| `route_by_type` | bool | `False`（不变） | 总开关，关掉时 `route_model_group` 无意义 |
| `comfyui_models_root` | path | `""`（不变） | 空/不存在 = 不分流 |

- 三个键都已在自动化白名单里（`browser_bridge.AUTOMATION_CONFIG_KEYS`），AI 可读写，形状与旧键一致。
- 生效条件：`route_by_type` 开 **且** `route_model_group` 开 **且** 拿得到 `model_obj["name"]`。
- 设置页要能看见、能选；下载管理里每一行的 `route_reason` 要如实说出落点形状，撞名退回多一层时
  原因里带上「窝内 X 是别的版本的，这一份单独放 loras\Y\Z」。

## 6. 已知交互

1. **模型管理 → 整理（`model_manager.organize_model`）是逐文件搬**，会把一个模型的多个版本拆进
   `<tdir>/<baseModel>/<tagsCat>/` 这种另一套层级里，留下半空的模型窝。它本来就是用户显式发起的
   重排动作，本契约不接管。
2. **重命名为 C 站名**（`rename_to_civitai`）在 `download_name_mode=civitai/chinese` 下会把两个版本
   算成同一个文件名。压平后这类撞名由 §2.1 守卫接住（各得一层目录），不再互相覆盖侧车。
3. **删除永远只删权重 + 同名侧车，绝不删目录**（`rm_file` / `mm_dedupe_delete` / `lib_delete` 已核对），
   所以两个版本同处一窝时不会互相同归于尽；`_remove_empty_dirs` 只在窝真的空了才收掉窝，
   类型目录（`models_root` 的直接子目录）永不删。
4. **多文件版本的单令牌妥协**（`webui.py` 里「一次响应只能带一个令牌」）行为不变：附属产物写的
   就是令牌指向的那个目录，压平后就是模型窝——同窝同级的文件靠各自的主干区分。

## 7. 存量搬家（一次性，先预览再动）

2.9.0 三层形状已经在这台机器上落了 7 个版本（`Impact Flow v2`、`Motion-Speed-MMH3-SLIDER` 等）。
搬家规则与 §2 一致，且必须可核对、可回退：

1. **只动 `<类型key>\<模型窝>\<文件段>\<文件>` 这一种形状**：文件段目录里只有「同一个主干」的
   权重与附属文件时，整批上移一层进窝。
2. 上移前按 §2.1 判窝内是否已有同主干的东西：有就不动（保持原层级），把冲突如实列进预览。
3. 窝名如果与别的 `modelId` 冲突，沿用 §3 的追加规则；搬家不重命名任何**已有**文件。
4. `*.images/` 目录跟着自己的主干一起上移；摊平后的示例帧本来就与权重同目录，跟着权重一起走。
   空掉的文件段目录才删，非空的一律留着。
5. 移动只用「同卷 rename」，失败就整批停手并报告；不复制、不删除任何权重字节。
6. 预览先行：逐条 `旧路径 → 新路径`，标明不动项与原因，**用户确认后才执行**。

## 8. 安全约束（逐条不许松动）

- 目录名的每一段都过 `is_safe_segment`：分隔符、`.`/`..`、盘符、UNC、Windows 保留设备名、不可见字符、
  控制字符一律拒绝；拒绝而不是就地改写，避免桌面与扩展算出不同目录。
- 校验只有一个口（`model_routing._child_dir_under_type`）：`resolve_dest_dir`（关分组）、
  `resolve_nest_dir`（开分组的窝）、`resolve_grouped_dest_dir`（撞名时的窝内一层）都走它，
  containment 兜底（`commonpath` + `dirname` 双检）对每一段同样适用。
- `<类型key>` 目录不存在绝不新建（未注册目录 ComfyUI 扫不到，只会变垃圾目录）。
- 归属与撞名守卫都只**读**侧车元数据，绝不写标记文件、绝不改名已有内容。
- 分流与 bundle 令牌必须成对：发不出令牌就当场收回分流决定，本体与附属文件不许分家。
- 不因为成组就多下载任何东西：下载集合仍由 `multi_file_download` 与显式 `fileId` 决定。
- 预测口（`automation_api._plan_payload`）与预检口（`_preflight_dest`）必须调同一个
  `_route_dest_dir`，否则 AI 会按旧路径重复下载（2026-10-27 踩过的洞）。

## 9. Roadmap / 阶段表

| # | 中文 | English | 状态 |
|---|---|---|---|
| 1 | 落点形状改为「模型窝 + 文件目录」，含归属与长度守卫 | Three-level destination: model folder + per-file folder, with ownership and path-length guards | 完成（后被 §1.1 推翻）|
| 2 | 配置键 `route_model_group` + 设置页开关 + 如实的原因文案 | Config key, settings toggle, honest `route_reason` copy | 完成 |
| 3 | 更新分流/路由/归档/自动化测试断言，补分组、同名、超长用例 | Update routing/archive/automation assertions; add grouping, name-clash and long-path cases | 完成 |
| 4 | 全量 pytest + 扩展 .cjs 回归 + 真机实测 2947136 的 7 个版本 | Full pytest + extension CJS suites + live drill on model 2947136 | 完成（5 版本真机下载 + ComfyUI 下拉可见）|
| 5 | 阶段二：整模型其他版本补成可勾选行，一次发送全部版本 | Phase 2: surface sibling versions as selectable rows, submit them in one batch | 完成（代码 + 纯逻辑用例）；真机加载扩展未验 |
| 6 | 落点压平成两层 + 唯一性守卫（§2.1），附属文件与权重同窝同级 | Flatten to two levels with a per-nest uniqueness guard; sidecars sit next to the weight | 完成（代码 + 测试）|
| 7 | 存量三层窝搬家（预览 → 确认 → 移动 → 复验 ComfyUI） | Migrate the existing three-level nests after a preview | 进行中 |

## 10. 验收判据

1. 关掉 `route_model_group`：落点逐字等于旧形状，旧断言全绿。
2. 打开：一个模型的多个版本落进同一个 `loras\鲸鱼娘-DeepSeek Whalegirl\`，**窝内一层**就能看到
   每个版本的 `.safetensors` / `.civitai.info` / 封面 / `_评论.txt` / 示例帧
   （`<主干>_image_NN.*`、`<主干>_video_NN.*`）。
3. 两个版本用同一个文件名时：先到的平铺，后到的拿到 `<主干>_<版本名>\`，两边的权重与侧车都还在原处。
4. 同版本重下：仍然平铺并「已存在就跳过」，不产生第二份、也不多一层。
5. 两个不同 `modelId` 但同名的模型不会共用一个窝（归属守卫生效并有原因文案）。
6. `comfyui_models_root` 很深、模型名很长时：要么收缩成功、要么明确不分流，绝不出现 `OSError` 级别的静默失败。
7. ComfyUI 侧真能扫到（LoraLoader 下拉出现 `模型名\文件` 条目），不是只在软件自认为落对了。
8. 搬家后：`<类型key>\<模型窝>` 下面不再有「与窝同名的空文件段目录」，`LoraLoader` 条目数不减，
   本地资源库与 `cft_resolve_model` 仍解析得到同一个版本。

> 2026-10-28 状态：判据 1–6 由自动化用例覆盖（`tests/test_download_routing.py`、
> `tests/test_model_routing.py::NestResolveTests`、`tests/test_download_preflight.py`、
> `test_browser_bridge.py`；全量 Python 1875 passed / 7 skipped / 452 subtests）。
> 判据 7 的三层形状已在真机验过（模型 2985458 / 3011574 / 2947136 五版本全下载 +
> ComfyUI `LoraLoader` 可见）；**压平成两层后的真机复验与搬家（判据 8）见 `docs/releases/v2.9.0.md`**。
