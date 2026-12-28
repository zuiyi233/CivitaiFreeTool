# -*- coding: utf-8 -*-
"""CFT 批量试跑中转服务（独立运行，不依赖 ComfyUI）。

用法：
  python relay.py --host 0.0.0.0 --port 47800 --data D:\\cft-relay --token <共享口令>

也可以把中转寄生在任意一个装了 cft-lora-picker 的 ComfyUI 上：
插件路由 /cft/testrun/relay/* 与这里走同一份 RelayServer.handle()，
各节点在插件「批量试跑 → 同步设置」里填中转地址即可（单机模式不需要中转）。
"""

import argparse
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testrun  # noqa: E402


def make_handler(server):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            sys.stderr.write("[cft-relay] " + (fmt % args) + "\n")

        def _run(self, method):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length > 0 else b""
            path, _, query = self.path.partition("?")
            query_map = {}
            for pair in query.split("&"):
                if "=" in pair:
                    key, value = pair.split("=", 1)
                    query_map[key] = value
            status, ctype, data = server.handle(method, path, query_map, dict(self.headers), body)
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if method != "HEAD":
                self.wfile.write(data)

        def do_GET(self):
            self._run("GET")

        def do_POST(self):
            self._run("POST")

    return Handler


def main(argv=None):
    parser = argparse.ArgumentParser(description="CFT 批量试跑中转服务")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=47800)
    parser.add_argument("--data", default=os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                       "data", "relay"))
    parser.add_argument("--token", default=os.environ.get("CFT_RELAY_TOKEN", ""))
    parser.add_argument("--name", default="cft-relay")
    args = parser.parse_args(argv)
    os.makedirs(args.data, exist_ok=True)
    store = testrun.Store(os.path.join(args.data, "relay.db"),
                          results_dir=os.path.join(args.data, "results"),
                          lora_cache_dir=os.path.join(args.data, "loras"))
    server = testrun.RelayServer(store, token=args.token, name=args.name)
    httpd = ThreadingHTTPServer((args.host, args.port), make_handler(server))
    print("[cft-relay] listening on http://%s:%d  data=%s  token=%s" % (
        args.host, args.port, args.data, "on" if args.token else "off"))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
