# CivitaiFreeTool tool reference

<!-- GENERATED FILE. Do not edit by hand. -->
<!-- Source: ai_contract.py; regenerate with: python scripts/gen_skill_refs.py -->

This is the catalog shared by the MCP sidecar and the HTTP automation API. Tool names and argument names are identical on both transports.

- Contract API: `1.0`
- MCP server: `civitai-free-tool` `1.0.0`
- Minimum app version: `2.7.0`
- Tools: **45** (core 33, vision 5, admin 7)
- Toolsets are opt-in: `core` is the default; multimodal hosts add `vision`; `admin` is explicit only.
- Profiles: text=core, vision=core+vision, admin=core+admin, all=core+vision+admin.
- `additionalProperties: false` on every schema: unknown arguments are rejected.

## Safety labels

- `read` / `write`: `readOnlyHint` true/false.
- `destructive`: `destructiveHint` true. Requires explicit user confirmation and, where supported, a preview/dry-run.
- `idem`: `idempotentHint` true.
- `net` / `local`: `openWorldHint` true/false (network access expected).
- `returns`: `text` = text only; `mixed` = text plus optional MCP image content (`delivery=inline`). `delivery=paths` returns local paths only, never inline bytes.

## Quick index

| Tool | Toolset | Safety | Returns |
| --- | --- | --- | --- |
| `cft_capabilities` | core | read · idem · local | text |
| `cft_get_state` | core | read · idem · local | text |
| `cft_search_models` | core | read · idem · net | text |
| `cft_resolve_model` | core | read · idem · net | text |
| `cft_download_model` | core | write · net | text |
| `cft_list_tasks` | core | read · idem · local | text |
| `cft_control_tasks` | core | write · destructive · local | text |
| `cft_answer_file_choice` | core | write · local | text |
| `cft_dismiss_ui` | core | write · idem · local | text |
| `cft_verify_model` | core | read · idem · local | text |
| `cft_repair_model` | core | write · idem · local | text |
| `cft_list_models` | core | read · idem · local | text |
| `cft_manage_library` | core | write · destructive · local | text |
| `cft_browse_gallery` | core | read · idem · local | text |
| `cft_annotate_gallery` | core | write · local | text |
| `cft_analyze_workflow` | core | read · idem · local | text |
| `cft_workflow_library` | core | read · idem · local | text |
| `cft_download_preflight` | core | read · idem · local | text |
| `cft_global_search` | core | read · idem · local | text |
| `cft_save_reference_image` | core | write · net | text |
| `cft_search_reference` | core | read · idem · local | text |
| `cft_comfy_lora_catalog` | core | read · idem · net | text |
| `cft_comfy_lora_run` | core | write · net | text |
| `cft_diagnostics` | core | read · idem · local | text |
| `cft_model_toolbox` | core | read · idem · local | text |
| `cft_model_toolbox_apply` | core | write · local | text |
| `cft_storage_center` | core | read · idem · local | text |
| `cft_download_evidence` | core | read · idem · local | text |
| `cft_asset_audit` | core | read · idem · local | text |
| `cft_model_dossier` | core | read · idem · local | text |
| `cft_browser_tabs` | core | read · idem · local | text |
| `cft_describe_model` | core | read · idem · local | text |
| `cft_translate_text` | core | read · idem · net | text |
| `cft_view_model` | vision | read · idem · local | mixed |
| `cft_view_gallery` | vision | read · idem · local | mixed |
| `cft_view_workflow` | vision | read · idem · local | mixed |
| `cft_contact_sheet` | vision | read · idem · local | mixed |
| `cft_inspect_image` | vision | read · idem · local | mixed |
| `cft_manage_files` | admin | write · local | text |
| `cft_configure` | admin | write · local | text |
| `cft_history` | admin | write · local | text |
| `cft_asset_sync` | admin | write · idem · local | text |
| `cft_app_state` | admin | write · local | text |
| `cft_migrate_storage` | admin | write · destructive · local | text |
| `cft_delete_gallery` | admin | write · destructive · local | text |

## core (33 tools)

Text-only tools (no image bytes). A text-only host can complete the download, verify, repair, library and gallery-metadata workflows with these.

### `cft_capabilities`

Return app/MCP versions, bridge readiness, enabled toolsets, limits and guide URIs. Call this before planning a multi-step workflow.

- Safety: read · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `include_tools` | boolean | no | Include the full tool catalog; default: false |

### `cft_get_state`

