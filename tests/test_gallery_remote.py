# -*- coding: utf-8 -*-
"""远端采集节点控制层（gallery_remote）+ 产物契约（bundle/manifest 来源字段）单测。

零真实网络/SSH：用假 transport 模拟远端 CLI 与 tar 流；全部落盘在 tmp_path。"""
import io
import json
import os
import sys
import tarfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gallery_agent_store
import gallery_archive
import gallery_remote
import webui


def make_artifact(root, mid, vid, server_id="srv-a", extra_files=None):
    adir = Path(root) / "artifacts" / ("%s_%s" % (mid, vid))
    adir.mkdir(parents=True, exist_ok=True)
    trunk = "m%s_v%s" % (mid, vid)
    media_name = gallery_archive.gallery_filename(trunk, 1, "jpg")
    (adir / media_name).write_bytes(b"\xff\xd8" + b"x" * 64)
    item = {"id": int(mid) * 10 + 1, "index": 1, "type": "image", "file": media_name,
            "status": "downloaded", "error": "", "author": "A",
            "url": "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/uuid-%s/original=true/x.jpg" % mid}
    manifest = gallery_archive.build_manifest(
        mid, vid, authors=["A"], items=[item], source="civitai", site_base="https://civitai.com")
    (adir / (trunk + gallery_archive.MANIFEST_SUFFIX)).write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    for name, data in (extra_files or {}).items():
        (adir / name).write_bytes(data)
    bundle = gallery_agent_store.build_bundle(adir, server_id, mid, vid)
    return adir, bundle


def tar_bytes_for(adir, key):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for name in sorted(os.listdir(adir)):
            data = (Path(adir) / name).read_bytes()
            info = tarfile.TarInfo(name="%s/%s" % (key, name))
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def artifact_entry(adir, bundle):
    return {"model_id": bundle["model_id"], "version_id": bundle["version_id"],
            "artifact_dir": "artifacts/%s_%s" % (bundle["model_id"], bundle["version_id"]),
            "bundle_sha256": gallery_agent_store.sha256_file(Path(adir) / "bundle.json"),
            "item_count": 1}


class FakeTransport:
    def __init__(self):
        self.servers = {}
        self.attempts = []
        self.submits = []
        self.fetches = []

    def server(self, sid):
        return self.servers.setdefault(sid, {})

    def submit(self, server, tasks):
        self.attempts.append((server["id"], [dict(t) for t in tasks]))
        state = self.server(server["id"])
        if state.get("submit_fail"):
            return {"ok": False, "error": "connection refused"}
        self.submits.append((server["id"], [dict(t) for t in tasks]))
        return {"ok": True, "queued": len(tasks), "skipped": 0, "invalid": []}

    def status(self, server):
        state = self.server(server["id"])
        if state.get("status_error"):
            return {"ok": False, "error": state["status_error"]}
        return dict(state.get("status") or {
            "ok": True, "server_id": server["id"], "version": "0.2.0", "running": True,
            "current": None, "pending": 3, "done": 2, "failed": 0, "cancelled": 0,
            "disk_free_gb": 1000.0, "paused_disk": False, "last_error": ""})

    def artifacts(self, server):
        state = self.server(server["id"])
        if state.get("artifacts_error"):
            return {"ok": False, "error": state["artifacts_error"]}
        return {"ok": True, "server_id": server["id"],
                "artifacts": list(state.get("artifacts") or [])}

    def fetch(self, server, key, tar_path):
        self.fetches.append((server["id"], key))
        state = self.server(server["id"])
        data = (state.get("tars") or {}).get(key)
        if data is None:
            return {"ok": False, "error": "artifact not found"}
        if isinstance(data, dict):
            return {"ok": False, "error": data.get("fail") or "fetch failed"}
        Path(tar_path).write_bytes(data)
        return {"ok": True, "error": ""}


def make_cfg(*sids):
    return {"gallery_remote_servers": [
        {"id": sid, "host": "%s.example" % sid, "user": "cft", "port": 22}
        for sid in sids]}


# ---------------------------------------------------------------- 契约字段

