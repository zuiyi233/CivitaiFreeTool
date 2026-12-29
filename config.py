# -*- coding: utf-8 -*-
"""配置模块：读写 user_config.json（默认值 + 兼容旧工具配置）"""
import json
import re
import os
import copy
import sys
import tempfile
import threading
import shutil

import data_storage
import secret_store
import related_models
INSTALL_DIR = os.path.dirname(os.path.abspath(sys.executable if getattr(sys,"frozen",False) else __file__))
APP_DIR, STORAGE_WARNING = data_storage.resolve_directory(INSTALL_DIR, use_global=bool(getattr(sys,"frozen",False)))

# 界面主题（必须与 web/style.css 的 [data-theme=...] 与 app.js 设置项保持一致）
# 本地 14 套主题全部保留，另加两套上游 Endfield 主题；不迁移、不覆盖用户已选主题。
THEMES = ("dark", "dark_purple", "dark_blue", "dark_green", "dark_red", "dark_graphite",
          "dark_pink", "dark_rose", "light", "light_blue", "light_pink", "light_green",
          "modern", "metro", "dark_endfield", "light_endfield")
THEMES_ENDFIELD = ("dark_endfield", "light_endfield")


def normalize_theme(value, ui_scheme="light"):
    """只把未知值兜底为默认主题；所有已发布主题（含本地旧主题）原样保留。"""
    return value if value in THEMES else "dark"


def normalize_theme_preferences(cfg):
    legacy_theme = "light" if cfg.get("dark_mode") is False else "dark"
    cfg["theme"] = normalize_theme(cfg.get("theme") or legacy_theme)
    hud_theme = cfg.get("download_hud_theme", "follow")
    cfg["download_hud_theme"] = hud_theme if hud_theme == "follow" or hud_theme in THEMES else "follow"

