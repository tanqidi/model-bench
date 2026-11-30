# -*- coding: utf-8 -*-
"""本地 mock OpenAI 兼容服务，用于端到端验证测速工具（不联网）"""
import json
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODELS = ["nvidia/llama-3.1-nemotron-70b-instruct",
          "meta/llama-3.3-70b-instruct",
          "qwen/qwen2.5-coder-32b-instruct",
          "deepseek-ai/deepseek-r1",
          "moonshotai/kimi-k2-instruct"]

# 每个模型固定延迟，便于验证排序
DELAY = {m: 0.05 + 0.03 * i for i, m in enumerate(MODELS)}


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
        if self.headers.get("Authorization") != "Bearer sk-test":
            self._json({"error": {"message": "invalid api key"}}, 401)
            return
        if self.path.rstrip("/").endswith("/models"):
            self._json({"object": "list",
                        "data": [{"id": m, "object": "model", "owned_by": "nvidia"} for m in MODELS]})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        if self.headers.get("Authorization") != "Bearer sk-test":
            self._json({"error": {"message": "invalid api key"}}, 401)
            return
        try:
            payload = json.loads(raw or b"{}")
        except Exception:
            payload = {}
        model = payload.get("model", "")
        if self.path.rstrip("/").endswith("/chat/completions"):
            if model not in DELAY:
                self._json({"error": {"message": "model not found: %s" % model}}, 404)
                return
            d = DELAY[model]
            if payload.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                time.sleep(d)                      # 模拟首字延迟
                for piece in ["我", "是", "一个", "测试", "回答"]:
                    chunk = {"id": "1", "object": "chat.completion.chunk",
                             "model": model,
                             "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}]}
                    self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode("utf-8"))
                    self.wfile.flush()
                    time.sleep(0.01)
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            else:
                time.sleep(d)
                self._json({"id": "1", "object": "chat.completion", "model": model,
                            "choices": [{"index": 0, "finish_reason": "stop",
                                         "message": {"role": "assistant", "content": "我是一个测试回答"}}],
                            "usage": {"prompt_tokens": 8, "completion_tokens": 6, "total_tokens": 14}})
        else:
            self._json({"error": "not found"}, 404)


def serve(port=18923):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


if __name__ == "__main__":
    s = serve()
    print("mock server on http://127.0.0.1:18923/v1")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        s.shutdown()
