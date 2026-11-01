# 示例媒体摊平进窝根 + 视频底模四项修复 — 契约（v1，已实施）

> 状态：**已实施**（2026-10-29）。起因是 2026-10-29 真机下载验收（模型 1431085 `Pixel Art Animation (Birdman Style) I Wan 2.1 I2V LoRa v1.5`）暴露的两条：示例图仍埋在 `<主干>.images/` 子目录里，以及「底模是 Wan 2.1 却没按视频底模处理」。
> 本文件是这批改动的唯一事实源；`docs/media-gallery-contract.md` 与 `docs/route-model-group-contract.md` 里与本文冲突的落点形状，以本文为准（那两份是当时的留档，本文顶部有勘误指引）。
>
> **与用户决策的两处偏离**（用户 2026-10-29 明确指示）：
> 1. **不搬家**——§6 的存量迁移不执行。存量 `<主干>.images/` 目录原样留在盘上，读取侧新旧两种形状一起认，同序号新形状优先。
> 2. 摊平后新增一条硬要求：`example_media.collect()` 必须继续收老目录里的帧，否则「图在盘上但详情看不见」会比摊平前更糟。这条已有单测锁。

## 0. 实测证据（先立判据，再动代码）

| 观测 | 事实 | 出处 |
|---|---|---|
| 侧车里 9 个示例**全部** `type: "video"` | 是 | `birdmanstyleanimationwanlora.civitai.info` 的 `images[]`，逐条核过 |
| 盘上只有 3 个 mp4 + 5 个 jpg | 是 | `<主干>.images/` 实测 |
| 6 条视频被静默丢弃 | 是 | `max_images_per_model=5`（`config.py:33`）+ `_VIDEO_LIMIT_PER_MODEL=3`（`webui.py:69`）两道闸，`take_still()` 用完配额就直接不进清单（`webui.py:409-417`），结果里没有任何 total/skipped |
| `cft_describe_model` 的 `images[].path` 是空串 | 是 | `ai_tools.py:527` 只读 `c.get("local_path")`；而视频项在 `webui.py:3349-3353` 只发 `url/local/poster/orig_url`，从不带 `local_path`（只有静帧分支 `webui.py:3299`/`3320` 带） |
| 远程 `.mp4` 被当图片条目返回 | 是 | 同上，第 4 项是 `https://image.civitai.com/.../original=true/68089393.mp4` |
| 库记录 `base_model` 为空 | 是 | `/api/model/status` 的 `local.base_model = ""`，而侧车 `baseModel = "Wan Video 14B i2v 480p"` |

**结论**：摊平是**改契约**（`.images` 是 30+ 处消费的归属锚点）；后四条是**真缺陷**，无论摊不摊都要修。

## 1. 决策一：示例媒体落窝根，命名带主干前缀

新形状（替代 `docs/route-model-group-contract.md` 里 `<名>.images` 那一层）：

```
<models_root>\<类型key>\<模型窝>\
    <主干>.safetensors
    <主干>.civitai.info
    <主干>.json
    <主干>_评论.txt
    <主干>_image_01.jpg      ← 原 <主干>.images/image_01.jpg
    <主干>_video_01.mp4      ← 原 <主干>.images/video_01.mp4
```

为什么必须带 `<主干>_` 前缀，不能沿用裸 `image_NN.jpg`：

1. `model_manager._SIDE_EXTS`（`model_manager.py:21-27`）把**全部 IMAGE_EXTS** 算作附属扩展名，`find_cover`（`:169-177`）又按 `<主干>.jpg` 这类同目录图片找封面。裸名 `image_01.jpg` 落进窝里之后**无法归属到某个权重**，一窝多版本时必然互抢。
2. 帧身份仍然只靠序号：`image_NN` ↔ `video_NN` 同序号是「本地优先取用」的唯一依据（`media-gallery-contract` §73、`_frame_slot`、`_find_local_poster/_find_local_video`）。所以前缀只加在**头部**，`image_%02d` / `video_%02d` 尾部格式一字不改。