Return compact app state: config, recent tasks, pending file choice, UI state and blockers. Use compact=true for text-only models. Check blockers before writing.

- Safety: read · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `compact` | boolean | no | Omit full config and long task lists; default: true |
| `task_limit` | integer | no | Recent task count; default: 5; min: 0; max: 50 |
| `fields` | array<string> | no | Dot-path fields to keep, e.g. ['id','info.routed_dir'] |

### `cft_search_models`

Search Civitai's public model catalog. Returns model ids, types, stats and versions. Use this before resolve/download when the user gives a name instead of a URL.

- Safety: read · idem · net
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `query` | string | yes | Search text; minLength: 1 |
| `types` | string | no | Comma-separated types, e.g. LORA,Checkpoint |
| `base_models` | string | no | Comma-separated base models |
| `sort` | string | no | Sort order; enum: "Highest Rated", "Most Downloaded", "Newest" |
| `period` | string | no | Time period; enum: "Day", "Week", "Month", "Year", "AllTime" |
| `nsfw` | boolean | no | Include NSFW results; default: false |
| `limit` | integer | no | Result count; default: 10; min: 1; max: 20 |

### `cft_resolve_model`

Resolve a Civitai URL or model/version id into model metadata, all versions, files, routing destinations, existing-file state and queue state. Each file carries a read-only placement verdict (routed / under_root / outside_root) plus a fix hint. Read-only: does not download.

- Safety: read · idem · net
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `url` | string | no | Civitai model URL |
| `model_id` | integer | no | Civitai model id; min: 1 |
| `version_id` | integer | no | Civitai model version id; min: 1 |
| `file_id` | integer | no | Only inspect one file id; min: 1 |
| `probe` | boolean | no | Probe safetensors headers (two Range requests); default: false |

### `cft_download_model`

Resolve, plan, submit and optionally wait for a Civitai download. By default waits for completion, runs postprocess, and verifies the destination. Returns placement (dest_dir / routed_dir / status / hint) so the caller can confirm the file landed in a model type directory. Existing files return skipped=exists instead of re-downloading; set force=true only when the user asks. Paid/locked models are skipped by default (submit.ok=false with submit.paid=true); set allow_paid=true only after the user confirms they have purchased access.

- Safety: write · net
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `url` | string | no | Civitai model URL |
| `urls` | array<string> | no | Batch of Civitai URLs |
| `model_id` | integer | no | Civitai model id; min: 1 |
| `version_id` | integer | no | Civitai model version id; min: 1 |
| `file_ids` | array<integer> | no | Download only these file ids from one version |
| `dest_subdir` | string | no | Optional subdirectory under the configured destination |
| `caps` | array<string> | no | Capabilities; default ['bundle'] enables type routing |
| `wait` | boolean | no | Block until terminal state; default: true |
| `timeout_s` | integer | no | Wait budget in seconds; default: 300; min: 1; max: 1800 |
| `verify` | boolean | no | Verify file and sidecars after completion; default: true |
| `force` | boolean | no | Re-download even if the target file already exists; default: false |
| `allow_paid` | boolean | no | Submit even when the model has paid access (manual override); default: false |

### `cft_list_tasks`

List download/scan tasks. With wait=true and ids, block until those tasks are terminal. timed_out=true is not a failure; poll again or inspect the task. MCP text results are size-capped, so rows default to a compact projection (status, placement, expected/actual sha256, verification_status); pass fields=["*"] for every field or fields=["id","status"] to choose.

- Safety: read · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `ids` | array<string> | no | Task ids |
| `status` | array<string> | no | enum: "pending", "downloading", "paused", "done", "error", "canceled" |
| `limit` | integer | no | Maximum rows; default: 50; min: 1; max: 500 |
| `wait` | boolean | no | Block until terminal/queue empty; default: false |
| `timeout_s` | integer | no | Wait budget in seconds; default: 300; min: 1; max: 1800 |
| `since` | integer | no | Only tasks updated since this epoch ms; min: 0 |
| `fields` | array<string> | no | Dot-path fields to keep, e.g. ['id','info.routed_dir'] |

### `cft_control_tasks`

Pause, resume, retry, start, remove or archive tasks. Removing/archiving tasks is destructive for queue state but never deletes model files.

- Safety: write · destructive · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `action` | string | yes | Action; enum: "pause", "resume", "retry", "start", "remove", "archive" |
| `ids` | array<string> | no | Task ids |
| `all` | boolean | no | Apply pause/resume/start/remove to all tasks; default: false |

### `cft_answer_file_choice`

