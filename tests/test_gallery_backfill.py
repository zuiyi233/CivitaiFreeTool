# -*- coding: utf-8 -*-
"""社区 Gallery 补抓（webui.Api.gallery_backfill_*）与试跑结果入库（lib_import_testrun）回归网。

零真实网络：_gallery_archive_run 用假实现写合成侧车；落点全部在 tmp_path 下，
不碰用户配置、不写仓库 error.log / download_tasks.json。
"""
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import media_library
import webui


def make_api(cfg=None):
    a = webui.Api.__new__(webui.Api)
    a.cfg = dict({"api_key": "synthetic-test-key", "media_roots": [], "media_exclude_dirs": [],
                  "models_dirs": [], "comfyui_root": "", "comfyui_models_root": "",
                  "media_page_size": 200}, **(cfg or {}))
    a.media_lib = None
    a._lib_last_scan_at = 0.0
    return a


def wait_backfill(a, timeout=5.0):
    deadline = time.time() + timeout
    while True:
        st = json.loads(a.gallery_backfill_state())
        if not st["running"]:
            return st
        assert time.time() < deadline, "补抓线程未退出"
        time.sleep(0.01)


# ---------------------------------------------------------------- 模型 ID 解析

def test_gallery_model_ids_from_row_and_sidecars(tmp_path):
    p = tmp_path / "a.safetensors"
    p.write_bytes(b"x")
    assert webui.Api._gallery_model_ids(str(p), {"modelId": 123, "verId": 456}) == ("123", "456")
    assert webui.Api._gallery_model_ids(str(p), {"modelId": "bad"}) == ("", "")
    assert webui.Api._gallery_model_ids(str(p)) == ("", "")

    (tmp_path / "a.civitai.info").write_text(
        json.dumps({"modelId": 111, "versionId": 222}), encoding="utf-8")
    assert webui.Api._gallery_model_ids(str(p)) == ("111", "222")
    (tmp_path / "a.civitai.info").unlink()

    (tmp_path / "a.json").write_text(
        json.dumps({"model": {"id": 333}, "version": {"id": 444}}), encoding="utf-8")
    assert webui.Api._gallery_model_ids(str(p)) == ("333", "444")
    (tmp_path / "a.json").unlink()

    (tmp_path / "a.info.json").write_text(json.dumps({"id": 555}), encoding="utf-8")
    assert webui.Api._gallery_model_ids(str(p)) == ("555", "")


def test_gallery_model_ids_skips_broken_sidecar(tmp_path):
    p = tmp_path / "b.safetensors"
    p.write_bytes(b"x")
    (tmp_path / "b.civitai.info").write_text("{not json", encoding="utf-8")
    (tmp_path / "b.json").write_text(json.dumps({"modelId": 777, "versionId": 888}), encoding="utf-8")
    assert webui.Api._gallery_model_ids(str(p)) == ("777", "888")


def test_gallery_sidecar_count_ignores_manifest(tmp_path):
    base = tmp_path / "m"
    (tmp_path / "m.safetensors").write_bytes(b"x")
    (tmp_path / "m_gallery.json").write_text("{}", encoding="utf-8")
    assert webui.Api._gallery_sidecar_count(str(base)) == 0
    (tmp_path / "m_gallery_1.jpg").write_bytes(b"1")
    (tmp_path / "m_gallery_2.mp4").write_bytes(b"2")
    assert webui.Api._gallery_sidecar_count(str(base)) == 2


# ---------------------------------------------------------------- 扫描

def test_gallery_backfill_scan_lists_missing(tmp_path):
    a = make_api()
    m1 = tmp_path / "m1.safetensors"
    m1.write_bytes(b"x")
    (tmp_path / "m1.civitai.info").write_text(
        json.dumps({"modelId": 10, "versionId": 11}), encoding="utf-8")
    m2 = tmp_path / "m2.safetensors"
    m2.write_bytes(b"x")
    (tmp_path / "m2_gallery.json").write_text("{}", encoding="utf-8")
    (tmp_path / "m2_gallery_1.jpg").write_bytes(b"1")
    m3 = tmp_path / "m3.safetensors"
    m3.write_bytes(b"x")
    rows = [{"path": str(m1), "name": "m1"}, {"path": str(m2), "name": "m2"},
            {"path": str(m3), "name": "m3"},
            {"path": str(tmp_path / "gone.safetensors"), "name": "gone"}]
    with patch.object(webui.Api, "_scan_rows_payload", return_value=rows):
        out = json.loads(a.gallery_backfill_scan())
    assert out["ok"] and out["total"] == 4
    assert out["missing"] == 2 and out["with_ids"] == 1
    assert [x["name"] for x in out["items"]] == ["m1", "m3"]
    assert out["items"][0]["has_ids"] and out["items"][0]["model_id"] == "10"
    assert out["items"][0]["version_id"] == "11"
    assert not out["items"][1]["has_ids"]