由此产生的**必须同步改**的判据：

- `webui._frame_slot`（`webui.py:149-156`）：`re.match(r"image_(\d+)[.]")` 是**左锚定**，加前缀后全部失配 → 改 `re.search`，并要求前缀段以 `_` 结尾（`(^|_)image_(\d+)[.]`），防止 `myimage_01.jpg` 被误认成 1 号帧。
- `vision_api._video_index`（`vision_api.py:369-374`）已经是 `re.search(r"video_(\d+)")`，只需补同样的边界。
- `webui._local_video_file`（`webui.py:180-182`）：`os.path.join(base + ".images", "video_%02d%s")` → `os.path.dirname(base) + "/" + stem + "_video_%02d%s"`。`_find_local_video`（`:185`）、`_images_fill_targets`（`:404/424/431/454`）、`_ensure_local_videos`（`:295-324`）、`_fill_examples_now`（`:3779-3793`）、`_start_images_autofill`（`:3817-3845`）、`download_all_images`（`:3672-3704`）、`save_model_video_poster`（`:3706-3775`）同一口径改，**目录参数一并去掉**（不再 `makedirs`）。
- `image_gallery.py:189-199` 的 junction/realpath「同层」守卫：原来靠「目标必须在 `<主干>.images` 里」把重解析点挡掉，摊平后守卫改成「目标目录 == 权重所在目录 且 文件名以 `<主干>_image_` / `<主干>_video_` 开头」，**不得**降级成只查扩展名。
- 归属/回收链路：`model_archive.py:19/113-118/415-428`、`model_integrity.py:426-428/456-458/745-759`、`model_deps.py:190`、`model_manager.py:181-206/242/259-260/466-472`、`media_library.py:26/555-560`、`media_cache.py:72-114/146-149` 现在全用 `endswith(".images")` 判定，摊平后这些判据**同时保留**（读存量）并**新增**前缀匹配（读新形状）。
- 总路径预算（`webui.py:7506-7509`）：按新形状重算。新形状比旧的短 1 个分隔符，但前缀让文件名长 1 字符，净变化≈0，预算函数不能沿用旧常量。
- 文案与契约：`model_routing.py:485-488`、`ai_contract.py:332`、`automation_api.py:470`、`config.py:81`、`web/app.js` 与 `web/app-backup.js` 的界面文案、`docs/media-gallery-contract.md` §1.2/§1.5/§1.6。

**明确不做**：不给「一窝多版本」再造子目录来区分示例帧——前缀已经足够，且 `resolve_grouped_dest_dir` 只在**撞名**时才开一层（`model_routing.py:495-505`），摊平不得改变这条。

## 2. 决策二：type/path 传递链（真缺陷，先修）

1. `webui.py:3349` 视频项补 `local_path`（本地已落盘时给绝对路径，未落盘给 `""`），静帧远程项同规则；`ai_tools.py:527` 的 `path` 因此自然非空。
2. 侧车已有的 `type: "video"` 必须**贯穿到读取端**：`get_model_detail`、`get_covers_multi`、`vision_api` 三处不再只按文件名/扩展名猜，而是 `info.type` 优先、扩展名兜底（判据入口仍唯一：`reverse_parse.is_video_image_entry`，见 `media-gallery-contract` §0）。
3. 远程 `.mp4` 一律不再作为「图片条目」出现在任何 `images[]`/`covers[]` 里；没有本地首帧时给 `poster: ""` + `type: "video"`，由前端决定占位。
4. 摊平之后 `<主干>_video_NN.mp4` 自带主干归属，`<主干>_image_NN.jpg` 是它自己的 poster——`_frame_slot` 认领规则（`media-gallery-contract` §「image_XX.jpg 归那条视频自己」）逐字保留。

## 3. 决策三：视频全下 + 截断必须上报

