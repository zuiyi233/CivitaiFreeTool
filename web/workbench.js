/* 工作台壳、分类设置与只读下载历史；复用现有业务 API 和 SVG sprite。 */
"use strict";
const SETTINGS_CATEGORIES = [
  { id: "general", label: "目录与账号", icon: "folder", description: "先配置存放位置和账号，其余选项可保持默认。" },
  { id: "download", label: "下载行为", icon: "download", description: "选择下载完成后生成哪些文件，以及旧版本如何处理。" },
  { id: "appearance", label: "外观与布局", icon: "sparkles", description: "配色、信息密度和路径显示可即时预览并保存。主题切换后请点保存。" },
  { id: "performance", label: "性能", icon: "settings", description: "四档性能、动画与绘制帧率、GPU 兼容性及缓存；按设备调整，不改变模型文件。" },
  { id: "shortcuts", label: "快捷键", icon: "settings", description: "默认关闭。点击按钮绑定，修改后可单项重置到初始；Esc / 退格清除，删除模型仍需确认。" },
  { id: "network", label: "网络与代理", icon: "globe", description: "网络正常时无需改动。关闭证书验证会降低连接安全性。" },
  { id: "translation", label: "翻译服务", icon: "file", description: "配置百度翻译账号，决定简介和文件名是否汉化。" },
  { id: "organize", label: "分类规则", icon: "tag", description: "这里定义模型的整理方式；保存设置本身不会移动任何文件。" },
  { id: "advanced", label: "高级与启动", icon: "settings", description: "启动、窗口及兼容性选项。不确定用途时建议保留默认值。" },
  { id: "maintenance", label: "维护与帮助", icon: "shield", description: "缓存清理、日志和使用引导。清理缓存不删除模型主文件。" },
];
const PERFORMANCE_SETTING_KEYS = new Set(["performance_profile","ui_animations","pause_effects_while_dragging","endfield_parallax","show_fps","effects_fps_limit","webview_disable_gpu","cache_detail_images","cache_original_images","gallery_cache_mb","download_hud_motion","ambient_bg","model_pagination","model_page_size"]);
const ADVANCED_SETTING_KEYS = new Set(["ui_mode", "window_wait_seconds", "browser_fallback_enabled", "close_action", "webview_disable_gpu", "tray_icon", "exit_when_page_closed", "default_page", "confirm_buttons_flip", "rename_menu_default"]);
const WORKBENCH_SETTING_HELP = {
  download_hud_enabled: "独立桌面小窗，不抢焦点。关闭小窗不会停止下载；可用下载管理顶部的桌面悬浮窗按钮显示或隐藏。当前需要 Windows 软件窗口模式。",
  download_hud_dock: "拖到屏幕左右边缘后，移出鼠标收成小进度环，移入恢复；展开任务时不收起。",
  download_hud_scale: "75–150%，独立于软件界面缩放。",
  download_hud_motion: "线条展开、进度线平滑推进、窗口入场；隐藏时停止动画，系统减少动画设置优先。",
  download_hud_theme: "可跟随软件亮暗模式，或固定使用终末地亮色、暗色；使用细长平面胶囊布局。",
  endfield_parallax: "终末地侧栏与背景的等高线缓慢流动，背景随鼠标呈现分层透视。文字和控件不动；关闭或系统减少动画时静止，隐藏窗口暂停绘制。",
  theme: "只提供终末地亮色和暗色，强调色统一使用黄色。等高线替代顶部氛围背景，自动关闭 Mica；字体、字号、信息密度和圆角可独立调整。旧主题配置会按原亮暗迁移。",
  api_key: "用于查询和下载 C 站模型。在 Civitai 账号页面生成后粘贴到这里。",
  download_name_mode: "下载入队时自动命名，不需要下载后再改。中文需要百度翻译配置，失败保留 C站名字；多个文件保留格式/精度后缀避免重名。原文件名中本来已有的版本文字不会删除。",
  filename_include_version: "默认关闭。开启后使用“模型名字-原始版本号.后缀”，版本号不翻译；C站名/中文名改名和手动编辑也遵循此设置。缺少版本信息时不编造版本号。",
  multi_file_download: "仅针对同版本多个模型文件，不含训练包。弹窗支持多选；无人操作 10 秒选第一个。开始勾选后停止倒计时，取消不下载。下载全部可能占用大量磁盘与带宽。",
  download_dir: "没有另选保存位置时，模型下载到这个目录。",
  download_target_dir: "显式下载目标：选中后，桌面下载、扩展提交与图片页都直接放进这个目录，优先于「按类型自动分流」；清空后恢复分流/默认下载目录。已有文件不会移动。",
  models_dirs: "每行一个模型目录；支持同时添加 WebUI 和 ComfyUI 的模型目录，也支持局域网共享路径（如 \\\\192.168.1.10\\models 或映射盘符 Z:\\models）。只扫描，不移动文件。",
  archive_root: "浏览器插件「一键归档」的封面/配图/评论/提示词与模型文件统一保存到该目录（按模型名建子文件夹）。支持局域网共享路径；留空则使用下载目录。",
  site_domain: "用于在浏览器中打开模型页面；模型查询 API 仍使用官方接口。",
  ui_zoom: "统一调整整个界面大小；Ctrl + 滚轮始终用于全局缩放。只放大文字请使用“全局字号”。",
  ui_text_size: "五档文字尺寸，同步调整图标，不改变界面缩放比例和图片宽度；标题、正文保留原有大小层次。立即生效并保存。",
  integrated_titlebar: "默认隐藏整条标题栏，仅在软件右上角保留最小化、最大化/还原、关闭按钮。可拖动侧栏品牌区或页面标题区，支持边缘缩放。关闭恢复系统框，需重启。",
  window_appearance: "Mica / Mica Alt 扩展到整个窗口背景，面板不再盖住材质；Mica 取桌面壁纸色调，不是实时透视毛玻璃，窗口失焦/系统关闭透明时回退纯色；需要 Windows 11 22H2 或更新版本，不支持时回退不透明背景。选择外部控制可配合 Mica For Everyone，按进程名 CivitaiFreeToolWeb.exe 添加规则；需要另行安装并配置工具，不等于内置 Mica。外部模式使用系统窗口框，改动需重启。终末地亮/暗主题使用自身背景并自动关闭 Mica。",
  proxy_enabled: "只有需要通过代理连接外网时才开启。代理软件需要保持运行。",
  ssl_verify: "建议开启。仅排查代理证书问题时暂时关闭，不要长期关闭。",
  route_by_type: "设置了「下载目标文件夹」时以显式目标为准，本项不生效；清空目标后恢复分流。开启后模型本体按 C 站类型直接落进 ComfyUI 对应目录（loras / checkpoints / diffusion_models / vae / controlnet / embeddings / upscale_models / clip_vision / text_encoders / hypernetworks），本体与 json/info/封面/配图/视频/提示词/评论都在同一个以模型文件名命名的目录里（形如 loras\\kurachi_mizuki\\kurachi_mizuki.safetensors；再开「分流时按模型分组」就是 loras\\Kurachi Mizuki\\kurachi_mizuki\\kurachi_mizuki.safetensors），下载完成后不再弹「询问移动分类」。判定优先读 safetensors 文件头（只取头部几 KB，不重下、不重新哈希），Checkpoint 与纯 UNet 大模型靠它区分；读不到退回 C 站类型，再判不出就不分流，按原目录落盘并在下载列表写明原因。代价要说清：只往你机器上**已经存在**的 ComfyUI 目录里放，一个都不新建，所以 MotionModule 这类要自定义节点才生效的类型不会自动分流；工作流、触发词等非模型文件一律不分流，继续留在归档根目录。另外浏览器扩展要与软件同时更新——扩展没声明落点令牌能力时，为避免本体进了 ComfyUI 而图片评论还留在归档目录，这类提交不分流。",
  route_model_group: "只在「按类型自动分流到 ComfyUI」开启时生效。开（默认）= 类型目录下再分一层模型窝，同一个 C 站模型的多个版本聚在 loras\\鲸鱼娘-DeepSeek Whalegirl\\ 下面，权重和它的 json/封面/评论/示例图目录直接躺在窝里同一层——点一次模型就能看到图，不用再多钻一层目录。只有窝里同名的文件或侧车登记的是别的版本（两个版本恰好用了同一个文件名）才给这一份单独开一层，谁也不会覆盖谁。关 = 退回旧形状 loras\\<文件名主干>\\，同模型的版本会散成互不相干的平行目录。同名但不同模型的 C 站资源不会共用一个窝：窝里的元数据登记的是别的模型 ID 时，自动另开一个带模型 ID 的窝。中文模型名会按字节预算截断并挂哈希后缀，路径实在塞不下就判不分流、按原目录落盘，绝不为凑长度改文件名。",
  comfyui_models_root: "填 ComfyUI 的 models 根目录（形如 D:\\ComfyUI_Mie_2026_V8.0\\ComfyUI\\models），不是 ComfyUI 根目录、也不是 loras 这类子目录——填错会得到 models\\models\\...。开启分流后软件按类型自动拼子目录，并把该根目录并入模型管理扫描范围，否则落到 vae/controlnet 的文件软件自己看不见、也就没有预览图。留空或目录不存在 = 不分流。",
  comfyui_root: "ComfyUI 主目录（含 custom_nodes、main.py）。留空时自动从「ComfyUI 模型根目录」的父目录推导；只读扫描，不执行自定义节点代码、不自动安装。",
  comfyui_url: "运行前体检优先读取这个地址的 /object_info，用来确认节点是否真的可用。默认 http://127.0.0.1:8188；连不上时退回 custom_nodes + ComfyUI-Manager 映射，并把无法证明的节点标成未知。",
  target_env: "选择模型最终使用的环境，让自动整理采用对应目录结构。",
  organize_mode: "先用手动分类熟悉流程，再根据右侧介绍选择自动分类。",
  window_wait_seconds: "30–600 秒，默认 30 秒。正在初始化时会继续宽限，避免 5–8 秒就打断正常启动。改动重启后生效。",
  ui_mode: "默认先打开软件窗口，只有失败才按兜底开关用浏览器。选择浏览器启动后，以后直接打开浏览器，不创建软件窗口。选择即保存，重启生效。",
  browser_fallback_enabled: "默认开启；仍先启动软件窗口，确认初始化失败后才用浏览器兜底。想一直使用浏览器，请选择“界面模式”；也可点下方按钮主动打开。",
  ui_font: "左侧为 Windows 已安装字体，双击加入右侧。按从上到下的顺序使用字形，缺字才回退；右侧双击移除，长按拖动排序，也可用上移、下移按钮。确定后应用，取消不修改，不更改系统字体。",
  model_folder_include_subfolders: "默认开启：A 包含子目录，但子目录显式选择优先。隐藏 A 仍可勾选 B；显示 A、隐藏 B 会排除 B（更深子目录可另选）。关闭后仅显示所勾选目录直属的模型；全部显示仍可勾选所有目录。保存后刷新模型列表，不移动文件。",
  model_list_size: "三档独立调节列表行高与信息：当前完整样式是最大，紧凑去掉封面与作者，极简再去本地文件名；极简仅留 C站模型名称和勾选格。未识别模型暂用文件名，不改变全局字号或瀑布流。",
  masonry_info_mode: "常驻保留当前样式；滑出/淡入模式只显示封面，鼠标悬停或键盘聚焦时展示介绍。保持卡片位置和勾选操作，不改变列表视图。立即保存。",
  masonry_overlay_size: "只对悬浮介绍生效：下方部分覆盖或整张卡片覆盖。暗色为半透明暗底，亮色为半透明亮底配深色字。整卡覆盖时 C站名换行，放不下才省略；本地文件名单行滚动；作者、分类、版本及大小置底。",
  name_scroll_speed: "10–240 像素/秒；越大越快。默认 70，修改立即生效并保存。只滚动被截断的单行名称。",
  name_scroll_start_pause: "0–5000 毫秒；每轮开头及重新悬停时的停顿，默认 350。可设 0，立即滚动。",
  name_scroll_end_pause: "0–5000 毫秒；滚到末尾后的停顿，默认 250，随后回到开头循环。",
  masonry_card_width: "140–420 px；瀑布流采用原宽度，方格按比例缩小。模型页滑杆或 Alt + 滚轮都可调整，普通滚轮仍用于浏览模型。",
  folder_picker_show_paths: "仅控制分类选择窗口。默认只显示文件夹名字，也可在该窗口顶部临时切换并记住。",
  cache_detail_images: "详情与瀑布流加载过的在线缩略图都永久存到本机，第二次打开直接读盘、不再联网。不下载原图；关闭后不写新缓存也不再读缓存。",
  performance_profile: "极致跟随屏幕刷新率；高保留动画、背景 60 FPS；均衡保留动画、背景 30 FPS；低关闭界面动画。只改界面，不改变下载或模型设置，立即保存。",
  ui_animations: "控制界面 CSS 动画、窗口入场、文字滚动和工作流流动光点；不暂停视频或下载。",
  pause_effects_while_dragging: "仅在 Windows 正在拖动或缩放软件窗口时暂缓背景绘制和装饰动画，松手后恢复；普通浏览的动画不变。",
  show_fps: "在左下角显示 UI 动画帧率与地图实际绘制帧率。测量的是当前页面回调/绘制频率，不是 GPU 使用率；关闭后停止采样。",
  effects_fps_limit: "仅控制拖尾/点击和氛围动画，不改变视频或 WebView 刷新率。0 跟随屏幕；可输入 15–360，上限不保证实际帧率。",
  cache_original_images: "只缓存你打开过的原图和来源已提供的生成数据，下次优先本地读取；不会批量下载未查看的图片。关闭后不读写缓存。",
  gallery_cache_mb: "64–65536 MB，默认 8192；超过上限按最旧访问自动淘汰。口径来自实测：全库原图约 3.3GB，预算只给 1GB 时“查看过一次”的原图档必然被淘汰。缓存随软件数据目录迁移；清理不删除模型或你保存的图片。",
  image_max_mb: "1–2000 MB，默认 20。口径来自实测：静帧 original 档均值 3235KB，个别 4096px 原图过 10MB。单张超过上限整张丢弃，绝不留半张（半张图会让查看器解码失败还占着缓存额度）。",
  video_max_mb: "1–4096 MB，默认 100。口径来自实测：original 档视频均值 19.4MB。超限的视频不落盘，轮播与详情继续用远程直链播放；已落盘的视频不受此值影响。",
  fetch_deadline_s: "5–3600 秒，默认 120，是「单帧」在线预算（连接＋重连＋落盘的墙钟上限）。后台补帧按待补帧数放大总预算，超时后剩余帧本轮不下载，下次打开详情继续（已存在即跳过）。",
  gallery_display_width: "256–4096 px，默认 1440，只影响查看器的显示档。实测：original 均值 3235KB，width=1440 为 609KB，width=460 为 102KB；图片本身不大于该值时按实际宽度取，不会上采样（实测一张 682KB 的窄图被顶成 1.2MB，所以必须按实际宽度收）。保存图片与复制图片走原图档；get_gallery_cached 按当前显示档读缓存，档位在设置里改动后按新档重新命中。",
  gallery_display_quality: "40–100，默认 80，与显示宽度组合后实测均值 461KB。代价要说清：C 站 width=/quality= 转码会剥掉 EXIF 与 UserComment，显示档读不到原图内嵌生成参数，查看器会标注“生成参数未从原图读取”，完整参数仍按原图档或 C 站接口取。",
  images_dir_autofill: "开启后每次打开模型详情，后台把该模型缺的示例图补齐到**权重自己所在的那个文件夹**（2.9.x 起不再另建「模型名.images」子目录，图与权重同级）——这是往你的模型目录写文件，不是 bug。下载完成后也走同一条链路补一次（以前只有打开详情才补，扩展发起的下载因此永远只剩一张封面）。节奏：同时只 1 个任务、任务内串行 1 张、后来的排进队尾、已存在即跳过；静帧按 image_max_mb、视频按 video_max_mb 计量，条数受「每个模型最多补齐示例图张数」与「每个模型最多落几条视频」两个设置管（视频默认不限，2026-10-29 起不再写死 3 条）。磁盘余量不足会跳过并在详情里写明原因。不想让软件动模型目录就在这里关闭，或点详情进度行里的取消；关闭只影响后续补帧，已落盘的帧保留。存量库里老的「模型名.images」目录继续可读，本次不搬家。",
  max_images_per_model: "0–200，默认 5：自动补齐时每个模型最多存几张示例图（静帧与视频首帧都算一张）。触发点是「下载完成」和「打开详情」两处，走同一条串行补帧链路。填 0 = 两处都不自动补，只留封面；详情里的「下载全部示例图」按钮不受此值限制，按字面意思下全部。这个开关以前只是个摆设（没有任何代码读它），2.9.0 起才真起作用。",
  video_limit_per_model: "0–200，默认 0 = 不限：每个模型最多落几条视频原片。以前是代码里写死的 3，遇到示例全是视频的模型（实测有 9/9 全视频的）就只落 3 条且一声不吭，用户只能翻目录才发现少了什么。现在默认不限，真正管带宽的是磁盘剩余空间与单条体积上限两道闸；被本项挡掉的条数会出现在任务收尾的 postprocess.media 与补帧进度里，不再是静默截断。",
  pointer_effects: "仅在本软件内绘制波纹与几何拖尾，不安装全局鼠标钩子。静止、切后台或关闭时停止绘制。",
  pointer_effect_quality: "轻量档限制 30 FPS、粒子数和像素比例；软件渲染或较慢机器优先选择轻量档。",
};
let settingsCategory = "general";
let historyItems = [];
let historyPage = 1;
let historyTotal = 0;
let historyAllTotal = 0;
let historyPages = 1;
let historyServerPaged = false;
let historySearchTimer = 0;
let historyRequest = 0;
let historyRetryableIds = [];
let historyPageIds=[];
const historySelectedIds=new Set();
let historyRenderSignature="";
const historyThumbCache=new Map(),historyThumbRequests=new Map();