def test_gallery_backfill_retry_failed_items(tmp_path):
    a = make_api()
    m_partial = tmp_path / "partial.safetensors"
    m_partial.write_bytes(b"x")
    (tmp_path / "partial.civitai.info").write_text(
        json.dumps({"modelId": 20, "versionId": 21}), encoding="utf-8")
    (tmp_path / "partial_gallery.json").write_text(json.dumps({
        "model_id": "20", "version_id": "21",
        "items": [{"index": 1, "status": "downloaded"}, {"index": 2, "status": "failed"}],
    }), encoding="utf-8")
    (tmp_path / "partial_gallery_001.jpg").write_bytes(b"img")
    m_done = tmp_path / "done.safetensors"
    m_done.write_bytes(b"x")
    (tmp_path / "done.civitai.info").write_text(
        json.dumps({"modelId": 30, "versionId": 31}), encoding="utf-8")
    (tmp_path / "done_gallery.json").write_text(json.dumps({
        "model_id": "30", "version_id": "31",
        "items": [{"index": 1, "status": "downloaded"}],
    }), encoding="utf-8")
    (tmp_path / "done_gallery_001.jpg").write_bytes(b"img")
    rows = [{"path": str(m_partial), "name": "partial"},
            {"path": str(m_done), "name": "done"}]

    with patch.object(webui.Api, "_scan_rows_payload", return_value=rows):
        default = json.loads(a.gallery_backfill_scan())
        assert default["missing"] == 0 and default["retryable"] == 1
        out = json.loads(a.gallery_backfill_scan(True))
    assert out["missing"] == 1 and out["retryable"] == 1
    assert [x["name"] for x in out["items"]] == ["partial"]
    assert out["items"][0]["failed_items"] == 1 and out["items"][0]["retryable"] is True

    calls = []

    def fake_archive(task, base, mid, vid, progress=None, cancel=None):
        calls.append((base, mid, vid))
        Path(base + "_gallery.json").write_text(json.dumps({
            "items": [{"index": 1, "status": "exists"}, {"index": 2, "status": "downloaded"}],
        }), encoding="utf-8")
        return {"total": 2, "downloaded": 1, "downscaled": 0, "exists": 1,
                "skipped": 0, "failed": 0, "msg": "ok"}

    with patch.object(webui.Api, "_scan_rows_payload", return_value=rows), \
         patch.object(webui.Api, "_gallery_archive_run", side_effect=fake_archive):
        skipped = json.loads(a.gallery_backfill_start())
        assert not skipped["ok"]
        started = json.loads(a.gallery_backfill_start(retry_failed=True))
        assert started["ok"] and started["total"] == 1
        st = wait_backfill(a)
    assert calls == [(str(tmp_path / "partial"), "20", "21")]
    assert st["succeeded"] == 1 and st["failed"] == 0


# ---------------------------------------------------------------- 启动 / 状态 / 取消

def test_gallery_backfill_start_requires_api_key(tmp_path):
    a = make_api({"api_key": ""})
    out = json.loads(a.gallery_backfill_start())
    assert not out["ok"] and "API Key" in out["msg"]