DEFAULTS = {
    "endfield_parallax": True,
    "download_hud_enabled": False,
    "download_hud_dock": True,
    "download_hud_scale": 100,
    "download_hud_theme": "follow",
    "download_hud_motion": True,
    "download_hud_x": 40,
    "download_hud_y": 40,
    "api_key": "",
    "download_dir": os.path.join(INSTALL_DIR, "downloads", "models"),
    "models_dir": os.path.join(INSTALL_DIR, "downloads", "models"),
    "models_dirs": [],               # 多模型目录（每行一个；WebUI 与 ComfyUI 分开时都填）
    "download_batch_rate_per_s": 2.0,  # 批量提交时服务端逐条解析的最小间隔（条/秒）
    "max_concurrent_downloads": 5,
    "download_connections_per_file": 8,   # 单文件分段并发数上限（1–16）；自动扩缩容基线为 8，档位只在用户上限内升降
    "download_auto_tune": True,           # 30–60 秒窗口实测吞吐升/降档；关闭=按上面两个上限固定
    "download_name_mode": "original",    # original / civitai / chinese
    "filename_include_version": False,   # 模型名字-原始版本号.后缀
    "multi_file_download": "ask",       # ask / first / all；无人操作 10 秒默认第一个
    "download_timeout": 60,             # 单次 HTTP 读/连接超时；对齐 aria2 的 60s connect-timeout
    "download_retry": 5,                 # 网络中断（SSL EOF/超时）自动重试次数，每次断点续传
    "download_rate_limit_kb": 0,         # 全局限速 KB/s；0=不限
    "download_schedule_enabled": False,  # 下载时段开关；false=任何时间都可开始
    "download_schedule": "",             # 允许开始新任务的本地时段，如 00:00-08:00；空=不限
    "clipboard_monitor_enabled": False,  # 监控剪贴板中的 http(s) 链接并提示下载
    "direct_download_categories": True,  # 直链下载按文件类型分到 Video/Audio/... 子目录
    "auto_translate": True,
    "save_raw_json": True,
    "save_translated_json": True,
    "max_images_per_model": 5,          # 自动补齐示例图时每个模型最多存几张（0=不自动补；手动「下载全部示例图」不受限）
    # 标签页清理：默认只记录、不自动关；开启后按 grace 延迟排入持久关闭队列
    "tab_cleanup_auto_close": False,
    "tab_cleanup_auto_close_grace_s": 30,
    "tab_cleanup_require_ledger": True,
    "tab_cleanup_skip_pinned": True,
    "tab_cleanup_skip_active": True,
    "tab_cleanup_skip_audible": True,
    "tab_cleanup_keep_last_tab": True,
    # 新开模型标签页：默认只进待确认列表，不自动下载、不自动关闭
    "tab_new_auto_download": False,
    "tab_new_auto_download_require_base": True,
    "tab_new_auto_download_followed_only": False,
    "tab_new_auto_download_min_dwell_s": 0,
    "tab_new_auto_close_downloaded": False,
    "video_limit_per_model": 0,         # 每个模型最多落几条视频原片（0=不限，2026-10-29 起）；磁盘余量闸与单条体积闸不受此影响
    "modelspec_inject": False,          # 往 safetensors 头写 modelspec/ss_*（默认关：改头=改字节，见 modelspec_meta.py 顶部）
    "proxy_enabled": False,
    "ssl_verify": True,  # TLS 证书验证（代理 MITM 时取消勾选可跳过）
    "proxy_address": "127.0.0.1:7897",
    "hash_threads": 4,
    "usage_stats_enabled": True,
    # —— 新增功能配置 ——
    "window_style": "mica",             # mica / acrylic / none
    "ask_move_after_download": True,    # 下载完成后询问移动位置
    "download_target_dir": "",          # 下载落地文件夹（下载页/设置里选；空 = 用 download_dir）
    # —— 按类型分流（model_routing 决策层 + webui._route_dest_dir 接入，
    #     落点形状 <root>\<类型key>\<文件名主干>\；开分组时 <root>\<类型key>\<模型名>\（权重与附属文件同窝同级））——
    "comfyui_models_root": "",           # ComfyUI 的 models 根目录绝对路径；空/不存在 = 不分流
    "comfyui_root": "",                  # ComfyUI 根目录（含 custom_nodes）；空则从 models 根推导
    "comfyui_url": "http://127.0.0.1:8188",  # 运行前体检读取 /object_info；不连接时退回离线清单
    "route_by_type": False,              # 默认关：保守发布。开=模型本体与全部附属文件落进嵌套类型目录
    "route_model_group": True,           # 开=类型目录下再分一层「模型窝」，权重与附属文件同窝同级；关=一文件一目录
    "route_type_dirs": {},               # 按类型覆盖落点目录（如 {"loras": "E:\\loras"}）；空=用 <comfyui_models_root>\<类型key>
    # 社区 Gallery 精选：下载完成后按点赞取前 N 个不同作者各 M 条（图片+视频，NSFW 全留），落盘模型同窝
    "archive_gallery": True,
    "gallery_top_authors": 20,
    "gallery_per_author": 10,
    "gallery_include_videos": True,
    "gallery_nsfw_all": True,
    "gallery_download_workers": 24,     # 社区 Gallery 同时下载的条目数（1-64）
    "gallery_download_connections": 64, # 社区 Gallery 全局连接预算（4-128）；单文件分段 Range + 多条目并发共享
    "gallery_meta_workers": 4,          # 社区 Gallery 元数据（tRPC 按作者查询）并发数（1-8）
    # 远端 Gallery 采集节点（SSH 控制；服务器清单只走配置文件，不进 UI）：
    # [{id, host, port, user, identity_file, remote_data_dir, remote_bin, enabled}]
    "gallery_remote_servers": [],
    "gallery_remote_inbox_dir": "",     # 拉取交接目录；空 = <APP_DIR>/gallery_remote_inbox
    "gen_metadata": True,               # 下载完成后自动生成 json/info
    "download_cover": True,             # 下载完成后自动下载封面
    "update_keep_old": "keep",           # 更新下载完成后旧版处理：keep=保留（默认）/ delete=移入回收站（可还原）
    "window_wait_seconds": 30,           # 窗口启动至少等待 30 秒，检测到进展可继续宽限
    "mcp_http_autostart": True,          # 冻结版随桌面端启动 MCP HTTP 侧车（47532，Bearer）；源码运行不启动
    # 恢复点：手动或按间隔创建脱敏状态备份；默认关闭，轮换只处理本应用命名的 ZIP
    "recovery_enabled": False,
    "recovery_dir": "",
    # 模型更新订阅：只写本地通知清单，绝不自动下载/购买；后台检查间隔可按订阅覆盖
    "model_watch_enabled": True,
    "model_watch_interval_hours": 24,
    "model_watch_include_early_access": False,
    "recovery_keep": 5,
    "recovery_interval_days": 7,
    "recovery_last_at": 0,
    # 模型归档根：空=未启用；归档只移动模型与已知侧车，清单在 model_archive.json
    "archive_dir": "",
    # 扩展归档根（浏览器扩展下载落地的根，webui._archive_root 用）：与上面的 archive_dir 是两个不同用途的目录
    "archive_root": "",
    # 参考图库根（「存为参考图」落盘根，webui._reference_root / reference_library.reference_root 用）；
    # 空 = <APP_DIR>/references。三级目录 <集合>/<底模家族>/<年-月>/ 由 reference_library 统一编排
    "reference_dir": "",
    # 出站 webhook（AI 事件推送）：默认关；secret 本机保存但所有接口回显打码
    "webhook_enabled": False,
    "webhook_url": "",
    "webhook_events": [],
    "webhook_secret": "",
    "webhook_allow_remote": False,
    "browser_fallback_enabled": True,   # 原生窗口仍是默认；失败时允许浏览器兜底
    "cache_detail_images": True,        # 详情在线缩略图本地缓存；不下载原图
    "performance_profile": "custom",
    "performance_prompt_version": 0,
    "ui_animations": True,
    "pause_effects_while_dragging": True,
    "terrain_pixel_ratio": 1.5,
    "show_fps": False,                 # 左下角显示 UI 帧率与地图实际绘制帧率
    "effects_fps_limit": 60,            # 0 跟随屏幕刷新；15–360 自定义上限
    "cache_original_images": True,      # 已查看原图与生成数据保存到软件数据目录（原图和生成数据为私有运行数据，不进源码/发行包）
    "gallery_cache_mb": 8192,           # 自动淘汰最旧缓存，不移动模型文件（全库原图约 3.3GB，1GB 预算必然把「查看过一次」的档淘汰掉）
    "image_max_mb": 20,                 # 静帧单张体积上限（宁可得大：实测静帧均值 3.2MB，个别 4096px 原图过 10MB）
    "video_max_mb": 100,                # 视频单个体积上限（实测 original 档视频均值 19.4MB）
    "fetch_deadline_s": 120,            # 单帧在线读取的总时限（秒）：连接+重连+落盘的墙钟上限，不再按块空等
    "gallery_display_width": 1440,      # 显示档最长边（像素）；保存/复制走原图档，不受此值影响
    "gallery_display_quality": 80,      # 显示档 JPEG 质量（40-100）
    "images_dir_autofill": True,        # 详情打开后后台把示例帧补齐到权重同窝（同时只 1 个、可取消、已存在即跳过）
    "model_favorites": [],             # 收藏置顶的本地模型路径
    "model_toolbar_locked": False,
    "onboarding_done": False,
    "auto_guides": True,                # 自动弹出新手引导/教程；AI 可永久关闭，手动入口仍可用
    "model_folder_visibility": {},     # 显式目录选择，更深层选择优先
    "model_folder_include_subfolders": True,  # 默认递归包含子目录
    "hidden_model_folders": [],         # 模型管理目录中隐藏的子文件夹
    "media_roots": [],          # 资源库扫描根：ComfyUI output 等，每行一个绝对路径
    "media_exclude_dirs": [],   # 资源库排除目录（相对根的 posix 路径，含子目录生效）
    "media_page_size": 200,     # 资源库每批条数（归一化钳制 20..500，默认 200）
    "show_root_models": True,           # 是否显示模型目录根目录下的模型
    "metadata_format": "sd",            # sd / civitai / both（WebUI 可读 json 的格式；.civitai.info 始终生成）
    "theme": "dark",                    # 见 THEMES：本地 14 套 + dark_endfield / light_endfield
    "dark_mode": True,                  # 旧配置兼容键，保留存储值
    "ui_scheme": "light",               # 旧配置兼容键，保留存储值
    "metro_accent": "#0078D4",          # 旧 Metro 强调色：仅主题=metro 时应用，无独立设置入口
    "frameless": False,                 # 无边框窗口（自绘标题栏）
    "site_domain": "civitai.red",       # 站点域名（展示/打开链接用；API 仍走 civitai.com）
    "translation_provider": "",  # 空值兼容旧百度配置；新用户默认 MyMemory
    "translation_protocol": "chat",
    "translation_base_url": "",
    "translation_model": "",
    "translation_api_key": "",
    "baidu_appid": "",                  # 百度翻译开放平台 APP ID
    "baidu_key": "",                    # 百度翻译开放平台密钥
    "translate_filename": False,        # 下载时把模型名翻译成中文作为文件名
    "zebra_rows": True,                 # 模型列表斑马纹（行间视觉分隔）
    "organize_rules": [],               # 自定义分类规则：[{"folder": "文件夹", "keywords": ["词1","词2"]}]
    "target_env": "",                   # 目标环境：""=未选择 / webui / comfyui（整理前必须选择）
    "organize_mode": "manual",          # 整理模式：manual=手动 / civitai=C站tags分类 / rules=自定义规则
    "ambient_bg": True,                 # 顶部氛围动态背景（流动光晕，近似 shader）
    "ui_zoom": 100,                     # 界面缩放百分比（80-150）
    "show_file_paths": True,            # 名称下的路径（不隐藏目标列、选中目标及详情路径）
    "folder_picker_favorites": [],
    "folder_picker_folded": [],
    "folder_picker_show_paths": False,  # 默认只显示目录名，可独立开关
    "shortcuts_enabled": False,
    "shortcuts_bindings": {},
    "model_glow_opacity": 100,       # Inner-light opacity, 0..100
    "model_grid_size": 220,
    "model_list_hover": "thumbnail",
    "model_share_theme": "dark",
    "model_pagination": False,
    "model_page_size": 60,
    "model_card_styles": {},            # Per-type underlight and square-view shell pool
    "model_list_size": 3,               # 1 精简名称但保留信息列 / 2 无封面和作者 / 3 完整（现有最大）
    "masonry_info_mode": "always",     # always / slide / fade
    "masonry_overlay_size": "partial", # partial / full
    "masonry_autoplay": True,          # 不悬停也轮播：每 3 秒只换一张卡片的一帧
    "name_scroll_speed": 70,          # px/s
    "name_scroll_start_pause": 350,   # ms
    "name_scroll_end_pause": 250,     # ms
    "masonry_card_width": 220,         # 瀑布流图片/卡片宽度，140–420
    "ui_text_size": "standard",         # small / standard / large / xlarge / huge；不改变界面缩放
    "integrated_titlebar": True,        # 应用内窗口栏；失败保留标准系统框
    "window_appearance": "theme",       # theme / mica / mica_alt / system / external
    "ui_language": "zh-CN",          # Interface locale; independent from model text
    "ui_font": "",                    # 空=软件默认；其他=已安装的本地字体族
    "ui_font_scripts": {},             # 各文字用途的独立字体回退列表
    "ui_font_picker_view": {"expanded": False, "scope": "default"},  # 字库分配视图，不包含字体草稿
    "ui_font_stack": None,             # None 兼容旧 ui_font；[] 使用主题默认；列表按顺序补缺字
    "folder_picker_size": {},           # 分类选择器上次尺寸，占视口的比例，兼容界面缩放
    "custom_accent_enabled": False,     # 所有主题均可覆盖强调色
    "custom_accent": "#60A5FA",
    "ui_density": "standard",          # compact / standard / comfortable
    "ui_corners": "theme",             # theme / square / soft / rounded
    "sidebar_collapsed": False,
    "rename_menu_default": "custom",
    "default_view": "waterfall",  # 模型管理默认视图 list / waterfall / grid  # 修改名称按钮默认动作：custom/rename_c/localize
    "rename_clean_rules": "comma,paren",  # 改名/下载命名时清理符号：comma 逗号→空格 / paren 括号删除 / dash 横线下划线→空格
    "confirm_buttons_flip": False,   # 确认弹窗按钮翻转：False=确定左/取消右，True=取消左/确定右
    # —— 界面模式（浏览器模式 = 后端常驻 + 系统浏览器显示界面，界面卡死不拖死下载）——
    "ui_mode": "window",                # window（原生窗口，默认）/ browser（浏览器）
    "tray_icon": True,                  # 浏览器模式：显示托盘图标（打开界面/退出软件）
    "exit_when_page_closed": False,     # 浏览器模式：关闭页面后自动退出（有任务在下载时不退）
    "close_action": "exit",             # 点窗口关闭按钮：exit 退出（默认）/ minimize 最小化到任务栏
    "webview_disable_gpu": False,       # 禁用 WebView2 GPU 加速（软件渲染；默认关。软渲染会让氛围动画吃满 CPU）
    "default_page": "models",           # 启动默认页；合法取值就是 web/index.html 的 data-page 集合（符号地图 §1.1 M10）
    # 浏览器扩展九个开关的权威副本（chrome.storage.local 只是缓存），校验见 EXT_CONFIG_DEFAULTS
    "ext_config": {},
    # —— 关联发现 / 模型目录 ——
    # 底模白名单：只下载白名单内底模的版本；默认 Krea 2 / Anima / MOSS Image / Qwen 2.1 / MiniMax H3
    "base_model_policy": dict(related_models.DEFAULT_BASE_MODEL_POLICY),
    # 推荐资源默认勾选：必需资源 + VAE 默认勾选，其它可选资源默认不勾
    "related_plan_defaults": dict(related_models.DEFAULT_PLAN_DEFAULTS),
    "catalog_enabled": True,          # 记录发现过的模型（含未下载）到本地目录，便于稍后找回
    "max_plan_gb": 0,                 # 单次下载计划体积上限（GB）；0=不限制
    "workflow_download_enabled": True,  # 允许下载 Workflows 类型模型（Archive/zip 工作流包）
    "catalog_auto_sync": False,       # 打开模型目录时自动同步已关注系列（6 小时内只同步一次）
}

