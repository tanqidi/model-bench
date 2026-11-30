# -*- coding: utf-8 -*-
"""用真实 sub2api 验证：同步模型 + 测指定模型"""
import os
import sys
import time
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nvidia_bench as nb

BASE = "https://sub2api.tanqidi.com/v1"
KEY = "sk-25ab7b89060447cc4292f4f6a42a2282b1b5bdaddf113e0d5784878921c68e1b"
TARGET = "nvidia/nemotron-3-ultra-550b-a55b"

print("=== 1) 同步模型 ===", flush=True)
t0 = time.time()
try:
    models = nb.fetch_models(BASE, KEY, "/models", timeout=60)
    print("同步耗时 %.2fs, 模型数: %d" % (time.time() - t0, len(models)), flush=True)
    for m in models:
        print("   -", m, flush=True)
except Exception as e:
    print("同步失败:", type(e).__name__, e, flush=True)
    models = []

if TARGET not in models:
    print("!! 目标模型不在返回列表中，尝试直接请求", flush=True)

print("\n=== 2) 测试目标模型: %s ===" % TARGET, flush=True)
N = 10
recs = []
for i in range(N):
    r = nb.chat_once(BASE, KEY, TARGET, "用一句话介绍你自己。", "/chat/completions",
                     timeout=120, max_tokens=64, use_stream=True)
    r["idx"] = i + 1
    recs.append(r)
    print("  #%-2d ok=%s ttft=%.0fms total=%.0fms tokens=%d tps=%.2f %s"
          % (r["idx"], r["ok"], r["ttft_ms"] or 0, r["total_ms"] or 0, r["tokens"],
             r["tps"], r["error"][:120]), flush=True)

print("\n=== 3) 汇总 ===", flush=True)
s = nb.summarize(recs)
for m, v in s.items():
    print(json.dumps(v, ensure_ascii=False, indent=2))

print("\n=== 4) 非流式对照 1 次 ===", flush=True)
r2 = nb.chat_once(BASE, KEY, TARGET, "用一句话介绍你自己。", "/chat/completions",
                  timeout=120, max_tokens=64, use_stream=False)
print("  ok=%s total=%.0fms tokens=%d tps=%.2f err=%s"
      % (r2["ok"], r2["total_ms"] or 0, r2["tokens"], r2["tps"], r2["error"][:200]), flush=True)
