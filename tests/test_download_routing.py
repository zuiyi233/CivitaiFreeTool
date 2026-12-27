# -*- coding: utf-8 -*-
"""下载分流接入层回归网：webui._route_dest_dir / _enqueue_one 接线 / downloader._resolve_dest 优先级。

零真实网络：safetensors 头部嗅探靠 patch civitai_api.build_opener 注入假 Range 服务（fetch 的
start/end 是**闭区间**，与 HTTP Range / probe_header 一致）；落点全部在 tmp_path 下，
不碰用户配置、不碰真实模型库、不写仓库 error.log / download_tasks.json。api_key 一律合成假值。
风格照抄 tests/test_images_autofill.py 与 tests/test_download_selection.py。"""
import json
import os
import re
import struct
import sys
import threading
import time
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import automation_api
import civitai_api
import config
import downloader
import example_media
import model_routing
import webui

KEY = "synthetic-test-key"
IMG = "https://image.civitai.com/x/demo/original=true/a.png"


def tensor(name):
    return {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]}


def header_blob(*keys):
    """按 safetensors 真格式造假文件头：前 8 字节 LE u64 = 头 JSON 长度 N，随后 N 字节 UTF-8 JSON。"""
    raw = json.dumps({k: tensor(k) for k in keys}, ensure_ascii=False).encode("utf-8")
    return struct.pack("<Q", len(raw)) + raw


# 全量 checkpoint：有扩散主干 + VAE 塔 + 文本编码器塔
FULL_FT = header_blob("model.diffusion_model.input_blocks.0.0.weight",
                      "first_stage_model.encoder.conv_in.weight",
                      "conditioner.embedders.0.transformer.text_model.encoder.layers.0.self_attn.q_proj.weight")
# Flux 系 DiT 单挑模型：只有主干，没有塔 —— 同一种 C 站类型，落点必须不同
DIT = header_blob("double_blocks.0.img_attn.qkv.weight", "single_blocks.3.linear.weight",
                  "final_layer.linear.weight")

CKPT_FILE = {"id": 1, "name": "demo.safetensors", "type": "Model", "sizeKB": 200000,
             "downloadUrl": "https://civitai.com/api/download/models/123?fileId=1",
             "hashes": {"SHA256": "1" * 64}}
LORA_FILE = {"id": 2, "name": "demo_lora.safetensors", "type": "LoRA", "sizeKB": 300000,
             "downloadUrl": "https://civitai.com/api/download/models/123?fileId=2",
             "hashes": {"SHA256": "2" * 64}}


class _Resp:
    """假 HTTP 响应：支持 .status / .getcode() / .headers.get() / .read(n) 与 with 语句。"""

    def __init__(self, status, ctype, data):
        self.status = status
        self.getcode = lambda: status
        self.headers = {"Content-Type": ctype, "Content-Length": str(len(data))}
        self._data = data
        self._pos = 0

    def read(self, size=-1):
        if size is None or size < 0:
            size = len(self._data) - self._pos
        chunk = self._data[self._pos:self._pos + size]
        self._pos += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def range_opener(blob, status=206, ctype="application/octet-stream", seen=None):
    """假 R2：严格按闭区间 Range 切片。blob=None 模拟「一个字节都不给」（403 / 断流）。"""
    def _open(req, timeout=None):
        if seen is not None:
            seen.append(req)
        if blob is None:
            return _Resp(403, "text/plain; charset=utf-8", b"forbidden")
        m = re.match(r"bytes=(\d+)-(\d+)$", req.get_header("Range") or "")
        if not m or start_out_of_range(m, blob):
            return _Resp(200, ctype, blob if m else b"")
        start, end = int(m.group(1)), int(m.group(2))
        return _Resp(status, ctype, blob[start:end + 1])
    opener = Mock()
    opener.open = _open
    return opener


def start_out_of_range(m, blob):
    return int(m.group(1)) >= len(blob)


def comfy_root(tmp_path, *folders):
    """<tmp>/models 当 ComfyUI 的 models 根；只有列出来的类型目录才预先存在。

    resolve_dest_dir 要求「类型 key 目录已存在」，没建的那些就是「不分流」用例。"""
    root = Path(tmp_path) / "models"
    root.mkdir(parents=True, exist_ok=True)
    for f in folders:
        (root / f).mkdir(parents=True, exist_ok=True)
    return str(root)


def version_for(files, base_model="PonyXL"):
    return {"id": 123, "name": "v1", "baseModel": base_model, "files": copy_files(files)}


def copy_files(files):
    return json.loads(json.dumps(files))


def gnest(root, folder, model_name):
    """分组模式（route_model_group 默认开）的落点：<类型key>\\<模型窝>，文件直接躺在窝里。

    模型窝名走的是产品同一套清洗（bundle_name_for），不在测试里手抄规则——
    规则变了要由实现去改断言，而不是让测试跟着猜。
    """
    return os.path.join(root, folder, model_routing.bundle_name_for(model_name, ""))


def gconflict(root, folder, model_name, stem, version=""):
    """窝里撞名（同名的文件或侧车登记的是别的版本）才退回的形状：<模型窝>\\<文件段_版本>。"""
    return os.path.join(gnest(root, folder, model_name),
                        model_routing.bundle_name_for(stem, version))


def sidecar(nest_dir, stem, meta):
    """往窝里放一份「上一个版本已经落过」的侧车（唯一性守卫只认这几个名字）。"""
    p = os.path.join(str(nest_dir), stem + ".civitai.info")
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False)
    return p


def make_app(tmp_path, **over):
    """最小 Api 实例（照抄相邻用例的 __new__ 造法）：只装分流链路用到的属性。"""
    a = webui.Api.__new__(webui.Api)
    cfg = {**config.DEFAULTS,
           "api_key": KEY,
           "download_dir": str(tmp_path / "downloads"),
           "download_target_dir": "",
           "models_dir": str(tmp_path / "downloads"),
           "models_dirs": [str(tmp_path / "downloads")],
           "download_cover": False, "gen_metadata": False, "archive_comments": False,
           "translate_filename": False, "multi_file_download": "first",
           "comfyui_models_root": comfy_root(tmp_path)}
    cfg.update(over)
    a.cfg = cfg
    a.log_error = Mock()          # 绝不把测试噪声写进仓库 error.log
    a.api = civitai_api.CivitaiAPI()
    a.api.resolve_url = Mock(return_value=(456, 123))
    a.api.get_model = Mock(return_value={"id": 456, "name": "Demo Model", "type": "Checkpoint",
                                         "modelVersions": [{"id": 123}]})
    a.api.get_model_version = Mock(return_value=version_for([CKPT_FILE]))
    a.dl = Mock()
    a.dl.tasks = []
    return a


def enqueue(a, version=None, file_dict=None, **kw):
    """走真实 _enqueue_one（命名 / meta / 防重复分支都不跳过），返回 (item, task)。"""
    version = version or a.api.get_model_version.return_value
    version = dict(version, files=copy_files(version.get("files") or [CKPT_FILE]))
    target = file_dict or version["files"][0]
    item = a._enqueue_one("https://civitai.red/models/456?modelVersionId=123",
                          _version=version, _file=target, _model_id=456, **kw)
    calls = a.dl.add_task.call_args_list
    return item, (calls[-1].args[0] if calls else None)


def make_downloader(cfg_over=None):
    cfg = {**config.DEFAULTS, "download_dir": "", "download_target_dir": "", **(cfg_over or {})}
    return downloader.Downloader(cfg)


@pytest.fixture(autouse=True)
def _no_persistence(monkeypatch):
    """整个模块零落盘：不读写仓库的 download_tasks.json / download_history.json。"""
    monkeypatch.setattr(config, "load_history", lambda: [])
    monkeypatch.setattr(config, "save_tasks", lambda *a, **k: True)
    monkeypatch.setattr(config, "save_history", lambda *a, **k: True)
    monkeypatch.setattr(config, "load_tasks", lambda: [])


# ---------------------------------------------------------------- 配置面

def test_config_defaults_are_conservative():
    assert config.DEFAULTS["route_by_type"] is False
    assert config.DEFAULTS["route_model_group"] is True   # 分组只在分流开着时才有意义，本身默认开
    assert config.DEFAULTS["comfyui_models_root"] == ""


def test_normalize_rejects_dirty_route_values():
    cfg = {"route_by_type": "true", "comfyui_models_root": "  D:\\ComfyUI\\models  "}
    config.normalize_ui_preferences(cfg)
    assert cfg["route_by_type"] is False            # 只有显式 true 才开：脏值一律当关
    assert cfg["comfyui_models_root"] == "D:\\ComfyUI\\models"


def test_normalize_keeps_model_group_on_unless_explicitly_off():
    for given, want in (({}, True), ({"route_model_group": True}, True),
                        ({"route_model_group": False}, False),
                        ({"route_model_group": "false"}, True),   # 脏字符串不当关（默认开）
                        ({"route_model_group": 0}, True)):
        cfg = {"route_by_type": True}
        cfg.update(given)
        config.normalize_ui_preferences(cfg)
        assert cfg["route_model_group"] is want, given


def test_route_type_dirs_default_empty_and_normalized(tmp_path):
    assert config.DEFAULTS["route_type_dirs"] == {}
    custom = str(tmp_path / "E_loras")
    cfg = {"route_type_dirs": {" loras ": " %s " % custom, "bogus": custom,
                               "vae": "", "checkpoints": "relative\\dir", "unet": 123}}
    config.normalize_ui_preferences(cfg)
    assert cfg["route_type_dirs"] == {"loras": os.path.normpath(custom)}
    cfg = {"route_type_dirs": "not-a-dict"}
    config.normalize_ui_preferences(cfg)
    assert cfg["route_type_dirs"] == {}