CONFIG_PATH = os.path.join(APP_DIR, "user_config.json")
TASKS_PATH = os.path.join(APP_DIR, "download_tasks.json")
HISTORY_PATH = os.path.join(APP_DIR, "download_history.json")
_json_write_lock = data_storage.LOCK

def use_data_directory(directory):
    global APP_DIR, CONFIG_PATH, TASKS_PATH, HISTORY_PATH, STORAGE_WARNING
    APP_DIR = os.path.abspath(directory)
    CONFIG_PATH = os.path.join(APP_DIR,"user_config.json")
    TASKS_PATH = os.path.join(APP_DIR,"download_tasks.json")
    HISTORY_PATH = os.path.join(APP_DIR,"download_history.json")
    STORAGE_WARNING = ""

# 旧工具配置（若用户安装过原赞助工具，自动导入 API key 等，避免重复配置）
# 在常见位置查找，避免硬编码个人路径
def _find_legacy_config():
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    candidates = [
        os.path.join(desktop, "工具", "CivitaiDownloadTool", "user_config.json"),
        os.path.join(desktop, "CivitaiDownloadTool", "user_config.json"),
        os.path.join(desktop, "Tools", "CivitaiDownloadTool", "user_config.json"),
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return None


def _import_legacy(cfg):
    """从旧工具的 user_config.json 导入可用配置（仅当新配置为空时）"""
    try:
        if cfg.get("api_key"):
            return
        legacy = _find_legacy_config()
        if not legacy:
            return
        with open(legacy, "r", encoding="utf-8") as f:
            old = json.load(f)
        for k in ("api_key", "download_dir", "models_dir", "max_concurrent_downloads",
                  "download_timeout", "proxy_enabled", "proxy_address", "hash_threads",
                  "auto_translate"):
            v = old.get(k)
            if v is None:
                continue
            if k in ("download_dir", "models_dir"):
                # 旧配置可能含乱码路径（GBK 被误读为 UTF-8），只导入真实存在的目录
                if not os.path.isdir(str(v)):
                    continue
            cfg[k] = v
    except Exception:
        pass


def _merge(dst, src):
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _merge(dst[k], v)
        else:
            dst[k] = v
    return dst


def load():
    cfg = copy.deepcopy(DEFAULTS)
    disk = {}
    try:
        if os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                disk = json.load(f)
                _merge(cfg, disk)
    except Exception:
        pass
    _import_legacy(cfg)
    secret_store.unprotect_fields(cfg)
    if "download_name_mode" not in disk and cfg.get("translate_filename") is True: cfg["download_name_mode"] = "chinese"
    # 旧配置只有 dark_mode 时兼容为 theme
    if "theme" not in disk:
        if "dark_mode" in disk:
            cfg["theme"] = "dark" if disk.get("dark_mode", True) else "light"
    try:
        cfg["window_wait_seconds"] = max(30, min(600, int(cfg.get("window_wait_seconds") or 30)))
    except (TypeError, ValueError, OverflowError):
        cfg["window_wait_seconds"] = 30
    normalize_ui_preferences(cfg)
    normalize_ext_config(cfg)
    cfg["tab_cleanup_auto_close"] = cfg.get("tab_cleanup_auto_close") is True
    try:
        cfg["tab_cleanup_auto_close_grace_s"] = max(0, min(3600, int(cfg.get("tab_cleanup_auto_close_grace_s", 30))))
    except (TypeError, ValueError, OverflowError):
        cfg["tab_cleanup_auto_close_grace_s"] = 30
    for key in ("tab_cleanup_require_ledger", "tab_cleanup_skip_pinned",
                "tab_cleanup_skip_active", "tab_cleanup_skip_audible",
                "tab_cleanup_keep_last_tab"):
        cfg[key] = cfg.get(key, True) is not False
    cfg["tab_new_auto_download"] = cfg.get("tab_new_auto_download") is True
    cfg["tab_new_auto_close_downloaded"] = cfg.get("tab_new_auto_close_downloaded") is True
    cfg["tab_new_auto_download_require_base"] = cfg.get("tab_new_auto_download_require_base", True) is not False
    cfg["tab_new_auto_download_followed_only"] = cfg.get("tab_new_auto_download_followed_only") is True
    try:
        cfg["tab_new_auto_download_min_dwell_s"] = max(
            0, min(86400, int(cfg.get("tab_new_auto_download_min_dwell_s") or 0)))
    except (TypeError, ValueError, OverflowError):
        cfg["tab_new_auto_download_min_dwell_s"] = 0
    return cfg


MODEL_CARD_TYPES = ("Checkpoint", "LORA", "VAE", "Controlnet", "TextualInversion", "Hypernetwork", "Upscaler", "TextEncoder", "MotionModule", "Other", "Unknown")
MODEL_CARD_GLOWS = ("none", "gold", "cyan", "violet", "green", "red", "white")
MODEL_CARD_FRAMES = frozenset(('icon_user_avatar_frame_activity_1', 'icon_user_avatar_frame_activity_2', 'icon_user_avatar_frame_activity_3', 'icon_user_avatar_frame_activity_4', 'icon_user_avatar_frame_activity_5', 'icon_user_avatar_frame_activity_6', 'icon_user_avatar_frame_activity_7', 'icon_user_avatar_frame_activity_8', 'icon_user_avatar_frame_activity_9', 'icon_user_avatar_frame_bp_1', 'icon_user_avatar_frame_bp_1_1', 'icon_user_avatar_frame_bp_1_2', 'icon_user_avatar_frame_bp_1_3', 'icon_user_avatar_frame_bp_1_4', 'icon_user_avatar_frame_bp_1_5', 'icon_user_avatar_frame_bp_1_6', 'icon_user_avatar_frame_channel_1', 'icon_user_avatar_frame_channel_2', 'icon_user_avatar_frame_channel_3', 'icon_user_avatar_frame_channel_4', 'icon_user_avatar_frame_channel_5', 'icon_user_avatar_frame_channel_6', 'icon_user_avatar_frame_channel_7', 'icon_user_avatar_frame_channel_v1d3_1', 'icon_user_avatar_frame_channel_v1d4_1', 'icon_user_avatar_frame_channel_v1d4_2', 'icon_user_avatar_frame_channel_v1d5_1', 'icon_user_avatar_frame_channel_v1d5_2', 'icon_user_avatar_frame_channel_v1d5_3', 'icon_user_avatar_frame_endfield_1', 'icon_user_avatar_frame_endfield_2', 'item_user_avatar_frame_test_1', 'item_user_avatar_frame_test_2'))
MODEL_CARD_DEFAULT_GLOWS = dict(zip(MODEL_CARD_TYPES, ("gold", "cyan", "violet", "green", "white", "violet", "cyan", "white", "red", "none", "none")))

def normalize_model_glow(value, fallback='none'):
    if not isinstance(value, str): return fallback
    if value in MODEL_CARD_GLOWS: return value
    return value.lower() if re.fullmatch(r'#[0-9a-fA-F]{6}', value) else fallback


def normalize_model_style_folder(value):
    if not isinstance(value, str) or len(value) > 1000 or any(ord(c) < 32 for c in value): return ''
    path = value.strip().replace('\\', '/')
    if not (re.match(r'^[A-Za-z]:/', path) or path.startswith('/')): return ''
    if any(part in ('.', '..') for part in path.split('/')): return ''
    return path.rstrip('/').lower()


def normalize_model_card_styles(value):
    """Keep actual assignment identifiers, safe colors and bundled frame IDs.

    Folder overrides are data-only absolute paths. Applying a style never touches a model file.
    """
    value = value if isinstance(value, dict) else {}
    result = {}
    def entry(raw, fallback='none'):
        raw = raw if isinstance(raw, dict) else {}
        frames = raw.get('frames')
        data = {'glow': normalize_model_glow(raw.get('glow'), fallback),
                'frames': list(dict.fromkeys(f for f in frames if isinstance(f, str) and f in MODEL_CARD_FRAMES)) if isinstance(frames, list) else []}
        if 'opacity' in raw:
            try: data['opacity'] = max(0, min(100, int(raw['opacity'])))
            except (ValueError, TypeError, OverflowError): pass
        return data
    for key in MODEL_CARD_TYPES:
        result[key] = entry(value.get(key), MODEL_CARD_DEFAULT_GLOWS[key])
    for key, raw in list(value.items())[:2000]:
        if not isinstance(key, str) or not isinstance(raw, dict): continue
        if key.startswith('base:'):
            name = key[5:].strip().lower()
            if name and len(name) <= 80 and not any(ord(ch) < 32 for ch in name):
                result['base:' + name] = entry(raw)
        elif key.startswith('folder:'):
            path = normalize_model_style_folder(key[7:])
            if path: result['folder:' + path] = entry(raw)
    return result


def normalize_ui_preferences(cfg):
    normalize_theme_preferences(cfg)
    if cfg.get("ui_language") not in ("zh-CN", "zh-TW", "en", "ja", "ko", "de", "fr", "es", "pt-BR", "ru"): cfg["ui_language"] = "zh-CN"
    profile = cfg.get("performance_profile")
    cfg["performance_profile"] = {"full": "high", "static": "low"}.get(profile, profile) if isinstance(profile, str) else "custom"
    if cfg.get("performance_profile") not in ("extreme", "high", "balanced", "low", "custom"): cfg["performance_profile"] = "custom"
    cfg["pause_effects_while_dragging"] = cfg.get("pause_effects_while_dragging", True) is not False
    cfg["ui_animations"] = cfg.get("ui_animations", True) is not False
    try: cfg["performance_prompt_version"] = max(0, min(1000, int(cfg.get("performance_prompt_version", 0))))
    except (ValueError, TypeError, OverflowError): cfg["performance_prompt_version"] = 0
    try: cfg["terrain_pixel_ratio"] = max(1.0, min(2.0, float(cfg.get("terrain_pixel_ratio", 1.5))))
    except (ValueError, TypeError): cfg["terrain_pixel_ratio"] = 1.5
    cfg.pop("pointer_effects", None)
    cfg.pop("pointer_effect_quality", None)
    cfg["model_card_styles"] = normalize_model_card_styles(cfg.get("model_card_styles"))
    cfg["model_pagination"] = cfg.get("model_pagination") is True
    if cfg.get("default_view", "waterfall") not in ("waterfall", "list", "grid"): cfg["default_view"] = "waterfall"
    # Retired path override: never read an old font file or reintroduce its setting.
    cfg.pop("endfield_display_font", None)
    raw_scripts = cfg.get("ui_font_scripts")
    scripts = {}
    if isinstance(raw_scripts, dict):
        for scope in ("zhHans", "digits", "latin", "ja", "zhHant", "ko"):
            values = raw_scripts.get(scope)
            if isinstance(values, list):
                fonts = list(dict.fromkeys(f.strip()[:200] for f in values if isinstance(f, str) and f.strip()))[:20]
                if fonts: scripts[scope] = fonts
    cfg["ui_font_scripts"] = scripts
    raw_picker_view = cfg.get("ui_font_picker_view")
    if not isinstance(raw_picker_view, dict): raw_picker_view = {}
    picker_scope = raw_picker_view.get("scope")
    cfg["ui_font_picker_view"] = {
        "expanded": raw_picker_view.get("expanded") is True,
        "scope": picker_scope if picker_scope in ("default", "zhHans", "digits", "latin", "ja", "zhHant", "ko") else "default",
    }
    try: cfg["download_hud_scale"] = max(75, min(150, int(cfg.get("download_hud_scale",100))))
    except (ValueError, TypeError, OverflowError): cfg["download_hud_scale"] = 100
    cfg["download_hud_dock"] = cfg.get("download_hud_dock",True) is not False
    cfg["download_hud_enabled"] = cfg.get("download_hud_enabled") is True
    cfg["download_hud_motion"] = cfg.get("download_hud_motion", True) is not False
    cfg["download_auto_tune"] = cfg.get("download_auto_tune", True) is not False
    cfg["clipboard_monitor_enabled"] = cfg.get("clipboard_monitor_enabled") is True
    cfg["direct_download_categories"] = cfg.get("direct_download_categories", True) is not False
    for key in ("download_hud_x", "download_hud_y"):
        try: cfg[key] = max(-100000, min(100000, int(cfg.get(key, 40))))
        except (ValueError, TypeError, OverflowError): cfg[key] = 40
    if cfg.get("model_share_theme") not in ("light","dark"):cfg["model_share_theme"]="dark"
    if cfg.get("model_list_hover","thumbnail") not in ("thumbnail","text","both","none"):cfg["model_list_hover"]="thumbnail"
    if cfg.get("masonry_info_mode","always") not in ("always","slide","fade"):cfg["masonry_info_mode"]="always"
    if cfg.get("masonry_overlay_size","partial") not in ("partial","full"):cfg["masonry_overlay_size"]="partial"
    cfg["masonry_autoplay"] = cfg.get("masonry_autoplay", True) is not False   # 默认开；只有显式 false 才关
    if cfg.get("download_name_mode", "original") not in ("original", "civitai", "chinese"): cfg["download_name_mode"] = "original"
    cfg["filename_include_version"] = cfg.get("filename_include_version") is True
    if cfg.get("multi_file_download", "ask") not in ("ask", "first", "all"): cfg["multi_file_download"] = "ask"
    for key,default,lo,hi in [("model_grid_size",220,100,500),("model_page_size",60,12,240),("model_glow_opacity",100,0,100),("max_concurrent_downloads",5,1,32),("download_connections_per_file",8,1,16),("download_timeout",60,10,600),("download_retry",5,0,10),("download_rate_limit_kb",0,0,1048576),("effects_fps_limit",60,15,360),("gallery_cache_mb",8192,64,65536),("image_max_mb",20,1,2000),("video_max_mb",100,1,4096),("fetch_deadline_s",120,5,3600),("gallery_display_width",1440,256,4096),("gallery_display_quality",80,40,100),("model_list_size",3,1,3),("name_scroll_speed",70,10,240),("name_scroll_start_pause",350,0,5000),("name_scroll_end_pause",250,0,5000),("media_page_size",200,20,500),("max_images_per_model",5,0,200),("video_limit_per_model",0,0,200)]:
        try:value=int(cfg.get(key,default));cfg[key]=0 if key=="effects_fps_limit" and value==0 else max(lo,min(hi,value))
        except (TypeError,ValueError,OverflowError):cfg[key]=default
    cfg['show_fps']=cfg.get('show_fps') is True
    cfg['images_dir_autofill']=cfg.get('images_dir_autofill',True) is not False   # 默认开；只有显式 false 才关
    cfg['auto_guides']=cfg.get('auto_guides',True) is not False
    cfg['onboarding_done']=cfg.get('onboarding_done') is True
    # —— 分流：默认关，只有显式 true 才开（脏值 "true"/1 一律当关，避免半开状态）——
    cfg['route_by_type']=cfg.get('route_by_type') is True
    # 分组只在分流开着时才有意义：默认开（一个模型一个窝），只有显式 false 才退回一文件一目录
    cfg['route_model_group']=cfg.get('route_model_group',True) is not False
    cfg['comfyui_models_root']=str(cfg.get('comfyui_models_root') or '').strip()
    import model_routing as _model_routing
    cfg['route_type_dirs']=_model_routing.normalize_type_dirs(cfg.get('route_type_dirs'))
    cfg['archive_gallery']=cfg.get('archive_gallery',True) is not False
    cfg['gallery_include_videos']=cfg.get('gallery_include_videos',True) is not False
    cfg['gallery_nsfw_all']=cfg.get('gallery_nsfw_all',True) is not False
    for _key,_default,_lo,_hi in (("gallery_top_authors",20,1,100),("gallery_per_author",10,1,50),("gallery_download_workers",24,1,64),("gallery_download_connections",64,4,128),("gallery_meta_workers",4,1,8)):
        try: cfg[_key]=max(_lo,min(_hi,int(cfg.get(_key,_default))))
        except (TypeError,ValueError,OverflowError): cfg[_key]=_default
    cfg['comfyui_root']=str(cfg.get('comfyui_root') or '').strip()
    cfg['comfyui_url']=str(cfg.get('comfyui_url') or 'http://127.0.0.1:8188').strip()[:500]
    cfg['download_schedule_enabled']=cfg.get('download_schedule_enabled') is True
    cfg['download_schedule']=str(cfg.get('download_schedule') or '').strip()[:20]
    cfg['mcp_http_autostart']=cfg.get('mcp_http_autostart', True) is not False
    cfg['shortcuts_enabled']=cfg.get('shortcuts_enabled') is True
    legacy_shortcuts=cfg.pop("shortcuts_preset", None)
    bindings=cfg.get('shortcuts_bindings')
    cfg['shortcuts_bindings']={str(k)[:150]:v[:80] for k,v in list(bindings.items())[:2000] if isinstance(k,str) and isinstance(v,str)} if isinstance(bindings,dict) else {}
    # 删除多预设入口；旧 W/S、J/K 用户的导航键迁移为普通自定义绑定，不自动开启。
    legacy_navigation={"wasd":("W","S"),"vim":("K","J")}.get(legacy_shortcuts)
    if legacy_navigation:
        for command,key in zip(("model:previous","model:next"),legacy_navigation):cfg['shortcuts_bindings'].setdefault(command,key)
    values=cfg.get("model_favorites")
    cfg["model_favorites"]=list(dict.fromkeys(p for p in values if isinstance(p,str) and p.strip()))[:10000] if isinstance(values,list) else []
    # 恢复点：保留数与间隔钳制在 1–30；路径只做去空白，合法性由 app_state 在读写时校验
    cfg["recovery_enabled"]=cfg.get("recovery_enabled") is True
    cfg["model_watch_enabled"]=cfg.get("model_watch_enabled", True) is not False
    cfg["model_watch_include_early_access"]=cfg.get("model_watch_include_early_access") is True
    for key,default,lo,hi in [("model_watch_interval_hours",24,1,720)]:
        try:cfg[key]=max(lo,min(hi,int(cfg.get(key,default))))
        except (TypeError,ValueError,OverflowError):cfg[key]=default
    cfg["recovery_dir"]=str(cfg.get("recovery_dir") or "").strip()[:1000]
    for key,default,lo,hi in [("recovery_keep",5,1,30),("recovery_interval_days",7,1,30)]:
        try:cfg[key]=max(lo,min(hi,int(cfg.get(key,default))))
        except (TypeError,ValueError,OverflowError):cfg[key]=default
    try:cfg["recovery_last_at"]=max(0,int(cfg.get("recovery_last_at") or 0))
    except (TypeError,ValueError,OverflowError):cfg["recovery_last_at"]=0
    cfg["archive_dir"]=str(cfg.get("archive_dir") or "").strip()[:1000]
    cfg["archive_root"]=str(cfg.get("archive_root") or "").strip()[:1000]
    cfg["reference_dir"]=str(cfg.get("reference_dir") or "").strip()[:1000]


# —— 浏览器扩展的十个开关（docs/ext-state-contract.md §2）——
# fallbackDirPrefix 会被拼进 chrome.downloads.download({filename})，含分隔符或 .. 就能把文件
# 写到下载目录之外；这个值过去只由扩展自己的 storage 挡着，所有权上收后闸门必须落在服务端。
EXT_CONFIG_DEFAULTS = {
    "coverSaveMode": "video",
    "downloadImages": True,
    "downloadVideos": True,
    "sendModelToSoftware": True,
    "maxPics": 100,
    "badgeEnabled": True,          # 全仓无消费者（死键），本期只登记不删
    "globalConcurrency": 4,
    "fallbackDirPrefix": "CivitaiArchive",
    "autoConfirmDuplicate": False,
    "interceptDownloads": False,   # 接管浏览器下载（chrome.downloads.onCreated → 桌面直链下载）
}
EXT_CONFIG_ENUMS = {"coverSaveMode": ("image", "video")}
EXT_CONFIG_INTS = {"maxPics": (0, 1000), "globalConcurrency": (1, 16)}
EXT_CONFIG_BOOLS = ("downloadImages", "downloadVideos", "sendModelToSoftware",
                    "badgeEnabled", "autoConfirmDuplicate", "interceptDownloads")
EXT_CONFIG_PREFIX_DEFAULT = "CivitaiArchive"
EXT_CONFIG_PREFIX_MAX = 64
_SAFE_PREFIX_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._- ")
# Windows 保留设备名：目录叫 NUL/CON1 这类名字会被系统吞掉，降级落点直接失效
_RESERVED_NAMES = frozenset(("con", "prn", "aux", "nul") +
                            tuple("com%d" % i for i in range(1, 10)) +
                            tuple("lpt%d" % i for i in range(1, 10)))


def is_safe_dir_prefix(value):
    """降级落点目录名的闸：它会被拼进 chrome.downloads.download({filename})。

    放行内部空格（"My Archive" 是正常目录名），但绝不允许路径分隔符、盘符、`..`、
    以 `.` 开头或首尾留空白/点——Windows 会静默裁掉尾部的点和空格，等于悄悄改落点。
    """
    text = str(value or "")
    if not text or len(text) > EXT_CONFIG_PREFIX_MAX:
        return False
    if text != text.strip() or text.startswith(".") or text.endswith("."):
        return False
    if ".." in text or "/" in text or "\\" in text or ":" in text:
        return False
    if not all(ch in _SAFE_PREFIX_CHARS for ch in text):
        return False
    return text.split(".")[0].lower() not in _RESERVED_NAMES


def sanitize_ext_config(raw):
    """逐键钳制，返回 (干净配置, 告警列表)。

    非法值只替换自己那一项并留痕，绝不整批拒绝——一次写入不该因为一个字符串废掉其余开关。
    """
    src = raw if isinstance(raw, dict) else {}
    out = dict(EXT_CONFIG_DEFAULTS)
    warnings = []
    for key in src:
        if key not in EXT_CONFIG_DEFAULTS:
            warnings.append("已忽略未知配置项 %s" % str(key)[:40])
    for key, allowed in EXT_CONFIG_ENUMS.items():
        if key not in src:
            continue
        if src[key] in allowed:
            out[key] = src[key]
        else:
            warnings.append("%s 取值非法，已用默认值 %s" % (key, out[key]))
    for key, (lo, hi) in EXT_CONFIG_INTS.items():
        if key not in src:
            continue
        if isinstance(src[key], bool):
            warnings.append("%s 不是整数，已用默认值 %s" % (key, out[key]))
            continue
        try:
            out[key] = max(lo, min(hi, int(src[key])))
        except (TypeError, ValueError, OverflowError):
            warnings.append("%s 不是整数，已用默认值 %s" % (key, out[key]))
    for key in EXT_CONFIG_BOOLS:
        if key not in src:
            continue
        if isinstance(src[key], bool):
            out[key] = src[key]
        else:
            warnings.append("%s 不是布尔值，已用默认值 %s" % (key, out[key]))
    if "fallbackDirPrefix" in src:
        if is_safe_dir_prefix(src["fallbackDirPrefix"]):
            out["fallbackDirPrefix"] = str(src["fallbackDirPrefix"])
        else:
            warnings.append("fallbackDirPrefix 含非法字符，已用默认值 %s" % EXT_CONFIG_PREFIX_DEFAULT)
    return out, warnings


def normalize_ext_config(cfg):
    cfg["ext_config"], _ignored = sanitize_ext_config(cfg.get("ext_config"))


def _save_json_atomic(path, value):
    """同目录临时文件 + 原子替换，保留上次有效 JSON，避免退出/断电产生半个文件。"""
    temp_path = None
    try:
        with _json_write_lock:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=os.path.dirname(os.path.abspath(path)),
                                             prefix=os.path.basename(path) + ".", suffix=".tmp", delete=False) as f:
                temp_path = f.name
                json.dump(value, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            if os.path.exists(path):
                try:
                    with open(path, "r", encoding="utf-8") as previous:
                        json.load(previous)
                    shutil.copyfile(path, path + ".bak")
                except (OSError, ValueError):
                    pass
            os.replace(temp_path, path)
            temp_path = None
        return True
    except Exception:
        return False
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass


def save(cfg):
    # Direct/native callers also migrate retired themes without mutating their
    # in-memory configuration before an atomic save has succeeded.
    saved = dict(cfg)
    normalize_theme_preferences(saved)
    secret_store.protect_fields(saved)
    return _save_json_atomic(CONFIG_PATH, saved)


def migrate_secrets():
    """把旧明文密钥迁移成 DPAPI；失败不动原文件，返回是否写过盘。"""
    if not secret_store.available():
        return False
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            disk = json.load(fh)
    except (OSError, ValueError, TypeError):
        return False
    if not isinstance(disk, dict):
        return False
    changed = False
    for key in secret_store.SECRET_KEYS:
        if disk.get(key) and not secret_store.is_protected(disk[key]):
            protected = secret_store.protect(disk[key])
            if protected != disk[key]:
                disk[key] = protected
                changed = True
    if changed:
        return bool(_save_json_atomic(CONFIG_PATH, disk))
    return False


def _load_json_list(path):
    for candidate in (path, path + ".bak"):
        try:
            with open(candidate, "r", encoding="utf-8") as f:
                value = json.load(f)
            if isinstance(value, list):
                return value
        except (OSError, ValueError):
            continue
    return []


def load_tasks():
    return _load_json_list(TASKS_PATH)


def save_tasks(tasks):
    return _save_json_atomic(TASKS_PATH, tasks)


def load_history():
    return _load_json_list(HISTORY_PATH)


def save_history(history):
    return _save_json_atomic(HISTORY_PATH, history)
