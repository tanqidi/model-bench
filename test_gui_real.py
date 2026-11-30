# -*- coding: utf-8 -*-
"""真实 API 的 GUI 链路回归：走完整 UI 路径，不绕过任何环节"""
import os
import sys
import time
import tempfile
import shutil

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nvidia_bench as nb

def main():

    # 测试隔离：配置重定向到临时目录，绝不污染真实 config.json
    _tmp_cfg = tempfile.mkdtemp(prefix="nvidia_bench_real_")
    nb.CONFIG_DIR = _tmp_cfg
    nb.CONFIG_FILE = os.path.join(_tmp_cfg, "config.json")

    BASE = "https://sub2api.tanqidi.com/"
    KEY = "sk-25ab7b89060447cc4292f4f6a42a2282b1b5bdaddf113e0d5784878921c68e1b"
    TARGET = "nvidia/nemotron-3-ultra-550b-a55b"

    fails = []


    def check(name, cond, extra=""):
        print(("  PASS  " if cond else "  FAIL  ") + name + ("  " + str(extra) if extra else ""))
        if not cond:
            fails.append(name)


    def pump(app, seconds, stop_when=None):
        t0 = time.time()
        while time.time() - t0 < seconds:
            app.update()
            if stop_when and stop_when():
                return True
            time.sleep(0.02)
        return False


    print("=== 真实 API：UI 同步模型（地址带尾部斜杠） ===")
    app = nb.BenchApp()
    app.v_base.set(BASE)          # 故意带 /，且勾自动补 /v1
    app.v_auto_v1.set(True)
    app.v_key.set(KEY)
    app.update()

    app.on_sync()
    ok = pump(app, 60, stop_when=lambda: "已同步" in app.lbl_status.cget("text"))
    check("真实 API 同步成功", ok, "status=%s" % app.lbl_status.cget("text"))
    check("模型数量 > 20", len(app.models) > 20, len(app.models))
    check("按钮恢复可用", str(app.btn_sync.cget("state")) == "normal")
    check("表格已渲染", len(app.tree_model.get_children()) == len(app.models),
          "%d / %d" % (len(app.tree_model.get_children()), len(app.models)))
    check("目标模型在列表中", TARGET in app.models)

    print("=== 真实 API：UI 跑测试（1 模型 x 3 次） ===")
    app.checked = {TARGET}
    app.render_models()
    app.v_users.set("3")
    app.v_per_user.set("1")
    app.v_timeout.set("120")
    app.v_maxtok.set("64")
    app.v_stream.set(True)
    app.v_skip_ns.set(True)

    app.on_start()
    ok2 = pump(app, 120, stop_when=lambda: not app.running and len(app.records) >= 3)
    check("UI 测试跑完", ok2, "records=%d" % len(app.records))
    check("3 条记录", len(app.records) == 3, len(app.records))
    check("全部成功", all(r["ok"] for r in app.records),
          [r["error"][:60] for r in app.records if not r["ok"]])
    check("明细 3 行", len(app.tree_detail.get_children()) == 3)
    check("汇总 1 行", len(app.tree_sum.get_children()) == 1)
    check("汇总有耗时数据", app.summary and app.summary[TARGET]["avg_total"] > 0,
          app.summary.get(TARGET, {}).get("avg_total"))

    print("=== 真实 API：UI 排序 ===")
    app.apply_sort(app.tree_detail, "total", True)
    vals = [float(app.tree_detail.set(i, "total")) for i in app.tree_detail.get_children()]
    check("明细按耗时降序", vals == sorted(vals, reverse=True), vals)
    app.apply_sort(app.tree_sum, "avg", True)
    check("汇总按均耗时降序",
          [float(app.tree_sum.set(i, "avg")) for i in app.tree_sum.get_children()]
          == sorted([float(app.tree_sum.set(i, "avg")) for i in app.tree_sum.get_children()], reverse=True))

    for r in app.records:
        print("   ttft=%.0fms total=%.0fms tok=%d tps=%.2f"
              % (r["ttft_ms"] or 0, r["total_ms"] or 0, r["tokens"], r["tps"]))

    try:
        app.destroy()
    except Exception:
        pass
    print()
    if fails:
        print("FAILED:", fails)
        sys.exit(1)
    print("REAL GUI FLOW OK")



if __name__ == "__main__":
    main()