def test_route_type_dirs_override_lands_lora_in_custom_dir(tmp_path):
    """route_type_dirs 按类型覆盖落点：loras 去 E:\\loras 这类独立目录，其它类型仍走模型根。"""
    root = comfy_root(tmp_path, "vae")               # models 根下没有 loras 目录
    custom = tmp_path / "E_loras"
    custom.mkdir()
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root,
                 route_type_dirs={"loras": str(custom)})
    a.api.get_model = Mock(return_value={"id": 456, "name": "Demo Model", "type": "LORA"})
    a.api.get_model_version = Mock(return_value=version_for([LORA_FILE]))
    item, task = enqueue(a)
    assert item["ok"] and task is not None
    expect = gnest(str(custom), "", "Demo Model")
    assert task.info["routed_dir"] == expect
    assert task.info["route_source"] == "type"
    assert os.path.isdir(expect)
    assert not os.path.isdir(os.path.join(root, "loras"))
    vae_file = {"id": 3, "name": "demo_vae.safetensors", "type": "VAE", "sizeKB": 1000,
                "downloadUrl": "https://civitai.com/api/download/models/123?fileId=3",
                "hashes": {"SHA256": "3" * 64}}
    dest, reason, source = a._route_dest_dir({"id": 456, "name": "Demo VAE", "type": "VAE"},
                                             version_for([vae_file]), vae_file, "demo_vae")
    assert dest == gnest(root, "vae", "Demo VAE"), reason
    assert source == "type"


def test_route_type_dirs_missing_override_dir_does_not_fall_back(tmp_path):
    """覆盖目录不可用时该类型不分流：绝不悄悄落回旧位置（旧位置存在也不行）。"""
    root = comfy_root(tmp_path, "loras")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root,
                 route_type_dirs={"loras": str(tmp_path / "gone")})
    dest, reason, source = a._route_dest_dir({"type": "LORA", "name": "Demo Model"},
                                             version_for([LORA_FILE]), LORA_FILE, "demo")
    assert dest is None and source == "type_dir"
    assert "指定目录不可用" in reason


def test_route_type_dirs_override_dir_is_scanned_as_model_root(tmp_path):
    root = comfy_root(tmp_path)
    custom = tmp_path / "E_loras"
    custom.mkdir()
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root,
                 route_type_dirs={"loras": str(custom)})
    roots = [os.path.normcase(os.path.abspath(r)) for r in a._models_roots()]
    assert os.path.normcase(os.path.abspath(str(custom))) in roots
    with_status = [os.path.normcase(os.path.abspath(r["path"]))
                   for r in a._model_roots_with_status()]
    assert os.path.normcase(os.path.abspath(str(custom))) in with_status


def test_route_type_dirs_owner_guard_reads_override_dir(tmp_path):
    """归属守卫也要看覆盖目录里的窝：别人的窝另开带模型 ID 的窝，绝不合流。"""
    root = comfy_root(tmp_path)
    custom = tmp_path / "E_loras"
    custom.mkdir()
    nest = custom / model_routing.bundle_name_for("Same Name", "")
    nest.mkdir()
    (nest / "old.civitai.info").write_text(json.dumps({"modelId": 111}), encoding="utf-8")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root,
                 route_type_dirs={"loras": str(custom)})
    dest, reason, _ = a._route_dest_dir({"id": 222, "name": "Same Name", "type": "LORA"},
                                        version_for([LORA_FILE]), LORA_FILE, "demo")
    assert dest == str(custom / (model_routing.bundle_name_for("Same Name", "") + "_222")), reason
    assert nest.is_dir()


# ---------------------------------------------------------------- 关闭态＝回归护栏

def test_disabled_routing_keeps_pre_change_destination(tmp_path):
    (tmp_path / "global").mkdir(parents=True, exist_ok=True)
    a = make_app(tmp_path)
    dest, reason, source = a._route_dest_dir({"type": "Checkpoint", "name": "Demo Model"},
                                             a.api.get_model_version.return_value, CKPT_FILE, "demo")
    assert (dest, reason, source) == (None, "未开启分流", "none")
    item, task = enqueue(a)
    assert item["ok"] and task is not None
    assert "routed_dir" not in task.info
    assert task.info["route_reason"] == "未开启分流"
    assert task.dest_dir == ""                       # 入队时不落定，与改动前完全一致
    assert make_downloader(a.cfg)._resolve_dest(task) == str(tmp_path / "downloads")


def test_missing_or_bogus_models_root_counts_as_disabled(tmp_path):
    for bad in ("", "   ", str(tmp_path / "does-not-exist")):
        a = make_app(tmp_path, route_by_type=True, comfyui_models_root=bad)
        dest, reason, source = a._route_dest_dir({"type": "Checkpoint", "name": "n"},
                                                 version_for([CKPT_FILE]), CKPT_FILE, "demo")
        assert dest is None and source == "none"
        assert "未开启分流" in reason                 # 一眼看出是「没开」而不是「判定失败」


# ---------------------------------------------------------------- 类型目录缺失＝不分流

def test_absent_type_folder_is_not_created_and_explains_why(tmp_path):
    root = comfy_root(tmp_path)                      # 一个类型目录都没建
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    dest, reason, source = a._route_dest_dir({"type": "LORA", "name": "Demo Model"},
                                             version_for([LORA_FILE]), LORA_FILE, "demo")
    assert dest is None and source == "type"
    assert "不存在" in reason and "不新建类型目录" in reason
    assert not os.path.isdir(os.path.join(root, "loras"))      # 绝不 mkdir 类型目录（用户明确要求）


def test_same_name_file_blocking_model_nest_is_left_alone(tmp_path):
    """有人把模型名当**文件名**用了：窝的位置被文件占着 → 不分流，那个文件一个字节都不许动。"""
    root = comfy_root(tmp_path, "loras")
    blocker = Path(root) / "loras" / "Demo Model"
    blocker.write_text("有人把模型名当文件名用了", encoding="utf-8")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    dest, reason, _ = a._route_dest_dir({"type": "LORA", "name": "Demo Model"},
                                        version_for([LORA_FILE]), LORA_FILE, "demo")
    assert dest is None and "同名文件占用" in reason
    assert blocker.read_text(encoding="utf-8") == "有人把模型名当文件名用了"   # 原文件一个字节都没动


def test_same_name_file_inside_nest_forces_its_own_level(tmp_path):
    """窝里已经躺着一个同名文件（读不出版本，可能是用户自己放的）：不覆盖它，给它单独开一层。"""
    root = comfy_root(tmp_path, "loras")
    nest = Path(root) / "loras" / model_routing.bundle_name_for("Demo Model", "")
    nest.mkdir(parents=True)
    stray = nest / "demo.safetensors"
    stray.write_bytes(b"someone-elses-weights")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    dest, reason, _ = a._route_dest_dir({"id": 456, "name": "Demo Model", "type": "LORA"},
                                        version_for([LORA_FILE]), CKPT_FILE, "demo")
    assert dest == str(nest / "demo_v1"), reason                 # 文件段目录名带版本名
    assert stray.read_bytes() == b"someone-elses-weights", "别人那份权重没被顶掉"


# ---------------------------------------------------------------- 正常分流

def test_lora_routes_into_model_nest(tmp_path):
    root = comfy_root(tmp_path, "loras")
    (tmp_path / "global").mkdir(parents=True, exist_ok=True)
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    a.api.get_model = Mock(return_value={"id": 456, "name": "Demo Model", "type": "LORA"})
    a.api.get_model_version = Mock(return_value=version_for([LORA_FILE]))
    item, task = enqueue(a)
    assert item["ok"] and task is not None
    # 落点只到「模型窝」这一层：文件名照原样躺在窝里（窝名来自 C 站模型名，文件名来自下载命名）。
    # 绝不给每个文件再套一层目录 —— 那样示例图就比模型多钻一层，资源库里点两下才看得到图。
    expect = gnest(root, "loras", "Demo Model")
    assert task.info["routed_dir"] == expect
    assert task.filename == "demo_lora.safetensors"
    assert task.info["route_source"] == "type"
    assert os.path.isdir(expect)                     # 只有分流成功才建模型名目录
    assert item["dest_dir"] == expect                # 下载列表能直接显示落点
    assert "loras" in item["route_reason"]
    assert make_downloader(a.cfg)._resolve_dest(task) == expect     # 压过 download_target_dir


def test_download_url_derives_model_id_from_version(tmp_path):
    """扩展归档提交的是 /api/download/models/<vid>：URL 里没有 modelId，但版本载荷自带。

    不补这一步，model.type 永远拿不到，类型分流必然判成「判不出」并落回 dest_subdir
    —— 实测归档把 20 多个配图写进了 D:\\C站\\<模型名_版本> 而不是 ComfyUI 的 loras\\<名>。
    """
    root = comfy_root(tmp_path, "loras")
    (tmp_path / "global").mkdir(parents=True, exist_ok=True)
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    a.api.resolve_url = Mock(return_value=(None, 123))       # 下载链接只解析出版本号
    a.api.get_model = Mock(return_value={"id": 456, "name": "Demo Model", "type": "LORA"})
    version = dict(version_for([LORA_FILE]), modelId=456)
    a.api.get_model_version = Mock(return_value=version)
    item = a._enqueue_one("https://civitai.red/api/download/models/123?fileId=1",
                          _version=dict(version, files=copy_files(version["files"])),
                          _file=version["files"][0])
    assert item["ok"] and item.get("routed") is True, item
    assert item["dest_dir"].startswith(os.path.join(root, "loras")), item["dest_dir"]
    assert item["bundle"], "分流与令牌必须成对出现"
    assert a.api.get_model.call_args.args[0] == "456", "必须用版本载荷里的 modelId 回查模型"


