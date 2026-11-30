# -*- coding: utf-8 -*-
"""
回归测试：完整 GUI 链路（on_sync -> 后台线程 -> 队列 -> after 泵 -> UI）
这是之前漏测、导致"同步模型卡死+按钮灰掉"的那条路径。
"""
import os
import sys
import time
import threading
import tempfile
import shutil

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nvidia_bench as nb
from mock_server import serve

def main():

    # 测试隔离：配置重定向到临时目录，绝不污染真实 config.json
    _tmp_cfg = tempfile.mkdtemp(prefix="nvidia_bench_test_")
    nb.CONFIG_DIR = _tmp_cfg
    nb.CONFIG_FILE = os.path.join(_tmp_cfg, "config.json")

    srv = serve(18945)
    time.sleep(0.5)

    BASE = "http://127.0.0.1:18945"
    KEY = "sk-test"

    fails = []


    def check(name, cond, extra=""):
        print(("  PASS  " if cond else "  FAIL  ") + name + ("  " + str(extra) if extra else ""))
        if not cond:
            fails.append(name)


    def pump(app, seconds, stop_when=None):
        """真实驱动 Tk 事件循环，直到 stop_when() 为真或超时"""
        t0 = time.time()
        while time.time() - t0 < seconds:
            app.update()
            if stop_when and stop_when():
                return True
            time.sleep(0.02)
        return False


    print("=== GUI 链路测试：真实点击同步模型 ===")
    app = nb.BenchApp()
    app.v_base.set(BASE)
    app.v_auto_v1.set(True)
    app.v_key.set(KEY)
    app.update()

    app.on_sync()
    check("同步按钮已禁用", str(app.btn_sync.cget("state")) == "disabled", app.btn_sync.cget("state"))

    # 必须等"已同步"状态出现（models 可能来自缓存，不能作为同步完成的判据）
    ok = pump(app, 15, stop_when=lambda: "已同步" in app.lbl_status.cget("text"))
    check("模型同步完成(队列被泵排干)", ok, "status=%s" % app.lbl_status.cget("text"))
    check("拿到 5 个模型", len(app.models) == 5, app.models)
    check("按钮恢复可用", str(app.btn_sync.cget("state")) == "normal", app.btn_sync.cget("state"))
    check("左侧表格已渲染", len(app.tree_model.get_children()) == 5,
          len(app.tree_model.get_children()))
    check("状态栏显示已同步", "已同步" in app.lbl_status.cget("text"), app.lbl_status.cget("text"))

    print("=== 队列泵仍然存活（关键） ===")
    # 再放一条消息，若泵已死则不会被处理
    app._q.put(("models", ["probe-model"], None, None))
    ok2 = pump(app, 5, stop_when=lambda: app.models == ["probe-model"])
    check("队列泵在同步后仍存活", ok2, app.models)

    print("=== 完整测试链路：on_start -> rec -> done ===")
    app.models = nb.fetch_models(BASE, KEY)
    app.checked = set(app.models[:2])
    app.render_models()
    app.v_users.set("3")
    app.v_per_user.set("1")
    app.v_timeout.set("30")
    app.v_maxtok.set("32")
    app.v_stream.set(True)
    app.v_skip_ns.set(True)

    app.on_start()
    check("开始按钮已禁用", str(app.btn_start.cget("state")) == "disabled")
    check("停止按钮已启用", str(app.btn_stop.cget("state")) == "normal")

    ok3 = pump(app, 40, stop_when=lambda: not app.running and len(app.records) >= 6)
    check("测试跑完并收到 done", ok3, "running=%s records=%d" % (app.running, len(app.records)))
    check("记录数 = 2模型 x 3用户 x 1次", len(app.records) == 6, len(app.records))
    check("明细表格 6 行", len(app.tree_detail.get_children()) == 6,
          len(app.tree_detail.get_children()))
    check("汇总表格 2 行", len(app.tree_sum.get_children()) == 2,
          len(app.tree_sum.get_children()))
    check("开始按钮恢复可用", str(app.btn_start.cget("state")) == "normal")
    check("停止按钮已禁用", str(app.btn_stop.cget("state")) == "disabled")
    check("汇总有数据", len(app.summary) == 2, list(app.summary.keys()))
    check("状态栏显示完成", "完成" in app.lbl_status.cget("text"), app.lbl_status.cget("text"))

    print("=== 队列泵在测试后仍存活 ===")
    app._q.put(("models", ["probe2"], None, None))
    ok4 = pump(app, 5, stop_when=lambda: app.models == ["probe2"])
    check("队列泵在测试后仍存活", ok4, app.models)

    print("=== 同步失败路径不会卡死 ===")
    app.v_base.set("http://127.0.0.1:1")
    nb.messagebox.showerror = lambda *a, **k: None   # 屏蔽弹窗
    app.on_sync()
    ok5 = pump(app, 15, stop_when=lambda: "同步失败" in app.lbl_status.cget("text"))
    check("失败状态已显示", ok5, app.lbl_status.cget("text"))
    check("失败后按钮恢复可用", str(app.btn_sync.cget("state")) == "normal",
          app.btn_sync.cget("state"))

    print("=== 失败后仍能再次同步（不卡死） ===")
    app.v_base.set(BASE)
    app.on_sync()
    ok6 = pump(app, 15, stop_when=lambda: len(app.models) == 5)
    check("重试同步成功", ok6, len(app.models))
    check("重试后按钮可用", str(app.btn_sync.cget("state")) == "normal")

    try:
        app.destroy()
    except Exception:
        pass
    srv.shutdown()

    print()
    if fails:
        print("FAILED:", fails)
        sys.exit(1)
    print("ALL GUI TESTS PASSED")



if __name__ == "__main__":
    main()