def test_gallery_backfill_start_runs_and_writes_manifest(tmp_path):
    a = make_api()
    m1 = tmp_path / "m1.safetensors"
    m1.write_bytes(b"x")
    (tmp_path / "m1.civitai.info").write_text(
        json.dumps({"modelId": 10, "versionId": 11}), encoding="utf-8")
    m2 = tmp_path / "m2.safetensors"
    m2.write_bytes(b"x")
    rows = [{"path": str(m1), "name": "m1"}, {"path": str(m2), "name": "m2"}]
    calls = []

    def fake_archive(task, base, mid, vid, progress=None, cancel=None):
        calls.append((base, mid, vid))
        Path(base + "_gallery.json").write_text(json.dumps({"total": 1}), encoding="utf-8")
        Path(base + "_gallery_1.jpg").write_bytes(b"img")
        return {"total": 1, "downloaded": 1, "downscaled": 0, "exists": 0,
                "skipped": 0, "failed": 0, "msg": "ok"}

    with patch.object(webui.Api, "_scan_rows_payload", return_value=rows), \
         patch.object(webui.Api, "_gallery_archive_run", side_effect=fake_archive), \
         patch.object(webui.time, "sleep", lambda s: None):
        started = json.loads(a.gallery_backfill_start())
        assert started["ok"] and started["started"]
        assert started["total"] == 1 and started["skipped_no_id"] == 1
        st = wait_backfill(a)
    assert st["ok"] is True
    assert st["succeeded"] == 1 and st["failed"] == 0 and st["done"] == 1
    assert st["detail"] == ""
    assert len(st["results"]) == 1 and st["results"][0]["ok"]
    assert calls == [(str(tmp_path / "m1"), "10", "11")]
    assert (tmp_path / "m1_gallery.json").is_file()
    assert "补抓完成" in st["msg"]


def test_gallery_backfill_start_counts_failures(tmp_path):
    a = make_api()
    m1 = tmp_path / "m1.safetensors"
    m1.write_bytes(b"x")
    (tmp_path / "m1.civitai.info").write_text(json.dumps({"modelId": 10}), encoding="utf-8")
    rows = [{"path": str(m1), "name": "m1"}]

    def fake_archive(task, base, mid, vid, progress=None, cancel=None):
        return {"total": 0, "downloaded": 0, "downscaled": 0, "exists": 0,
                "skipped": 0, "failed": 0, "msg": "empty"}

    with patch.object(webui.Api, "_scan_rows_payload", return_value=rows), \
         patch.object(webui.Api, "_gallery_archive_run", side_effect=fake_archive):
        started = json.loads(a.gallery_backfill_start())
        assert started["ok"] and started["total"] == 1
        st = wait_backfill(a)
    assert st["succeeded"] == 0 and st["failed"] == 1
    assert st["results"][0]["ok"] is False


def test_gallery_backfill_start_rejects_when_nothing_to_do(tmp_path):
    a = make_api()
    m1 = tmp_path / "m1.safetensors"
    m1.write_bytes(b"x")
    rows = [{"path": str(m1), "name": "m1"}]
    with patch.object(webui.Api, "_scan_rows_payload", return_value=rows):
        out = json.loads(a.gallery_backfill_start())
    assert not out["ok"] and out["skipped_no_id"] == 1


def test_gallery_backfill_start_rejects_concurrent_run(tmp_path):
    a = make_api()
    m1 = tmp_path / "m1.safetensors"
    m1.write_bytes(b"x")
    (tmp_path / "m1.civitai.info").write_text(json.dumps({"modelId": 10}), encoding="utf-8")
    rows = [{"path": str(m1), "name": "m1"}]
    import threading
    gate = threading.Event()
    entered = threading.Event()

    def fake_archive(task, base, mid, vid, progress=None, cancel=None):
        entered.set()
        gate.wait(5)
        return {"total": 0, "downloaded": 0, "downscaled": 0, "exists": 0,
                "skipped": 0, "failed": 0, "msg": ""}

    with patch.object(webui.Api, "_scan_rows_payload", return_value=rows), \
         patch.object(webui.Api, "_gallery_archive_run", side_effect=fake_archive):
        first = json.loads(a.gallery_backfill_start())
        assert first["ok"]
        assert entered.wait(5)
        second = json.loads(a.gallery_backfill_start())
        assert not second["ok"] and "已在进行" in second["msg"]
        gate.set()
        st = wait_backfill(a)
    assert st["failed"] == 1