def test_checkpoint_header_splits_checkpoints_and_diffusion_models(tmp_path):
    root = comfy_root(tmp_path, "checkpoints", "diffusion_models")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    version = version_for([CKPT_FILE], base_model="SD 1.5")
    model_obj = {"type": "Checkpoint", "name": "Demo Model"}
    for blob, folder in ((FULL_FT, "checkpoints"), (DIT, "diffusion_models")):
        with patch.object(civitai_api, "build_opener", return_value=range_opener(blob)):
            dest, reason, source = a._route_dest_dir(model_obj, version, CKPT_FILE, "demo")
        assert dest == gnest(root, folder, "Demo Model"), "%s -> %s" % (folder, reason)
        assert source == "header" and "头" in reason      # 原因要说清是「按文件头」判的
        assert os.path.isdir(dest)
    assert os.path.isdir(gnest(root, "checkpoints", "Demo Model"))
    assert os.path.isdir(gnest(root, "diffusion_models", "Demo Model"))


def test_probe_only_for_ambiguous_safetensors(tmp_path):
    root = comfy_root(tmp_path, "loras", "vae", "checkpoints")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    seen = []
    opener = range_opener(FULL_FT, seen=seen)
    with patch.object(civitai_api, "build_opener", return_value=opener):
        # 类型已经确定的 LoRA / VAE 不该浪费两次 Range 请求
        assert a._route_dest_dir({"type": "LORA", "name": "n"}, version_for([LORA_FILE]),
                                 LORA_FILE, "demo")[0]
        vae = dict(LORA_FILE, name="v.safetensors", type="VAE")
        assert a._route_dest_dir({"type": "VAE", "name": "n"}, version_for([vae]), vae, "v")[0]
        # GGUF 不是 safetensors：只按类型映射，绝不读头
        gguf = dict(CKPT_FILE, id=9, name="demo-Q4_K_M.gguf",
                   downloadUrl="https://civitai.com/api/download/models/123?fileId=9")
        dest, _, source = a._route_dest_dir({"type": "Checkpoint", "name": "Demo Model"},
                                            version_for([gguf]), gguf, "demo")
        assert dest == gnest(root, "checkpoints", "Demo Model") and source == "type"
    assert seen == []                                   # 一条请求都没发


def test_sniff_request_carries_bearer_only_with_key(tmp_path):
    root = comfy_root(tmp_path, "checkpoints")
    version = version_for([CKPT_FILE])
    seen = []
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    with patch.object(civitai_api, "build_opener", return_value=range_opener(FULL_FT, seen=seen)):
        assert a._route_dest_dir({"type": "Checkpoint", "name": "Demo Model"}, version,
                                 CKPT_FILE, "demo")[0]
    assert seen and all(r.get_header("Authorization") == "Bearer " + KEY for r in seen)
    assert [r.get_header("Range") for r in seen] == ["bytes=0-7", "bytes=8-%d" % (len(FULL_FT) - 1)]
    # 无 Key（受限资源之外的情形）不能发空 Bearer
    seen2 = []
    b = make_app(tmp_path, route_by_type=True, comfyui_models_root=root, api_key="")
    with patch.object(civitai_api, "build_opener", return_value=range_opener(FULL_FT, seen=seen2)):
        b._route_dest_dir({"type": "Checkpoint", "name": "Demo Model"}, version, CKPT_FILE, "demo")
    assert seen2 and all(r.get_header("Authorization") is None for r in seen2)


# ---------------------------------------------------------------- 嗅探降级

SNIFF_FAILURES = {
    "拿不到字节(403)": range_opener(None),
    "307 跳登录页回 HTML": range_opener(b"<html>login</html>" * 200, status=200,
                                     ctype="text/html; charset=utf-8"),
    "Range 被忽略回 200": range_opener(FULL_FT, status=200),
    "长度字段超上限": range_opener(struct.pack("<Q", model_routing.MAX_HEADER_SIZE + 1) + b"{"),
    "半截头（正文被截断）": range_opener(FULL_FT[:40]),
    "content-type 是 json": range_opener(FULL_FT, ctype="application/json"),
    "opener 直接抛错": Mock(open=Mock(side_effect=OSError("连接被掐断"))),
}


@pytest.mark.parametrize("label", sorted(SNIFF_FAILURES))
def test_sniff_failures_never_break_and_still_route_by_type(tmp_path, label):
    root = comfy_root(tmp_path, "checkpoints")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    version = version_for([CKPT_FILE])
    with patch.object(civitai_api, "build_opener", return_value=SNIFF_FAILURES[label]):
        dest, reason, source = a._route_dest_dir({"type": "Checkpoint", "name": "Demo Model"},
                                                 version, CKPT_FILE, "demo")
    assert dest == gnest(root, "checkpoints", "Demo Model"), "%s -> %s" % (label, reason)
    assert source == "type", label               # 降级为「只按类型映射」，不是报错
    assert "按 C 站模型类型 Checkpoint 落 checkpoints" in reason, label


def test_download_url_unavailable_degrades_to_type_only(tmp_path):
    """file_download_url 自己抛错（受限/无链接）也不能连累分流判定。"""
    root = comfy_root(tmp_path, "checkpoints")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    with patch.object(a.api, "file_download_url",
                      side_effect=civitai_api.CivitaiError("无下载链接")):
        dest, reason, source = a._route_dest_dir({"type": "Checkpoint", "name": "Demo Model"},
                                                 version_for([CKPT_FILE]), CKPT_FILE, "demo")
    assert dest == gnest(root, "checkpoints", "Demo Model") and source == "type"
    assert "checkpoints" in reason


def test_probe_budget_exhausted_degrades_without_network(tmp_path):
    """总时限（_SNIFF_BUDGET_S）用完就放弃嗅探：同步入队链路（归档桥）不能被网络拖住。"""
    root = comfy_root(tmp_path, "checkpoints")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    a._SNIFF_BUDGET_S = -1                      # 预算已经用完
    seen = []
    with patch.object(civitai_api, "build_opener", return_value=range_opener(FULL_FT, seen=seen)):
        dest, reason, source = a._route_dest_dir({"type": "Checkpoint", "name": "Demo Model"},
                                                 version_for([CKPT_FILE]), CKPT_FILE, "demo")
    assert dest == gnest(root, "checkpoints", "Demo Model") and source == "type"
    assert seen == []


def test_download_still_enqueues_when_sniff_explodes(tmp_path):
    """嗅探炸了也必须正常入队：分流只是锦上添花。"""
    root = comfy_root(tmp_path, "checkpoints")
    (tmp_path / "global").mkdir(parents=True, exist_ok=True)
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    with patch.object(civitai_api, "build_opener",
                      return_value=Mock(open=Mock(side_effect=RuntimeError("代理炸了")))):
        item, task = enqueue(a)
    assert item["ok"] is True and task is not None
    assert item["route_source"] == "type"
    assert make_downloader(a.cfg)._resolve_dest(task) == task.info["routed_dir"]


# ---------------------------------------------------------------- 不分流的类型

def test_unclassified_type_keeps_current_behaviour(tmp_path):
    root = comfy_root(tmp_path, "checkpoints")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    flow = {"id": 7, "name": "flow.json", "type": "Workflow",
            "downloadUrl": "https://civitai.com/api/download/models/123?fileId=7", "hashes": {}}
    dest, reason, source = a._route_dest_dir({"type": "Workflows", "name": "Demo Model"},
                                             version_for([flow]), flow, "flow")
    assert dest is None and source == "none"
    assert "不分流" in reason and "保持现有落盘" in reason   # 文案给人看，不暴露内部配置键名
    assert os.listdir(os.path.join(root, "checkpoints")) == []   # 一个目录都没多


def test_motion_module_header_is_never_routed(tmp_path):
    root = comfy_root(tmp_path, "checkpoints")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    blob = header_blob("model.diffusion_model.input_blocks.0.0.weight",
                       "motion_modules.04.zero_conv.weight")
    with patch.object(civitai_api, "build_opener", return_value=range_opener(blob)):
        dest, reason, source = a._route_dest_dir({"type": "MotionModule", "name": "Demo Model"},
                                                 version_for([CKPT_FILE]), CKPT_FILE, "demo")
    assert dest is None and source == "none" and "不分流" in reason


# ---------------------------------------------------------------- 优先级与回落

def test_dest_explicit_beats_routed_dir(tmp_path):
    routed = tmp_path / "models" / "loras" / "Demo"
    routed.mkdir(parents=True)
    explicit = str(tmp_path / "更新下载目标")
    task = downloader.DownloadTask("https://civitai.invalid/f", explicit, "demo.safetensors",
                                   info={"dest_explicit": True, "routed_dir": str(routed)})
    d = make_downloader({"download_target_dir": str(tmp_path / "global")})
    assert d._resolve_dest(task) == explicit          # 用户显式指定永远最优先
    task.info.pop("dest_explicit")
    assert d._resolve_dest(task) == str(routed)       # 去掉显式标记才轮到分流


def test_routed_dir_wins_over_global_target_and_task_dest(tmp_path):
    routed = tmp_path / "models" / "vae" / "Demo"
    routed.mkdir(parents=True)
    task = downloader.DownloadTask("https://civitai.invalid/f", str(tmp_path / "任务自带"),
                                   "demo.safetensors", info={"routed_dir": str(routed)})
    d = make_downloader({"download_target_dir": str(tmp_path / "global"),
                         "download_dir": str(tmp_path / "default")})
    assert d._resolve_dest(task) == str(routed)


def test_deleted_routed_dir_falls_back_instead_of_raising(tmp_path):
    routed = tmp_path / "models" / "loras" / "Demo"
    routed.mkdir(parents=True)
    global_dir = tmp_path / "global"
    global_dir.mkdir()
    d = make_downloader({"download_target_dir": str(global_dir),
                         "download_dir": str(global_dir)})
    task = downloader.DownloadTask("https://civitai.invalid/f", "", "demo.safetensors",
                                   info={"routed_dir": str(routed)})
    assert d._resolve_dest(task) == str(routed)
    routed.rmdir()                                    # 用户手删 / 换盘
    assert d._resolve_dest(task) == str(global_dir)    # 回落现有落点，不报错也不重建
    assert not routed.exists()