def test_manifest_and_bundle_contract_fields(tmp_path):
    manifest = gallery_archive.build_manifest(
        100, 200, authors=["A"], items=[], site_base="https://civitai.red")
    assert manifest["v"] == 1 and manifest["source"] == "civitai"
    assert manifest["site_base"] == "https://civitai.red"
    assert manifest["model_url"] == "https://civitai.red/models/100"
    assert manifest["version_url"] == "https://civitai.red/models/100?modelVersionId=200"

    norm = gallery_archive.normalize_item({
        "id": 7, "type": "image", "name": "a.jpg",
        "url": "4d78c103-3517-46d4-a071-bbcd76849122",
        "width": 100, "height": 100,
    }, author="A")
    assert norm["media_uuid"] == "4d78c103-3517-46d4-a071-bbcd76849122"

    adir, bundle = make_artifact(tmp_path, 100, 200)
    assert bundle["contract_version"] == gallery_agent_store.CONTRACT_VERSION == 1
    assert bundle["source"] == gallery_agent_store.SOURCE_NAME == "civitai-community-gallery"
    assert bundle["manifest"] == "m100_v200_gallery.json"
    assert bundle["site_base"] == "https://civitai.com"
    ok, errors = gallery_agent_store.verify_bundle(adir)
    assert ok and errors == []
    listed = gallery_agent_store.list_artifacts(str(tmp_path))
    assert listed and listed[0]["contract_version"] == 1
    assert listed[0]["source"] == "civitai-community-gallery"

    bundle_path = Path(adir) / "bundle.json"
    original = json.loads(bundle_path.read_text(encoding="utf-8"))
    for patch_value, needle in (
            ({"contract_version": 99}, "contract_version"),
            ({"contract_version": "1"}, "contract_version"),
            ({"source": "other"}, "source"),
            ({"manifest": "m999_v999_gallery.json"}, "manifest")):
        changed = dict(original)
        changed.update(patch_value)
        bundle_path.write_text(json.dumps(changed, ensure_ascii=False), encoding="utf-8")
        ok, errors = gallery_agent_store.verify_bundle(adir)
        assert not ok and any(needle in e for e in errors), (patch_value, errors)
    legacy = {k: v for k, v in original.items()
              if k not in ("contract_version", "source", "manifest", "site_base")}
    bundle_path.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
    ok, errors = gallery_agent_store.verify_bundle(adir)
    assert ok and errors == []


# ---------------------------------------------------------------- 服务器清单与派发

def test_normalize_servers_filters_invalid_entries():
    raw = [
        {"id": "a", "host": "1.2.3.4"},
        {"id": "a", "host": "5.6.7.8"},
        {"id": "bad host", "host": "1.2.3.4"},
        {"id": "dash", "host": "-oProxyCommand=x"},
        {"id": "at", "host": "u@h"},
        {"id": "port", "host": "h2", "port": "99999", "enabled": False},
        "not-a-dict",
    ]
    out = gallery_remote.normalize_servers(raw)
    assert [s["id"] for s in out] == ["a", "port"]
    assert out[0]["port"] == 22 and out[0]["user"] == "cft" and out[0]["enabled"] is True
    assert out[1]["port"] == 22 and out[1]["enabled"] is False


def test_dispatch_distributes_validates_and_fails_over(tmp_path):
    app = tmp_path / "app"
    transport = FakeTransport()
    transport.server("srv-b")["submit_fail"] = True
    cfg = make_cfg("srv-a", "srv-b", "srv-c")
    tasks = []
    counts = [0, 0, 0]
    i = 100
    while min(counts) < 2:
        key = "%d_%d" % (i, i + 100)
        idx = gallery_remote._assign_index(key, 3)
        if counts[idx] < 2:
            counts[idx] += 1
            tasks.append({"model_id": str(i), "version_id": str(i + 100)})
        i += 1
    tasks.append({"model_id": "../evil", "version_id": "1"})
    result = gallery_remote.dispatch(cfg, tasks, app_dir=str(app), transport=transport)
    assert result["ok"] and result["submitted"] == 6 and result["queued"] == 6
    assert len(result["invalid"]) == 1
    assert any(sid == "srv-b" for sid, _ in transport.attempts)
    submitted = {}
    for sid, batch in transport.submits:
        for task in batch:
            key = "%s_%s" % (task["model_id"], task["version_id"])
            assert key not in submitted, "任务重复提交"
            submitted[key] = sid
    assert len(submitted) == 6
    assert all(sid in ("srv-a", "srv-c") for sid in submitted.values())
    assert result["servers"]["srv-b"]["ok"] is False
    ledger = json.loads((app / gallery_remote.DISPATCH_FILE).read_text(encoding="utf-8"))
    assert len(ledger["tasks"]) == 6
    assert all(v["server"] in ("srv-a", "srv-c") for v in ledger["tasks"].values())

    empty = gallery_remote.dispatch({}, tasks, app_dir=str(app), transport=transport)
    assert not empty["ok"] and "未配置远端服务器" in empty["error"]


