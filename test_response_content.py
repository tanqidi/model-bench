
# -*- coding: utf-8 -*-
"""验证响应内容捕获与弹窗显示"""
import os, sys, time, tempfile, shutil
sys.path.insert(0, r"C:\Users\17297\nvidia_bench")
import tkinter as tk
import nvidia_bench as nb
from mock_server import serve

def main():

    _tmp = tempfile.mkdtemp(prefix="nvidia_bench_resp_")
    nb.CONFIG_DIR = _tmp; nb.CONFIG_FILE = os.path.join(_tmp, "config.json")
    srv = serve(18995); time.sleep(0.5)

    fails=[]
    def check(n,c,e=""):
        print(("  PASS  " if c else "  FAIL  ")+n+("  "+str(e) if e else ""))
        if not c: fails.append(n)

    def pump(app, seconds, stop_when=None):
        t0=time.time()
        while time.time()-t0<seconds:
            app.update()
            if stop_when and stop_when(): return True
            time.sleep(0.01)
        return False

    print("=== A. chat_once 返回响应内容 ===")
    r = nb.chat_once("http://127.0.0.1:18995/v1", "sk-test", "nvidia/llama-3.1-nemotron-70b-instruct",
                      "测试", timeout=30, use_stream=True)
    check("请求成功", r["ok"], r.get("error"))
    check("返回 response 字段", "response" in r)
    check("响应内容非空", bool(r.get("response")), repr(r.get("response"))[:80])
    check("响应内容是模型实际输出", "测试" in r.get("response", "") or "回答" in r.get("response",""),
          r.get("response"))
    r2 = nb.chat_once("http://127.0.0.1:18995/v1", "sk-test", "nvidia/llama-3.1-nemotron-70b-instruct",
                       "测试", timeout=30, use_stream=False)
    check("非流式也有响应内容", bool(r2.get("response")), repr(r2.get("response"))[:80])
    r3 = nb.chat_once("http://127.0.0.1:18995/v1", "sk-test", "bad-model", "x", timeout=30, use_stream=True)
    check("失败时 response 为空串", r3.get("response") == "", repr(r3.get("response")))

    print("=== B. GUI 记录保存响应 ===")
    app = nb.BenchApp()
    app.v_base.set("http://127.0.0.1:18995"); app.v_auto_v1.set(True); app.v_key.set("sk-test")
    app.models = nb.fetch_models("http://127.0.0.1:18995/v1", "sk-test")
    app.checked = {app.models[0]}; app.render_models()
    app.v_users.set("2"); app.v_per_user.set("2")
    app.v_timeout.set("30"); app.v_maxtok.set("16"); app.v_stream.set(True)
    app.update()
    app.on_start()
    ok = pump(app, 30, stop_when=lambda: not app.running and len(app.records) >= 4)
    check("跑完 4 条", ok and len(app.records) == 4, len(app.records))
    check("每条记录都有响应", all(r.get("response") for r in app.records),
          [r.get("response") for r in app.records][:1])

    print("=== C. 明细表响应预览列 ===")
    vals = [app.tree_detail.set(i, "response") for i in app.tree_detail.get_children()]
    check("响应预览列有内容", all(vals), vals[:2])
    check("预览已截断", all(len(v) <= 63 for v in vals), [len(v) for v in vals])
    print("   预览示例:", vals[0][:60])

    print("=== D. 详情弹窗显示响应 ===")
    class FakeEvent:
        x = 10; y = 10
    # 直接调用 on_detail_dbl，用第一行的位置
    row = app.tree_detail.get_children()[0]
    bbox = app.tree_detail.bbox(row)
    check("能定位到行位置", bbox and bbox[1] >= 0, bbox)
    ev = FakeEvent(); ev.y = bbox[1] + 2
    app.on_detail_dbl(ev)
    app.update()
    tops = []
    def find_tops(w):
        for c in w.winfo_children():
            if isinstance(c, tk.Toplevel):
                tops.append(c)
            find_tops(c)
    find_tops(app)
    check("弹窗已打开", len(tops) == 1, len(tops))
    if tops:
        win = tops[0]
        texts = []
        def collect(w):
            for c in w.winfo_children():
                if isinstance(c, tk.Text):
                    texts.append(c.get("1.0", "end").strip())
                collect(c)
        collect(win)
        check("弹窗有 3 个文本区(信息/提示词/响应)", len(texts) == 3, len(texts))
        if len(texts) == 3:
            check("信息区含模型名", "模型" in texts[0], texts[0][:40])
            check("提示词区有内容", len(texts[1]) > 0, texts[1][:40])
            check("响应区有实际内容", len(texts[2]) > 0 and texts[2] != "(本次请求没有返回内容)",
                  texts[2][:60])
            check("响应区内容与记录一致",
                  app.records[0]["response"].strip()[:40] in texts[2], texts[2][:60])
        # 按钮
        btns = []
        def collect_b(w):
            for c in w.winfo_children():
                if isinstance(c, nb.ttk.Button):
                    btns.append(c.cget("text"))
                collect_b(c)
        collect_b(win)
        check("有复制按钮", any("复制" in b for b in btns), btns)
        win.destroy()
        app.update()

    print("=== E. 复制到剪贴板 ===")
    app.copy_to_clipboard("测试内容XYZ")
    app.update()
    check("剪贴板内容正确", app.clipboard_get() == "测试内容XYZ", app.clipboard_get())

    print("=== F. 排序字段含提示词/响应 ===")
    check("排序可选响应", "response" in [v for _, v in app.SORT_OPTIONS],
          [v for _, v in app.SORT_OPTIONS])
    app.apply_sort(app.tree_detail, "response", False)
    check("按响应排序不报错", True)

    try:
        app.destroy()
    except Exception:
        pass; srv.shutdown(); shutil.rmtree(_tmp, ignore_errors=True)
    print()
    if fails: print("FAILED:", fails); sys.exit(1)
    print("RESPONSE CONTENT TESTS PASSED")



if __name__ == "__main__":
    main()