- 新增配置 `video_limit_per_model`（默认 `0` = 不限），`_VIDEO_LIMIT_PER_MODEL=3` 降级为「配置缺失时的兜底常量」；`images_dir_autofill`/`max_images_per_model` 语义不变。
- 磁盘余量闸 `_fill_free_space_ok`（`webui.py:515-524`）与单条体积/截止闸**一律保留**——「全下」不等于「不管磁盘」。
- 收尾结果与任务行必须报三件事：`total`（侧车里有多少项）、`fetched`（本次落了几张/几条）、`skipped[]`（每条被跳过的原因：配额 / 余量 / 体积超限 / 取帧不可用）。静默吞条目是当前最大的问题，不是上限本身。
- `examples`/`video` 两个 postprocess 阶段（`webui.py:161`、`:1040-1066`）都带上这份统计，`cft_verify_model`/`cft_list_tasks` 透传。

## 4. 决策四：底模归一化并补齐字段

- 新增底模家族表（唯一事实源，建议放 `model_routing.py` 或新建 `base_models.py`）：`Wan Video 14B i2v 480p` → `wan2.1`；同族其它写法（`wan2.1_14b`、`Wan2.1-T2V-14B`…）收敛到同一个 key。首批至少覆盖 wan2.1 / wan2.2 / flux.1 / illu / pony / sd1.5 / sdxl / hunyuan / ltx / higgfiction / qwen-image / minimax-h3。
- 字段：`base_model_raw`（C 站原文，一字不改）+ `base_model_family`（归一 key）并存，两者都写进侧车、history 与库行；**筛选/同底模比较用 family，展示用 raw**。
- 修 `history_assets` 落库丢 `base_model` 这条：现在 `local.base_model` 是空串，导致更新检查的同底模比较（`mm_check_updates` 规则）与底模筛选双双失效。落库点必须从侧车 `baseModel` 补，读不到才留空。
- 边界：归一化**不改变落点目录**（2026-10-28 已定「按模型分窝但不按底模分」）。

## 5. 决策五：modelspec 元数据头（默认关，哈希双记录）

**硬冲突，先说清**：safetensors 的头就是文件字节的一部分。往里写 `modelspec.*` 会改变 SHA256，而这条 SHA256 现在被三处当身份用——下载校验（`expected_sha256`/`actual_sha256`）、扩展端哈希级去重、更新影响分析与回滚。所以：

- 配置 `modelspec_inject` **默认 False**；只有用户显式开启才写头。
- 写头前后各算一次 SHA256，把 `original_sha256`（C 站档）与 `local_sha256`（改头后）同时记进侧车与 history；`verify` 按 `annotated` 标记选基准，**绝不**把「改过头」报成校验失败，也绝不拿 `local_sha256` 去比 C 站档。
- **锚必须写进文件头**（`modelspec.original_sha256`），不能只留在侧车里：`model_manager.find_info_file`
  优先返回 `.civitai.info`（C 站原文，没有我们的键），只登记 `<名>.json` 的话校验侧读不到，
  照样把自家改写判成损坏。读侧入口是 `modelspec_meta.annotation_of()`，
  `model_integrity.inspect_file` 用它把状态给成 `match_modelspec` + `sha256_modelspec_annotated`（info），
  并**不再挂 `redownload`/`recycle` 动作**——那两个按钮会把好文件诱导进回收站。
  头部那枚值必须和侧车声明对得上才认（伪造 `modelspec.original_sha256` 仍判 mismatch）。
- **只在真要改字节时盖章，且已有记录绝不覆盖**：第二次改写若按当下文件重算，登记的就成了
  「第一次改完的产物」，C 站身份当场失真。spec 没带来任何新键时不动文件、也不写锚。
- 扩展端哈希级去重与更新回滚读的是 `original_sha256`：`example.json` 里的 `fileInfo.hashes` 来自
  C 站页面数据、不是盘上实算，所以扩展侧不需要改；已写进
  `docs/extension-model-status.md` §3 末尾的「与 modelspec 注入的关系」。
