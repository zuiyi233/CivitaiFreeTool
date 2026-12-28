// 跑 CFT 插件无头验收：起 mock 桥 → 依次跑四组检查 → 关掉。
// 用法：node tests/plugin_harness/run.cjs [--keep-server]
const { spawn } = require("child_process");
const http = require("http");
const net = require("net");
const path = require("path");

const ROOT = path.resolve(__dirname, "..", "..");
const SERVER = path.join(__dirname, "server.py");
const PYTHON = process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.once("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
  });
}

function waitFor(base, timeoutMs = 15000) {
  const started = Date.now();
  return new Promise((resolve, reject) => {
    const tick = () => {
      const req = http.get(base + "/health", (res) => {
        res.resume();
        if (res.statusCode === 200) resolve();
        else retry();
      });
      req.on("error", retry);
      req.setTimeout(1000, () => req.destroy());
    };
    const retry = () => {
      if (Date.now() - started > timeoutMs) reject(new Error("mock server did not start"));
      else setTimeout(tick, 150);
    };
    tick();
  });
}

(async () => {
  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const server = spawn(PYTHON, [SERVER, String(port)], { cwd: ROOT, stdio: ["ignore", "pipe", "pipe"] });
  let stderr = "";
  server.stderr.on("data", (chunk) => { stderr += String(chunk); });
  const checks = await import(new URL("./checks.mjs", "file:" + __filename.replace(/\\/g, "/")).href);
  let failed = 0;
  try {
    await waitFor(base);
    for (const name of ["runHealth", "runHealthOk", "runStack", "runPicker", "runTestrun", "runImgs"]) {
      try {
        await checks[name](base);
      } catch (err) {
        failed++;
        console.error(`FAIL ${name}: ${err && err.message}`);
        if (err && err.stack) console.error(err.stack.split("\n").slice(0, 6).join("\n"));
      }
    }
  } finally {
    server.kill();
    if (stderr.trim()) console.error(stderr.trim().split("\n").slice(-8).join("\n"));
  }
  if (failed) {
    console.error(`\n${failed} harness suite(s) failed`);
    process.exitCode = 1;
  } else {
    console.log("\nPASS cft plugin harness (health / health-ok / stack / picker / testrun / image picker)");
  }
})();