def test_gallery_backfill_cancel_stops_between_targets(tmp_path):
    a = make_api()
    m1 = tmp_path / "m1.safetensors"
    m1.write_bytes(b"x")
    m2 = tmp_path / "m2.safetensors"
    m2.write_bytes(b"x")
    for name in ("m1", "m2"):
        (tmp_path / (name + ".civitai.info")).write_text(
            json.dumps({"modelId": 10}), encoding="utf-8")
    rows = [{"path": str(m1), "name": "m1"}, {"path": str(m2), "name": "m2"}]
    import threading
    entered = threading.Event()
    gate = threading.Event()
    calls = []

    def fake_archive(task, base, mid, vid, progress=None, cancel=None):
        calls.append(base)
        entered.set()
        gate.wait(5)
        Path(base + "_gallery.json").write_text("{}", encoding="utf-8")
        Path(base + "_gallery_1.jpg").write_bytes(b"1")
        return {"total": 1, "downloaded": 1, "downscaled": 0, "exists": 0,
                "skipped": 0, "failed": 0, "msg": ""}

    with patch.object(webui.Api, "_scan_rows_payload", return_value=rows), \
         patch.object(webui.Api, "_gallery_archive_run", side_effect=fake_archive), \
         patch.object(webui.time, "sleep", lambda s: None):
        started = json.loads(a.gallery_backfill_start())
        assert started["ok"] and started["total"] == 2
        assert entered.wait(5)
        cancel = json.loads(a.gallery_backfill_cancel())
        assert cancel["ok"]
        gate.set()
        st = wait_backfill(a)
    assert st["succeeded"] == 1 and st["done"] == 1
    assert "已取消" in st["msg"]
    assert calls == [str(tmp_path / "m1")]


# ---------------------------------------------------------------- 试跑结果入库

def make_testrun_db(db_path, run_id, rows):
    conn = sqlite3.connect(str(db_path))
    conn.executescript("""
CREATE TABLE runs (id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at REAL NOT NULL,
  updated_at REAL NOT NULL, status TEXT NOT NULL, template_id TEXT NOT NULL,
  template_version INTEGER NOT NULL DEFAULT 1, params_json TEXT NOT NULL,
  created_by TEXT NOT NULL DEFAULT '');
CREATE TABLE jobs (id TEXT PRIMARY KEY, run_id TEXT NOT NULL, idx INTEGER NOT NULL,
  lora_name TEXT NOT NULL DEFAULT '', lora_key TEXT NOT NULL, prompt_key TEXT NOT NULL,
  prompt_idx INTEGER NOT NULL, seed INTEGER NOT NULL, strength REAL NOT NULL,
  strength_clip REAL, prompt TEXT NOT NULL DEFAULT '', negative TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending', node_id TEXT NOT NULL DEFAULT '',
  lease_until REAL NOT NULL DEFAULT 0, attempt INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL DEFAULT 2, prompt_id TEXT NOT NULL DEFAULT '',
  filename TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
  duration_ms INTEGER NOT NULL DEFAULT 0, started_at REAL NOT NULL DEFAULT 0,
  finished_at REAL NOT NULL DEFAULT 0, image_sha256 TEXT NOT NULL DEFAULT '',
  width INTEGER NOT NULL DEFAULT 0, height INTEGER NOT NULL DEFAULT 0,
  worker_name TEXT NOT NULL DEFAULT '');
CREATE TABLE marks (run_id TEXT NOT NULL, lora_key TEXT NOT NULL, mark TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '', updated_at REAL NOT NULL DEFAULT 0,
  node_id TEXT NOT NULL DEFAULT '', PRIMARY KEY (run_id, lora_key));
""")
    conn.execute(
        "INSERT INTO runs(id,name,created_at,updated_at,status,template_id,params_json) "
        "VALUES(?,?,?,?,?,?,?)", (run_id, "r1", 1.0, 1.0, "done", "moss", "{}"))
    for i, (lora_key, prompt_key, filename, mark) in enumerate(rows):
        conn.execute(
            "INSERT INTO jobs(id,run_id,idx,lora_name,lora_key,prompt_key,prompt_idx,seed,"
            "strength,status,filename) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            ("j%d" % i, run_id, i, "a.safetensors", lora_key, prompt_key, 0, 1, 1.0,
             "done", filename))
        if mark:
            conn.execute("INSERT INTO marks(run_id,lora_key,mark) VALUES(?,?,?)",
                         (run_id, lora_key, mark))
    conn.commit()
    conn.close()


def make_png(path, color="red"):
    from PIL import Image
    Image.new("RGB", (8, 8), color).save(path)


