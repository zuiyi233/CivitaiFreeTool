# -*- coding: utf-8 -*-
"""cft-gallery-agent 单测：队列/租约/重试/幂等、bundle sha256、取消、CLI、配置模板。"""
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gallery_agent
import gallery_archive
import gallery_pipeline

REPO = Path(__file__).resolve().parents[1]
SECRET = "SUPER-SECRET-API-KEY-123"


def make_cfg(tmp_path, **overrides):
    data_dir = tmp_path / "data"
    cfg = {
        "server_id": "srv-test",
        "api_key": SECRET,
        "data_dir": str(data_dir),
        "min_free_gb": 0,
        "max_attempts": 3,
        "retry_backoff_seconds": 30,
        "lease_seconds": 180,
        "heartbeat_seconds": 30,
        "poll_interval_seconds": 0.05,
        "cancel_poll_seconds": 0.05,
    }
    cfg.update(overrides)
    return cfg


def write_manifest(artifact_dir, mid, vid, items=None):
    artifact_dir.mkdir(parents=True, exist_ok=True)
    trunk = "m%s_v%s" % (mid, vid)
    manifest = gallery_archive.build_manifest(
        mid, vid, authors=["A"], items=items or [], status="ok")
    path = artifact_dir / (trunk + gallery_archive.MANIFEST_SUFFIX)
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return trunk, path, manifest