Answer a pending multi-file download selection. Get identity from cft_get_state (pending_file_choice.id). indices refer to files[].index. ack=true marks the prompt as seen.

- Safety: write · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `identity` | string | yes | Pending choice identity; minLength: 1 |
| `indices` | array<integer> | no | Selected file indices |
| `pause` | boolean | no | Keep the task paused after answering; default: false |
| `ack` | boolean | no | Only acknowledge that the prompt was shown; default: false |

### `cft_dismiss_ui`

Close any popup blocking the UI: onboarding, API-key prompt, tutorial, confirmations, download file choice, post-download move, unsaved-settings, result/info dialogs, detail drawer and image viewer. Closing a confirmation means CANCEL, never confirm; closing a file choice cancels that download. Humans need guides; AI does not. permanent=true (default, affects guides only) also stops future automatic guides.

- Safety: write · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `targets` | array<string> | no | Popup groups/names to close; omit for all; enum: "all", "guides", "dialogs", "onboarding", "api_key", "reverse_tutorial", "confirm", "file_choice", "move_after_download", "settings_unsaved", "restricted", "info", "result", "detail", "about", "image_viewer" |
| `permanent` | boolean | no | Persist onboarding_done and stop automatic guides; default: true |

### `cft_verify_model`

Verify a downloaded model file, optional SHA256, sidecars, preview and example frames. ok means the model file itself is usable; bundle_ok means configured sidecars are complete. images counts example frames in BOTH shapes — `<name>_image_NN.<ext>` / `<name>_video_NN.<ext>` lying next to the weight, plus the legacy `<name>.images/` folder — and reports which shape it saw (`flat` / `legacy` / `shapes`), so `images.count` is a measurement, not a guess. With task_id the download-time verdict is passed through (expected_sha256 / actual_sha256 / verification_status), so an unchecked hash is never mistaken for a checked one; hash=true recomputes it.

- Safety: read · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `task_id` | string | no | Download task id |
| `path` | string | no | Absolute model file or directory path |
| `hash` | boolean | no | Recompute SHA256; default: false |

### `cft_repair_model`

Re-run postprocess stages for a completed download (metadata/comments/cover/examples/video/old cleanup). `examples` writes `<name>_image_NN.<ext>` and `<name>_video_NN.<ext>` frames directly next to the weight (flattened shape; the legacy `<name>.images/` folder of already-downloaded models stays as is and is still read, never rewritten) up to max_images_per_model stills (0 = skipped) and up to video_limit_per_model clips (0 = unlimited); the per-stage counts land in postprocess.media so a truncated set is visible instead of silent. Idempotent; returns postprocess_errors when finished.

- Safety: write · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `task_id` | string | yes | Completed task id; minLength: 1 |
| `stages` | array<string> | no | enum: "metadata", "comments", "cover", "examples", "video", "replace_old", "modelspec" |
| `wait` | boolean | no | Wait until repair finishes; default: true |
| `timeout_s` | integer | no | Wait budget in seconds; default: 180; min: 1; max: 1800 |

### `cft_list_models`

List scanned local model rows with path/name/type/version/model ids. Use fields to keep text-only payloads small.

- Safety: read · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `q` | string | no | Search text |
| `type` | string | no | Model type filter |
| `limit` | integer | no | Rows; default: 50; min: 1; max: 500 |
| `offset` | integer | no | Offset; default: 0; min: 0; max: 1000000 |
| `fields` | array<string> | no | Dot-path fields to keep, e.g. ['id','info.routed_dir'] |

### `cft_manage_library`

Run a model-library maintenance operation. cleanup-plan is read-only (fresh hash index, same-name conflicts, orphan sidecars/.part). Destructive ops (dedupe-delete, cleanup) require confirm=true and explicit paths; run the read-only preview first.

- Safety: write · destructive · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `op` | string | yes | Operation; enum: "verify", "dedupe", "cleanup-plan", "dedupe-delete", "localize", "gen-json", "download-covers", "check-updates", "update", "sync-local", "organize", "rename-c", "rename-preview", "translate-descs", "cleanup" |
| `paths` | array<string> | no | Absolute model file paths |
| `wait` | boolean | no | Wait for completion; default: true |
| `timeout_s` | integer | no | Wait budget in seconds; default: 300; min: 1; max: 1800 |
| `overwrite` | boolean | no | Overwrite existing generated files; default: false |
| `force` | boolean | no | Bypass caches (check-updates); default: false |
| `confirm` | boolean | no | Explicit confirmation for destructive ops; default: false |