def test_testrun_output_dir_and_db_path(tmp_path):
    comfy = tmp_path / "ComfyUI"
    out = comfy / "output"
    (out / "cft_test").mkdir(parents=True)
    a = make_api({"comfyui_models_root": str(comfy / "models")})
    assert a._testrun_output_dir() == str(out)
    assert webui.Api._testrun_db_path(str(out)) == ""
    db_dir = comfy / "user" / "cft-lora-picker"
    db_dir.mkdir(parents=True)
    (db_dir / "test_runs.db").write_bytes(b"")
    assert webui.Api._testrun_db_path(str(out)) == str(db_dir / "test_runs.db")
    b = make_api({"comfyui_root": str(comfy)})
    assert b._testrun_output_dir() == str(out)
    c = make_api()
    assert c._testrun_output_dir() == ""


def test_testrun_job_rows_reads_done_jobs_and_marks(tmp_path):
    db = tmp_path / "test_runs.db"
    make_testrun_db(db, "run1", [
        ("a.safetensors", "real", "a_real.png", "keep"),
        ("b.safetensors", "cartoon", "a_cartoon.png", "drop"),
    ])
    rows = webui.Api._testrun_job_rows(str(db))
    assert set(rows) == {("run1", "a_real.png"), ("run1", "a_cartoon.png")}
    assert rows[("run1", "a_real.png")]["mark"] == "keep"
    assert rows[("run1", "a_cartoon.png")]["prompt_key"] == "cartoon"
    assert webui.Api._testrun_job_rows("") == {}
    assert webui.Api._testrun_job_rows(str(tmp_path / "missing.db")) == {}


def test_lib_import_testrun_adds_root_scans_and_tags(tmp_path):
    comfy = tmp_path / "ComfyUI"
    out = comfy / "output"
    run_id = "20261229-000000-abcd12"
    run_dir = out / "cft_test" / run_id
    run_dir.mkdir(parents=True)
    make_png(run_dir / "a_real.png", "red")
    make_png(run_dir / "a_cartoon.png", "blue")
    make_png(run_dir / "other.png", "green")
    db_dir = comfy / "user" / "cft-lora-picker"
    db_dir.mkdir(parents=True)
    make_testrun_db(db_dir / "test_runs.db", run_id, [
        ("a.safetensors", "real", "a_real.png", "keep"),
        ("b.safetensors", "cartoon", "a_cartoon.png", "drop"),
    ])
    a = make_api({"comfyui_models_root": str(comfy / "models")})
    cfg_path = tmp_path / "user_config.json"

    def fake_extract(path, ext=None):
        if os.path.basename(path) == "a_real.png":
            return {"has_meta": True, "loras": ["a.safetensors"], "prompt": "p"}
        return {}

    with patch.object(config, "APP_DIR", str(tmp_path)), \
         patch.object(config, "CONFIG_PATH", str(cfg_path)), \
         patch.object(media_library, "_extract", side_effect=fake_extract):
        res = json.loads(a.lib_import_testrun(run_id))
        lib = a._media_lib()
        tag_names = {t["name"] for t in lib.list_tags()}
        real = lib.get_item_by_path(str(run_dir / "a_real.png"))
        cartoon = lib.get_item_by_path(str(run_dir / "a_cartoon.png"))
        other = lib.get_item_by_path(str(run_dir / "other.png"))
    assert res["ok"], res
    assert res["imported"] == 3
    assert res["with_meta"] == 1 and res["with_loras"] == 1
    assert res["tagged"] == 3
    assert res["added_root"] == str(out / "cft_test")
    assert res["scan"]["added"] == 3
    saved = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert saved["media_roots"] == [str(out / "cft_test")]
    assert {"试跑", "试跑·真实版", "试跑·卡通版", "试跑·保留", "试跑·淘汰"} <= tag_names
    assert {t["name"] for t in real["tags"]} == {"试跑", "试跑·真实版", "试跑·保留"}
    assert {t["name"] for t in cartoon["tags"]} == {"试跑", "试跑·卡通版", "试跑·淘汰"}
    assert {t["name"] for t in other["tags"]} == {"试跑"}


