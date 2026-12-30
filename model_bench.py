# -*- coding: utf-8 -*-
"""
模型测速工具（支持各类 OpenAI 兼容模型网关 / NVIDIA Build Key）
- 同步模型、勾选模型、批量测试、结果排序、导出 CSV
GUI: tkinter (标准库) + urllib (标准库)，打包体积小，无需额外依赖
"""
import os
import re
import sys
import csv
import json
import base64
import time
import threading
import queue
import statistics
import urllib.request
import urllib.error
import urllib.parse
import http.client
import ssl
import socket
import random
import shutil
import tkinter as tk
from tkinter import ttk, filedialog, font as tkfont
from concurrent.futures import ThreadPoolExecutor, as_completed, wait, FIRST_COMPLETED

# 网络层错误可读化（把 getaddrinfo failed 之类翻译成人话）
try:
    import neterr as NE
except Exception:
    NE = None

# API 格式适配（Chat Completions / Responses API）
try:
    import apiformat as AF
except Exception:
    AF = None

# 请求重放器核心（Burp Replayer 式）
try:
    import replayer as RP
except Exception:      # 打包/路径异常时不阻塞主功能
    RP = None
try:
    from replayer_ui import ReplayerPanel
except Exception:
    ReplayerPanel = None

try:
    import ctypes
except Exception:
    ctypes = None

# --------------------------------------------------------------------------- #
# 文档目录 & 配置路径
#
# 必须定义在 _load_i18n() 调用之前 —— i18n 加载也要用到文档目录。
# --------------------------------------------------------------------------- #
def _documents_dir():
    """用户的「文档」目录。

    优先用系统已知文件夹（文档库），取不到再用 USERPROFILE\\Documents。
    文档库可能被 OneDrive 重定向（如 C:\\Users\\xxx\\OneDrive\\Documents），
    SHGetKnownFolder 拿到的才是用户实际看到的那个「文档」。
    """
    try:
        import ctypes
        from ctypes import wintypes
        # FOLDERID_Documents = {7D49D726-3C21-470D-A315-B165F12C2942}
        clsid = (ctypes.c_char * 16).from_buffer_copy(bytes.fromhex(
            "26D7497D213C0D47A315B165F12C2942"))
        path = ctypes.create_unicode_buffer(260)
        # SHGetKnownFolderPathW: 第三个参数 0x40 = 不存在则创建
        hr = ctypes.windll.shell32.SHGetKnownFolderPathW(
            clsid, 0x40, None, ctypes.byref(path))
        if hr == 0 and path.value:
            return path.value
    except Exception:
        pass
    fallback = os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")),
                            "Documents")
    return fallback


# 配置文件唯一存放位置：「文档\\model-bench」。
#
# 一切以文档目录为准：EXE 复制到哪、旁边有没有旧 config.json，
# 都不影响配置。这里不做任何「从 EXE 旁边迁移旧配置」的事 ——
# 文档目录没有就是没有，打开就是空界面，由用户自己填。
CONFIG_DIR = os.path.join(_documents_dir(), "model-bench")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")


# --------------------------------------------------------------------------- #
# i18n
#
# 界面文字统一走 _T("中文原文")，按当前语言返回对应文案。
# 翻译表查找顺序（和 config.json 一样，一切以文档目录为准）：
#   1. 「文档\model-bench\i18n_<lang>.json」 —— 用户可编辑的翻译表
#   2. EXE 内嵌副本（PyInstaller 打包时塞进去的） —— 兜底，保证任何环境都有英文
# 首次启动弹语言选择，选择结果存进 config.json。
# --------------------------------------------------------------------------- #
_LANG = "zh"            # 当前语言
_TRANSLATIONS = {}      # {lang: {zh_text: lang_text}}


def _embedded_i18n(lang):
    """从 PyInstaller 包内读取内嵌的翻译表（打包时的兜底副本）。"""
    try:
        import sys as _s
        meipass = getattr(_s, "_MEIPASS", None)
        if meipass:
            path = os.path.join(meipass, "i18n_%s.json" % lang)
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8-sig") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    return data
    except Exception:
        pass
    return None


def _load_i18n():
    """载入翻译表：文档目录 > EXE 内嵌副本 > 脚本自身目录。

    查找顺序（一切以文档目录为准）：
      1. 「文档\\model-bench\\i18n_<lang>.json」 —— 用户可编辑的翻译表
      2. EXE 内嵌副本（PyInstaller 打包时塞进去的）—— 打包后兜底
      3. 脚本自身所在目录 —— 仅源码运行（未打包）时兜底，
         保证开发者直接跑 .py 时翻译表也能加载。
    """
    global _TRANSLATIONS
    _TRANSLATIONS = {"zh": {}, "en": {}}
    doc_dir = os.path.join(_documents_dir(), "model-bench")
    # 第三层兜底：源码运行时用脚本所在目录（打包后无 _MEIPASS 也不会走到这）
    try:
        src_dir = os.path.dirname(os.path.abspath(__file__))
    except Exception:
        src_dir = None
    for lang in ("zh", "en"):
        table = None
        path = os.path.join(doc_dir, "i18n_%s.json" % lang)
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8-sig") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    table = data
        except Exception:
            table = None
        if table is None:
            table = _embedded_i18n(lang)
        if table is None and src_dir:
            path = os.path.join(src_dir, "i18n_%s.json" % lang)
            try:
                if os.path.exists(path):
                    with open(path, "r", encoding="utf-8-sig") as f:
                        data = json.load(f)
                    if isinstance(data, dict):
                        table = data
            except Exception:
                table = None
        if table is not None:
            _TRANSLATIONS[lang] = table


def set_lang(lang):
    """切换语言：zh / en"""
    global _LANG
    _LANG = lang if lang in ("zh", "en") else "zh"
    return _LANG


def get_lang():
    return _LANG


def tr(text):
    """翻译：输入中文原文，返回当前语言的文案。"""
    if not text:
        return text
    if _LANG == "zh":
        return text
    table = _TRANSLATIONS.get("en") or {}
    return table.get(text, text)


def _T(text):
    """tr() 的短别名，方便在代码里大量使用。"""
    return tr(text)


def _btn_w(text, minimum=0):
    """ttk.Button 的 width：按当前语言文案长度算，避免英文比中文长被截断。"""
    return max(int(minimum or 0), len(str(text or "")) + 2)


_load_i18n()