### `cft_browse_gallery`

Query the ComfyUI output media library. Returns metadata rows (no image bytes). Use cft_view_gallery for images and cft_annotate_gallery to star/tag.

- Safety: read · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `kind` | string | no | Media kind; enum: "image", "video" |
| `starred` | boolean | no | Only starred items |
| `q` | string | no | Full-text search |
| `sort` | string | no | Sort order; enum: "time_desc", "time_asc", "name_asc", "name_desc" |
| `dirs` | array<string> | no | Directory filters |
| `tag_ids` | array<integer> | no | Positive integer tag ids |
| `checkpoints` | array<string> | no | Checkpoint filters |
| `loras` | array<string> | no | LoRA filters |
| `limit` | integer | no | Rows; default: 50; min: 1; max: 500 |
| `offset` | integer | no | Offset; default: 0; min: 0; max: 1000000 |
| `with_facets` | boolean | no | Include facets; default: false |
| `fields` | array<string> | no | Dot-path fields to keep, e.g. ['id','info.routed_dir'] |

### `cft_annotate_gallery`

Star/unstar items, add/remove tags, or save/delete a tag definition. Does not delete media; use cft_delete_gallery (admin) for that.

- Safety: write · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `op` | string | yes | Operation; enum: "star", "tag-add", "tag-remove", "tag-save", "tag-delete" |
| `ids` | array<integer> | no | Positive integer ids |
| `on` | boolean | no | Star on/off; default: true |
| `tag_ids` | array<integer> | no | Positive integer tag ids |
| `id` | integer | no | Tag id for tag-save/tag-delete (0 creates); default: 0; min: 0; max: 9007199254740991 |
| `name` | string | no | Tag name for tag-save |
| `color` | string | no | Tag color, e.g. #888888 |
| `parent_id` | integer | no | Parent tag id; -1 means no parent; default: -1 |

### `cft_analyze_workflow`

Parse a ComfyUI workflow (.json or embedded PNG/WebP) or Forge/A1111 parameters. Returns prompts, models, generation params and local model matches (match=local|exact|candidate|ambiguous, plus search_query and ids when known). For candidate rows call cft_search_models and let the user choose; never download by filename alone. Set include_image=true to also return a capped JPEG preview.

- Safety: read · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `path` | string | yes | Absolute workflow/image path; minLength: 1 |
| `full` | boolean | no | Include edges and full node table; default: false |
| `include_image` | boolean | no | Include a resized preview image; default: false |
| `max_side` | integer | no | Preview longest side; default: 1024; min: 256; max: 1536 |

### `cft_workflow_library`

Read-only workflow library: discover JSON workflows from ComfyUI directories and analysis history, then report readiness (ready/blocked/unknown/error), missing models and missing custom nodes. unknown never means ready. Results are cached for five minutes and the scan reuses the same workflow/model indexes as cft_analyze_workflow.

- Safety: read · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `refresh` | boolean | no | Rescan directories instead of using the five-minute cache; default: false |
| `query` | string | no | Filter by title, path or model name; maxLength: 100 |
| `status` | string | no | Status filter; enum: "ready", "blocked", "unknown", "error" |
| `source` | string | no | Source filter; enum: "directory", "history" |
| `offset` | integer | no | Pagination offset; default: 0; min: 0; max: 1000000 |
| `limit` | integer | no | Rows per page; default: 50; min: 1; max: 200 |

### `cft_download_preflight`

Read-only download budget: per-file size, destination, existing-file skip, per-volume free space and whether the batch fits. Creates no task, directory or file; sizes come only from version metadata, and an unknown size is never treated as zero. Follow with cft_download_model only for the non-skipped items the user approves.

- Safety: read · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `items` | array<object> | yes | Same shape as cft_download_model: one entry per version |
| `dest_subdir` | string | no | Optional subdirectory under the configured destination |

### `cft_global_search`

Read-only search across local models, media library, workflows, download tasks/history and tags. Each group is capped by limit and the whole result by 100. Never opens file bodies, reads page content or uses the network.

- Safety: read · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `query` | string | yes | Search text; trimmed and capped at 100 characters; minLength: 1; maxLength: 100 |
| `kinds` | array<string> | no | Groups to search; omit for all; enum: "models", "media", "workflows", "downloads", "tags" |
| `limit` | integer | no | Rows per group; default: 20; min: 1; max: 100 |

### `cft_save_reference_image`

