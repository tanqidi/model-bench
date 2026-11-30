
# -*- coding: utf-8 -*-
"""慢/卡死 mock：用于验证「停止」能立刻掐断在途请求"""
import json, time, threading, socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def do_GET(self):
        body = json.dumps({"data":[{"id":"slow-model"},{"id":"fast-model"}]}).encode()
        self.send_response(200); self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(body))); self.end_headers()
        self.wfile.write(body)
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        try: payload = json.loads(raw or b"{}")
        except Exception: payload = {}
        model = payload.get("model","")
        if model == "slow-model":
            # 卡住不返回，但周期性检查连接是否被掐断
            for _ in range(1800):
                time.sleep(2)
                try:
                    self.connection.sock.settimeout(0.1)
                    self.connection.sock.recv(1, socket.MSG_PEEK)
                except Exception:
                    return
            return
        # 快模型：正常 SSE
        self.send_response(200); self.send_header("Content-Type","text/event-stream")
        self.send_header("Connection","close"); self.end_headers()
        for p in ["我","是","快的"]:
            c = {"choices":[{"delta":{"content":p}}]}
            self.wfile.write(("data: "+json.dumps(c)+"\n\n").encode()); self.wfile.flush()
            time.sleep(0.02)
        self.wfile.write(b"data: [DONE]\n\n"); self.wfile.flush()

def serve(port=18981):
    s = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s

if __name__ == "__main__":
    serve(); print("slow mock on 18981")