def test_enqueue_with_explicit_dest_skips_routing(tmp_path):
    root = comfy_root(tmp_path, "checkpoints")
    explicit = tmp_path / "old_version_dir"
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    item, task = enqueue(a, dest_dir=str(explicit), skip_if_exists=True)
    assert item["ok"], item
    assert "routed_dir" not in task.info               # 更新下载不被分流搬走
    assert "指定落点优先" in task.info["route_reason"]
    assert make_downloader(a.cfg)._resolve_dest(task) == str(explicit)
    assert not os.path.isdir(os.path.join(root, "checkpoints", "demo"))


def test_enqueue_skips_routing_when_explicit_target_is_set(tmp_path):
    """用户显式选了下载目标：入队就不算分流，也不创建模型窝（新优先级）。"""
    root = comfy_root(tmp_path, "checkpoints")
    target = tmp_path / "target"
    target.mkdir()
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root,
                 download_target_dir=str(target))
    item, task = enqueue(a)
    assert item["ok"], item
    assert "routed_dir" not in task.info
    assert "目标" in task.info["route_reason"] and "未分流" in task.info["route_reason"]
    assert not os.path.isdir(os.path.join(root, "checkpoints", "Demo Model"))
    assert make_downloader(a.cfg)._resolve_dest(task) == str(target)


def test_invalid_target_blocks_enqueue_and_parse_urls(tmp_path):
    """目标目录失效是显式选择失效：不建任务、不静默回落到默认目录。"""
    root = comfy_root(tmp_path, "checkpoints")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root,
                 download_target_dir=str(tmp_path / "拔掉的移动硬盘"))
    item, task = enqueue(a)
    assert not item["ok"] and "下载目标文件夹不可用" in item["msg"]
    assert task is None
    started = a.parse_urls(["https://civitai.red/models/456?modelVersionId=123"])
    assert started.get("started") is False and "下载目标文件夹不可用" in started.get("msg", "")
    assert not os.path.isdir(os.path.join(root, "checkpoints", "Demo Model"))


def test_detect_comfy_root_finds_type_dir_layout(tmp_path):
    root = comfy_root(tmp_path, "loras", "checkpoints", "vae")
    other = tmp_path / "普通下载目录"
    other.mkdir()
    a = make_app(tmp_path)
    info = a.detect_comfy_root([str(other), root])
    assert info["ok"] and info["root"] == root
    assert set(info["markers"]) >= {"loras", "checkpoints", "vae"}
    assert a.detect_comfy_root([str(other)])["root"] == ""
    assert a.detect_comfy_root([str(tmp_path / "不存在")])["root"] == ""


def test_hf_relative_subdir_semantics_unchanged(tmp_path):
    """hf_rel 分支不能被 routed_dir 抢走语义（分流任务永远不带 hf_rel，这里钉住原行为）。"""
    base = tmp_path / "global"
    base.mkdir()
    task = downloader.DownloadTask("https://huggingface.co/x", "", "m.bin", info={"hf_rel": "a/b"})
    d = make_downloader({"download_target_dir": str(base)})
    assert d._resolve_dest(task) == os.path.join(str(base), "a", "b")


def test_routing_priority_survives_task_round_trip(tmp_path):
    """持久化往返（dest_dir 已被写成落点）后落点仍稳定：to_dict/from_dict 不丢 routed_dir。"""
    routed = tmp_path / "models" / "loras" / "Demo"
    routed.mkdir(parents=True)
    task = downloader.DownloadTask("https://civitai.invalid/f", str(routed), "demo.safetensors",
                                   info={"routed_dir": str(routed), "route_reason": "按类型落 loras"})
    restored = downloader.DownloadTask.from_dict(task.to_dict())
    assert restored.info["routed_dir"] == str(routed)
    assert restored.info["route_reason"] == "按类型落 loras"
    assert make_downloader({"download_target_dir": str(tmp_path / "g")})._resolve_dest(restored) == str(routed)


# ---------------------------------------------------------------- 防重入

def test_two_tasks_routed_to_same_bundle_do_not_write_concurrently(tmp_path):
    routed = tmp_path / "models" / "loras" / "demo"
    routed.mkdir(parents=True)
    global_dir = tmp_path / "global"
    global_dir.mkdir()
    d = downloader.Downloader({**config.DEFAULTS, "max_concurrent_downloads": 2,
                               "download_target_dir": str(global_dir)})
    mk = lambda: downloader.DownloadTask("https://civitai.invalid/f", "", "demo.safetensors",
                                         info={"routed_dir": str(routed)})
    a, b = mk(), mk()
    expect = os.path.normcase(os.path.abspath(os.path.join(str(routed), "demo.safetensors")))
    assert d._resolve_dest(a) == d._resolve_dest(b) == str(routed)   # 同一落点 + 同一文件名
    started, release = threading.Event(), threading.Event()
    finished = []

    def fake_impl(task):
        # 真实 _download_impl 的第一步同样是取 _claimed_dest；这里同口径读 dest_dir，
        # 只模拟「正在往这个路径写」，然后把状态收尾，交给 finally 释放占位。
        started.set()
        release.wait(5)
        finished.append((task.id, task.dest_dir))
        task.status = downloader.ST_DONE

    d._download_impl = fake_impl
    d.add_task(a)
    d.add_task(b)
    try:
        assert started.wait(5), "worker 未认领任务"
        time.sleep(0.3)
        assert a.id in d._active_ids
        # ★ 同路径防重入：第二个任务必须还在排队，不能同时往同一目录写同一个文件
        assert b.id not in d._active_ids
        assert b.status == downloader.ST_PENDING
        assert list(d._active_paths.values()) == [expect]
        release.set()
        for _ in range(150):
            if len(finished) == 2:
                break
            time.sleep(0.05)
    finally:
        d._stop = True
        release.set()
    assert len(finished) == 2, finished                # 前一个让位后第二个才继续
    assert {p for _, p in finished} == {str(routed)}   # 两者落点同源（都来自 routed_dir）


def test_routed_tasks_with_different_names_share_bundle_dir(tmp_path):
    """同一流向目录里不同文件名不互相阻塞（防止把防重入写成「同目录串行」）。"""
    bundle = tmp_path / "models" / "loras" / "Demo"
    bundle.mkdir(parents=True)
    d = downloader.Downloader({**config.DEFAULTS, "max_concurrent_downloads": 2,
                               "download_target_dir": str(tmp_path / "g")})
    (tmp_path / "g").mkdir()
    mk = lambda name: downloader.DownloadTask("https://civitai.invalid/f", "", name,
                                             info={"routed_dir": str(bundle)})
    a, b = mk("one.safetensors"), mk("two.safetensors")
    done, release = [], threading.Event()
    d._download_impl = lambda t: (done.append(t.filename), release.wait(5),
                                  setattr(t, "status", downloader.ST_DONE))
    d.add_task(a)
    d.add_task(b)
    try:
        for _ in range(100):
            if len(done) == 2:
                break
            time.sleep(0.05)
        assert len(done) == 2, done                    # 两个不同文件可以同时开跑
    finally:
        d._stop = True
        release.set()


# ---------------------------------------------------------------- 路径安全

HOSTILE = ["../../evil", "..", ".", "C:\\Windows", "\\\\server\\share", "/etc", "C:/x",
           "NUL", "con.txt", "  ", "a" * 400, "emoji🙂/../../x", "laser<|>?*", "\u202e..\\win"]


@pytest.mark.parametrize("name", HOSTILE)
def test_hostile_model_names_cannot_escape_models_root(tmp_path, name):
    root = comfy_root(tmp_path, "loras")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    dest, reason, _ = a._route_dest_dir({"type": "LORA", "name": name},
                                        version_for([LORA_FILE]), LORA_FILE, "demo")
    ar = os.path.abspath(root)
    if dest is None:
        # 允许的不分流原因（都保持现有落盘）：类型目录缺失 / 段名不合法 / 同名文件占用 /
        # 路径过长 / 拿不到模型名；超短名在 Windows 上会以创建失败收场
        assert any(k in reason for k in ("不存在", "同名文件占用", "创建失败", "不合法",
                                         "过长", "拿不到 C 站模型名")), (name, reason)
        assert not (Path(root) / "loras" / "evil").exists()
        return
    # 分组形状 <类型key>\<模型窝>：窝名要过安全判据，父链必须落在根里（文件直接躺窝里，没有第三层）
    seg = os.path.basename(dest)
    assert os.path.dirname(os.path.abspath(dest)) == os.path.join(ar, "loras"), (name, dest)
    assert os.path.commonpath([ar, os.path.abspath(dest)]) == ar, (name, dest)
    assert os.sep not in seg and "/" not in seg and "\x00" not in seg, (name, seg)
    assert len(seg.encode("utf-8")) <= 80 + 9 + 8, (name, seg)
    assert model_routing.is_safe_segment(seg), (name, seg)


@pytest.mark.parametrize("name", HOSTILE)
def test_model_name_is_not_used_when_grouping_is_off(tmp_path, name):
    """关掉分组 = 旧形状逐字不变：模型名（再脏）都不参与落点，只认文件名主干。"""
    root = comfy_root(tmp_path, "loras")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root, route_model_group=False)
    dest, reason, _ = a._route_dest_dir({"type": "LORA", "name": name},
                                        version_for([LORA_FILE]), LORA_FILE, "demo")
    assert dest == os.path.join(root, "loras", "demo"), (name, reason)


def test_resolve_dest_dir_rejects_raw_traversal_bundles(tmp_path):
    root = comfy_root(tmp_path, "loras")
    for bad in ("..", "../evil", "a\\b", "a/b", "C:x", "\\\\server\\share", "."):
        assert model_routing.resolve_dest_dir(root, "loras", bad) is None, bad
    assert sorted(p.name for p in (Path(root) / "loras").iterdir()) == []