Save one Civitai image into the local reference gallery together with its generation metadata (prompt/negative/base model/LoRA/sampler/author/stats). image_ref accepts a numeric image id, a civitai.red or civitai.com /images/<id> URL, or any URL with ?imageId=<id>. Idempotent: an already-saved image returns already=true and never re-downloads. When Civitai returns no metadata for the image (restricted/NSFW-gated), the file is still saved with has_meta=false and reason=no_meta; parameters are never invented. Downloads go through the same limited pipeline as the desktop save button.

- Safety: write · net
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `image_ref` | string | yes | Numeric image id, a civitai.red\|civitai.com /images/<id> URL, or any URL containing ?imageId=<id>; minLength: 1 |
| `collection` | string | no | Target collection name (sanitized, created on demand); omit for the default unfiled collection (未分类) |

### `cft_search_reference`

Read-only search over saved reference images (saved by cft_save_reference_image or the desktop/extension badge). Full-text q matches prompt, negative, checkpoint, LoRA names, author and collection name with AND semantics; filter by collection (id, exact name or all), base model and starred. Returns rows only, never image bytes; prompt snippets are capped at 200 characters.

- Safety: read · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `q` | string | no | Space-separated full-text terms (AND semantics) |
| `collection` | string | no | Collection id, exact collection name, or all; default: "all" |
| `base_model` | string | no | Exact base-model family filter, e.g. SDXL 1.0 |
| `starred` | boolean | no | Only starred items |
| `limit` | integer | no | Maximum rows; default: 20; min: 1; max: 100 |

### `cft_comfy_lora_catalog`

列出本机 ComfyUI 上 cft-lora-picker 插件维护的 LoRA 目录（GET /cft/loras，回环直连不走代理）。每条含 name（CftLoraStack 可用的相对路径）、display、base（底模）、words（触发词）、nsfw、fav（收藏）、dl（下载计数）等。base/q/nsfw 三个筛选在本工具侧执行（ComfyUI 端点本身返回全量）；选好后用 cft_comfy_lora_run 出图。

- Safety: read · idem · net
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `base` | string | no | 按底模精确筛选（匹配条目 base 字段，忽略大小写），例如 SDXL 1.0 |
| `q` | string | no | 关键词过滤：空格分词 AND 匹配，覆盖 name/display/words/tags/creator |
| `nsfw` | string | no | NSFW 条目处理; enum: "show", "hide"; default: "hide" |
| `limit` | integer | no | 返回条数上限（过滤后截断，total 仍是过滤后总数）; default: 100; min: 1; max: 500 |

### `cft_comfy_lora_run`

用内置 MOSS Image 4-step 模板工作流在本机 ComfyUI 出图：UNETLoader(moss加速/moss_image_sft_bf16)+ CftLoraStack(注入 loras) + CLIPLoader(qwen3.5_9b type=moss_image) + VAELoader(flux2-vae)+ KSampler(4步/euler/simple/cfg1.0) + EmptyFlux2LatentImage + VAEDecode + SaveImage。提交 POST /prompt 后轮询 /history/<prompt_id> 到完成，返回图片文件名与 /view URL。提交前不校验模型在位；ComfyUI 报错（缺模型/缺节点/参数问题）原样透传，绝不静默降级。

- Safety: write · net
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `prompt` | string | yes | 正向提示词; minLength: 1 |
| `loras` | array<object> | no | 要加载的 LoRA 列表，按数组顺序应用；缺省/空 = 不加 LoRA |
| `width` | integer | no | 画布宽（自动对齐 16 的倍数）; default: 1024; min: 16; max: 16384 |
| `height` | integer | no | 画布高（自动对齐 16 的倍数）; default: 1024; min: 16; max: 16384 |
| `seed` | integer | no | 采样种子；缺省随机; min: 0; max: 9007199254740991 |
| `timeout_s` | integer | no | 等待出图的预算秒数；超时返回 prompt_id 供续查; default: 300; min: 10; max: 1800 |

### `cft_diagnostics`

Read error events, automation call events, connectivity, storage and browser-extension status. storage also lists ComfyUI models-root candidates (suggested_root) when routing is off. Use when a download fails, lands outside a model root, or the app looks unreachable.

- Safety: read · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `source` | string | no | Source; enum: "logs", "events", "connectivity", "storage", "extension", "all" |
| `tail` | integer | no | Log tail lines; default: 80; min: 1; max: 500 |

### `cft_model_toolbox`