- 写入实现走「读头 → 合并 JSON → 原子重写」，失败必须回滚成原字节；`.tmp` 独占创建沿用 `image_gallery.open_exclusive_tmp` 的思路，不新造一套。
- 键：`modelspec.title` / `modelspec.architecture`（按底模家族推，如 `lora-dit-wan`）/ `modelspec.author` / `modelspec.trigger_words`，另写 Forge/A1111 读的 `ss_base_model_version`、`ss_training_files` 兼容键。**不猜**：底模家族推不出架构时只写 title/author，不编 architecture。

## 6. 存量搬家（用户决定：不做）

2026-10-29 用户明确「已经下载的就不用搬家了，他们也是能用的」。本节保留为**未执行**的设计记录，
将来要搬时按这条流程走；当前的替代约束是：

1. 读取侧必须**同时**认新旧两种形状，同序号新形状优先（`example_media.collect()` 一处实现，
   已有单测锁「老目录里的帧仍能在详情里看见」）。
2. 写入侧**绝不**再新建 `<主干>.images/`；给一个已有老目录的模型补帧时，新帧落窝里，
   老帧留在原处，两者按序号合并，不重复出图。
3. 改名/移动/归档/清理四条链路都必须把「老目录」和「新帧」一起带走，否则模型换了窝而图留在原地。
4. **补帧的「已存在即跳过」也要认老形状**（`_images_fill_targets` 先问盘上有没有、再谈配额）：
   只按窝根找文件的话，每次打开详情都把同一批示例图按新形状重下一份——白烧 CDN，窝里还留下
   新旧两份重复文件。老形状那份按 `image_NN` ↔ 槽位序号对齐，判「可用」的门槛与执行侧同口径
   （静帧 >0B、原片 >1KB），所以半条截断的旧 mp4 仍然会重下；旧首帧是纯色黑场时放行重取，
   否则历史黑帧永远修不好。已在盘上的那些**不占** `max_images_per_model` 的额度。
   账面新增 `ready_stills` / `ready_videos`，与 `kept_*`、`dropped_*` 三本账分列，前端进度行如实写出来。

（历史流程留档：先只读预览 → 经 `/api/automation/move` 逐段执行 → 复跑预览 0 可搬判幂等；
`1aca2d7` 那次压平就是用这条搬的 7 段 991.9 MB。）

## 7. 验收判据

- Python 全量：HEAD（`96a7951`）实测 **1831 通过 / 7 跳过 / 452 子用例**、收集 1835 项；本批收尾
  **1923 通过 / 8 跳过 / 452 子用例**、收集 1928 项（新增 `test_example_media.py`、
  `test_modelspec_meta.py` 两个契约文件与 20 个回归锁）。只许涨不许跌，数字要对账：
  8 个跳过里 3 个是 `ExclusiveTmpTests` 需要开发者模式的文件符号链接**子测试**，不占收集数。
- 浏览器 `.cjs` 套件（真 Chromium，本机 2026-10-29 实测）：`ui_preferences` 356、`masonry_carousel` 23、
  `download_extras` 27、`download_safety` 9、`download_binding` 9、`download_failure_ui` 7、
  `media_similar_ui` 8、`media_duplicates_ui` 7、`page_deps_popup` 12、`model_status_ui` 11、
  `tab_index` 6、`firefox_parity` 31、`extension_batch` 32 全通过。
  - `firefox_parity` / `extension_batch` 起初红：README 标题版本号与 manifest 不一致
    （Chrome 2.7.0 vs 2.8.0、Firefox 1.8.0 vs 1.9.0）——**HEAD 就红**，与摊平无关，已按 manifest 对齐。
  - `masonry_appearance` 22 项在本机**约 1/3 概率**红在「悬停后 `.ms-info` opacity=1」或
    `.ms-sub` boundingBox 为 null；在 HEAD 干净工作树里同样会红（实测 3 次里 1 次），
    属既有 flaky，不是本次改动引入。`app.js` 里摊平相关只有 4 处文本/正则与设置项，没碰轮播渲染。