function settingCategory(key, oldGroup) {
  if(PERFORMANCE_SETTING_KEYS.has(key))return "performance";
  if(key.startsWith("shortcuts_"))return "shortcuts";
  if (ADVANCED_SETTING_KEYS.has(key)) return "advanced";
  return ({ "基本": "general", "下载": "download", "界面": "appearance", "网络": "network", "翻译": "translation", "归档": "general" })[oldGroup] || "advanced";
}
// Fallback for older/sparse configs as well as the isolated preview. Keep in sync with config.DEFAULTS.
const SETTING_NUMBER_DEFAULTS=Object.freeze({max_concurrent_downloads:5,download_connections_per_file:8,download_timeout:60,download_retry:5,hash_threads:4,name_scroll_speed:70,name_scroll_start_pause:350,name_scroll_end_pause:250,window_wait_seconds:30,effects_fps_limit:60,gallery_cache_mb:1024});
function settingRow(key, label, type, opts, tip) {
  if(String(key||'').startsWith('translation_')){label=CFTI18n.t('translation.'+key);tip=CFTI18n.t('translation.help');}
  if(key==='route_type_dirs'){label=CFTI18n.t('settings.routeTypeDirs');tip=CFTI18n.t('settings.routeTypeDirsHelp');}
  const value = (key==='translation_provider'?(state.cfg[key]||(state.cfg.baidu_appid&&state.cfg.baidu_key?'baidu':'mymemory')):state.cfg[key]) ?? ({...SETTING_NUMBER_DEFAULTS,ui_text_size:"standard",window_appearance:"theme",performance_profile:"custom",ui_animations:true,pause_effects_while_dragging:true,download_cover:true})[key];
  const numberDefault=SETTING_NUMBER_DEFAULTS[key];
  const numericHint=type==='number'&&numberDefault!==undefined?' data-default="'+numberDefault+'" placeholder="默认 '+numberDefault+'"':'';
  const id = "setting-" + key;
  const attrs = ' id="' + id + '" data-key="' + key + '" aria-label="' + esc(label) + '" aria-describedby="' + id + '-help"';
  let input = "";
  if(type === "modelcards") return window.CFTModelCards.settingsMarkup();
  if (type === "bool") {
    input = '<label class="setting-switch"><input type="checkbox"' + attrs + ((["zebra_rows","integrated_titlebar"].includes(key) ? value !== false : value) ? " checked" : "") + '/><span>开启</span></label>';
  } else if (type === "select") {
    input = '<select class="input"' + attrs + '>' + opts.map((o) => {
      const val = Array.isArray(o) ? o[0] : o;
      const text = Array.isArray(o) ? o[1] : o;
      return '<option value="' + esc(val) + '"' + (String(value) === String(val) ? " selected" : "") + '>' + esc(text) + '</option>';
    }).join("") + '</select>';
  } else if (type === "font") {
    input = '<select hidden'+attrs+'><option value="">软件默认字体</option>' + (value ? '<option selected value="'+esc(value)+'">'+esc(value)+'</option>' : '') + '</select><button type="button" class="input font-choice" id="fontChoice" aria-haspopup="dialog" aria-expanded="false" aria-controls="fontMenu" aria-label="选择字体与回退顺序"><span>'+esc(value || '主题默认字体组合')+'</span><span aria-hidden="true">＋</span></button><div class="font-preview"><span id="fontPreviewName"></span><p>模型管理 · Model Library · 0123456789</p><small id="fontListStatus">正在读取 Windows 已安装字体…</small></div>';
  } else if (type === "range") {
    const fallback={masonry_card_width:220,model_grid_size:220,model_page_size:60,model_glow_opacity:100}[key]??opts[0],numeric=value!=null&&value!==''&&Number.isFinite(Number(value))?Number(value):fallback,unit=key==='model_glow_opacity'?'%':key==='model_page_size'?' 个':' px',output=key==='masonry_card_width'?'masonrySizeSettings':'setting-'+key+'-output';
    input = '<div class="setting-range"><input type="range"'+attrs+' min="'+opts[0]+'" max="'+opts[1]+'" step="'+opts[2]+'" value="'+numeric+'"/><output id="'+output+'">'+numeric+unit+'</output></div>';
  } else if (type === "dirs") {
    const dirs = (Array.isArray(value) && value.length) ? value : (state.cfg.models_dir ? [state.cfg.models_dir] : []);
    input = '<textarea class="input" rows="3"' + attrs + ' placeholder="D:\\ComfyUI\\models&#10;D:\\WebUI\\models&#10;\\\\192.168.1.10\\models（局域网共享）">' + esc(dirs.join("\n")) + '</textarea>' +
      '<button type="button" class="btn" data-dirtest="' + key + '">测试连接</button>';
  } else if (type === "json") {
    const obj = value && typeof value === "object" && !Array.isArray(value) ? value : {};
    input = '<textarea class="input" rows="2" data-value-type="json"' + attrs + ' placeholder=\'{"loras": "E:\\\\loras"}\'>' + esc(Object.keys(obj).length ? JSON.stringify(obj) : "") + '</textarea>';
  } else if (type === "dir") {
    const ph = key === "comfyui_models_root" ? "填 ComfyUI 的 models 根目录，如 D:\\ComfyUI\\models" : "使用默认下载目录";
    input = '<div class="dir-pick"><input class="input"' + attrs + ' value="' + esc(value || "") + '" readonly placeholder="' + esc(ph) + '"/>' +
      '<button type="button" class="btn" data-dirpick="' + key + '">' + _icon("folder") + '选择</button><button type="button" class="btn" data-dirclear="' + key + '">清除</button></div>';
  } else if (type === "password") {
    input = '<div class="pwd-wrap"><input class="input" type="password"' + attrs + ' value="' + esc(value || "") + '"/><button type="button" class="pwd-eye btn" data-eye="' + key + '" aria-label="显示或隐藏' + esc(label) + '">显示</button></div>';
  } else if (type === "color") {
    input = '<input class="appearance-color" type="color"' + attrs + ' value="' + esc(/^#[0-9a-f]{6}$/i.test(value || "") ? value : "#60a5fa") + '"/>';
  } else {
    input = '<input class="input" type="' + (type === "number" ? "number" : "text") + '"' + attrs + numericHint + (key === "window_wait_seconds" ? ' min="30" max="600" step="1"' : key === "effects_fps_limit" ? ' min="0" max="360" step="1"' : key === "name_scroll_speed" ? ' min="10" max="240" step="5"' : ["name_scroll_start_pause","name_scroll_end_pause"].includes(key) ? ' min="0" max="5000" step="50"' : key === "gallery_cache_mb" ? ' min="64" max="65536" step="1"' : key === "image_max_mb" ? ' min="1" max="2000" step="1"' : key === "video_max_mb" ? ' min="1" max="4096" step="1"' : key === "fetch_deadline_s" ? ' min="5" max="3600" step="1"' : key === "gallery_display_width" ? ' min="256" max="4096" step="1"' : key === "gallery_display_quality" ? ' min="40" max="100" step="1"' : "") + ' value="' + esc(value == null ? "" : value) + '"/>';
  }
  if(key === "window_appearance") input += '<p id="windowAppearanceStatus" role="status"></p>';
  const help = tip || "保持默认即可，按需要调整。";
  const i18nLabel = key==='download_cover'?'settings.cover.local':(key==='route_type_dirs'?'settings.routeTypeDirs':'');
  const i18nHelp = key==='download_cover'?'settings.cover.localHelp':(key==='route_type_dirs'?'settings.routeTypeDirsHelp':'');
  return '<div class="setting-row" data-setting-key="' + key + '" data-setting-search="' + esc((label + " " + help + " " + key).toLowerCase()) + '">' +
    '<div class="setting-copy"><label '+(i18nLabel?'data-i18n="'+i18nLabel+'" ':'')+'for="' + id + '">' + esc(i18nLabel?CFTI18n.t(i18nLabel):label) + '</label><p '+(i18nHelp?'data-i18n="'+i18nHelp+'" ':'')+'id="' + id + '-help">' + esc(i18nHelp?CFTI18n.t(i18nHelp):help) + '</p></div><div class="setting-control">' + input + '</div></div>';
}

function parseOrganizeRules(raw) {
  const rules = [], errors = [];
  String(raw || "").split(/\r?\n/).forEach((line, i) => {
    if (!line.trim()) return;
    const match = line.match(/^\s*(.+?)\s*(?:->|=>|→)\s*(.+?)\s*$/);
    if (!match) { errors.push("第 " + (i + 1) + " 行：请按 关键词 -> 文件夹 填写"); return; }
    const keywords = match[1].split(/[,，]/).map(s => s.trim()).filter(Boolean);
    const folder = match[2].trim();
    if (!keywords.length || !folder || /[\\/:*?"<>|]/.test(folder) || /^\.+$/.test(folder) || /[. ]$/.test(folder)) {
      errors.push("第 " + (i + 1) + " 行：目标需为单个合法文件夹名称，不是完整路径"); return;
    }
    rules.push({keywords, folder});
  });
  return {rules, errors};
}
function buildWorkbenchSettings() {
  const grouped = Object.fromEntries(SETTINGS_CATEGORIES.map(c => [c.id, []]));
  for (const [oldGroup, key, label, type, opts] of SETTING_FIELDS) {
    grouped[settingCategory(key, oldGroup)].push(settingRow(key, label, type, opts, WORKBENCH_SETTING_HELP[key] || SETTING_TIPS[key]));
  }
  grouped.general.push('<div class="setting-row storage-row" data-setting-search="数据 储存 存储 配置 历史 缓存 exe 位置 directory"><div class="setting-copy"><label for="storageNewPath">软件信息储存位置</label><p>默认在 EXE 旁。可迁移配置、任务、历史、图文缓存等软件数据；模型文件不会移动。原数据保留。目录含账号配置，请使用个人专用目录。</p><p id="storageCurrent">正在读取…</p><p id="storageWarning" role="status"></p></div><div class="setting-control"><input class="input" id="storageNewPath" placeholder="输入完整的专用目录路径" aria-label="软件数据新目录"/><div class="storage-actions"><button type="button" class="btn" id="storagePick">'+_icon('folder')+'选择目录</button><button type="button" class="btn" id="storageSuggested">个人数据目录</button><button type="button" class="btn" id="storageDefault">EXE 旁</button><button type="button" class="btn btn-primary" id="storageMigrate">'+_icon('check')+'迁移并使用</button></div><p id="storageResult" role="status"></p></div></div>');
  grouped.performance.push('<div class="setting-row"><div class="setting-copy"><label>已查看原图缓存</label><p>仅删除软件原图与生成信息缓存，不删除模型或已保存图片。</p></div><div class="setting-control"><button class="btn" id="clearGalleryCache" type="button">清理原图缓存</button></div></div>');
  grouped.advanced.push('<div class="setting-row" data-setting-search="浏览器 打开 软件页面 手动"><div class="setting-copy"><label>临时打开浏览器页面</label><p>只在本次另开同一后台的网页，不改长期启动方式。以后都用浏览器，请选择“启动界面 → 浏览器启动”。</p></div><div class="setting-control"><button type="button" class="btn" id="openBrowserPage">'+_icon('external')+'仅本次打开浏览器</button></div></div>');
  grouped.organize.push(settingRow("target_env", "目标部署环境", "select", [["", "请先选择环境"], ["webui", "WebUI / Forge"], ["comfyui", "ComfyUI"]], WORKBENCH_SETTING_HELP.target_env));
  grouped.organize.push(settingRow("organize_mode", "整理方式", "select", [["manual", "手动选文件夹（推荐新手）"], ["civitai", "按 C 站标签自动分类"], ["rules", "按关键词规则分类"]], WORKBENCH_SETTING_HELP.organize_mode));
  grouped.organize.push('<div class="setting-row rules-row" id="organizeRulesRow" data-setting-search="分类规则 关键词 文件夹 organize_rules"><div class="setting-copy"><label for="organizeRules">关键词规则</label><p>每行一条，英文或中文逗号分隔多个关键词。越具体的规则放在越前面。</p><button class="btn" type="button" id="insertRuleExample">' + _icon("plus") + '插入示例</button></div><div class="setting-control"><textarea class="input rules" id="organizeRules" rows="6" placeholder="写实, realistic -> 写实模型&#10;水彩, watercolor -> 水彩风格">' + esc((state.cfg.organize_rules || []).map(r => (r.keywords || []).join(", ") + " -> " + r.folder).join("\n")) + '</textarea><p id="ruleValidation" role="status"></p></div></div>');
  const guide = '<aside class="organize-guide" aria-label="分类规则使用介绍"><h3>' + _icon("info") + '怎么使用分类规则？</h3><ol><li>先在“目录与账号”配置模型管理目录。</li><li>选择 WebUI / Forge 或 ComfyUI 环境。</li><li>新手选“手动”；想自动整理再选标签或关键词规则。</li><li>保存后到“模型管理”勾选模型，点击“整理模型”。</li></ol><hr/><h4>三种方式有什么区别？</h4><p><b>手动：</b>由你逐个选目标文件夹，不需要写规则。</p><p><b>C 站标签：</b>按类型、基础模型和标签整理；需要已有 C 站元数据，没有时先反向解析。</p><p><b>关键词：</b>检查文件名、C 站模型名及标签；不分大小写，任意关键词包含匹配即可。</p><h4>关键词规则示例</h4><code>写实, realistic -&gt; 写实模型</code><p>“portrait_realistic.safetensors”会进入该模型所属根目录下的“写实模型”。目标填文件夹名，不要填完整路径。</p><p>从上到下采用第一条命中的规则；没有命中则保持原位。主文件及相关元数据 / 封面一起整理。</p><p class="organize-note">保存设置不会移动文件。建议先选少量模型试用；误整理可使用模型管理中的“恢复误整理”。</p></aside>';
  const appearance = '<div class="appearance-preview"><span class="appearance-swatch"></span><span id="appearancePreview">实时预览</span><button class="btn" type="button" id="resetAppearance">恢复外观默认</button></div>';
  const translation = '<div class="bd-links"><h3>还没有百度翻译账号？</h3>' + BAIDU_LINKS.map(l => '<button type="button" class="btn bd-link" data-url="' + esc(l.url) + '">' + _icon("external") + '<span class="bd-link-label">' + esc(l.label) + '</span><span class="bd-link-desc">' + esc(l.desc) + '</span></button>').join("") + '</div>';
  const maintenance = '<div class="maintenance-grid"><div class="setting-row maintenance-item" data-setting-search="示例图 图片缓存 清理 回收站 images"><h3>示例图</h3><p>把模型旁的示例帧（<主干>_image_NN / _video_NN）与老版 .images 图片集一起移入回收站。不会删除模型主文件和独立封面。执行前会列出范围并确认。</p><button class="btn" id="btnCleanImgCache">' + _icon("trash") + '清理示例图</button></div><div class="setting-row maintenance-item" data-setting-search="排查 日志 入门 帮助 引导"><h3>排查与入门</h3><p>遇到问题先查看日志；首次使用可重新打开配置引导。</p><button class="btn" type="button" data-workbench-proxy="openLogs">' + _icon("folder") + '打开日志</button><button class="btn" type="button" data-workbench-proxy="btnOnboarding">' + _icon("info") + '使用引导</button></div></div>';
  const performanceOrder=[...PERFORMANCE_SETTING_KEYS];
  grouped.performance.sort((a,b)=>{const rank=html=>{const key=html.match(/data-setting-key="([^"]+)"/)?.[1],i=performanceOrder.indexOf(key);return i<0?999:i;};return rank(a)-rank(b);});
  const form = $("#settingsForm");
  form.innerHTML = '<div class="settings-search"><label for="settingsSearch">' + _icon("search") + '</label><input class="input" id="settingsSearch" type="search" placeholder="搜索设置，例如：代理、路径、翻译" aria-label="搜索设置"/><span id="settingsSearchCount" aria-live="polite"></span><span id="settingsDirty" role="status">已保存</span></div><div class="settings-workspace"><div class="settings-nav" role="tablist" aria-label="设置分类" aria-orientation="vertical">' + SETTINGS_CATEGORIES.map(c => '<button class="settings-tab" type="button" role="tab" id="settings-tab-' + c.id + '" aria-controls="settings-' + c.id + '" data-settings-category="' + c.id + '">' + _icon(c.icon) + '<span>' + c.label + '</span></button>').join("") + '</div><div class="settings-panels">' + SETTINGS_CATEGORIES.map(c => '<section class="settings-category" role="tabpanel" id="settings-' + c.id + '" data-settings-panel="' + c.id + '" aria-labelledby="settings-tab-' + c.id + '"><header><h3>' + c.label + '</h3><p>' + c.description + '</p></header>' +
    (c.id === "appearance" ? appearance : "") + (c.id === "organize" ? '<div class="organize-layout"><div>' : "") + grouped[c.id].join("") + (c.id === "organize" ? '</div>' + guide + '</div>' : "") + (c.id === "translation" ? translation : "") + (c.id === "maintenance" ? maintenance : "") + '</section>').join("") + '<p class="settings-empty" id="settingsEmpty" hidden>没有匹配的设置，试试“下载”“路径”或“主题”。</p></div></div>';
  form.querySelectorAll("[data-settings-category]").forEach(b => b.addEventListener("click", () => showSettingsCategory(b.dataset.settingsCategory)));
  $("#settingsSearch").addEventListener("input", filterWorkbenchSettings);
  applyWorkbenchThemeOptions();
  setModelListSize(state.cfg.model_list_size,false);
  showSettingsCategory(settingsCategory);
  applyCustomUi();
  updateRulesGuide();
  refreshLocalFontOptions();
  refreshStorageInfo();
  if(typeof renderShortcutSettings === "function")renderShortcutSettings();
  if(typeof captureSettingsBaseline === "function")captureSettingsBaseline();
  window.CFTEndfieldSettings?.refresh();
}
let masonrySaveTimer=0,masonryMenuCloseTimer=0;
function openMasonrySizeMenu(){
  closeListSizeMenu();
  if(typeof state==='undefined' || !['masonry','grid'].includes(state.mmView))return;
  clearTimeout(masonryMenuCloseTimer);$('#mmViewSeg').classList.add('size-menu-open');
  $(state.mmView==='grid'?'#mmViewGrid':'#mmViewMasonry').setAttribute('aria-expanded','true');syncModelImageSizeControl();positionMasonrySizeMenu();
}
function positionMasonrySizeMenu(){
  const menu=$('#mmImageSizeControl'),anchor=$(state.mmView==='grid'?'#mmViewGrid':'#mmViewMasonry');if(!menu || !$('#mmViewSeg').classList.contains('size-menu-open'))return;
  const rect=anchor.getBoundingClientRect(),box=menu.getBoundingClientRect(),z=Number(document.documentElement.style.zoom)||1;
  const x=Math.max(8,Math.min(rect.right-box.width,innerWidth-box.width-8));
  const y=rect.bottom+6+box.height<innerHeight-8?rect.bottom+6:Math.max(8,rect.top-box.height-6);
  Object.assign(menu.style,{left:x/z+'px',top:y/z+'px',right:'auto'});
}
function closeMasonrySizeMenu(){
  clearTimeout(masonryMenuCloseTimer);$('#mmViewSeg')?.classList.remove('size-menu-open');
  $('#mmViewMasonry')?.setAttribute('aria-expanded','false');$('#mmViewGrid')?.setAttribute('aria-expanded','false');
}

function setMasonrySize(value,save=false) {
  const width=Math.max(140,Math.min(420,Math.round((Number(value)||220)/10)*10));
  const previousWidth=(state.cfg||{}).masonry_card_width;   // state.cfg 可能尚未加载
  document.documentElement.style.setProperty('--model-card-width',width+'px');
  if(typeof state!=='undefined' && state.cfg)state.cfg.masonry_card_width=width;
  if(Number(previousWidth)!==width)window.dispatchEvent(new Event('cft:model-card-size'));
  const control=$('#mmImageSizeControl');if(control){control.hidden=typeof state==='undefined' || !['masonry','grid'].includes(state.mmView);if(control.hidden)closeMasonrySizeMenu();}
  for(const id of ['mmImageSize','setting-masonry_card_width']){const input=document.getElementById(id);if(input&&(id!=='mmImageSize'||state.mmView!=='grid'))input.value=width;}
  for(const id of ['mmImageSizeValue','masonrySizeSettings']){const label=document.getElementById(id);if(label&&(id!=='mmImageSizeValue'||state.mmView!=='grid'))label.textContent=width+' px';}
  syncModelImageSizeControl();
  if(save){clearTimeout(masonrySaveTimer);masonrySaveTimer=setTimeout(()=>api.call('save_config',{masonry_card_width:width}).catch(()=>setStatus('图片大小保存失败')),350);}
}
function syncModelImageSizeControl(){const grid=state.mmView==='grid',input=$('#mmImageSize'),menu=$('#mmImageSizeControl');if(!input||!menu)return;input.min=grid?'100':'140';input.max=grid?'500':'420';input.value=Number(grid?state.cfg.model_grid_size||220:state.cfg.masonry_card_width||220);const label=(grid?'方格':'瀑布流')+'图片大小';input.setAttribute('aria-label',label);menu.setAttribute('aria-label',label);$('#mmImageSizeValue').textContent=input.value+' px';}
function setActiveModelImageSize(value){if(state.mmView==='grid')window.CFTModelManagement?.setGridSize(value,true);else setMasonrySize(value,true);syncModelImageSizeControl();}
const MODEL_LIST_SIZES = {3:['完整 · 最大','封面、名称、文件名、作者'],2:['紧凑 · 无封面/作者','名称、本地文件名'],1:['极简 · 名称精简','隐藏封面/作者/本地名；基础、版本等信息列保留']};
let listSaveTimer=0,listMenuCloseTimer=0,listPersistedSize=null,listSaveGeneration=0;
function closeListSizeMenu(){
  clearTimeout(listMenuCloseTimer);$('#mmViewSeg')?.classList.remove('list-size-menu-open');
  $('#mmViewList')?.setAttribute('aria-expanded','false');
}
function openListSizeMenu(){
  if(state.mmView!=='list')return;
  closeMasonrySizeMenu();clearTimeout(listMenuCloseTimer);$('#mmViewSeg').classList.add('list-size-menu-open');
  $('#mmViewList').setAttribute('aria-expanded','true');positionListSizeMenu();
}
function positionListSizeMenu(){
  const menu=$('#mmListSizeControl'),anchor=$('#mmViewList');if(!menu || !$('#mmViewSeg').classList.contains('list-size-menu-open'))return;
  const rect=anchor.getBoundingClientRect(),box=menu.getBoundingClientRect(),z=Number(document.documentElement.style.zoom)||1;
  const x=Math.max(8,Math.min(rect.right-box.width,innerWidth-box.width-8));
  const y=rect.bottom+6+box.height<innerHeight-8?rect.bottom+6:Math.max(8,rect.top-box.height-6);
  Object.assign(menu.style,{left:x/z+'px',top:y/z+'px',right:'auto'});
}
function setModelListSize(value,save=false){
  const n=Number(value),size=Number.isFinite(n)?Math.max(1,Math.min(3,Math.round(n))):3;
  if(listPersistedSize===null)listPersistedSize=size;
  const previous=Number(state.cfg.model_list_size || 3),info=MODEL_LIST_SIZES[size];
  state.cfg.model_list_size=size;document.documentElement.dataset.modelListSize=String(size);
  for(const id of ['mmListSize','setting-model_list_size']){const input=document.getElementById(id);if(input)input.value=String(size);}
  $('#mmListSize')?.setAttribute('aria-valuetext',info[0]);
  if($('#mmListSizeValue'))$('#mmListSizeValue').textContent=info[0];
  if($('#mmListSizeHint'))$('#mmListSizeHint').textContent=info[1];
  const menu=$('#mmListSizeControl');if(menu){menu.hidden=state.mmView!=='list';if(menu.hidden)closeListSizeMenu();}
  if(state.mmView==='list')mmApplyCols();
  if(save){
    if(size===3 && previous<3)loadThumbs(0);
    clearTimeout(listSaveTimer);const generation=++listSaveGeneration;
    listSaveTimer=setTimeout(async()=>{
      try{if(!await api.call('save_config',{model_list_size:size}))throw Error('save');listPersistedSize=size;}
      catch(_){if(generation===listSaveGeneration)setModelListSize(listPersistedSize,false);setStatus('列表大小保存失败，已恢复上次保存的档位');}
    },350);
  }
  positionListSizeMenu();
}
function bindModelListSize(){
  const anchor=$('#mmViewList'),menu=$('#mmListSizeControl');
  for(const el of [anchor,menu]){
    el.addEventListener('pointerenter',openListSizeMenu);
    el.addEventListener('pointerleave',()=>{listMenuCloseTimer=setTimeout(closeListSizeMenu,160);});
    el.addEventListener('focusin',openListSizeMenu);
  }
  anchor.addEventListener('click',()=>setTimeout(openListSizeMenu,0));
  anchor.addEventListener('keydown',e=>{if(e.key==='ArrowDown'){openListSizeMenu();$('#mmListSize').focus();e.preventDefault();}});
  menu.addEventListener('input',e=>{if(e.target.id==='mmListSize')setModelListSize(e.target.value,true);});
  for(const surface of [anchor,menu])surface.addEventListener('wheel',e=>{if(e.ctrlKey || e.metaKey || e.altKey)return;e.preventDefault();setModelListSize(Number(state.cfg.model_list_size || 3)+(e.deltaY<0?1:-1),true);},{passive:false});
  document.addEventListener('pointerdown',e=>{if(!e.target.closest('#mmViewSeg'))closeListSizeMenu();});
  document.addEventListener('focusin',e=>{if(!e.target.closest('#mmViewSeg'))closeListSizeMenu();});
  document.addEventListener('keydown',e=>{if(e.key==='Escape' && $('#mmViewSeg').classList.contains('list-size-menu-open')){anchor.focus();closeListSizeMenu();e.preventDefault();e.stopImmediatePropagation();}},true);
  document.addEventListener('scroll',positionListSizeMenu,true);window.addEventListener('resize',positionListSizeMenu);window.addEventListener('cft:zoom',positionListSizeMenu);
}
window.addEventListener('cft:config-saved',e=>{if(e.detail?.model_list_size!==undefined)listPersistedSize=Math.max(1,Math.min(3,Math.round(Number(e.detail.model_list_size)||3)));});
let localFontRequest=null;
let localFontFamilies=[];
async function refreshLocalFontOptions() {
  const select=$('[data-key="ui_font"]');if(!select)return;
  initFontPicker(); // 枚举失败或缓慢时，默认字体选项仍可操作。
  try{
    localFontRequest ||= api.call('get_local_fonts');
    const result=await localFontRequest;
    if(!select.isConnected)return;
    const fonts=Array.isArray(result?.fonts)?result.fonts:[];localFontFamilies=fonts;
    const current=String(state.cfg.ui_font || '');
    select.innerHTML='<option value="">软件默认字体</option>'+fonts.map(font=>'<option value="'+esc(font)+'">'+esc(font)+'</option>').join('');
    if(current && !fonts.includes(current))select.insertAdjacentHTML('beforeend','<option value="'+esc(current)+'">'+esc(current)+'（当前未找到）</option>');
    select.value=current;
    syncFontChoice();if(fontPicker){filterFontMenu();renderFontSelection();}
    $('#fontListStatus').textContent=fonts.length?'已读取 '+fonts.length+' 个本地字体族；中文显示取决于字体字形覆盖。':result?.msg || '无法读取本地字体，使用默认字体。';
  }catch(e){if($('#fontListStatus'))$('#fontListStatus').textContent='字体读取失败，仍可使用默认字体。';}
}
let storageInfo={};
async function refreshStorageInfo() {
  const current=$('#storageCurrent');if(!current)return;
  try{
    storageInfo=await api.call('get_data_storage_info') || {};
    if(!current.isConnected)return;
    current.textContent='当前：'+(storageInfo.current || '软件目录');
    $('#storageNewPath').value=storageInfo.current || '';
    $('#storageWarning').textContent=storageInfo.warning || '';
  }catch(e){current.textContent='数据位置读取失败，请稍后重试。';}
}
async function askStorageConfirm(message) {
  // 只认应用内确认框（可被 AI 一键关闭）。没有它就当作取消：
  // 原生 confirm 会卡死整条 JS，cft_dismiss_ui 也够不到它。
  if (typeof confirmBox !== 'function') {
    const result=$('#storageResult');if(result)result.textContent='确认框不可用，已取消；数据位置未改动。';
    return false;
  }
  return confirmBox(message);
}
async function migrateStorageFromSettings() {
  const directory=$('#storageNewPath').value.trim();
  if(!directory){$('#storageResult').textContent='请先选择或填写完整路径';return;}
  if(!await askStorageConfirm('将软件配置、任务、历史和缓存复制到所选目录并切换？原数据保留，模型文件不移动。'))return;
  const button=$('#storageMigrate');button.disabled=true;
  document.body.classList.add('storage-busy');
  let result;
  try{
    result=await api.call('migrate_data_storage',directory,false);
    if(result?.need_confirm){
      if(!await askStorageConfirm(result.msg+'\n涉及：'+(result.conflicts || []).join('、')))return;
      result=await api.call('migrate_data_storage',directory,true);
    }
    $('#storageResult').textContent=result?.msg || '数据迁移没有返回结果';
    if(result?.ok){await refreshStorageInfo();await refreshDownloadHistoryIfVisible();}
  }catch(e){$('#storageResult').textContent='迁移失败；请检查目录权限，原数据仍保留。';}
  finally{button.disabled=false;document.body.classList.remove('storage-busy');}
}
function showSettingsCategory(id) {
  settingsCategory = SETTINGS_CATEGORIES.some(c => c.id === id) ? id : "general";
  const search = $("#settingsSearch");
  if (search) search.value = "";
  filterWorkbenchSettings();
  window.CFTEndfieldSettings?.categoryChanged();
}
// Keep dormant preferences intact, but do not offer controls whose effect is overridden.
function isWorkbenchSettingRelevant(key) {
  const theme=document.documentElement.dataset.theme,endfield=['dark_endfield','light_endfield'].includes(theme);
  if(String(key||'').startsWith('download_hud_')&&key!=='download_hud_enabled'&&key!=='download_hud_motion')return state.cfg.download_hud_enabled!==false;
  if(key==='download_hud_motion'&&state.cfg.download_hud_enabled===false)return false;
  if(String(key||'').startsWith('translation_')&&key!=='translation_provider')return ['deepseek','opencode','custom'].includes(document.getElementById('setting-translation_provider')?.value||state.cfg.translation_provider);
  if(['baidu_appid','baidu_key'].includes(key))return (document.getElementById('setting-translation_provider')?.value||state.cfg.translation_provider||((state.cfg.baidu_appid&&state.cfg.baidu_key)?'baidu':'mymemory'))==='baidu';
  if(key==='endfield_parallax')return endfield;
  if(['window_appearance','ambient_bg'].includes(key))return !endfield;
  if(['custom_accent_enabled','custom_accent'].includes(key)&&endfield)return false;
  if(key==='custom_accent')return !!state.cfg.custom_accent_enabled;
  return true;
}
function filterWorkbenchSettings() {
  closeFontMenu();
  const q = ($("#settingsSearch")?.value || "").trim().toLowerCase();
  let total = 0;
  $$("[data-settings-panel]").forEach(panel => {
    let matches = 0;
    panel.querySelectorAll(".setting-row").forEach(row => {
      const themeVisible = isWorkbenchSettingRelevant(row.dataset.settingKey);
      const match = themeVisible && (!q || (row.dataset.settingSearch || "").includes(q));
      row.hidden = !match;
      if (match) matches++;
    });
    total += matches;
    panel.hidden = q ? !matches : panel.dataset.settingsPanel !== settingsCategory;
    panel.querySelectorAll(".organize-guide, .appearance-preview, .bd-links").forEach(el => el.hidden = !!q);
  });
  $$("[data-settings-category]").forEach(tab => {
    const active = !q && tab.dataset.settingsCategory === settingsCategory;
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-selected", String(active));
    tab.tabIndex = active || q ? 0 : -1;
  });
  const counter = $("#settingsSearchCount");
  if (counter) counter.textContent = q ? total + " 项匹配" : "";
  const empty = $("#settingsEmpty");
  if (empty) empty.hidden = !q || total > 0;
}
function applyWorkbenchThemeOptions() {
  const zebra = document.querySelector('[data-key="zebra_rows"]');
  if (zebra) { zebra.disabled = false; zebra.checked = state.cfg.zebra_rows !== false; }
  if ($("#settingsSearch")) filterWorkbenchSettings();
}
function updateRulesGuide() {
  const input = $("#organizeRules");
  if (!input) return;
  const parsed = parseOrganizeRules(input.value);
  $("#ruleValidation").textContent = parsed.errors.length ? parsed.errors.join("；") : parsed.rules.length + " 条有效规则 · 保存后在模型管理中执行";
  $("#ruleValidation").classList.toggle("invalid", !!parsed.errors.length);
}
function markSettingsDirty() {
  const badge = $("#settingsDirty");
  if (badge) { badge.textContent = "有未保存更改"; badge.classList.add("dirty"); }
}

async function refreshDownloadHistory() {
  const request = ++historyRequest;
  const page = Math.max(1, historyPage);
  const query = ($("#dlHistorySearch")?.value || "").trim();
  const statusFilter = $("#dlHistoryStatusFilter")?.value || "all";
  const categoryFilter = $("#dlHistoryCategoryFilter")?.value || "";
  try {
    const response = await api.call("get_download_history", page, 100, query, null, statusFilter === "all" ? "" : statusFilter, true, categoryFilter);
    if (request !== historyRequest) return;
    historyItems = Array.isArray(response) ? response : (response && response.items) || [];
    historyServerPaged = !!(response && response.paged === true);
    if (historyServerPaged) {
      historyTotal = Number(response.total) || 0;
      historyAllTotal = Number(response.all_total) || historyTotal;
      historyPages = Math.max(1, Number(response.pages) || 1);
      historyPage = Math.max(1, Math.min(historyPages, Number(response.page) || page));
    } else {
      historyTotal = historyItems.length;
      historyAllTotal = historyItems.length;
      historyPages = Math.max(1, Math.ceil(historyTotal / 100));
      historyPage = Math.max(1, Math.min(historyPages, page));
    }
    const error = $("#dlHistoryError");
    error.textContent = response?.error || "";
    error.hidden = !error.textContent;
    renderDownloadHistory();
  } catch (e) {
    if (request !== historyRequest) return;
    const error = $("#dlHistoryError");
    error.textContent = "下载历史读取失败，请点击刷新重试。"; error.hidden = false;
  }
}
function refreshDownloadHistoryIfVisible() {
  const panel = $("#dlHistoryPanel");
  return panel && !panel.hidden ? refreshDownloadHistory() : Promise.resolve();
}
function historyT(key,vars){
  if(window.CFTI18n&&window.CFTI18n.t)return window.CFTI18n.t(key,vars);
  let text=key;if(vars)for(const [k,v] of Object.entries(vars))text=text.replaceAll("{"+k+"}",String(v));
  return text;
}
function historyStatusLabel(status){
  const key=status==="done"?"downloads.statusDone":status==="error"?"downloads.statusFailed":status==="canceled"?"downloads.statusCancelled":"";
  return key?historyT(key):status;
}
function historyRowCategory(row){
  if(!row)return "";
  if(typeof row.error_category==="string")return row.error_category;
  return typeof dlTaskCategory==="function"?dlTaskCategory(row):"";
}
function historyRowRetryable(row){
  if(!row)return false;
  if(typeof row.retryable==="boolean")return row.retryable;
  return row.status==="error"||row.status==="canceled";
}
function historyFilteredRows(categoryOverride){
  const q=($("#dlHistorySearch")?.value||"").trim().toLowerCase();
  const statusFilter=$("#dlHistoryStatusFilter")?.value||"all";
  const categoryFilter=categoryOverride!==undefined?categoryOverride:($("#dlHistoryCategoryFilter")?.value||"");
  const statusLabels={done:historyStatusLabel("done"),error:historyStatusLabel("error"),canceled:historyStatusLabel("canceled")};
  const visibleHistory=historyItems.filter(row=>window.CFTDownloadPresentation?.includeHistory(row)!==false);
  const rows=visibleHistory.filter(row=>{
    const hay=[row.filename,row.modelName,row.dest_dir,statusLabels[row.status],row.status,row.error,row.error_label,row.error_category].join(" ").toLowerCase();
    if(q&&!hay.includes(q))return false;
    if(statusFilter!=="all"&&row.status!==statusFilter)return false;
    if(categoryFilter==="retryable"){if(!historyRowRetryable(row))return false;}
    else if(categoryFilter&&historyRowCategory(row)!==categoryFilter)return false;
    return true;
  });
  return {q,statusFilter,categoryFilter,visibleHistory,rows};
}
function showHistoryBulkResult(message,isError){
  const el=$("#dlHistoryBulkResult");
  if(!el)return;
  el.textContent=message||"";
  el.classList.toggle("is-error",!!isError);
  el.hidden=!message;
}
function syncHistorySelection(){
  const ids=historySelectedIds;
  const rows=[...document.querySelectorAll("#dlHistoryTable tbody tr[data-history-id]")];
  for(const row of rows){
    const selected=ids.has(String(row.dataset.historyId));
    row.classList.toggle("is-selected",selected);
    const box=row.querySelector("[data-history-check]");
    if(box)box.checked=selected;
  }
  const pageIds=historyPageIds||[];
  const checkedOnPage=pageIds.filter(id=>ids.has(id)).length;
  const all=document.getElementById("dlHistorySelectAll");
  if(all){
    all.checked=pageIds.length>0&&checkedOnPage===pageIds.length;
    all.indeterminate=checkedOnPage>0&&checkedOnPage<pageIds.length;
    all.disabled=pageIds.length===0;
  }
  const count=ids.size;
  const countEl=$("#dlHistorySelectedCount");
  if(countEl)countEl.textContent=count?historyT("downloads.selectedCount",{count}):"";
  const retrySel=document.getElementById("dlHistoryRetrySelected");
  const delSel=document.getElementById("dlHistoryDeleteSelected");
  if(retrySel)retrySel.disabled=!count;
  if(delSel)delSel.disabled=!count;
}
function renderDownloadHistory() {
  const {q,statusFilter,categoryFilter,visibleHistory,rows}=historyFilteredRows();
  const status={done:historyStatusLabel("done"),error:historyStatusLabel("error"),canceled:historyStatusLabel("canceled")};
  const pages = historyServerPaged ? Math.max(1, historyPages) : Math.max(1, Math.ceil(rows.length / 100));
  historyPage = Math.max(1, Math.min(historyPage, pages));
  const signature=JSON.stringify([historyPage,q,statusFilter,categoryFilter,rows,historyServerPaged,historyTotal,historyAllTotal,pages,!!window.CFTDownloadPresentation,document.documentElement.dataset.endfield==='true',window.CFTDownloadPresentation?.groupSignature()]);
  if(signature===historyRenderSignature&&$("#dlHistoryTable tbody").children.length){syncHistorySelection();return;}
  historyRenderSignature=signature;
  const renderHistoryRow = row => {
    const selected=historySelectedIds.has(String(row.id));
    return '<tr data-history-id="' + esc(row.id) + '"'+(selected?' class="is-selected"':'')+' data-ef-complete="'+String(row.status==='done'&&row.verification_status!=='mismatch'&&!/SHA256 校验失败/.test(row.error||''))+'" data-history-group="'+esc(window.CFTDownloadPresentation?.groupKey(row).key||'legacy')+'"'+(window.CFTDownloadPresentation?.isGroupCollapsed(window.CFTDownloadPresentation.groupKey(row).key)?' hidden':'')+'><td class="c-file" title="' + esc(row.filename) + '"><label class="history-select-wrap" title="选择此记录"><input type="checkbox" class="dl-task-check" data-history-check="' + esc(row.id) + '" aria-label="选择历史记录 ' + esc(row.filename) + '"' + (selected?' checked':'') + '/></label><div class="history-thumb" data-history-thumb="' + esc(row.id) + '">' + _icon('image') + '</div><div class="history-file-copy"><div class="history-file-name">' + esc(row.filename) + '</div><div class="history-file-meta"><div class="file-subpath" title="' + esc(row.dest_dir) + '">' + esc(row.dest_dir || "") + '</div>' + (row.modelName ? '<div class="history-model">' + esc(row.modelName) + '</div>' : "") + '</div></div></td><td><span class="history-result ' + esc(row.status) + '">' + esc(row.verification_status==='mismatch' || /SHA256 校验失败/.test(row.error||'') ? (row.manual_binding ? '已关联 · 校验不一致' : '已下载 · 校验不一致') : status[row.status] || row.status) + '</span>' + (row.error || row.partial_cleanup_error ? '<div class="history-error" title="' + esc([row.error,row.partial_cleanup_error].filter(Boolean).join("；")) + '">' + esc([row.error,row.partial_cleanup_error].filter(Boolean).join("；")) + '</div>' : "") + '</td><td>' + fmtSize(row.total || row.downloaded) + '</td><td>' + (row.finished_at ? fmtTime(row.finished_at) : '时间未记录') + '</td><td>' + (row.status !== 'done' ? '<button class="btn btn-tiny primary" data-i18n="downloads.retry" data-history-retry="' + esc(row.id) + '">' + _icon('refresh') + esc(CFTI18n.t('downloads.retry')) + '</button>' + (row.model_url ? '<button class="btn btn-tiny" data-history-site="' + esc(row.id) + '">' + _icon('external') + '打开 C 站</button>' : '') : '<button class="btn btn-tiny" data-history-open="' + esc(row.id) + '"' + (row.dest_dir ? "" : " disabled") + '>' + _icon("folder") + '打开目录</button><button class="btn btn-tiny" data-history-save="' + esc(row.id) + '"' + (row.file_exists === false || row.status !== 'done' ? ' disabled' : '') + '>' + _icon('folder') + '保存到…</button><button class="btn btn-tiny" data-history-site="' + esc(row.id) + '"' + (row.model_url ? '' : ' disabled') + '>' + _icon('external') + '打开 C 站</button><button class="btn btn-tiny" data-history-info="' + esc(row.id) + '">' + _icon('info') + '模型信息</button>') + '<button class="btn btn-tiny" data-history-evidence="' + esc(row.id) + '" title="' + esc(CFTI18n.t("downloads.evidenceHint")) + '">' + _icon('info') + esc(CFTI18n.t("downloads.evidence")) + '</button><button class="btn btn-tiny" data-history-del="' + esc(row.id) + '" title="只删除记录与缩略图缓存，不删除模型文件">' + _icon('trash') + '删除</button></td></tr>';
  };
  const pageRows=historyServerPaged ? rows : rows.slice((historyPage-1)*100,historyPage*100);
  historyPageIds=pageRows.map(row=>String(row.id));
  historyRetryableIds = pageRows.filter(row => row.status === "error" || row.status === "canceled").map(row => row.id);
  const retryFailed = $("#dlHistoryRetryFailed");
  if (retryFailed) {
    retryFailed.disabled = !historyRetryableIds.length;
    const retryCount = $("#dlHistoryRetryCount");
    if (retryCount) retryCount.textContent = historyRetryableIds.length ? String(historyRetryableIds.length) : "";
  }
  let historyHtml='';
  if(document.documentElement.dataset.endfield==='true'&&window.CFTDownloadPresentation){
    const batches=new Map();for(const row of pageRows){const meta=CFTDownloadPresentation.groupKey(row);if(!batches.has(meta.key))batches.set(meta.key,{meta,items:[]});batches.get(meta.key).items.push(row);}
    const batchOrder=new Map(),days=new Map();
    for(const row of visibleHistory){const meta=CFTDownloadPresentation.groupKey(row);if(!meta.known)continue;if(!days.has(meta.day))days.set(meta.day,new Map());days.get(meta.day).set(meta.key,Number(row.batch_started_at||row.created_at||row.finished_at)||0);}
    for(const entries of days.values())[...entries].sort((a,b)=>a[1]-b[1]||a[0].localeCompare(b[0])).forEach(([key],i)=>batchOrder.set(key,i+1));
    for(const {meta,items} of [...batches.values()].sort((a,b)=>b.meta.timestamp-a.meta.timestamp||b.meta.key.localeCompare(a.meta.key))){
      const expanded=!CFTDownloadPresentation.isGroupCollapsed(meta.key),batch=items[0].batch_id;
      historyHtml+='<tr class="history-batch"><td colspan="5"><button type="button" class="history-batch-toggle" data-tip="" data-history-batch="'+esc(meta.key)+'" aria-expanded="'+expanded+'"><b>'+esc(meta.day)+'</b><small>'+esc(meta.known?'第 '+String(batchOrder.get(meta.key)||1).padStart(2,'0')+' 批 · '+(String(batch).length>28?String(batch).slice(0,12)+'…':String(batch))+(meta.time?' · '+meta.timeLabel+' '+meta.time:''):'旧记录 · 批次未记录')+'</small><span>本页 '+items.length+' 项　'+(expanded?'−':'+')+'</span></button></td></tr>'+items.map(renderHistoryRow).join('');
    }
  }else historyHtml=pageRows.map(renderHistoryRow).join('');
  $("#dlHistoryTable tbody").innerHTML = historyHtml ||
    '<tr><td colspan="5" class="history-empty">' + ((q||statusFilter!=="all"||categoryFilter) ? historyT('downloads.historyNoMatch') : '暂无下载历史。完成、失败、取消的任务会自动保留；收起队列不会删除它们。') + '</td></tr>';
  const thumbCells = [], thumbNeed = [];
  for (const cell of $("#dlHistoryTable").querySelectorAll("[data-history-thumb]")) {
    const item = historyItems.find(row => row.id === cell.dataset.historyThumb);
    if (!item?.cached_thumb) continue;
    const key = item.id + ":" + (item.thumb_revision || 0);
    const entry = { cell, item, key };
    thumbCells.push(entry);
    if (!historyThumbCache.get(key)) thumbNeed.push(entry);
  }
  if (thumbCells.length) (async () => {
    let batch = null;
    if (thumbNeed.length) {
      try {
        batch = await api.call("get_history_thumbnails", thumbNeed.map(x => x.item.id));
      } catch (_) { batch = null; }
    }
    if (batch && typeof batch === "object") {
      for (const entry of thumbNeed) {
        const b64 = batch[entry.item.id];
        if (!b64) continue;
        if (historyThumbCache.size >= 200) historyThumbCache.clear();
        historyThumbCache.set(entry.key, b64);
      }
    }
    const missingThumbnails = thumbNeed.filter(entry => !historyThumbCache.has(entry.key));
    if (missingThumbnails.length) {
      // 旧桌面端没有批量方法或批量结果缺项时退回单条，不因为升级差一个版本就看不到封面。
      await Promise.all(missingThumbnails.map(async (entry) => {
        try {
          let task = historyThumbRequests.get(entry.key);
          if (!task) {
            task = api.call("get_history_thumbnail", entry.item.id);
            historyThumbRequests.set(entry.key, task);
          }
          const b64 = await task;
          if (b64) {
            if (historyThumbCache.size >= 200) historyThumbCache.clear();
            historyThumbCache.set(entry.key, b64);
          }
        } catch (_) {}
        finally { historyThumbRequests.delete(entry.key); }
      }));
    }
    for (const entry of thumbCells) {
      const b64 = historyThumbCache.get(entry.key);
      if (b64 && entry.cell.isConnected) {
        entry.cell.innerHTML = '<img alt="历史封面" loading="lazy" decoding="async" src="data:image/jpeg;base64,' + b64 + '"/>';
      }
    }
  })();
  $("#dlHistoryCount").textContent = (historyServerPaged ? historyTotal : rows.length) + " / " + (historyServerPaged ? historyAllTotal : historyItems.length) + " 条记录";
  $("#dlHistoryTab").dataset.count = historyServerPaged ? historyAllTotal : visibleHistory.length;
  $("#historyPage").textContent = historyPage + " / " + pages;
  $("#historyPrev").disabled = historyPage === 1;
  $("#historyNext").disabled = historyPage >= pages;
  syncHistorySelection();
}
async function historyRetryIds(ids,triggerButton,isPageButton){
  const wanted=(ids||[]).map(String).filter(Boolean);
  if(!wanted.length)return;
  if(triggerButton)triggerButton.disabled=true;
  try{
    const result=await api.call("history_retry_many",wanted);
    const queued=Number(result?.queued)||0,failed=Number(result?.failed)||0,skipped=Number(result?.skipped)||0;
    if(Array.isArray(result?.items))result.items.forEach(item=>{if(item?.ok)historySelectedIds.delete(String(item.id));});
    else if(queued>0&&queued>=wanted.length)wanted.forEach(id=>historySelectedIds.delete(id));
    let msg;
    if(queued)msg=(failed||skipped)?historyT("downloads.retryManyPartial",{done:queued,failed:failed+skipped}):historyT("downloads.retryManyDone",{count:queued});
    else msg=result?.msg||historyT("common.failed");
    setStatus(msg);showHistoryBulkResult(msg,queued===0);
    await dlRefresh();
    await refreshDownloadHistory();
  }catch(e){
    const msg=historyT("common.failed")+": "+String(e&&e.message?e.message:e);
    setStatus(msg);showHistoryBulkResult(msg,true);
  }finally{
    if(triggerButton&&document.body.contains(triggerButton))triggerButton.disabled=isPageButton?!historyRetryableIds.length:!historySelectedIds.size;
    syncHistorySelection();
  }
}
async function historySelectMatchingIds(categoryOverride){
  const q=($("#dlHistorySearch")?.value||"").trim();
  const statusFilter=$("#dlHistoryStatusFilter")?.value||"all";
  const category=categoryOverride!==undefined?categoryOverride:($("#dlHistoryCategoryFilter")?.value||"");
  let ids=[],truncated=false,limit=200,total=0;
  try{
    const response=await api.call("get_download_history_ids",q,statusFilter==="all"?"":statusFilter,category,200);
    if(response&&response.ok!==false&&Array.isArray(response.ids)){
      ids=response.ids.map(String).filter(Boolean);truncated=!!response.truncated;limit=Number(response.limit)||200;total=Number(response.total)||ids.length;
    }else throw Error("invalid ids response");
  }catch(_){
    const filters=historyFilteredRows(categoryOverride);
    const source=filters.rows;
    ids=source.map(row=>String(row.id)).filter(Boolean).slice(0,limit);
    total=source.length;truncated=source.length>limit;
  }
  if(!ids.length){
    showHistoryBulkResult(category==="retryable"?historyT("downloads.noRetryable"):historyT("downloads.historyNoMatch"),false);
    return 0;
  }
  historySelectedIds.clear();
  ids.forEach(id=>historySelectedIds.add(id));
  syncHistorySelection();
  showHistoryBulkResult(truncated?historyT("downloads.selectLimit",{limit,total}):"",false);
  return ids.length;
}
async function historyDeleteSelectedIds(){
  const ids=[...historySelectedIds];
  if(!ids.length)return;
  if(!(await confirmBox(historyT("downloads.deleteSelectedConfirm",{count:ids.length}))))return;
  const button=document.getElementById("dlHistoryDeleteSelected");if(button)button.disabled=true;
  try{
    const result=await api.call("remove_download_history",null,ids,false,false);
    const removed=Array.isArray(result?.removed)?result.removed.map(String):ids;
    for(const id of removed){
      historySelectedIds.delete(id);
      historyThumbRequests.delete(id);
      for(const key of [...historyThumbCache.keys()])if(key.startsWith(id+":"))historyThumbCache.delete(key);
    }
    const summary=historyT("downloads.deleteManyDone",{count:removed.length});
    const msg=summary+(result?.msg?" · "+result.msg:"");
    setStatus(msg);showHistoryBulkResult(summary,removed.length===0);
    await refreshDownloadHistory();
    if(typeof dlRefresh==="function")await dlRefresh();
  }catch(e){
    const msg=historyT("common.failed")+": "+String(e&&e.message?e.message:e);
    setStatus(msg);showHistoryBulkResult(msg,true);
  }finally{syncHistorySelection();}
}
function updateDownloadQueueCount() {
  $("#dlQueueTab").dataset.count = state.dlPresentedCount??state.dlTasks?.length??0;
  // 轮询只更新队列计数；历史页由打开/手动刷新/历史操作触发，避免每秒重拉 1 MB。
}

const WORKBENCH_ICON_IDS = {
  btnParse:"play", btnClearUrls:"x", btnDlTarget:"folder", btnDlTargetReset:"refresh", dlHistoryTab:"clock", dlQueueTab:"list", dlHistoryRefresh:"refresh",
  dlStartSel:"play", dlPauseSel:"pause", dlRetrySel:"refresh", dlRemoveSel:"x", mmViewToggle:"layers", mmUpdOnly:"update", mmPinnedOnly:"pin", mmScan:"scan", mmRefresh:"refresh", mmVerify:"shield", mmCheckUpd:"refresh", mmUpdate:"refresh", mmUpdDl:"download", mmRename:"pencil", mmLocalize:"file", mmJson:"file", mmSite:"external", mmCovers:"image", mmTranslate:"file", mmSendRp:"search", mmOrganize:"folder", mmCleanup:"trash", mmDedupe:"layers", mmFolders:"folder", mmRecover:"refresh", mmRestore:"refresh", mmFilterClear:"x", mmSelAll:"check", mmSelNone:"x", mmSelInv:"refresh", rpAddFiles:"file", rpAddDir:"folder", rpRemoveSel:"x", rpStart:"play", rpPause:"pause", rpStop:"x", btnSaveSettings:"check", btnTestApi:"globe", btnTestBaidu:"file", btnOnboarding:"info", openLogs:"folder", wfAddFiles:"file", wfAddFile:"file", wfChoose:"file", wfActionSelect:"pointer"
};
function syncModelInspector(active) {
  applyModelToolbarLock();
  document.body.classList.toggle("models-workspace", active);
  const mask = $("#detailMask"), panel = $("#detailPanel");
  mask.style.display = active ? "flex" : "none";
  if (active && !panel.innerHTML.trim()) panel.innerHTML = '<div class="inspector-placeholder">' + _icon("layers", "ic-lg") + '<h3>模型信息</h3><p>单击模型：选中并查看详细信息</p><p>详情栏始终保留，模型位置不会因打开详情而变化。</p></div>';
}
function isModelFavorite(path){
  const key=normalizedModelPath(path);
  return !!key && (state.cfg.model_favorites||[]).some(p=>normalizedModelPath(p)===key);
}
async function toggleModelFavorite(path){
  try{
    const result=await api.call('toggle_model_favorite',path);
    if(!result?.ok){showToast(result?.msg||'收藏保存失败');return;}
    state.cfg.model_favorites=result.favorites;renderMm();
    const button=$('#dFavorite');if(button && normalizedModelPath(detailRow?.path)===normalizedModelPath(path))button.setAttribute('aria-pressed',String(isModelFavorite(path)));
    showToast(result.favorite?'已收藏并置顶':'已取消收藏置顶');
  }catch(_){showToast('收藏保存失败');}
}
function applyModelToolbarLock(){
  const locked=state.cfg?.model_toolbar_locked===true;
  document.body.classList.toggle('model-toolbar-locked',locked);
  const viewport=$('#mmMasonryViewport');if(viewport)viewport.hidden=state.mmView==='list';
  const button=$('#mmToolbarLock');if(button&&button.getAttribute('aria-pressed')!==String(locked)){button.setAttribute('aria-pressed',String(locked));button.innerHTML=_icon('pin')+(locked?'取消固定':'固定菜单');}
}
document.addEventListener('click',async e=>{
  if(e.target.closest('#mmToolbarLock')){
    const previous=state.cfg.model_toolbar_locked===true;state.cfg.model_toolbar_locked=!previous;applyModelToolbarLock();
    try{if(!await api.call('save_config',{model_toolbar_locked:!previous}))throw Error('save');}
    catch(_){state.cfg.model_toolbar_locked=previous;applyModelToolbarLock();showToast('菜单状态保存失败');}
  }
  if(e.target.closest('#clearGalleryCache')){
    if(!await confirmBox('清理已查看原图和生成数据缓存？模型和手动保存图片不会删除。'))return;
    try{const r=await api.call('clear_gallery_cache');if(r?.ok && typeof clearViewerImageCache==='function')clearViewerImageCache();showToast(r?.msg||'清理失败');}catch(_){showToast('清理失败');}
  }
});
function decorateWorkbenchIcons(root = document) {
  document.querySelectorAll('#settingsActions > button').forEach(button=>{
    const nodes=[...button.childNodes].filter(n=>n.nodeType===Node.TEXT_NODE&&n.textContent.trim());
    if(nodes.length){const caption=document.createElement('span');caption.className='settings-action-label';nodes[0].before(caption);nodes.forEach(n=>caption.append(n));}
  });
  const emojiIcons={'🔍':'search','🔄':'refresh','✅':'check','🧬':'layers','⏫':'refresh','⬇':'download','✏':'pencil','📄':'file','🖼':'image','🌏':'globe','📤':'external','📂':'folder','📁':'folder','🗑':'trash','🔧':'settings','❗':'alert','🏷':'tag','🀄':'file','📖':'info','📋':'copy','⏸':'pause','▶':'play','⏹':'x','💾':'file','⚠':'alert','ℹ':'info','⭐':'star','➕':'plus','⏰':'clock'};
  root.querySelectorAll(".nav-tab[data-nav-icon]").forEach(button => {
    if (button.querySelector(".ic")) return;
    const label = button.textContent.trim();
    button.setAttribute("aria-label", label);
    button.dataset.tip = label;
    button.innerHTML = _icon(button.dataset.navIcon) + '<span class="nav-label">' + esc(label) + '</span>';
  });
  root.querySelectorAll("button").forEach(button => {
    if (button.matches(".font-choice,.window-control,.shortcut-key,.ef-footer-action,.model-fav-toggle,.sp-caret") || button.closest('#fontMenu')) return;
    const emoji=button.textContent.match(/[\p{Extended_Pictographic}▶]/u)?.[0];
    Array.from(button.childNodes).filter(node => node.nodeType === Node.TEXT_NODE).forEach(node => {
      const clean = node.data.replace(/^[\s\p{Extended_Pictographic}\uFE0F\u200D▶►]+/u, " ");
      if (node.data !== clean) node.data = clean;
    });
    if (button.querySelector(".ic") || button.classList.contains("nav-tab") || button.classList.contains("mm-seg-btn") || button.matches("[data-eye], .pwd-eye, .ms-check, .fp-favorite-chip")) return;
    const text = button.textContent.replace(/^[\s\p{Extended_Pictographic}\uFE0F▶►＋×]+/u, "").trim();
    const name = WORKBENCH_ICON_IDS[button.id] || WORKBENCH_ICON_IDS[button.dataset.proxy] ||
      ({"取消":"x", "确定":"check", "保存":"check", "刷新":"refresh", "清除":"x", "选择":"folder", "重置尺寸":"ruler", "不移动":"x", "选择文件夹":"folder", "暂停":"pause", "停止":"x", "重试":"refresh", "应用":"check"})[text] || (emoji && (emojiIcons[emoji] || 'info'));
    if (name) button.insertAdjacentHTML("afterbegin", _icon(name));
  });
  // App-owned action labels only. Never alter model names, paths, descriptions,
  // font family names or other user-authored strings just because they contain emoji.
  root.querySelectorAll('.shortcut-row>span,.page-title,.rd-title,.df-title,.settings-category h3').forEach(label=>{
    const nodes=[...label.childNodes].filter(n=>n.nodeType===Node.TEXT_NODE);
    for(const node of nodes){const re=/[\p{Extended_Pictographic}▶][\uFE0F\u200D]*/gu;if(!re.test(node.data))continue;re.lastIndex=0;const fragment=document.createDocumentFragment();let last=0;for(const match of node.data.matchAll(re)){fragment.append(document.createTextNode(node.data.slice(last,match.index)));const holder=document.createElement('span');holder.innerHTML=_icon(emojiIcons[Array.from(match[0])[0]]||'info');fragment.append(holder.firstElementChild);last=match.index+match[0].length;}fragment.append(document.createTextNode(node.data.slice(last)));node.replaceWith(fragment);}
  });
  root.querySelectorAll(".ctx-item[data-act], .mm-menu button, #page-models .mm-item[data-icon]:not([data-proxy])").forEach(item => {
    if (item.querySelector(".ic")) return;
    const action = item.dataset.act || "";
    const name = item.dataset.icon || (/folder|move|organize/.test(action) ? "folder" : /copy/.test(action) ? "copy" : /site/.test(action) ? "external" : /rename|edit|localize/.test(action) ? "pencil" : /del/.test(action) ? "trash" : /rp|scan/.test(action) ? "search" : "file");
    Array.from(item.childNodes).filter(n => n.nodeType === Node.TEXT_NODE).forEach(n => {n.data = n.data.replace(/^[\s\p{Extended_Pictographic}\uFE0F\u200D]+/u, " ");});
    item.insertAdjacentHTML("afterbegin", _icon(name));
  });
  root.querySelectorAll('.emj').forEach(item=>{
    const control=item.closest('button,.mm-item,.ctx-item');
    if(control?.querySelector('.ic'))item.remove();
    else {const glyph=Array.from(item.textContent.trim())[0];const holder=document.createElement('span');holder.innerHTML=_icon(emojiIcons[glyph]||'info');item.replaceWith(holder.firstElementChild);}
  });
}
function decorateModelActionHelp(){
  const help={mmScan:'读取已配置模型目录中的文件、元数据和封面，不下载或移动模型。',mmRefresh:'重新扫描本地模型，刷新改名或移动后的路径，不移动文件。',mmSelAll:'勾选当前筛选结果中显示的全部模型，不包含隐藏模型。',mmSelNone:'取消模型勾选，不清空搜索或改变筛选。',mmSelInv:'只对当前筛选结果反转勾选，不包含隐藏模型。',mmCheckUpd:'查询 C站版本并标记有更新的模型；不会自动下载新版本或移动旧模型。',mmUpdOnly:'只显示已检查出有同底模新版的模型；与置顶模型筛选可独立叠加。',mmPinnedOnly:'只显示已收藏置顶的模型；与有更新筛选可独立叠加。',mmUpdDl:'把当前可见、勾选且有更新的模型加入下载队列；旧版处理遵循下载设置。',mmVerify:'为选中的可见模型计算哈希并比对 C站记录，不移动或删除模型。',mmJson:'生成 SD WebUI 可读的附属 JSON，不修改模型主文件。',mmCovers:'为选中的可见模型下载示例封面；这是明确的联网下载操作。',mmTranslate:'翻译模型简介并写入附属元数据，保留原文，不翻译触发词。',mmOrganize:'按设置里的分类规则移动模型及附属文件。不是刷新列表；手动模式逐个选择位置，自动模式需先配置目标环境和规则。',mmMoveTo:'将当前筛选中勾选的模型及附属文件、图片目录移动到同一文件夹。同名冲突不覆盖，不包含隐藏模型。',mmFolders:'仅筛选哪些目录的模型显示，不移动或删除文件。子目录选择优先。',mmCleanup:'清理失效的元数据、孤立封面等冗余文件；不是取消勾选，执行前请确认当前模型选择。',mmSendRp:'将当前可见的选中模型加入反向解析队列，按文件哈希查询 C站信息。'};
  document.querySelectorAll('#page-models [data-proxy]').forEach(item=>{const id=item.dataset.proxy;const button=document.getElementById(id);item.dataset.tip=help[id]||button?.dataset.tip||button?.textContent?.trim()||item.textContent.trim();});
  for(const [id,tip] of Object.entries(help)){const button=document.getElementById(id);if(button)button.dataset.tip=tip;}
  document.querySelectorAll('#page-models button[data-menu]').forEach(button=>{button.dataset.tip=button.dataset.tip||'展开'+button.textContent.trim()+'操作菜单；菜单项可悬停查看用途。';});
}
function initializeWorkbench() {
  bindModelListSize();
  decorateWorkbenchIcons();
  decorateModelActionHelp();
  document.querySelectorAll(".sidebar-brand,.sidebar-name,.sidebar-name small,.page-title,.card > h2,.iv-toolbar").forEach(el=>el.classList.add("pywebview-drag-region"));
  const sizeAnchor=$('#mmViewMasonry'),sizeMenu=$('#mmImageSizeControl');
  sizeAnchor.setAttribute('aria-controls','mmImageSizeControl');sizeAnchor.setAttribute('aria-expanded','false');
  for(const el of [sizeAnchor,$('#mmViewGrid'),sizeMenu]){
    el.addEventListener('pointerenter',openMasonrySizeMenu);
    el.addEventListener('pointerleave',()=>{masonryMenuCloseTimer=setTimeout(closeMasonrySizeMenu,160);});
    el.addEventListener('focusin',openMasonrySizeMenu);
  }
  for(const anchor of [sizeAnchor,$('#mmViewGrid')]){anchor.setAttribute('aria-controls','mmImageSizeControl');anchor.setAttribute('aria-expanded','false');anchor.addEventListener('click',()=>setTimeout(openMasonrySizeMenu,0));anchor.addEventListener('wheel',e=>{if(e.ctrlKey||e.altKey||e.metaKey||anchor.id!==(state.mmView==='grid'?'mmViewGrid':'mmViewMasonry'))return;e.preventDefault();setActiveModelImageSize(Number(state.mmView==='grid'?state.cfg.model_grid_size||220:state.cfg.masonry_card_width||220)+(e.deltaY<0?20:-20));},{passive:false});}
  document.addEventListener('pointerdown',e=>{if(!e.target.closest('#mmViewSeg'))closeMasonrySizeMenu();});
  document.addEventListener('keydown',e=>{if(e.key==='Escape' && $('#mmViewSeg').classList.contains('size-menu-open')){sizeAnchor.focus();closeMasonrySizeMenu();e.preventDefault();e.stopImmediatePropagation();}},true);
  document.addEventListener('focusin',e=>{if(!e.target.closest('#mmViewSeg'))closeMasonrySizeMenu();});
  document.addEventListener('scroll',positionMasonrySizeMenu,true);window.addEventListener('resize',positionMasonrySizeMenu);window.addEventListener('cft:zoom',positionMasonrySizeMenu);
  for(const anchor of [sizeAnchor,$('#mmViewGrid')])anchor.addEventListener('keydown',e=>{if(e.key==='ArrowDown'){openMasonrySizeMenu();$('#mmImageSize').focus();e.preventDefault();}});
  $('#mmImageSize').addEventListener('input' ,e=>setActiveModelImageSize(e.target.value));
  $('#mmImageSizeControl').addEventListener('wheel',e=>{
    if(e.ctrlKey || e.altKey)return;
    e.preventDefault();setActiveModelImageSize(Number(state.mmView==='grid'?state.cfg.model_grid_size||220:state.cfg.masonry_card_width||220)+(e.deltaY<0?20:-20));
  },{passive:false});
  const about = $("#aboutFloat");
  if (about) {
    $(".nav-right").before(about);
    about.querySelector(".bili-icon").innerHTML = _icon("info");
  }
  for (const link of [about, $(".nav-logo")]) {
    if (!link) continue;
    link.setAttribute("role", "button"); link.tabIndex = 0;
    link.setAttribute("aria-label", "关于 CivitaiFreeTool");
    link.addEventListener("keydown", e => {
      if (e.key === "Enter" || e.key === " ") {e.preventDefault(); link.click();}
    });
  }
  let queued = false;
  new MutationObserver(records => {
    if (!records.some(record => [...record.addedNodes].some(n=>n.nodeType===1&&!n.matches?.('.ms-card,.ms-stable-column')&&(n.matches?.('button,.page-title,.shortcut-row')||n.querySelector?.('button,.page-title,.shortcut-row')))) || queued) return;
    queued = true;
    queueMicrotask(() => { queued = false; decorateWorkbenchIcons(); });
  }).observe(document.body, {childList:true, subtree:true});
  $("#toggleSidebar").addEventListener("click", async () => {
    const collapsed = document.documentElement.dataset.sidebar !== "collapsed";
    document.documentElement.dataset.sidebar = collapsed ? "collapsed" : "expanded";
    $("#toggleSidebar").setAttribute("aria-expanded", String(!collapsed));
    $("#toggleSidebar").setAttribute("aria-label", collapsed ? "展开导航" : "收起导航");
    if (state.cfg) state.cfg.sidebar_collapsed = collapsed;
    try { if (!(await api.call("save_config", {sidebar_collapsed:collapsed}))) setStatus("导航布局保存失败"); }
    catch (e) {setStatus("导航布局保存失败");}
  });
  syncModelInspector($("#page-models").classList.contains("active"));
  $("#settingsForm").addEventListener("input", e => {
    if (e.target.matches("[data-key], #organizeRules") && !["ui_mode", "browser_fallback_enabled", "show_file_paths", "custom_accent_enabled", "custom_accent", "ui_density", "ui_corners", "ambient_bg"].includes(e.target.dataset.key)) markSettingsDirty();
    if (e.target.id === "organizeRules") updateRulesGuide();
  });
  $("#settingsForm").addEventListener("change", e => {
    if (e.target.matches("[data-key]") && !["ui_mode", "browser_fallback_enabled", "show_file_paths", "custom_accent_enabled", "custom_accent", "ui_density", "ui_corners", "ambient_bg"].includes(e.target.dataset.key)) markSettingsDirty();
  });
  $("#settingsForm").addEventListener("click", async e => {
    if(e.target.closest('#openBrowserPage')){const result=await api.call('open_in_browser');setStatus(result?.msg || '已请求打开浏览器界面');return;}
    if(e.target.closest('#storageMigrate')){await migrateStorageFromSettings();return;}
    if(e.target.closest('#storageSuggested')){$('#storageNewPath').value=storageInfo.suggested || '';return;}
    if(e.target.closest('#storageDefault')){$('#storageNewPath').value=storageInfo.default || '';return;}
    if(e.target.closest('#storagePick')){
      const path=await api.call('pick_data_directory');
      if(path)$('#storageNewPath').value=Array.isArray(path)?path[0]:path;
      else $('#storageResult').textContent='未选择目录；浏览器界面可直接填写完整路径。';return;
    }
    if (e.target.closest("#insertRuleExample")) {
      const input = $("#organizeRules");
      const examples = ["写实, realistic -> 写实模型", "水彩, watercolor -> 水彩风格"];
      const missing = examples.filter(line => !input.value.includes(line));
      input.value = [input.value.trim(), ...missing].filter(Boolean).join("\n");
      input.dispatchEvent(new Event("input", {bubbles:true})); input.focus();
    }
    const proxy = e.target.closest("[data-workbench-proxy]");
    if (proxy) document.getElementById(proxy.dataset.workbenchProxy)?.click();
  });
  $("#settingsForm").addEventListener("keydown", e => {
    const tab = e.target.closest("[data-settings-category]");
    if (!tab || !["ArrowUp", "ArrowDown", "Home", "End"].includes(e.key)) return;
    e.preventDefault();
    const tabs = $$("[data-settings-category]");
    const i = tabs.indexOf(tab);
    const next = e.key === "Home" ? 0 : e.key === "End" ? tabs.length - 1 : (i + (e.key === "ArrowDown" ? 1 : -1) + tabs.length) % tabs.length;
    tabs[next].click(); tabs[next].focus();
  });
  [false, true].forEach(history => {
    $(history ? "#dlHistoryTab" : "#dlQueueTab").addEventListener("click", () => {
      $("#dlQueuePanel").hidden = history; $("#dlHistoryPanel").hidden = !history;
      for (const id of ["dlQueueTab", "dlHistoryTab"]) {
        const on = (id === "dlHistoryTab") === history;
        $("#" + id).classList.toggle("active", on); $("#" + id).setAttribute("aria-selected", String(on));
      }
      if (history) refreshDownloadHistory();
    });
  });
  $("#dlHistorySearch").addEventListener("input", () => {
    historyPage = 1;
    historySelectedIds.clear();
    renderDownloadHistory();
    clearTimeout(historySearchTimer);
    historySearchTimer = setTimeout(refreshDownloadHistory, 180);
  });
  for(const id of ["dlHistoryStatusFilter","dlHistoryCategoryFilter"]){
    $("#"+id)?.addEventListener("change",()=>{
      historyPage=1;
      historySelectedIds.clear();
      showHistoryBulkResult("",false);
      renderDownloadHistory();
      clearTimeout(historySearchTimer);
      historySearchTimer=setTimeout(refreshDownloadHistory,120);
    });
  }
  $("#dlHistorySelectPage")?.addEventListener("click",()=>{
    const pageIds=historyPageIds||[];
    if(!pageIds.length)return;
    const allSelected=pageIds.every(id=>historySelectedIds.has(id));
    if(allSelected)pageIds.forEach(id=>historySelectedIds.delete(id));
    else pageIds.forEach(id=>historySelectedIds.add(id));
    syncHistorySelection();
  });
  $("#dlHistorySelectRetryable")?.addEventListener("click",async()=>{
    const button=$("#dlHistorySelectRetryable");if(button)button.disabled=true;
    try{await historySelectMatchingIds("retryable");}finally{if(button)button.disabled=false;}
  });
  $("#dlHistorySelectAllMatching")?.addEventListener("click",async()=>{
    const button=$("#dlHistorySelectAllMatching");if(button)button.disabled=true;
    try{await historySelectMatchingIds();}finally{if(button)button.disabled=false;}
  });
  $("#dlHistorySelectionClear")?.addEventListener("click",()=>{
    historySelectedIds.clear();showHistoryBulkResult("",false);syncHistorySelection();
  });
  $("#dlHistorySelectAll")?.addEventListener("change",e=>{
    const on=e.target.checked;
    for(const id of historyPageIds||[]){if(on)historySelectedIds.add(id);else historySelectedIds.delete(id);}
    syncHistorySelection();
  });
  $("#dlHistoryRetrySelected")?.addEventListener("click",async()=>{
    await historyRetryIds([...historySelectedIds],$("#dlHistoryRetrySelected"),false);
  });
  $("#dlHistoryDeleteSelected")?.addEventListener("click",()=>historyDeleteSelectedIds());
  $("#dlHistoryTable").addEventListener("change",e=>{
    const box=e.target.closest("[data-history-check]");if(!box)return;
    const id=String(box.dataset.historyCheck);
    if(box.checked)historySelectedIds.add(id);else historySelectedIds.delete(id);
    syncHistorySelection();
  });
  $("#dlHistoryRefresh").addEventListener("click", refreshDownloadHistory);
  $("#dlFailureBtn").addEventListener("click", () => {
    if (window.CftDlFailure && typeof window.CftDlFailure.open === "function") window.CftDlFailure.open();
    else setStatus("失败诊断脚本未加载，请刷新页面");
  });
  $("#dlAssetAudit")?.addEventListener("click", async () => {
    const button = $("#dlAssetAudit");
    if (button.disabled) return;
    button.disabled = true;
    try {
      if (typeof showAssetAudit === "function") await showAssetAudit();
      else showToast(CFTI18n.t("downloads.assetAuditUnavailable"));
    } finally {
      button.disabled = false;
    }
  });
  $("#dlHistoryRetryFailed")?.addEventListener("click", async () => {
    const ids = historyRetryableIds.slice();
    if (!ids.length) return;
    await historyRetryIds(ids, $("#dlHistoryRetryFailed"), true);
  });
  $(".download-tabs").addEventListener("keydown", e => {
    if (e.target.getAttribute("role") !== "tab" || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
    e.preventDefault();
    const next = e.key === "Home" ? $("#dlQueueTab") : e.key === "End" ? $("#dlHistoryTab") :
      e.target.id === "dlQueueTab" ? $("#dlHistoryTab") : $("#dlQueueTab");
    next.click(); next.focus();
  });
  $("#historyPrev").addEventListener("click", () => {
    historyPage = Math.max(1, historyPage - 1);
    if (!historyServerPaged) renderDownloadHistory();
    refreshDownloadHistory();
  });
  $("#historyNext").addEventListener("click", () => {
    historyPage = Math.min(historyPages, historyPage + 1);
    if (!historyServerPaged) renderDownloadHistory();
    refreshDownloadHistory();
  });
  $('#dlHistoryTable').addEventListener('dblclick',async e=>{
    if(e.target.closest('button,a,input,select'))return;
    const row=e.target.closest('[data-history-id]');if(!row)return;
    const item=historyItems.find(r=>r.id===row.dataset.historyId);if(!item)return;
    await openHistoryModel(item);
  });
  $("#dlHistoryTable").addEventListener("click", async e => {
    const button = e.target.closest("[data-history-retry], [data-history-open], [data-history-save], [data-history-site], [data-history-info], [data-history-evidence], [data-history-del]");
    if (!button) return;
    const id = button.dataset.historyRetry || button.dataset.historyOpen || button.dataset.historySave || button.dataset.historySite || button.dataset.historyInfo || button.dataset.historyEvidence || button.dataset.historyDel;
    const item = historyItems.find(row => row.id === id);
    if (!item) return;
    try {
      if (button.hasAttribute("data-history-retry")) {
        button.disabled=true;
        try {const result=await api.call("history_retry",id);setStatus(result?.msg||"重试失败");if(result?.ok){await dlRefresh();await refreshDownloadHistory();}}finally{button.disabled=false;}
      } else if (button.hasAttribute("data-history-evidence")) {
        await showDownloadEvidence(id);
      } else if (button.hasAttribute("data-history-del")) {
        if (!(await confirmBox("删除这条下载历史记录？\n" + item.filename +
            "\n\n只删除记录和缩略图缓存，模型文件不会被删除；该任务也会从下载列表移除。"))) return;
        const result = await api.call("remove_download_history", id);
        setStatus(result?.msg || "历史记录已清理");
        historySelectedIds.delete(String(id));
        historyThumbCache.delete(id + ":" + (item.thumb_revision || 0));
        await refreshDownloadHistory();
      } else if (button.hasAttribute("data-history-open")) {
        const result = await api.call("open_in_folder", item.file_exists ? item.file_path : item.dest_dir);
        if (result?.ok === false) setStatus(result.msg || "目录可能已移动或删除");
      } else if (button.hasAttribute("data-history-save")) {
        const folder = await pickFolderModal({target:item.dest_dir,model:item,cover:historyThumbCache.get(item.id+":"+(item.thumb_revision||0)),loadCover:()=>api.call("get_history_thumbnail",item.id)});
        if (!folder) return;
        const result = await api.call("history_move_to", id, folder);
        setStatus(result?.msg || "移动完成");
        await refreshDownloadHistory(); dlRefresh();
      } else if (button.hasAttribute("data-history-site")) {
        if (item.model_url) await api.call("open_url", item.model_url);
      } else {
        await openHistoryModel(item);
      }
    } catch(e) { setStatus("历史操作失败，请重试"); }
  });
  $("#dlHistoryClear").addEventListener("click", async () => {
    if (!historyAllTotal) { setStatus("下载历史已经是空的"); return; }
    if (!(await confirmBox("清空全部 " + historyAllTotal + " 条下载历史？\n\n只删除记录与缩略图缓存，模型文件不会被删除。"))) return;
    const result = await api.call("remove_download_history", null, null, true);
    setStatus(result?.msg || "下载历史已清空");
    historyThumbCache.clear();
    historySelectedIds.clear();
    showHistoryBulkResult("",false);
    await refreshDownloadHistory();
  });
}
document.addEventListener("DOMContentLoaded", initializeWorkbench);
let layoutResizeFrame = 0;
window.addEventListener("resize", () => {
  if (layoutResizeFrame) return;
  layoutResizeFrame = requestAnimationFrame(() => {
    layoutResizeFrame = 0;
    const z = Number(document.documentElement.style.zoom) || 1;
    const compact = window.innerWidth / z < 1080 ? "true" : "false";
    const narrow = window.innerWidth / z < 760 ? "true" : "false";
    if (document.documentElement.dataset.compactLayout !== compact) document.documentElement.dataset.compactLayout = compact;
    if (document.documentElement.dataset.narrowLayout !== narrow) document.documentElement.dataset.narrowLayout = narrow;
  });
});