# ---------------------------------------------------------------- 拉取与校验

def test_pull_extracts_verifies_and_is_idempotent(tmp_path):
    app = tmp_path / "app"
    artifact_root = tmp_path / "srv"
    adir, bundle = make_artifact(artifact_root, 100, 200)
    key = "100_200"
    transport = FakeTransport()
    transport.server("srv-a")["artifacts"] = [artifact_entry(adir, bundle)]
    transport.server("srv-a")["tars"] = {key: tar_bytes_for(adir, key)}
    cfg = make_cfg("srv-a")

    result = gallery_remote.pull(cfg, app_dir=str(app), transport=transport, now=1000.0)
    assert result["ok"] and len(result["pulled"]) == 1 and result["skipped"] == 0
    inbox = Path(result["inbox"])
    target = inbox / "srv-a" / key
    assert (target / "bundle.json").is_file()
    assert (target / "m100_v200_gallery.json").is_file()
    assert (target / "m100_v200_gallery_001.jpg").read_bytes().startswith(b"\xff\xd8")
    assert not (inbox / "_staging").exists() or not list((inbox / "_staging").iterdir())
    summary = gallery_remote.inbox_summary(str(inbox))
    assert summary["packages"] == 1 and summary["servers"] == {"srv-a": 1}
    assert gallery_remote.inbox_keys(str(inbox)) == {key}
    cursor = json.loads((app / gallery_remote.SYNC_FILE).read_text(encoding="utf-8"))
    entry = cursor["servers"]["srv-a"]["artifacts"][key]
    assert entry["bundle_sha256"] == transport.server("srv-a")["artifacts"][0]["bundle_sha256"]
    assert entry["synced_at"] == 1000.0 and entry["item_count"] == 1

    again = gallery_remote.pull(cfg, app_dir=str(app), transport=transport, now=1001.0)
    assert again["ok"] and again["pulled"] == [] and again["skipped"] == 1
    assert len(transport.fetches) == 1

    # 远端产物更新（bundle_sha 变化）→ 重新拉取并覆盖
    (adir / "m100_v200_gallery_001.jpg").write_bytes(b"\xff\xd8" + b"y" * 128)
    bundle2 = gallery_agent_store.build_bundle(adir, "srv-a", 100, 200, now=2000.0)
    transport.server("srv-a")["artifacts"] = [artifact_entry(adir, bundle2)]
    transport.server("srv-a")["tars"] = {key: tar_bytes_for(adir, key)}
    third = gallery_remote.pull(cfg, app_dir=str(app), transport=transport, now=1002.0)
    assert third["ok"] and len(third["pulled"]) == 1
    assert len(transport.fetches) == 2
    assert (target / "m100_v200_gallery_001.jpg").read_bytes().endswith(b"y" * 128)