def test_lib_import_testrun_reuses_existing_output_root(tmp_path):
    comfy = tmp_path / "ComfyUI"
    out = comfy / "output"
    run_dir = out / "cft_test" / "run2"
    run_dir.mkdir(parents=True)
    make_png(run_dir / "x.png")
    a = make_api({"comfyui_root": str(comfy), "media_roots": [str(out)]})
    cfg_path = tmp_path / "user_config.json"
    with patch.object(config, "APP_DIR", str(tmp_path)), \
         patch.object(config, "CONFIG_PATH", str(cfg_path)), \
         patch.object(media_library, "_extract", return_value={}):
        res = json.loads(a.lib_import_testrun(""))
    assert res["ok"], res
    assert res["added_root"] == ""
    assert res["imported"] == 1 and res["tagged"] == 1
    assert not cfg_path.exists()
    assert a.cfg["media_roots"] == [str(out)]


def test_lib_import_testrun_errors(tmp_path):
    a = make_api()
    assert not json.loads(a.lib_import_testrun(""))["ok"]
    comfy = tmp_path / "ComfyUI"
    (comfy / "output").mkdir(parents=True)
    b = make_api({"comfyui_root": str(comfy)})
    res = json.loads(b.lib_import_testrun(""))
    assert not res["ok"] and "还没有试跑结果" in res["msg"]
    (comfy / "output" / "cft_test").mkdir()
    res = json.loads(b.lib_import_testrun("nope"))
    assert not res["ok"] and "不存在" in res["msg"]


# ---------------------------------------------------------------- 并发下载与跨模型去重

def test_gallery_download_workers_clamp():
    assert webui._gallery_download_workers({}) == 24
    assert webui._gallery_download_workers({"gallery_download_workers": 999}) == 64
    assert webui._gallery_download_workers({"gallery_download_workers": 0}) == 24
    assert webui._gallery_download_workers({"gallery_download_workers": "bad"}) == 24
    assert webui._gallery_download_workers({"gallery_download_workers": 3}) == 3
    assert webui._gallery_download_connections({}) == 64
    assert webui._gallery_download_connections({"gallery_download_connections": 999}) == 128
    assert webui._gallery_download_connections({"gallery_download_connections": 1}) == 4
    assert webui._gallery_download_connections({"gallery_download_connections": "bad"}) == 64
    assert webui._gallery_download_connections({"gallery_download_connections": 32}) == 32
    assert webui._gallery_meta_workers({}) == 4
    assert webui._gallery_meta_workers({"gallery_meta_workers": 99}) == 8
    assert webui._gallery_meta_workers({"gallery_meta_workers": 0}) == 4
    assert webui._gallery_meta_workers({"gallery_meta_workers": "bad"}) == 4
    assert webui._gallery_meta_workers({"gallery_meta_workers": 1}) == 1


def test_gallery_index_helpers(tmp_path):
    import gallery_archive
    idx = gallery_archive.new_index()
    url = ("https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/"
           "4d78c103-3517-46d4-a071-bbcd76849122/original=true/a.png")
    item = {"id": 123, "type": "image", "url": url}
    assert gallery_archive.media_uuid(url) == "4d78c103-3517-46d4-a071-bbcd76849122"
    assert gallery_archive.item_keys(item) == ["id:123", "uuid:4d78c103-3517-46d4-a071-bbcd76849122"]
    assert gallery_archive.index_lookup(idx, item) is None
    fp = tmp_path / "x.png"
    fp.write_bytes(b"abc")
    gallery_archive.index_record(idx, item, str(fp), 3)
    hit = gallery_archive.index_lookup(idx, {"id": 123})
    assert hit and hit["path"] == str(fp)
    hit2 = gallery_archive.index_lookup(idx, {"id": 999, "url": url})
    assert hit2 and hit2["path"] == str(fp)
    fp.unlink()
    assert gallery_archive.index_lookup(idx, item) is None
    idx_path = tmp_path / "gallery_archive_index.json"
    assert gallery_archive.save_index(str(idx_path), idx)
    loaded = gallery_archive.load_index(str(idx_path))
    assert "id:123" in loaded["items"]
    assert gallery_archive.load_index(str(tmp_path / "missing.json"))["items"] == {}