def _dialog(parent, title, message, buttons, default=None, escape=None):
    """i18n 模态对话框（按钮文字走 _T，不跟随系统语言）。

    buttons: [(key, text), ...]，按从左到右的顺序给出。
    返回被点击按钮的 key；按 Esc / 关闭窗口返回 escape。
    """
    root = parent
    if root is None:
        try:
            root = tk._default_root
        except Exception:
            root = None
    dlg = tk.Toplevel(root) if root is not None else tk.Tk()
    dlg.withdraw()
    dlg.title(title)
    dlg.resizable(False, False)
    # 父窗口可见时才设为 transient；父窗口隐藏到托盘或最小化时，
    # transient 弹窗会跟着藏起来（用户看不到，却仍在 grab/等待），
    # 这里退化成独立窗口居中弹出，至少保证用户能看到。
    root_shown = False
    if root is not None:
        try:
            root_shown = bool(root.winfo_viewable()) and root.state() in ("normal", "zoomed")
        except Exception:
            root_shown = False
    if root is not None and root_shown:
        try:
            dlg.transient(root)
        except Exception:
            pass

    result = {"key": escape}
    body = ttk.Frame(dlg, padding=(22, 20, 22, 16))
    body.pack(fill="both", expand=True)
    ttk.Label(body, text=message, justify="left",
              wraplength=580).pack(anchor="w")

    def pick(key):
        result["key"] = key
        try:
            dlg.grab_release()
        except Exception:
            pass
        try:
            dlg.destroy()
        except Exception:
            pass

    bar = ttk.Frame(body)
    bar.pack(fill="x", pady=(18, 0))
    # 从右往左 pack，保证界面顺序与 buttons 一致（第一个在最左）
    for key, text in reversed(list(buttons)):
        ttk.Button(bar, text=text, width=12,
                   command=lambda k=key: pick(k)).pack(side="right", padx=(10, 0))

    dlg.protocol("WM_DELETE_WINDOW", lambda: pick(escape))
    dlg.bind("<Escape>", lambda e: pick(escape))
    enter_key = default if default is not None else buttons[0][0]
    dlg.bind("<Return>", lambda e: pick(enter_key))

    dlg.update_idletasks()
    w, h = dlg.winfo_reqwidth(), dlg.winfo_reqheight()
    try:
        if root is not None and root_shown:
            rx, ry = root.winfo_rootx(), root.winfo_rooty()
            rw, rh = root.winfo_width(), root.winfo_height()
            x = rx + max(0, (rw - w) // 2)
            y = ry + max(0, (rh - h) // 2)
        else:
            x = max(0, (dlg.winfo_screenwidth() - w) // 2)
            y = max(0, (dlg.winfo_screenheight() - h) // 2)
    except Exception:
        x = y = 80
    try:
        sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
        x = max(0, min(x, sw - w))
        y = max(0, min(y, sh - h))
    except Exception:
        pass
    dlg.geometry("%dx%d+%d+%d" % (w, h, x, y))
    dlg.deiconify()
    dlg.lift()
    try:
        dlg.grab_set()
    except Exception:
        pass
    dlg.wait_window()
    return result["key"]


def _alert(parent, title, message):
    """信息/警告/错误提示框：单按钮「确定 / OK」，按钮文字走 i18n。"""
    _dialog(parent, title, message, [("ok", _T("确定"))],
            default="ok", escape="ok")


def choose_language(parent=None):
    """首次启动时的语言选择对话框。返回 "zh" / "en" / None(取消)。"""
    dlg = tk.Toplevel(parent)
    dlg.title("Language / \u8bed\u8a00")
    dlg.resizable(False, False)
    dlg.transient(parent)

    result = {"lang": None}

    body = ttk.Frame(dlg, padding=22)
    body.pack(fill="both", expand=True)

    ttk.Label(body, text="\u9009\u62e9\u8bed\u8a00  /  Choose your language",
              font=("Microsoft YaHei UI", 12, "bold")).pack(pady=(0, 16))

    def pick(lang):
        result["lang"] = lang
        dlg.destroy()

    btns = ttk.Frame(body)
    btns.pack(pady=6)
    ttk.Button(btns, text="\u7b80\u4f53\u4e2d\u6587", width=16,
               command=lambda: pick("zh")).pack(side="left", padx=8)
    ttk.Button(btns, text="English", width=16,
               command=lambda: pick("en")).pack(side="left", padx=8)

    ttk.Label(body, text="\u53ef\u4ee5\u4ee5\u540e\u5728 config.json \u91cc\u4fee\u6539",
              foreground="#888", font=("Microsoft YaHei UI", 9)).pack(pady=(10, 0))

    dlg.protocol("WM_DELETE_WINDOW", dlg.destroy)
    dlg.bind("<Escape>", lambda e: dlg.destroy())
    dlg.bind("<Return>", lambda e: pick("zh"))

    # 居中
    try:
        dlg.update_idletasks()
        w = dlg.winfo_reqwidth()
        h = dlg.winfo_reqheight()
        if parent is not None:
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
        else:
            px, py, pw, ph = 0, 0, 0, 0
        x = px + (pw - w) // 2
        y = py + (ph - h) // 2
        sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
        x = max(0, min(x, sw - w))
        y = max(0, min(y, sh - h))
        dlg.geometry("%dx%d+%d+%d" % (w, h, x, y))
    except Exception:
        pass

    dlg.grab_set()
    dlg.wait_window()
    return result["lang"]

APP_NAME = "\u6a21\u578b\u6d4b\u901f\u5de5\u5177"          # 模型测速工具
APP_NAME_EN = "Model Bench"


class HttpStatusError(Exception):
    """HTTP 非 2xx 状态（http.client 不会自动抛异常，需要自己处理）"""

    def __init__(self, status, reason, body=""):
        self.status = status
        self.reason = reason
        self.body = body
        super().__init__("HTTP %s %s" % (status, reason))

    def read(self):
        return self.body.encode("utf-8", "replace")


def _find_socket(obj):
    """从各种 HTTP 对象里挖出底层 socket（urllib response / http.client connection）"""
    candidates = [
        ("sock",),                     # http.client.HTTPConnection.sock
        ("fp", "raw", "_sock"),        # urllib response
        ("fp", "_sock"),
        ("_sock",),
        ("fp", "raw"),
        ("fp",),
    ]
    for path in candidates:
        cur = obj
        try:
            for part in path:
                cur = getattr(cur, part)
            if cur is not None and hasattr(cur, "shutdown"):
                return cur
        except Exception:
            continue
    return None


class RequestRegistry:
    """跟踪进行中的 HTTP 响应，用于「停止」时立刻掐断连接。

    不这么做的话，点停止后每个在途请求都要跑完或等到超时（可能上百秒），
    因为 ThreadPoolExecutor 退出时会 shutdown(wait=True)。
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._items = set()

    def add(self, item):
        if item is None:
            return
        with self._lock:
            self._items.add(item)

    def discard(self, item):
        with self._lock:
            self._items.discard(item)

    def close_all(self):
        """关闭所有在途连接，返回被关闭的数量"""
        with self._lock:
            items = list(self._items)
            self._items.clear()
        n = 0
        for it in items:
            try:
                # 先 shutdown(SHUT_RDWR) 才能唤醒阻塞中的 recv
                sock = _find_socket(it)
                if sock is not None:
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except Exception:
                        pass
                try:
                    it.close()
                except Exception:
                    pass
                n += 1
            except Exception:
                pass
        return n

    def count(self):
        with self._lock:
            return len(self._items)


# 全局注册表：chat_once 用它登记在途连接
ACTIVE_REQUESTS = RequestRegistry()


# 并发上限：超过这个数就排队，避免把 UI 拖死。
#
# 实测（100 并发、3000 请求、150ms 模拟延迟）：
#   线程  8 -> 用时 58.2s，UI 最大延迟 0.79s
#   线程 16 -> 用时 29.4s，UI 最大延迟 0.39s
#   线程 24 -> 用时 19.7s，UI 最大延迟 0.20s
#   线程 32 -> 用时 15.0s，UI 最大延迟 0.26s   <- 最快且不卡，取这个值
#   线程 64 -> UI 最大延迟 2.0s（界面明显卡顿）
#   线程100 -> 真实 API 下 UI 冻结 26 秒
#
# 原因：Python 的 GIL。线程越多，主线程越难抢到 GIL，界面就被饿死。
# 注意：这不是 Treeview 慢 —— 实测插入 2000 行只要 0.03 秒。
#
# 现在压测跑在独立子进程里，主进程只负责画界面，
# 所以并发上限放宽到 100 —— 由用户自己定，但不超过 100。
MAX_CONCURRENCY = 100

# 明细表格最多显示多少行（内存里仍保留全部记录用于汇总统计）
#
# 实测：Tk 绘制 Treeview 的开销随行数增长，5000 行时一次 update()
# 可能要 0.3 秒以上；2000 行时几乎无感。
# 这里取 2000 行作为显示上限，超出的记录仍完整保存在内存里，
# 汇总统计和 CSV 导出都包含全部数据。
MAX_DISPLAY_ROWS = 1000

CHECK_ON = "☑"
CHECK_OFF = "☐"


# --------------------------------------------------------------------------- #
# 核心逻辑（可独立测试）
# --------------------------------------------------------------------------- #
def _url_before_query(url: str) -> str:
    """去掉 ?query / #fragment，只留下 协议+主机+路径 部分。"""
    cut = len(url)
    for sep in ("?", "#"):
        i = url.find(sep)
        if 0 <= i < cut:
            cut = i
    return url[:cut]


def _ends_with_v1(url: str) -> bool:
    """地址路径是否已经以 /v1 结尾（忽略大小写、末尾斜杠、query/fragment）。"""
    path = _url_before_query((url or "").strip()).rstrip("/").lower()
    return path.endswith("/v1")


def _append_v1(url: str) -> str:
    """在路径末尾补 /v1；如果带 ?query / #fragment 就插在它们前面。"""
    cut = len(url)
    for sep in ("?", "#"):
        i = url.find(sep)
        if 0 <= i < cut:
            cut = i
    return url[:cut].rstrip("/") + "/v1" + url[cut:]


def normalize_base(url: str, auto_v1: bool) -> str:
    url = (url or "").strip().rstrip("/")
    if not url:
        raise ValueError(_T("请填写模型地址"))
    # 幂等：已经带 /v1 的地址（含 /v1/、/V1、带 query）无论是否勾选都不会再补一次
    if auto_v1 and not _ends_with_v1(url):
        url = _append_v1(url)
    return url


# --------------------------------------------------------------------------- #
# 代理支持
#
# 全部请求（同步模型 / 压测）都走这里配置的代理，方便抓包排查。
# 格式：http://172.31.0.1:8080  （也支持 https:// 和 socks5://）
# 留空 = 不走代理。
# --------------------------------------------------------------------------- #
PROXY_URL = ""            # 全局代理地址（模块级，子进程也读这个值）
PROXY_ENABLED = False     # 是否启用
IGNORE_SSL = False        # 是否忽略 SSL 证书校验错误（抓包用中间人代理时需要）


def set_proxy(proxy_url, ignore_ssl=None):
    """设置全局代理。proxy_url 为空表示关闭代理。

    ignore_ssl=True 时不校验服务器证书（抓包代理/自签证书场景）。
    """
    global PROXY_URL, PROXY_ENABLED, IGNORE_SSL
    proxy_url = (proxy_url or "").strip()
    PROXY_URL = proxy_url
    PROXY_ENABLED = bool(proxy_url)
    if ignore_ssl is not None:
        IGNORE_SSL = bool(ignore_ssl)
    return PROXY_ENABLED


def set_ignore_ssl(flag):
    global IGNORE_SSL
    IGNORE_SSL = bool(flag)
    return IGNORE_SSL


def _ssl_context():
    """构造 SSL context。

    - IGNORE_SSL=True 时不校验证书（抓包代理/自签证书场景）
    - 强制 ALPN 只协商 http/1.1：
      抓包代理（Burp/mitmproxy 等）默认会用 HTTP/2 和上游通信，
      而 Python 的 http.client 只支持 HTTP/1.1，会报
      "UnknownProtocol: HTTP/2"。把 ALPN 限制成 http/1.1 即可。
    """
    ctx = ssl.create_default_context()
    try:
        ctx.set_alpn_protocols(["http/1.1"])
    except Exception:
        pass
    if IGNORE_SSL:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


def get_proxy():
    return PROXY_URL if PROXY_ENABLED else ""


# ---------------- 开机自启动（当前用户注册表 Run 项） ----------------
_AUTOSTART_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_AUTOSTART_NAME = "ModelBench"


def _autostart_command():
    """生成开机自启动要执行的命令行（带引号，兼容空格路径）。"""
    if getattr(sys, "frozen", False):
        return '"%s"' % sys.executable
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.exists(pyw):
        exe = pyw
    script = os.path.abspath(__file__) if "__file__" in globals() else os.path.abspath(sys.argv[0])
    return '"%s" "%s"' % (exe, script)


def get_autostart():
    """读取当前用户的开机自启动状态，返回 (是否已启用, 注册的命令)。"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _AUTOSTART_KEY, 0, winreg.KEY_READ) as k:
            value, _ = winreg.QueryValueEx(k, _AUTOSTART_NAME)
            return True, str(value)
    except Exception:
        return False, ""


def set_autostart(enable):
    """写入或移除当前用户的开机自启动项，返回 (是否成功, 错误信息)。"""
    try:
        import winreg
        if enable:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _AUTOSTART_KEY, 0,
                                winreg.KEY_SET_VALUE) as k:
                winreg.SetValueEx(k, _AUTOSTART_NAME, 0, winreg.REG_SZ, _autostart_command())
        else:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _AUTOSTART_KEY, 0,
                                    winreg.KEY_SET_VALUE) as k:
                    winreg.DeleteValue(k, _AUTOSTART_NAME)
            except FileNotFoundError:
                pass
        return True, ""
    except Exception as e:
        return False, str(e)


def _proxy_opener():
    """返回一个走代理的 urllib opener（未启用代理时返回 None）。"""
    if not (PROXY_ENABLED and PROXY_URL):
        return None
    proxy = PROXY_URL
    if "://" not in proxy:
        proxy = "http://" + proxy
    handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy})]
    if IGNORE_SSL:
        # 抓包代理/自签证书时不做证书校验
        handlers.append(urllib.request.HTTPSHandler(context=_ssl_context()))
    opener = urllib.request.build_opener(*handlers)
    return opener


def _connect_via_proxy(url, body, headers, timeout):
    """通过 HTTP 代理建立连接（返回 http.client 连接对象）。

    HTTPS 目标用 http.client 原生的 CONNECT 隧道支持：
    HTTPSConnection(代理) + set_tunnel(目标) —— 由 http.client 自己完成
    CONNECT 握手和后续的 TLS 协商，状态机不会错乱。

    （早先的写法是手工 wrap_socket 替换 conn.sock，那会绕过 http.client
      的状态机，导致 TLS 握手超时或明文/密文混发。）
    """
    parts = urllib.parse.urlsplit(url)
    target_host = parts.hostname
    target_port = parts.port or (443 if parts.scheme == "https" else 80)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query

    pparts = urllib.parse.urlsplit(PROXY_URL if "://" in PROXY_URL
                                   else "http://" + PROXY_URL)
    proxy_host = pparts.hostname
    proxy_port = pparts.port or (443 if pparts.scheme == "https" else 80)

    if parts.scheme == "https":
        # HTTPS over proxy：手工做 CONNECT 隧道。
        #
        # 不用 http.client 的 set_tunnel()：它要求 CONNECT 响应严格是
        # HTTP/1.1 且解析方式很挑，抓包代理返回的响应头会让它误判成
        # "UnknownProtocol: HTTP/2"。这里自己发 CONNECT、自己读响应，
        # 再把 socket 交给 http.client 用，最稳。
        raw_sock = socket.create_connection((proxy_host, proxy_port), timeout=timeout)
        raw_sock.settimeout(timeout)
        try:
            connect_req = (
                "CONNECT %s:%d HTTP/1.1\r\n"
                "Host: %s:%d\r\n"
                "Proxy-Connection: keep-alive\r\n"
                "\r\n" % (target_host, target_port, target_host, target_port)
            )
            raw_sock.sendall(connect_req.encode("latin-1"))
            # 读 CONNECT 响应头（到 \r\n\r\n 为止）
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = raw_sock.recv(4096)
                if not chunk:
                    raise RuntimeError(_T("代理 CONNECT 时连接被关闭"))
                head += chunk
            status_line = head.split(b"\r\n", 1)[0].decode("latin-1", "replace")
            if " 200 " not in status_line:
                raise RuntimeError(_T("代理 CONNECT 失败: %s") % status_line)
        except Exception:
            try:
                raw_sock.close()
            except Exception:
                pass
            raise

        # 在隧道里做 TLS 握手
        try:
            ctx = _ssl_context()
            tls_sock = ctx.wrap_socket(raw_sock, server_hostname=target_host)
        except Exception:
            try:
                raw_sock.close()
            except Exception:
                pass
            raise

        # 交给 http.client 继续用（它只需要一个已连接的 socket）
        conn = http.client.HTTPSConnection(target_host, target_port, timeout=timeout,
                                           context=ctx)
        conn.sock = tls_sock
        ACTIVE_REQUESTS.add(conn)
        try:
            conn.request("POST", path, body=body, headers=headers)
        except Exception:
            ACTIVE_REQUESTS.discard(conn)
            try:
                conn.close()
            except Exception:
                pass
            raise
        return conn

    # HTTP over proxy：请求行用绝对 URI
    conn = http.client.HTTPConnection(proxy_host, proxy_port, timeout=timeout)
    conn.connect()
    ACTIVE_REQUESTS.add(conn)
    absolute = "http://%s:%d%s" % (target_host, target_port, path)
    try:
        h = dict(headers)
        h["Host"] = "%s:%d" % (target_host, target_port)
        conn.request("POST", absolute, body=body, headers=h)
    except Exception:
        ACTIVE_REQUESTS.discard(conn)
        try:
            conn.close()
        except Exception:
            pass
        raise
    return conn


# --------------------------------------------------------------------------- #
# HTTP/2 支持
#
# 抓包代理（Burp 等）对流式响应会用 HTTP/2 转发给上游，返回的响应首行是
# "HTTP/2 200"，而 Python 的 http.client 只认 HTTP/1.1，会抛
# UnknownProtocol: HTTP/2。
#
# 这里用纯 Python 的 h2 库补上 HTTP/2 的支持：如果响应是 h2，就用 h2
# 解析帧并把 DATA 帧的内容当 SSE 数据读出来。
# --------------------------------------------------------------------------- #
H2_AVAILABLE = False
try:
    import h2.connection
    import h2.events
    H2_AVAILABLE = True
except Exception:
    H2_AVAILABLE = False


class _H2Response(object):
    """极简 HTTP/2 响应读取器，接口和 http.client 的响应类似。"""

    def __init__(self, conn, sock, h2_conn):
        self._conn = conn
        self._sock = sock
        self._h2 = h2_conn
        self.status = 0
        self.reason = ""
        self.headers = {}
        self._buf = b""
        self._done = False

    def read(self, amt=None):
        """读取响应体（会阻塞直到收到 DATA 帧或流结束）"""
        while not self._done:
            try:
                data = self._sock.recv(65536)
            except Exception:
                self._done = True
                break
            if not data:
                self._done = True
                break
            for event in self._h2.receive_data(data):
                if isinstance(event, h2.events.ResponseReceived):
                    headers = getattr(event, "headers", None)
                    if headers is not None:
                        self.status = int(getattr(event, "status_code", 0) or 0)
                        self.reason = ""
                        self.headers = {k.decode("latin-1"): v.decode("latin-1")
                                        for k, v in headers}
                elif isinstance(event, h2.events.DataReceived):
                    self._buf += event.data
                    self._h2.acknowledge_received_data(
                        event.flow_controlled_length, event.stream_id)
                elif isinstance(event, h2.events.StreamEnded):
                    self._done = True
                elif isinstance(event, h2.events.StreamReset):
                    self._done = True
                elif isinstance(event, h2.events.ConnectionTerminated):
                    self._done = True
            if amt is None:
                # 读全部
                if self._done:
                    break
                if self._buf:
                    out = self._buf
                    self._buf = b""
                    return out
        out = self._buf
        self._buf = b""
        return out

    def readline(self):
        """按行读（http.client 的接口，SSE 需要）"""
        while b"\n" not in self._buf:
            chunk = self.read(4096)
            if not chunk:
                if self._buf:
                    out = self._buf
                    self._buf = b""
                    return out
                return b""
            self._buf += chunk
        idx = self._buf.find(b"\n")
        line = self._buf[:idx + 1]
        self._buf = self._buf[idx + 1:]
        return line

    def close(self):
        try:
            self._sock.close()
        except Exception:
            pass


class _AdaptiveConn(object):
    """自适应连接：先按 HTTP/1.1 发，检测到响应是 HTTP/2 就改用 h2 重发。

    抓包代理（Burp 等）对流式响应会用 HTTP/2 转发，返回首行是 "HTTP/2 200"，
    http.client 会直接抛 UnknownProtocol: HTTP/2。这里做一次探测重试。
    """

    def __init__(self, url, body, headers, timeout):
        self.url = url
        self.body = body
        self.headers = headers
        self.timeout = timeout
        self._resp = None
        self._h2_resp = None
        self._raw = None

    def _build_http1(self):
        """按 HTTP/1.1 建连并发请求，返回原始连接"""
        if PROXY_ENABLED and PROXY_URL:
            return _connect_via_proxy(self.url, self.body, self.headers, self.timeout)
        parts = urllib.parse.urlsplit(self.url)
        host = parts.hostname
        port = parts.port
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        if parts.scheme == "https":
            conn = http.client.HTTPSConnection(host, port, timeout=self.timeout,
                                               context=_ssl_context())
        else:
            conn = http.client.HTTPConnection(host, port, timeout=self.timeout)
        conn.connect()
        ACTIVE_REQUESTS.add(conn)
        try:
            conn.request("POST", path, body=self.body, headers=self.headers)
        except Exception:
            ACTIVE_REQUESTS.discard(conn)
            try:
                conn.close()
            except Exception:
                pass
            raise
        return conn

    def getresponse(self):
        if self._resp is not None:
            return self._resp
        if self._h2_resp is not None:
            return self._h2_resp

        conn = self._build_http1()
        self._raw = conn
        try:
            resp = conn.getresponse()
        except Exception as e:
            # http.client 遇到 HTTP/2 首行会抛 UnknownProtocol
            if "HTTP/2" in str(e) or "UnknownProtocol" in str(e):
                try:
                    conn.close()
                except Exception:
                    pass
                ACTIVE_REQUESTS.discard(conn)
                if H2_AVAILABLE:
                    self._h2_resp = _h2_request(self.url, self.body,
                                                self.headers, self.timeout)
                    return self._h2_resp
            raise

        # 有些实现不抛异常，但首行是 HTTP/2
        try:
            version = getattr(resp, "version", 11)
            if version == 20:
                try:
                    conn.close()
                except Exception:
                    pass
                ACTIVE_REQUESTS.discard(conn)
                if H2_AVAILABLE:
                    self._h2_resp = _h2_request(self.url, self.body,
                                                self.headers, self.timeout)
                    return self._h2_resp
        except Exception:
            pass

        self._resp = resp
        return resp

    def close(self):
        try:
            if self._raw is not None:
                ACTIVE_REQUESTS.discard(self._raw)
                self._raw.close()
        except Exception:
            pass
        try:
            if self._h2_resp is not None:
                self._h2_resp.close()
        except Exception:
            pass


def _h2_request(url, body, headers, timeout):
    """用 HTTP/2 发一次请求（走代理隧道），返回 _H2Response。

    流程：CONNECT 隧道 -> TLS 握手(ALPN=h2) -> h2 发送请求 -> 读帧。
    """
    import socket as _socket

    parts = urllib.parse.urlsplit(url)
    target_host = parts.hostname
    target_port = parts.port or 443
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query

    pparts = urllib.parse.urlsplit(PROXY_URL if "://" in PROXY_URL
                                   else "http://" + PROXY_URL)
    proxy_host = pparts.hostname
    proxy_port = pparts.port or (443 if pparts.scheme == "https" else 80)

    raw_sock = _socket.create_connection((proxy_host, proxy_port), timeout=timeout)
    raw_sock.settimeout(timeout)
    try:
        raw_sock.sendall((
            "CONNECT %s:%d HTTP/1.1\r\nHost: %s:%d\r\n\r\n"
            % (target_host, target_port, target_host, target_port)).encode("latin-1"))
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = raw_sock.recv(4096)
            if not chunk:
                raise RuntimeError(_T("代理 CONNECT 时连接被关闭"))
            head += chunk
        if b" 200 " not in head.split(b"\r\n", 1)[0]:
            raise RuntimeError(_T("代理 CONNECT 失败: %s")
                               % head.split(b"\r\n", 1)[0].decode("latin-1", "replace"))
    except Exception:
        try:
            raw_sock.close()
        except Exception:
            pass
        raise

    try:
        ctx = _ssl_context()
        try:
            ctx.set_alpn_protocols(["h2", "http/1.1"])
        except Exception:
            pass
        tls_sock = ctx.wrap_socket(raw_sock, server_hostname=target_host)
    except Exception:
        try:
            raw_sock.close()
        except Exception:
            pass
        raise

    try:
        h2_conn = h2.connection.H2Connection(config=h2.config.H2Configuration(client_side=True))
        h2_conn.initiate_connection()
        tls_sock.sendall(h2_conn.data_to_send())

        # HTTP/2 要求：伪头(:method/:scheme/:authority/:path)必须排在最前，
        # 之后才是普通头。顺序错了 h2 库会报
        # "Received pseudo-header field out of sequence"。
        hdrs = [
            (b":method", b"POST"),
            (b":scheme", b"https"),
            (b":authority", ("%s:%d" % (target_host, target_port)).encode("latin-1")),
            (b":path", path.encode("latin-1")),
        ]
        for k, v in headers.items():
            lk = k.lower()
            if lk.startswith(":"):
                continue
            hdrs.append((lk.encode("latin-1"), str(v).encode("latin-1")))
        hdrs.append((b"content-length", str(len(body)).encode("latin-1")))
        # 注意：同一个请求的 headers 和 data 必须用同一个 stream id。
        # get_next_available_stream_id() 每调一次会返回一个新 id，
        # 所以这里只取一次，后面复用。
        stream_id = h2_conn.get_next_available_stream_id()
        h2_conn.send_headers(stream_id, hdrs, end_stream=not body)
        if body:
            h2_conn.send_data(stream_id, body, end_stream=True)
        tls_sock.sendall(h2_conn.data_to_send())
    except Exception:
        try:
            tls_sock.close()
        except Exception:
            pass
        raise

    resp = _H2Response(None, tls_sock, h2_conn)
    return resp


def _sanitize_text(s):
    """清洗文本，去掉不能编码成 UTF-8 的字符（代理字符 surrogates 等）。

    为什么需要：提示词如果含有代理字符（surrogate，U+D800 到 U+DFFF），
    json.dumps 能序列化出来，但服务端收到后无法解码成合法 UTF-8，
    会直接返回 500。提前清洗可以避免这种"莫名其妙全失败"。
    """
    if not s:
        return s
    try:
        s.encode("utf-8")
        return s                      # 本来就能编码，不用动
    except UnicodeEncodeError:
        pass
    try:
        # 丢掉代理字符（surrogate），再尝试编码
        cleaned = "".join(ch for ch in s if not (0xD800 <= ord(ch) <= 0xDFFF))
        cleaned.encode("utf-8")
        return cleaned
    except Exception:
        # 还是不行就彻底退回 ASCII 安全内容
        try:
            return s.encode("utf-8", "replace").decode("utf-8")
        except Exception:
            return ""


def _auth_headers(api_key: str, stream: bool = False) -> dict:
    h = {"Content-Type": "application/json"}
    key = (api_key or "").strip()
    if key:
        h["Authorization"] = "Bearer " + key
    if stream:
        h["Accept"] = "text/event-stream"
    return h


def http_request(url, api_key, method="GET", payload=None, timeout=30, stream=False, headers=None):
    """返回 (status_code, body_bytes_or_text, headers)

    4xx/5xx 由 urllib 抛 HTTPError，这里统一捕获后原样返回
    (状态码, 响应体, 响应头) —— 服务端说了什么就保留什么，
    不转成异常，调用方能看到完整的服务端响应。
    """
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
    hdrs = _auth_headers(api_key, stream)
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    opener = _proxy_opener()
    try:
        if opener is not None:
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read()
                return resp.status, raw, dict(resp.headers)
        if IGNORE_SSL:
            # 不走代理但需要忽略证书错误
            ssl_opener = urllib.request.build_opener(
                urllib.request.HTTPSHandler(context=_ssl_context()))
            with ssl_opener.open(req, timeout=timeout) as resp:
                raw = resp.read()
                return resp.status, raw, dict(resp.headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, raw, dict(resp.headers)
    except urllib.error.HTTPError as e:
        # 服务端已经回了话：4xx/5xx 的响应体要保留下来
        try:
            raw = e.read()
        except Exception:
            raw = b""
        try:
            headers = dict(e.headers) if e.headers else {}
        except Exception:
            headers = {}
        return e.code, raw, headers


def fetch_models(base_url, api_key, models_path="/models", timeout=30):
    """同步模型列表 -> list[str]

    错误分两类，用户看到的提示完全不同：
    - 服务端回了 4xx/5xx：原样显示响应体（服务端说错 key 就显示错 key）
    - 压根没连上服务器：把 DNS 失败 / 连接被拒 / 超时翻译成人话
    """
    url = base_url.rstrip("/") + "/" + models_path.lstrip("/")
    try:
        status, raw, _ = http_request(url, api_key, "GET", timeout=timeout)
    except Exception as e:
        # 网络层故障：DNS 解析失败、连接被拒、超时、证书错误
        if NE is not None:
            d = NE.describe(e, url, get_lang())
            raise RuntimeError("%s\n%s" % (d["en"] if get_lang() == "en" else d["zh"],
                                            d["detail"]))
        raise
    text = raw.decode("utf-8", "replace")
    if status >= 400:
        # 服务端已经回了错误：原样呈现响应体，不加修饰
        body = text.strip()
        if NE is not None:
            raise RuntimeError(NE.http_error_text(status, body[:500], get_lang()))
        raise RuntimeError("HTTP %s\n%s" % (status, body[:500]))
    try:
        obj = json.loads(text)
    except Exception:
        raise RuntimeError(_T("模型接口返回的不是 JSON (HTTP %s): %s") % (status, text[:300]))
    models = []
    if isinstance(obj, dict):
        data = obj.get("data")
        if data is None:
            data = obj.get("models") or obj.get("list") or []
        for item in data:
            if isinstance(item, str):
                models.append(item)
            elif isinstance(item, dict):
                mid = item.get("id") or item.get("name") or item.get("model")
                if mid:
                    models.append(str(mid))
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, str):
                models.append(item)
            elif isinstance(item, dict):
                mid = item.get("id") or item.get("name")
                if mid:
                    models.append(str(mid))
    # 去重保序
    seen = set()
    out = []
    for m in models:
        if m not in seen:
            seen.add(m)
            out.append(m)
    return out


# --------------------------------------------------------------------------- #
# 模型检测（真实对话探测，参考 model-gateway 的健康检查逻辑）
#
# 对每个模型真实发起一次最小对话请求：
#   POST {base_url}{chat_path}
#   {"model": <id>, "messages":[{"role":"user","content":"hi"}],
#    "max_tokens":5, "stream":false}
# - HTTP 200        -> ok（记录耗时 ms）
# - HTTP 4xx/5xx    -> fail（保留状态码与响应片段）
# - 网络异常 / 超时 -> error
# 判据是「此刻真的能推理」；会消耗极少量 token。
# --------------------------------------------------------------------------- #
PROBE_PROMPT = "hi"
PROBE_MAX_TOKENS = 5
PROBE_TIMEOUT = 30
PROBE_CONCURRENCY = 10


def probe_model_once(base_url, api_key, model, chat_path="/chat/completions",
                     api_format="chat", timeout=PROBE_TIMEOUT):
    """探测单个模型，返回 dict（不抛异常）。"""
    url = base_url.rstrip("/") + "/" + (chat_path or "/chat/completions").lstrip("/")
    if AF is not None:
        payload = AF.build_payload(api_format, model, PROBE_PROMPT,
                                   max_tokens=PROBE_MAX_TOKENS, use_stream=False,
                                   reasoning_effort="")
    else:
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": PROBE_PROMPT}],
            "max_tokens": PROBE_MAX_TOKENS,
            "stream": False,
        }
    t0 = time.perf_counter()
    try:
        status, raw, _ = http_request(url, api_key, "POST", payload, timeout=timeout)
        latency = int(round((time.perf_counter() - t0) * 1000))
        text = (raw or b"").decode("utf-8", "replace")
        if status == 200:
            return {"status": "ok", "code": 200, "latency_ms": latency, "detail": ""}
        return {"status": "fail", "code": status, "latency_ms": latency,
                "detail": text[:200]}
    except Exception as e:
        latency = int(round((time.perf_counter() - t0) * 1000))
        msg = (str(e).strip() or type(e).__name__)
        return {"status": "error", "code": 0, "latency_ms": latency,
                "detail": msg[:200]}


def probe_models(base_url, api_key, models, chat_path="/chat/completions",
                 api_format="chat", timeout=PROBE_TIMEOUT, progress=None):
    """并发探测一组模型（并发上限 PROBE_CONCURRENCY），返回 {model: result}。"""
    ids = [str(m) for m in (models or [])]
    out = {}
    if not ids:
        return out
    total = len(ids)
    done = 0
    workers = max(1, min(PROBE_CONCURRENCY, total))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(probe_model_once, base_url, api_key, m, chat_path,
                          api_format, timeout): m for m in ids}
        for fut in as_completed(futs):
            m = futs[fut]
            try:
                r = fut.result()
            except Exception as e:
                r = {"status": "error", "code": 0, "latency_ms": 0,
                     "detail": (str(e).strip() or type(e).__name__)[:200]}
            out[m] = r
            done += 1
            if progress is not None:
                try:
                    progress(done, total)
                except Exception:
                    pass
    return out



# --------------------------------------------------------------------------- #
# sub2api 分组白名单联动（定时检测完成后的增强功能）
#
# 定时检测跑完一轮后，若当前方案配置并启用了 sub2api 联动，就把「实测可用」
# 的模型集合写回 sub2api 分组的 model_allowlist.models，让网关只对外暴露可用
# 模型。为防上游抖动误删：连续失败达到 fail_rounds 轮才移出白名单；单轮预计
# 移除比例超过 max_remove_pct 时熔断，本轮不更新。
# --------------------------------------------------------------------------- #
S2A_DEFAULT_FAIL_ROUNDS = 3
S2A_DEFAULT_MAX_REMOVE_PCT = 50


def s2a_default_cfg():
    """方案的 sub2api 白名单联动默认配置。"""
    return {"enabled": False, "base": "", "group": "", "email": "", "password": "",
            "fail_rounds": S2A_DEFAULT_FAIL_ROUNDS,
            "max_remove_pct": S2A_DEFAULT_MAX_REMOVE_PCT,
            "auto_enable": True, "acct_search": "nvapi",
            "auto_sync_models": False}


def s2a_clean_token(raw):
    """去掉用户误粘贴的 Bearer 前缀：http_request 会统一补 "Bearer "。"""
    t = str(raw or "").strip()
    while t[:7].lower() == "bearer ":
        t = t[7:].strip()
    return t


def s2a_normalize_cfg(raw):
    """把任意来源的联动配置规整成固定字段并做范围钳制。"""
    out = s2a_default_cfg()
    if not isinstance(raw, dict):
        return out
    out["enabled"] = bool(raw.get("enabled", False))
    out["base"] = str(raw.get("base") or "").strip()
    out["group"] = str(raw.get("group") or "").strip()
    out["email"] = str(raw.get("email") or "").strip()
    out["password"] = str(raw.get("password") or "").strip()
    try:
        fr = int(raw.get("fail_rounds") or S2A_DEFAULT_FAIL_ROUNDS)
    except Exception:
        fr = S2A_DEFAULT_FAIL_ROUNDS
    out["fail_rounds"] = max(1, min(20, fr))
    try:
        mp = int(raw.get("max_remove_pct") or S2A_DEFAULT_MAX_REMOVE_PCT)
    except Exception:
        mp = S2A_DEFAULT_MAX_REMOVE_PCT
    out["max_remove_pct"] = max(1, min(100, mp))
    out["auto_enable"] = bool(raw.get("auto_enable", True))
    out["acct_search"] = str(raw.get("acct_search") or "nvapi").strip() or "nvapi"
    out["auto_sync_models"] = bool(raw.get("auto_sync_models", False))
    return out


def s2a_cfg_ready(cfg):
    """联动配置是否齐全（需要地址、分组和账号密码）。"""
    if not cfg.get("base") or not cfg.get("group"):
        return False
    return bool(str(cfg.get("email") or "").strip()
                and str(cfg.get("password") or "").strip())


def s2a_group_url(base, group_id):
    """把用户填写的 sub2api 地址规整成分组详情 URL。

    允许只填站点根地址（https://host），也允许误粘贴带路径的地址
    （https://host/api/v1/...）：统一截到 /api/v1 之前再拼 /admin/groups/<id>。
    """
    base = str(base or "").strip().rstrip("/")
    if not base:
        return ""
    if "://" not in base:
        base = "https://" + base
    low = base.lower()
    idx = low.find("/api/v1")
    if idx >= 0:
        base = base[:idx]
    gid = str(group_id or "").strip()
    return "%s/api/v1/admin/groups/%s" % (base.rstrip("/"), gid)


def s2a_compute_round(results, model_order, current_models, fail_streak, fail_rounds):
    """根据一轮探测结果计算目标白名单（纯函数，不碰网络/界面）。

    - 成功：立即可用，失败计数清零；不在白名单则加入
    - 失败：失败计数 +1；仍在白名单里的模型在达到 fail_rounds 前继续保留（防抖动）
    - 白名单里有、但本轮探测结果里没有的模型：视为已从上游同步列表消失，不再保留

    返回 (desired_list, new_streak, added, removed)。
    """
    results = results if isinstance(results, dict) else {}
    order = []
    seen = set()
    for m in list(model_order or []) + list(results.keys()):
        m = str(m)
        if m and m not in seen:
            seen.add(m)
            order.append(m)
    cur = []
    cur_seen = set()
    for m in current_models or []:
        m = str(m).strip()
        if m and m not in cur_seen:
            cur_seen.add(m)
            cur.append(m)
    cur_set = set(cur)
    try:
        fr = max(1, int(fail_rounds))
    except Exception:
        fr = S2A_DEFAULT_FAIL_ROUNDS
    streak = {}
    for k, v in (fail_streak or {}).items():
        try:
            n = int(v)
        except Exception:
            n = 0
        if n > 0:
            streak[str(k)] = n
    ok_set = set()
    covered = set()
    for m in order:
        r = results.get(m)
        if not isinstance(r, dict):
            continue
        covered.add(m)
        if r.get("status") == "ok":
            ok_set.add(m)
            streak.pop(m, None)
        else:
            streak[m] = streak.get(m, 0) + 1
    # 状态文件只保留本轮探测覆盖到的模型，避免历史模型越攒越多
    streak = {m: n for m, n in streak.items() if m in covered and n > 0}
    desired = []
    desired_seen = set()
    # 1) 原白名单顺序：可用的保留；失败但未到阈值的在宽限期内继续保留
    for m in cur:
        r = results.get(m)
        if isinstance(r, dict):
            if r.get("status") == "ok":
                keep = True
            else:
                keep = streak.get(m, 0) < fr
        else:
            keep = False
        if keep and m not in desired_seen:
            desired.append(m)
            desired_seen.add(m)
    # 2) 新可用的模型按同步列表顺序追加
    for m in order:
        if m in ok_set and m not in desired_seen:
            desired.append(m)
            desired_seen.add(m)
    added = [m for m in desired if m not in cur_set]
    removed = [m for m in cur if m not in desired_seen]
    return desired, streak, added, removed


def s2a_state_path():
    try:
        d = CONFIG_DIR
    except Exception:
        d = ""
    return os.path.join(d, "whitelist_state.json")


def s2a_load_state():
    """读取白名单联动状态（各方案的连续失败计数、最近写入记录）。"""
    try:
        path = s2a_state_path()
        if not os.path.exists(path):
            return {"profiles": {}}
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        profs = data.get("profiles") if isinstance(data, dict) else None
        return {"profiles": profs if isinstance(profs, dict) else {}}
    except Exception:
        return {"profiles": {}}


def s2a_save_state(state):
    """原子写入 whitelist_state.json。"""
    try:
        d = CONFIG_DIR
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        path = s2a_state_path()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def s2a_api_request(url, token, method="GET", payload=None, timeout=20):
    """调用 sub2api 管理接口，返回 (status, text, parsed_json_or_None)。

    只带 Authorization + 必需的最小请求头，不依赖浏览器 Cookie。
    """
    hdrs = {"Accept": "application/json, text/plain, */*",
            "X-Admin-UI-Request": "1"}
    token = s2a_clean_token(token)
    status, raw, _ = http_request(url, token, method, payload,
                                  timeout=timeout, headers=hdrs)
    if isinstance(raw, (bytes, bytearray)):
        text = raw.decode("utf-8", "replace")
    else:
        text = str(raw or "")
    try:
        obj = json.loads(text)
    except Exception:
        obj = None
    return status, text, obj


def s2a_err_text(status, text, obj=None):
    """把 sub2api 错误整理成一行可读提示。"""
    msg = ""
    if isinstance(obj, dict):
        msg = str(obj.get("message") or obj.get("error") or "").strip()
    if not msg:
        msg = (text or "").strip()[:200]
    if status and status != 200:
        return ("HTTP %s: %s" % (status, msg)) if msg else ("HTTP %s" % status)
    return msg or "unknown error"


# ---------- sub2api 账号密码登录 / Token 自动续期 ----------
S2A_TOKEN_RENEW_MARGIN = 300  # 到期前 5 分钟就重新登录
_s2a_tok_lock = threading.Lock()
_s2a_tok_cache = {}            # (base, email, hash(password)) -> {token, expires_at}


def s2a_login_url(base):
    """由站点地址拼出登录接口地址（容错带路径/缺协议的写法）。"""
    base = str(base or "").strip().rstrip("/")
    if not base:
        return ""
    if "://" not in base:
        base = "https://" + base
    low = base.lower()
    idx = low.find("/api/v1")
    if idx >= 0:
        base = base[:idx]
    return base.rstrip("/") + "/api/v1/auth/login"


def s2a_jwt_exp(token):
    """从 JWT 的 payload 里取 exp（秒），解析不了返回 0。"""
    try:
        parts = str(token or "").split(".")
        if len(parts) < 2:
            return 0.0
        seg = parts[1] + "=" * (-len(parts[1]) % 4)
        obj = json.loads(base64.urlsafe_b64decode(seg.encode("ascii")).decode("utf-8"))
        return float(obj.get("exp") or 0)
    except Exception:
        return 0.0


def s2a_login(base, email, password, timeout=20):
    """用邮箱+密码登录 sub2api，返回 (access_token, expires_at, user, error)。"""
    url = s2a_login_url(base)
    if not url:
        return "", 0.0, None, "未填写 sub2api 地址"
    payload = {"email": str(email or "").strip(),
               "password": str(password or "")}
    try:
        status, raw, _ = http_request(
            url, "", "POST", payload, timeout=timeout,
            headers={"Accept": "application/json, text/plain, */*",
                     "X-Admin-UI-Request": "1"})
    except Exception as e:
        return "", 0.0, None, (str(e).strip() or type(e).__name__)
    if isinstance(raw, (bytes, bytearray)):
        text = raw.decode("utf-8", "replace")
    else:
        text = str(raw or "")
    try:
        obj = json.loads(text)
    except Exception:
        obj = None
    msg = ""
    if isinstance(obj, dict):
        msg = str(obj.get("message") or obj.get("error") or "").strip()
    if status != 200 or not isinstance(obj, dict) or obj.get("code") not in (0, None):
        if not msg:
            msg = text.strip()[:200] or ("HTTP %s" % status)
        return "", 0.0, None, msg
    data = obj.get("data") if isinstance(obj.get("data"), dict) else obj
    token = s2a_clean_token(data.get("access_token") or data.get("token") or "")
    user = data.get("user") if isinstance(data.get("user"), dict) else None
    if not token:
        return "", 0.0, user, "登录响应里没有 access_token"
    if user is not None:
        role = str(user.get("role") or "").strip().lower()
        if role and role != "admin":
            return "", 0.0, user, "该账号不是管理员（role=%s），无法调用管理接口" % role
    now = time.time()
    exp = s2a_jwt_exp(token)
    if exp <= now:
        try:
            exp = now + float(data.get("expires_in") or 0)
        except Exception:
            exp = 0.0
    if exp <= now:
        exp = now + 3600
    return token, exp, user, ""


def s2a_acquire_token(cfg, force=False):
    """用账号密码取可用的 sub2api Token，返回 (token, error)。

    进程内缓存登录得到的 Token，临近过期（默认提前 5 分钟）或 force=True
    时重新登录；登录失败但旧 Token 仍未过期则兜底沿用。
    """
    base = str(cfg.get("base") or "").strip()
    email = str(cfg.get("email") or "").strip()
    password = str(cfg.get("password") or "")
    if not base or not email or not password:
        return "", "sub2api 账号密码登录信息不完整（需要地址、邮箱、密码）"
    key = (base, email, hash(password))
    now = time.time()
    with _s2a_tok_lock:
        ent = _s2a_tok_cache.get(key) or {}
        tok0 = ent.get("token") or ""
        exp0 = float(ent.get("expires_at") or 0)
        if (not force) and tok0 and (exp0 - S2A_TOKEN_RENEW_MARGIN) > now:
            return tok0, ""
        token, exp, _user, err = s2a_login(base, email, password)
        if token:
            _s2a_tok_cache[key] = {"token": token, "expires_at": exp}
            return token, ""
        if (not force) and tok0 and exp0 > now:
            return tok0, ""
        return "", (err or "sub2api 登录失败")


def s2a_authed_request(cfg, url, method="GET", payload=None, timeout=20):
    """带自动登录/续期的管理接口请求，返回 (status, text, obj, auth_error)。"""
    token, err = s2a_acquire_token(cfg)
    if not token:
        return 0, "", None, err
    status, text, obj = s2a_api_request(url, token, method, payload, timeout=timeout)
    if status in (401, 403):
        # Token 可能被服务端提前作废（改密/轮换密钥/登出），强制重登一次再重试
        token2, err2 = s2a_acquire_token(cfg, force=True)
        if not token2:
            return status, text, obj, err2
        if token2 != token:
            status, text, obj = s2a_api_request(url, token2, method, payload, timeout=timeout)
    return status, text, obj, ""


def s2a_groups_url(base, page=1, page_size=50):
    """分组列表接口地址（与后台页面一致的查询参数）。"""
    base = str(base or "").strip().rstrip("/")
    if not base:
        return ""
    if "://" not in base:
        base = "https://" + base
    low = base.lower()
    idx = low.find("/api/v1")
    if idx >= 0:
        base = base[:idx]
    q = ("page=%d&page_size=%d&status=&sort_by=sort_order&sort_order=asc"
         "&timezone=Asia%%2FShanghai" % (int(page), int(page_size)))
    return "%s/api/v1/admin/groups?%s" % (base.rstrip("/"), q)


def s2a_list_groups(cfg, timeout=20):
    """拉取 sub2api 分组列表，返回 (groups, error)，groups 为 [(id_str, name), ...]。

    账号密码模式会自动完成登录/续期；未登录（缺凭据或登录失败）时返回原因，
    由界面提示用户先完成登录。
    """
    cfg = s2a_normalize_cfg(cfg)
    base = str(cfg.get("base") or "").strip()
    if not base:
        return [], "未填写 sub2api 地址"
    if not cfg.get("email") or not cfg.get("password"):
        return [], "请先填写邮箱和密码完成登录"
    groups = []
    page = 1
    while page <= 20:
        url = s2a_groups_url(base, page, 50)
        status, text, obj, auth_err = s2a_authed_request(cfg, url, "GET", timeout=timeout)
        if auth_err:
            return [], auth_err
        if status != 200 or not isinstance(obj, dict) or obj.get("code") not in (0, None):
            return [], s2a_err_text(status, text, obj if isinstance(obj, dict) else None)
        data = obj.get("data") if isinstance(obj.get("data"), dict) else {}
        items = data.get("items") if isinstance(data.get("items"), list) else []
        for it in items:
            if not isinstance(it, dict):
                continue
            gid = it.get("id")
            if gid is None:
                continue
            groups.append((str(gid), str(it.get("name") or "").strip()))
        try:
            pages = int(data.get("pages") or 1)
        except Exception:
            pages = 1
        if page >= pages:
            break
        page += 1
    return groups, ""


# ---------- sub2api 账号模型批量同步（拉上游 /models，批量写入匹配账号 model_mapping） ----------
S2A_ACCOUNTS_PAGE_SIZE = 500


def s2a_site_base(base):
    """把用户填写的 sub2api 地址规整成站点根地址（去掉 /api/v1 及之后路径）。"""
    b = str(base or "").strip().rstrip("/")
    if not b:
        return ""
    if "://" not in b:
        b = "https://" + b
    low = b.lower()
    idx = low.find("/api/v1")
    if idx >= 0:
        b = b[:idx]
    return b.rstrip("/")


def s2a_accounts_url(base, page=1, page_size=S2A_ACCOUNTS_PAGE_SIZE, search=""):
    """sub2api 账号列表接口地址（按 id 升序分页，避免并发刷新排序导致漏页/重复）。"""
    b = s2a_site_base(base)
    if not b:
        return ""
    q = urllib.parse.urlencode([
        ("page", int(page)), ("page_size", int(page_size)),
        ("platform", ""), ("status", ""), ("type", ""), ("privacy_mode", ""),
        ("group", ""), ("search", str(search or "")),
        ("lite", 1), ("include_scheduler_score", 0),
        ("sort_by", "id"), ("sort_order", "asc"),
        ("timezone", "Asia/Shanghai"),
    ])
    return "%s/api/v1/admin/accounts?%s" % (b, q)


def s2a_fetch_accounts(cfg, search="nvapi", page_size=S2A_ACCOUNTS_PAGE_SIZE,
                       timeout=60, max_pages=200, progress=None):
    """按关键词分页拉取 sub2api 账号，返回 (accounts, error)。

    accounts 每项只保留：id / name / status / type / platform / credentials / model_mapping。
    progress(fetched, total, page, pages) 用于界面显示读取进度。
    """
    cfg = s2a_normalize_cfg(cfg)
    base = str(cfg.get("base") or "").strip()
    if not base:
        return [], "未填写 sub2api 地址"
    if not cfg.get("email") or not cfg.get("password"):
        return [], "请先填写邮箱和密码完成登录"
    by_id = {}
    page = 1
    pages = 1
    total = 0
    while page <= pages and page <= max_pages:
        url = s2a_accounts_url(base, page, page_size, search)
        status, text, obj, auth_err = s2a_authed_request(cfg, url, "GET", timeout=timeout)
        if auth_err:
            return [], auth_err
        if status != 200 or not isinstance(obj, dict) or obj.get("code") not in (0, None):
            return [], s2a_err_text(status, text, obj if isinstance(obj, dict) else None)
        data = obj.get("data") if isinstance(obj.get("data"), dict) else {}
        items = data.get("items") if isinstance(data.get("items"), list) else []
        try:
            total = int(data.get("total") or total)
        except Exception:
            pass
        try:
            pages = max(1, int(data.get("pages") or pages))
        except Exception:
            pass
        for it in items:
            if not isinstance(it, dict) or it.get("id") is None:
                continue
            cred = it.get("credentials") if isinstance(it.get("credentials"), dict) else {}
            mm = cred.get("model_mapping") if isinstance(cred.get("model_mapping"), dict) else {}
            by_id[str(it.get("id"))] = {
                "id": it.get("id"),
                "name": str(it.get("name") or ""),
                "status": str(it.get("status") or ""),
                "type": str(it.get("type") or ""),
                "platform": str(it.get("platform") or ""),
                "credentials": dict(cred),
                "model_mapping": dict(mm),
            }
        if progress:
            progress(len(by_id), total or len(by_id), page, pages)
        if not items or page >= pages:
            break
        page += 1
    return list(by_id.values()), ""


def s2a_desired_mapping(models):
    """上游 /models 列表 -> 账号 model_mapping（id→id 映射，去重保序）。"""
    out = {}
    for m in models or []:
        m = str(m or "").strip()
        if m and m not in out:
            out[m] = m
    return out


def s2a_mapping_equal(a, b):
    """比较两个 model_mapping 是否一致（忽略键顺序）。"""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    if len(a) != len(b):
        return False
    for k, v in b.items():
        if k not in a:
            return False
        if str(a.get(k) or "").strip() != str(v or "").strip():
            return False
    return True


def _s2a_err_from_response(st, text, obj, batch=False):
    """从接口响应里取错误文本（批量接口可能把失败放在 data 里）。"""
    if isinstance(obj, dict):
        msg = str(obj.get("message") or obj.get("error") or "").strip()
        if msg:
            return msg
    t = (text or "").strip()
    if batch and t:
        return t[:200]
    return s2a_err_text(st, t, obj if isinstance(obj, dict) else None)


def _s2a_update_one_account(cfg, site, acct, desired, timeout=30):
    """逐账号 PUT 更新 model_mapping：带上原非敏感 credentials，避免被清空。"""
    url = "%s/api/v1/admin/accounts/%s" % (site, acct.get("id"))
    creds = dict(acct.get("credentials") or {})
    creds["model_mapping"] = desired
    st, text, obj, auth_err = s2a_authed_request(
        cfg, url, "PUT", {"credentials": creds}, timeout=timeout)
    if auth_err:
        return False, auth_err
    if st != 200 or not isinstance(obj, dict) or obj.get("code") not in (0, None):
        return False, _s2a_err_from_response(st, text, obj)
    return True, ""


def s2a_sync_accounts_models(cfg, catalog, search="nvapi", backup_dir="",
                             timeout=60, page_size=S2A_ACCOUNTS_PAGE_SIZE,
                             progress=None):
    """把 catalog（上游模型列表）批量写入匹配账号的 model_mapping（id→id）。

    - 只更新有差异的账号；未变化的跳过
    - 写入前把将被修改账号的原 model_mapping 备份到 backup_dir
    - 优先 POST /admin/accounts/bulk-update（每批 500 个），接口不存在/失败时回退逐账号 PUT
    - progress(stage, done, total, text)：stage 为 "accounts" / "update"
    - 返回 (summary, error)；summary: accounts / models / need / updated / failed / unchanged / backup
    """
    desired = s2a_desired_mapping(catalog)
    if not desired:
        return None, "上游模型列表为空"

    def on_acc(fetched, total, page, pages):
        if progress:
            progress("accounts", fetched, total,
                     _T("正在读取账号: %d/%d") % (fetched, total))

    accounts, err = s2a_fetch_accounts(cfg, search=search, page_size=page_size,
                                       timeout=timeout, progress=on_acc)
    if err:
        return None, err
    if not accounts:
        return None, "未找到匹配账号"

    targets = [a for a in accounts if not s2a_mapping_equal(a.get("model_mapping"), desired)]
    summary = {"accounts": len(accounts), "models": len(desired), "need": len(targets),
               "updated": 0, "failed": [], "unchanged": len(accounts) - len(targets),
               "backup": ""}
    if not targets:
        return summary, ""

    if backup_dir:
        try:
            os.makedirs(backup_dir, exist_ok=True)
            bp = os.path.join(backup_dir, "upstream_sync_backup_%s.json"
                              % time.strftime("%Y%m%d_%H%M%S"))
            with open(bp, "w", encoding="utf-8") as f:
                json.dump({
                    "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "search": search,
                    "new_models": desired,
                    "accounts": {str(a.get("id")): {"name": a.get("name", ""),
                                                    "model_mapping": a.get("model_mapping") or {}}
                                 for a in targets},
                }, f, ensure_ascii=False)
            summary["backup"] = bp
        except Exception:
            summary["backup"] = ""

    cfg = s2a_normalize_cfg(cfg)
    site = s2a_site_base(cfg.get("base"))
    total_need = len(targets)
    done_n = [0]

    def tick():
        done_n[0] += 1
        if progress:
            progress("update", done_n[0], total_need,
                     _T("正在更新账号: %d/%d") % (done_n[0], total_need))

    def record(acct, ok, err=""):
        tick()
        if ok:
            summary["updated"] += 1
        else:
            summary["failed"].append({"id": acct.get("id"),
                                      "name": acct.get("name", ""),
                                      "error": err})

    # 1) 优先批量接口
    bulk_url = site + "/api/v1/admin/accounts/bulk-update"
    bulk_supported = True
    i = 0
    while i < total_need and bulk_supported:
        chunk = targets[i:i + 500]
        i += 500
        payload = {"account_ids": [c.get("id") for c in chunk],
                   "credentials": {"model_mapping": desired}}
        st, text, obj, auth_err = s2a_authed_request(cfg, bulk_url, "POST", payload,
                                                     timeout=timeout)
        if auth_err or st in (404, 405) or st != 200 or not isinstance(obj, dict) \
                or obj.get("code") not in (0, None):
            bulk_supported = False
            i -= len(chunk)  # 这批交给回退逻辑
            break
        data = obj.get("data") if isinstance(obj.get("data"), dict) else {}
        results = data.get("results") if isinstance(data.get("results"), list) else None
        res_map = {}
        if results is not None:
            for r in results:
                if isinstance(r, dict) and r.get("account_id") is not None:
                    res_map[str(r.get("account_id"))] = r
        ok_ids = set(str(x) for x in (data.get("success_ids") or [])
                     if x is not None) if isinstance(data.get("success_ids"), list) else set()
        bad_ids = set(str(x) for x in (data.get("failed_ids") or [])
                      if x is not None) if isinstance(data.get("failed_ids"), list) else set()
        for c in chunk:
            cid = str(c.get("id"))
            if cid in res_map:
                record(c, bool(res_map[cid].get("success")),
                       str(res_map[cid].get("error") or ""))
            elif cid in ok_ids:
                record(c, True)
            elif cid in bad_ids:
                record(c, False, _T("批量更新失败"))
            else:
                record(c, True)

    # 2) 回退：逐账号 PUT
    while i < total_need:
        c = targets[i]
        i += 1
        ok, err = _s2a_update_one_account(cfg, site, c, desired, timeout=timeout)
        record(c, ok, err)

    return summary, ""


# 内置默认提示词库：覆盖多种任务类型，模拟真实用户提问
DEFAULT_PROMPTS = [
    _T("用一句话介绍你自己。"),
    _T("写一句关于春天的短句。"),
    _T("帮我把「今天天气不错」翻译成英文。"),
    _T("用 Python 写一个快速排序，只给代码。"),
    _T("解释一下什么是负载均衡。"),
    _T("给一个学习计划表，主题是三个月学完机器学习。"),
    _T("列举 5 个提高睡眠质量的方法。"),
    _T("介绍一下量子纠缠，一句话。"),
    _T("把这段话改得更正式：我们明天开会，可能晚点到。"),
    _T("推荐 3 本关于商业管理的书。"),
    _T("用 JSON 格式列出苹果、香蕉、橙子的颜色。"),
    _T("写一封请假邮件，事假两天。"),
    _T("解释下什么是反向代理，和正向代理有什么区别？"),
    _T("给新手讲讲什么是数据库索引。"),
    _T("写一句广告语，宣传一款主打续航的电动牙刷。"),
    _T("如何判断一个网页的加载性能是否良好？"),
    _T("用一句话概括《活着》这本书。"),
    _T("帮我设计一个 Python 日志模块的接口。"),
    _T("TCP 和 UDP 有什么区别？"),
    _T("用英文写一个关于周末旅行的短句。"),
]

# 随机后缀词库：避免请求被服务端缓存，也让每次请求内容不同
SUFFIXES = [
    _T("请简短回答。"),
    _T("谢谢。"),
    _T("请给一个例子。"),
    _T("换个角度说说。"),
    _T("不超过 30 字。"),
    _T("请列出要点。"),
    _T("用第二人称回答。"),
    _T("假设我是初学者。"),
]


def pick_prompt(prompt_lib, base_prompt, random_mode=False, add_suffix=False, rng=None):
    """为一次请求挑选提示词。

    random_mode=False -> 始终用 base_prompt（固定提示词）
    random_mode=True  -> 从 prompt_lib 随机抽一条（库为空则回退到 base_prompt）
    add_suffix=True   -> 再随机追加一条后缀，进一步制造差异
    """
    r = rng or random
    if not random_mode:
        return base_prompt
    lib = [p for p in (prompt_lib or []) if p and p.strip()]
    if not lib:
        p = base_prompt
    else:
        p = r.choice(lib)
    if add_suffix and SUFFIXES:
        p = p + " " + r.choice(SUFFIXES)
    return p


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    # 粗略估算：ASCII 4 字符≈1 token，中文 1 字≈1 token
    ascii_n = sum(1 for c in text if ord(c) < 128)
    other_n = len(text) - ascii_n
    return max(1, int(ascii_n / 4 + other_n))


def _open_cancellable(url, body, headers, timeout):
    """建立一个可随时掐断的 HTTP(S) 连接。

    urllib.urlopen 在「已连接但服务端不返回响应头」时无法被外部打断，
    只能干等到超时。这里自己建连，socket 一旦建好就登记进注册表，
    任何阶段点「停止」都能立刻 shutdown 掉。
    """
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname
    port = parts.port
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query

    # 走代理：用自适应连接（能自动处理代理返回 HTTP/2 的情况）
    if PROXY_ENABLED and PROXY_URL:
        return _AdaptiveConn(url, body, headers, timeout)

    if parts.scheme == "https":
        ctx = _ssl_context()
        conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=ctx)
    else:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
    conn.connect()          # 建连后 socket 立刻可控
    ACTIVE_REQUESTS.add(conn)
    try:
        conn.request("POST", path, body=body, headers=headers)
    except Exception:
        ACTIVE_REQUESTS.discard(conn)
        try:
            conn.close()
        except Exception:
            pass
        raise
    return conn


def _read_sse(conn, timeout, url="", api_format="chat"):
    """逐行读取 SSE。

    返回 (首字延迟ms, 总耗时ms, 文本, usage_tokens, reasoning_only, 原始SSE文本)
    最后一项是服务端返回的原始文本（截断到 64KB），供详情弹窗展示。

    两种格式的流式事件结构不同，交给 apiformat.parse_sse_event 统一解析：
    - Chat Completions: choices[0].delta.content
    - Responses API:   type=response.output_text.delta 的 delta 字段
    """
    t0 = time.perf_counter()
    ttft = None
    text_parts = []
    reasoning_parts = []
    tokens = 0
    # 响应头阶段也可能卡住，socket 超时由连接层保证
    resp = conn.getresponse()
    # http.client 不会对 4xx/5xx 抛异常，必须自己检查状态码
    if resp.status >= 400:
        try:
            err_body = resp.read(500).decode("utf-8", "replace")
        except Exception:
            err_body = ""
        raise HttpStatusError(resp.status, resp.reason, err_body)
    first_chunk = True
    raw_lines = []
    raw_len = 0
    while True:
        raw_line = resp.readline()
        if not raw_line:
            break
        line = raw_line.decode("utf-8", "replace").strip()
        # 留档原始 SSE 行（限 64KB）
        if raw_len < 65536:
            raw_lines.append(line)
            raw_len += len(line) + 1
        if not line or not line.startswith("data:"):
            continue
        chunk = line[5:].strip()
        if chunk == "[DONE]":
            break
        if first_chunk:
            ttft = (time.perf_counter() - t0) * 1000.0
            first_chunk = False
        try:
            obj = json.loads(chunk)
        except Exception:
            continue
        if AF is not None:
            kind, piece, ntok = AF.parse_sse_event(api_format, obj)
            if kind in ("text", "reasoning") and piece:
                if first_chunk:
                    ttft = (time.perf_counter() - t0) * 1000.0
                    first_chunk = False
                if kind == "text":
                    text_parts.append(piece)
                else:
                    reasoning_parts.append(piece)
            elif kind == "usage" and ntok:
                tokens = ntok
            if AF.is_done(api_format, obj):
                break
            continue
        for ch in (obj.get("choices") or []):
            delta = ch.get("delta") or {}
            piece = delta.get("content")
            if piece:
                text_parts.append(piece)
            # 推理型模型先输出 reasoning_content（思考链），
            # 不收集会导致 max_tokens 较小时响应内容为空
            reasoning = delta.get("reasoning_content") or delta.get("reasoning")
            if reasoning:
                reasoning_parts.append(reasoning)
        usage = obj.get("usage")
        if isinstance(usage, dict) and usage.get("completion_tokens"):
            tokens = int(usage["completion_tokens"])
    total = (time.perf_counter() - t0) * 1000.0
    reasoning_only = False
    if not text_parts and reasoning_parts:
        # 只输出了思考链（没来得及给正式回答），也要展示出来
        text_parts.append("".join(reasoning_parts))
        reasoning_only = True
    return (ttft, total, "".join(text_parts), tokens, reasoning_only,
            "\n".join(raw_lines))


def chat_once(base_url, api_key, model, prompt, chat_path="/chat/completions",
              timeout=120, max_tokens=64, use_stream=True, reasoning_effort="",
              api_format="chat"):
    """发起一次聊天请求，返回结果 dict（不抛异常，错误写入 ok=False）

    api_format: "chat"      -> Chat Completions（messages / choices）
                "responses" -> Responses API（input / output）
    两种格式的路径、请求体、响应体、流式事件都不一样，统一交给
    apiformat 处理，这里只管流程。
    """
    url = base_url.rstrip("/") + "/" + chat_path.lstrip("/")
    clean_prompt = _sanitize_text(prompt)
    if AF is not None:
        payload = AF.build_payload(api_format, model, clean_prompt,
                                   max_tokens=max_tokens, use_stream=use_stream,
                                   reasoning_effort=reasoning_effort)
    else:
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": clean_prompt}],
        }
        if max_tokens and int(max_tokens) > 0:
            payload["max_tokens"] = int(max_tokens)
        if use_stream:
            payload["stream"] = True
        if reasoning_effort:
            payload["reasoning_effort"] = reasoning_effort

    ttft = None
    total = None
    tokens = 0
    text_parts = []
    reasoning_only = False
    # 原始数据留档：请求体 + 服务端返回的原始文本（给详情弹窗的
    # 「原始 Payload」「原始响应」标签页用，纯展示，不做任何改写）
    raw_request = json.dumps(payload, ensure_ascii=False, indent=2)
    raw_response = ""
    # 原始数据留档大小上限：压测可能有上万条记录，
    # 每条带 64KB 原始响应会让 IPC 流量爆掉。截断到 8KB 足够看清结构。
    RAW_LIMIT = 8192
    t0 = time.perf_counter()
    try:
        if use_stream:
            # SSE：真正逐行读取，首个 data 行即为首字延迟
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(url, data=data,
                                         headers=_auth_headers(api_key, stream=True), method="POST")
            conn = _open_cancellable(url, data, _auth_headers(api_key, stream=True), timeout)
            try:
                (ttft, total, text, tokens, reasoning_only,
                 sse_raw) = _read_sse(conn, timeout, url, api_format)
                text_parts.append(text)
                raw_response = sse_raw[:RAW_LIMIT]
            finally:
                try:
                    ACTIVE_REQUESTS.discard(conn)
                except Exception:
                    pass
                try:
                    conn.close()
                except Exception:
                    pass
            if not tokens:
                tokens = _estimate_tokens("".join(text_parts))
        else:
            status, raw, _ = http_request(url, api_key, "POST", payload, timeout=timeout)
            total = (time.perf_counter() - t0) * 1000.0
            raw_response = raw.decode("utf-8", "replace")[:RAW_LIMIT]
            if status >= 400:
                # 服务端回了 4xx/5xx：原样显示响应体，不加任何前缀修饰
                err = raw_response[:300]
                return {"model": model, "ok": False, "error": err,
                        "total_ms": total, "ttft_ms": None,
                        "tokens": 0, "tps": 0.0, "status": status, "response": "",
                        "raw_request": raw_request, "raw_response": raw_response}
            obj = json.loads(raw.decode("utf-8", "replace"))
            if AF is not None:
                content, reasoning, tokens = AF.parse_response(api_format, obj)
            else:
                usage = obj.get("usage") or {}
                tokens = int(usage.get("completion_tokens") or 0)
                content = ""
                reasoning = ""
                for ch in (obj.get("choices") or []):
                    msg = ch.get("message") or {}
                    content += (msg.get("content") or "")
                    reasoning += (msg.get("reasoning_content") or msg.get("reasoning") or "")
            if not content and reasoning:
                content = reasoning
            text_parts.append(content)
            if not tokens:
                tokens = _estimate_tokens(content)
    except (urllib.error.HTTPError, HttpStatusError) as e:
        # 原始响应错误：服务端返回什么就显示什么，不加任何前缀修饰
        try:
            err = e.read().decode("utf-8", "replace")[:300]
        except Exception:
            err = ""
        code = getattr(e, "code", None) or getattr(e, "status", None)
        return {"model": model, "ok": False, "error": err,
                "total_ms": (time.perf_counter() - t0) * 1000.0, "ttft_ms": None,
                "tokens": 0, "tps": 0.0, "status": code, "response": "",
                "raw_request": raw_request, "raw_response": err[:RAW_LIMIT]}
    except Exception as e:
        # 网络层故障：把 getaddrinfo failed 之类翻译成人话
        if NE is not None:
            d = NE.describe(e, url, get_lang())
            err = "%s\n%s" % (d["en"] if get_lang() == "en" else d["zh"], d["detail"])
        else:
            err = str(e)
        return {"model": model, "ok": False, "error": err,
                "total_ms": (time.perf_counter() - t0) * 1000.0, "ttft_ms": None,
                "tokens": 0, "tps": 0.0, "status": None, "response": "",
                "raw_request": raw_request, "raw_response": ""}

    tps = (tokens / (total / 1000.0)) if (total and tokens) else 0.0
    return {"model": model, "ok": True, "error": "", "total_ms": total,
            "ttft_ms": ttft, "tokens": tokens, "tps": tps, "status": 200,
            "response": "".join(text_parts),
            "reasoning_only": reasoning_only,
            "raw_request": raw_request, "raw_response": raw_response}


def fmt_sec(ms, empty=""):
    """毫秒 -> 秒的显示格式，统一保留 1 位小数（0.5 秒 / 7.2 秒）。

    统一 1 位小数，表格里数字宽度一致才能对齐。
    """
    if ms is None:
        return empty
    try:
        v = float(ms)
    except Exception:
        return empty
    return "%.1f" % (v / 1000.0)


def model_kind(model_id: str) -> str:
    """根据模型名判断类型（固定英文，不随界面语言变化）。

    侧边栏「类型」列显示这里的英文分类（统一转小写，和官方原始类型风格一致）。
    """
    m = (model_id or "").lower()
    if any(k in m for k in ("embed", "retriev", "nvclip", "clip", "qa-4", "qa-mistral")):
        return "Embedding"
    if any(k in m for k in ("safety", "guard", "calibration")):
        return "Safety"
    if any(k in m for k in ("vl", "vision", "omni")):
        return "Multimodal"
    if any(k in m for k in ("reasoning", "r1", "think")):
        return "Reasoning"
    return "Chat"


def summarize(records):
    """records: list[dict] -> dict[model] = 汇总"""
    out = {}
    by_model = {}
    for r in records:
        by_model.setdefault(r["model"], []).append(r)
    for model, rs in by_model.items():
        oks = [r for r in rs if r.get("ok")]
        totals = [r["total_ms"] for r in oks if r.get("total_ms") is not None]
        ttfts = [r["ttft_ms"] for r in oks if r.get("ttft_ms") is not None]
        tpss = [r["tps"] for r in oks if r.get("tps")]
        srt = sorted(totals)
        p95 = srt[min(len(srt) - 1, int(round(0.95 * (len(srt) - 1))))] if srt else 0.0
        p50 = statistics.median(srt) if srt else 0.0
        out[model] = {
            "model": model,
            "count": len(rs),
            "ok": len(oks),
            "fail": len(rs) - len(oks),
            "success_rate": (len(oks) / len(rs) * 100.0) if rs else 0.0,
            "avg_total": statistics.mean(totals) if totals else 0.0,
            "p50_total": p50,
            "p95_total": p95,
            "min_total": min(totals) if totals else 0.0,
            "max_total": max(totals) if totals else 0.0,
            "avg_ttft": statistics.mean(ttfts) if ttfts else 0.0,
            "avg_tps": statistics.mean(tpss) if tpss else 0.0,
            "total_time_s": sum(r.get("total_ms") or 0.0 for r in rs) / 1000.0,
        }
    return out


# --------------------------------------------------------------------------- #
# 压测子进程
#
# 为什么用子进程而不是线程：
# Python 的 GIL 意味着，几十个网络线程在 socket 上阻塞/唤醒时，
# 主线程（UI）要等很久才能拿到 GIL，界面就表现为"卡死无响应"。
# 实测（100 并发、5000 请求）：
#   线程方案 -> UI 最大延迟 6~22 秒（卡死）
#   进程方案 -> UI 最大延迟 0.05 秒（完全流畅）
# 把网络 I/O 放到独立进程，UI 进程只负责收结果和画界面，GIL 就不会打架。
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# 压测工作进程
#
# 为什么用独立进程：Python 的 GIL 意味着，几十个网络线程在 socket 上阻塞/
# 唤醒时，主线程（UI）要等很久才能拿到 GIL。实测 50 并发真实 API 时，
# UI 线程最长被卡住 30 秒 —— 表格分页解决了渲染开销，但解决不了这个。
#
# 把网络 I/O 放到独立进程，UI 进程只负责收结果和画界面，GIL 就不会打架。
# 进程之间用一行 JSON 配置 + 逐行 JSON 结果通信，简单可靠。
# --------------------------------------------------------------------------- #
def _run_bench(settings, emit):
    """在工作进程里跑压测。每完成一个请求就 emit 一条结果。"""
    from concurrent.futures import ThreadPoolExecutor, FIRST_COMPLETED, wait

    base = settings["base"]
    key = settings["key"]
    chat_path = settings["chat_path"]
    api_format = settings.get("api_format") or "chat"
    models = settings["models"]
    users = settings["users"]
    per_user = settings["per_user"]
    timeout = settings["timeout"]
    maxtok = settings["maxtok"]
    use_stream = settings["use_stream"]
    effort = settings["effort"]
    prompt = settings["prompt"]
    random_mode = settings["random_mode"]
    add_suffix = settings["add_suffix"]
    prompt_lib = settings["prompt_lib"]
    max_workers = settings["max_workers"]
    stop_file = settings.get("stop_file")
    # 代理配置（主进程传来的）
    set_proxy(settings.get("proxy") or "", ignore_ssl=settings.get("ignore_ssl", False))

    task_list = []
    for m in models:
        for _ in range(users * per_user):
            task_list.append(m)
    total_tasks = len(task_list)

    lock = threading.Lock()
    state = {"done": 0}

    def cancelled():
        if stop_file:
            try:
                return os.path.exists(stop_file)
            except Exception:
                return False
        return False

    def one_request(model):
        if cancelled():
            return None
        try:
            p = pick_prompt(prompt_lib, prompt, random_mode, add_suffix)
        except Exception:
            p = prompt
        # 编码保险：去掉不能编码成 UTF-8 的字符（如代理字符），
        # 否则服务端会因非法 UTF-8 直接返回 500
        p = _sanitize_text(p)
        try:
            rec = chat_once(base, key, model, p, chat_path,
                            timeout, max_tokens=maxtok, use_stream=use_stream,
                            reasoning_effort=effort, api_format=api_format)
        except Exception as e:
            rec = {"model": model, "ok": False, "error": str(e), "total_ms": 0,
                   "ttft_ms": None, "tokens": 0, "tps": 0.0, "status": None}
        rec["prompt_used"] = p
        rec["effort_used"] = effort or _T("默认")
        with lock:
            state["done"] += 1
        return rec

    pool = ThreadPoolExecutor(max_workers=max_workers)
    pending = set()
    nxt = 0

    def submit_more():
        nonlocal nxt
        while (not cancelled() and len(pending) < max_workers * 2
               and nxt < total_tasks):
            m = task_list[nxt]
            nxt += 1
            pending.add(pool.submit(one_request, m))

    try:
        submit_more()
        while pending and not cancelled():
            done_f, pending = wait(pending, timeout=0.2, return_when=FIRST_COMPLETED)
            for f in done_f:
                try:
                    rec = f.result()
                except Exception as e:
                    rec = {"model": "?", "ok": False, "error": str(e), "total_ms": 0,
                           "ttft_ms": None, "tokens": 0, "tps": 0.0, "status": None}
                if rec is not None:
                    emit(rec, state["done"], total_tasks)
            submit_more()
    finally:
        try:
            pool.shutdown(wait=False)
        except Exception:
            pass
    emit(None, state["done"], total_tasks)   # None 表示结束


def _worker_main():
    """--worker 模式：作为独立压测进程运行。

    从 stdin 读一行 JSON 配置，向 stdout 逐行输出 JSON 结果。

    编码说明：这里用二进制模式读 stdin 再显式按 UTF-8 解码。
    打包后的 EXE 在 Windows 上，sys.stdin.encoding 可能是系统 ANSI 代码页
    （GBK），直接 readline() 会把中文提示词解成乱码
    （"用一句话介绍你自己。" -> "鐢ㄤ竴鍙ヨ瘽..."），
    而乱码里的代理字符是非法 UTF-8，服务端会直接返回 500。
    显式指定 UTF-8 就不受系统代码页影响了。
    """
    try:
        buf = sys.stdin.buffer.readline()
    except Exception:
        try:
            buf = sys.stdin.readline().encode("utf-8", "replace")
        except Exception:
            return
    if not buf:
        return
    try:
        line = buf.decode("utf-8", "replace")
        settings = json.loads(line)
    except Exception:
        return

    lock = threading.Lock()

    def emit(rec, done, total):
        # 用二进制写 + 显式 UTF-8 编码：
        # 打包后的 EXE 在 Windows 上 sys.stdout.encoding 可能是 GBK，
        # 中文错误信息会变成乱码。二进制写可以彻底避开。
        # ensure_ascii=True 让 JSON 全是 ASCII，跨进程零编码风险。
        try:
            data = (json.dumps({"rec": rec, "done": done, "total": total},
                               ensure_ascii=True) + "\n").encode("ascii", "replace")
            with lock:
                sys.stdout.buffer.write(data)
                sys.stdout.buffer.flush()
        except Exception:
            pass

    try:
        _run_bench(settings, emit)
    except Exception as e:
        try:
            data = (json.dumps({"error": str(e)}, ensure_ascii=True) + "\n").encode("ascii", "replace")
            with lock:
                sys.stdout.buffer.write(data)
                sys.stdout.buffer.flush()
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# 系统托盘 & 单实例（仅 Windows 生效；全部 ctypes 调用，无第三方依赖）
#
# 行为：
#   - 标题栏 X / Alt+F4 → 隐藏到右下角托盘，程序继续在后台运行
#   - 托盘左键单击/双击 → 重新显示主界面
#   - 托盘右键 → 菜单「显示主界面 / 退出」，点「退出」才真正退出
#   - 单实例互斥量：第二次启动不会再开窗口，只唤醒已有实例显示主界面
# --------------------------------------------------------------------------- #
_TRAY_MUTEX_NAME = "Local\\ModelBench_SingleInstance_v1"
_TRAY_EVENT_NAME = "Local\\ModelBench_ShowEvent_v1"

_k32 = _user32 = _shell32 = None
_single_mutex_handle = None      # 进程存活期间必须一直持有，不能释放
_show_event_handle = None

if os.name == "nt" and ctypes is not None:
    try:
        from ctypes import wintypes as _wt
        _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _user32 = ctypes.WinDLL("user32", use_last_error=True)
        _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    except Exception:
        _k32 = _user32 = _shell32 = None

_TrayIcon = None    # 非 Windows 时为 None，界面自动退化为「关闭即退出」


if _k32 is not None:
    class _GUID(ctypes.Structure):
        _fields_ = [("Data1", _wt.DWORD), ("Data2", _wt.WORD),
                    ("Data3", _wt.WORD), ("Data4", ctypes.c_ubyte * 8)]

    class _NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", _wt.DWORD),
            ("hWnd", _wt.HWND),
            ("uID", _wt.UINT),
            ("uFlags", _wt.UINT),
            ("uCallbackMessage", _wt.UINT),
            ("hIcon", _wt.HICON),
            ("szTip", ctypes.c_wchar * 128),
            ("dwState", _wt.DWORD),
            ("dwStateMask", _wt.DWORD),
            ("szInfo", ctypes.c_wchar * 256),
            ("uTimeoutOrVersion", _wt.UINT),
            ("szInfoTitle", ctypes.c_wchar * 64),
            ("dwInfoFlags", _wt.DWORD),
            ("guidItem", _GUID),
            ("hBalloonIcon", _wt.HICON),
        ]

    class _WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", _wt.UINT),
            ("style", _wt.UINT),
            ("lpfnWndProc", ctypes.WINFUNCTYPE(ctypes.c_ssize_t, _wt.HWND, _wt.UINT,
                                               _wt.WPARAM, _wt.LPARAM)),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", _wt.HINSTANCE),
            ("hIcon", _wt.HICON),
            ("hCursor", _wt.HANDLE),
            ("hbrBackground", _wt.HBRUSH),
            ("lpszMenuName", _wt.LPCWSTR),
            ("lpszClassName", _wt.LPCWSTR),
            ("hIconSm", _wt.HICON),
        ]

    def _setup_win32_protos():
        """统一声明 Win32 函数参数类型：64 位下不声明 argtypes 会把句柄截断成 32 位。"""
        k32, u32, sh32 = _k32, _user32, _shell32
        PTR = ctypes.c_size_t   # UINT_PTR（菜单项 ID 等指针宽度整数）
        k32.CreateMutexW.argtypes = [_wt.LPVOID, _wt.BOOL, _wt.LPCWSTR]
        k32.CreateMutexW.restype = _wt.HANDLE
        k32.CloseHandle.argtypes = [_wt.HANDLE]
        k32.CloseHandle.restype = _wt.BOOL
        k32.CreateEventW.argtypes = [_wt.LPVOID, _wt.BOOL, _wt.BOOL, _wt.LPCWSTR]
        k32.CreateEventW.restype = _wt.HANDLE
        k32.OpenEventW.argtypes = [_wt.DWORD, _wt.BOOL, _wt.LPCWSTR]
        k32.OpenEventW.restype = _wt.HANDLE
        k32.SetEvent.argtypes = [_wt.HANDLE]
        k32.SetEvent.restype = _wt.BOOL
        k32.WaitForSingleObject.argtypes = [_wt.HANDLE, _wt.DWORD]
        k32.WaitForSingleObject.restype = _wt.DWORD
        k32.GetModuleHandleW.argtypes = [_wt.LPCWSTR]
        k32.GetModuleHandleW.restype = _wt.HMODULE
        k32.GetModuleFileNameW.argtypes = [_wt.HMODULE, _wt.LPWSTR, _wt.DWORD]
        k32.GetModuleFileNameW.restype = _wt.DWORD
        u32.DefWindowProcW.argtypes = [_wt.HWND, _wt.UINT, _wt.WPARAM, _wt.LPARAM]
        u32.DefWindowProcW.restype = ctypes.c_ssize_t
        u32.CreateWindowExW.argtypes = [_wt.DWORD, _wt.LPCWSTR, _wt.LPCWSTR, _wt.DWORD,
                                        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        _wt.HWND, _wt.HMENU, _wt.HINSTANCE, _wt.LPVOID]
        u32.CreateWindowExW.restype = _wt.HWND
        u32.DestroyWindow.argtypes = [_wt.HWND]
        u32.DestroyWindow.restype = _wt.BOOL
        u32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
        u32.RegisterClassExW.restype = _wt.ATOM
        u32.UnregisterClassW.argtypes = [_wt.LPCWSTR, _wt.HINSTANCE]
        u32.UnregisterClassW.restype = _wt.BOOL
        u32.GetMessageW.argtypes = [ctypes.POINTER(_wt.MSG), _wt.HWND, _wt.UINT, _wt.UINT]
        u32.GetMessageW.restype = ctypes.c_int
        u32.TranslateMessage.argtypes = [ctypes.POINTER(_wt.MSG)]
        u32.DispatchMessageW.argtypes = [ctypes.POINTER(_wt.MSG)]
        u32.DispatchMessageW.restype = ctypes.c_ssize_t
        u32.PostQuitMessage.argtypes = [ctypes.c_int]
        u32.PostMessageW.argtypes = [_wt.HWND, _wt.UINT, _wt.WPARAM, _wt.LPARAM]
        u32.PostMessageW.restype = _wt.BOOL
        u32.SetForegroundWindow.argtypes = [_wt.HWND]
        u32.GetCursorPos.argtypes = [ctypes.POINTER(_wt.POINT)]
        u32.CreatePopupMenu.argtypes = []
        u32.CreatePopupMenu.restype = _wt.HMENU
        u32.AppendMenuW.argtypes = [_wt.HMENU, _wt.UINT, PTR, _wt.LPCWSTR]
        u32.AppendMenuW.restype = _wt.BOOL
        u32.TrackPopupMenu.argtypes = [_wt.HMENU, _wt.UINT, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, _wt.HWND, _wt.LPVOID]
        u32.TrackPopupMenu.restype = ctypes.c_int
        u32.DestroyMenu.argtypes = [_wt.HMENU]
        u32.DestroyMenu.restype = _wt.BOOL
        u32.LoadIconW.argtypes = [_wt.HINSTANCE, ctypes.c_void_p]
        u32.LoadIconW.restype = _wt.HICON
        u32.DestroyIcon.argtypes = [_wt.HICON]
        u32.DestroyIcon.restype = _wt.BOOL
        u32.RegisterWindowMessageW.argtypes = [_wt.LPCWSTR]
        u32.RegisterWindowMessageW.restype = _wt.UINT
        sh32.Shell_NotifyIconW.argtypes = [_wt.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
        sh32.Shell_NotifyIconW.restype = _wt.BOOL
        sh32.ExtractIconExW.argtypes = [_wt.LPCWSTR, ctypes.c_int,
                                        ctypes.POINTER(_wt.HICON), ctypes.POINTER(_wt.HICON),
                                        _wt.UINT]
        sh32.ExtractIconExW.restype = _wt.UINT

    _setup_win32_protos()

    class _TrayIcon(object):
        """系统托盘图标：后台线程建隐藏窗口 + Shell_NotifyIconW + 自己的消息循环。

        回调只调用传入的 Python 函数（外部只往 Tk 主线程队列投消息），
        绝不在这个线程里碰 tkinter 控件。
        """

        WM_TRAY = 0x8001          # WM_APP + 1，托盘回调消息
        CMD_SHOW = 1
        CMD_QUIT = 2
        TRAY_ID = 1

        def __init__(self, tip, menu_show, menu_quit, on_show, on_quit):
            self.tip = str(tip or "model-bench")
            self.menu_show = str(menu_show or "Show")
            self.menu_quit = str(menu_quit or "Exit")
            self._on_show = on_show
            self._on_quit = on_quit
            self.hwnd = None
            self._hicon = None
            self._thread = None
            self._ready = threading.Event()
            self._ok = False
            self._cls_name = "ModelBenchTrayWnd"
            self._wndproc_ref = None      # 持有回调引用，防止被 GC 回收
            self._taskbar_created = 0

        # ---------------- 对外接口 ----------------
        def start(self, timeout=3.0):
            if _k32 is None or _user32 is None or _shell32 is None:
                return False
            self._thread = threading.Thread(target=self._run, name="tray-icon", daemon=True)
            self._thread.start()
            self._ready.wait(timeout)
            return bool(self._ok and self.alive)

        @property
        def alive(self):
            t = self._thread
            return bool(self._ok and t is not None and t.is_alive())

        def notify(self, title, text):
            """气泡提示（Win11 显示为系统通知）；失败不影响功能。"""
            if not self.hwnd:
                return False
            try:
                nid = _NOTIFYICONDATAW()
                nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
                nid.hWnd = self.hwnd
                nid.uID = self.TRAY_ID
                nid.uFlags = 0x0010          # NIF_INFO
                nid.szInfoTitle = str(title or "")[:63]
                nid.szInfo = str(text or "")[:255]
                nid.dwInfoFlags = 0x1       # NIIF_INFO
                return bool(_shell32.Shell_NotifyIconW(1, ctypes.byref(nid)))  # NIM_MODIFY
            except Exception:
                return False

        def set_labels(self, tip=None, menu_show=None, menu_quit=None):
            """切换语言后更新托盘悬停提示与右键菜单文案（线程安全）。"""
            if menu_show is not None:
                self.menu_show = str(menu_show)
            if menu_quit is not None:
                self.menu_quit = str(menu_quit)
            if tip is not None:
                self.tip = str(tip)[:127]
                self._update_tip()

        def _update_tip(self):
            if not self.hwnd:
                return
            try:
                nid = _NOTIFYICONDATAW()
                nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
                nid.hWnd = self.hwnd
                nid.uID = self.TRAY_ID
                nid.uFlags = 0x0004          # NIF_TIP
                nid.szTip = self.tip
                _shell32.Shell_NotifyIconW(1, ctypes.byref(nid))   # NIM_MODIFY
            except Exception:
                pass

        def stop(self):
            """让托盘线程退出（移除图标、结束消息循环）。"""
            try:
                if self.hwnd:
                    _user32.PostMessageW(self.hwnd, 0x0010, 0, 0)   # WM_CLOSE
            except Exception:
                pass
            t = self._thread
            if t is not None and t.is_alive():
                t.join(timeout=1.0)

        # ---------------- 线程内部 ----------------
        def _run(self):
            u32 = _user32
            ok = False
            hinst = None
            registered = False
            try:
                self._taskbar_created = u32.RegisterWindowMessageW("TaskbarCreated") or 0
                hinst = _k32.GetModuleHandleW(None)
                self._hicon = self._load_icon()
                WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, _wt.HWND, _wt.UINT,
                                             _wt.WPARAM, _wt.LPARAM)
                self._wndproc_ref = WNDPROC(self._wndproc)
                wc = _WNDCLASSEXW()
                wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
                wc.lpfnWndProc = self._wndproc_ref
                wc.hInstance = hinst
                wc.lpszClassName = self._cls_name
                registered = bool(u32.RegisterClassExW(ctypes.byref(wc)))
                self.hwnd = u32.CreateWindowExW(0, self._cls_name, self._cls_name, 0,
                                                0, 0, 0, 0, None, None, hinst, None)
                ok = bool(self.hwnd) and self._add_icon()
            except Exception:
                ok = False
            self._ok = ok
            self._ready.set()
            if not ok:
                if registered and hinst:
                    try:
                        u32.UnregisterClassW(self._cls_name, hinst)
                    except Exception:
                        pass
                return
            try:
                msg = _wt.MSG()
                while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    u32.TranslateMessage(ctypes.byref(msg))
                    u32.DispatchMessageW(ctypes.byref(msg))
            except Exception:
                pass
            finally:
                self._remove_icon()
                if registered and hinst:
                    try:
                        u32.UnregisterClassW(self._cls_name, hinst)
                    except Exception:
                        pass

        def _load_icon(self):
            # 优先取 exe 自带图标；取不到（例如 python 直接跑、或 exe 无图标资源）用系统默认图标
            try:
                buf = ctypes.create_unicode_buffer(1024)
                _k32.GetModuleFileNameW(None, buf, 1024)
                large = _wt.HICON()
                small = _wt.HICON()
                n = _shell32.ExtractIconExW(buf.value, 0, ctypes.byref(large),
                                            ctypes.byref(small), 1)
                if small.value:
                    try:
                        _user32.DestroyIcon(small.value)
                    except Exception:
                        pass
                if n and large.value:
                    return large.value
            except Exception:
                pass
            try:
                return _user32.LoadIconW(None, ctypes.c_void_p(32512))   # IDI_APPLICATION
            except Exception:
                return None

        def _add_icon(self):
            try:
                nid = _NOTIFYICONDATAW()
                nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
                nid.hWnd = self.hwnd
                nid.uID = self.TRAY_ID
                nid.uFlags = 0x0001 | 0x0002 | 0x0004   # NIF_MESSAGE | NIF_ICON | NIF_TIP
                nid.uCallbackMessage = self.WM_TRAY
                nid.hIcon = self._hicon or None
                nid.szTip = self.tip[:127]
                return bool(_shell32.Shell_NotifyIconW(0, ctypes.byref(nid)))  # NIM_ADD
            except Exception:
                return False

        def _remove_icon(self):
            if not self.hwnd:
                return
            try:
                nid = _NOTIFYICONDATAW()
                nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
                nid.hWnd = self.hwnd
                nid.uID = self.TRAY_ID
                _shell32.Shell_NotifyIconW(2, ctypes.byref(nid))   # NIM_DELETE
            except Exception:
                pass

        def _wndproc(self, hwnd, msg, wparam, lparam):
            try:
                if msg == self.WM_TRAY:
                    ev = int(lparam) & 0xFFFF
                    if ev in (0x0202, 0x0203):              # WM_LBUTTONUP / WM_LBUTTONDBLCLK
                        self._fire(self._on_show)
                    elif ev in (0x0205, 0x007B):            # WM_RBUTTONUP / WM_CONTEXTMENU
                        self._popup_menu(hwnd)
                    return 0
                if self._taskbar_created and msg == self._taskbar_created:
                    # 资源管理器重启后托盘图标会消失，收到广播重新加回来
                    self._add_icon()
                    return 0
                if msg == 0x0010:                           # WM_CLOSE
                    self._remove_icon()
                    _user32.DestroyWindow(hwnd)
                    return 0
                if msg == 0x0002:                           # WM_DESTROY
                    _user32.PostQuitMessage(0)
                    return 0
            except Exception:
                pass
            return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        def _fire(self, cb):
            try:
                if cb is not None:
                    cb()
            except Exception:
                pass

        def _popup_menu(self, hwnd):
            u32 = _user32
            menu = None
            try:
                menu = u32.CreatePopupMenu()
                u32.AppendMenuW(menu, 0x0000, self.CMD_SHOW, self.menu_show)   # MF_STRING
                u32.AppendMenuW(menu, 0x0800, 0, None)                         # MF_SEPARATOR
                u32.AppendMenuW(menu, 0x0000, self.CMD_QUIT, self.menu_quit)
                pt = _wt.POINT()
                u32.GetCursorPos(ctypes.byref(pt))
                u32.SetForegroundWindow(hwnd)
                cmd = u32.TrackPopupMenu(menu, 0x0100 | 0x0002,  # TPM_RETURNCMD | TPM_RIGHTBUTTON
                                         pt.x, pt.y, 0, hwnd, None)
                u32.PostMessageW(hwnd, 0x0000, 0, 0)             # WM_NULL：菜单关闭后正确失去焦点
                if cmd == self.CMD_SHOW:
                    self._fire(self._on_show)
                elif cmd == self.CMD_QUIT:
                    self._fire(self._on_quit)
            except Exception:
                pass
            finally:
                if menu:
                    try:
                        u32.DestroyMenu(menu)
                    except Exception:
                        pass

    _TrayIcon = _TrayIcon


def _acquire_single_instance():
    """单实例互斥量。返回 "primary"（首次运行）或 "secondary"（已有实例在跑）。"""
    global _single_mutex_handle
    if _k32 is None:
        return "primary"
    try:
        ctypes.set_last_error(0)
        h = _k32.CreateMutexW(None, False, _TRAY_MUTEX_NAME)
        if not h:
            return "primary"        # 拿不到互斥量时宁可不拦，避免程序完全打不开
        if ctypes.get_last_error() == 183:      # ERROR_ALREADY_EXISTS
            _k32.CloseHandle(h)
            return "secondary"
        _single_mutex_handle = h
        return "primary"
    except Exception:
        return "primary"


def _create_show_event():
    """创建唤醒事件（自动复位）。已有实例监听它；第二次启动 SetEvent 即唤醒。"""
    global _show_event_handle
    if _k32 is None:
        return None
    try:
        _show_event_handle = _k32.CreateEventW(None, False, False, _TRAY_EVENT_NAME)
        return _show_event_handle
    except Exception:
        return None


def _signal_existing_instance():
    """第二次启动：通知已有实例把主界面显示出来。刚启动可能还没建好事件，重试几秒。"""
    if _k32 is None:
        return False
    try:
        for _ in range(30):
            h = _k32.OpenEventW(0x0002, False, _TRAY_EVENT_NAME)    # EVENT_MODIFY_STATE
            if h:
                _k32.SetEvent(h)
                _k32.CloseHandle(h)
                return True
            time.sleep(0.1)
    except Exception:
        pass
    return False


def _start_show_listener(app, stop_event):
    """后台线程等待唤醒事件，收到后把「显示主界面」投递到 Tk 主线程消息队列。"""
    h = _show_event_handle
    if _k32 is None or not h:
        return None

    def _run():
        while not stop_event.is_set():
            try:
                r = _k32.WaitForSingleObject(h, 300)
            except Exception:
                break
            if r == 0:      # WAIT_OBJECT_0
                try:
                    app._q.put(("tray_show",))
                except Exception:
                    pass

    t = threading.Thread(target=_run, name="show-listener", daemon=True)
    t.start()
    return t


# --------------------------------------------------------------------------- #
# GUI
# --------------------------------------------------------------------------- #
class ModelList(tk.Canvas):
    """模型列表（自绘）：[☑] 模型名称        类型

    用 Canvas 自绘而不是 ttk.Treeview：Treeview 的 tag 只能给整行同色，
    这里只给「模型 ID」一列的文字着色（可用=绿 / 不可用=橙），
    勾选符号和类型列保持默认色。
    """

    ROW_H = 24
    HEAD_H = 24
    CHK_W = 34           # 勾选列宽
    TYPE_W = 110         # 类型列宽（面板太窄时自动隐藏）
    NAME_GAP = 6         # 勾选列与模型名之间的间距
    MIN_W_FOR_TYPE = 340 # 宽度不足时隐藏类型列，把空间让给模型名
    SEL_BG = "#cce4f7"   # 单击选中行的浅蓝底色
    OK_FG = "#0b7a3b"    # 可用 = 绿
    BAD_FG = "#c76a00"   # 不可用 / 出错 = 橙
    NAME_FG = "#1a1a1a"  # 无检测结果 = 默认黑

    def __init__(self, master, on_toggle=None):
        super().__init__(master, bg="#ffffff", bd=0, highlightthickness=1,
                         highlightbackground="#a6a6a6", highlightcolor="#a6a6a6",
                         takefocus=0)
        self._on_toggle = on_toggle
        self._rows = []      # [{model, kind, checked, status}] status: "" / "ok" / "bad"
        self._offset = 0     # 纵向滚动偏移（像素）
        self._sel = None     # 单击选中的模型（仅高亮）
        self._vsb = None     # 关联的纵向滚动条
        self._font = tkfont.Font(root=self, family="Microsoft YaHei UI", size=9)
        self._font_b = tkfont.Font(root=self, family="Microsoft YaHei UI", size=9, weight="bold")
        self.bind("<Configure>", lambda e: self._redraw())
        self.bind("<Button-1>", self._on_click)
        self.bind("<Double-1>", lambda e: self._on_click(e, dbl=True))
        self.bind("<MouseWheel>", self._on_wheel)
        self.bind("<Button-4>", lambda e: self._scroll(-3))
        self.bind("<Button-5>", lambda e: self._scroll(3))

    # ---------------- 滚动条联动 ----------------
    def attach_scrollbar(self, sb):
        self._vsb = sb
        self._update_scrollbar()

    def yscroll(self, *args):
        """给 ttk.Scrollbar(orient='vertical', command=...) 用。"""
        if not args:
            return (0.0, 1.0)
        try:
            op = args[0]
            if op == "moveto":
                frac = float(args[1])
                h = self.winfo_height()
                body_h = max(1, h - self.HEAD_H)
                total = max(1, len(self._rows) * self.ROW_H)
                max_off = max(0, total - body_h)
                new = int(round(frac * total))
                self._offset = max(0, min(max_off, new))
                self._redraw()
            elif op == "scroll":
                amount = int(float(args[1]))
                what = args[2] if len(args) > 2 else "units"
                if what == "pages":
                    h = self.winfo_height()
                    body_h = max(1, h - self.HEAD_H)
                    rows = max(1, int(body_h // self.ROW_H) - 1)
                else:
                    rows = 1
                self._scroll(amount * rows)
        except Exception:
            pass

    def _update_scrollbar(self):
        sb = self._vsb
        if sb is None:
            return
        try:
            h = self.winfo_height()
            body_h = max(1, h - self.HEAD_H)
            total = len(self._rows) * self.ROW_H
            if total <= body_h or h <= self.HEAD_H + 1:
                sb.set(0.0, 1.0)
            else:
                first = self._offset / float(total)
                last = (self._offset + body_h) / float(total)
                sb.set(first, min(1.0, last))
        except Exception:
            pass

    # ---------------- 数据 ----------------
    def set_rows(self, rows):
        self._rows = list(rows)
        self._offset = 0
        self._sel = None
        self._redraw()

    def set_checked(self, model, checked):
        for r in self._rows:
            if r.get("model") == model:
                r["checked"] = bool(checked)
                break
        self._redraw()

    # ---------------- 布局辅助 ----------------
    def _type_x(self, w):
        """类型列起点 x；面板太窄时返回 None（隐藏类型列）"""
        if w < self.MIN_W_FOR_TYPE:
            return None
        return w - self.TYPE_W - 2

    def _fit(self, text, font, maxw):
        """按像素宽度截断文本并补省略号"""
        if maxw <= 0:
            return ""
        if font.measure(text) <= maxw:
            return text
        ell = "…"
        s = text
        while s and font.measure(s + ell) > maxw:
            s = s[:-1]
        return s + ell

    # ---------------- 绘制 ----------------
    def _redraw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 1 or h <= 1:
            return
        top = self.HEAD_H
        body_h = max(1, h - top)
        total = len(self._rows) * self.ROW_H
        self._offset = max(0, min(self._offset, max(0, total - body_h)))
        first = self._offset // self.ROW_H
        last = min(len(self._rows), (self._offset + body_h) // self.ROW_H + 2)
        for i in range(first, last):
            y = top + i * self.ROW_H - self._offset
            if y + self.ROW_H <= top:
                continue
            self._draw_row(self._rows[i], y, w)
        # 表头最后画：盖住滚到表头区域上方的半行
        self._draw_header(w)
        self._update_scrollbar()

    def _draw_header(self, w):
        top = self.HEAD_H
        self.create_rectangle(0, 0, w, top, fill="#f4f4f4", outline="")
        self.create_line(0, top, w, top, fill="#d0d0d0")
        self.create_line(self.CHK_W, 4, self.CHK_W, top - 4, fill="#d9d9d9")
        cy = top / 2.0
        self.create_text(self.CHK_W / 2.0, cy, text=_T("选"), font=self._font_b, fill="#222222")
        self.create_text(self.CHK_W + self.NAME_GAP, cy, text=_T("模型 ID"),
                         font=self._font_b, fill="#222222", anchor="w")
        type_x = self._type_x(w)
        if type_x is not None:
            self.create_line(type_x, 4, type_x, top - 4, fill="#d9d9d9")
            self.create_text(type_x + 6, cy, text=_T("类型"),
                             font=self._font_b, fill="#222222", anchor="w")

    def _draw_row(self, r, y, w):
        cy = y + self.ROW_H / 2.0
        model = str(r.get("model") or "")
        if self._sel == model:
            self.create_rectangle(0, y + 1, w, y + self.ROW_H - 1, fill=self.SEL_BG, outline="")
        # 勾选符号：固定默认色
        self.create_text(self.CHK_W / 2.0, cy, text=(CHECK_ON if r.get("checked") else CHECK_OFF),
                         font=self._font, fill="#222222")
        type_x = self._type_x(w)
        name_x = self.CHK_W + self.NAME_GAP
        right = (type_x - 6) if type_x is not None else (w - 6)
        name = self._fit(model, self._font, max(24, right - name_x))
        # 只有模型名这一列按检测结果着色
        status = r.get("status") or ""
        if status == "ok":
            fg = self.OK_FG
        elif status == "bad":
            fg = self.BAD_FG
        else:
            fg = self.NAME_FG
        self.create_text(name_x, cy, text=name, font=self._font, fill=fg, anchor="w")
        if type_x is not None:
            self.create_text(type_x + 6, cy, text=str(r.get("kind") or ""),
                             font=self._font, fill="#555555", anchor="w")

    # ---------------- 交互 ----------------
    def _row_at(self, ey):
        if ey < self.HEAD_H:
            return -1
        idx = int((ey - self.HEAD_H + self._offset) // self.ROW_H)
        return idx if 0 <= idx < len(self._rows) else -1

    def _on_click(self, event, dbl=False):
        idx = self._row_at(event.y)
        if idx < 0:
            return
        r = self._rows[idx]
        if dbl or event.x <= self.CHK_W:
            if self._on_toggle:
                self._on_toggle(r.get("model"))
            return
        self._sel = r.get("model")
        self._redraw()

    def _on_wheel(self, event):
        d = getattr(event, "delta", 0) or 0
        if not d:
            return
        steps = int(d / 120) if abs(d) >= 120 else (1 if d > 0 else -1)
        # Windows 下滚轮上滑 delta>0，应显示更靠前的行（offset 减小），故取负
        self._scroll(-steps * 3)

    def _scroll(self, n_rows):
        if not self._rows:
            return
        body_h = max(1, self.winfo_height() - self.HEAD_H)
        max_off = max(0, len(self._rows) * self.ROW_H - body_h)
        new = max(0, min(max_off, self._offset + n_rows * self.ROW_H))
        if new != self._offset:
            self._offset = new
            self._redraw()


class BenchApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.profiles = []            # 保存的多个地址/Key 方案
        self.active_profile = ""      # 当前选中的方案名
        self._prof_dlg = None         # 配置方案弹窗（仅用于测试/定位）
        self._tray = None             # 系统托盘图标（Windows 下由 init_tray 创建）
        self._tray_hint_shown = False # 隐藏到托盘的气泡提示只弹一次
        self.close_to_tray = True     # 系统设置：关闭窗口时最小化到托盘
        self.autostart = False        # 系统设置：开机自启动（注册表为准，此处仅缓存）
        self._sys_dlg = None          # 系统设置弹窗
        self._show_listener_stop = threading.Event()
        # GIL 切换间隔调小：压测时几十个网络线程在跑，默认 5ms 间隔会让
        # UI 线程迟迟拿不到 GIL，表现为界面卡住。1ms 能保持界面响应。
        try:
            sys.setswitchinterval(0.001)
        except Exception:
            pass
        # 语言：优先读配置文件；没有则弹选择框。
        # 必须在 build_ui() 之前，界面文字才会用正确的语言绘制。
        self._init_language()
        self.title(self.app_name())
        self.geometry("1360x820")
        self.minsize(1100, 680)

        self.cfg = self.load_config()
        self.models = []                 # 全量模型
        self.checked = set()             # 已勾选模型
        self.filter_text = ""
        self.records = []                # 明细结果
        self.summary = {}
        self.cancel_event = threading.Event()
        self.running = False
        self.run_id = 0              # 运行代号，用于丢弃停止后的残留数据
        self._hist_dlg = None        # 检测历史弹窗
        self._rows_capped = False
        self._rows_capped_notified = False
        self._q = queue.Queue()
        self.sort_state = {}             # treeview id -> (col, reverse)
        self._proc = None                # 压测工作进程
        self._stop_file = None           # 子进程的停止标记文件
        self.probe_results = {}          # 模型检测结果 {model: {status, latency_ms, ...}}
        self.probe_history = self._load_probe_history()  # 持久化的检测历史统计
        # 检测历史弹窗的排序规则（col/rev），持久化到 config.json
        self.history_sort = {"col": "", "rev": False}
        try:
            hs = (self.cfg or {}).get("history_sort")
            if isinstance(hs, dict):
                self.history_sort = {"col": str(hs.get("col") or ""), "rev": bool(hs.get("rev"))}
        except Exception:
            pass
        # 检测历史弹窗上次拖动后的宽高（持久化，下次按这个尺寸居中打开）
        self.history_size = None
        try:
            hs = (self.cfg or {}).get("history_size")
            if isinstance(hs, (list, tuple)) and len(hs) == 2:
                hw, hh = int(hs[0]), int(hs[1])
                if hw >= 680 and hh >= 380:
                    self.history_size = [hw, hh]
        except Exception:
            pass
        self._probe_gen = 0              # 检测轮次代号，丢弃过期结果
        self._probe_checking = False
        self.auto_interval = 0           # 模型自动检测间隔（分钟，0=关闭）
        self._auto_job = None            # after() 定时器句柄
        self._auto_probe_after_sync = False  # 自动检测等本轮同步完成后接着检测
        self._wl_busy = False                # sub2api 白名单联动是否正在写入
        self._auto_sync_busy = False         # 定时检测后自动同步上游模型是否正在执行

        self.build_style()
        self.build_ui()
        self.load_config_to_ui()
        self._cfg_ready = False
        self.restore_cached_models()
        self._cfg_ready = True
        self.restore_window_state()
        self._track_window_state()   # 窗口尺寸/位置/最大化状态变化时实时记住
        self.after(100, self._drain_queue)
        self._schedule_auto_probe()  # 配置里设了自动检测间隔则恢复定时

    def restore_cached_models(self):
        """从 config.json 恢复上次同步下来的模型与勾选状态（不用重新联网即可开测）"""
        cached = self.cfg.get("models") or []
        if not isinstance(cached, list) or not cached:
            self.update_calc_label()
            return
        self.models = [str(m) for m in cached if isinstance(m, (str, int, float))]
        raw_checked = self.cfg.get("checked") or []
        self.checked = set(str(m) for m in raw_checked if isinstance(m, (str, int, float)))
        # 勾选集合里可能有已下线的模型，过滤掉
        self.checked &= set(self.models)
        self.render_models()
        self.update_calc_label()
        # 重放器的模型下拉框也要填上缓存的模型
        if getattr(self, "replayer", None) is not None:
            try:
                self.replayer._reload_models()
            except Exception:
                pass
        # 状态栏不提示（没必要），详细信息写日志就行
        try:
            self.log(_T("从 %s 恢复 %d 个模型，已选 %d 个")
                     % (CONFIG_FILE, len(self.models), len(self.checked)))
        except Exception:
            pass

    # ---------------- 语言 ----------------
    def on_change_lang(self):
        """切换语言：保存设置后重建整个界面。"""
        new_lang = "en" if self.v_lang.get() == "English" else "zh"
        if new_lang == get_lang():
            return
        set_lang(new_lang)
        try:
            self.save_config()
        except Exception:
            pass
        self.rebuild_ui()

    def rebuild_ui(self):
        """重建界面（换语言用）。保留窗口位置和当前数据。"""
        try:
            if self.running:
                self.on_stop()
        except Exception:
            pass
        # 用 wm 的 geometry() 原文保存窗口位置：它对应窗口外框坐标，
        # 和恢复时 geometry() 的口径一致。之前用 winfo_rootx/rooty（客户区
        # 左上角）拼几何串，每次重建都会把标题栏高度再加一次，表现为
        # 切换语言后窗口一点点往下跳。
        geo_state = "normal"
        try:
            geo_state = self.state()
        except Exception:
            pass
        try:
            geo = self.geometry() if "zoomed" not in geo_state else ""
        except Exception:
            geo = ""
        # 记下需要保留的状态
        # 逐项取：某个属性不存在时只丢那一项，
        # 不能因为一个坏字段把整份状态都弄丢（曾经踩过这个坑）。
        state = {}
        for _k in ("base", "key", "auto_v1", "remember", "models_path",
                   "chat_path", "users", "per_user", "timeout", "maxtok",
                   "effort", "stream", "skip_ns", "prompt", "random_prompt",
                   "add_suffix", "filter", "sort_col", "api_format"):
            try:
                state[_k] = getattr(self, "v_" + _k).get()
            except Exception:
                pass
        try:
            state["prompt_lib"] = list(self.v_prompt_lib)
        except Exception:
            pass
        try:
            state["models"] = list(self.models)
            state["checked"] = set(self.checked)
        except Exception:
            pass
        try:
            state["probe_results"] = dict(self.probe_results or {})
        except Exception:
            pass
        state["geo"] = geo

        # 重建控件期间先停掉自动检测定时器，重建完成后再按当前间隔恢复
        job = getattr(self, "_auto_job", None)
        if job is not None:
            try:
                self.after_cancel(job)
            except Exception:
                pass
            self._auto_job = None

        # 拆掉所有子控件
        for w in self.winfo_children():
            try:
                w.destroy()
            except Exception:
                pass
        try:
            self.v_prompt_lib = []
            self.build_style()
            self.build_ui()
            # 恢复状态
            for k, v in state.items():
                if k in ("models", "checked", "geo", "prompt_lib", "probe_results"):
                    continue
                try:
                    var = getattr(self, "v_" + k, None)
                    if var is not None:
                        var.set(v)
                except Exception:
                    pass
            if state.get("prompt_lib"):
                try:
                    self.v_prompt_lib = list(state["prompt_lib"])
                    self.txt_prompts.delete("1.0", "end")
                    self.txt_prompts.insert("1.0", "\n".join(self.v_prompt_lib))
                except Exception:
                    pass
            self.probe_results = dict(state.get("probe_results") or {})
            if state.get("models"):
                self.models = list(state["models"])
                self.checked = set(state.get("checked") or set())
                self.render_models()
            if state.get("filter"):
                self.v_filter.set(state["filter"])
            self.update_calc_label()
            self.update_lib_count()
            if geo:
                try:
                    self.geometry(geo)
                except Exception:
                    pass
            if "zoomed" in geo_state:
                try:
                    self.state("zoomed")
                except Exception:
                    pass
            self.title(self.app_name())
            self._schedule_auto_probe()
            self.refresh_tray_text()
        except Exception as e:
            try:
                self.log("重建界面失败: %s" % e)
            except Exception:
                pass

    def app_name(self):
        """窗口标题（跟随语言）"""
        return APP_NAME if get_lang() == "zh" else APP_NAME_EN

    def _init_language(self):
        """确定界面语言。

        顺序：config.json 里的 lang -> 环境变量 -> 首次弹选择框。
        选择结果写回 config.json，之后不再询问。
        """
        lang = ""
        try:
            if os.path.exists(CONFIG_FILE):
                with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
                    lang = (json.load(f) or {}).get("lang", "") or ""
        except Exception:
            lang = ""
        if not lang:
            lang = os.environ.get("MODEL_BENCH_LANG", "") or ""
        if lang in ("zh", "en"):
            set_lang(lang)
        else:
            # 首次启动：默认中文。用户可以在界面右上角随时切换语言。
            set_lang("zh")

    # ---------------- 样式 ----------------
    def build_style(self):
        st = ttk.Style(self)
        try:
            st.theme_use("vista")
        except Exception:
            pass
        st.configure("TButton", padding=(10, 5))
        st.configure("TLabelframe.Label", font=("Microsoft YaHei UI", 9, "bold"))
        st.configure("Treeview", rowheight=24, font=("Microsoft YaHei UI", 9))
        st.configure("Treeview.Heading", font=("Microsoft YaHei UI", 9, "bold"))
        # 代理已启用时的按钮样式（只改颜色，不改文字）
        try:
            st.configure("ProxyOn.TButton", foreground="#1a7f37")
        except Exception:
            pass

    # ---------------- 界面 ----------------
    def build_ui(self):
        # ===== 顶部配置区 =====
        top = ttk.LabelFrame(self, text=_T("连接配置"))
        top.pack(fill="x", padx=10, pady=(10, 6))
        self.v_base = tk.StringVar()
        self.v_key = tk.StringVar()
        self.v_auto_v1 = tk.BooleanVar(value=True)
        self.v_remember = tk.BooleanVar(value=True)
        self.v_models_path = tk.StringVar(value="/models")
        self.v_chat_path = tk.StringVar(value="/chat/completions")
        # API 格式：chat = Chat Completions，responses = Responses API
        self.v_api_format = tk.StringVar(
            value=(AF.label(AF.DEFAULT_FORMAT) if AF is not None
                   else "OpenAI (Chat Completions)"))

        # 第一行：地址 + Key，紧凑左对齐；地址框固定短，剩余空间留给 Key
        row0 = ttk.Frame(top)
        row0.grid(row=0, column=0, columnspan=7, sticky="we", padx=(8, 8), pady=4)
        top.columnconfigure(0, weight=1)
        ttk.Label(row0, text=_T("模型地址:")).pack(side="left", padx=(0, 4))
        self.e_base = ttk.Entry(row0, textvariable=self.v_base, width=22)
        self.e_base.pack(side="left")
        ttk.Checkbutton(row0, text=_T("自动补 /v1"), variable=self.v_auto_v1).pack(side="left", padx=(8, 0))
        ttk.Label(row0, text="API Key:").pack(side="left", padx=(16, 4))
        self.e_key = ttk.Entry(row0, textvariable=self.v_key, show="●", width=10)
        self.e_key.pack(side="left", fill="x", expand=True)
        ttk.Button(row0, text=_T("显示"), width=6, command=self.toggle_key).pack(side="left", padx=6)
        ttk.Checkbutton(row0, text=_T("记住 Key"), variable=self.v_remember).pack(side="left", padx=(4, 0))
        self.btn_profiles = ttk.Button(row0, text=_T("配置方案…"),
                                       width=_btn_w(_T("配置方案…"), 10),
                                       command=self.open_profiles)
        self.btn_profiles.pack(side="left", padx=(8, 6))

        # 第二行：路径设置 + 同步按钮，左对齐紧凑排在一起
        row1 = ttk.Frame(top)
        row1.grid(row=1, column=0, columnspan=7, sticky="w", padx=(8, 0), pady=(2, 4))
        ttk.Label(row1, text=_T("同步路径:")).pack(side="left", padx=(0, 4))
        ttk.Entry(row1, textvariable=self.v_models_path, width=16).pack(side="left")
        ttk.Label(row1, text=_T("测试路径:")).pack(side="left", padx=(14, 4))
        ttk.Entry(row1, textvariable=self.v_chat_path, width=20).pack(side="left")
        # API 格式下拉框：跟在测试路径右边。切换格式会同步改写路径
        # （Chat Completions -> /chat/completions，Responses API -> /responses），
        # 因为两种格式的路径、请求体、响应体、流式事件都不一样。
        ttk.Label(row1, text=_T("格式:")).pack(side="left", padx=(8, 3))
        self.cb_api_format = ttk.Combobox(
            row1, textvariable=self.v_api_format, width=24, state="readonly",
            values=(AF.labels() if AF is not None
                    else ["OpenAI (Chat Completions)", "OpenAI (Responses API)"]))
        self.cb_api_format.pack(side="left")
        self.cb_api_format.bind("<<ComboboxSelected>>",
                                lambda e: self.on_change_api_format())
        self.btn_sync = ttk.Button(row1, text=_T("同步模型"), command=self.on_sync)
        self.btn_sync.pack(side="left", padx=(14, 0))
        # 模型检测按钮：紧跟在「同步模型」右边
        self.btn_probe = ttk.Button(row1, text=_T("模型检测"), command=self.on_probe)
        self.btn_probe.pack(side="left", padx=(6, 0))
        # 检测历史按钮：紧跟在「模型检测」右边
        self.btn_probe_hist = ttk.Button(
            row1, text=_T("检测历史"), width=_btn_w(_T("检测历史"), 9),
            command=self.on_probe_history)
        self.btn_probe_hist.pack(side="left", padx=(6, 0))
        # 代理设置已并入「系统设置」弹窗
        self.btn_settings = ttk.Button(row1, text=_T("系统设置"), width=_btn_w(_T("系统设置"), 9),
                                       command=self.on_system_settings)
        self.btn_settings.pack(side="left", padx=(6, 0))
        # 语言切换已并入「系统设置」弹窗；仍保留 v_lang 供 on_change_lang 使用
        self.v_lang = tk.StringVar(value=get_lang())

        # ===== 底部测试设置 =====
        # 注意：必须先用 side="bottom" 占住底部，再 pack 上面 expand=True 的主区。
        # 否则主区（expand=True）会先抢走全部空间，把底部设置区挤成 0 高度。
        bot = ttk.LabelFrame(self, text=_T("测试设置（模拟用户行为）"))
        bot.pack(side="bottom", fill="x", padx=10, pady=(4, 10))

        # ===== 主区：左模型 / 右结果 =====
        main = ttk.PanedWindow(self, orient="horizontal")
        main.pack(fill="both", expand=True, padx=10, pady=6)

        # --- 左侧模型 ---
        left = ttk.LabelFrame(main, text=_T("模型列表（勾选要测试的模型）"))
        lbar = ttk.Frame(left)
        lbar.pack(fill="x", padx=6, pady=4)
        ttk.Button(lbar, text=_T("全选"), width=_btn_w(_T("全选"), 6), command=lambda: self.check_all(True)).pack(side="left", padx=2)
        ttk.Button(lbar, text=_T("全不选"), width=_btn_w(_T("全不选"), 8), command=lambda: self.check_all(False)).pack(side="left", padx=2)
        self.lbl_count = ttk.Label(lbar, text=_T("共 0 个"))
        self.lbl_count.pack(side="right", padx=4)
        ttk.Label(left, text=_T("过滤:")).pack(side="top", anchor="w", padx=6)
        self.v_filter = tk.StringVar()
        self.v_filter.trace_add("write", lambda *a: self.on_filter())
        ttk.Entry(left, textvariable=self.v_filter).pack(fill="x", padx=6, pady=(0, 4))

        # 模型列表：自绘 Canvas（只给「模型 ID」列文字着色，其余列保持默认色）
        list_box = ttk.Frame(left)
        list_box.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        list_box.rowconfigure(0, weight=1)
        list_box.columnconfigure(0, weight=1)
        self.model_list = ModelList(list_box, on_toggle=self.on_toggle_model)
        self.model_list.grid(row=0, column=0, sticky="nsew")
        self.model_list_sb = ttk.Scrollbar(list_box, orient="vertical",
                                           command=self.model_list.yscroll)
        self.model_list_sb.grid(row=0, column=1, sticky="ns")
        self.model_list.attach_scrollbar(self.model_list_sb)
        self.main_pane = main
        main.add(left, weight=1)

        # --- 右侧结果 ---
        right = ttk.Frame(main)
        nb = ttk.Notebook(right)
        nb.pack(fill="both", expand=True)

        # 请求明细（外层容器放横向滚动条，内层放表格和纵向滚动条）
        f1 = ttk.Frame(nb)
        inner1 = ttk.Frame(f1)
        inner1.pack(fill="both", expand=True)
        # 明细只显示关键指标；提示词和响应内容在双击弹窗里看，
        # 表格少两列 -> 插入更快、也更清爽。
        self.cols_detail = ("idx", "model", "ttft", "total", "tokens", "tps", "status",
                            "error")
        self.tree_detail = ttk.Treeview(inner1, columns=self.cols_detail, show="headings")
        headers = {"idx": "#", "model": _T("模型"), "ttft": _T("首字延迟(秒)"), "total": _T("总耗时(秒)"),
                   "tokens": _T("输出tokens"), "tps": _T("速度(tok/s)"), "status": _T("状态"),
                   "error": _T("错误")}
        widths = {"idx": 50, "model": 260, "ttft": 100, "total": 100, "tokens": 95,
                  "tps": 100, "status": 70, "error": 220}
        for c in self.cols_detail:
            self.tree_detail.heading(c, text=headers[c],
                                     command=lambda cc=c: self.on_sort(self.tree_detail, cc))
            # 列宽不写死：用户可以直接拖表头边界调整，
            # stretch=True 让最后一列随窗口宽度自适应。
            # minwidth 只给个很小的下限，防止拖到看不见。
            self.tree_detail.column(c, width=widths[c], minwidth=40, stretch=True,
                                    anchor="w" if c in ("model", "error")
                                    else "center")
        # 滚动条布局：纵向在右、横向在下，都在同一个容器里，
        # 这样两个滚动条始终贴着表格边缘，不会错位。
        vsb = ttk.Scrollbar(inner1, orient="vertical", command=self.tree_detail.yview)
        self.tree_detail.configure(yscrollcommand=vsb.set)
        hsb = ttk.Scrollbar(inner1, orient="horizontal", command=self.tree_detail.xview)
        self.tree_detail.configure(xscrollcommand=hsb.set)
        self.tree_detail.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        inner1.rowconfigure(0, weight=1)
        inner1.columnconfigure(0, weight=1)
        # 横向滚动条：一直显示，不做自动隐藏
        self.hsb_detail = hsb
        self.tree_detail.tag_configure("fail", foreground="#c0392b")
        self.tree_detail.bind("<Double-1>", self.on_detail_dbl)


        nb.add(f1, text=_T("请求明细"))

        # 模型汇总（同样加横向滚动条）
        f2 = ttk.Frame(nb)
        inner2 = ttk.Frame(f2)
        inner2.pack(fill="both", expand=True)
        self.cols_sum = ("model", "count", "ok", "fail", "rate", "avg", "p50", "p95", "min",
                         "max", "ttft", "tps", "wall")
        self.tree_sum = ttk.Treeview(inner2, columns=self.cols_sum, show="headings")
        sh = {"model": _T("模型"), "count": _T("请求数"), "ok": _T("成功"), "fail": _T("失败"), "rate": _T("成功率(%)"),
              "avg": _T("平均耗时(秒)"), "p50": _T("P50(秒)"), "p95": _T("P95(秒)"), "min": _T("最快(秒)"),
              "max": _T("最慢(秒)"), "ttft": _T("平均首字(秒)"), "tps": _T("平均速度(tok/s)"), "wall": _T("累计耗时(秒)")}
        sw = {"model": 240, "count": 70, "ok": 60, "fail": 60, "rate": 85, "avg": 100, "p50": 90,
              "p95": 90, "min": 90, "max": 90, "ttft": 100, "tps": 105, "wall": 100}
        for c in self.cols_sum:
            self.tree_sum.heading(c, text=sh[c], command=lambda cc=c: self.on_sort(self.tree_sum, cc))
            # 列宽可拖动，不写死
            self.tree_sum.column(c, width=sw[c], minwidth=40, stretch=True,
                                 anchor="w" if c == "model" else "center")
        vsb2 = ttk.Scrollbar(inner2, orient="vertical", command=self.tree_sum.yview)
        self.tree_sum.configure(yscrollcommand=vsb2.set)
        hsb2 = ttk.Scrollbar(inner2, orient="horizontal", command=self.tree_sum.xview)
        self.tree_sum.configure(xscrollcommand=hsb2.set)
        self.tree_sum.grid(row=0, column=0, sticky="nsew")
        vsb2.grid(row=0, column=1, sticky="ns")
        hsb2.grid(row=1, column=0, sticky="ew")
        inner2.rowconfigure(0, weight=1)
        inner2.columnconfigure(0, weight=1)
        self.hsb_sum = hsb2

        nb.add(f2, text=_T("模型汇总"))

        # 日志
        f3 = ttk.Frame(nb)
        self.txt_log = tk.Text(f3, height=10, font=("Consolas", 9))
        self.txt_log.pack(fill="both", expand=True)
        nb.add(f3, text=_T("日志"))

        # 请求重放器（Burp Replayer 式）
        self.replayer = None
        if ReplayerPanel is not None:
            try:
                self.replayer = ReplayerPanel(nb, self)
                nb.add(self.replayer, text=_T("请求重放器"))
            except Exception as e:
                self.replayer = None
                try:
                    self.log(_T("重放器初始化失败: %s") % e)
                except Exception:
                    pass
                # 静默失败会让用户以为「请求重放器」标签不存在 ——
                # 留一个占位标签，把错误显示出来。
                try:
                    ph = ttk.Frame(nb, padding=12)
                    ttk.Label(ph, text=_T("重放器初始化失败"),
                              foreground="#c0392b").pack(anchor="w")
                    ttk.Label(ph, text=str(e), foreground="#c0392b",
                              wraplength=600).pack(anchor="w", pady=(4, 0))
                    nb.add(ph, text=_T("请求重放器"))
                except Exception:
                    pass

        self.nb = nb
        main.add(right, weight=3)

        self.v_users = tk.StringVar(value="50")
        self.v_per_user = tk.StringVar(value="50")
        self.v_timeout = tk.StringVar(value="30")
        self.v_maxtok = tk.StringVar(value="256")
        self.v_effort = tk.StringVar(value=_T("默认"))   # 思考强度
        self.v_stream = tk.BooleanVar(value=True)
        self.v_prompt = tk.StringVar(value=_T("用一句话介绍你自己。"))
        self.v_skip_ns = tk.BooleanVar(value=True)
        self.v_random_prompt = tk.BooleanVar(value=False)   # 随机提示词
        self.v_add_suffix = tk.BooleanVar(value=False)      # 随机后缀
        self.v_prompt_lib = list(DEFAULT_PROMPTS)          # 提示词库

        # 模拟并发用户数 x 每用户对话数 = 总请求数（输入时实时计算）
        # 注意：弹性列不能设在固定宽度输入框所在列，否则输入框会被压扁
        ttk.Label(bot, text=_T("模拟用户数(并发):")).grid(row=0, column=0, sticky="e", padx=(8, 3), pady=4)
        e_users = ttk.Spinbox(bot, from_=1, to=100, increment=10,
                               textvariable=self.v_users, width=9)
        e_users.grid(row=0, column=1, sticky="w")
        ttk.Label(bot, text=_T("每用户对话数:")).grid(row=0, column=2, sticky="e", padx=(12, 3))
        e_per = ttk.Spinbox(bot, from_=1, to=100000, increment=10,
                             textvariable=self.v_per_user, width=9)
        e_per.grid(row=0, column=3, sticky="w")
        self.lbl_calc = ttk.Label(bot, text="", foreground="#1a7f37", font=("Microsoft YaHei UI", 9, "bold"))
        self.lbl_calc.grid(row=0, column=4, columnspan=3, sticky="w", padx=(12, 4))

        # 第二组参数单独用 Frame 包起来，左对齐紧凑排列
        grp2 = ttk.Frame(bot)
        grp2.grid(row=0, column=7, columnspan=9, sticky="w", padx=(12, 0))
        ttk.Label(grp2, text=_T("超时(秒):")).pack(side="left", padx=(0, 3))
        ttk.Entry(grp2, textvariable=self.v_timeout, width=6).pack(side="left")
        ttk.Label(grp2, text="max_tokens:").pack(side="left", padx=(12, 3))
        ttk.Entry(grp2, textvariable=self.v_maxtok, width=6).pack(side="left")
        ttk.Label(grp2, text=_T("思考强度:")).pack(side="left", padx=(12, 3))
        self.cb_effort = ttk.Combobox(grp2, textvariable=self.v_effort, width=7,
                                      state="readonly",
                                      values=[_T("默认"), "minimal", "low", "medium", "high", "max"])
        self.cb_effort.pack(side="left")
        ttk.Checkbutton(grp2, text=_T("流式(测首字延迟)"), variable=self.v_stream).pack(side="left", padx=(12, 0))
        ttk.Checkbutton(grp2, text=_T("跳过 Embedding/Safety"),
                        variable=self.v_skip_ns).pack(side="left", padx=(10, 0))

        grp3 = ttk.Frame(bot)
        grp3.grid(row=1, column=0, columnspan=12, sticky="w", padx=(8, 0), pady=4)
        ttk.Label(grp3, text=_T("提示词:")).pack(side="left", padx=(0, 3))
        self.e_prompt = ttk.Entry(grp3, textvariable=self.v_prompt, width=42)
        self.e_prompt.pack(side="left")
        ttk.Checkbutton(grp3, text=_T("随机模式"), variable=self.v_random_prompt).pack(side="left", padx=(12, 0))
        ttk.Checkbutton(grp3, text=_T("随机后缀"), variable=self.v_add_suffix).pack(side="left", padx=(10, 0))
        ttk.Button(grp3, text=_T("编辑提示词库..."), command=self.on_edit_prompts).pack(side="left", padx=(12, 0))
        self.lbl_lib_count = ttk.Label(grp3, text="")
        self.lbl_lib_count.pack(side="left", padx=(6, 0))

        ttk.Label(bot, text=_T("提示词库:")).grid(row=2, column=0, sticky="ne", padx=(8, 3), pady=(2, 4))
        self.txt_prompts = tk.Text(bot, height=3, width=60, wrap="word", font=("Microsoft YaHei UI", 9))
        self.txt_prompts.grid(row=2, column=1, columnspan=10, sticky="we", pady=(2, 4))
        self.txt_prompts.insert("1.0", "\n".join(self.v_prompt_lib))
        # 不做实时刷新 —— 用户每敲一个字就刷外面的计数没意义。
        # 计数在「保存并关闭」（弹窗）或读配置时更新。
        # 外面这个框的内容本身是直接生效的（下次开测就读它）。
        # 弹性列放在末尾，避免影响上面的固定宽度输入框
        bot.columnconfigure(15, weight=1)

        # 输入变化时实时重算总请求数
        for var in (self.v_users, self.v_per_user):
            var.trace_add("write", lambda *a: self.update_calc_label())
        # 并发最高 100：输入超过立刻钳回 100
        def _clamp_users(*a):
            try:
                n = int(self.v_users.get())
                if n > 100:
                    self.v_users.set("100")
                    self.log(_T("并发上限为 100，已自动调整"))
                elif n < 1:
                    self.v_users.set("1")
            except Exception:
                pass
        self.v_users.trace_add("write", _clamp_users)
        # 跳过规则变化也会影响实际请求数
        self.v_skip_ns.trace_add("write", lambda *a: self.update_calc_label())

        # 排序控件（中文显示名 -> 内部字段名）
        self.SORT_OPTIONS = [
            (_T("总耗时(秒)"), "total"), (_T("首字延迟(秒)"), "ttft"), (_T("速度(tok/s)"), "tps"),
            (_T("输出tokens"), "tokens"), (_T("序号"), "idx"), (_T("模型名"), "model"),
            (_T("状态码"), "status"), (_T("错误信息"), "error"),
            (_T("请求数"), "count"), (_T("成功数"), "ok"), (_T("失败数"), "fail"), (_T("成功率(%)"), "rate"),
            (_T("平均耗时(秒)"), "avg"), (_T("P50(秒)"), "p50"), (_T("P95(秒)"), "p95"),
            (_T("最快(秒)"), "min"), (_T("最慢(秒)"), "max"), (_T("平均首字(秒)"), "ttft_avg"),
            (_T("累计耗时(秒)"), "wall"),
        ]
        self._sort_display = {v: d for d, v in self.SORT_OPTIONS}
        self.v_sortcol = tk.StringVar(value="total")
        self.v_sortdir = tk.StringVar(value="desc")
        ttk.Label(bot, text=_T("排序:")).grid(row=3, column=0, sticky="e", padx=(8, 3))
        self.cb_sort = ttk.Combobox(bot, textvariable=self.v_sortcol, width=16, state="readonly",
                                    values=[d for d, _ in self.SORT_OPTIONS])
        self.cb_sort.grid(row=3, column=1, sticky="w")
        ttk.Combobox(bot, textvariable=self.v_sortdir, width=6, state="readonly",
                     values=["desc", "asc"]).grid(row=3, column=2, sticky="w")
        ttk.Button(bot, text=_T("应用到明细"), command=lambda: self.apply_sort(self.tree_detail)).grid(row=3, column=3, padx=4)
        ttk.Button(bot, text=_T("应用到汇总"), command=lambda: self.apply_sort(self.tree_sum)).grid(row=3, column=4, padx=4)
        ttk.Button(bot, text=_T("保存配置"), command=self.on_save_config).grid(row=3, column=5, padx=4)

        self.btn_start = ttk.Button(bot, text=_T("开始测试"), command=self.on_start)
        self.btn_start.grid(row=3, column=6, padx=6)
        self.btn_stop = ttk.Button(bot, text=_T("停止"), command=self.on_stop, state="disabled")
        self.btn_stop.grid(row=3, column=7, padx=4)
        ttk.Button(bot, text=_T("导出明细CSV"), command=lambda: self.export_csv("detail")).grid(row=3, column=8, padx=4)
        ttk.Button(bot, text=_T("导出汇总CSV"), command=lambda: self.export_csv("summary")).grid(row=3, column=9, padx=4)

        self.progress = ttk.Progressbar(bot, mode="determinate", length=260)
        self.progress.grid(row=3, column=10, sticky="w", padx=8)
        self.lbl_status = ttk.Label(bot, text=_T("就绪"))
        self.lbl_status.grid(row=3, column=11, sticky="w", padx=6)

    # ---------------- 配置持久化 ----------------
    def load_config(self):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def save_config(self):
        """保存配置到「文档\\model-bench\\config.json」（含地址、Key、模型列表、勾选状态）"""
        try:
            if not os.path.isdir(CONFIG_DIR):
                os.makedirs(CONFIG_DIR, exist_ok=True)
            data = {"base": self.v_base.get(), "auto_v1": self.v_auto_v1.get(),
                    "remember": self.v_remember.get(),
                    "models_path": self.v_models_path.get(), "chat_path": self.v_chat_path.get(),
                    "api_format": self.api_format(),
                    "users": self.v_users.get(), "per_user": self.v_per_user.get(),
                    "timeout": self.v_timeout.get(), "effort": self.v_effort.get(),
                    "maxtok": self.v_maxtok.get(), "stream": self.v_stream.get(),
                    "skip_ns": self.v_skip_ns.get(),
                    "prompt": self.v_prompt.get(),
                    "random_prompt": self.v_random_prompt.get(),
                    "add_suffix": self.v_add_suffix.get(),
                    "prompt_lib": self.read_prompt_lib(),
                    "proxy": get_proxy(),
                    "ignore_ssl": IGNORE_SSL,
                    "lang": get_lang(),
                    "window": self.get_window_state(),
                    # 同步下来的模型（每次同步覆盖旧的）
                    "models": list(self.models),
                    "checked": sorted(self.checked),
                    # 多套地址 / Key 方案（切换用；地址、Key 明文保存在本机配置）
                    "profiles": [dict(p) for p in getattr(self, "profiles", [])],
                    "active_profile": getattr(self, "active_profile", ""),
                    # 当前生效的自动检测间隔（分钟，0=关闭）
                    "auto_interval": self._parse_interval(getattr(self, "auto_interval", 0)),
                    # 检测历史弹窗上次的排序规则
                    "history_sort": dict(getattr(self, "history_sort", {"col": "", "rev": False})),
                    # 检测历史弹窗上次的宽高
                    "history_size": list(self.history_size) if getattr(self, "history_size", None) else [],
                    # 系统设置
                    "close_to_tray": bool(getattr(self, "close_to_tray", True)),
                    "autostart": bool(getattr(self, "autostart", False)),
                    "saved_at": time.strftime("%Y-%m-%d %H:%M:%S")}
            if self.v_remember.get():
                k = (self.v_key.get() or "").strip()
                # 防止把脱敏/截断的 key 存进配置（比如 "sk-abc...xyz"），
                # 否则下次打开就用不了，还很难排查
                if "..." in k or "…" in k:
                    try:
                        self.log(_T("检测到 API Key 里有省略号，疑似被截断，已不保存该 Key"))
                    except Exception:
                        pass
                    k = ""
                data["key"] = k
            # 先写临时文件再替换，避免中途崩溃损坏配置
            tmp = CONFIG_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, CONFIG_FILE)
            return True
        except Exception as e:
            try:
                self.log(_T("保存配置失败: %s") % e)
            except Exception:
                pass
            return False

    def load_config_to_ui(self):
        c = self.cfg
        # 语言（界面文字要按语言显示，所以最先处理）
        lang = c.get("lang", "")
        if lang in ("zh", "en"):
            set_lang(lang)
        self.v_base.set(c.get("base", ""))
        self.profiles = self._normalize_profiles(c.get("profiles"))
        self.active_profile = str(c.get("active_profile") or "")
        if self.active_profile and not any(p["name"] == self.active_profile
                                            for p in self.profiles):
            self.active_profile = ""
        # 自动检测间隔：优先顶层 auto_interval；旧配置没有时从当前方案取
        raw_int = c.get("auto_interval", None)
        if raw_int is None and self.active_profile:
            ap = next((p for p in self.profiles if p["name"] == self.active_profile), None)
            raw_int = (ap or {}).get("interval", 0)
        self.auto_interval = self._parse_interval(raw_int)
        # 系统设置：关闭窗口行为 / 开机自启动
        self.close_to_tray = bool(c.get("close_to_tray", True))
        try:
            self.autostart = bool(c.get("autostart", False))
            if not self.autostart:
                # 旧配置没写过该字段时，以注册表实际状态为准
                is_auto, _cmd = get_autostart()
                if is_auto:
                    self.autostart = True
        except Exception:
            pass
        self.v_key.set(c.get("key", ""))
        self.v_auto_v1.set(c.get("auto_v1", True))
        self.v_remember.set(c.get("remember", True))
        self.v_models_path.set(c.get("models_path", "/models"))
        self.v_chat_path.set(c.get("chat_path", "/chat/completions"))
        # API 格式
        if AF is not None:
            saved_fmt = c.get("api_format") or ""
            if saved_fmt in AF.keys():
                self.v_api_format.set(AF.label(saved_fmt))
        self.v_users.set(c.get("users", "50"))
        self.v_per_user.set(c.get("per_user", "50"))
        self.v_timeout.set(c.get("timeout", "120"))
        self.v_maxtok.set(c.get("maxtok", "256"))
        self.v_effort.set(c.get("effort", _T("默认")))
        self.v_stream.set(c.get("stream", True))
        self.v_skip_ns.set(c.get("skip_ns", True))
        self.v_prompt.set(c.get("prompt", _T("用一句话介绍你自己。")))
        self.v_random_prompt.set(c.get("random_prompt", False))
        self.v_add_suffix.set(c.get("add_suffix", False))
        lib = c.get("prompt_lib")
        if isinstance(lib, list) and lib:
            self.v_prompt_lib = [str(x) for x in lib if str(x).strip()]
            try:
                self.txt_prompts.delete("1.0", "end")
                self.txt_prompts.insert("1.0", "\n".join(self.v_prompt_lib))
            except Exception:
                pass
        self.update_lib_count()
        # 恢复代理配置（代理是全局的，恢复后立刻生效）
        try:
            set_proxy(c.get("proxy") or "", ignore_ssl=c.get("ignore_ssl", False))
            self._update_proxy_button()
        except Exception:
            pass

    # ---------------- 工具 ----------------
    def _int_of(self, var, default=0):
        try:
            return max(0, int(str(var.get()).strip()))
        except Exception:
            return default

    def testable_models(self):
        """当前勾选的、且会被实际测试的模型（应用跳过 Embedding/Safety 规则）"""
        models = [m for m in self.models if m in self.checked]
        if self.v_skip_ns.get():
            models = [m for m in models if model_kind(m) not in ("Embedding", "Safety")]
        return models

    def planned_requests(self):
        """返回 (用户数, 每用户对话数, 实际测试模型数, 单模型请求数, 总请求数)"""
        users = self._int_of(self.v_users)
        per_user = self._int_of(self.v_per_user)
        n_models = len(self.testable_models())
        per_model = users * per_user
        return users, per_user, n_models, per_model, per_model * n_models

    def update_calc_label(self):
        """输入时实时计算总请求数"""
        try:
            users, per_user, n_models, per_model, total = self.planned_requests()
            if users <= 0 or per_user <= 0:
                self.lbl_calc.configure(text=_T("请输入用户数与每用户对话数"))
                return
            if n_models <= 0:
                self.lbl_calc.configure(
                    text=_T("%d 个用户 × %d 次 = 每模型 %d 次，共 %d 次（未选模型）")
                         % (users, per_user, per_model, per_model))
                return
            self.lbl_calc.configure(
                text=_T("%d 个用户 × %d 次 = 每模型 %d 次 × %d 个模型 = 共 %d 个请求")
                     % (users, per_user, per_model, n_models, total))
        except Exception:
            pass

    def toggle_key(self):
        self.e_key.configure(show="" if self.e_key.cget("show") else "●")

    # ---------------- 配置方案（多套地址 / Key 切换） ----------------
    @staticmethod
    def _mask_key(key):
        k = str(key or "").strip()
        if not k:
            return _T("(无)")
        if len(k) <= 4:
            return "****"
        return "****" + k[-4:]

    @staticmethod
    def _profile_default_name(base):
        b = str(base or "").strip()
        if not b:
            return _T("新方案")
        try:
            host = urllib.parse.urlsplit(b if "://" in b else "http://" + b).hostname or ""
        except Exception:
            host = ""
        return host or _T("新方案")

    @staticmethod
    def _parse_interval(value):
        """把自动检测间隔（分钟）规整成非负整数；空/非法一律当 0（关闭）。"""
        s = str(value if value is not None else "").strip()
        if not s:
            return 0
        try:
            n = int(s)
        except Exception:
            return 0
        return max(0, n)

    @staticmethod
    def _fmt_interval(minutes):
        n = BenchApp._parse_interval(minutes)
        return (_T("%d 分钟") % n) if n > 0 else "—"

    def _normalize_profiles(self, raw):
        out = []
        if not isinstance(raw, list):
            return out
        for p in raw:
            if not isinstance(p, dict):
                continue
            name = str(p.get("name") or "").strip()
            if not name:
                continue
            out.append({"name": name,
                        "base": str(p.get("base") or ""),
                        "key": str(p.get("key") or ""),
                        "auto_v1": bool(p.get("auto_v1", True)),
                        "interval": self._parse_interval(p.get("interval", 0)),
                        "s2a": s2a_normalize_cfg(p.get("s2a"))})
        return out

    def _center_modal(self, dlg, w=None, h=None):
        """把模态窗相对主窗口上下左右居中（并限制在屏幕内）。"""
        dlg.update_idletasks()
        ww = int(w) if w else dlg.winfo_reqwidth()
        hh = int(h) if h else dlg.winfo_reqheight()
        try:
            rx, ry = self.winfo_rootx(), self.winfo_rooty()
            rw, rh = self.winfo_width(), self.winfo_height()
            x = rx + (rw - ww) // 2
            y = ry + (rh - hh) // 2
        except Exception:
            x = max(0, (dlg.winfo_screenwidth() - ww) // 2)
            y = max(0, (dlg.winfo_screenheight() - hh) // 2)
        try:
            sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
            x = max(0, min(x, sw - ww))
            y = max(0, min(y, sh - hh))
        except Exception:
            pass
        dlg.geometry("%dx%d+%d+%d" % (ww, hh, x, y))

    def _ask_text(self, title, prompt, initial=""):
        """带单行输入框的模态弹窗：确定返回文本，取消/关闭返回 None。"""
        dlg = tk.Toplevel(self)
        dlg.withdraw()
        dlg.title(title)
        dlg.resizable(False, False)
        try:
            dlg.transient(self)
        except Exception:
            pass
        result = {"value": None}
        body = ttk.Frame(dlg, padding=(18, 16, 18, 14))
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=prompt).pack(anchor="w")
        var = tk.StringVar(value=initial)
        ent = ttk.Entry(body, textvariable=var, width=42)
        ent.pack(fill="x", pady=(6, 0))

        def ok(*a):
            v = (var.get() or "").strip()
            if not v:
                _alert(dlg, _T("提示"), _T("请输入方案名称"))
                try:
                    dlg.grab_set()
                    ext_focus()
                except Exception:
                    pass
                return
            result["value"] = v
            try:
                dlg.grab_release()
            except Exception:
                pass
            dlg.destroy()

        def ext_focus():
            try:
                ent.focus_set()
            except Exception:
                pass

        def cancel(*a):
            try:
                dlg.grab_release()
            except Exception:
                pass
            dlg.destroy()

        bar = ttk.Frame(body)
        bar.pack(fill="x", pady=(12, 0))
        ttk.Button(bar, text=_T("取消"), width=_btn_w(_T("取消"), 8),
                   command=cancel).pack(side="right", padx=(8, 0))
        ttk.Button(bar, text=_T("确定"), width=_btn_w(_T("确定"), 8),
                   command=ok).pack(side="right")
        dlg.protocol("WM_DELETE_WINDOW", cancel)
        dlg.bind("<Escape>", lambda e: cancel())
        dlg.bind("<Return>", lambda e: ok())
        self._center_modal(dlg)
        dlg.deiconify()
        dlg.lift()
        try:
            dlg.grab_set()
        except Exception:
            pass
        ent.focus_set()
        try:
            ent.selection_range(0, "end")
        except Exception:
            pass
        dlg.wait_window()
        return result["value"]

    def _profile_form(self, title, profile):
        """编辑方案表单（Tab1 方案 / Tab2 sub2api 白名单）。确定返回方案 dict，取消返回 None。"""
        p = profile or {}
        s2a = s2a_normalize_cfg(p.get("s2a"))
        dlg = tk.Toplevel(self)
        dlg.withdraw()
        dlg.title(title)
        dlg.resizable(False, False)
        try:
            dlg.transient(self)
        except Exception:
            pass
        result = {"value": None}
        body = ttk.Frame(dlg, padding=(14, 12, 14, 12))
        body.pack(fill="both", expand=True)
        nb = ttk.Notebook(body)
        nb.pack(fill="both", expand=True)
        tab1 = ttk.Frame(nb, padding=(12, 12, 12, 10))
        tab2 = ttk.Frame(nb, padding=(12, 12, 12, 10))
        nb.add(tab1, text=_T("方案"))
        nb.add(tab2, text=_T("sub2api"))

        def _only_digits(new):
            return new == "" or (str(new).isascii() and str(new).isdigit() and len(new) <= 4)

        vcmd = (dlg.register(_only_digits), "%P")

        # ---------------- Tab1：方案 ----------------
        v_name = tk.StringVar(value=str(p.get("name") or ""))
        v_base = tk.StringVar(value=str(p.get("base") or ""))
        v_key = tk.StringVar(value=str(p.get("key") or ""))
        v_v1 = tk.BooleanVar(value=bool(p.get("auto_v1", True)))
        _iv = self._parse_interval(p.get("interval", 0))
        v_int = tk.StringVar(value=(str(_iv) if _iv > 0 else ""))

        form = ttk.Frame(tab1)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text=_T("名称:")).grid(row=0, column=0, sticky="w", pady=4)
        e_name = ttk.Entry(form, textvariable=v_name, width=46)
        e_name.grid(row=0, column=1, sticky="we", padx=(8, 0), pady=4)
        ttk.Label(form, text=_T("模型地址:")).grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(form, textvariable=v_base, width=46).grid(row=1, column=1, sticky="we",
                                                           padx=(8, 0), pady=4)
        ttk.Label(form, text="API Key:").grid(row=2, column=0, sticky="w", pady=4)
        e_key = ttk.Entry(form, textvariable=v_key, width=46, show="●")
        e_key.grid(row=2, column=1, sticky="we", padx=(8, 0), pady=4)
        ttk.Checkbutton(form, text=_T("自动补 /v1"), variable=v_v1).grid(
            row=3, column=1, sticky="w", padx=(8, 0), pady=(4, 0))
        # 自动检测间隔（分钟）：只能输入数字，留空 = 不开启定时检测
        ttk.Label(form, text=_T("自动检测(分钟):")).grid(row=4, column=0, sticky="w", pady=4)
        e_int = ttk.Entry(form, textvariable=v_int, width=8,
                          validate="key", validatecommand=vcmd)
        e_int.grid(row=4, column=1, sticky="w", padx=(8, 0), pady=4)
        ttk.Label(form, text=_T("留空=不开启；到点自动执行一次模型检测"),
                  foreground="#666666").grid(row=4, column=1, sticky="w", padx=(90, 0), pady=4)

        def toggle():
            e_key.configure(show="" if e_key.cget("show") else "●")

        ttk.Button(form, text=_T("显示"), width=_btn_w(_T("显示"), 6),
                   command=toggle).grid(row=2, column=2, padx=(6, 0))

        # ---------------- Tab2：sub2api 白名单 ----------------
        v_s2a_on = tk.BooleanVar(value=bool(s2a.get("enabled", False)))
        v_s2a_base = tk.StringVar(value=str(s2a.get("base") or ""))
        v_s2a_group = tk.StringVar(value=str(s2a.get("group") or ""))
        v_s2a_email = tk.StringVar(value=str(s2a.get("email") or ""))
        v_s2a_pwd = tk.StringVar(value=str(s2a.get("password") or ""))
        v_s2a_fail = tk.StringVar(value=str(s2a.get("fail_rounds") or S2A_DEFAULT_FAIL_ROUNDS))
        v_s2a_pct = tk.StringVar(value=str(s2a.get("max_remove_pct") or S2A_DEFAULT_MAX_REMOVE_PCT))
        v_s2a_auto = tk.BooleanVar(value=bool(s2a.get("auto_enable", True)))
        v_s2a_auto_sync = tk.BooleanVar(value=bool(s2a.get("auto_sync_models", False)))
        v_acct_search = tk.StringVar(value=str(s2a.get("acct_search") or "nvapi"))

        tab2.columnconfigure(1, weight=1)
        ttk.Checkbutton(tab2, text=_T("分组模型白名单：定时检测完成后自动更新"),
                        variable=v_s2a_on).grid(row=0, column=0, columnspan=3,
                                                sticky="w", pady=(0, 4))
        ttk.Checkbutton(tab2, text=_T("自动同步上游模型：定时检测完成后同步 /models"),
                        variable=v_s2a_auto_sync).grid(row=1, column=0, columnspan=3,
                                                       sticky="w", pady=(0, 8))
        ttk.Label(tab2, text=_T("sub2api 地址:")).grid(row=2, column=0, sticky="w", pady=4)
        ttk.Entry(tab2, textvariable=v_s2a_base, width=46).grid(
            row=2, column=1, columnspan=2, sticky="we", padx=(8, 0), pady=4)
        ttk.Label(tab2, text=_T("分组:")).grid(row=3, column=0, sticky="w", pady=4)
        row_group = ttk.Frame(tab2)
        row_group.grid(row=3, column=1, columnspan=2, sticky="we", padx=(8, 0), pady=4)
        grp_line = ttk.Frame(row_group)
        grp_line.pack(fill="x")
        v_group_show = tk.StringVar(value="")
        cbo_group = ttk.Combobox(grp_line, textvariable=v_group_show, width=34,
                                 state="disabled")
        cbo_group.pack(side="left")
        btn_group_reload = ttk.Button(grp_line, text=_T("刷新分组"),
                                      width=_btn_w(_T("刷新分组"), 8),
                                      command=lambda: _load_groups())
        btn_group_reload.pack(side="left", padx=(6, 0))
        lbl_group_hint = ttk.Label(row_group,
                                   text=_T("请先填写 sub2api 地址并完成登录后再选择分组"),
                                   foreground="#666666", wraplength=470, justify="left")
        lbl_group_hint.pack(anchor="w", pady=(2, 0))
        _group_map = {}
        _grp_gen = [0]

        def _set_group_hint(text, color="#666666"):
            try:
                lbl_group_hint.configure(text=text, foreground=color)
            except Exception:
                pass

        def _on_group_pick(event=None):
            disp = v_group_show.get()
            gid = _group_map.get(disp)
            if gid is not None:
                v_s2a_group.set(str(gid))
                _set_group_hint(_T("已选择分组: %s（Group ID %s）") % (disp, gid))

        cbo_group.bind("<<ComboboxSelected>>", _on_group_pick)

        def _group_form_cfg():
            return s2a_normalize_cfg({
                "enabled": True,
                "base": (v_s2a_base.get() or "").strip(),
                "group": (v_s2a_group.get() or "").strip(),
                "email": (v_s2a_email.get() or "").strip(),
                "password": v_s2a_pwd.get() or "",
                "fail_rounds": v_s2a_fail.get() or S2A_DEFAULT_FAIL_ROUNDS,
                "max_remove_pct": v_s2a_pct.get() or S2A_DEFAULT_MAX_REMOVE_PCT,
                "auto_enable": bool(v_s2a_auto.get()),
                "auto_sync_models": bool(v_s2a_auto_sync.get()),
                "acct_search": (v_acct_search.get() or "").strip() or "nvapi",
            })

        ttk.Label(tab2, text=_T("邮箱:")).grid(row=4, column=0, sticky="w", pady=4)
        e_s2a_email = ttk.Entry(tab2, textvariable=v_s2a_email, width=46)
        e_s2a_email.grid(row=4, column=1, columnspan=2, sticky="we", padx=(8, 0), pady=4)

        ttk.Label(tab2, text=_T("密码:")).grid(row=5, column=0, sticky="w", pady=4)
        e_s2a_pwd = ttk.Entry(tab2, textvariable=v_s2a_pwd, width=46, show="●")
        e_s2a_pwd.grid(row=5, column=1, sticky="we", padx=(8, 0), pady=4)

        def toggle_s2a_pwd():
            e_s2a_pwd.configure(show="" if e_s2a_pwd.cget("show") else "●")

        btn_s2a_pwd_show = ttk.Button(tab2, text=_T("显示"), width=_btn_w(_T("显示"), 6),
                                      command=toggle_s2a_pwd)
        btn_s2a_pwd_show.grid(row=5, column=2, padx=(6, 0))

        row_test = ttk.Frame(tab2)
        row_test.grid(row=6, column=1, columnspan=2, sticky="w", padx=(8, 0), pady=(0, 4))
        btn_s2a_test = ttk.Button(row_test, text=_T("测试登录"),
                                  command=lambda: _test_s2a_login())
        btn_s2a_test.pack(side="left")
        ttk.Label(row_test, text=_T("密码保存在本机 config.json"),
                  foreground="#666666").pack(side="left", padx=(10, 0))

        ttk.Label(tab2, text=_T("连续失败轮数:")).grid(row=7, column=0, sticky="w", pady=4)
        row_fail = ttk.Frame(tab2)
        row_fail.grid(row=7, column=1, columnspan=2, sticky="w", padx=(8, 0), pady=4)
        ttk.Entry(row_fail, textvariable=v_s2a_fail, width=6,
                  validate="key", validatecommand=vcmd).pack(side="left")
        ttk.Label(row_fail, text=_T("达到该轮数才移出白名单（默认 3）"),
                  foreground="#666666").pack(side="left", padx=(10, 0))

        ttk.Label(tab2, text=_T("单轮最大移除比例(%):")).grid(row=8, column=0, sticky="w", pady=4)
        row_pct = ttk.Frame(tab2)
        row_pct.grid(row=8, column=1, columnspan=2, sticky="w", padx=(8, 0), pady=4)
        ttk.Entry(row_pct, textvariable=v_s2a_pct, width=6,
                  validate="key", validatecommand=vcmd).pack(side="left")
        ttk.Label(row_pct, text=_T("超过该比例则本轮不更新（默认 50）"),
                  foreground="#666666").pack(side="left", padx=(10, 0))

        ttk.Checkbutton(tab2, text=_T("自动开启 model_allowlist.enabled"),
                        variable=v_s2a_auto).grid(row=9, column=0, columnspan=3,
                                                  sticky="w", pady=(6, 0))
        ttk.Label(tab2, text=_T("仅定时检测触发；手动「模型检测」不会更新。"),
                  foreground="#666666").grid(row=10, column=0, columnspan=3,
                                             sticky="w", pady=(6, 0))

        # ---- 上游账号模型批量同步 ----
        ttk.Separator(tab2, orient="horizontal").grid(
            row=11, column=0, columnspan=3, sticky="we", pady=(10, 6))
        ttk.Label(tab2, text=_T("账号关键词:")).grid(row=12, column=0, sticky="w", pady=4)
        row_acct = ttk.Frame(tab2)
        row_acct.grid(row=12, column=1, columnspan=2, sticky="we", padx=(8, 0), pady=4)
        ttk.Entry(row_acct, textvariable=v_acct_search, width=18).pack(side="left")
        ttk.Label(row_acct, text=_T("按账号名/备注模糊搜索（默认 nvapi）"),
                  foreground="#666666").pack(side="left", padx=(10, 0))
        row_sync_up = ttk.Frame(tab2)
        row_sync_up.grid(row=13, column=0, columnspan=3, sticky="we", pady=(2, 0))
        btn_sync_up = ttk.Button(row_sync_up, text=_T("同步上游模型"),
                                 width=_btn_w(_T("同步上游模型"), 12),
                                 command=lambda: _sync_account_models())
        btn_sync_up.pack(side="left")
        lbl_sync_state = ttk.Label(row_sync_up, text="", foreground="#666666",
                                   wraplength=420, justify="left")
        lbl_sync_state.pack(side="left", padx=(10, 0))
        ttk.Label(tab2,
                  text=_T("拉取当前方案上游的模型列表，批量写入匹配账号的 model_mapping（只更新有差异的账号）。"),
                  foreground="#666666", wraplength=470, justify="left").grid(
            row=14, column=0, columnspan=3, sticky="w", pady=(6, 0))

        _sync_gen = [0]

        def _set_sync_state(text, color="#666666"):
            try:
                lbl_sync_state.configure(text=text, foreground=color)
            except Exception:
                pass

        def _sync_account_models():
            t_base = (v_s2a_base.get() or "").strip()
            if not t_base:
                warn(_T("请先填写 sub2api 地址"))
                return
            if not (v_s2a_email.get() or "").strip() or not (v_s2a_pwd.get() or "").strip():
                warn(_T("请先完成登录（填写邮箱和密码）后再选择分组"))
                return
            p_base = (v_base.get() or "").strip()
            p_key = (v_key.get() or "").strip()
            if not p_base or not p_key:
                warn(_T("请先填写方案地址和 Key"))
                return
            if str(btn_sync_up.cget("state")) == "disabled":
                return
            cfg = _group_form_cfg()
            search = (v_acct_search.get() or "").strip() or "nvapi"
            _sync_gen[0] += 1
            gen = _sync_gen[0]
            btn_sync_up.configure(state="disabled")
            _set_sync_state(_T("正在拉取上游模型列表..."))
            box = {}

            def report(stage, done, total, text):
                box["state"] = text

            def work():
                try:
                    base_norm = normalize_base(p_base, bool(v_v1.get()))
                    models = fetch_models(base_norm, p_key,
                                          (self.v_models_path.get() or "/models"),
                                          timeout=30)
                    if not models:
                        box["err"] = _T("上游模型列表为空")
                        return
                    summary, err = s2a_sync_accounts_models(
                        cfg, models, search=search, backup_dir=CONFIG_DIR,
                        progress=report)
                    if err:
                        box["err"] = err
                        return
                    box["summary"] = summary
                except Exception as e:
                    box["err"] = str(e).strip() or type(e).__name__

            def poll():
                if gen != _sync_gen[0]:
                    return
                try:
                    if not dlg.winfo_exists():
                        return
                except Exception:
                    return
                if "state" in box:
                    _set_sync_state(box.pop("state"))
                if "err" in box or "summary" in box:
                    try:
                        btn_sync_up.configure(state="normal")
                    except Exception:
                        pass
                    if "err" in box:
                        err = box["err"]
                        _set_sync_state(_T("同步失败: %s") % _T(err), "#c0392b")
                        self.log(_T("批量同步账号模型失败: %s") % _T(err))
                    else:
                        s = box["summary"]
                        fail = len(s.get("failed") or [])
                        msg = _T("同步完成: 上游 %d 个模型，账号 %d 个，需更新 %d 个，成功 %d 个，失败 %d 个") % (
                            s.get("models", 0), s.get("accounts", 0), s.get("need", 0),
                            s.get("updated", 0), fail)
                        _set_sync_state(msg, ("#c0392b" if fail else "#2e7d32"))
                        self.log(_T("批量同步账号模型: %s") % msg)
                    return
                try:
                    dlg.after(150, poll)
                except Exception:
                    pass

            threading.Thread(target=work, daemon=True, name="s2a-acct-sync").start()
            poll()

        def _load_groups():
            base = (v_s2a_base.get() or "").strip()
            _grp_gen[0] += 1
            gen = _grp_gen[0]
            if not base:
                _group_map.clear()
                cbo_group.configure(values=[], state="disabled")
                v_group_show.set("")
                _set_group_hint(_T("请先填写 sub2api 地址并完成登录后再选择分组"))
                return
            if not (v_s2a_email.get() or "").strip() or not (v_s2a_pwd.get() or "").strip():
                _group_map.clear()
                cbo_group.configure(values=[], state="disabled")
                v_group_show.set("")
                _set_group_hint(_T("请先完成登录（填写邮箱和密码）后再选择分组"))
                return
            cfg = _group_form_cfg()
            cbo_group.configure(state="disabled")
            _set_group_hint(_T("正在加载分组..."))
            box = {}

            def work():
                box["r"] = s2a_list_groups(cfg)

            def poll():
                if gen != _grp_gen[0]:
                    return
                if "r" not in box:
                    try:
                        if dlg.winfo_exists():
                            dlg.after(120, poll)
                    except Exception:
                        pass
                    return
                try:
                    if not dlg.winfo_exists():
                        return
                except Exception:
                    return
                groups, err = box["r"]
                if err:
                    _group_map.clear()
                    cbo_group.configure(values=[], state="disabled")
                    v_group_show.set("")
                    _set_group_hint(
                        _T("加载分组失败: %s（可先点「测试登录」确认登录状态）") % err,
                        "#c0392b")
                    return
                if not groups:
                    _group_map.clear()
                    cbo_group.configure(values=[], state="disabled")
                    v_group_show.set("")
                    _set_group_hint(_T("未获取到任何分组"))
                    return
                mapping = {}
                names = []
                for gid, gname in groups:
                    disp = gname or (_T("分组 %s") % gid)
                    if disp in mapping:
                        disp = "%s (%s)" % (disp, gid)
                    mapping[disp] = str(gid)
                    names.append(disp)
                _group_map.clear()
                _group_map.update(mapping)
                cbo_group.configure(values=names, state="readonly")
                cur = (v_s2a_group.get() or "").strip()
                picked = ""
                for disp, gid in mapping.items():
                    if gid == cur:
                        picked = disp
                        break
                if picked:
                    v_group_show.set(picked)
                    _set_group_hint(_T("已选择分组: %s（Group ID %s）") % (picked, cur))
                elif cur:
                    v_group_show.set("")
                    _set_group_hint(
                        _T("当前配置的 Group ID %s 不在列表中，请重新选择") % cur,
                        "#c0392b")
                else:
                    v_group_show.set("")
                    _set_group_hint(_T("共 %d 个分组，请选择") % len(groups))

            threading.Thread(target=work, daemon=True, name="s2a-groups").start()
            poll()

        def _test_s2a_login():
            t_base = (v_s2a_base.get() or "").strip()
            t_email = (v_s2a_email.get() or "").strip()
            t_pwd = v_s2a_pwd.get() or ""
            if not t_base or not t_email or not t_pwd:
                warn(_T("请先填写 sub2api 地址、邮箱和密码"))
                return
            btn_s2a_test.configure(state="disabled")
            box = {}

            def work():
                box["r"] = s2a_login(t_base, t_email, t_pwd)

            def poll():
                if "r" not in box:
                    try:
                        if dlg.winfo_exists():
                            dlg.after(150, poll)
                    except Exception:
                        pass
                    return
                _tok, exp, user, err = box["r"]
                try:
                    if not dlg.winfo_exists():
                        return
                    btn_s2a_test.configure(state="normal")
                    if err or not _tok:
                        warn(_T("登录失败: %s") % (err or _T("未知错误")))
                    else:
                        ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(exp))
                        role = (user or {}).get("role") or "admin"
                        _load_groups()
                        warn(_T("登录成功，账号角色: %s\nToken 有效期至: %s") % (role, ts))
                except Exception:
                    pass

            threading.Thread(target=work, daemon=True, name="s2a-login-test").start()
            poll()

        try:
            dlg.after(200, _load_groups)
        except Exception:
            pass

        def warn(msg):
            _alert(dlg, _T("提示"), msg)
            try:
                dlg.grab_set()
            except Exception:
                pass

        def ok(*a):
            name = (v_name.get() or "").strip()
            base = (v_base.get() or "").strip()
            if not name:
                warn(_T("请输入方案名称"))
                return
            if not base:
                warn(_T("请填写模型地址"))
                return
            iv_s = (v_int.get() or "").strip()
            if iv_s and (not (iv_s.isascii() and iv_s.isdigit()) or int(iv_s) <= 0):
                warn(_T("自动检测间隔必须是正整数分钟，留空则不开启"))
                return
            s2a_on = bool(v_s2a_on.get())
            s2a_auto_sync = bool(v_s2a_auto_sync.get())
            s2a_base = (v_s2a_base.get() or "").strip()
            s2a_group = (v_s2a_group.get() or "").strip()
            s2a_email = (v_s2a_email.get() or "").strip()
            s2a_pwd = (v_s2a_pwd.get() or "").strip()
            fail_s = (v_s2a_fail.get() or "").strip()
            pct_s = (v_s2a_pct.get() or "").strip()
            if s2a_on or s2a_auto_sync:
                if not s2a_base:
                    warn(_T("请填写 sub2api 地址"))
                    return
                if not s2a_email:
                    warn(_T("请填写 sub2api 登录邮箱"))
                    return
                if "@" not in s2a_email:
                    warn(_T("sub2api 登录邮箱格式不正确"))
                    return
                if not s2a_pwd:
                    warn(_T("请填写 sub2api 登录密码"))
                    return
            if s2a_on:
                if not s2a_group:
                    warn(_T("请先完成登录并选择分组"))
                    return
                if not (s2a_group.isascii() and s2a_group.isdigit() and int(s2a_group) > 0):
                    warn(_T("Group ID 必须是正整数"))
                    return
                if not (fail_s.isascii() and fail_s.isdigit() and 1 <= int(fail_s) <= 20):
                    warn(_T("连续失败轮数必须是 1~20 的整数"))
                    return
                if not (pct_s.isascii() and pct_s.isdigit() and 1 <= int(pct_s) <= 100):
                    warn(_T("单轮最大移除比例必须是 1~100 的整数"))
                    return
            s2a_out = s2a_normalize_cfg({
                "enabled": s2a_on, "base": s2a_base, "group": s2a_group,
                "email": s2a_email,
                "password": s2a_pwd,
                "fail_rounds": int(fail_s) if fail_s.isascii() and fail_s.isdigit() else S2A_DEFAULT_FAIL_ROUNDS,
                "max_remove_pct": int(pct_s) if pct_s.isascii() and pct_s.isdigit() else S2A_DEFAULT_MAX_REMOVE_PCT,
                "auto_enable": bool(v_s2a_auto.get()),
                "auto_sync_models": s2a_auto_sync,
                "acct_search": (v_acct_search.get() or "").strip() or "nvapi"})
            result["value"] = {"name": name, "base": base,
                               "key": (v_key.get() or "").strip(),
                               "auto_v1": bool(v_v1.get()),
                               "interval": int(iv_s) if iv_s else 0,
                               "s2a": s2a_out}
            try:
                dlg.grab_release()
            except Exception:
                pass
            dlg.destroy()

        def cancel(*a):
            try:
                dlg.grab_release()
            except Exception:
                pass
            dlg.destroy()

        bar = ttk.Frame(body)
        bar.pack(fill="x", pady=(12, 0))
        ttk.Button(bar, text=_T("取消"), width=_btn_w(_T("取消"), 8),
                   command=cancel).pack(side="right", padx=(8, 0))
        ttk.Button(bar, text=_T("确定"), width=_btn_w(_T("确定"), 8),
                   command=ok).pack(side="right")
        dlg.protocol("WM_DELETE_WINDOW", cancel)
        dlg.bind("<Escape>", lambda e: cancel())
        dlg.bind("<Return>", lambda e: ok())
        self._center_modal(dlg)
        dlg.deiconify()
        dlg.lift()
        try:
            dlg.grab_set()
        except Exception:
            pass
        e_name.focus_set()
        dlg.wait_window()
        return result["value"]

    def open_profiles(self):
        """「配置方案…」管理窗：使用 / 保存当前 / 编辑 / 删除。"""
        if self.running or getattr(self, "_probe_checking", False):
            _alert(self, _T("提示"), _T("正在同步或测试中，无法切换方案"))
            return
        old = getattr(self, "_prof_dlg", None)
        if old is not None:
            try:
                if old.winfo_exists():
                    old.lift()
                    return
            except Exception:
                pass

        dlg = tk.Toplevel(self)
        self._prof_dlg = dlg
        dlg.withdraw()
        dlg.title(_T("配置方案"))
        dlg.resizable(False, False)
        try:
            dlg.transient(self)
        except Exception:
            pass
        body = ttk.Frame(dlg, padding=(16, 14, 16, 12))
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=_T("选择一个已保存的方案，或把当前地址和 Key 保存为新方案。"),
                  wraplength=600, justify="left").pack(anchor="w")

        box = ttk.Frame(body)
        box.pack(fill="both", expand=True, pady=(10, 10))
        cols = ("name", "base", "key", "interval")
        tv = ttk.Treeview(box, columns=cols, show="headings", selectmode="browse", height=7)
        tv.heading("name", text=_T("名称"))
        tv.heading("base", text=_T("模型地址"))
        tv.heading("key", text="API Key")
        tv.heading("interval", text=_T("自动检测"))
        tv.column("name", width=120, stretch=False)
        tv.column("base", width=210, stretch=True)
        tv.column("key", width=86, stretch=False)
        tv.column("interval", width=124, stretch=False, anchor="center")
        vsb = ttk.Scrollbar(box, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=vsb.set)
        tv.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        box.rowconfigure(0, weight=1)
        box.columnconfigure(0, weight=1)

        def alert(msg):
            _alert(dlg, _T("提示"), msg)
            try:
                dlg.grab_set()
                dlg.lift()
            except Exception:
                pass

        def confirm(msg):
            pick = _dialog(dlg, _T("提示"), msg,
                           [("no", _T("否")), ("yes", _T("是"))],
                           default="yes", escape="no")
            try:
                dlg.grab_set()
                dlg.lift()
            except Exception:
                pass
            return pick == "yes"

        def selected():
            sel = tv.selection()
            return str(sel[0]) if sel else ""

        def find(name):
            return next((p for p in self.profiles if p["name"] == name), None)

        def refresh(select=""):
            tv.delete(*tv.get_children())
            for p in self.profiles:
                tv.insert("", "end", iid=p["name"],
                          values=(p["name"], p["base"], self._mask_key(p["key"]),
                                  self._fmt_interval(p.get("interval", 0))))
            if select and tv.exists(select):
                tv.selection_set(select)
                tv.focus(select)
                tv.see(select)
            elif self.profiles:
                first = self.active_profile if tv.exists(self.active_profile) else self.profiles[0]["name"]
                tv.selection_set(first)
                tv.focus(first)

        def on_save_current():
            base = (self.v_base.get() or "").strip()
            if not base:
                alert(_T("请填写模型地址"))
                return
            name = self._ask_text(_T("保存为方案"), _T("方案名称:"),
                                  self._profile_default_name(base))
            if name is None:
                return
            entry = {"name": name, "base": base,
                     "key": (self.v_key.get() or "").strip(),
                     "auto_v1": bool(self.v_auto_v1.get()),
                     "interval": self._parse_interval(getattr(self, "auto_interval", 0)),
                     "s2a": s2a_default_cfg()}
            oldp = find(name)
            if oldp is not None:
                if not confirm(_T("方案已存在: %s，是否覆盖？") % name):
                    return
                # 覆盖保存只更新地址/Key/间隔，保留该方案已配置的 sub2api 白名单参数
                entry["s2a"] = s2a_normalize_cfg(oldp.get("s2a"))
                oldp.update(entry)
                msg = _T("已覆盖方案: %s")
            else:
                self.profiles.append(entry)
                msg = _T("已保存方案: %s")
            self.active_profile = name
            self.save_config()
            refresh(select=name)
            self.lbl_status.configure(text=msg % name)
            self.log(msg % name)

        def on_use():
            name = selected()
            prof = find(name) if name else None
            if prof is None:
                alert(_T("请先选中一个方案"))
                return
            if self.use_profile(name, parent=dlg):
                close()

        def on_edit():
            name = selected()
            prof = find(name) if name else None
            if prof is None:
                alert(_T("请先选中一个方案"))
                return
            newp = self._profile_form(_T("编辑方案"), prof)
            if not newp:
                return
            if newp["name"] != prof["name"] and find(newp["name"]) is not None:
                alert(_T("方案名称已存在: %s") % newp["name"])
                return
            old_name = prof["name"]
            prof.update(newp)
            if self.active_profile == old_name:
                self.active_profile = prof["name"]
            # 改的是当前生效方案：立即应用新的自动检测间隔并重新计时
            if self.active_profile == prof["name"]:
                self.auto_interval = self._parse_interval(prof.get("interval", 0))
                self._schedule_auto_probe()
                if self.auto_interval > 0:
                    self.log(_T("已开启自动检测: 每 %d 分钟") % self.auto_interval)
                else:
                    self.log(_T("自动检测已关闭"))
            self.save_config()
            refresh(select=prof["name"])

        def on_delete():
            name = selected()
            prof = find(name) if name else None
            if prof is None:
                alert(_T("请先选中一个方案"))
                return
            if not confirm(_T("确定删除方案「%s」吗？") % name):
                return
            was_active = (self.active_profile == name)
            self.profiles = [p for p in self.profiles if p["name"] != name]
            if was_active:
                self.active_profile = ""
                self.auto_interval = 0
                self._schedule_auto_probe()
            self.save_config()
            refresh()
            self.log(_T("已删除方案: %s") % name)

        def close():
            try:
                dlg.grab_release()
            except Exception:
                pass
            try:
                dlg.destroy()
            except Exception:
                pass
            self._prof_dlg = None

        tv.bind("<Double-1>", lambda e: on_use())

        bar = ttk.Frame(body)
        bar.pack(fill="x")
        ttk.Button(bar, text=_T("保存为方案"), width=_btn_w(_T("保存为方案"), 10),
                   command=on_save_current).pack(side="left", padx=(0, 6))
        ttk.Button(bar, text=_T("编辑"), width=_btn_w(_T("编辑"), 6),
                   command=on_edit).pack(side="left", padx=(0, 6))
        ttk.Button(bar, text=_T("删除"), width=_btn_w(_T("删除"), 6),
                   command=on_delete).pack(side="left")
        ttk.Button(bar, text=_T("关闭"), width=_btn_w(_T("关闭"), 6),
                   command=close).pack(side="right", padx=(6, 0))
        ttk.Button(bar, text=_T("使用"), width=_btn_w(_T("使用"), 6),
                   command=on_use).pack(side="right")

        dlg.protocol("WM_DELETE_WINDOW", close)
        dlg.bind("<Escape>", lambda e: close())

        # 默认选中当前方案所在行；列表为空时提示先保存
        refresh()
        # 英文文案较长时按实际需要的宽度撑开，避免右侧列/按钮被裁掉
        dlg.update_idletasks()
        self._center_modal(dlg, w=max(640, dlg.winfo_reqwidth()))
        dlg.deiconify()
        dlg.lift()
        try:
            dlg.grab_set()
        except Exception:
            pass
        dlg.wait_window()

    def use_profile(self, name, parent=None):
        """切换到指定方案：回填地址/Key，并清空模型列表与检测/测试结果。"""
        alert_parent = parent or self
        prof = next((p for p in self.profiles if p["name"] == name), None)
        if prof is None:
            _alert(alert_parent, _T("提示"), _T("方案不存在"))
            return False
        if self.running or getattr(self, "_probe_checking", False):
            _alert(alert_parent, _T("提示"), _T("正在同步或测试中，无法切换方案"))
            return False
        try:
            if self.btn_sync.instate(["disabled"]):
                _alert(alert_parent, _T("提示"), _T("正在同步或测试中，无法切换方案"))
                return False
        except Exception:
            pass
        self.v_base.set(prof.get("base", ""))
        self.v_key.set(prof.get("key", ""))
        self.v_auto_v1.set(bool(prof.get("auto_v1", True)))
        self.active_profile = name
        self.auto_interval = self._parse_interval(prof.get("interval", 0))
        # 换网关后旧模型、勾选、检测结果、压测结果全属于上一个地址，全部清空，
        # 等用户重新点「同步模型」
        self._probe_gen = getattr(self, "_probe_gen", 0) + 1
        self._probe_checking = False
        self.probe_results = {}
        self.models = []
        self.checked = set()
        self.records = []
        self.summary = {}
        try:
            self.tree_detail.delete(*self.tree_detail.get_children())
            self.tree_sum.delete(*self.tree_sum.get_children())
        except Exception:
            pass
        self.render_models()
        if getattr(self, "replayer", None) is not None:
            try:
                self.replayer._reload_models()
            except Exception:
                pass
        self.save_config()
        try:
            self.btn_sync.configure(state="normal")
            self.btn_probe.configure(state="normal")
            self.lbl_status.configure(text=_T("同步模型中..."))
        except Exception:
            pass
        self._schedule_auto_probe()
        if self.auto_interval > 0:
            self.log(_T("已开启自动检测: 每 %d 分钟") % self.auto_interval)
        self.log(_T("已切换到方案: %s，正在自动同步模型") % name)
        # 切换方案后自动触发一次同步模型，免去手动再点一次
        try:
            self.after(0, self.on_sync)
        except Exception:
            pass
        return True

    # ---------------- 配置目录 ----------------
    def on_open_config_dir(self):
        """在资源管理器里打开配置目录，并选中 config.json。

        用 explorer /select 而不是直接 open 目录：
        打开的同时就高亮 config.json，用户一眼定位到文件。
        配置目录不存在时先建出来再打开，避免 explorer 弹「位置不可用」。
        """
        import subprocess
        try:
            d = CONFIG_DIR
            if not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
            target = CONFIG_FILE
            if os.path.exists(target):
                # /select,<路径>：打开父目录并选中该文件
                subprocess.Popen(["explorer", "/select,", target])
            else:
                subprocess.Popen(["explorer", d])
        except Exception as e:
            _alert(self, _T("打开失败"), _T("无法打开配置目录: %s") % e)

    # ---------------- 系统设置 ----------------
    def on_system_settings(self):
        """打开「系统设置」弹窗：配置目录、代理、窗口行为、开机自启动。"""
        old = getattr(self, "_sys_dlg", None)
        if old is not None:
            try:
                if old.winfo_exists():
                    old.lift()
                    old.focus_force()
                    return
            except Exception:
                pass
        win = tk.Toplevel(self)
        win.withdraw()
        win.title(_T("系统设置"))
        win.resizable(False, False)
        try:
            win.transient(self)
        except Exception:
            pass
        self._sys_dlg = win

        body = ttk.Frame(win, padding=(16, 14, 16, 12))
        body.pack(fill="both", expand=True)
        hint_font = ("Microsoft YaHei UI", 9)

        # --- 配置目录 ---
        sec_dir = ttk.LabelFrame(body, text=_T("配置目录"))
        sec_dir.pack(fill="x")
        ttk.Label(sec_dir, text=_T("地址、Key、配置方案与检测历史都保存在这个目录：")).pack(
            anchor="w", padx=10, pady=(8, 4))
        row_dir = ttk.Frame(sec_dir)
        row_dir.pack(fill="x", padx=10)
        e_dir = ttk.Entry(row_dir, font=("Consolas", 9))
        try:
            e_dir.insert(0, CONFIG_DIR)
        except Exception:
            pass
        e_dir.configure(state="readonly")
        e_dir.pack(side="left", fill="x", expand=True, ipady=2)
        ttk.Button(row_dir, text=_T("打开目录"), width=_btn_w(_T("打开目录"), 8),
                   command=self.on_open_config_dir).pack(side="left", padx=(8, 0))
        ttk.Label(sec_dir, text=_T("点击「打开目录」会在资源管理器中定位并选中 config.json。"),
                  foreground="#666", font=hint_font).pack(anchor="w", padx=10, pady=(4, 8))

        # --- 代理（抓包 / 网络排查） ---
        sec_prx = ttk.LabelFrame(body, text=_T("代理（抓包 / 网络排查）"))
        sec_prx.pack(fill="x", pady=(12, 0))
        ttk.Label(sec_prx, text=_T("代理地址（留空 = 不走代理）")).pack(
            anchor="w", padx=10, pady=(8, 4))
        row_prx = ttk.Frame(sec_prx)
        row_prx.pack(fill="x", padx=10)
        e_proxy = ttk.Entry(row_prx, font=("Consolas", 10))
        e_proxy.pack(side="left", fill="x", expand=True, ipady=2)
        try:
            e_proxy.insert(0, get_proxy())
        except Exception:
            pass
        v_ignore_ssl = tk.BooleanVar(value=IGNORE_SSL)
        ttk.Checkbutton(sec_prx, text=_T("忽略 SSL 证书错误（抓包代理用）"),
                        variable=v_ignore_ssl).pack(anchor="w", padx=10, pady=(6, 0))
        row_pt = ttk.Frame(sec_prx)
        row_pt.pack(fill="x", padx=10, pady=(6, 0))
        lbl_proxy_state = ttk.Label(row_pt, text="", foreground="#666")
        lbl_proxy_state.pack(side="left")

        def test_proxy():
            url = e_proxy.get().strip()
            if not url:
                lbl_proxy_state.configure(text=_T("请先填写代理地址"), foreground="#c0392b")
                return
            if "://" not in url:
                url = "http://" + url
            set_proxy(url, ignore_ssl=bool(v_ignore_ssl.get()))
            lbl_proxy_state.configure(text=_T("正在测试代理..."), foreground="#666")
            win.update_idletasks()

            def work():
                try:
                    base = self.base_url()
                    key = self.v_key.get()
                    models = fetch_models(base, key, self.v_models_path.get(), timeout=20)
                    msg = _T("代理可用，拿到 %d 个模型") % len(models)
                    color = "#1a7f37"
                except Exception as ex:
                    msg = _T("代理测试失败: %s") % str(ex)[:160]
                    color = "#c0392b"
                try:
                    win.after(0, lambda: (win.winfo_exists() and
                                          lbl_proxy_state.configure(text=msg, foreground=color)))
                except Exception:
                    pass

            threading.Thread(target=work, daemon=True).start()

        ttk.Button(row_pt, text=_T("测试连通性"), width=_btn_w(_T("测试连通性"), 9),
                   command=test_proxy).pack(side="right")
        ttk.Label(sec_prx, text=_T("格式：http://IP:端口 或 https://IP:端口 或 socks5://IP:端口；把地址清空后保存即停用。"),
                  foreground="#666", font=hint_font, wraplength=520,
                  justify="left").pack(anchor="w", padx=10, pady=(4, 8))

        # --- 窗口与启动 ---
        sec_sys = ttk.LabelFrame(body, text=_T("窗口与启动"))
        sec_sys.pack(fill="x", pady=(12, 0))
        v_close_tray = tk.BooleanVar(value=bool(getattr(self, "close_to_tray", True)))
        ttk.Checkbutton(sec_sys, text=_T("关闭窗口时最小化到系统托盘"),
                        variable=v_close_tray).pack(anchor="w", padx=10, pady=(8, 0))
        ttk.Label(sec_sys, text=_T("关闭窗口后程序在后台继续运行，右键托盘图标可退出。"),
                  foreground="#666", font=hint_font).pack(anchor="w", padx=10, pady=(0, 8))
        try:
            is_auto, _cmd = get_autostart()
        except Exception:
            is_auto = bool(getattr(self, "autostart", False))
        v_auto = tk.BooleanVar(value=is_auto)
        ttk.Checkbutton(sec_sys, text=_T("登录 Windows 后自动启动 model-bench"),
                        variable=v_auto).pack(anchor="w", padx=10, pady=(0, 0))
        ttk.Label(sec_sys, text=_T("仅为当前用户添加启动项，取消勾选即移除。"),
                  foreground="#666", font=hint_font).pack(anchor="w", padx=10, pady=(0, 8))

        # --- 界面语言 ---
        sec_lang = ttk.LabelFrame(body, text=_T("界面语言"))
        sec_lang.pack(fill="x", pady=(12, 0))
        row_lang = ttk.Frame(sec_lang)
        row_lang.pack(fill="x", padx=10, pady=(8, 4))
        ttk.Label(row_lang, text=_T("语言:")).pack(side="left")
        v_lang_dlg = tk.StringVar(value="English" if get_lang() == "en" else "中文")
        cb_lang_dlg = ttk.Combobox(row_lang, textvariable=v_lang_dlg, width=10,
                                   state="readonly", values=["中文", "English"])
        cb_lang_dlg.pack(side="left", padx=(6, 0))
        ttk.Label(sec_lang, text=_T("保存后立即生效，并重建主界面。"),
                  foreground="#666", font=hint_font).pack(anchor="w", padx=10, pady=(0, 8))

        btns = ttk.Frame(body)
        btns.pack(fill="x", pady=(14, 0))
        lbl_msg = ttk.Label(btns, text="", foreground="#c0392b")
        lbl_msg.pack(side="left")

        def close():
            try:
                win.grab_release()
            except Exception:
                pass
            try:
                win.destroy()
            except Exception:
                pass
            self._sys_dlg = None

        def save():
            self.close_to_tray = bool(v_close_tray.get())
            # 代理设置：空地址 = 停用
            p_url = e_proxy.get().strip()
            if p_url and "://" not in p_url:
                p_url = "http://" + p_url
            p_ignore = bool(v_ignore_ssl.get())
            set_proxy(p_url, ignore_ssl=p_ignore)
            want_auto = bool(v_auto.get())
            ok, err = set_autostart(want_auto)
            if not ok:
                lbl_msg.configure(text=_T("开机自启动设置失败"))
                try:
                    self.log(_T("修改开机自启动失败: %s") % err)
                except Exception:
                    pass
                _alert(win, _T("设置失败"), _T("无法修改开机启动项: %s") % err)
                try:
                    win.grab_set()
                    win.lift()
                except Exception:
                    pass
                return
            self.autostart = want_auto
            self.save_config()
            try:
                self.log(_T("系统设置已保存（关闭窗口%s，开机自启动%s）")
                         % (_T("最小化到托盘") if self.close_to_tray else _T("直接退出"),
                            _T("已开启") if want_auto else _T("已关闭")))
            except Exception:
                pass
            try:
                if p_url:
                    extra = _T(" (已忽略 SSL 证书错误)") if p_ignore else ""
                    self.log(_T("代理已启用: %s%s") % (p_url, extra))
                else:
                    self.log(_T("已关闭代理（直接走网络）"))
            except Exception:
                pass
            self._update_proxy_button()
            want_lang = "en" if v_lang_dlg.get() == "English" else "zh"
            lang_changed = want_lang != get_lang()
            close()
            if lang_changed:
                try:
                    self.v_lang.set("English" if want_lang == "en" else "中文")
                    self.on_change_lang()
                except Exception:
                    pass

        ttk.Button(btns, text=_T("保存"), width=_btn_w(_T("保存"), 6),
                   command=save).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text=_T("取消"), width=_btn_w(_T("取消"), 6),
                   command=close).pack(side="right")

        win.protocol("WM_DELETE_WINDOW", close)
        win.bind("<Escape>", lambda e: close())
        win.update_idletasks()
        self._center_dialog(win, max(560, win.winfo_reqwidth()), max(360, win.winfo_reqheight()))
        win.deiconify()
        win.lift()
        try:
            win.grab_set()
            win.focus_force()
        except Exception:
            pass

    # ---------------- 代理配置 ----------------
    def on_proxy_config(self):
        """兼容旧入口：代理设置已并入「系统设置」弹窗。"""
        self.on_system_settings()

    def _center_dialog(self, win, width, height):
        """把弹窗相对主窗口居中显示。

        必须在所有控件创建完之后调用 —— 否则 winfo_reqheight() 量的是
        空弹窗的大小，窗口会被定得过小，底部控件被挤扁
        （按钮文字被裁掉，界面上只剩一条白条）。

        这里还会兜底：如果内容仍然比给定高度大，就按内容放大窗口。
        """
        try:
            win.update_idletasks()
            win_w = win.winfo_reqwidth()
            win_h = win.winfo_reqheight()
            if win_w > width:
                width = win_w
            if win_h > height:
                height = win_h
            # 主窗口的位置和尺寸
            px = self.winfo_rootx()
            py = self.winfo_rooty()
            pw = self.winfo_width()
            ph = self.winfo_height()
            x = px + (pw - width) // 2
            y = py + (ph - height) // 2   # 上下居中
            # 别超出屏幕
            sw = win.winfo_screenwidth()
            sh = win.winfo_screenheight()
            x = max(0, min(x, sw - width))
            y = max(0, min(y, sh - height))
            win.geometry("%dx%d+%d+%d" % (width, height, x, y))
            win.update_idletasks()
        except Exception:
            try:
                win.geometry("%dx%d" % (width, height))
            except Exception:
                pass

    def _update_proxy_button(self):
        """兼容旧调用：代理按钮已移除，代理状态显示在「系统设置」弹窗里。"""
        btn = getattr(self, "btn_proxy", None)
        if btn is None:
            return
        try:
            p = get_proxy()
            btn.configure(text=_T("代理配置"))
            btn.configure(style=("ProxyOn.TButton" if p else "TButton"))
        except Exception:
            pass

    def log(self, msg):
        """写日志。

        tkinter 不是线程安全的：如果从工作线程调用会抛
        "main thread is not in main loop"。这里检测到非主线程时
        改为把消息塞进队列，由主线程的队列泵统一输出。
        """
        try:
            if threading.current_thread() is not threading.main_thread():
                self._q.put(("log", msg, None, None, None))
                return
        except Exception:
            pass
        try:
            self.txt_log.insert("end", "[%s] %s\n" % (time.strftime("%H:%M:%S"), msg))
            self.txt_log.see("end")
        except Exception:
            pass

    # ---------------- 后台提醒（窗口隐藏时防弹框卡死） ----------------
    def _window_shown(self):
        """主窗口当前是否真正显示在桌面（未隐藏到托盘、未最小化）。"""
        try:
            return bool(self.winfo_viewable()) and self.state() in ("normal", "zoomed")
        except Exception:
            return False

    def _notify_tray(self, title, text):
        """发系统托盘气泡提示；没有托盘时静默返回 False。"""
        try:
            tray = getattr(self, "_tray", None)
            if tray is not None and tray.alive:
                return bool(tray.notify(str(title), str(text)))
        except Exception:
            pass
        return False

    def _alert_or_notify(self, title, message):
        """后台消息要提醒用户时用这个入口。

        窗口可见：正常弹模态提示框。
        窗口隐藏到托盘 / 最小化：绝不能弹模态框——Toplevel 会跟着父窗口一起
        不可见，却仍然 grab 输入并卡在 wait_window 里，用户既看不到弹窗，
        也点不开主界面。此时改为写日志 + 托盘气泡 + 更新状态栏。
        """
        if self._window_shown():
            _alert(self, title, message)
            return
        try:
            self.log("%s: %s" % (_T(title), str(message)))
        except Exception:
            pass
        try:
            self.lbl_status.configure(text=_T(title))
        except Exception:
            pass
        self._notify_tray(_T(title), message)

    def base_url(self):
        return normalize_base(self.v_base.get(), self.v_auto_v1.get())

    # ---------------- API 格式 ----------------
    def api_format(self):
        """当前选中的 API 格式 key（chat / responses）。"""
        if AF is None:
            return "chat"
        k = AF.key_by_label(self.v_api_format.get())
        return k or AF.DEFAULT_FORMAT

    def on_change_api_format(self):
        """切换 API 格式：同步改写测试路径。

        两种格式的路径不一样（/chat/completions vs /responses），
        用户手填过自定义路径的话就别覆盖，只提示一下。
        """
        if AF is None:
            return
        fmt = self.api_format()
        want = AF.default_path(fmt)
        cur = (self.v_chat_path.get() or "").strip()
        # 当前路径是某个已知格式的默认路径 -> 直接换成新格式的
        known = {AF.default_path(k) for k in AF.keys()}
        if cur in known or not cur:
            self.v_chat_path.set(want)
        self.save_config()

    # ---------------- 重放器辅助 ----------------
    def _proxy_opener_for_replay(self):
        """重放器复用主窗口的代理配置。"""
        try:
            return _proxy_opener()
        except Exception:
            return None

    def _ssl_context_for_replay(self):
        """重放器复用主窗口的 SSL 设置（忽略证书时用）。"""
        try:
            return _ssl_context()
        except Exception:
            return None

    # ---------------- 同步模型 ----------------
    def on_sync(self):
        if self.running or getattr(self, "_probe_checking", False):
            return
        try:
            base = self.base_url()
        except Exception as e:
            _alert(self, _T("提示"), str(e))
            return
        # 注意：tkinter 控件不是线程安全的，必须在主线程读完再传给工作线程
        api_key = self.v_key.get()
        models_path = self.v_models_path.get()
        self.btn_sync.configure(state="disabled")
        self.lbl_status.configure(text=_T("同步模型中..."))
        self.log(_T("同步模型: %s%s") % (base, models_path))

        def work():
            try:
                models = fetch_models(base, api_key, models_path, timeout=30)
                self._q.put(("models", models, None, None))
            except Exception as e:
                self._q.put(("models", None, str(e), None))

        threading.Thread(target=work, daemon=True).start()

    # ---------------- 模型自动检测 ----------------
    def _schedule_auto_probe(self):
        """按 self.auto_interval（分钟）重新安排下一次自动模型检测；0=关闭。"""
        job = getattr(self, "_auto_job", None)
        if job is not None:
            try:
                self.after_cancel(job)
            except Exception:
                pass
            self._auto_job = None
        self.auto_interval = self._parse_interval(getattr(self, "auto_interval", 0))
        if self.auto_interval <= 0:
            return
        try:
            self._auto_job = self.after(self.auto_interval * 60 * 1000, self._auto_probe_fire)
        except Exception:
            self._auto_job = None

    def _auto_probe_fire(self):
        """定时到点：先同步最新模型列表，同步成功后再发起检测，并安排下一轮。"""
        self._auto_job = None
        minutes = self._parse_interval(getattr(self, "auto_interval", 0))
        if minutes <= 0:
            return
        busy = bool(self.running or getattr(self, "_probe_checking", False))
        if not busy:
            try:
                busy = bool(self.btn_sync.instate(["disabled"]))
            except Exception:
                pass
        if busy:
            try:
                self.log(_T("自动检测跳过: 正在压测或同步中"))
            except Exception:
                pass
            self._schedule_auto_probe()
            return
        try:
            self.base_url()
        except Exception as e:
            try:
                self.log(_T("自动检测跳过: %s") % e)
            except Exception:
                pass
            self._schedule_auto_probe()
            return
        try:
            self.log(_T("自动检测: 每 %d 分钟同步最新模型并检测") % minutes)
        except Exception:
            pass
        # 标记「本轮自动检测在等同步完成」：同步成功后接着检测最新模型
        self._auto_probe_after_sync = True
        try:
            self.on_sync()
        except Exception:
            self._auto_probe_after_sync = False
            self._schedule_auto_probe()
            return
        # 如果 on_sync 因某种原因没有真正启动（按钮未禁用），清标记并补排下一轮
        try:
            started = bool(self.btn_sync.instate(["disabled"]))
        except Exception:
            started = True
        if not started:
            self._auto_probe_after_sync = False
            self._schedule_auto_probe()

    # ---------------- 模型检测（真实对话探测） ----------------
    def on_probe(self, auto=False):
        """点击「模型检测」：对当前列表逐个真实调用一次最小对话请求。

        auto=True 表示由定时检测链路触发（同步成功后自动探测）；只有这种轮次
        完成后才会触发 sub2api 白名单联动。手动点击默认 auto=False，不联动。
        """
        if self.running or getattr(self, "_probe_checking", False):
            return
        if not self.models:
            try:
                self.lbl_status.configure(text=_T("模型检测: 暂无可检测的模型"))
            except Exception:
                pass
            return
        try:
            base = self.base_url()
        except Exception as e:
            _alert(self, _T("提示"), str(e))
            return
        api_key = (self.v_key.get() or "").strip()
        chat_path = (self.v_chat_path.get() or "/chat/completions").strip()
        fmt = self.api_format()
        models = list(self.models)
        self._probe_gen = getattr(self, "_probe_gen", 0) + 1
        gen = self._probe_gen
        self._probe_checking = True
        # 保留上一轮检测结果与颜色，检测完成后再整体替换刷新，
        # 避免每次定时检测开始时列表瞬间变回原始色
        try:
            self.btn_probe.configure(state="disabled")
            self.lbl_status.configure(text=_T("模型检测中: %d/%d") % (0, len(models)))
            self.log(_T("开始模型检测: %d 个模型（真实对话探测）") % len(models))
        except Exception:
            pass

        def work():
            try:
                res = probe_models(
                    base, api_key, models, chat_path=chat_path,
                    api_format=fmt, timeout=PROBE_TIMEOUT,
                    progress=lambda d, t: self._q.put(
                        ("probe_progress", {"gen": gen, "done": d, "total": t})))
                self._q.put(("probe_done", {"gen": gen, "results": res,
                                            "models": models, "auto": bool(auto)}))
            except Exception as e:
                msg = str(e).strip() or type(e).__name__
                self._q.put(("probe_error", {"gen": gen, "error": msg}))

        threading.Thread(target=work, daemon=True).start()
        self._schedule_auto_probe()  # 每检测一次（含手动）都从此刻重新计时

    def _handle_probe_msg(self, kind, payload):
        payload = payload if isinstance(payload, dict) else {}
        if payload.get("gen") != getattr(self, "_probe_gen", 0):
            return  # 过期轮次（同步覆盖了新列表或重新发起）
        if kind == "probe_progress":
            try:
                self.lbl_status.configure(
                    text=_T("模型检测中: %d/%d") % (int(payload.get("done") or 0),
                                                   int(payload.get("total") or 0)))
            except Exception:
                pass
        elif kind == "probe_done":
            res = payload.get("results") or {}
            self.probe_results = res if isinstance(res, dict) else {}
            self._probe_checking = False
            # 把本轮结果累加进持久化历史（成功/失败次数、最近成功/失败、最快/最慢响应）
            try:
                self._record_probe_history(self.probe_results)
            except Exception:
                pass
            try:
                self.render_models()
            except Exception:
                pass
            ok = sum(1 for v in self.probe_results.values() if v.get("status") == "ok")
            bad = len(self.probe_results) - ok
            try:
                self.lbl_status.configure(
                    text=_T("模型检测完成: 可用 %d / 不可用 %d") % (ok, bad))
                self.log(_T("模型检测完成: 可用 %d / 不可用 %d") % (ok, bad))
            except Exception:
                pass
            try:
                self.btn_probe.configure(state="normal")
            except Exception:
                pass
            if payload.get("auto"):
                try:
                    self._start_whitelist_update(payload.get("models") or [])
                except Exception as e:
                    try:
                        self.log(_T("sub2api 白名单更新启动失败: %s") % e)
                    except Exception:
                        pass
                try:
                    self._start_auto_sync_models()
                except Exception as e:
                    try:
                        self.log(_T("自动同步上游模型启动失败: %s") % e)
                    except Exception:
                        pass
        elif kind == "probe_error":
            self._probe_checking = False
            msg = str(payload.get("error") or "").strip()
            try:
                self.btn_probe.configure(state="normal")
            except Exception:
                pass
            try:
                short = msg.replace("\n", " ")[:80]
                self.lbl_status.configure(
                    text=_T("模型检测失败") + ((": " + short) if short else ""))
                self.log(_T("模型检测失败: %s") % msg)
            except Exception:
                pass

    # ---------------- sub2api 白名单联动（仅定时检测后触发） ----------------
    def _s2a_active_profile(self):
        name = getattr(self, "active_profile", "") or ""
        for p in getattr(self, "profiles", []) or []:
            if p.get("name") == name:
                return p
        return None

    def _start_whitelist_update(self, model_order=None):
        """定时检测完成后触发 sub2api 白名单联动（后台线程执行网络请求）。"""
        prof = self._s2a_active_profile()
        if prof is None:
            return
        cfg = s2a_normalize_cfg(prof.get("s2a"))
        if not cfg.get("enabled"):
            return
        if not s2a_cfg_ready(cfg):
            try:
                self.log(_T("白名单更新跳过: sub2api 配置不完整（需要地址、Group ID，以及 Token 或 邮箱密码）"))
            except Exception:
                pass
            return
        if getattr(self, "_wl_busy", False):
            try:
                self.log(_T("白名单更新跳过: 上一轮更新仍在进行"))
            except Exception:
                pass
            return
        results = dict(self.probe_results or {})
        if not results:
            return
        self._wl_busy = True
        prof_name = str(prof.get("name") or "")
        order = [str(m) for m in (model_order or [])]

        def work():
            try:
                summary = self._run_whitelist_update(prof_name, cfg, results, order)
            except Exception as e:
                summary = {"status": "error", "profile": prof_name,
                           "error": (str(e).strip() or type(e).__name__)}
            try:
                self._q.put(("whitelist", summary))
            except Exception:
                pass

        try:
            threading.Thread(target=work, daemon=True, name="wl-sync").start()
        except Exception as e:
            self._wl_busy = False
            try:
                self.log(_T("sub2api 白名单更新启动失败: %s") % e)
            except Exception:
                pass

    def _run_whitelist_update(self, prof_name, cfg, results, model_order):
        """后台线程：GET 分组 → 计算目标白名单 → 必要时 PUT model_allowlist。

        返回结构化摘要，由主线程写日志/托盘提示；不在此线程碰 tkinter。
        PUT 只提交 model_allowlist（sub2api 的 UpdateGroup 是部分更新，其它字段
        缺省不改），因此不会覆盖分组里的其它配置。
        """
        url = s2a_group_url(cfg.get("base"), cfg.get("group"))
        status, text, obj, auth_err = s2a_authed_request(cfg, url, "GET", timeout=20)
        if auth_err:
            return {"status": "error", "profile": prof_name, "error": auth_err}
        if status != 200 or not isinstance(obj, dict) or obj.get("code") not in (0, None):
            return {"status": "error", "profile": prof_name,
                    "error": s2a_err_text(status, text,
                                          obj if isinstance(obj, dict) else None)}
        data = obj.get("data") if isinstance(obj.get("data"), dict) else obj
        al = data.get("model_allowlist") if isinstance(data, dict) else None
        if not isinstance(al, dict):
            al = {}
        current = []
        for m in (al.get("models") or []):
            m = str(m).strip()
            if m and m not in current:
                current.append(m)
        cur_enabled = bool(al.get("enabled"))

        state = s2a_load_state()
        profs = state.setdefault("profiles", {})
        pstate = profs.get(prof_name)
        if not isinstance(pstate, dict):
            pstate = {}
        fail_rounds = int(cfg.get("fail_rounds") or S2A_DEFAULT_FAIL_ROUNDS)
        fail_streak_in = pstate.get("fail_streak") if isinstance(pstate.get("fail_streak"), dict) else {}
        desired, streak_out, added, removed = s2a_compute_round(
            results, model_order, current, fail_streak_in, fail_rounds)
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        pstate["fail_streak"] = streak_out
        pstate["last_run"] = now
        profs[prof_name] = pstate
        s2a_save_state(state)

        max_pct = int(cfg.get("max_remove_pct") or S2A_DEFAULT_MAX_REMOVE_PCT)
        skip = ""
        if not desired:
            skip = "no_available"
        elif current and removed and (len(removed) * 100.0 / len(current)) > max_pct:
            skip = "breaker"
        if skip:
            return {"status": "skipped", "reason": skip, "profile": prof_name,
                    "removed": len(removed), "current": len(current),
                    "available": len(desired), "max_pct": max_pct,
                    "added": len(added), "total_models": len(results)}
        if not added and not removed:
            return {"status": "unchanged", "profile": prof_name,
                    "total": len(desired)}

        new_enabled = True if cfg.get("auto_enable") else cur_enabled
        payload = {"model_allowlist": {"enabled": new_enabled, "models": desired}}
        st2, text2, obj2, auth_err2 = s2a_authed_request(cfg, url, "PUT", payload, timeout=20)
        status_obj = obj2 if isinstance(obj2, dict) else None
        if auth_err2 or st2 != 200 or status_obj is None or status_obj.get("code") not in (0, None):
            err = auth_err2 or s2a_err_text(st2, text2, status_obj)
            pstate["last_error"] = err
            profs[prof_name] = pstate
            s2a_save_state(state)
            return {"status": "error", "profile": prof_name, "error": err}
        pstate["last_push"] = desired
        pstate["last_push_at"] = now
        pstate.pop("last_error", None)
        profs[prof_name] = pstate
        s2a_save_state(state)
        return {"status": "updated", "profile": prof_name,
                "added": added, "removed": removed,
                "total": len(desired), "enabled": new_enabled}

    def _handle_whitelist_msg(self, payload):
        """主线程处理白名单联动结果：写日志 + 托盘提示。"""
        self._wl_busy = False
        if not isinstance(payload, dict):
            return
        st = payload.get("status")
        name = payload.get("profile") or ""
        try:
            if st == "updated":
                added = payload.get("added") or []
                removed = payload.get("removed") or []
                total = int(payload.get("total") or 0)
                self.log(_T("sub2api 白名单已更新[%s]: 新增 %d 个，移除 %d 个，当前共 %d 个")
                         % (name, len(added), len(removed), total))
                if added:
                    self.log(_T("新增白名单模型: %s") % ", ".join(added))
                if removed:
                    self.log(_T("移除白名单模型: %s") % ", ".join(removed))
                self._notify_tray(_T("sub2api 白名单已更新"),
                                  _T("新增 %d 个，移除 %d 个，共 %d 个")
                                  % (len(added), len(removed), total))
            elif st == "skipped":
                if payload.get("reason") == "no_available":
                    self.log(_T("白名单更新跳过: 本轮没有可用模型"))
                else:
                    rem = int(payload.get("removed") or 0)
                    cur = max(1, int(payload.get("current") or 0))
                    self.log(_T("白名单更新跳过: 预计移除 %d/%d（%d%%）超过熔断阈值 %d%%")
                             % (rem, int(payload.get("current") or 0),
                                int(round(rem * 100.0 / cur)),
                                int(payload.get("max_pct") or 50)))
            elif st == "unchanged":
                pass
            else:
                err = str(payload.get("error") or "unknown error")
                self.log(_T("sub2api 白名单更新失败: %s") % err)
                self._notify_tray(_T("sub2api 白名单更新失败"), err)
        except Exception:
            pass

    # ---------------- 定时检测后自动同步上游模型（/models -> 账号 model_mapping） ----------------
    def _start_auto_sync_models(self):
        """定时检测完成后，如勾选「自动同步上游模型」，后台线程执行与手动按钮等价的同步。"""
        prof = self._s2a_active_profile()
        if prof is None:
            return
        cfg = s2a_normalize_cfg(prof.get("s2a"))
        if not cfg.get("auto_sync_models"):
            return
        base = str(cfg.get("base") or "").strip()
        has_auth = bool(str(cfg.get("email") or "").strip()
                        and str(cfg.get("password") or "").strip())
        if not base or not has_auth:
            try:
                self.log(_T("自动同步上游模型跳过: sub2api 配置不完整（需要地址和登录凭据）"))
            except Exception:
                pass
            return
        p_base = str(prof.get("base") or "").strip()
        p_key = str(prof.get("key") or "").strip()
        if not p_base or not p_key:
            try:
                self.log(_T("自动同步上游模型跳过: 当前方案缺少模型地址或 Key"))
            except Exception:
                pass
            return
        if getattr(self, "_auto_sync_busy", False):
            try:
                self.log(_T("自动同步上游模型跳过: 上一轮同步仍在进行"))
            except Exception:
                pass
            return
        self._auto_sync_busy = True
        prof_name = str(prof.get("name") or "")
        search = str(cfg.get("acct_search") or "nvapi").strip() or "nvapi"
        auto_v1 = bool(prof.get("auto_v1", True))

        def work():
            try:
                base_norm = normalize_base(p_base, auto_v1)
                models = fetch_models(base_norm, p_key, "/models", timeout=30)
                if not models:
                    out = {"error": _T("上游模型列表为空")}
                else:
                    summary, err = s2a_sync_accounts_models(
                        cfg, models, search=search, backup_dir=CONFIG_DIR)
                    out = {"error": err} if err else {"summary": summary}
            except Exception as e:
                out = {"error": (str(e).strip() or type(e).__name__)}
            out["profile"] = prof_name
            try:
                self._q.put(("auto_sync_models", out))
            except Exception:
                pass

        try:
            threading.Thread(target=work, daemon=True, name="s2a-auto-sync").start()
        except Exception as e:
            self._auto_sync_busy = False
            try:
                self.log(_T("自动同步上游模型启动失败: %s") % e)
            except Exception:
                pass

    def _handle_auto_sync_msg(self, payload):
        """主线程处理自动同步上游模型结果：写日志 + 托盘提示。"""
        self._auto_sync_busy = False
        if not isinstance(payload, dict):
            return
        try:
            if payload.get("error"):
                err = str(payload.get("error") or "").strip() or "unknown error"
                self.log(_T("自动同步上游模型失败: %s") % err)
                self._notify_tray(_T("自动同步上游模型失败"), err)
                return
            s = payload.get("summary") or {}
            fail = len(s.get("failed") or [])
            msg = _T("自动同步上游模型完成: 上游 %d 个模型，账号 %d 个，需更新 %d 个，成功 %d 个，失败 %d 个") % (
                int(s.get("models") or 0), int(s.get("accounts") or 0),
                int(s.get("need") or 0), int(s.get("updated") or 0), fail)
            self.log(msg)
            if int(s.get("need") or 0) or fail:
                self._notify_tray(
                    _T("自动同步上游模型"),
                    _T("已更新 %d 个账号，失败 %d 个") % (int(s.get("updated") or 0), fail))
        except Exception:
            pass

    # ---------------- 模型检测历史（持久化） ----------------
    def _probe_history_path(self):
        try:
            d = CONFIG_DIR
        except Exception:
            d = ""
        return os.path.join(d, "probe_history.json")

    def _load_probe_history(self):
        """读取检测历史统计文件；损坏或不存在时返回空结构。"""
        try:
            path = self._probe_history_path()
            if not os.path.exists(path):
                return {"models": {}}
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            models = data.get("models") if isinstance(data, dict) else None
            if not isinstance(models, dict):
                return {"models": {}}
            clean = {}
            for name, st in models.items():
                if not isinstance(st, dict):
                    continue
                try:
                    clean[str(name)] = {
                        "ok": max(0, int(st.get("ok") or 0)),
                        "fail": max(0, int(st.get("fail") or 0)),
                        "last_ok": str(st.get("last_ok") or ""),
                        "last_fail": str(st.get("last_fail") or ""),
                        "min_ms": max(0, int(st.get("min_ms") or 0)),
                        "max_ms": max(0, int(st.get("max_ms") or 0)),
                    }
                except Exception:
                    continue
            return {"models": clean}
        except Exception:
            return {"models": {}}

    def _save_probe_history(self):
        """原子写入 probe_history.json，保证跨次启动可查看。"""
        try:
            d = CONFIG_DIR
            if not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
            data = {
                "models": self.probe_history.get("models", {}),
                "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            path = self._probe_history_path()
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
            return True
        except Exception as e:
            try:
                self.log(_T("保存检测历史失败: %s") % e)
            except Exception:
                pass
            return False

    def _record_probe_history(self, results):
        """把一轮检测结果累加到历史统计。

        成功/失败次数累加；记录最近成功/最近失败时间；
        最快/最慢响应只统计成功请求的耗时（失败/超时不算响应速度）。
        """
        if not isinstance(results, dict) or not results:
            return
        hist = self.probe_history.setdefault("models", {})
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        for m, info in results.items():
            if not isinstance(info, dict):
                continue
            st = hist.get(str(m))
            if not isinstance(st, dict):
                st = {"ok": 0, "fail": 0, "last_ok": "", "last_fail": "",
                      "min_ms": 0, "max_ms": 0}
                hist[str(m)] = st
            try:
                lat = int(info.get("latency_ms") or 0)
            except Exception:
                lat = 0
            if info.get("status") == "ok":
                st["ok"] = int(st.get("ok") or 0) + 1
                st["last_ok"] = now
                if lat > 0:
                    mn = int(st.get("min_ms") or 0)
                    mx = int(st.get("max_ms") or 0)
                    st["min_ms"] = lat if mn <= 0 else min(mn, lat)
                    st["max_ms"] = lat if mx <= 0 else max(mx, lat)
            else:
                st["fail"] = int(st.get("fail") or 0) + 1
                st["last_fail"] = now
        self._save_probe_history()

    def _clear_probe_history(self):
        """清空检测历史并写回空文件。"""
        self.probe_history = {"models": {}}
        self._save_probe_history()

    @staticmethod
    def _fmt_ms(v):
        try:
            v = int(v or 0)
        except Exception:
            v = 0
        if v <= 0:
            return "—"
        if v < 1000:
            return "%d ms" % v
        return "%.2f s" % (v / 1000.0)

    def on_probe_history(self):
        """打开「检测历史」弹窗：展示每个模型的累计成功/失败次数与耗时统计。"""
        old = getattr(self, "_hist_dlg", None)
        if old is not None:
            try:
                if old.winfo_exists():
                    old.lift()
                    return
            except Exception:
                pass
        win = tk.Toplevel(self)
        win.withdraw()
        win.title(_T("检测历史"))
        try:
            win.transient(self)
        except Exception:
            pass
        self._hist_dlg = win

        body = ttk.Frame(win, padding=(14, 12, 14, 12))
        body.pack(fill="both", expand=True)
        lbl_sum = ttk.Label(body, text="", justify="left")
        lbl_sum.pack(anchor="w", pady=(0, 8))

        box = ttk.Frame(body)
        box.pack(fill="both", expand=True)
        cols = ("model", "ok", "fail", "rate", "last_ok", "last_fail", "min_ms", "max_ms")
        tv = ttk.Treeview(box, columns=cols, show="headings", selectmode="browse", height=13)
        tv.heading("model", text=_T("模型"))
        tv.heading("ok", text=_T("成功"))
        tv.heading("fail", text=_T("失败"))
        tv.heading("rate", text=_T("成功率(%)"))
        tv.heading("last_ok", text=_T("最近成功"))
        tv.heading("last_fail", text=_T("最近失败"))
        tv.heading("min_ms", text=_T("最快响应"))
        tv.heading("max_ms", text=_T("最慢响应"))
        tv.column("model", width=240, stretch=True)
        tv.column("ok", width=54, stretch=False, anchor="center")
        tv.column("fail", width=54, stretch=False, anchor="center")
        tv.column("rate", width=82, stretch=False, anchor="center")
        tv.column("last_ok", width=132, stretch=False, anchor="center")
        tv.column("last_fail", width=132, stretch=False, anchor="center")
        tv.column("min_ms", width=88, stretch=False, anchor="center")
        tv.column("max_ms", width=88, stretch=False, anchor="center")
        vsb = ttk.Scrollbar(box, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=vsb.set)
        tv.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        box.rowconfigure(0, weight=1)
        box.columnconfigure(0, weight=1)
        hist_sort = {"col": "", "rev": False}
        saved_sort = getattr(self, "history_sort", None) or {}
        if saved_sort.get("col") in cols:
            hist_sort = {"col": saved_sort.get("col"), "rev": bool(saved_sort.get("rev"))}
        base_heads = {c: tv.heading(c, "text") for c in cols}
        resize_job = {"id": None}

        def _paint_heads():
            for c in cols:
                arrow = ""
                if hist_sort["col"] == c:
                    arrow = " ▼" if hist_sort["rev"] else " ▲"
                tv.heading(c, text=base_heads[c] + arrow)

        def refresh():
            tv.delete(*tv.get_children())
            models = (self.probe_history or {}).get("models") or {}
            items = [(str(k), v) for k, v in models.items() if isinstance(v, dict)]

            def _hv(kv, col):
                name, st = kv
                if col == "model":
                    return name.lower()
                if col in ("ok", "fail"):
                    return int(st.get(col) or 0)
                if col == "rate":
                    ok = int(st.get("ok") or 0)
                    fail = int(st.get("fail") or 0)
                    n = ok + fail
                    return (ok / float(n)) if n > 0 else -1.0
                if col == "last_ok":
                    return str(st.get("last_ok") or "")
                if col == "last_fail":
                    return str(st.get("last_fail") or "")
                if col in ("min_ms", "max_ms"):
                    v = int(st.get(col) or 0)
                    return v if v > 0 else -1
                return ""

            scol = hist_sort["col"]
            if scol:
                items.sort(key=lambda kv: _hv(kv, scol), reverse=hist_sort["rev"])
            else:
                # 默认：最近有活动的排前面，其次按模型名
                items.sort(key=lambda kv: kv[0].lower())
                items.sort(key=lambda kv: max(str(kv[1].get("last_ok") or ""),
                                              str(kv[1].get("last_fail") or "")),
                           reverse=True)
            total_ok = total_fail = 0
            for name, st in items:
                ok = int(st.get("ok") or 0)
                fail = int(st.get("fail") or 0)
                total_ok += ok
                total_fail += fail
                n = ok + fail
                rate = ("%.1f%%" % (ok * 100.0 / n)) if n > 0 else "—"
                tv.insert("", "end", values=(
                    name, ok, fail, rate,
                    st.get("last_ok") or "—",
                    st.get("last_fail") or "—",
                    self._fmt_ms(st.get("min_ms")),
                    self._fmt_ms(st.get("max_ms")),
                ))
            if items:
                n_all = total_ok + total_fail
                overall = ("%.1f%%" % (total_ok * 100.0 / n_all)) if n_all > 0 else "—"
                lbl_sum.configure(
                    text=_T("共 %d 个模型，累计成功 %d 次，失败 %d 次，总成功率 %s")
                         % (len(items), total_ok, total_fail, overall))
            else:
                lbl_sum.configure(text=_T("暂无检测记录"))
            _paint_heads()

        def on_head_sort(col):
            if hist_sort["col"] == col:
                hist_sort["rev"] = not hist_sort["rev"]
            else:
                hist_sort["col"] = col
                hist_sort["rev"] = False
            self.history_sort = {"col": hist_sort["col"], "rev": hist_sort["rev"]}
            try:
                self.save_config()
            except Exception:
                pass
            refresh()

        for c in cols:
            tv.heading(c, command=lambda cc=c: on_head_sort(cc))

        def close():
            if resize_job["id"] is not None:
                try:
                    self.after_cancel(resize_job["id"])
                except Exception:
                    pass
                resize_job["id"] = None
            try:
                if win.winfo_exists() and win.state() == "normal":
                    ww, hh = win.winfo_width(), win.winfo_height()
                    if ww >= 300 and hh >= 200:
                        self.history_size = [ww, hh]
                        self._save_dialog_size("history_size", ww, hh)
            except Exception:
                pass
            try:
                win.grab_release()
            except Exception:
                pass
            try:
                win.destroy()
            except Exception:
                pass
            self._hist_dlg = None

        def do_clear():
            pick = _dialog(win, _T("确认清空"),
                           _T("确定清空全部检测历史数据吗？此操作不可恢复。"),
                           [("no", _T("取消")), ("yes", _T("确定清空"))],
                           default="no", escape="no")
            try:
                win.grab_set()
                win.lift()
            except Exception:
                pass
            if pick != "yes":
                return
            self._clear_probe_history()
            refresh()
            try:
                self.log(_T("已清空检测历史"))
            except Exception:
                pass

        bar = ttk.Frame(body)
        bar.pack(fill="x", pady=(10, 0))
        ttk.Button(bar, text=_T("清空数据"), width=_btn_w(_T("清空数据"), 9),
                   command=do_clear).pack(side="left")
        ttk.Button(bar, text=_T("关闭"), width=_btn_w(_T("关闭"), 6),
                   command=close).pack(side="right")

        win.protocol("WM_DELETE_WINDOW", close)
        win.bind("<Escape>", lambda e: close())
        refresh()
        win.update_idletasks()
        req_w = max(860, win.winfo_reqwidth())
        req_h = max(520, win.winfo_reqheight())
        saved_sz = getattr(self, "history_size", None)
        if saved_sz:
            sw_max = max(400, win.winfo_screenwidth() - 40)
            sh_max = max(300, win.winfo_screenheight() - 80)
            target_w = max(680, min(int(saved_sz[0]), sw_max))
            target_h = max(380, min(int(saved_sz[1]), sh_max))
        else:
            target_w, target_h = req_w, req_h
        win.minsize(680, 380)
        self._center_dialog(win, target_w, target_h)
        win.deiconify()
        win.lift()
        try:
            win.grab_set()
            win.focus_force()
        except Exception:
            pass

        def _on_resize(e=None):
            if e is not None and e.widget is not win:
                return
            try:
                if win.state() != "normal":
                    return
                ww, hh = win.winfo_width(), win.winfo_height()
            except Exception:
                return
            if ww < 300 or hh < 200:
                return
            if resize_job["id"] is not None:
                try:
                    self.after_cancel(resize_job["id"])
                except Exception:
                    pass

            def _flush(ww=ww, hh=hh):
                resize_job["id"] = None
                try:
                    if not win.winfo_exists():
                        return
                except Exception:
                    return
                self.history_size = [ww, hh]
                self._save_dialog_size("history_size", ww, hh)

            resize_job["id"] = self.after(600, _flush)

        win.bind("<Configure>", _on_resize, add="+")

    # ---------------- 模型列表交互 ----------------
    def on_toggle_model(self, mid):
        """在模型列表里点勾选框 / 双击该行：切换该模型勾选状态。"""
        if not mid:
            return
        if mid in self.checked:
            self.checked.discard(mid)
        else:
            self.checked.add(mid)
        try:
            self.model_list.set_checked(mid, mid in self.checked)
        except Exception:
            pass
        self.update_count_label()

    def visible_models(self):
        f = (self.filter_text or "").strip().lower()
        if not f:
            return list(self.models)
        return [m for m in self.models if f in m.lower()]

    def on_filter(self):
        self.filter_text = self.v_filter.get()
        self.render_models()

    def render_models(self):
        keep_open = {m for m in self.models if m in self.checked}
        probe = self.probe_results if isinstance(self.probe_results, dict) else {}
        rows = self.visible_models()

        def _kind_of(mm):
            # 统一小写，和官方原始类型同一风格，避免 Chat / chat 分成两堆
            return (model_kind(mm) or "").lower()

        # 类型分组：有检测结果时先按状态分层（可用全在最前，不可用在/未在后），
        # 每层内按类型聚合（chat / embedding / multimodal / ...），再按模型名排序
        kinds = {m: _kind_of(m) for m in rows}

        def _sort_key(mm):
            info = probe.get(mm) or {}
            st = info.get("status")
            if probe:
                top = 0 if st == "ok" else 1
                sub = 0 if st == "ok" else 1
            else:
                top, sub = 0, 0
            return (top, (kinds.get(mm) or ""), sub, mm.lower())

        rows = sorted(rows, key=_sort_key)
        view = []
        for m in rows:
            info = probe.get(m)
            status = ""
            if info:
                status = "ok" if info.get("status") == "ok" else "bad"
            view.append({
                "model": m,
                "kind": kinds.get(m) or model_kind(m),
                "checked": m in keep_open,
                "status": status,
            })
        self.model_list.set_rows(view)
        self.update_count_label()
        # 重放器的模型下拉框跟侧边栏共用 app.models —— 侧边栏一变就同步过去，
        # 所以重放器页不需要「刷新模型」按钮。
        try:
            if self.replayer is not None:
                self.replayer._reload_models()
        except Exception:
            pass

    def update_count_label(self):
        self.lbl_count.configure(text=_T("共 %d 个 / 已选 %d 个") % (len(self.models), len(self.checked)))
        self.update_calc_label()
        # 勾选变化即落盘，保证下次打开还是同样的选择
        if getattr(self, "_cfg_ready", False):
            self.save_config()

    def check_all(self, state):
        """全选/全不选。

        全选作用于「全部模型」而不是只作用于过滤后可见的，
        避免输入过滤词后点全选只勾上一部分、让人以为漏勾了。
        """
        if state:
            self.checked = set(self.models)
        else:
            self.checked = set()
        self.render_models()

    # ---------------- 开始测试 ----------------
    def on_start(self):
        if self.running:
            return
        models = self.testable_models()
        skipped = [m for m in self.models if m in self.checked and m not in models]
        if skipped:
            self.log(_T("已跳过 %d 个非对话模型: %s") % (len(skipped), ", ".join(skipped[:8])))
        if not models:
            _alert(self, _T("提示"), _T("请先同步模型并勾选至少一个可测试的对话模型"))
            return
        try:
            base = self.base_url()
            users = max(1, self._int_of(self.v_users, 1))
            per_user = max(1, self._int_of(self.v_per_user, 1))
            # 并发最高 100：超过就钳到 100，并把输入框改回来
            if users > MAX_CONCURRENCY:
                users = MAX_CONCURRENCY
                try:
                    self.v_users.set(str(MAX_CONCURRENCY))
                except Exception:
                    pass
            timeout = max(1, int(self.v_timeout.get()))
            maxtok = int(self.v_maxtok.get())
        except Exception as e:
            _alert(self, _T("提示"), _T("参数不合法: %s") % e)
            return
        prompt = self.v_prompt.get()
        use_stream = self.v_stream.get()
        key = self.v_key.get()
        chat_path = self.v_chat_path.get()
        # 随机设置（主线程读取后传给工作线程）
        random_mode = self.v_random_prompt.get()
        add_suffix = self.v_add_suffix.get()
        # 思考强度："默认" 表示不传该参数（部分网关不支持，传了会 500）
        effort_val = self.v_effort.get()
        effort = "" if effort_val in (_T("默认"), "", None) else effort_val
        prompt_lib = self.read_prompt_lib()
        rng = random.Random()   # 每个测试用独立随机源，避免多线程共享状态

        per_model = users * per_user
        total = per_model * len(models)

        # 并发最高 100（压测跑在独立子进程里，不会卡住界面）
        max_workers = max(1, min(users, MAX_CONCURRENCY))
        if total > MAX_DISPLAY_ROWS:
            self.log(_T("注意：共 %d 个请求，表格只显示前 %d 行，其余仍完整保留并可导出 CSV")
                     % (total, MAX_DISPLAY_ROWS))

        # 运行代号：停止后残留的旧线程若再推数据，会因代号不符被丢弃
        self.run_id += 1
        run_id = self.run_id

        self.records = []
        self.summary = {}
        self._rows_capped = False
        self._rows_capped_notified = False
        self._row_seq = 0
        self._shown = 0
        self.tree_detail.delete(*self.tree_detail.get_children())
        self._shown = 0
        self.tree_sum.delete(*self.tree_sum.get_children())
        self.cancel_event.clear()
        self.running = True
        self.save_config()
        self.btn_start.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self.btn_sync.configure(state="disabled")
        self.progress.configure(maximum=total, value=0)
        self.lbl_status.configure(text=_T("测试中: 0/%d") % total)
        self.log(_T("开始测试: %d 个模型 x %d 个用户 x %d 次对话 = 共 %d 个请求, 并发 %d, 流式=%s")
                 % (len(models), users, per_user, total, users, use_stream))

        def worker():
            """启动压测子进程（自身 EXE --worker 模式）。

            网络 I/O 全在独立进程里跑，UI 进程只收结果、画界面。
            这样 50 个并发也不会把界面卡住（Python 的 GIL 会让
            同进程的几十个网络线程把 UI 线程饿死，实测能卡 30 秒）。

            用「自身 EXE --worker」而不是 multiprocessing：
            Windows 下 multiprocessing 的 spawn 在打包环境里会重开 GUI、
            管道卡死等问题；自身 EXE 走 stdin/stdout 通信最稳。
            """
            import subprocess

            stop_file = os.path.join(CONFIG_DIR, "_stop_%d.flag" % os.getpid())
            try:
                if os.path.exists(stop_file):
                    os.remove(stop_file)
            except Exception:
                pass
            self._stop_file = stop_file

            settings = {
                "base": base, "key": key, "chat_path": chat_path,
                "api_format": self.api_format(),
                "models": models, "users": users, "per_user": per_user,
                "timeout": timeout, "maxtok": maxtok, "use_stream": use_stream,
                "effort": effort, "prompt": prompt,
                "random_mode": random_mode, "add_suffix": add_suffix,
                "prompt_lib": prompt_lib,
                "max_workers": max_workers,
                "stop_file": stop_file,
                "proxy": get_proxy(),
                "ignore_ssl": IGNORE_SSL,
            }

            # 打包后用自身 EXE；源码运行时用当前解释器
            if getattr(sys, "frozen", False):
                cmd = [sys.executable, "--worker"]
            else:
                cmd = [sys.executable, os.path.abspath(__file__), "--worker"]

            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"

            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=env,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    # 二进制模式：stdin/stdout 都按原始字节收发，
                    # 由我们自己负责 UTF-8 编解码，绕开系统代码页问题
                    text=False,
                    bufsize=0,
                )
            except Exception as e:
                self._q.put(("fatal", _T("启动压测进程失败: %s") % e, None, None, run_id))
                return

            self._proc = proc
            self.log(_T("压测进程已启动 (pid=%s, 并发 %d)") % (proc.pid, max_workers))

            # 把设置写给子进程。
            # 用二进制写 + ensure_ascii=True：
            # JSON 里的中文会变成 \uXXXX 转义，子进程解码后完全还原成原中文，
            # 这样跨进程传输完全不受 Windows 系统代码页(GBK)影响。
            try:
                data = (json.dumps(settings, ensure_ascii=True) + "\n").encode("ascii", "replace")
                proc.stdin.write(data)
                proc.stdin.flush()
            except Exception as e:
                self._q.put(("fatal", _T("向压测进程发送设置失败: %s") % e, None, None, run_id))
                return

            def reader():
                """读取子进程回传的结果，塞进主进程的队列（二进制读 + UTF-8 解码）"""
                try:
                    for raw_line in iter(proc.stdout.readline, b""):
                        line = raw_line.decode("utf-8", "replace").strip()
                        if not line:
                            continue
                        try:
                            obj = json.loads(line)
                        except Exception:
                            continue
                        if "error" in obj:
                            self._q.put(("fatal", obj["error"], None, None, run_id))
                            return
                        rec = obj.get("rec")
                        done = obj.get("done")
                        total = obj.get("total")
                        if rec is None:
                            # 结束标记
                            self._q.put(("done", None, done, total, run_id))
                        else:
                            self._q.put(("rec", rec, done, total, run_id))
                except Exception:
                    pass

            def watcher():
                """等子进程结束"""
                try:
                    proc.wait()
                except Exception:
                    pass
                try:
                    err = proc.stderr.read()
                    if err:
                        err = err.decode("utf-8", "replace")
                    if err and err.strip():
                        self._q.put(("log", _T("压测进程: %s") % err.strip()[:300],
                                     None, None, run_id))
                except Exception:
                    pass
                # 子进程没发结束标记时补一个
                if not self.cancel_event.is_set():
                    self._q.put(("done", None, None, None, run_id))

            threading.Thread(target=reader, daemon=True).start()
            threading.Thread(target=watcher, daemon=True).start()

        # 启动压测进程
        threading.Thread(target=worker, daemon=True).start()

    def on_stop(self):
        """停止：立刻终止压测进程，界面马上恢复可用"""
        self.cancel_event.set()
        # 通知子进程停止（它会检查这个标记文件）
        try:
            if self._stop_file:
                with open(self._stop_file, "w") as f:
                    f.write("1")
        except Exception:
            pass
        # 掐断主进程里在途的 HTTP 连接（同步模型时用）
        try:
            ACTIVE_REQUESTS.close_all()
        except Exception:
            pass
        # 强制结束压测进程
        try:
            proc = self._proc
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1)
                except Exception:
                    pass
                if proc.poll() is None:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        except Exception:
            pass
        # 立刻恢复界面，不等剩余请求超时（否则界面会一直显示"正在停止"）
        self.running = False
        self.btn_start.configure(state="normal")
        self.btn_stop.configure(state="disabled")
        self.btn_sync.configure(state="normal")
        self.lbl_status.configure(text=_T("已停止 (%d 条记录)") % len(self.records))
        self.log(_T("已停止 (%d 条记录)") % len(self.records))

    # ---------------- 结果渲染 ----------------
    def _detail_values(self, rec):
        """明细行数据（时间单位：秒）

        只放关键指标。提示词和响应内容在双击弹窗里看，
        主线程不做任何长字符串处理，插入最快。
        """
        err = rec.get("error") or ""
        if len(err) > 120:
            err = err[:120] + "..."
        return (rec.get("idx"), rec["model"],
                fmt_sec(rec.get("ttft_ms")),
                fmt_sec(rec.get("total_ms")),
                rec.get("tokens", 0), ("%.2f" % rec.get("tps", 0.0)),
                rec.get("status") or "", err)

    def _summary_values(self, s):
        """汇总行数据（时间单位：秒）"""
        return (s["model"], s["count"], s["ok"], s["fail"], "%.1f" % s["success_rate"],
                fmt_sec(s["avg_total"]), fmt_sec(s["p50_total"]), fmt_sec(s["p95_total"]),
                fmt_sec(s["min_total"]), fmt_sec(s["max_total"]), fmt_sec(s["avg_ttft"]),
                "%.2f" % s["avg_tps"], "%.1f" % s["total_time_s"])

    def add_detail_row(self, rec):
        tag = "fail" if not rec.get("ok") else ""
        self.tree_detail.insert("", "end", values=self._detail_values(rec),
                                tags=(tag,) if tag else ())

    def render_summary(self):
        self.tree_sum.delete(*self.tree_sum.get_children())
        for m, s in self.summary.items():
            self.tree_sum.insert("", "end", values=self._summary_values(s))

    # ---------------- 排序 ----------------
    def on_detail_dbl(self, event):
        """双击明细行：查看该次请求完整信息。

        弹窗分三个标签页，可用左右按钮切换：
          概览       —— 本次提示词 + 模型响应内容 + 各项指标
          原始 Payload —— 实际发出去的请求体（JSON 原文）
          原始响应    —— 服务端返回的原始文本（不加工）
        """
        row = self.tree_detail.identify_row(event.y)
        if not row:
            return
        try:
            idx = int(self.tree_detail.set(row, "idx"))
        except Exception:
            return
        rec = next((r for r in self.records if r.get("idx") == idx), None)
        if not rec:
            return
        self.show_detail_window(rec)

    def show_detail_window(self, rec):
        """打开请求详情弹窗（标签页可左右切换）。"""
        idx = rec.get("idx")
        info = (_T("模型: %s\n序号: %s\n首字延迟: %s 秒\n总耗时: %s 秒\n输出tokens: %s\n"
                   "速度: %.2f tok/s\n思考强度: %s\n状态: %s")
                % (rec["model"], rec.get("idx"),
                   fmt_sec(rec.get("ttft_ms"), "N/A"),
                   fmt_sec(rec.get("total_ms"), "0"),
                   rec.get("tokens", 0), rec.get("tps", 0.0),
                   rec.get("effort_used", _T("默认")), rec.get("status") or _T("无")))
        prompt_text = rec.get("prompt_used", "")
        response_text = rec.get("response", "") or ""
        error_text = rec.get("error", "") or ""
        raw_request = rec.get("raw_request", "") or ""
        raw_response = rec.get("raw_response", "") or ""

        win = tk.Toplevel(self)
        win.withdraw()
        win.title(_T("请求详情 #%s - %s") % (idx, rec["model"]))
        win.minsize(560, 400)
        try:
            win.transient(self)
        except Exception:
            pass

        # --- 标签页容器 ---
        nb = ttk.Notebook(win)
        nb.pack(fill="both", expand=True, padx=10, pady=(10, 4))

        def mk_text(parent, font, wrap="none", height=10):
            """带纵横滚动条的只读文本框。"""
            box = ttk.Frame(parent)
            t = tk.Text(box, font=font, wrap=wrap, height=height)
            v = ttk.Scrollbar(box, orient="vertical", command=t.yview)
            h = ttk.Scrollbar(box, orient="horizontal", command=t.xview)
            t.configure(yscrollcommand=v.set, xscrollcommand=h.set)
            t.grid(row=0, column=0, sticky="nsew")
            v.grid(row=0, column=1, sticky="ns")
            h.grid(row=1, column=0, sticky="ew")
            box.rowconfigure(0, weight=1)
            box.columnconfigure(0, weight=1)
            return box, t

        # ===== 标签 1：概览 =====
        tab1 = ttk.Frame(nb)
        nb.add(tab1, text=_T("概览"))

        tinfo = tk.Text(tab1, height=6, wrap="word", font=("Consolas", 10),
                        relief="flat", background="#f5f5f5")
        tinfo.pack(fill="x", padx=4, pady=(4, 2))
        tinfo.insert("1.0", info)
        tinfo.configure(state="disabled")

        mid = ttk.LabelFrame(tab1, text=_T("本次提示词"))
        mid.pack(fill="x", padx=4, pady=2)
        tprompt = tk.Text(mid, height=3, wrap="word", font=("Microsoft YaHei UI", 10))
        tprompt.pack(fill="x", padx=4, pady=4)
        tprompt.insert("1.0", prompt_text or _T("(无)"))
        tprompt.configure(state="disabled")

        if response_text.strip():
            box_title = _T("模型响应内容")
            if rec.get("reasoning_only"):
                box_title += _T("（推理模型：本次只输出了思考链，max_tokens 可能偏小）")
        elif error_text.strip():
            box_title = _T("错误信息")
        else:
            box_title = _T("模型响应内容（空）")
        resp_frame = ttk.LabelFrame(tab1, text=box_title)
        resp_frame.pack(fill="both", expand=True, padx=4, pady=2)
        tresp = tk.Text(resp_frame, wrap="word", font=("Microsoft YaHei UI", 10))
        tresp.pack(side="left", fill="both", expand=True, padx=(4, 0), pady=4)
        vsb = ttk.Scrollbar(resp_frame, orient="vertical", command=tresp.yview)
        tresp.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y", padx=(0, 4), pady=4)
        if response_text.strip():
            tresp.insert("1.0", response_text)
        elif error_text.strip():
            tresp.insert("1.0", error_text)
            tresp.configure(foreground="#c0392b")
        else:
            tresp.insert("1.0", _T("(本次请求没有返回内容)"))
        tresp.configure(state="disabled")

        # ===== 标签 2：原始 Payload =====
        tab2 = ttk.Frame(nb)
        nb.add(tab2, text=_T("原始请求"))
        # wrap="word"：长 JSON 行自动折行，不用拖横向滚动条
        pbox, tpay = mk_text(tab2, ("Consolas", 10), wrap="word")
        pbox.pack(fill="both", expand=True, padx=4, pady=4)
        if raw_request:
            tpay.insert("1.0", raw_request)
        else:
            tpay.insert("1.0", _T("(本次记录没有保存原始请求体)"))
        tpay.configure(state="disabled")

        # ===== 标签 3：原始响应 =====
        tab3 = ttk.Frame(nb)
        nb.add(tab3, text=_T("原始响应"))
        rbox, traw = mk_text(tab3, ("Consolas", 10), wrap="word")
        rbox.pack(fill="both", expand=True, padx=4, pady=4)
        if raw_response:
            traw.insert("1.0", raw_response)
        elif error_text.strip():
            traw.insert("1.0", error_text)
        elif response_text.strip():
            traw.insert("1.0", response_text)
        else:
            traw.insert("1.0", _T("(本次请求没有返回内容)"))
        traw.configure(state="disabled")

        # --- 底部：左侧翻页，右侧复制/关闭 ---
        btns = ttk.Frame(win)
        btns.pack(fill="x", padx=10, pady=(4, 10))
        # 顶部分隔线，视觉上把内容区和操作区分开
        ttk.Separator(win, orient="horizontal").pack(fill="x", padx=10,
                                                      before=btns)

        def switch(delta):
            """切换标签页（左右）。"""
            cur = nb.index(nb.select())
            nxt = (cur + delta) % len(nb.tabs())
            nb.select(nb.tabs()[nxt])

        # --- 左：翻页 ---
        left_grp = ttk.Frame(btns)
        left_grp.pack(side="left")
        ttk.Button(left_grp, text=_T("◀ 上一页"), width=10,
                   command=lambda: switch(-1)).pack(side="left")
        ttk.Button(left_grp, text=_T("下一页 ▶"), width=10,
                   command=lambda: switch(1)).pack(side="left", padx=(6, 0))
        page_lbl = ttk.Label(left_grp, text="")
        page_lbl.pack(side="left", padx=(10, 0))

        def update_page():
            try:
                page_lbl.configure(
                    text=_T("第 %d / %d 页") % (nb.index(nb.select()) + 1,
                                                len(nb.tabs())))
            except Exception:
                pass
        update_page()
        nb.bind("<<NotebookTabChanged>>", lambda e: update_page())
        # 键盘左右方向键切换
        win.bind("<Left>", lambda e: switch(-1))
        win.bind("<Right>", lambda e: switch(1))

        # --- 右：复制 + 关闭 ---
        right_grp = ttk.Frame(btns)
        right_grp.pack(side="right")
        ttk.Button(right_grp, text=_T("关闭"), width=8,
                   command=win.destroy).pack(side="right")
        # 复制用下拉菜单：4 种复制目标挤成一排太乱
        mcopy = tk.Menubutton(right_grp, text=_T("复制 ▾"), width=8,
                               relief="raised")
        mcopy.pack(side="right", padx=(0, 6))
        mcopy.menu = tk.Menu(mcopy, tearoff=0)
        mcopy.menu.add_command(
            label=_T("原始请求"), command=lambda: self.copy_to_clipboard(raw_request))
        mcopy.menu.add_command(
            label=_T("原始响应"), command=lambda: self.copy_to_clipboard(
                raw_response or error_text or response_text))
        mcopy.menu.add_separator()
        mcopy.menu.add_command(
            label=_T("模型响应"), command=lambda: self.copy_to_clipboard(
                response_text or error_text))
        mcopy.menu.add_command(
            label=_T("提示词"), command=lambda: self.copy_to_clipboard(prompt_text))
        mcopy.menu.add_command(
            label=_T("全部"), command=lambda: self.copy_to_clipboard(
                info + _T("\n\n[提示词]\n") + prompt_text + _T("\n\n[响应]\n") +
                (response_text or error_text) + _T("\n\n[原始请求]\n") +
                raw_request + _T("\n\n[原始响应]\n") +
                (raw_response or error_text)))
        # 把菜单挂上（Menubutton 需要手动关联）
        mcopy.config(menu=mcopy.menu)

        # 定位容量：放在所有控件创建完之后，
        # 否则 reqheight 计的是空弹窗的大小，底部按钮行会被压成薄条。
        self._center_dialog(win, 820, 640)
        win.deiconify()
        win.lift()

    def copy_to_clipboard(self, text):
        """复制文本到剪贴板"""
        if not text:
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.update()
            self.log(_T("已复制 %d 个字符到剪贴板") % len(text))
        except Exception as e:
            self.log(_T("复制失败: %s") % e)

    # 需要按数值排序的字段
    NUMERIC_FIELDS = {
        "total_ms", "ttft_ms", "tps", "tokens", "idx", "status",
        "count", "ok", "fail", "success_rate",
        "avg_total", "p50_total", "p95_total", "min_total", "max_total",
        "avg_ttft", "avg_tps", "total_time_s",
    }

    def _sort_value(self, rec, col):
        v = rec.get(col)
        if v is None:
            v = ""
        if col in ("total_ms", "ttft_ms", "tps"):
            return float(v or 0)
        if col in ("tokens", "idx", "count", "ok", "fail"):
            try:
                return int(v or 0)
            except Exception:
                return 0
        if col in ("status",):
            try:
                return int(v)
            except Exception:
                return 0
        if col in ("success_rate", "avg_total", "p50_total", "p95_total", "min_total",
                   "max_total", "avg_ttft", "avg_tps", "total_time_s"):
            try:
                return float(v or 0)
            except Exception:
                return 0.0
        if isinstance(v, str):
            return v.lower()
        return v

    def on_sort(self, tree, col):
        cur = self.sort_state.get(id(tree))
        if cur and cur[0] == col:
            rev = not cur[1]
        else:
            rev = False
        self.sort_state[id(tree)] = (col, rev)
        # 同步到下拉框（中文显示名）
        key = col
        if col in ("ttft_ms", "total_ms"):
            key = "ttft" if col == "ttft_ms" else "total"
        display = self._sort_display.get(key, key)
        self.v_sortcol.set(display)
        self.v_sortdir.set("desc" if rev else "asc")
        self.apply_sort(tree, col, rev)

    def apply_sort(self, tree, col=None, rev=None):
        if col is None:
            col = self.v_sortcol.get()
            # 显示名 -> 内部字段名
            for d, v in self.SORT_OPTIONS:
                if d == col:
                    col = v
                    break
        if rev is None:
            rev = self.v_sortdir.get() == "desc"
        if tree is self.tree_detail:
            recs = self.records
        else:
            recs = [self.summary[k] for k in self.summary]
        alias = {"total": "total_ms", "ttft": "ttft_ms", "idx": "idx", "model": "model",
                 "tps": "tps", "tokens": "tokens", "status": "status", "error": "error",
                 "prompt": "prompt_used", "response": "response",
                 "count": "count", "ok": "ok", "fail": "fail", "rate": "success_rate",
                 "avg": "avg_total", "p50": "p50_total", "p95": "p95_total",
                 "min": "min_total", "max": "max_total", "ttft_avg": "avg_ttft",
                 "wall": "total_time_s"}
        key = alias.get(col, col)
        recs.sort(key=lambda r: self._sort_value(r, key), reverse=rev)
        if tree is self.tree_detail:
            self.tree_detail.delete(*self.tree_detail.get_children())
            self._shown = 0
            for r in recs:
                tag = "fail" if not r.get("ok") else ""
                self.tree_detail.insert("", "end", values=self._detail_values(r),
                                        tags=(tag,) if tag else ())
                self._shown += 1
        else:
            self.tree_sum.delete(*self.tree_sum.get_children())
            for s in recs:
                self.tree_sum.insert("", "end", values=self._summary_values(s))
        self.log(_T("排序: %s %s") % (col, _T("降序") if rev else _T("升序")))

    # ---------------- 窗口状态持久化 ----------------
    def get_window_state(self):
        """获取窗口尺寸/位置和左右分栏比例"""
        try:
            geo = self.geometry()      # 形如 "1360x820+100+50"
            # geometry 格式不固定：可能有 "-x" 表示在屏幕左侧，负偏移也要处理
            parts = geo.replace("-", "+-").split("+")
            wh = parts[0].split("x")
            state = {"w": int(wh[0]), "h": int(wh[1])}
            if len(parts) >= 3:
                state["x"] = int(parts[1])
                state["y"] = int(parts[2])
            # 记录最大化/最小化状态：否则下次启动只恢复成「普通窗口」，
            # 最大化过的窗口再打开就不是最大化的了（用户感知=大小没记住）。
            try:
                st = self.state()          # 形如 ("normal",) / ("zoomed",) / ("iconic",)
                if "zoomed" in st:
                    state["maximized"] = True
                elif "iconic" in st:
                    state["minimized"] = True
            except Exception:
                pass
            # 左右分栏比例（sash 位置）
            try:
                sash = self.main_pane.sashpos(0)
                state["sash"] = int(sash)
            except Exception:
                pass
            # 重放器「请求 Payload / 原始响应」分栏：存比例而不是绝对像素，
            # 这样窗口尺寸变了也不会把分栏恢复到奇怪的位置。
            try:
                rp = getattr(self, "replayer", None)
                if rp is not None and getattr(rp, "replay_split", None) is not None:
                    state["replay_ratio"] = round(float(rp._current_ratio()), 4)
            except Exception:
                pass
            return state
        except Exception:
            return {}

    def restore_window_state(self):
        """从配置恢复窗口尺寸/位置和分栏比例"""
        st = self.cfg.get("window") or {}
        if not isinstance(st, dict) or not st:
            return
        try:
            w = int(st.get("w") or 0)
            h = int(st.get("h") or 0)
            if w >= 900 and h >= 600:
                if "x" in st and "y" in st:
                    self.geometry("%dx%d+%d+%d" % (w, h, int(st["x"]), int(st["y"])))
                else:
                    self.geometry("%dx%d" % (w, h))
            if "sash" in st:
                self._restore_sash(int(st["sash"]))
            # 最大化 / 最小化状态：延后到窗口真正显示后再设置，
            # 否则在 build_ui 阶段就 zoomed 会被后续布局冲掉。
            if st.get("maximized"):
                self.after(150, self._restore_maximize)
            elif st.get("minimized"):
                self.after(150, self._restore_minimize)
            # 重放器分栏比例：面板在 Notebook 里，初始不可见时 sashpos 取不到，
            # 所以延后到窗口显示后再试。
            if "replay_ratio" in st:
                try:
                    self._replay_ratio_pending = float(st["replay_ratio"])
                except Exception:
                    pass
                self.after(300, self._restore_replay_sash)
        except Exception:
            pass

    def _restore_maximize(self):
        """恢复上次退出时的最大化状态。"""
        try:
            if self.winfo_exists():
                self.state("zoomed")
        except Exception:
            pass

    def _restore_minimize(self):
        """恢复上次退出时的最小化状态（图标化到任务栏）。"""
        try:
            if self.winfo_exists():
                self.iconify()
        except Exception:
            pass

    def _restore_replay_sash(self):
        """恢复重放器「Payload / 原始响应」分栏的宽度比例。"""
        ratio = getattr(self, "_replay_ratio_pending", None)
        if ratio is None:
            return
        try:
            rp = getattr(self, "replayer", None)
            if rp is None or getattr(rp, "replay_split", None) is None:
                return
            split = rp.replay_split
            width = split.winfo_width()
            # 面板还没真正显示出来时宽度为 0，延后再试
            if width < 100:
                self.after(200, self._restore_replay_sash)
                return
            new_pos = int(max(80, min(width - 80, width * ratio)))
            split.sashpos(0, new_pos)
            rp._sash_ratio = ratio
            self._replay_ratio_pending = None
        except Exception:
            pass

    def _restore_sash(self, pos):
        """恢复左右分栏位置（布局需要时间，分几次尝试）"""
        def attempt(n):
            try:
                if not self.winfo_exists():
                    return
                if not self.main_pane.winfo_exists():
                    return
                cur = self.main_pane.sashpos(0)
                # 已经接近目标就不再重复设置
                if abs(cur - pos) <= 4 or n <= 0:
                    return
                self.main_pane.sashpos(0, pos)
            except Exception:
                pass
            if n > 0:
                self.after(250, attempt, n - 1)

        try:
            self.after(300, attempt, 6)
        except Exception:
            pass

    def _save_dialog_size(self, key, w, h):
        """轻量写入某个弹窗的宽高到 config.json（只改这一个 key，不动其它配置）。"""
        try:
            w, h = int(w), int(h)
            if w < 200 or h < 150:
                return
            cfg = {}
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
            except Exception:
                cfg = {}
            cfg[key] = [w, h]
            tmp = CONFIG_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
            os.replace(tmp, CONFIG_FILE)
        except Exception:
            pass

    def save_window_state(self):
        """保存窗口状态（供下次启动恢复）"""
        try:
            data = self.get_window_state()
            if not data:
                return
            cfg = {}
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
            except Exception:
                cfg = {}
            cfg["window"] = data
            tmp = CONFIG_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
            os.replace(tmp, CONFIG_FILE)
        except Exception:
            pass

    def _track_window_state(self):
        """窗口尺寸/位置/最大化状态一变就记住（防抖 1.5s）。

        退出时固然会保存一次，但如果程序崩溃或被任务管理器强杀，
        那次保存就不会发生。所以这里监听 <Configure>（每次移动/缩放/
        最大化/还原都会触发）和 <FocusIn>（点任务栏图标最小化/还原时
        不触发 Configure），把最新状态即时写进配置。
        写的是同一个 config.json，用 os.replace 原子替换，不会写坏。
        """
        self._win_track_last = ""
        self._win_track_job = None

        def grab():
            try:
                return (self.geometry(), str(self.state()))
            except Exception:
                return ("", "")

        def on_event(_e=None):
            cur = grab()
            if cur == self._win_track_last:
                return
            self._win_track_last = cur
            if self._win_track_job is not None:
                try:
                    self.after_cancel(self._win_track_job)
                except Exception:
                    pass
            # 防抖：停止变化 0.6s 后再落盘。
            # 取 0.6s 是权衡：拖动窗口时 <Configure> 每帧都触发，太短会疯狂写文件；
            # 但也不能太长——最大化/还原是瞬间操作，如果用户点完最大化马上关窗口，
            # 防抖还没落盘就会丢状态（曾经因此没记住最大化）。
            self._win_track_job = self.after(600, self._win_track_write)

        def write():
            self._win_track_job = None
            try:
                self.save_window_state()
            except Exception:
                pass

        self.bind("<Configure>", on_event, add="+")
        self.bind("<FocusIn>", on_event, add="+")
        self._win_track_write = write
        self._win_track_event = on_event

    # ---------------- 提示词库 ----------------
    def read_prompt_lib(self):
        """从文本框读取提示词库（每行一条，去掉空行）"""
        try:
            raw = self.txt_prompts.get("1.0", "end")
        except Exception:
            return list(self.v_prompt_lib)
        lines = [ln.strip() for ln in raw.splitlines()]
        return [ln for ln in lines if ln]

    def update_lib_count(self):
        try:
            n = len(self.read_prompt_lib())
            self.lbl_lib_count.configure(text=_T("(%d 条)") % n)
        except Exception:
            pass

    def on_edit_prompts(self):
        """打开提示词库编辑弹窗。

        弹窗里是一个独立副本：
        - 「恢复默认」只改副本
        - 随便编辑也只改副本
        - 只有「保存并关闭」才写回外面的提示词库

        弹窗是模态的（grab_set），开着的时候外面点不动，
        免得外面被改到一半又不知道到底存没存。

        不需要「取消」和「清空」：右上角 X 就是放弃，
        清空的话手动把内容删光就行。
        """
        win = tk.Toplevel(self)
        win.withdraw()  # 先隐藏，等控件和尺寸都排好再显示，避免打开瞬间黑屏闪烁
        win.title(_T("编辑提示词库"))
        try:
            win.transient(self)
        except Exception:
            pass
        top = ttk.Frame(win)
        top.pack(fill="x", padx=8, pady=(8, 4))
        ttk.Label(top, text=_T("每行一条提示词；开启「随机模式」后每次请求随机抽一条。"
                               "勾选「随机后缀」还会再追加一句随机要求。")).pack(side="left")

        # 弹窗内的副本
        txt = tk.Text(win, wrap="word", font=("Microsoft YaHei UI", 10))
        txt.pack(fill="both", expand=True, padx=8, pady=(4, 4))
        txt.insert("1.0", "\n".join(self.read_prompt_lib()))

        def read_local():
            raw = txt.get("1.0", "end")
            lines = [ln.strip() for ln in raw.splitlines()]
            return [ln for ln in lines if ln]

        def reset_local():
            """恢复默认：只改副本，不碰外面。"""
            txt.delete("1.0", "end")
            txt.insert("1.0", "\n".join(DEFAULT_PROMPTS))

        def save_local():
            """保存并关闭：唯一会刷新外面的操作。"""
            lib = read_local()
            self.v_prompt_lib = list(lib)
            self.txt_prompts.delete("1.0", "end")
            self.txt_prompts.insert("1.0", "\n".join(lib))
            self.update_lib_count()
            self.save_config()
            win.destroy()

        btns = ttk.Frame(win)
        btns.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Button(btns, text=_T("恢复默认"), command=reset_local).pack(side="left", padx=2)
        ttk.Button(btns, text=_T("保存并关闭"), command=save_local).pack(side="right", padx=2)

        # 定位容量：必须放在所有控件创建完之后，
        # 否则 reqheight 计的是空弹窗的大小，定下来的尺寸会被内容撑破。
        self._center_dialog(win, 760, 520)
        win.deiconify()
        win.lift()
        # 模态：外面不能同时改，避免「到底存没存」说不清
        try:
            win.grab_set()
            win.focus_force()
        except Exception:
            pass
        txt.focus_set()

    # ---------------- 导出 ----------------
    def on_save_config(self):
        self.save_config()
        self.log(_T("配置已保存到 %s") % CONFIG_FILE)
        _alert(self, _T("已保存"), _T("配置已保存:\n%s") % CONFIG_FILE)

    def export_csv(self, kind):
        if kind == "detail":
            if not self.records:
                _alert(self, _T("提示"), _T("还没有明细数据"))
                return
            cols = ["idx", "model", "ttft_sec", "total_sec", "tokens", "tps", "status",
                    "prompt", "response", "error"]
            names = [_T("序号"), _T("模型"), _T("首字延迟(秒)"), _T("总耗时(秒)"), _T("输出tokens"), _T("速度(tok/s)"),
                     _T("状态"), _T("本次提示词"), _T("响应内容"), _T("错误")]
            data = []
            for r in self.records:
                data.append([r.get("idx"), r["model"],
                             round((r.get("ttft_ms") or 0) / 1000.0, 1),
                             round((r.get("total_ms") or 0) / 1000.0, 1),
                             r.get("tokens"), round(r.get("tps", 0.0), 3), r.get("status"),
                             r.get("prompt_used", ""), r.get("response", ""),
                             r.get("error", "")])
        else:
            if not self.summary:
                _alert(self, _T("提示"), _T("还没有汇总数据"))
                return
            cols = ["model", "count", "ok", "fail", "success_rate", "avg_total", "p50_total",
                    "p95_total", "min_total", "max_total", "avg_ttft", "avg_tps", "total_time_s"]
            names = [_T("模型"), _T("请求数"), _T("成功"), _T("失败"), _T("成功率(%)"), _T("平均耗时(秒)"), _T("P50(秒)"), _T("P95(秒)"),
                     _T("最快(秒)"), _T("最慢(秒)"), _T("平均首字(秒)"), _T("平均速度(tok/s)"), _T("累计耗时(秒)")]
            data = []
            for s in self.summary.values():
                row = []
                for c in cols:
                    v = s[c]
                    if c in ("avg_total", "p50_total", "p95_total", "min_total", "max_total", "avg_ttft"):
                        v = round(v / 1000.0, 1)
                    elif c == "total_time_s":
                        v = round(v, 1)
                    elif c == "success_rate":
                        v = round(v, 1)
                    row.append(v)
                data.append(row)
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            initialfile="nvidia_bench_%s_%s.csv" % (kind, time.strftime("%Y%m%d_%H%M%S")),
            filetypes=[(_T("CSV 文件"), "*.csv")])
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(names)
                w.writerows(data)
            self.log(_T("已导出: %s (%d 行)") % (path, len(data)))
            _alert(self, _T("导出成功"), _T("已导出 %d 行到:\n%s") % (len(data), path))
        except Exception as e:
            _alert(self, _T("导出失败"), str(e))

    # ---------------- 队列 ----------------
    def _schedule_drain(self, delay):
        """安排下一次队列泵；同一时刻只保留一个定时器，避免重复调度。"""
        try:
            job = getattr(self, "_drain_job", None)
            if job is not None:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
                self._drain_job = None
            if self.winfo_exists():
                self._drain_job = self.after(delay, self._drain_queue)
        except Exception:
            self._drain_job = None

    def _drain_queue(self):
        """队列泵。

        高并发下（100+ 并发、几千上万条记录）逐条 insert 到 Treeview
        会让 UI 彻底卡死，所以这里做两件事：
        1) 一次 pump 批量收集记录，最后一次性插入 Treeview
        2) 进度条/状态栏节流，最多每 200ms 更新一次
        """
        self._drain_job = None
        if not self.winfo_exists():
            return
        if getattr(self, "_drain_busy", False):
            # 上一次泵还卡在模态对话框的嵌套事件循环里：
            # 只补排下一次，不重入处理队列（避免重复插入记录）
            self._schedule_drain(100)
            return
        self._drain_busy = True
        # 先排一个兜底定时器：即使下面某条消息触发模态框、
        # 把本次调用卡在 wait_window 里，下一次泵也依然存在
        self._schedule_drain(100)
        try:
            last_ui = 0.0
            now = time.time()
            # 一次 pump 最多处理这么多条。真实时要的是「实时」，
            # 所以这个值不大：处理完立刻重绘，下一个 pump 接着来。
            budget = 60
            used = 0
            inserted = 0
            while used < budget:
                try:
                    msg = self._q.get_nowait()
                except queue.Empty:
                    break
                used += 1
                # 每处理一条就检查一下是否需要让出 GIL
                if used % 5 == 0:
                    try:
                        time.sleep(0)
                    except Exception:
                        pass
                try:
                    if msg[0] == "rec":
                        # 单条记录：立刻插进表格并显示，实时反馈
                        rec = msg[1]
                        if rec is not None:
                            self._row_seq = getattr(self, "_row_seq", 0) + 1
                            rec["idx"] = self._row_seq
                            self.records.append(rec)
                            self._insert_row(rec)
                            inserted += 1
                        # 进度条节流更新
                        if now - last_ui >= 0.1:
                            self._update_progress(msg[2], msg[3])
                            last_ui = now
                    elif msg[0] == "batch":
                        # 兼容旧格式
                        for rec in (msg[1] or []):
                            if rec is None:
                                continue
                            self._row_seq = getattr(self, "_row_seq", 0) + 1
                            rec["idx"] = self._row_seq
                            self.records.append(rec)
                            self._insert_row(rec)
                            inserted += 1
                        if now - last_ui >= 0.1:
                            self._update_progress(msg[2], msg[3])
                            last_ui = now
                    else:
                        # 其它消息（models/done）立即处理
                        self._handle_msg(msg)
                except Exception as e:
                    # 单条消息处理失败不能拖垮整个队列泵
                    try:
                        self.log(_T("处理消息出错: %s") % e)
                        self.btn_sync.configure(state="normal")
                        self.btn_start.configure(state="normal")
                        self.btn_stop.configure(state="disabled")
                        self.running = False
                    except Exception:
                        pass
            if inserted:
                # 只刷新，不自动滚动。
                # 自动滚动每次都会触发滚动+重绘，高并发下很吃 CPU，
                # 而且会把用户正在看的位置强行拽走。
                try:
                    self.update_idletasks()
                except Exception:
                    pass
                # 主动让出 GIL 给网络线程，避免请求线程被饿死
                try:
                    time.sleep(0)
                except Exception:
                    pass
            # 补一次进度更新（确保最终值准确）
            if used:
                self._update_progress(None, None)
        finally:
            self._drain_busy = False
            # 无论是否出错都必须重新调度，否则队列泵会死掉
            try:
                # 有数据就快速轮询（16ms），保证结果实时出现；
                # 空闲时放慢到 100ms，别白占 CPU。
                qsz = self._q.qsize()
                self._schedule_drain(16 if qsz else 100)
            except Exception:
                self._schedule_drain(100)

    def _insert_row(self, rec):
        """插入一行到明细表格（实时刷新用）。

        性能要点：
        - Treeview 的 insert 很快，慢的是重绘。这里插完由调用方统一
          update_idletasks() 触发一次重绘，不做逐行重绘。
        - 用计数器代替 get_children()：后者是 O(n) 全量遍历，
          每插一行就扫一遍几千行 = O(n²)，这正是卡顿的主因。
        - 超过显示上限时删掉最早的一行，表格永远保持固定规模。
        """
        tree = self.tree_detail
        try:
            self._shown = getattr(self, "_shown", 0)
            if self._shown >= MAX_DISPLAY_ROWS:
                try:
                    first = tree.get_children("")[0]
                    tree.delete(first)
                except Exception:
                    pass
                self._shown = MAX_DISPLAY_ROWS - 1
                self._rows_capped = True
            tag = "fail" if not rec.get("ok") else ""
            tree.insert("", "end", values=self._detail_values(rec),
                        tags=(tag,) if tag else ())
            self._shown += 1
        except Exception as e:
            try:
                self.log(_T("插入行失败: %s") % e)
            except Exception:
                pass

    def _update_progress(self, done, total):
        """更新进度条和状态栏（done 为 None 时只更新当前值）"""
        try:
            if done is not None and total:
                self.progress.configure(value=done)
                self.lbl_status.configure(text=_T("测试中: %d/%d") % (done, total))
            else:
                self.progress.configure(value=self.progress["value"])
        except Exception:
            pass

    def _handle_msg(self, msg):
        # 统一格式：(kind, payload, extra, total, run_id)
        kind = msg[0]
        # 托盘 / 单实例消息（托盘线程或唤醒线程投递，回到主线程再操作界面）
        if kind == "tray_show":
            self.show_from_tray()
            return
        if kind == "tray_quit":
            self.quit_from_tray()
            return
        # sub2api 白名单联动结果（后台线程），不走 run_id 过滤
        if kind == "whitelist":
            self._handle_whitelist_msg(msg[1] if len(msg) > 1 else None)
            return
        # 定时检测后自动同步上游模型结果（后台线程），不走 run_id 过滤
        if kind == "auto_sync_models":
            self._handle_auto_sync_msg(msg[1] if len(msg) > 1 else None)
            return
        # 模型检测消息（后台线程 put 进来的进度/结果），不走 run_id 过滤
        if kind in ("probe_progress", "probe_done", "probe_error"):
            self._handle_probe_msg(kind, msg[1] if len(msg) > 1 else None)
            return
        # 重放器消息格式不同（自己带 run_id），先转给重放器处理
        if kind and kind.startswith("replay_"):
            try:
                if self.replayer is not None:
                    self.replayer.handle_msg(kind, *msg[1:])
            except Exception:
                pass
            return
        payload = msg[1] if len(msg) > 1 else None
        extra = msg[2] if len(msg) > 2 else None
        total = msg[3] if len(msg) > 3 else None
        msg_run_id = msg[4] if len(msg) > 4 else None
        # 丢弃过期运行的数据（停止后残留的旧线程）
        if msg_run_id is not None and msg_run_id != self.run_id:
            return
        if kind == "log":
            try:
                self.txt_log.insert("end", "[%s] %s\n" % (time.strftime("%H:%M:%S"), payload))
                # 日志超过 500 行就把最旧的删掉，否则 Text 控件越来越重
                if int(self.txt_log.index("end-1c").split(".")[0]) > 500:
                    self.txt_log.delete("1.0", "101.0")
                self.txt_log.see("end")
            except Exception:
                pass
            return
        if kind == "models":
            want_probe = bool(getattr(self, "_auto_probe_after_sync", False))
            self._auto_probe_after_sync = False
            if payload is None:
                self.lbl_status.configure(text=_T("同步失败"))
                self.btn_sync.configure(state="normal")
                # 错误文案已经分类过了（服务端说错 vs 压根没连上），
                # 这里原样显示，不再包一层没信息量的提示
                if want_probe:
                    # 自动检测在后台跑：失败只记日志 + 托盘气泡，不弹模态框
                    try:
                        self.log(_T("自动检测跳过: 同步模型失败"))
                    except Exception:
                        pass
                    self._notify_tray(_T("同步失败"), str(extra))
                    self._schedule_auto_probe()
                else:
                    # 隐藏到托盘 / 最小化时不能弹模态框，否则弹窗不可见却抢住输入
                    self._alert_or_notify(_T("同步失败"), str(extra))
            else:
                # 同步结果覆盖旧的模型列表；保留仍然存在的勾选项
                old_checked = set(self.checked)
                self.models = payload
                self.checked = old_checked & set(self.models)
                self._probe_checking = False
                if not want_probe:
                    # 新列表作废旧检测结果；进行中的检测也作废（迟到结果按代号丢弃）
                    self._probe_gen = getattr(self, "_probe_gen", 0) + 1
                    self.probe_results = {}
                # 自动检测流程里保留上一轮颜色，等紧随其后的检测完成再整体刷新
                self.render_models()
                # 立即落盘，下次打开可直接开测
                self.save_config()
                self.lbl_status.configure(text=_T("已同步 %d 个模型") % len(payload))
                self.btn_sync.configure(state="normal")
                self.btn_probe.configure(state="normal")
                # 重放器的模型下拉框同步更新
                if self.replayer is not None:
                    try:
                        self.replayer._reload_models()
                    except Exception:
                        pass
                self.log(_T("同步到 %d 个模型（已保存到 %s）") % (len(payload), CONFIG_FILE))
                if want_probe:
                    try:
                        self.log(_T("自动检测: 已同步最新模型，开始检测"))
                    except Exception:
                        pass
                    self.on_probe(auto=True)
        elif kind == "rec":
            # 正常路径在 _drain_queue 里已批量处理，这里只是兜底
            rec = payload
            if rec not in self.records:
                self.records.append(rec)
                self.add_detail_row(rec)
            self._update_progress(extra, total)
        elif kind == "done":
            self.running = False
            self.summary = summarize(self.records)
            self.render_summary()
            self.btn_start.configure(state="normal")
            self.btn_stop.configure(state="disabled")
            self.btn_sync.configure(state="normal")
            self.lbl_status.configure(text=_T("完成: %d 条记录") % len(self.records))
            self.log(_T("测试完成, %d 条记录") % len(self.records))
            self._cleanup_proc()
        elif kind == "fatal":
            self.running = False
            self.btn_start.configure(state="normal")
            self.btn_stop.configure(state="disabled")
            self.btn_sync.configure(state="normal")
            self.lbl_status.configure(text=_T("压测进程出错"))
            self._alert_or_notify(_T("压测出错"), str(payload))
            self.log(_T("压测进程出错: %s") % payload)
            self._cleanup_proc()

    def _cleanup_proc(self):
        """清理压测进程和临时文件"""
        try:
            proc = self._proc
            if proc is not None:
                if proc.poll() is None:
                    try:
                        proc.terminate()
                        proc.wait(timeout=1)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
                for stream in ("stdin", "stdout", "stderr"):
                    try:
                        s = getattr(proc, stream, None)
                        if s is not None:
                            s.close()
                    except Exception:
                        pass
                self._proc = None
        except Exception:
            pass
        try:
            if self._stop_file and os.path.exists(self._stop_file):
                os.remove(self._stop_file)
            self._stop_file = None
        except Exception:
            pass

    # ---------------- 系统托盘 / 单实例 ----------------
    def init_tray(self):
        """创建系统托盘图标。非 Windows 或创建失败时返回 False（关闭窗口=直接退出）。"""
        if self._tray is not None:
            return self._tray.alive
        if _TrayIcon is None:
            return False
        try:
            tray = _TrayIcon(
                tip=_T("model-bench 模型压测"),
                menu_show=_T("显示主界面"),
                menu_quit=_T("退出"),
                # 托盘线程不直接碰 tkinter，只往主线程队列投消息
                on_show=lambda: self._q.put(("tray_show",)),
                on_quit=lambda: self._q.put(("tray_quit",)),
            )
            if tray.start():
                self._tray = tray
                return True
        except Exception:
            pass
        self._tray = None
        return False

    def refresh_tray_text(self):
        """语言切换后同步托盘图标提示与右键菜单文案。"""
        tray = getattr(self, "_tray", None)
        if tray is None:
            return
        try:
            tray.set_labels(tip=_T("model-bench 模型压测"),
                            menu_show=_T("显示主界面"),
                            menu_quit=_T("退出"))
        except Exception:
            pass

    def hide_to_tray(self):
        """点关闭按钮：隐藏主窗口，程序继续在后台运行，不中断正在跑的同步/检测/压测。"""
        try:
            self.withdraw()
        except Exception:
            pass
        tray = self._tray
        if tray is not None and not self._tray_hint_shown:
            self._tray_hint_shown = True
            try:
                tray.notify(_T("model-bench 仍在后台运行"),
                            _T("右键托盘图标可显示主界面或退出程序。"))
            except Exception:
                pass

    def show_from_tray(self):
        """从托盘恢复主窗口（隐藏和最小化状态都能恢复）。"""
        try:
            self.deiconify()
        except Exception:
            pass
        try:
            self.state("normal")
        except Exception:
            pass
        try:
            self.lift()
            self.attributes("-topmost", True)
            self.attributes("-topmost", False)
            self.focus_force()
        except Exception:
            pass

    def on_close_clicked(self):
        """标题栏 X / Alt+F4：开启了「最小化到托盘」且有托盘时隐藏，否则直接退出。"""
        if getattr(self, "close_to_tray", True) and self._tray is not None and self._tray.alive:
            self.hide_to_tray()
        else:
            self.on_close()

    def quit_from_tray(self):
        """托盘菜单「退出」：真正退出（停压测进程、保存配置、销毁窗口）。"""
        self.on_close()

    def on_close(self):
        self.cancel_event.set()
        # 杀掉压测进程，否则关窗口后它还在后台跑
        try:
            proc = self._proc
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        except Exception:
            pass
        self._cleanup_proc()
        ACTIVE_REQUESTS.close_all()   # 掐断在途请求，窗口才能立刻关掉
        # 取消挂起的窗口状态防抖任务，立即落盘一次，确保最大化/尺寸变化不丢
        try:
            if getattr(self, "_win_track_job", None) is not None:
                self.after_cancel(self._win_track_job)
                self._win_track_job = None
        except Exception:
            pass
        self.save_config()
        self.save_window_state()
        # 真正退出时立刻摘掉托盘图标并停掉唤醒监听线程
        try:
            self._show_listener_stop.set()
        except Exception:
            pass
        try:
            tray = self._tray
            if tray is not None:
                tray.stop()
                self._tray = None
        except Exception:
            pass
        self.destroy()


def selftest(base_url, api_key, target_model=None):
    """命令行自检：在真实 GUI 事件循环里跑一遍同步+测试，供打包后验证。

    用法: NvidiaBench.exe --selftest <base_url> <api_key> [model]
    """
    import io
    import tempfile
    buf = io.StringIO()
    old_stdout = sys.stdout
    sys.stdout = buf
    app = None
    # 自检必须使用独立的临时配置目录，绝不能污染用户的 config.json
    # （以前这里会把手工传入的 key 写进真实配置，导致正式使用时 key 被覆盖）
    real_config_file = CONFIG_FILE
    real_config_dir = CONFIG_DIR
    tmp_cfg = tempfile.mkdtemp(prefix="nvidia_bench_selftest_")
    try:
        globals()["CONFIG_FILE"] = os.path.join(tmp_cfg, "config.json")
        globals()["CONFIG_DIR"] = tmp_cfg
        app = BenchApp()
        app.v_base.set(base_url)
        app.v_auto_v1.set(True)
        app.v_key.set(api_key)
        app.update()
        app.on_sync()
        t0 = time.time()
        while time.time() - t0 < 90 and _T("已同步") not in app.lbl_status.cget("text"):
            app.update()
            time.sleep(0.02)
        models = list(app.models)
        if not models:
            raise RuntimeError(_T("同步失败: 90 秒内未拿到模型列表"))
        if target_model and target_model not in models:
            raise RuntimeError(_T("目标模型不在列表中: %s") % target_model)
        chosen = {target_model} if target_model else set(models[:1])
        app.checked = set(chosen)
        app.render_models()
        app.v_users.set("2")
        app.v_per_user.set("1")
        app.v_timeout.set("120")
        app.v_maxtok.set("64")
        app.v_stream.set(True)
        app.v_skip_ns.set(True)
        app.on_start()
        t0 = time.time()
        while time.time() - t0 < 180 and app.running:
            app.update()
            time.sleep(0.02)
        while app.running:
            app.update()
            time.sleep(0.02)
        recs = list(app.records)
        if not recs:
            raise RuntimeError(_T("测试未产生任何记录"))
        ok_n = sum(1 for r in recs if r["ok"])
        # 验证 config.json 落在「文档\model-bench」，且包含模型列表
        # （selftest 前面已把 CONFIG_DIR 指到临时目录，这里验证的是隔离后的路径）
        cfg_ok = os.path.exists(CONFIG_FILE)
        cfg_models = 0
        if cfg_ok:
            try:
                with open(CONFIG_FILE, encoding="utf-8") as f:
                    cfg = json.load(f)
                cfg_models = len(cfg.get("models") or [])
            except Exception:
                pass
        result = {"ok": True, "models": len(models), "records": len(recs),
                  "success": ok_n,
                  "config_file": CONFIG_FILE,
                  "config_exists": cfg_ok,
                  "config_models": cfg_models,
                  "planned_total": app.planned_requests()[4],
                  "sample": [
                      {"model": r["model"],
                       "ttft_sec": round((r["ttft_ms"] or 0) / 1000.0, 3),
                       "total_sec": round((r["total_ms"] or 0) / 1000.0, 3),
                       "tokens": r["tokens"], "tps": round(r["tps"], 2),
                       "error": r.get("error", "")} for r in recs[:5]]}
    except Exception as e:
        result = {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
    finally:
        try:
            if app is not None:
                app.destroy()
        except Exception:
            pass
        globals()["CONFIG_FILE"] = real_config_file
        globals()["CONFIG_DIR"] = real_config_dir
        try:
            shutil.rmtree(tmp_cfg, ignore_errors=True)
        except Exception:
            pass
        sys.stdout = old_stdout
    return result


def replay_selftest(base, key, out_path):
    """重放器自检（打包后验证用）。

    测三件事：
      1. 单次重放能拿到原始响应
      2. 字段探测能定位 4xx 字段
      3. 多模型对比能跑完
    """
    import replayer as _RP
    url = base.rstrip("/") + "/chat/completions"
    res = {}

    # 1) 单次重放
    p1 = {"model": "model-a", "messages": [{"role": "user", "content": "hi"}]}
    r1 = _RP.send_raw(url, key, p1, timeout=20)
    res["single_status"] = r1.get("status")
    res["single_has_body"] = bool(r1.get("body"))

    # 2) 字段探测
    base_payload = {"model": "model-a",
                    "messages": [{"role": "user", "content": "hi"}]}
    probe = _RP.FieldProbe(url, key, "model-a", base_payload, timeout=20)
    cands = [("reasoning_effort", "max"), ("temperature", 0.7),
             ("top_p", 1.0), ("logprobs", True), ("tool_choice", "auto"),
             ("metadata", {"a": 1})]
    out = probe.run(cands)
    res["base_status"] = out.get("base_status")
    res["bad_fields"] = out.get("bad_fields")
    res["probe_count"] = len(out.get("results") or [])

    # 3) 多模型对比
    cmp_res = []
    for m in ("model-a", "model-b", "model-c"):
        payload = _RP.build_payload(base_payload, m)
        rr = _RP.send_raw(url, key, payload, timeout=20)
        cmp_res.append({"model": m, "status": rr.get("status")})
    res["compare"] = cmp_res

    res["ok"] = (res.get("single_status") == 200
                 and res.get("base_status") == 200
                 and set(res.get("bad_fields") or []) ==
                     {"reasoning_effort", "logprobs", "tool_choice", "metadata"}
                 and len(cmp_res) == 3)
    try:
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
    return res


def _is_cjk(text):
    """判断字符串里有没有中日韩字符。"""
    return any("\u4e00" <= ch <= "\u9fff" for ch in (text or ""))


def _isolate_config_for_selftest(read_only=False):
    """自检模式不写用户真实的 config.json。

    否则自检里设的假地址/假 Key 会在退出时 save_config() 覆盖掉
    用户真实的地址和 Key —— 这个坑踩过一次。

    read_only=True 时仍然从真实 config 读取（api-test 需要真实地址
    去打真实网关），但所有写入都落到临时目录。
    """
    import shutil
    import tempfile
    global CONFIG_FILE, CONFIG_DIR
    real_cfg = os.path.join(CONFIG_DIR, "config.json")
    d = tempfile.mkdtemp(prefix="nvidia_bench_selftest_")
    CONFIG_DIR = d
    CONFIG_FILE = os.path.join(d, "config.json")
    if read_only:
        try:
            if os.path.exists(real_cfg):
                shutil.copy2(real_cfg, CONFIG_FILE)
        except Exception:
            pass
    return d


def main():
    args = sys.argv[1:]

    # --worker：作为压测工作进程运行（由主界面启动）
    if args and args[0] == "--worker":
        _worker_main()
        return
    # --api-test：API 格式自检（两种格式都要能跑通）
    if args and args[0] == "--api-test":
        # api-test 要打真实网关，所以从真实 config 读，但写回临时目录
        _isolate_config_for_selftest(read_only=True)
        out = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])),
                           "api_test_result.json")
        try:
            app = BenchApp()
            app.update_idletasks()
            app.update()
            res = {"labels": list(app.cb_api_format.cget("values"))}
            # 格式切换 + 路径联动
            app.v_api_format.set(AF.label("responses"))
            app.on_change_api_format()
            app.update()
            res["responses_path"] = app.v_chat_path.get()
            res["responses_key"] = app.api_format()
            app.v_api_format.set(AF.label("chat"))
            app.on_change_api_format()
            app.update()
            res["chat_path"] = app.v_chat_path.get()
            res["chat_key"] = app.api_format()
            # 真实请求（如果 config 里有地址和 key）
            base = app.base_url()
            key = app.v_key.get()
            if base and key:
                for fmt, path in (("chat", "/chat/completions"),
                                  ("responses", "/responses")):
                    try:
                        rec = chat_once(base, key, "nvidia/nemotron-3-ultra-550b-a55b",
                                        "hi", chat_path=path, timeout=60,
                                        max_tokens=32, use_stream=False,
                                        api_format=fmt)
                        res[fmt] = {"ok": rec["ok"], "status": rec["status"],
                                    "tokens": rec["tokens"],
                                    "has_text": bool((rec["response"] or "").strip())}
                    except Exception as e:
                        res[fmt] = {"ok": False, "error": str(e)}
            res["ok"] = (res.get("responses_path") == "/responses"
                         and res.get("responses_key") == "responses"
                         and res.get("chat_path") == "/chat/completions"
                         and res.get("chat_key") == "chat"
                         and len(res.get("labels") or []) == 2)
            if "chat" in res:
                res["ok"] = res["ok"] and res["chat"].get("ok") and res["chat"].get("has_text")
            if "responses" in res:
                res["ok"] = res["ok"] and res["responses"].get("ok") and res["responses"].get("has_text")
            with open(out, "w", encoding="utf-8") as f:
                json.dump(res, f, ensure_ascii=False, indent=2)
            app.on_close()
        except Exception:
            try:
                with open(out, "w", encoding="utf-8") as f:
                    json.dump({"ok": False, "error": str(sys.exc_info()[1])},
                              f, ensure_ascii=False, indent=2)
            except Exception:
                pass
        return
    # --dialog-test：弹窗自检（按钮不能被压扁）
    if args and args[0] == "--dialog-test":
        out = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])),
                           "dialog_test_result.json")
        try:
            app = BenchApp()
            app.update_idletasks()
            app.update()
            res = {}

            def check_dialog(name, opener):
                """打开弹窗，检查每个按钮的实际高度 >= 请求高度。

                压扁的按钮文字会被裁掉，界面上就只剩一条白条 ——
                这个检查就是为了抓住这种情况。
                """
                try:
                    opener()
                except Exception as e:
                    res[name] = {"ok": False, "error": str(e)}
                    return
                for _ in range(30):
                    app.update_idletasks()
                    app.update()
                    time.sleep(0.03)
                tops = [w for w in app.winfo_children()
                        if w.winfo_class() == "Toplevel"]
                if not tops:
                    res[name] = {"ok": False, "error": "no toplevel"}
                    return
                win = tops[-1]
                bad = []

                def walk(w):
                    for ch in w.winfo_children():
                        if ch.winfo_class() == "TButton":
                            try:
                                txt = ch.cget("text")
                                aw = ch.winfo_width()
                                ah = ch.winfo_height()
                                rh = ch.winfo_reqheight()
                                if ah < rh - 2:
                                    bad.append("%r h=%d req=%d" % (txt, ah, rh))
                            except Exception:
                                pass
                        walk(ch)
                walk(win)
                res[name] = {"ok": not bad, "squashed": bad,
                             "size": "%dx%d" % (win.winfo_width(), win.winfo_height())}
                try:
                    win.destroy()
                except Exception:
                    pass

            check_dialog("prompts", lambda: app.on_edit_prompts())
            check_dialog("proxy", lambda: app.on_proxy_config())

            # 详情弹窗需要一条记录
            try:
                app.records.append({
                    "idx": 1, "model": "test-model", "ttft_ms": 123.4,
                    "total_ms": 456.7, "tokens": 42, "tps": 9.8, "status": 200,
                    "prompt_used": "hi", "response": "hello", "error": "",
                    "raw_request": '{"model": "test-model"}',
                    "raw_response": '{"id": "x"}',
                })
                check_dialog("detail",
                             lambda: app.show_detail_window(app.records[-1]))
            except Exception as e:
                res["detail"] = {"ok": False, "error": str(e)}

            res["ok"] = all(v.get("ok") for v in res.values() if isinstance(v, dict))
            with open(out, "w", encoding="utf-8") as f:
                json.dump(res, f, ensure_ascii=False, indent=2)
            app.on_close()
        except Exception:
            try:
                with open(out, "w", encoding="utf-8") as f:
                    json.dump({"ok": False, "error": str(sys.exc_info()[1])},
                              f, ensure_ascii=False, indent=2)
            except Exception:
                pass
        return
    # --err-test：错误提示可读化自检
    if args and args[0] == "--err-test":
        _isolate_config_for_selftest()
        out = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])),
                           "err_test_result.json")
        try:
            res = {}
            # 1) DNS 失败
            try:
                fetch_models("https://no-such-host-xyz-999.invalid/v1", "sk-x", timeout=8)
                res["dns"] = ""
            except Exception as e:
                res["dns"] = str(e)
            # 2) 连接被拒
            try:
                fetch_models("http://127.0.0.1:9/v1", "sk-x", timeout=5)
                res["refused"] = ""
            except Exception as e:
                res["refused"] = str(e)
            # 3) 英文
            set_lang("en")
            try:
                fetch_models("https://no-such-host-xyz-999.invalid/v1", "sk-x", timeout=8)
                res["dns_en"] = ""
            except Exception as e:
                res["dns_en"] = str(e)
            set_lang("zh")
            # DNS \u5931\u8d25\u53ef\u80fd\u8868\u73b0\u4e3a gaierror\uff0c\u4e5f\u53ef\u80fd\u662f
            # \u89e3\u6790\u5668\u628a\u57df\u540d\u5f15\u5230\u522b\u7684 IP \u540e SSL \u63e1\u624b\u5931\u8d25\u3002
            # \u4e24\u79cd\u90fd\u7b97\u201c\u5730\u5740\u4e0d\u5bf9\u201d\uff0c\u4e0d\u80fd\u51fa\u73b0 Python \u539f\u751f\u62a5\u9519\u3002
            res["ok"] = ("getaddrinfo" not in res["dns"]
                         and "\u8fde\u63a5\u88ab\u62d2\u7edd" in res["refused"]
                         and "getaddrinfo" not in res["dns_en"]
                         and ("\u57df\u540d\u89e3\u6790\u5931\u8d25" in res["dns"]
                              or "DNS lookup failed" in res["dns_en"]
                              or "\u8fde\u63a5\u88ab\u4e2d\u65ad" in res["dns"]
                              or "connection" in res["dns_en"].lower()))
            with open(out, "w", encoding="utf-8") as f:
                json.dump(res, f, ensure_ascii=False, indent=2)
        except Exception:
            try:
                with open(out, "w", encoding="utf-8") as f:
                    json.dump({"ok": False, "error": str(sys.exc_info()[1])},
                              f, ensure_ascii=False, indent=2)
            except Exception:
                pass
        return
    # --i18n-test：切语言自检（配置是否保留 + 重放器是否变英文）
    if args and args[0] == "--i18n-test":
        _isolate_config_for_selftest()
        out = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])),
                           "i18n_test_result.json")
        try:
            app = BenchApp()
            app.update_idletasks()
            app.update()
            app.v_base.set("https://example.test/v1")
            app.v_key.set("sk-KEEPKEY")
            app.v_users.set("37")
            app.v_maxtok.set("999")
            # 先切到英文（记录英文标签），再切中文（记录中文标签）
            set_lang("en")
            app.v_lang.set("English")
            app.on_change_lang()
            for _ in range(30):
                app.update_idletasks()
                app.update()
                time.sleep(0.03)
            en_tabs = [app.replayer.nb.tab(i, "text") for i in app.replayer.nb.tabs()]
            set_lang("zh")
            app.v_lang.set("\u4e2d\u6587")
            app.on_change_lang()
            for _ in range(30):
                app.update_idletasks()
                app.update()
                time.sleep(0.03)
            # 不手动 set_lang —— 只改 v_lang 再调 on_change_lang，
            # 模拟用户真实操作（手动 set_lang 会让 on_change_lang 短路 return）
            app.v_lang.set("English")
            app.on_change_lang()
            for _ in range(30):
                app.update_idletasks()
                app.update()
                time.sleep(0.03)
            en_tabs = [app.replayer.nb.tab(i, "text") for i in app.replayer.nb.tabs()]
            app.v_lang.set("\u4e2d\u6587")
            app.on_change_lang()
            for _ in range(30):
                app.update_idletasks()
                app.update()
                time.sleep(0.03)
            zh_tabs = [app.replayer.nb.tab(i, "text") for i in app.replayer.nb.tabs()]
            tab_states = [app.replayer.nb.tab(t, "state")
                          for t in app.replayer.nb.tabs()]
            res = {
                "tab_states": tab_states,
                "lang_after": get_lang(),
                "T_send_after": _T("\u53d1\u9001\u8bf7\u6c42"),
                "v_lang_value": app.v_lang.get(),
                "base": app.v_base.get(),
                "key": app.v_key.get(),
                "users": app.v_users.get(),
                "maxtok": app.v_maxtok.get(),
                "zh_tabs": zh_tabs,
                "en_tabs": en_tabs,
            }
            res["ok"] = (res["base"] == "https://example.test/v1"
                         and res["key"] == "sk-KEEPKEY"
                         and res["users"] == "37"
                         and res["maxtok"] == "999"
                         and res["zh_tabs"] != res["en_tabs"]
                         and all(not _is_cjk(t) for t in res["en_tabs"])
                         and all(_is_cjk(t) for t in res["zh_tabs"])
                         and res["tab_states"] == ["normal", "disabled", "disabled"])
            with open(out, "w", encoding="utf-8") as f:
                json.dump(res, f, ensure_ascii=False, indent=2)
            app.on_close()
        except Exception:
            try:
                with open(out, "w", encoding="utf-8") as f:
                    json.dump({"ok": False, "error": str(sys.exc_info()[1])},
                              f, ensure_ascii=False, indent=2)
            except Exception:
                pass
        return
    # --layout-test：布局自检（打包后验证底部设置区没被挤没）
    if args and args[0] == "--layout-test":
        _isolate_config_for_selftest()
        out = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])),
                           "layout_test_result.json")
        try:
            app = BenchApp()
            app.update_idletasks()
            app.update()

            def find_by_text(root, target):
                for ch in root.winfo_children():
                    try:
                        if ch.cget("text") == target:
                            return ch
                    except Exception:
                        pass
                    r = find_by_text(ch, target)
                    if r is not None:
                        return r
                return None

            bot = find_by_text(app, _T("测试设置（模拟用户行为）"))
            start = find_by_text(app, _T("开始测试"))
            res = {
                "window": "%dx%d" % (app.winfo_width(), app.winfo_height()),
                "bot_y": bot.winfo_y() if bot else -1,
                "bot_h": bot.winfo_height() if bot else -1,
                "start_btn_h": start.winfo_height() if start else -1,
                "has_replayer": getattr(app, "replayer", None) is not None,
                "tabs": [app.nb.tab(i, "text") for i in app.nb.tabs()],
            }
            res["ok"] = (res["bot_h"] > 100 and res["start_btn_h"] > 10
                         and res["has_replayer"])
            with open(out, "w", encoding="utf-8") as f:
                json.dump(res, f, ensure_ascii=False, indent=2)
            app.on_close()
        except Exception:
            try:
                with open(out, "w", encoding="utf-8") as f:
                    json.dump({"ok": False, "error": str(sys.exc_info()[1])},
                              f, ensure_ascii=False, indent=2)
            except Exception:
                pass
        return
    # --replay-test：重放器自检（打包后验证用）
    if args and args[0] == "--replay-test":
        _isolate_config_for_selftest()
        base = args[1] if len(args) > 1 else ""
        key = args[2] if len(args) > 2 else ""
        out = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])),
                           "replay_test_result.json")
        try:
            replay_selftest(base, key, out)
        except Exception:
            try:
                with open(out, "w", encoding="utf-8") as f:
                    json.dump({"ok": False, "error": str(sys.exc_info()[1])},
                              f, ensure_ascii=False, indent=2)
            except Exception:
                pass
        return
    # GIL 切换间隔调小：压测时几十个网络线程在跑，默认 5ms 的切换间隔
    # 会让 UI 线程迟迟拿不到 GIL，表现为界面卡住。
    # 调到 1ms 后 UI 线程能及时拿到 CPU，界面保持响应。
    try:
        sys.setswitchinterval(0.001)
    except Exception:
        pass
    if args and args[0] == "--selftest":
        _isolate_config_for_selftest()
        base = args[1] if len(args) > 1 else ""
        key = args[2] if len(args) > 2 else ""
        target = args[3] if len(args) > 3 and args[3] != "--no-dialog" else None
        no_dialog = "--no-dialog" in args
        res = selftest(base, key, target)
        out = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "selftest_result.json")
        try:
            with open(out, "w", encoding="utf-8") as f:
                json.dump(res, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
        # 写到 stderr 也不可靠（console=False），所以写文件 + 弹窗
        try:
            if ctypes is not None and not no_dialog:
                ctypes.windll.user32.MessageBoxW(
                    None,
                    (_T("自检成功!\n模型数: %d\n记录: %d (成功 %d)\n配置: %s\n(已保存模型 %d 个)\n\n结果文件:\n%s")
                     % (res.get("models", 0), res.get("records", 0), res.get("success", 0),
                        res.get("config_file", "?"), res.get("config_models", 0), out))
                    if res.get("ok") else
                    (_T("自检失败:\n%s") % res.get("error")),
                    _T("NvidiaBench 自检"), 0x40)
        except Exception:
            pass
        return
    # 单实例：第二次启动不再开第二个窗口，只唤醒已有实例把主界面显示出来
    if _acquire_single_instance() == "secondary":
        _signal_existing_instance()
        return
    _create_show_event()
    app = BenchApp()
    # 关闭窗口 = 隐藏到托盘（非 Windows / 托盘创建失败时回退为直接退出）
    app.protocol("WM_DELETE_WINDOW", app.on_close_clicked)
    app.init_tray()
    _start_show_listener(app, app._show_listener_stop)
    app.mainloop()
    # 退出后的兜底清理：摘掉托盘图标、停掉唤醒监听线程
    try:
        app._show_listener_stop.set()
        if app._tray is not None:
            app._tray.stop()
            app._tray = None
    except Exception:
        pass


if __name__ == "__main__":
    main()