def fake_pipeline_factory(target_dir_writer=None):
    def fake_run(cfg, target_dir, trunk, mid, vid, progress=None, cancel=None, log=None, **kw):
        target = Path(target_dir)
        name = gallery_archive.gallery_filename(trunk, 1, "jpg")
        (target / name).write_bytes(b"\xff\xd8fake-image")
        item = {
            "id": int(mid) * 10 + 1, "index": 1, "type": "image", "file": name,
            "status": "downloaded", "error": "", "url": "uuid-fake",
        }
        manifest = gallery_archive.build_manifest(mid, vid, authors=["A"], items=[item])
        (target / (trunk + gallery_archive.MANIFEST_SUFFIX)).write_text(
            json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        if target_dir_writer is not None:
            target_dir_writer(target, trunk)
        if progress is not None:
            progress(1, 1, name)
        return {"total": 1, "downloaded": 1, "exists": 0, "failed": 0, "skipped": 0,
                "downscaled": 0, "duplicate": 0, "authors": 1, "msg": "ok"}
    return fake_run


# ---------------------------------------------------------------- 队列

def test_queue_state_machine_lease_retry_and_idempotency(tmp_path):
    q = gallery_agent.TaskQueue(
        tmp_path / "queue.sqlite3", max_attempts=2,
        retry_backoff_seconds=10, lease_seconds=5)
    raw = [{"model_id": "100", "version_id": "200"},
           {"model_id": "100", "version_id": "200"},
           {"model_id": "../escape", "version_id": "200"}]
    res = q.submit(raw)
    assert res["queued"] == 1 and res["skipped"] == 1 and len(res["invalid"]) == 1
    assert q.counts()["pending"] == 1

    t1 = q.claim_next(now=100)
    assert t1["state"] == "running" and t1["attempts"] == 1
    assert abs(t1["lease_until"] - 105) < 1e-6
    assert q.claim_next(now=100) is None

    assert q.renew_lease("100", "200", lease_seconds=5, now=103)
    assert abs(q.get_task("100", "200")["lease_until"] - 108) < 1e-6
    assert q.recover_expired(now=107)["requeued"] == 0
    assert q.recover_expired(now=108)["requeued"] == 1
    t2 = q.get_task("100", "200")
    assert t2["state"] == "pending" and t2["attempts"] == 1 and t2["lease_until"] == 0

    t2 = q.claim_next(now=109)
    assert t2["attempts"] == 2 and t2["state"] == "running"
    assert q.mark_failure("100", "200", "boom", now=110) == "failed"
    assert q.get_task("100", "200")["state"] == "failed"

    res2 = q.submit([{"model_id": 100, "version_id": 200}])
    assert res2["queued"] == 1 and res2["details"][0]["result"] == "requeued"
    t3 = q.claim_next(now=111)
    assert t3["attempts"] == 1 and t3["state"] == "running"
    assert q.mark_failure("100", "200", "transient", now=112) == "pending"
    task = q.get_task("100", "200")
    assert task["state"] == "pending" and abs(task["not_before"] - 122) < 1e-6
    assert q.claim_next(now=121) is None
    t4 = q.claim_next(now=122)
    assert t4["attempts"] == 2
    assert q.mark_done("100", "200", {"total": 1}, now=123) == "done"
    task = q.get_task("100", "200")
    assert task["state"] == "done" and task["stats"]["total"] == 1

    res3 = q.submit(raw[:1])
    assert res3["queued"] == 0 and res3["skipped"] == 1
    assert res3["details"][0]["result"] == "already_done"


def test_queue_cancel_and_expired_cancel_recovery(tmp_path):
    q = gallery_agent.TaskQueue(
        tmp_path / "queue.sqlite3", max_attempts=3, lease_seconds=5)
    q.submit([{"model_id": str(i), "version_id": "9"} for i in (1, 2, 3)])
    q.claim_next(now=100)
    out = q.cancel_all(now=101)
    assert out["cancelled_pending"] == 2 and out["running_flagged"] == 1
    counts = q.counts()
    assert counts["cancelled"] == 2 and counts["running"] == 1
    assert q.is_cancel_requested("1", "9") is True
    assert q.mark_done("1", "9", {"total": 1}, now=102) == "cancelled"
    assert q.get_task("1", "9")["state"] == "cancelled"

    q.submit([{"model_id": "4", "version_id": "9"}])
    q.claim_next(now=200)
    q.cancel_all(now=201)
    assert q.get_task("4", "9")["state"] == "running"
    assert q.recover_expired(now=204)["cancelled"] == 0
    rec = q.recover_expired(now=206)
    assert rec["cancelled"] == 1
    assert q.get_task("4", "9")["state"] == "cancelled"


# ---------------------------------------------------------------- bundle

def test_bundle_sha256_build_and_verify(tmp_path):
    adir = tmp_path / "100_200"
    trunk, manifest_path, _ = write_manifest(adir, "100", "200", [{
        "id": 10, "index": 1, "type": "image",
        "file": "m100_v200_gallery_001.jpg", "status": "downloaded", "error": "",
    }])
    media = adir / "m100_v200_gallery_001.jpg"
    media.write_bytes(b"\xff\xd8hello")
    bundle = gallery_agent.build_bundle(adir, "srv-a", "100", "200", now=123.5)
    assert bundle["server_id"] == "srv-a"
    assert bundle["model_id"] == "100" and bundle["version_id"] == "200"
    assert bundle["created_at"] == 123.5
    assert [f["name"] for f in bundle["files"]] == [
        "m100_v200_gallery.json", "m100_v200_gallery_001.jpg"]
    assert bundle["files"][0]["size"] == manifest_path.stat().st_size
    assert gallery_agent.sha256_file(manifest_path) == bundle["files"][0]["sha256"]
    ok, errors = gallery_agent.verify_bundle(adir)
    assert ok and errors == []

    media.write_bytes(b"\xff\xd8HELLO")
    ok, errors = gallery_agent.verify_bundle(adir)
    assert not ok and any("sha256" in e for e in errors)
    media.unlink()
    ok, errors = gallery_agent.verify_bundle(adir)
    assert not ok and any("缺失" in e for e in errors)


# ---------------------------------------------------------------- Agent

def test_agent_end_to_end_writes_bundle_state_and_artifacts(tmp_path):
    cfg = make_cfg(tmp_path)
    agent = gallery_agent.Agent(cfg)
    agent.submit([{"model_id": "100", "version_id": "200"}])
    with patch.object(gallery_pipeline, "run_archive", side_effect=fake_pipeline_factory()):
        result = agent.run_task_once()
    assert result["state"] == "done" and result["stats"]["downloaded"] == 1
    task = agent.queue.get_task("100", "200")
    assert task["state"] == "done" and task["attempts"] == 1
    adir = Path(cfg["data_dir"]) / "artifacts" / "100_200"
    assert (adir / "bundle.json").is_file()
    assert (adir / "m100_v200_gallery.json").is_file()
    ok, errors = gallery_agent.verify_bundle(adir)
    assert ok and errors == []
    state = json.loads((Path(cfg["data_dir"]) / "state.json").read_text(encoding="utf-8"))
    assert state["done"] == 1 and state["current"] is None and state["paused_disk"] is False
    artifacts = gallery_agent.list_artifacts(cfg["data_dir"], verify=True)
    assert len(artifacts) == 1
    assert artifacts[0]["model_id"] == "100" and artifacts[0]["verified"] is True
    assert artifacts[0]["item_count"] == 1
    assert SECRET not in (Path(cfg["data_dir"]) / "state.json").read_text(encoding="utf-8")


def test_agent_cancel_cleans_tmp_seg_and_removes_manifest(tmp_path):
    cfg = make_cfg(tmp_path)
    agent = gallery_agent.Agent(cfg)
    agent.submit([{"model_id": "100", "version_id": "200"}])
    started = threading.Event()

    def blocking_run(cfg_, target_dir, trunk, mid, vid, progress=None, cancel=None, log=None, **kw):
        target = Path(target_dir)
        (target / ("%s_gallery_001.jpg.tmp" % trunk)).write_bytes(b"partial")
        (target / ("%s_gallery_001.jpg.tmp.seg0" % trunk)).write_bytes(b"seg")
        (target / (trunk + gallery_archive.MANIFEST_SUFFIX)).write_text("{}", encoding="utf-8")
        started.set()
        assert cancel.wait(5.0)
        return {"total": 1, "downloaded": 0, "skipped": 1, "failed": 0,
                "exists": 0, "downscaled": 0, "duplicate": 0, "authors": 1,
                "msg": "已取消"}

    result_box = {}
    with patch.object(gallery_pipeline, "run_archive", side_effect=blocking_run):
        t = threading.Thread(target=lambda: result_box.update(agent.run_task_once()), daemon=True)
        t.start()
        assert started.wait(3.0)
        cancelled = agent.cancel()
        assert cancelled["running_flagged"] == 1
        t.join(5.0)
    assert result_box["state"] == "cancelled"
    assert agent.queue.get_task("100", "200")["state"] == "cancelled"
    adir = Path(cfg["data_dir"]) / "artifacts" / "100_200"
    assert not (adir / "m100_v200_gallery.json").exists()
    assert not (adir / "bundle.json").exists()
    assert not list(adir.glob("*.tmp*")) and not list(adir.glob("*.seg"))


def test_agent_retry_redacts_secret_and_resubmit_after_failed(tmp_path):
    cfg = make_cfg(tmp_path, max_attempts=2, retry_backoff_seconds=0)
    agent = gallery_agent.Agent(cfg)
    agent.submit([{"model_id": "100", "version_id": "200"}])
    state = {"n": 0}

    def flaky(*args, **kwargs):
        state["n"] += 1
        if state["n"] <= 2:
            raise RuntimeError("boom %s" % SECRET)
        return fake_pipeline_factory()(*args, **kwargs)

    with patch.object(gallery_pipeline, "run_archive", side_effect=flaky):
        first = agent.run_task_once()
    assert first["state"] == "pending"
    task = agent.queue.get_task("100", "200")
    assert task["attempts"] == 1 and SECRET not in task["error"] and "***" in task["error"]
    with patch.object(gallery_pipeline, "run_archive", side_effect=flaky):
        second = agent.run_task_once()
    assert second["state"] == "failed"
    assert agent.queue.get_task("100", "200")["state"] == "failed"
    assert SECRET not in json.dumps(agent.queue.get_task("100", "200"), ensure_ascii=False)
    assert SECRET not in (Path(cfg["data_dir"]) / "state.json").read_text(encoding="utf-8")

    assert agent.submit([{"model_id": "100", "version_id": "200"}])["details"][0]["result"] == "requeued"
    with patch.object(gallery_pipeline, "run_archive", side_effect=fake_pipeline_factory()):
        third = agent.run_task_once()
    assert third["state"] == "done"
    assert agent.queue.get_task("100", "200")["state"] == "done"
    assert "last_error" in json.loads(
        (Path(cfg["data_dir"]) / "state.json").read_text(encoding="utf-8"))


def test_agent_disk_watermark_pauses_claim(tmp_path):
    cfg = make_cfg(tmp_path, min_free_gb=10 ** 9)
    agent = gallery_agent.Agent(cfg)
    agent.submit([{"model_id": "100", "version_id": "200"}])
    with patch.object(gallery_pipeline, "run_archive", side_effect=AssertionError("不应启动")):
        assert agent.run_task_once() is None
    task = agent.queue.get_task("100", "200")
    assert task["state"] == "pending" and task["attempts"] == 0
    status = gallery_agent.build_status(cfg)
    assert status["paused_disk"] is True and status["pending"] == 1


def test_agent_all_entries_skipped_is_failure_not_done(tmp_path):
    cfg = make_cfg(tmp_path, max_attempts=1)
    agent = gallery_agent.Agent(cfg)
    agent.submit([{"model_id": "100", "version_id": "200"}])

    def all_skipped(cfg_, target_dir, trunk, mid, vid, progress=None, cancel=None, log=None, **kw):
        target = Path(target_dir)
        (target / (trunk + gallery_archive.MANIFEST_SUFFIX)).write_text(
            json.dumps(gallery_archive.build_manifest(mid, vid, authors=["A"], items=[])),
            encoding="utf-8")
        return {"total": 1, "downloaded": 0, "exists": 0, "failed": 0, "skipped": 1,
                "downscaled": 0, "duplicate": 0, "authors": 1, "msg": "磁盘空间不足已跳过"}

    with patch.object(gallery_pipeline, "run_archive", side_effect=all_skipped):
        result = agent.run_task_once()
    assert result["state"] == "failed"
    assert agent.queue.get_task("100", "200")["state"] == "failed"
    adir = Path(cfg["data_dir"]) / "artifacts" / "100_200"
    assert not (adir / "m100_v200_gallery.json").exists()
    assert not (adir / "bundle.json").exists()


def test_agent_seeds_index_from_existing_artifacts(tmp_path):
    cfg = make_cfg(tmp_path)
    data_dir = Path(cfg["data_dir"])
    adir = data_dir / "artifacts" / "100_200"
    uuid = "11111111-1111-1111-1111-111111111111"
    write_manifest(adir, "100", "200", [{
        "id": 10, "index": 1, "type": "image",
        "url": "https://image.civitai.com/x/%s/original=true/img.jpg" % uuid,
        "file": "m100_v200_gallery_001.jpg", "status": "downloaded", "error": "",
    }])
    (adir / "m100_v200_gallery_001.jpg").write_bytes(b"\xff\xd8img")
    assert not (data_dir / "index.json").exists()
    agent = gallery_agent.Agent(cfg)
    saved = json.loads((data_dir / "index.json").read_text(encoding="utf-8"))
    assert "id:10" in saved["items"] and ("uuid:" + uuid) in saved["items"]
    assert "id:10" in agent.index["items"]


# ---------------------------------------------------------------- CLI

def _run_cli(cfg_path, *args, input_text=None):
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, str(REPO / "cft-gallery-agent"), "--config", str(cfg_path), *args],
        input=input_text, text=True, capture_output=True, encoding="utf-8", env=env, timeout=30)


