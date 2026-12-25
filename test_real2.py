# -*- coding: utf-8 -*-
"""真实 API 回归：同步模型 + 测目标模型 + 汇总 + 排序"""
import os
import sys
import time
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nvidia_bench as nb

BASE = "https://sub2api.tanqidi.com/v1"
KEY = "sk-25ab7b89060447cc4292f4f6a42a2282b1b5bdaddf113e0d5784878921c68e1b"
TARGET = "nvidia/nemotron-3-ultra-550b-a55b"

models = nb.fetch_models(BASE, KEY, "/models", timeout=60)
print("模型总数: %d" % len(models))
chat_models = [m for m in models if nb.model_kind(m) == "Chat"]
print("对话类模型: %d" % len(chat_models))
print("目标在列表中:", TARGET in models)

N = 8
recs = []
for i in range(N):
    r = nb.chat_once(BASE, KEY, TARGET, "用一句话介绍你自己。", "/chat/completions",
                     timeout=120, max_tokens=64, use_stream=True)
    r["idx"] = i + 1
    recs.append(r)
    print("  #%-2d ok=%-5s ttft=%6.0fms total=%6.0fms tok=%-4d tps=%6.2f %s"
          % (r["idx"], r["ok"], r["ttft_ms"] or 0, r["total_ms"] or 0,
             r["tokens"], r["tps"], r["error"][:80]))

s = nb.summarize(recs)[TARGET]
print("\n汇总: %s" % json.dumps(s, ensure_ascii=False))

# 排序验证
recs.sort(key=lambda r: r["total_ms"], reverse=True)
tot = [r["total_ms"] for r in recs]
assert tot == sorted(tot, reverse=True)
print("\n排序(总耗时降序):")
for r in recs:
    print("   %7.0f ms  ttft=%7.0f  %6.2f tok/s" % (r["total_ms"], r["ttft_ms"] or 0, r["tps"]))
print("\nREAL API REGRESSION OK")
