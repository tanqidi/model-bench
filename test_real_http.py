
# -*- coding: utf-8 -*-
"""真实 API 回归：验证 http.client 实现 + 快速停止"""
import os, sys, time, json
sys.path.insert(0, r"C:\Users\17297\nvidia_bench")
import nvidia_bench as nb

BASE = "https://sub2api.tanqidi.com/v1"
KEY = "sk-25ab7b89060447cc4292f4f6a42a2282b1b5bdaddf113e0d5784878921c68e1b"
TARGET = "nvidia/nemotron-3-ultra-550b-a55b"

fails=[]
def check(n,c,e=""):
    print(("  PASS  " if c else "  FAIL  ")+n+("  "+str(e) if e else ""))
    if not c: fails.append(n)

# 1) 同步模型
models = nb.fetch_models(BASE, KEY)
check("同步模型", len(models) == 32, len(models))

# 2) 真实流式请求
r = nb.chat_once(BASE, KEY, TARGET, "用一句话介绍你自己。", timeout=120, use_stream=True)
print("  ", {k: r[k] for k in ("ok","ttft_ms","total_ms","tokens","tps","error")})
check("真实流式请求成功", r["ok"], r["error"][:100])
check("有首字延迟", r["ttft_ms"] is not None and r["ttft_ms"] > 0)
check("总耗时>首字", r["total_ms"] >= r["ttft_ms"])
check("有 token 数", r["tokens"] > 0)

# 3) 真实错误处理（不存在的模型 -> 404）
r2 = nb.chat_once(BASE, KEY, "not-a-real-model-xyz", "x", timeout=30, use_stream=True)
print("  ", r2["ok"], r2["error"][:120])
check("404 被正确捕获", not r2["ok"] and "404" in r2["error"], r2["error"][:80])

# 4) 真实错误处理（错 key -> 401）
r3 = nb.chat_once(BASE, "sk-wrong-key", TARGET, "x", timeout=30, use_stream=True)
print("  ", r3["ok"], r3["error"][:120])
check("401 被正确捕获", not r3["ok"] and "401" in r3["error"], r3["error"][:80])

# 5) 非流式仍正常
r4 = nb.chat_once(BASE, KEY, TARGET, "说一句话", timeout=60, use_stream=False)
check("非流式正常", r4["ok"], r4["error"][:80])

print()
if fails: print("FAILED:", fails); sys.exit(1)
print("REAL API REGRESSION OK")