def test_cli_json_submit_status_artifacts_cancel_and_no_secret(tmp_path):
    cfg = make_cfg(tmp_path)
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    payload = {"tasks": [
        {"model_id": "100", "version_id": "200"},
        {"model_id": "../evil", "version_id": "200"},
    ]}
    r = _run_cli(cfg_path, "submit", "--json", "-", input_text=json.dumps(payload))
    assert r.returncode == 0, r.stdout + r.stderr
    out = json.loads(r.stdout)
    assert out["ok"] and out["queued"] == 1 and len(out["invalid"]) == 1
    assert SECRET not in r.stdout and SECRET not in r.stderr

    r = _run_cli(cfg_path, "status", "--json")
    assert r.returncode == 0, r.stdout + r.stderr
    out = json.loads(r.stdout)
    assert out["ok"] and out["pending"] == 1 and out["server_id"] == "srv-test"
    assert "current" in out and "paused_disk" in out
    assert SECRET not in r.stdout and SECRET not in r.stderr

    r = _run_cli(cfg_path, "artifacts", "--json")
    out = json.loads(r.stdout)
    assert r.returncode == 0 and out["artifacts"] == []

    r = _run_cli(cfg_path, "cancel", "--json")
    out = json.loads(r.stdout)
    assert r.returncode == 0 and out["ok"] and out["cancelled_pending"] == 1
    r = _run_cli(cfg_path, "status", "--json")
    out = json.loads(r.stdout)
    assert out["cancelled"] == 1 and out["pending"] == 0
    assert SECRET not in r.stdout and SECRET not in r.stderr

    for path in Path(cfg["data_dir"]).rglob("*"):
        if path.is_file():
            assert SECRET.encode("utf-8") not in path.read_bytes(), path