模型工具箱只读计划：补全目标、风险扫描、同名冲突、版本谱系、冷热分层、兼容矩阵、模型包导出与两模型对比。只返回计划/统计，不写盘；要执行补全或应用规则请用 cft_model_toolbox_apply（必须 confirm=true）。

- Safety: read · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `action` | string | no | 只读动作; enum: "status", "risk_scan", "conflicts_plan", "enrich_targets", "lineage", "cold", "compat", "compare", "identify", "pack_export", "rules_load", "rules_plan"; default: "status" |
| `payload` | object | no | 动作参数：paths / path_a / path_b / rules / limit 等，按动作取用; free-form object |

### `cft_model_toolbox_apply`

执行模型工具箱里允许的写操作（补全元数据、应用整理规则、导入模型包）。必须先拿到用户确认再传 confirm=true；未确认返回 need_confirm，不执行。

- Safety: write · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `action` | string | yes | 可执行动作; enum: "enrich_start", "rules_save", "rules_apply", "pack_import"; minLength: 1 |
| `payload` | object | no | 动作参数：paths / rules / zip_path / confirm 等; free-form object |
| `confirm` | boolean | no | 用户已确认执行；false 或缺省时返回 need_confirm; default: false |

### `cft_storage_center`

存储中心只读视图：多根目录占用、最大文件、重复浪费、低盘预警、跨目录迁移计划与模型索引统计/搜索。action=move_plan 只生成计划；move_apply/index_rebuild 等写操作不在此工具开放。

- Safety: read · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `action` | string | no | 只读动作; enum: "status", "index_stats", "index_search", "move_plan"; default: "status" |
| `payload` | object | no | 参数：query / filters / limit / offset / src / dst 等; free-form object |

### `cft_download_evidence`

Read the durable job ledger and asset proof for one download task or history id: status transitions, attempts, recovery, final path, SHA256, verification and current asset state. Read-only; it never retries, deletes or moves files. Requires CFT 2.13.6+.

- Safety: read · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `task_id` | string | yes | Download task id or history id; minLength: 1; maxLength: 200 |
| `limit` | integer | no | Maximum timeline events; default: 100; min: 1; max: 500 |

### `cft_asset_audit`

Library-wide asset audit: total/verified/present counts, missing/failed/present_unverified groups and duplicate SHA256 paths. Read-only; it does not write the ledger or delete/move files. Requires CFT 2.13.6+.

- Safety: read · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `limit` | integer | no | Maximum rows per problem group and duplicate group; default: 20; min: 1; max: 200 |

### `cft_model_dossier`

只读模型档案：名称/类型/底模/路径/C 站 ID、同模型版本谱系、触发词与标签、资源库/工作流使用样本、风险与缺件提示。不返回模型字节，也不修改任何文件。

- Safety: read · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `path` | string | yes | 模型绝对路径; minLength: 1 |

### `cft_browser_tabs`

Search Civitai model pages open in the connected browser extension. Returns title, sanitized URL, model/version ids, copy count and freshness. Read-only: only model-page metadata, never page content, cookies or API keys. Use cft_download_model on a hit.

- Safety: read · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `query` | string | no | Case-insensitive text match across title, URL, model id and version id |
| `limit` | integer | no | Max rows; default: 50; min: 1; max: 200 |
| `include_discarded` | boolean | no | Include sleeping/discarded tabs; default: false |
| `window_id` | integer | no | Only tabs from this browser window; min: 0; max: 1000000000 |
| `active` | boolean | no | Only the active tab; default: false |

### `cft_describe_model`

Return a text summary of a model: name/type/base model/trigger words, cover/sample image paths, prompts and missing-sidecar notes. Never returns image bytes; use cft_view_model for vision.

- Safety: read · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `path` | string | yes | Absolute model file path; minLength: 1 |
| `limit_images` | integer | no | Sample image summaries; default: 4; min: 0; max: 20 |
| `include_prompts` | boolean | no | Include prompt/negative text; default: true |
| `fields` | array<string> | no | Dot-path fields to keep, e.g. ['id','info.routed_dir'] |

### `cft_translate_text`

Translate 1-20 short display strings to Simplified Chinese through the configured translation provider. Read-only: no model/file/workflow writes. Returns translations in input order and fails explicitly when the provider is unavailable; never returns the original as a successful translation. Use only for display metadata such as model descriptions and tags, never for UI catalog strings, filenames, trigger words, prompts or workflow reference values.

- Safety: read · idem · net
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `texts` | array<string> | yes | Display strings to translate to Simplified Chinese (1-20) |