- 真机：新下 1 个**全视频底模**模型（就用 1431085 的邻版本或另一个 9/9 video 的模型），断言
  1. 窝根直接看到 `<主干>_image_NN.jpg` / `<主干>_video_NN.mp4`，**没有** `.images/` 子目录；
  2. `total=9 / fetched` 与配额一致，被跳过的条目带原因；
  3. `cft_describe_model` 的 `images[].path` 对视频项非空、`type` 为 `video`；
  4. 库行与 history 的 `base_model_family == "wan2.1"`，raw 保留原文；
  5. ComfyUI `/object_info/LoraLoader` 候选里该条目路径是两层。
- 存量（用户决定不搬家，所以这条改判「新旧同屏」）：拿一个盘上已有 `<主干>.images/` 的老模型，
  打开详情后断言 1) 老帧在详情/瀑布流里看得见；2) 补帧不重下已在盘上的序号
  （`quota.ready_*` 有条数、`downloaded` 为 0）；3) 归档/改名/移动把老目录与新帧一起带走。

### 7.1 真库只读实测（2026-10-29，本机 `D:\ComfyUI_Mie_2026_V8.0\ComfyUI\models`）

拿用户报的那只模型（`loras\Pixel Art Animation (Birdman Style) I Wan 2.1 I2V LoRa\birdmanstyleanimationwanlora.safetensors`，
359,257,680 B，窝内仍是老的 `*.images/` 目录 + 4 个侧车）跑只读探针，**不下载、不写盘**：

| 判据 | 实测 |
|---|---|
| 老形状仍读得到 | `example_media.collect()` 回 8 条：`image_01..05`（idx 0–4）+ `video_01..03`（idx 0–2），全部来自 `.images/` |
| 底模认得出来 | 侧车 raw `Wan Video 14B i2v 480p` → `base_model_family = wan2.1` |
| modelspec 键可生成 | `architecture=lora-dit-wan`、`base_model_family=wan2.1`、`base_model` 原文、`trigger_words`、`ss_base_model_version`、`ss_training_comment` 共 7 键；当前文件 `annotated=false`（没被改过头） |
| 截断不再静默 | 侧车 9 条示例**全是 video**；旧实现只落 3 条，现在规划出 `video_04..09` 共 6 条，落点名 `birdmanstyleanimationwanlora_video_04.mp4` **就在窝根** |
| 存量算「已有」不重下 | `quota = {ready_stills:5, ready_videos:3, kept_stills:4, kept_videos:6, dropped_*:0}` —— 老的 5 张首帧与 3 条原片一条都不重下，而且**不占** `max_images_per_model=5` 的额度（旧行为是 5 张旧图把额度吃光、新的 4 张一条进不来） |
| AI 面读到的是对的东西 | 走真链路 `automation_api._tool_call → cft_describe_model`：`base_model="Wan Video 14B i2v 480p"`、`base_model_family="wan2.1"`（文本投影里也有「底模家族: wan2.1」这一行），示例条目 `media_type=video` 且 `path` 是**盘上真实绝对路径**（旧实现这里发的是空串） |
| 状态面仍认这只老模型 | `POST` 等价调用 `Api.model_status([{model_id:'1431085',version_id:'1623701'}])` → `state=downloaded`、`version_matched=true`，`local`/`local_versions` 里带 `base_model_family="wan2.1"`；库里 350 行、扫描 0.9s |

写入侧「新模型落窝根」这一半要靠一次真实下载才能验，本机没跑（用户没批准再下一只模型）；
它目前由 `test_targets_land_in_nest_and_create_no_subdir`、
`test_frames_land_beside_the_weight_with_no_images_dir` 两条单测锁住。

### 7.2 打包真机验收（2.10.0，2026-10-29 03:50 之后补做，用户批准重打 EXE 并真下一只模型）