def test_deploy_templates_and_config_permissions(tmp_path):
    example = json.loads((REPO / "deploy" / "gallery-remote" / "config.example.json")
                         .read_text(encoding="utf-8"))
    for key in ("server_id", "api_key", "gallery_download_connections",
                "gallery_download_workers", "gallery_meta_workers", "data_dir",
                "min_free_gb"):
        assert key in example
    assert example["gallery_download_connections"] == 64
    assert example["gallery_download_workers"] == 24
    assert example["gallery_meta_workers"] == 4
    assert example["api_key"] == ""
    service = (REPO / "deploy" / "gallery-remote" / "cft-gallery.service").read_text(
        encoding="utf-8")
    assert "User=cft" in service
    assert "ExecStart=/opt/cft-gallery/cft-gallery-agent --config /opt/cft-gallery/config.json run" in service
    assert "ReadWritePaths=/var/lib/cft-gallery" in service
    assert "Listen" not in service and "Port" not in service
    tasks_max = [line for line in service.splitlines() if line.startswith("TasksMax=")]
    assert tasks_max and int(tasks_max[0].split("=", 1)[1]) >= 512
    install = (REPO / "deploy" / "gallery-remote" / "install.sh").read_text(encoding="utf-8")
    assert "chmod 0600" in install and "config.example.json" in install
    assert "gallery_pipeline.py" in install and "gallery_agent_store.py" in install
    assert "cft-gallery-agent" in install
    assert "--no-start" in install


def test_run_mode_installs_stop_signals():
    calls = []

    class FakeAgent:
        def request_stop(self):
            calls.append("stop")

    old = signal.getsignal(signal.SIGTERM)
    try:
        gallery_agent._install_stop_signals(FakeAgent())
        handler = signal.getsignal(signal.SIGTERM)
        assert callable(handler)
        handler(signal.SIGTERM, None)
        assert calls == ["stop"]
    finally:
        signal.signal(signal.SIGTERM, old)


def test_run_forever_stops_after_request_stop(tmp_path):
    cfg = make_cfg(tmp_path)
    agent = gallery_agent.Agent(cfg, logger=logging.getLogger("test-agent"))
    state_path = Path(cfg["data_dir"]) / "state.json"
    thread = threading.Thread(target=agent.run_forever, daemon=True)
    thread.start()
    state = {}
    deadline = time.time() + 5
    while time.time() < deadline:
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        if state.get("daemon_running"):
            break
        time.sleep(0.02)
    assert state.get("daemon_running")
    agent.request_stop()
    thread.join(timeout=5)
    assert not thread.is_alive()
    final_state = json.loads(state_path.read_text(encoding="utf-8"))
    assert final_state.get("daemon_running") is False
    assert final_state.get("running") is False