# ---------------------------------------------------------------- 按模型分组（route_model_group）

def test_versions_of_one_model_share_one_model_folder(tmp_path):
    """实战调演形状：一个 C 站模型的多个版本聚在同一个模型窝里，**权重与附属文件都躺在窝里**。

    照抄 2026-10-27 在模型 2947136（鲸鱼娘-DeepSeek Whalegirl，4 个底座 7 个版本）上看到的样子，
    只是那会儿窝内还按文件套了一层目录——用户要的正是把那一层压平。
    """
    root = comfy_root(tmp_path, "loras")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    model = {"id": 456, "name": "鲸鱼娘-DeepSeek Whalegirl", "type": "LORA"}
    stems = ("Moss-年轻鲸鱼娘", "Anima-年轻鲸鱼娘", "Krea2-鲸鱼娘")
    nest = Path(root) / "loras" / model_routing.bundle_name_for(model["name"], "")
    for i, stem in enumerate(stems):
        f = dict(LORA_FILE, id=200 + i, name=stem + ".safetensors")
        dest, reason, source = a._route_dest_dir(model, version_for([f]), f, stem)
        assert dest == str(nest), (stem, reason)
        assert source == "type" and os.path.isdir(dest)
        # 把这一版真的「落」进窝：下一个版本进来时看到的就是一个已经有同名侧车的窝
        (nest / (stem + ".safetensors")).write_bytes(b"w" * 8)
        sidecar(nest, stem, {"modelId": 456, "versionId": 123})
    assert sorted(p.name for p in nest.iterdir()) == sorted(
        [s + ".safetensors" for s in stems] + [s + ".civitai.info" for s in stems])


def test_same_stem_other_version_does_not_overwrite(tmp_path):
    """唯一性守卫：窝里那份同名文件登记的是**别的版本** → 新这份进窝里自己的一层，旧的不动。"""
    root = comfy_root(tmp_path, "loras")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    nest = Path(root) / "loras" / model_routing.bundle_name_for("Demo Model", "")
    nest.mkdir(parents=True)
    sidecar(nest, "demo", {"modelId": 456, "versionId": 999})   # 老版本 v999 已经占了这个名字
    old_file = nest / "demo.safetensors"
    old_file.write_bytes(b"v999")
    old_images = nest / "demo.images"
    old_images.mkdir()
    dest, reason, _ = a._route_dest_dir({"id": 456, "name": "Demo Model", "type": "LORA"},
                                        version_for([LORA_FILE]), CKPT_FILE, "demo")
    assert dest == str(nest / "demo_v1"), reason
    assert old_file.read_bytes() == b"v999" and old_images.is_dir(), "老版本的权重和图都还在原处"


def test_same_stem_same_version_lands_flat_again(tmp_path):
    """同版本重下：守卫认得那份侧车登记的就是本次这个版本 → 继续平铺，让「已存在就跳过」生效。"""
    root = comfy_root(tmp_path, "loras")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    nest = Path(root) / "loras" / model_routing.bundle_name_for("Demo Model", "")
    nest.mkdir(parents=True)
    sidecar(nest, "demo", {"modelId": 456, "version_id": "123"})
    dest, reason, _ = a._route_dest_dir({"id": 456, "name": "Demo Model", "type": "LORA"},
                                        version_for([LORA_FILE]), CKPT_FILE, "demo")
    assert dest == str(nest), reason


def test_same_stem_same_size_other_version_never_shortcuts_to_flat(tmp_path):
    """真机踩过的洞（模型 1333749「Add Detail - Slider」）：SDXL 与 Pony 两个版本
    **同名且同大小**（各 5.20MB）。侧车已经写明窝里那份是 1506027，本次是 1506035 ——
    字节数兜底不许翻侧车的判决。放行的话响应就是 `skipped=exists`，用户以为下的是 Pony，
    手里拿到的其实是 SDXL，而且永远不会知道自己少了什么。
    """
    root = comfy_root(tmp_path, "loras")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    nest = Path(root) / "loras" / model_routing.bundle_name_for("Add Detail", "")
    nest.mkdir(parents=True)
    stem = "Add_Details_v1.2"
    sidecar(nest, stem, {"modelId": 1333749, "versionId": 1506027})
    flat = nest / (stem + ".safetensors")
    flat.write_bytes(b"SDXL" * 256)                       # 正好 1024 字节 = sizeKB 1.0
    f = dict(CKPT_FILE, id=9, name=stem + ".safetensors", sizeKB=1.0)
    model = {"id": 1333749, "name": "Add Detail", "type": "LORA"}

    pony = dict(version_for([f], base_model="PonyXL"), id=1506035, name="Pony")
    dest, reason, _src = a._route_dest_dir(model, pony, f, stem)
    assert dest == str(nest / "Add_Details_v1.2_Pony"), reason
    assert flat.read_bytes() == b"SDXL" * 256, "先到那份一个字节都没动"
    assert os.path.isfile(os.path.join(nest, stem + ".civitai.info")), "先到那份的侧车也不许被覆盖"

    # 同版本重下：字节数与侧车都指向本次这个版本 → 照旧平铺，让「已存在就跳过」生效
    same = dict(version_for([f], base_model="SDXL 1.0"), id=1506027, name="SDXL")
    dest2, _r2, _s2 = a._route_dest_dir(model, same, f, stem)
    assert dest2 == str(nest)


def test_same_stem_unversioned_sidecar_falls_back_to_size(tmp_path):
    """侧车是别的软件写的、压根没登记版本：这时才允许用字节数兜底（关了元数据的用户靠它跳过重下）。"""
    root = comfy_root(tmp_path, "loras")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    nest = Path(root) / "loras" / model_routing.bundle_name_for("Demo Model", "")
    nest.mkdir(parents=True)
    sidecar(nest, "demo", {"name": "Demo Model", "activation text": "x"})
    (nest / "demo.safetensors").write_bytes(b"\0" * 1024)      # sizeKB=1.0 → 字节数对得上
    f = dict(CKPT_FILE, name="demo.safetensors", sizeKB=1.0)
    dest, reason, _ = a._route_dest_dir({"id": 456, "name": "Demo Model", "type": "LORA"},
                                        version_for([f]), f, "demo")
    assert dest == str(nest), reason
    # 大小对不上就是同名不同货：不许平铺覆盖别人那份
    (nest / "demo.safetensors").write_bytes(b"\0" * 999)
    dest2, reason2, _ = a._route_dest_dir({"id": 456, "name": "Demo Model", "type": "LORA"},
                                          version_for([f]), f, "demo")
    assert dest2 == str(nest / "demo_v1"), reason2


def test_other_versions_images_dir_also_counts_as_taken(tmp_path):
    """只有 `<名>.images/` 被别的版本占了（权重已被删掉）也一样不许平铺——否则别人的图目录会被写花。"""
    root = comfy_root(tmp_path, "loras")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    nest = Path(root) / "loras" / model_routing.bundle_name_for("Demo Model", "")
    (nest / "demo.images").mkdir(parents=True)
    sidecar(nest, "demo", {"modelId": 456, "version": {"id": 999, "name": "v999"}})
    dest, reason, _ = a._route_dest_dir({"id": 456, "name": "Demo Model", "type": "LORA"},
                                        version_for([LORA_FILE]), CKPT_FILE, "demo")
    assert dest == str(nest / "demo_v1"), reason


def test_same_name_different_model_does_not_share_folder(tmp_path):
    """归属守卫：窝里登记的 modelId 是别人的 → 另开一个带模型 ID 的窝，绝不合流。"""
    root = comfy_root(tmp_path, "loras")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    nest = Path(root) / "loras" / "Same Name"
    nest.mkdir(parents=True)
    (nest / "old.civitai.info").write_text(json.dumps({"modelId": 111}), encoding="utf-8")
    dest, reason, _ = a._route_dest_dir({"id": 222, "name": "Same Name", "type": "LORA"},
                                        version_for([LORA_FILE]), LORA_FILE, "demo")
    assert dest == str(nest.parent / ("Same Name_222")), reason
    assert os.path.isdir(dest) and nest.is_dir()          # 老窝一个字节都没动


def test_empty_or_sidecar_less_folder_is_reused(tmp_path):
    """空窝 / 用户手建的目录 / 侧车读不出 modelId → 当作本模型的窝复用，不为归属另开一份。"""
    root = comfy_root(tmp_path, "loras")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    nest = Path(root) / "loras" / "Demo Model"
    nest.mkdir(parents=True)
    (nest / "readme.txt").write_text("不是侧车", encoding="utf-8")
    (nest / "broken.civitai.info").write_text("{不是合法 json", encoding="utf-8")
    dest, reason, _ = a._route_dest_dir({"id": 456, "name": "Demo Model", "type": "LORA"},
                                        version_for([LORA_FILE]), LORA_FILE, "demo")
    assert dest == str(nest), reason


def test_missing_model_name_declines_instead_of_guessing(tmp_path):
    """拿不到 C 站模型名就不猜窝名：判不分流，落回现有目录。"""
    root = comfy_root(tmp_path, "loras")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    for blank in ({}, {"name": ""}, {"name": "   "}):
        dest, reason, source = a._route_dest_dir(dict(blank, type="LORA"),
                                                 version_for([LORA_FILE]), LORA_FILE, "demo")
        assert dest is None and source == "type", (blank, reason)
        assert "拿不到 C 站模型名" in reason, (blank, reason)
    assert sorted(p.name for p in (Path(root) / "loras").iterdir()) == []