def test_seed_index_from_manifest(tmp_path):
    import gallery_archive
    mdir = tmp_path / "m"
    mdir.mkdir()
    (mdir / "m_gallery_001.jpg").write_bytes(b"img")
    manifest = {"items": [
        {"id": 11, "type": "image",
         "url": "https://image.civitai.com/b/11111111-1111-1111-1111-111111111111/original=true/a.jpg",
         "file": "m_gallery_001.jpg", "status": "downloaded"},
        {"id": 12, "type": "image",
         "url": "https://image.civitai.com/b/22222222-2222-2222-2222-222222222222/original=true/b.jpg",
         "file": "m_gallery_002.jpg", "status": "failed"},
        {"id": 13, "type": "video",
         "url": "https://image.civitai.com/b/33333333-3333-3333-3333-333333333333/original=true/c.mp4",
         "file": "m_gallery_003.mp4", "status": "downloaded"},
    ]}
    (mdir / "m_gallery.json").write_text(json.dumps(manifest), encoding="utf-8")
    idx = gallery_archive.new_index()
    assert gallery_archive.seed_index_from_manifest(idx, str(mdir / "m_gallery.json")) == 1
    assert "id:11" in idx["items"]
    assert "id:12" not in idx["items"] and "id:13" not in idx["items"]


def test_gallery_archive_parallel_download_and_cross_model_dedup(tmp_path):
    import threading
    import gallery_archive
    models = tmp_path / "models"
    dir_a = models / "A"
    dir_b = models / "B"
    dir_a.mkdir(parents=True)
    dir_b.mkdir(parents=True)
    model_a = dir_a / "model_a.safetensors"
    model_b = dir_b / "model_b.safetensors"
    model_a.write_bytes(b"w")
    model_b.write_bytes(b"w")
    a = make_api({"models_dirs": [str(models)], "gallery_download_workers": 4})

    def item(i):
        return {"id": i, "type": "image", "index": i, "size": 12345,
                "url": "https://image.civitai.com/b/%08d-0000-0000-0000-000000000000/original=true/f%d.jpg" % (i, i),
                "ext": "jpg"}

    items_a = [item(i) for i in range(1, 7)]
    items_b = [item(5), item(6), item(7)]
    galleries = {
        "1": {"status": "ok", "authors": ["x"], "items": items_a, "error": ""},
        "2": {"status": "ok", "authors": ["y"], "items": items_b, "error": ""},
    }
    active = {"now": 0, "max": 0}
    lock = threading.Lock()
    downloads = []

    def fake_image(url, dest, **kw):
        with lock:
            active["now"] += 1
            active["max"] = max(active["max"], active["now"])
            downloads.append(url)
        time.sleep(0.05)
        Path(dest).write_bytes(b"img-" + url.encode("utf-8")[-12:])
        with lock:
            active["now"] -= 1
        return True

    progress_calls = []
    with patch.object(webui.Api, "_new_api", return_value=object()),          patch.object(gallery_archive, "fetch_gallery",
                      side_effect=lambda client, mid, vid, **kw: galleries[mid]),          patch.object(webui, "_download_image_limited", side_effect=fake_image),          patch.object(webui, "_download_video",
                      side_effect=lambda url, dest, **kw: (Path(dest).write_bytes(b"vid"), True)[1]),          patch.object(config, "APP_DIR", str(tmp_path)):
        stats_a = a._gallery_archive_run(None, str(model_a.with_suffix("")), "1", "",
                                         progress=lambda d, t, n="": progress_calls.append((d, t)))
        assert stats_a["downloaded"] == 6 and stats_a["duplicate"] == 0 and stats_a["failed"] == 0
        assert active["max"] >= 2
        assert progress_calls and progress_calls[-1] == (6, 6)
        assert (dir_a / "model_a_gallery.json").is_file()
        (dir_b / "model_b_gallery_005.jpg.tmp").write_bytes(b"stale")
        stats_b = a._gallery_archive_run(None, str(model_b.with_suffix("")), "2", "")
        assert stats_b["downloaded"] == 1 and stats_b["duplicate"] == 2 and stats_b["failed"] == 0
        assert len(downloads) == 7
        assert not (dir_b / "model_b_gallery_005.jpg.tmp").exists()
        assert ((dir_b / "model_b_gallery_005.jpg").read_bytes()
                == (dir_a / "model_a_gallery_005.jpg").read_bytes())
        manifest_b = json.loads((dir_b / "model_b_gallery.json").read_text(encoding="utf-8"))
        assert [x["status"] for x in manifest_b["items"]] == ["duplicate", "duplicate", "downloaded"]
        idx_file = tmp_path / "gallery_archive_index.json"
        assert idx_file.is_file()
        saved = json.loads(idx_file.read_text(encoding="utf-8"))
        assert "id:7" in saved["items"] and "id:1" in saved["items"]