## vision (5 tools)

Image-aware tools. These return image content with `delivery=inline` or paths with `delivery=paths`. Text-only hosts should use the core `cft_describe_model` / `cft_browse_gallery` instead.

### `cft_view_model`

Return model cover/sample images as MCP image content (or paths) plus prompts, generation params and dimensions. Videos return a JPEG first frame, never mp4 bytes: for a video item `path` is the local clip next to the weight (`<name>_video_NN.<ext>`, '' when only remote) and `poster_path` the still whose bytes came back. is_video trusts Civitai `type` first and the extension as fallback, so a mp4 is never reported as a still just because a field is missing.

- Safety: read · idem · local
- Returns: mixed

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `path` | string | yes | Absolute model file path; minLength: 1 |
| `limit_images` | integer | no | Images to return; default: 4; min: 1; max: 8 |
| `max_side` | integer | no | Longest side in pixels; default: 768; min: 256; max: 1536 |
| `delivery` | string | no | inline returns image content; paths returns local paths only; enum: "inline", "paths"; default: "inline" |
| `include_prompts` | boolean | no | Attach prompts/params to each image; default: true |
| `safe` | boolean | no | Skip entries marked NSFW when the flag is known; default: false |

### `cft_view_gallery`

Return selected gallery items as MCP image content (or paths) plus generation metadata, tags and starred state. Use cft_contact_sheet for more than 4 items.

- Safety: read · idem · local
- Returns: mixed

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `ids` | array<integer> | yes | Gallery item ids (1-8) |
| `max_side` | integer | no | Longest side in pixels; default: 800; min: 256; max: 1536 |
| `delivery` | string | no | inline or paths; enum: "inline", "paths"; default: "inline" |
| `include_meta` | boolean | no | Include prompt/model/tags metadata; default: true |

### `cft_view_workflow`

Return a workflow/image preview as MCP image content (or path) together with parsed prompts and model references.

- Safety: read · idem · local
- Returns: mixed

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `path` | string | yes | Absolute workflow/image path; minLength: 1 |
| `max_side` | integer | no | Longest side in pixels; default: 1024; min: 256; max: 1536 |
| `delivery` | string | no | inline or paths; enum: "inline", "paths"; default: "inline" |

### `cft_contact_sheet`

Compose up to 24 gallery items or model sample images into one labeled JPEG grid plus an index-to-id/path mapping. Use it to triage many images cheaply, then call cft_view_gallery for the selected ids.

- Safety: read · idem · local
- Returns: mixed

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `source` | string | yes | Source; enum: "gallery", "model" |
| `ids` | array<integer> | no | Gallery ids (gallery source) |
| `path` | string | no | Model file path (model source) |
| `limit` | integer | no | Maximum cells; default: 16; min: 1; max: 24 |
| `cols` | integer | no | Grid columns; default: 4; min: 1; max: 6 |
| `cell` | integer | no | Cell size in pixels; default: 256; min: 96; max: 512 |
| `delivery` | string | no | inline or paths; enum: "inline", "paths"; default: "inline" |

### `cft_inspect_image`

Inspect a local image path or base64 image upload: dimensions, format, embedded prompts, generation params and model references, with an optional preview image. Read-only and in-memory.

- Safety: read · idem · local
- Returns: mixed

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `path` | string | no | Absolute image path |
| `data_b64` | string | no | Base64 image bytes; do not prefix with data:. Max 8MB |
| `filename` | string | no | Original filename for format hints |
| `max_side` | integer | no | Preview longest side; default: 768; min: 256; max: 1536 |
| `delivery` | string | no | inline or paths; enum: "inline", "paths"; default: "inline" |
| `include_image` | boolean | no | Include a preview image; default: true |

## admin (7 tools)

Administrative tools. Enable explicitly; never default to `admin`.

### `cft_manage_files`

Move a model/task/history destination, rename a model file with sidecars, or browse a directory. Destinations must already exist; preview rename with preview=true.

- Safety: write · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `action` | string | yes | Action; enum: "move", "rename", "list" |
| `path` | string | no | Model file path |
| `dest_dir` | string | no | Existing absolute destination directory |
| `new_name` | string | no | New file name without changing sidecars manually |
| `paths` | array<string> | no | Absolute model file paths |
| `preview` | boolean | no | Only compute new names; default: false |
| `task_id` | string | no | Download task id for move |
| `history_id` | string | no | History id for move |
| `dirs_only` | boolean | no | Directory listing only (default true); default: true |