def test_grouped_route_shortens_folders_before_giving_up_on_long_paths(tmp_path):
    """路径塞不下时先收缩目录名预算（绝不动文件名），收到下限还不行才判不分流。"""
    root = comfy_root(tmp_path, "loras")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    long_stem = "长" * 60
    model = {"id": 456, "name": "模" * 60, "type": "LORA"}
    f = dict(LORA_FILE, name=long_stem + ".safetensors")
    dest, reason, _ = a._route_dest_dir(model, version_for([f]), f, long_stem)
    assert dest, reason
    assert len(os.path.join(dest, long_stem + ".safetensors")) <= model_routing.MAX_TOTAL_PATH_LEN
    seg = os.path.basename(dest)
    assert len(seg.encode("utf-8")) <= 80 + 9 + 8, seg         # 窝名被字节预算夹过
    assert dest != gnest(root, "loras", model["name"]), "该收缩的是目录名，不是把 60 个汉字照抄进路径"


def test_grouped_route_refuses_when_root_is_too_deep(tmp_path):
    """收缩到下限仍然超长：判不分流、什么都不建，落回现有目录（不留下半个空窝）。"""
    deep = Path(tmp_path) / ("d" * 40) / ("e" * 40) / ("f" * 40) / "models"
    (deep / "loras").mkdir(parents=True)
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=str(deep))
    long_stem = "长" * 60
    model = {"id": 456, "name": "模" * 60, "type": "LORA"}
    f = dict(LORA_FILE, name=long_stem + ".safetensors")
    dest, reason, _ = a._route_dest_dir(model, version_for([f]), f, long_stem)
    assert dest is None and "过长" in reason, reason
    assert sorted(p.name for p in (deep / "loras").iterdir()) == []


def test_extension_generic_sidecars_are_not_clobbered(tmp_path):
    """扩展归档往窝里写的是**不带主干**的 `评论.txt` / `example.json` / `<模型名>.txt`：
    同一模型的第二个版本必须另开一层，否则第一版按版本抓的评论与提示词就被覆盖掉。
    桌面端自己写的 `<主干>_评论.txt` 带主干，不参与这条判定。"""
    root = comfy_root(tmp_path, "loras")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    nest = Path(root) / "loras" / model_routing.bundle_name_for("Demo Model", "")
    nest.mkdir(parents=True)
    (nest / "评论.txt").write_text("v999 的评论", encoding="utf-8")
    (nest / "example.json").write_text('{"triggerWord":"old"}', encoding="utf-8")
    (nest / "Demo Model.txt").write_text("v999 的模型信息", encoding="utf-8")
    f = dict(LORA_FILE, id=7, name="other_stem.safetensors")
    dest, reason, _src = a._route_dest_dir({"id": 456, "name": "Demo Model", "type": "LORA"},
                                           version_for([f]), f, "other_stem")
    assert dest == str(nest / "other_stem_v1"), reason
    assert "别的版本" in reason
    assert (nest / "评论.txt").read_text(encoding="utf-8") == "v999 的评论"
    assert (nest / "Demo Model.txt").read_text(encoding="utf-8") == "v999 的模型信息"
    # 换个主干也躲不开：那三份是「整个模型共用一个名字」的，所以照样得开一层
    (nest / "first_stem_评论.txt").write_text("a", encoding="utf-8")
    f2 = dict(LORA_FILE, id=8, name="third_stem.safetensors")
    dest2, reason2, _s2 = a._route_dest_dir({"id": 456, "name": "Demo Model", "type": "LORA"},
                                            version_for([f2]), f2, "third_stem")
    assert dest2 == str(nest / "third_stem_v1"), reason2


def test_same_version_rearchive_stays_flat(tmp_path):
    """同版本重归档：主干侧车能证明窝里那份就是本次这个版本 → 照旧平铺，不多开一层、不重下一份。"""
    root = comfy_root(tmp_path, "loras")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    nest = Path(root) / "loras" / model_routing.bundle_name_for("Demo Model", "")
    nest.mkdir(parents=True)
    sidecar(nest, "demo", {"modelId": 456, "versionId": 123})
    (nest / "demo.safetensors").write_bytes(b"v1")
    (nest / "评论.txt").write_text("本版本自己的评论", encoding="utf-8")
    dest, reason, _ = a._route_dest_dir({"id": 456, "name": "Demo Model", "type": "LORA"},
                                        version_for([CKPT_FILE]), CKPT_FILE, "demo")
    assert dest == str(nest), reason


# ---------------------------------------------------------------- 附属文件跟着进嵌套目录

def test_sidecars_and_preview_follow_the_routed_dir(tmp_path):
    root = comfy_root(tmp_path, "checkpoints")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root,
                 gen_metadata=True, metadata_format="both", download_cover=True,
                 archive_comments=True, models_dir=root, models_dirs=[root],
                 download_target_dir=root)
    bundle = os.path.join(root, "checkpoints", "demo")
    os.makedirs(bundle)
    model = os.path.join(bundle, "demo.safetensors")
    Path(model).write_bytes(b"fake-weights")
    task = downloader.DownloadTask("https://civitai.invalid/f", bundle, "demo.safetensors",
                                   info={"model_id": "456", "version_id": "123",
                                         "modelName": "Demo Model", "versionName": "v1",
                                         "routed_dir": bundle,
                                         "meta": {"info": {"name": "Demo Model",
                                                           "images": [{"url": IMG}]},
                                                  "sd": {"prompt": "demo"}}})
    client = Mock()
    client.fetch_comments = Mock(return_value={"status": "ok", "pages": 1,
                                               "items": [{"user": "阿强", "content": "好用"}]})
    client.fetch_reviews = Mock(return_value={"status": "ok", "items": []})

    def fake_image(url, dest, **kw):
        Path(dest).write_bytes(b"png")
        return True

    a._new_api = Mock(return_value=client)
    a._cache_history_task = Mock()
    a.move_file_to = Mock()
    a.dl.tasks = [task]
    with patch.object(webui, "_download_image", side_effect=fake_image):
        a._handle_dl_done(task)
    base = os.path.join(bundle, "demo")
    for suffix in (".civitai.info", ".json", ".preview.png", "_评论.txt"):
        assert os.path.isfile(base + suffix), suffix       # 本体与全部附属文件在同一嵌套目录
    assert [str(p) for p in Path(root).rglob("*.civitai.info")] == [base + ".civitai.info"]
    assert [str(p) for p in Path(root).rglob("*_评论.txt")] == [base + "_评论.txt"]
    # 摊平后示例帧也跟着分流目录走：就在权重所在的那一层（窝）里，名字带主干前缀，
    # 不再产出 `<名>.images/` 那一层（同 tests/test_images_autofill.py 的落点口径）。
    img_base = os.path.splitext(model)[0]
    assert webui._fill_root_writable(bundle) is True
    targets = webui._images_fill_targets(img_base, [{"url": IMG}])
    assert targets and all(os.path.dirname(dest) == bundle for _, _, dest in targets), targets
    assert [os.path.basename(dest) for _, _, dest in targets] == ["demo_image_01.png"], targets
    assert os.path.dirname(img_base) == bundle
    assert [str(p) for p in Path(root).rglob("*.images")] == [], "收尾链路不得再产出 <名>.images 目录"
    # 存量不搬家仍可用：窝里那层历史的 `<主干>.images/` 必须照样被读出来
    legacy = Path(bundle) / "demo.images"
    legacy.mkdir()
    (legacy / "image_02.png").write_bytes(b"x" * 40)
    assert [os.path.basename(p) for p, _k, _i in example_media.collect(model)] == ["image_02.png"]


def test_frames_land_beside_the_weight_with_no_images_dir(tmp_path):
    """补帧必须落在**窝根**（与权重同级），且不再建 `<名>.images/` 那一层（2.9.x 摊平，契约 §1）。

    这条取代旧的 `test_images_dir_is_created_inside_the_bundle`：那时判的是「`.images` 目录要开在
    嵌套目录里」，现在判的是相反的一面——一个 `.images` 都不许出现，帧名自带主干前缀躺在权重旁边。
    窝的层级仍然由分流决定（同 tests/test_model_routing.py），摊平不改落点目录。"""
    root = comfy_root(tmp_path, "checkpoints")
    bundle = os.path.join(root, "checkpoints", "demo")
    os.makedirs(bundle)
    model = os.path.join(bundle, "demo.safetensors")
    Path(model).write_bytes(b"fake-weights")
    (Path(bundle) / "demo.civitai.info").write_text(json.dumps({"images": [{"url": IMG}]}),
                                                    encoding="utf-8")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    written = []

    def fake_run(path, pending, cfg, state=None, cancel=None, deadline_s=None):
        written.extend(dest for _, _, dest in pending)
        return {"msg": "", "downloaded": len(pending)}

    with patch.object(webui, "_images_fill_run", side_effect=fake_run):
        r = a._start_images_autofill(model, "test")
        assert r.get("started") is True, r
        assert r["dir"] == bundle, r                      # 报告的就是权重所在目录
        for _ in range(100):
            if written:
                break
            time.sleep(0.05)
    assert written, written
    assert all(w.startswith(bundle + os.sep) for w in written), written
    assert [os.path.basename(w) for w in written] == ["demo_image_01.png"], written
    assert not os.path.isdir(os.path.join(bundle, "demo.images")), "写入侧不得再产出 <主干>.images/"
    assert [str(p) for p in Path(root).rglob("*.images")] == [], "整个分流目录树下都不该多出这一层"
    # 存量不搬家仍可用：历史 `.images/` 里的帧照样被这个窝的读取端认领
    legacy = Path(bundle) / "demo.images"
    legacy.mkdir()
    (legacy / "image_02.png").write_bytes(b"x" * 40)
    assert [os.path.basename(p) for p, _k, _i in example_media.collect(model)] == ["image_02.png"]


# ---------------------------------------------------------------- 可见性（roots / _target_allowed）