def test_pull_rejects_tampered_unsafe_and_extra_file_artifacts(tmp_path):
    app = tmp_path / "app"
    cfg = make_cfg("srv-a")
    transport = FakeTransport()

    # 1) 媒体被篡改（同体积改字节，与 bundle sha256 不符）
    a1, b1 = make_artifact(tmp_path / "s1", 100, 200)
    (a1 / "m100_v200_gallery_001.jpg").write_bytes(b"\xff\xd8" + b"z" * 64)
    tampered_tar = tar_bytes_for(a1, "100_200")
    transport.server("srv-a")["artifacts"] = [artifact_entry(a1, b1)]
    transport.server("srv-a")["tars"] = {"100_200": tampered_tar}

    # 2) tar 路径穿越
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        data = b"evil"
        info = tarfile.TarInfo(name="101_201/../evil.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    a2, b2 = make_artifact(tmp_path / "s2", 101, 201)
    transport.server("srv-a")["artifacts"].append(artifact_entry(a2, b2))
    transport.server("srv-a")["tars"]["101_201"] = buf.getvalue()

    # 3) 产物目录含未列入 bundle 的文件
    a3, b3 = make_artifact(tmp_path / "s3", 102, 202, extra_files={"notes.txt": b"hi"})
    transport.server("srv-a")["artifacts"].append(artifact_entry(a3, b3))
    transport.server("srv-a")["tars"]["102_202"] = tar_bytes_for(a3, "102_202")

    # 4) 远端列表里的 bundle_sha256 与实际不符
    a4, b4 = make_artifact(tmp_path / "s4", 103, 203)
    entry4 = artifact_entry(a4, b4)
    entry4["bundle_sha256"] = "0" * 64
    transport.server("srv-a")["artifacts"].append(entry4)
    transport.server("srv-a")["tars"]["103_203"] = tar_bytes_for(a4, "103_203")

    result = gallery_remote.pull(cfg, app_dir=str(app), transport=transport)
    assert result["pulled"] == []
    assert len(result["failed"]) == 4
    errors = " ".join(f["error"] for f in result["failed"])
    assert "sha256" in errors and "tar 条目不在预期目录" in errors
    assert "未列入 bundle" in errors and "bundle_sha256" in errors
    inbox = Path(result["inbox"])
    for key in ("100_200", "101_201", "102_202", "103_203"):
        assert not (inbox / "srv-a" / key / "bundle.json").exists()
        assert (inbox / "_failed" / "srv-a" / key).is_dir()
    assert not (inbox / "evil.txt").exists()
    assert gallery_remote.inbox_keys(str(inbox)) == set()
    assert not (app / gallery_remote.SYNC_FILE).exists() or \
        json.loads((app / gallery_remote.SYNC_FILE).read_text(encoding="utf-8"))["servers"] == {}


def test_pull_limit_and_server_errors(tmp_path):
    app = tmp_path / "app"
    transport = FakeTransport()
    for mid in (100, 101):
        adir, bundle = make_artifact(tmp_path / "srv", mid, 200)
        key = "%s_200" % mid
        transport.server("srv-a").setdefault("artifacts", []).append(artifact_entry(adir, bundle))
        tars = transport.server("srv-a").setdefault("tars", {})
        tars[key] = tar_bytes_for(adir, key)
    transport.server("srv-b")["artifacts_error"] = "ssh: connect timed out"
    cfg = make_cfg("srv-a", "srv-b")

    first = gallery_remote.pull(cfg, app_dir=str(app), transport=transport, limit=1)
    assert first["ok"] and len(first["pulled"]) == 1
    assert first["servers"]["srv-a"]["pulled"] == 1
    assert first["servers"]["srv-b"]["ok"] is False and "timed out" in first["servers"]["srv-b"]["error"]
    second = gallery_remote.pull(cfg, app_dir=str(app), transport=transport, limit=1)
    assert second["skipped"] == 1 and len(second["pulled"]) == 1
    assert gallery_remote.inbox_keys(first["inbox"]) == {"100_200", "101_200"}


# ---------------------------------------------------------------- SSH 传输与状态

def test_ssh_transport_builds_argv_and_parses_json(tmp_path):
    calls = []

    def fake_run(argv, input_text=None, timeout=None, stdout_path=None):
        calls.append({"argv": list(argv), "input": input_text,
                      "timeout": timeout, "stdout_path": stdout_path})
        if stdout_path:
            Path(stdout_path).write_bytes(b"tar-data")
            return {"code": 0, "stdout": "", "stderr": ""}
        if "status" in argv[-1]:
            return {"code": 0, "stdout": json.dumps({"ok": True, "server_id": "srv-a"}), "stderr": ""}
        if "artifacts" in argv[-1]:
            return {"code": 0, "stdout": "not json", "stderr": "boom"}
        return {"code": 0, "stdout": json.dumps({"ok": True, "queued": 2, "skipped": 0}),
                "stderr": ""}

    transport = gallery_remote.SshTransport(run_process=fake_run, ssh_bin="ssh")
    server = gallery_remote.normalize_servers([{
        "id": "srv-a", "host": "1.2.3.4", "user": "cft", "port": 2222,
        "identity_file": "C:/keys/cft", "remote_data_dir": "/data/cft"}])[0]

    res = transport.submit(server, [{"model_id": "1", "version_id": "2"}])
    assert res["ok"] and res["queued"] == 2
    argv = calls[0]["argv"]
    assert argv[0] == "ssh" and "BatchMode=yes" in argv and "ConnectTimeout=15" in argv
    assert "-p" in argv and argv[argv.index("-p") + 1] == "2222"
    assert "-i" in argv and argv[argv.index("-i") + 1] == "C:/keys/cft"
    assert argv[-2] == "cft@1.2.3.4"
    assert argv[-1] == "cft-gallery submit --json -"
    assert json.loads(calls[0]["input"]) == {"tasks": [{"model_id": "1", "version_id": "2"}]}

    st = transport.status(server)
    assert st["ok"] and st["server_id"] == "srv-a"
    assert calls[1]["argv"][-1] == "cft-gallery status --json"

    bad = transport.artifacts(server)
    assert not bad["ok"] and "boom" in bad["error"]

    tar_path = tmp_path / "x.tar"
    fetched = transport.fetch(server, "100_200", tar_path)
    assert fetched["ok"] and tar_path.read_bytes() == b"tar-data"
    assert str(calls[-1]["stdout_path"]) == str(tar_path)
    assert calls[-1]["argv"][-1] == "tar -C /data/cft/artifacts -cf - 100_200"

    refused = transport.fetch(server, "../evil", tar_path)
    assert not refused["ok"] and "非法产物键" in refused["error"]
    assert len(calls) == 4


def test_status_reports_servers_and_inbox(tmp_path):
    app = tmp_path / "app"
    transport = FakeTransport()
    transport.server("srv-a")["status"] = {
        "ok": True, "server_id": "srv-a", "version": "0.2.0", "running": True,
        "current": {"model_id": "1", "version_id": "2", "detail": "3/5 条"},
        "pending": 7, "done": 4, "failed": 1, "cancelled": 0,
        "disk_free_gb": 1234.5, "paused_disk": False, "last_error": ""}
    transport.server("srv-b")["status_error"] = "Permission denied"
    cfg = make_cfg("srv-a", "srv-b")
    out = gallery_remote.status(cfg, app_dir=str(app), transport=transport)
    assert out["ok"] and len(out["servers"]) == 2
    row_a = next(r for r in out["servers"] if r["id"] == "srv-a")
    assert row_a["ok"] and row_a["pending"] == 7 and row_a["disk_free_gb"] == 1234.5
    row_b = next(r for r in out["servers"] if r["id"] == "srv-b")
    assert row_b["ok"] is False and "Permission denied" in row_b["error"]
    assert out["inbox"]["packages"] == 0


# ---------------------------------------------------------------- webui RPC 接入

def test_webui_remote_rpc_targets_and_no_servers(tmp_path):
    api = webui.Api.__new__(webui.Api)
    api.cfg = {"gallery_remote_servers": []}
    m1 = tmp_path / "m1.safetensors"
    m1.write_bytes(b"x")
    (tmp_path / "m1.civitai.info").write_text(
        json.dumps({"modelId": 10, "versionId": 11}), encoding="utf-8")
    m2 = tmp_path / "m2.safetensors"
    m2.write_bytes(b"x")
    (tmp_path / "m2.civitai.info").write_text(
        json.dumps({"modelId": 20, "versionId": 21}), encoding="utf-8")
    (tmp_path / "m2_gallery.json").write_text(json.dumps({
        "model_id": "20", "version_id": "21",
        "items": [{"index": 1, "status": "downloaded"}]}), encoding="utf-8")
    (tmp_path / "m2_gallery_001.jpg").write_bytes(b"img")
    rows = [{"path": str(m1), "name": "m1"}, {"path": str(m2), "name": "m2"}]
    with patch.object(webui.Api, "_scan_rows_payload", return_value=rows), \
         patch.object(webui.config, "APP_DIR", str(tmp_path / "app")):
        targets = api._gallery_remote_targets()
        assert targets == [{"model_id": "10", "version_id": "11", "path": str(m1)}]
        out = json.loads(api.gallery_remote_dispatch())
        assert out["ok"] is False and "未配置远端服务器" in out["error"]
        status = json.loads(api.gallery_remote_status())
        assert status["ok"] and status["servers"] == []
        pulled = json.loads(api.gallery_remote_pull())
        assert pulled["ok"] is False and "未配置远端服务器" in pulled["error"]