### `cft_configure`

Read the full config (secrets redacted) or write whitelisted keys. Writes are atomic per call; unknown keys reject the whole patch.

- Safety: write · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `action` | string | yes | Action; enum: "get", "set" |
| `config` | object | no | Whitelisted config patch for action=set; free-form object |

### `cft_history`

List, remove or clear download history records. This never deletes model files; remove/clear also drops terminal queue rows and stale .part files.

- Safety: write · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `action` | string | yes | Action; enum: "list", "remove", "clear" |
| `ids` | array<string> | no | History ids |
| `limit` | integer | no | Rows; default: 50; min: 1; max: 500 |
| `status` | string | no | Status filter |
| `detail` | boolean | no | Return raw history rows; default: false |
| `preview` | boolean | no | Only report what would be removed; default: false |

### `cft_asset_sync`

Merge current tasks, history, model rows and media ledger into the derived asset_state ledger. This updates only derived state; it never deletes, moves or renames user files. Requires explicit user confirmation and CFT 2.13.6+.

- Safety: write · idem · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `limit` | integer | no | Maximum rows per audit group in the returned report; default: 50; min: 1; max: 200 |
| `confirm` | boolean | no | User confirmed writing the derived asset ledger; default: false |

### `cft_app_state`

Audit JSON/SQLite app state, export a secret-redacted ZIP backup, or restore one. audit, recovery-list, storage-report and health are read-only. backup excludes API keys and webhook secrets by default and refuses the source install directory. restore requires confirm=true, keeps current local secrets unless keep_current_secrets=false, writes a pre-restore backup first, and never touches model or media files. Responses never echo secret values.

- Safety: write · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `action` | string | yes | Action; enum: "audit", "backup", "restore", "recovery-list", "storage-report", "health" |
| `dest_path` | string | no | Absolute ZIP path for action=backup; maxLength: 4096 |
| `zip_path` | string | no | Existing backup ZIP for action=restore; maxLength: 4096 |
| `include_hash_index` | boolean | no | Include model_hash_index.json (large); default: false |
| `include_posters` | boolean | no | Include media_posters cache (large); default: false |
| `confirm_overwrite` | boolean | no | Overwrite an existing backup ZIP; default: false |
| `confirm` | boolean | no | Explicit confirmation for action=restore; default: false |
| `keep_current_secrets` | boolean | no | Keep this machine's current secret values; default: true |
| `deep` | boolean | no | action=health: also recompute manifest hashes (bounded); default: false |

### `cft_migrate_storage`

Move the app data directory (config/tasks/history/cache). Requires confirm=true. Models are not moved. Refused while downloads/scans are running.

- Safety: write · destructive · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `directory` | string | yes | Existing absolute target directory; minLength: 1 |
| `replace_existing` | boolean | no | Allow overwriting target data; default: false |
| `confirm` | boolean | no | Explicit confirmation; default: false |

### `cft_delete_gallery`

Move gallery media files to the system recycle bin. Requires confirm=true. Sidecar files are never deleted with the media.

- Safety: write · destructive · local
- Returns: text

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| `ids` | array<integer> | yes | Positive integer ids |
| `confirm` | boolean | no | Explicit confirmation; default: false |

## Limits

- `max_images`: `8`
- `max_image_side`: `1536`
- `max_image_bytes`: `3145728`
- `max_total_image_bytes`: `8388608`
- `max_upload_bytes`: `8388608`
- `max_gallery_ids`: `500`
- `max_contact_items`: `24`
- `max_batch`: `50`
- `default_wait_s`: `300`
- `max_wait_s`: `1800`

## Error codes

| Code | HTTP | Retryable |
| --- | --- | --- |
| `invalid_argument` | 400 | no |
| `not_found` | 404 | no |
| `unsupported` | 501 | no |
| `forbidden` | 403 | no |
| `conflict` | 409 | yes |
| `busy` | 409 | yes |
| `rate_limited` | 429 | yes |
| `timeout` | 408 | yes |
| `app_not_running` | 503 | yes |
| `version_mismatch` | 409 | no |
| `destructive_requires_confirm` | 400 | no |
| `permission_denied` | 403 | no |
| `path_outside_roots` | 403 | no |
| `verification_failed` | 200 | no |
| `task_failed` | 200 | no |
| `network_error` | 502 | yes |
| `webhook_failed` | 502 | no |
| `invalid_media` | 400 | no |
| `internal_error` | 500 | yes |