def test_models_roots_include_comfy_root_regardless_of_routing(tmp_path):
    """关闭自动分流时也要能选择/扫描 ComfyUI 类型目录（显式保存目标可能就落在那里）。"""
    root = comfy_root(tmp_path, "loras")
    off = make_app(tmp_path)                          # route_by_type 默认 False
    assert root in off._models_roots()
    assert off._target_allowed(os.path.join(root, "loras", "Demo")) is True
    on = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    assert root in on._models_roots()
    assert len(on._models_roots()) == len(set(on._models_roots()))          # 不重复并入
    assert on._root_of(os.path.join(root, "loras", "Demo", "m.safetensors")) == root
    gone = make_app(tmp_path, route_by_type=True, comfyui_models_root=str(tmp_path / "不存在"))
    assert str(tmp_path / "不存在") not in gone._models_roots()


def test_history_row_carries_route_fields(tmp_path):
    routed = tmp_path / "models" / "loras" / "Demo"
    routed.mkdir(parents=True)
    d = make_downloader()
    task = downloader.DownloadTask("https://civitai.invalid/f", str(routed), "demo.safetensors",
                                   info={"routed_dir": str(routed), "route_reason": "按类型落 loras"})
    task.dest_dir = str(routed)
    task.status = downloader.ST_DONE
    d._record_history(task)
    row = d.get_history()[0]
    assert row["route_reason"] == "按类型落 loras"
    assert row["routed_dir"] == str(routed)
    assert row["dest_dir"] == str(routed)              # 列表/历史落点字段齐全
    assert row["file_path"] == os.path.join(str(routed), "demo.safetensors")


# ---------------------------------------------------------------- 入口一致性（图片页批量 / parse_urls）

def _image_result(app, resources, url="https://civitai.red/images/1"):
    app.parse_image_models = Mock(return_value=json.dumps({"ok": True, "resources": resources}))
    return json.loads(app.download_image_models(url))


def test_batch_dedup_index_follows_routing(tmp_path):
    """防重复索引必须跟着分流走：分流后本体落在 <models_root>\\<类型>\\<名>\\ 里，
    只 walk download_dir 永远看不见它们 → 每点一次「批量下载全部模型」就重复下一遍。"""
    root = comfy_root(tmp_path, "loras")
    bundle = Path(root) / "loras" / "demo_lora"
    (bundle / "demo_lora.images").mkdir(parents=True)   # 图片缓存目录不算模型
    (bundle / "demo_lora.safetensors").write_bytes(b"x")
    (bundle / "demo_lora.images" / "shot.png").write_bytes(b"x")
    off = make_app(tmp_path, comfyui_models_root=root)   # route_by_type 默认 False
    assert "demo_lora.safetensors" not in off._batch_existing_model_names()
    on = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    assert "demo_lora.safetensors" in on._batch_existing_model_names()
    assert "shot.png" not in on._batch_existing_model_names()   # .images 里的图不当成模型


def test_batch_download_routes_then_skips_when_already_routed(tmp_path):
    """一次改两件事：① 这条链路要按类型分流 ② 分流后的文件要能被下一次认出来并跳过。
    只做①不做②就会「分流越正常、重复下载越多」。"""
    root = comfy_root(tmp_path, "loras")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    a.api.get_model = Mock(return_value={"id": 456, "name": "Demo LoRA", "type": "LORA",
                                         "modelVersions": [{"id": 123}]})
    a.api.get_model_version = Mock(return_value=version_for([LORA_FILE]))
    res = [{"modelId": 456, "versionId": 123, "name": "Demo LoRA", "type": "LORA"}]
    first = _image_result(a, res)
    assert first["added"] == 1 and first["skipped"] == 0
    task = a.dl.add_task.call_args_list[-1].args[0]
    expect = gnest(root, "loras", "Demo LoRA")
    assert task.info["routed_dir"] == expect
    assert first["detail"][0]["dest_dir"] == expect          # 弹窗能显示落点
    assert "loras" in first["detail"][0]["route_reason"]
    Path(expect).mkdir(parents=True, exist_ok=True)
    (Path(expect) / task.filename).write_bytes(b"x")
    second = _image_result(a, res)
    assert second["added"] == 0 and second["skipped"] == 1   # 已经分流到位的文件不再重复下载


def test_parse_urls_records_routed_dir(tmp_path):
    """前端「解析链接」走的是 parse_urls 而不是 _enqueue_one，两条入口都要接上分流。"""
    root = comfy_root(tmp_path, "loras")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    a.api.get_model = Mock(return_value={"id": 456, "name": "Demo LoRA", "type": "LORA",
                                         "modelVersions": [{"id": 123}]})
    a.api.get_model_version = Mock(return_value=version_for([LORA_FILE]))
    a.parse_urls(["https://civitai.red/models/456?modelVersionId=123"])
    for _ in range(300):
        if getattr(a, "_parse_state", {}).get("finished"):
            break
        time.sleep(0.01)
    task = a.dl.add_task.call_args_list[-1].args[0]
    assert task.info["routed_dir"] == gnest(root, "loras", "Demo LoRA")


# -------------------------------------------------- 预测口与落盘口必须同源

def test_plan_landing_matches_download_landing(tmp_path):
    """AI 预测口（plan/resolve）的落点必须和真实下载同一个函数算出来。

    2026-10-27 实战调演踩到的洞：下载已按「一个模型一个窝」落盘，plan 却自己调
    resolve_dest_dir 报旧平铺路径，于是同一文件 in_library=true 而 exists=false，
    AI 照这个答案会再下一次。
    """
    root = comfy_root(tmp_path, "checkpoints")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    model = {"id": 456, "name": "鲸鱼娘-DeepSeek Whalegirl", "type": "Checkpoint"}
    version = version_for([CKPT_FILE])
    a._sniff_safetensors_header = Mock(return_value=None)   # 干跑不许发 Range

    first = automation_api._plan_payload(a, {}, 456, 123, version, model, [CKPT_FILE])["files"][0]
    assert a._sniff_safetensors_header.call_count == 0, "没开 probe 就不许嗅文件头"
    expect, reason, _ = a._route_dest_dir(model, version, CKPT_FILE, "demo", create=False)
    assert expect == gnest(root, "checkpoints", model["name"]), reason
    assert first["routed_dir"] == expect, (first["routed_dir"], expect)
    assert first["folder"] == "checkpoints" and first["would_route"] is True
    assert first["placement"]["status"] == "routed", first["placement"]
    assert first["exists"] is False
    nest = Path(root) / "checkpoints" / model_routing.bundle_name_for(model["name"], "")
    assert not nest.exists(), "plan 是干跑，绝不能把模型窝建出来"

    # 把文件真放进「窝」里（连侧车一起，照一次完成的下载该有的样子），第二次 plan 必须认得出它已在那儿
    Path(expect).mkdir(parents=True)
    (Path(expect) / first["name"]).write_bytes(b"x")
    sidecar(expect, os.path.splitext(first["name"])[0], {"modelId": 456, "versionId": 123})
    sniffs = a._sniff_safetensors_header.call_count
    again = automation_api._plan_payload(a, {}, 456, 123, version, model, [CKPT_FILE])["files"][0]
    assert again["exists"] is True, again
    assert again["existing_path"] == os.path.join(expect, first["name"]), again
    assert a._sniff_safetensors_header.call_count == sniffs, "plan 两次都没嗅过文件头"


def test_plan_with_probe_sniffs_once_not_twice(tmp_path):
    """probe=true 时只嗅一次：plan 已把判定算好，落点函数不许再发一遍两次 Range。"""
    root = comfy_root(tmp_path, "checkpoints")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    model = {"id": 456, "name": "Demo Model", "type": "Checkpoint"}
    a._needs_header_probe = Mock(return_value=True)
    a._sniff_safetensors_header = Mock(return_value={"double_blocks.0.img_attn.qkv.weight": {}})
    automation_api._plan_payload(a, {"probe": True}, 456, 123,
                                 version_for([CKPT_FILE]), model, [CKPT_FILE])
    assert a._sniff_safetensors_header.call_count == 1


def test_preflight_landing_matches_download_landing(tmp_path):
    """下载前预算口（cft_download_preflight）报的落点也要是窝形状，不许另算。"""
    root = comfy_root(tmp_path, "loras")
    a = make_app(tmp_path, route_by_type=True, comfyui_models_root=root)
    model = {"id": 456, "name": "Demo LoRA", "type": "LORA"}
    version = version_for([LORA_FILE])
    dest, _reason, _src, _status, _hint = a._preflight_dest(model, version, LORA_FILE,
                                                             "demo_lora", "")
    expect, _r, _s = a._route_dest_dir(model, version, LORA_FILE, "demo_lora", create=False)
    assert dest == expect == gnest(root, "loras", model["name"])
    assert not os.path.isdir(dest), "预检只算不建"


def test_enqueue_blocks_low_disk_space(tmp_path):
    a = make_app(tmp_path)
    with patch.object(webui.shutil, "disk_usage", return_value=Mock(free=1024)):
        item, task = enqueue(a)
    assert not item["ok"] and "磁盘空间不足" in item["msg"]
    assert task is None
    assert a.dl.add_task.call_count == 0


