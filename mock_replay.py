# -*- coding: utf-8 -*-
"""重放器专用的 mock 服务。

比 mock_server.py 多两件事：
  1. 特定字段会触发 422（模拟网关不支持某些扩展参数）
  2. 特定模型不支持某个字段（模拟模型级差异）

用来验证「字段探测」能否准确定位问题字段。
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODELS = ["model-a", "model-b", "model-c"]

# 这些字段会让网关返回 422
BAD_FIELDS = {"reasoning_effort", "logprobs", "tool_choice", "metadata"}
# 这些字段只有 model-c 不支持
BAD_FOR_C = {"temperature"}

PORT = 18765


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            self._json({"object": "list",
                        "data": [{"id": m, "object": "model"} for m in MODELS]})
        else:
            self._json({"error": {"message": "not found"}}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b"{}"
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception:
            self._json({"error": {"message": "invalid json"}}, 400)
            return

        model = obj.get("model") or ""
        if model not in MODELS:
            self._json({"error": {"message": "model not found: %s" % model}}, 404)
            return

        # 网关级不支持
        for f in BAD_FIELDS:
            if f in obj:
                self._json({"error": {
                    "message": "unsupported parameter: %s" % f,
                    "type": "invalid_request_error",
                    "param": f,
                    "code": "unsupported_parameter"}}, 422)
                return
        # 模型级不支持
        if model == "model-c" and "temperature" in obj:
            self._json({"error": {
                "message": "model-c does not support temperature",
                "type": "invalid_request_error",
                "param": "temperature",
                "code": "unsupported_parameter"}}, 422)
            return

        self._json({
            "id": "chatcmpl-mock",
            "object": "chat.completion",
            "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant",
                                                 "content": "ok from %s" % model},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        })


def serve(port=PORT):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


if __name__ == "__main__":
    s = serve()
    print("mock replay server on http://127.0.0.1:%d" % PORT)
    try:
        while True:
            import time
            time.sleep(1)
    except KeyboardInterrupt:
        s.shutdown()