上面那句「本机没跑」在 2026-10-29 作废：桌面端升到 **2.10.0** 重打两个 spec 后，六阶段阶梯全绿
（`preflight` isolated=true、`wait-health` version=2.10.0、5 个前端资源与源文件 SHA-256 逐字节一致、
MCP `--selftest` 退出 0、`limits` 413/429 与 `config-roundtrip` 恢复原值、四支只读冒烟脚本），
然后用**正式包**（写用户真实库）真下载了 `models/2985458` 的 `motion_speed_slider_mmh3_v1.safetensors`（4.1MB，
底模 MiniMax H3，单文件）。现场判据：

1. **摊平落点**：`loras\Motion-Speed-MMH3-SLIDER\` 里 8 条帧全部与权重同级
   （`..._v1_image_01..04.jpg` + `..._v1_video_01..04.mp4`），本次权重**没有**建出 `.images`；
   同窝里存量的 `..._v1.1.safetensors`（10-28 由旧包下的）仍带着自己的 `..._v1.1.images\`，
   原样未动。`collect()` 把两个版本各自认领，交叉污染为 False —— 主干前缀在一窝多版本时确实挡住了互抢。
2. **截断上报**：任务行 `postprocess.media = {examples:{quota:{total:4,stills:4,kept_stills:4,dropped_stills:0}},
   video:{videos:4,added:4,skipped_cap:0,skipped_dir:0,failed:0}}` —— 4 条视频全落且明说没被挡。
   同一时刻另一只 H3 模型（`BUNNY H3 Impact Response Slider`，非本次提交）留了更强的样本：
   侧车 10 条示例图，`kept_stills:5 / dropped_stills:5`（被 `max_images_per_model=5` 挡掉的 5 张**写出来了**），
   `video.added:10 / skipped_cap:0` —— 旧包这里只会静默落 3 条。两只都摊平在窝根。
3. **底模链路**：`history.baseModel="MiniMax H3"`（新列真的写进去了）、
   `model_status.local.base_model_family="minimax-h3"`、`state=downloaded`、`version_matched=true`、
   `cft_describe_model` 的 `base_model_family="minimax-h3"` 且 4 条视频项的 `path` 都是窝内真实文件名。
4. **身份校验没退化**：`verification_status=verified`，`expected_sha256` 与 `actual_sha256` 逐字节一致。
5. **modelspec 默认关得到证实**：任务行 `postprocess.media` 里**没有** `modelspec` 这一档，
   新下文件的头未被改写（`annotation_of().annotated=false`）。

## 8. 未验风险（实施完必须如实记录，不许默默放过）

- 非 Windows 平台 `video_thumb.first_frame()` 不可用时的首帧兜底路径（历史上依赖浏览器 canvas 回传，窗口模式受 `file://` 画布污染限制）。
- 摊平后一窝文件数变多，`media_library` 扫描与 `find_cover` 的性能与优先级需在真实库（349 文件 / 两个根）上复测。
- modelspec 改头与扩展端哈希去重的联动只在本机验，跨机场景未验。
- **`modelspec_inject` 开着时按哈希去重会把「已注入」与「未注入」的两份同名模型看成不同文件**，
  于是漏报重复（不会误删，是保守方向的失效）。要真按 C 站身份去重得改用头部锚分组，
  本轮没做：默认关闭 + 混用只在「中途改设置」时出现。
- 历史 `.images/` 目录里的**纯色黑场首帧**只能靠补帧链路重取一次；`save_model_video_poster`
  （浏览器 canvas 回传）只看窝根的摊平落点，旧目录那份黑帧不会被它覆盖 —— 前端因为 `collect()`
  看得见旧黑帧，一般不会发起这次回传，所以是「看得见但修不掉」而不是重复文件。
- 「摊平帧算占位」让唯一性守卫在**同主干两版本**时多开一层目录；这是有意的保守选择（帧没有
  versionId 可判是否同一版），但会让窝内层数比改动前多一层，肉眼看起来像旧形状回归。
- Firefox 未签名，历来不做真机加载——沿用「未验」标注。