def test_enqueue_blocks_too_long_path(tmp_path):
    """总路径预算按**摊平后的帧名**算：`<主干>_image_01.jpg` 躺在窝里，比权重名长，是这批路径里最长的一条。

    夹具不再手调魔数：目录长度由新形状的帧名反推，卡在「权重本身正好压线合法（259）、加上帧名溢出一格」
    这一档——拦下来的理由只能是示例帧，把形状改回去（或将来再改名字）都会让这条用例自己报错。"""
    limit = 259                                          # _download_placement_check 里的 MAX_PATH 预算
    stem = os.path.splitext(CKPT_FILE["name"])[0]
    weight = CKPT_FILE["name"]
    frame = example_media.frame_name(stem, example_media.IMAGE, 1, ".jpg")   # 摊平后的最长路径名
    assert len(frame) > len(weight), (frame, weight)      # 帧名确实是这条预算里最重的一项
    target_dir_len = limit - len(frame)                   # join 再加一个分隔符 → 帧路径正好 limit+1
    long_dir = tmp_path
    while len(str(long_dir)) + 21 <= target_dir_len - 2:  # 每段 20 字符 + 一个分隔符，留一段收尾
        long_dir = long_dir / ("d" * 20)
        long_dir.mkdir()
    need = target_dir_len - len(str(long_dir)) - 1
    assert need >= 1, (need, str(long_dir))               # 临时根目录本身就有 240+ 字符的话夹具做不出来
    long_dir = long_dir / ("d" * need)
    long_dir.mkdir()
    assert len(str(long_dir)) == target_dir_len, (len(str(long_dir)), target_dir_len)
    a = make_app(tmp_path, download_dir=str(long_dir))
    # 预算口的两个参照点：权重压线合法、帧名溢出一格（都按同一套 utf-16 单位算）
    assert a._path_utf16_len(os.path.join(str(long_dir), weight)) == limit
    assert a._path_utf16_len(os.path.join(str(long_dir), frame)) == limit + 1
    item, task = enqueue(a)
    assert not item["ok"] and "路径过长" in item["msg"]
    assert str(limit + 1) in item["msg"], item["msg"]      # 报的就是那条最长的帧路径
    assert task is None


def test_enqueue_warns_when_destination_is_outside_model_roots(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    a = make_app(tmp_path, download_dir=str(other))
    item, task = enqueue(a)
    assert item["ok"] and task is not None
    assert any("不在模型管理" in w for w in item["warnings"])


def test_parse_urls_blocks_low_disk_space_without_task(tmp_path):
    a = make_app(tmp_path)
    with patch.object(webui.shutil, "disk_usage", return_value=Mock(free=1024)):
        started = a.parse_urls(["https://civitai.red/models/456?modelVersionId=123"])
        for _ in range(100):
            state = a.get_parse_state()
            if state.get("finished"):
                break
            time.sleep(0.02)
    assert started.get("started") is True
    assert state["items"] and state["items"][0]["ok"] is False
    assert "磁盘空间不足" in state["items"][0]["msg"]
    assert a.dl.add_task.call_count == 0


def test_batch_space_check_uses_total_size(tmp_path):
    a = make_app(tmp_path)
    files = [{"size": 80 * 1024 * 1024}, {"size": 80 * 1024 * 1024}]
    with patch.object(webui.shutil, "disk_usage", return_value=Mock(free=100 * 1024 * 1024)):
        blockers, warnings = a._download_batch_space_check(files, str(tmp_path))
    assert blockers and "总大小" in blockers[0]
    assert warnings == []


def test_longest_path_includes_sidecars(tmp_path):
    a = make_app(tmp_path)
    weight = os.path.join(str(tmp_path), "demo.safetensors")
    longest = a._download_longest_path(str(tmp_path), "demo.safetensors")
    assert a._path_utf16_len(longest) > a._path_utf16_len(weight)
    assert (longest.endswith(".civitai.info") or ".images" in longest
            or longest.endswith(".preview.png"))


# ---------------------------------------------------------------- 全入口查重

def _task(status="downloading", version_id="123", filename="demo.safetensors", sha="", dest=""):
    t = downloader.DownloadTask("https://cdn.example/x", dest, filename,
                                expected_sha256=sha,
                                info={"version_id": version_id, "fileId": "1"})
    t.status = status
    return t


def test_duplicate_target_file_skips_without_task(tmp_path):
    a = make_app(tmp_path)
    a.dl.get_history.return_value = []
    (tmp_path / "downloads").mkdir()
    (tmp_path / "downloads" / "demo.safetensors").write_bytes(b"old")
    item, task = enqueue(a)
    assert item["skipped"] is True and task is None
    assert "未覆盖" in item["msg"]
    a.dl.add_task.assert_not_called()


def test_duplicate_same_version_in_queue_skips(tmp_path):
    a = make_app(tmp_path)
    a.dl.get_history.return_value = []
    a.dl.tasks = [_task()]
    item, task = enqueue(a)
    assert item["skipped"] is True and task is None
    assert "队列" in item["msg"]
    a.dl.add_task.assert_not_called()


def test_duplicate_history_done_with_existing_file_skips(tmp_path):
    a = make_app(tmp_path)
    done = tmp_path / "elsewhere" / "demo.safetensors"
    done.parent.mkdir()
    done.write_bytes(b"done")
    a.dl.tasks = []
    a.dl.get_history.return_value = [{
        "id": "old", "status": "done", "filename": "demo.safetensors",
        "dest_dir": str(done.parent), "file_path": str(done),
        "version_id": "123", "actual_sha256": "", "expected_sha256": "",
    }]
    item, task = enqueue(a)
    assert item["skipped"] is True and task is None
    assert "下载历史" in item["msg"]


def test_duplicate_library_version_hit_skips(tmp_path):
    a = make_app(tmp_path)
    a.dl.get_history.return_value = []
    lib_file = tmp_path / "elsewhere" / "demo.safetensors"
    lib_file.parent.mkdir()
    lib_file.write_bytes(b"lib")
    a.model_rows = [{"path": str(lib_file), "verId": "123"}]
    item, task = enqueue(a)
    assert item["skipped"] is True and task is None
    assert "本地已有" in item["msg"]


def test_duplicate_hash_index_hit_skips(tmp_path):
    a = make_app(tmp_path)
    a.dl.get_history.return_value = []
    lib_file = tmp_path / "downloads" / "renamed.safetensors"
    lib_file.parent.mkdir()
    lib_file.write_bytes(b"hashed")
    index_path = tmp_path / "model_hash_index.json"
    index_path.write_text(json.dumps({
        "version": 1, "updated_at": 1, "roots": [],
        "entries": {str(lib_file): {
            "path": str(lib_file), "size": 6, "mtime": 1,
            "sha256": "1" * 64, "at": 1}},
    }), encoding="utf-8")
    a._hash_index_path = lambda: str(index_path)
    item, task = enqueue(a)
    assert item["skipped"] is True and task is None
    assert "本地已有" in item["msg"]


def test_same_filename_different_version_not_skipped(tmp_path):
    a = make_app(tmp_path)
    a.dl.get_history.return_value = []
    a.dl.tasks = [_task(version_id="999", sha="")]
    item, task = enqueue(a)
    assert item.get("skipped") is not True and item["ok"] is True
    assert task is not None
    assert str(task.info["version_id"]) == "123"


# -------------------------------------------------- 点名文件（fileId）的判据与失败留痕

OTHER_WEIGHT_FILE = {"id": 3274897, "name": "wushu_h3_v8_final_fp16.safetensors", "type": "Other",
                     "sizeKB": 291269, "primary": True,
                     "downloadUrl": "https://civitai.com/api/download/models/123?fileId=3274897",
                     "hashes": {"SHA256": "7" * 64}}
CONFIG_JSON_FILE = {"id": 3274896, "name": "Minimaxh3_workflow.json", "type": "Config", "sizeKB": 203,
                    "downloadUrl": "https://civitai.com/api/download/models/123?fileId=3274896",
                    "hashes": {"SHA256": "6" * 64}}


def mislabeled_version():
    """模型 2986532 / v8.0 的真实形状：284MB 权重被作者标成 type=Other，同版本还挂一个 Config。"""
    return {"id": 123, "name": "v8.0", "baseModel": "MiniMax H3", "modelId": 456,
            "files": copy_files([OTHER_WEIGHT_FILE, CONFIG_JSON_FILE])}


def test_named_weight_mislabelled_as_other_enters_queue(tmp_path):
    """URL 点名 fileId 的真权重必须能入队：按类型过滤时这只模型整批 117 里唯一下不动。"""
    a = make_app(tmp_path)
    a.api.get_model_version = Mock(return_value=mislabeled_version())
    item = a._enqueue_one("https://civitai.red/models/456?modelVersionId=123&fileId=3274897")
    assert item["ok"] is True, item
    assert item.get("task_id"), item
    task = a.dl.add_task.call_args.args[0]
    assert "wushu_h3_v8_final_fp16" in task.filename


def test_named_config_attachment_is_refused(tmp_path):
    """点名附件仍一律拒绝：放行只看真权重扩展名，不放宽「把 json 当模型下」。"""
    a = make_app(tmp_path)
    a.api.get_model_version = Mock(return_value=mislabeled_version())
    item = a._enqueue_one("https://civitai.red/models/456?modelVersionId=123&fileId=3274896")
    assert item["ok"] is False, item
    assert "不是权重文件" in item["msg"], item
    a.dl.add_task.assert_not_called()


def _wait_parse_state(a, timeout_s=2.0):
    deadline = time.time() + timeout_s
    while time.time() < deadline and not a._parse_state.get("finished"):
        time.sleep(0.02)
    return a._parse_state


def test_async_submit_failure_reaches_error_log(tmp_path):
    """dl_submit_url 先回 started:true，后台 ok:false 若不留痕就永远没人知道（2986532 的现场）。"""
    a = make_app(tmp_path)
    a._enqueue_one = Mock(return_value={"url": "u", "ok": False,
                                        "msg": "该版本没有可下载的模型权重文件，未自动下载附件"})
    assert a.dl_enqueue_url("https://civitai.red/models/456?fileId=3274897") == {"started": True}
    state = _wait_parse_state(a)
    assert state["finished"] is True and state["items"][0]["ok"] is False
    where, detail = a.log_error.call_args.args
    assert where == "download_submit", where
    assert "没有可下载的模型权重文件" in detail and "fileId=3274897" in detail


def test_cancelled_file_choice_is_not_logged_as_error(tmp_path):
    """用户主动取消文件选择不是故障，不该污染 error.log。"""
    a = make_app(tmp_path)
    a._enqueue_one = Mock(return_value={"url": "u", "ok": False, "cancelled": True, "msg": "已取消文件下载"})
    a.dl_enqueue_url("https://civitai.red/models/456")
    assert _wait_parse_state(a)["finished"] is True
    a.log_error.assert_not_called()
