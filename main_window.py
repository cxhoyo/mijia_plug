#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
米家智能插座3 控制工具 - 桌面版 v5
PyQt5 壳 + 内嵌 Flask + QWebEngineView
"""

import sys
import os
import json
import time
import threading
from collections import deque

# ─────────────────────────────────────────
# 隐藏控制台窗口
# ─────────────────────────────────────────
if sys.platform == 'win32':
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)
        ctypes.windll.kernel32.FreeConsole()
    except Exception:
        pass

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QSystemTrayIcon, QMenu, QAction
)
from PyQt5.QtCore import Qt, QTimer, QUrl
from PyQt5.QtGui import QIcon, QFont
from PyQt5.QtWebEngineWidgets import QWebEngineView, QWebEngineSettings
from PyQt5.QtWebChannel import QWebChannel

# ─────────────────────────────────────────
# 路径（兼容 PyInstaller 打包）
# ─────────────────────────────────────────
def _get_base_dir():
    """EXE 所在目录 —— 配置文件与 EXE 放在同一目录"""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

def _get_bundle_dir():
    """PyInstaller _MEIPASS 解压目录（含 static/）"""
    if getattr(sys, 'frozen', False):
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))

BASE_DIR   = _get_base_dir()
BUNDLE_DIR = _get_bundle_dir()
os.chdir(BASE_DIR)

# ─── 图标 ───
ICON_PATH = os.path.join(BUNDLE_DIR, 'com.xiaomi.smarthome.png')
if not os.path.exists(ICON_PATH):
    ICON_PATH = os.path.join(BASE_DIR, 'com.xiaomi.smarthome.png')

# ─── 唯一配置文件 & 功率数据目录（均在 EXE 同目录）───
CONFIG_FILE    = os.path.join(BASE_DIR, 'config.json')
POWER_DATA_DIR = os.path.join(BASE_DIR, 'power_data')
STATIC_DIR     = os.path.join(BUNDLE_DIR, 'static')
os.makedirs(POWER_DATA_DIR, exist_ok=True)




# ─────────────────────────────────────────
# 旧数据迁移（devices.json / ui_settings.json / user_settings.json → config.json）
# ─────────────────────────────────────────
def _migrate_old_data():
    """首次启动时将旧三文件合并为新 config.json，之后不再执行。"""
    if os.path.exists(CONFIG_FILE):
        return  # 已有统一配置，无需迁移

    cfg = _default_config()

    # 1. 迁移 devices.json
    old_dev = os.path.join(BASE_DIR, 'devices.json')
    if os.path.exists(old_dev):
        try:
            with open(old_dev, 'r', encoding='utf-8') as f:
                old = json.load(f)
            cfg['devices']   = old.get('devices', {})
            cfg['active_id'] = old.get('active_id')
        except Exception:
            pass

    # 2. 迁移 ui_settings.json
    old_ui = os.path.join(BASE_DIR, 'ui_settings.json')
    if os.path.exists(old_ui):
        try:
            with open(old_ui, 'r', encoding='utf-8') as f:
                cfg['ui'] = json.load(f)
        except Exception:
            pass

    # 3. 迁移 user_settings.json（窗口位置）
    old_win = os.path.join(BASE_DIR, 'user_settings.json')
    if os.path.exists(old_win):
        try:
            with open(old_win, 'r', encoding='utf-8') as f:
                old = json.load(f)
            for k in ('width', 'height', 'x', 'y'):
                if k in old:
                    cfg['window'][k] = old[k]
        except Exception:
            pass

    _save_config(cfg)

# ─────────────────────────────────────────
# config.json 统一读写
# ─────────────────────────────────────────
def _default_config():
    return {
        "devices":   {},
        "active_id": None,
        "window": {
            "width":  1200,
            "height": 780,
            "x":      None,
            "y":      None,
        },
        "ui": {}
    }

_config_lock = threading.Lock()

def _load_config():
    """读取 config.json；不存在时写入默认值后返回。"""
    if not os.path.exists(CONFIG_FILE):
        cfg = _default_config()
        _save_config(cfg)   # 立即生成文件
        return cfg
    try:
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        cfg = _default_config()
        cfg.update(data)                              # 顶层 key 合并
        cfg['window'].update(data.get('window', {}))  # 深合并 window
        # 深合并 ui（避免缺 key）
        cfg['ui'].update(data.get('ui', {}))
        return cfg
    except Exception:
        cfg = _default_config()
        _save_config(cfg)   # 文件损坏时重置并写回
        return cfg

def _save_config(cfg):
    """原子写入 config.json（先写临时文件再 rename）。"""
    try:
        with _config_lock:
            tmp = CONFIG_FILE + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
            os.replace(tmp, CONFIG_FILE)
    except Exception:
        pass

# 全局配置缓存（启动时加载一次）
_cfg = {}

# ─────────────────────────────────────────
# 插座属性定义
# ─────────────────────────────────────────
PLUG_PROPS = {
    "switch":      {"siid": 2,  "piid": 1},
    "power":       {"siid": 11, "piid": 2},
    "energy":      {"siid": 11, "piid": 1},
    "temperature": {"siid": 12, "piid": 2},
    "fault":       {"siid": 2,  "piid": 3},
}

# ─────────────────────────────────────────
# 运行时数据
# ─────────────────────────────────────────
MAX_REALTIME = 300
MAX_LONG     = 10080

devices_db       = {}   # { ip: {id,name,ip,token,model,auto_connect} }
active_id        = None
device_instances = {}   # { ip: MiIODevice | None }
power_histories  = {}   # { ip: deque }
long_histories   = {}   # { ip: deque }
last_min_sample  = {}   # { ip: int }
_lock = threading.Lock()

# ── 设备 ──
def load_devices():
    global devices_db, active_id
    # 直接从 _cfg 拷贝，保持独立引用，避免后续修改互相污染
    devices_db = dict(_cfg.get('devices', {}))
    active_id  = _cfg.get('active_id')
    for did in devices_db:
        _ensure_history(did)

def save_devices():
    """把运行时设备表同步回 _cfg 并持久化。"""
    _cfg['devices']   = devices_db
    _cfg['active_id'] = active_id
    _save_config(_cfg)

# ── 功率历史 ──
def _ensure_history(did):
    if did not in power_histories:
        power_histories[did] = deque(maxlen=MAX_REALTIME)
    if did not in long_histories:
        long_histories[did] = _load_long_history(did)
    if did not in last_min_sample:
        last_min_sample[did] = 0

def _long_hist_file(did):
    safe = did.replace('/', '_').replace(':', '_')
    return os.path.join(POWER_DATA_DIR, f'{safe}.json')

def _load_long_history(did):
    path = _long_hist_file(did)
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return deque(json.load(f), maxlen=MAX_LONG)
        except Exception:
            pass
    return deque(maxlen=MAX_LONG)

def _save_long_history(did):
    try:
        with open(_long_hist_file(did), 'w', encoding='utf-8') as f:
            json.dump(list(long_histories[did]), f)
    except Exception:
        pass

# ── 窗口设置 ──
def load_window_settings():
    defaults = {'width': 1200, 'height': 780, 'x': None, 'y': None}
    w = dict(defaults)
    w.update(_cfg.get('window', {}))
    return w

def save_window_settings(settings):
    _cfg['window'] = settings
    _save_config(_cfg)

# ── 设备实例辅助 ──
def _make_params(keys):
    return [{"did": "prop", **PLUG_PROPS[k]} for k in keys]

def _get_props(inst, keys):
    results = inst.send("get_properties", _make_params(keys))
    out = {}
    for i, k in enumerate(keys):
        r = results[i] if i < len(results) else {}
        out[k] = r.get("value")
    return out

def _set_prop(inst, key, value):
    prop = {"did": "prop", **PLUG_PROPS[key], "value": value}
    return inst.send("set_properties", [prop])

def _get_active_instance():
    with _lock:
        if active_id and active_id in device_instances:
            return device_instances[active_id]
    return None

# ─────────────────────────────────────────
# 后台采样线程
# ─────────────────────────────────────────
def _sample_loop():
    while True:
        with _lock:
            ids = list(device_instances.keys())
        for did in ids:
            inst = device_instances.get(did)
            if inst is None:
                continue
            try:
                data = _get_props(inst, ["power"])
                pw = data.get("power")
                if pw is not None:
                    pw  = round(float(pw), 1)
                    ts  = time.time()
                    power_histories[did].append({"t": ts, "w": pw})
                    cur_min = int(ts // 60)
                    if cur_min > last_min_sample.get(did, 0):
                        last_min_sample[did] = cur_min
                        long_histories[did].append({"t": ts, "w": pw})
                        if len(long_histories[did]) % 100 == 0:
                            _save_long_history(did)
            except Exception:
                pass
        time.sleep(2)

# ─────────────────────────────────────────
# 内嵌 Flask 服务器
# ─────────────────────────────────────────
from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS
from miio_proto import MiIODevice

_flask_app  = Flask(__name__, static_folder=STATIC_DIR, static_url_path='')
CORS(_flask_app)
_flask_port = 0

# ── 初始化：迁移 → 加载 ──
_migrate_old_data()
_cfg.update(_load_config())
load_devices()

# ── 路由：静态 ──
@_flask_app.route("/")
def index():
    return send_from_directory(STATIC_DIR, "index.html")

# ── 路由：设备管理 ──
@_flask_app.route("/api/devices", methods=["GET"])
def api_devices():
    result = []
    for did, dev in devices_db.items():
        result.append({
            **dev,
            "connected":    did in device_instances and device_instances[did] is not None,
            "active":       did == active_id,
            "auto_connect": dev.get("auto_connect", False),
        })
    return jsonify({"ok": True, "devices": result, "active_id": active_id})

@_flask_app.route("/api/devices/add", methods=["POST"])
def api_add_device():
    global active_id
    data  = request.get_json(force=True)
    ip    = data.get("ip", "").strip()
    token = data.get("token", "").strip()
    name  = data.get("name", "").strip() or f"插座 {ip}"
    model = data.get("model", "cuco.plug.v3").strip()
    auto  = bool(data.get("auto_connect", False))
    if not ip or not token:
        return jsonify({"ok": False, "msg": "IP 和 Token 不能为空"}), 400
    did = ip
    devices_db[did] = {
        "id": did, "name": name, "ip": ip,
        "token": token, "model": model, "auto_connect": auto
    }
    _ensure_history(did)
    # 如果是第一个设备，设置为 active
    if active_id is None:
        active_id = did
    save_devices()
    return jsonify({"ok": True, "id": did})

@_flask_app.route("/api/devices/<did>/delete", methods=["POST"])
def api_delete_device(did):
    global active_id
    with _lock:
        device_instances.pop(did, None)
    devices_db.pop(did, None)
    power_histories.pop(did, None)
    if active_id == did:
        active_id = next(iter(devices_db), None)
    save_devices()
    return jsonify({"ok": True})

@_flask_app.route("/api/devices/<did>/connect", methods=["POST"])
def api_connect_device(did):
    global active_id
    if did not in devices_db:
        return jsonify({"ok": False, "msg": "设备不存在"}), 404
    dev = devices_db[did]
    try:
        inst = MiIODevice(dev["ip"], dev["token"], timeout=8)
        inst.handshake()
        r = inst.send("get_properties", [{"did": "prop", **PLUG_PROPS["switch"]}])
        if not r:
            raise RuntimeError("设备无响应，请检查 IP 和网络连接")
        if r[0].get("code") not in (0, None):
            raise RuntimeError(f"属性读取失败（code={r[0].get('code')}），请检查 Token")
        with _lock:
            device_instances[did] = inst
        # 不重置历史，保留已有数据
        if did not in power_histories:
            power_histories[did] = deque(maxlen=MAX_REALTIME)
        active_id = did
        save_devices()
        return jsonify({"ok": True, "msg": "连接成功"})
    except Exception as e:
        with _lock:
            device_instances.pop(did, None)
        return jsonify({"ok": False, "msg": f"连接失败：{e}"}), 400

@_flask_app.route("/api/devices/<did>/disconnect", methods=["POST"])
def api_disconnect_device(did):
    global active_id
    with _lock:
        device_instances.pop(did, None)
    if active_id == did:
        active_id = next(iter(device_instances), None)
    save_devices()
    return jsonify({"ok": True})

@_flask_app.route("/api/devices/<did>/activate", methods=["POST"])
def api_activate_device(did):
    global active_id
    if did not in device_instances or device_instances[did] is None:
        return jsonify({"ok": False, "msg": "设备未连接"}), 400
    active_id = did
    save_devices()
    return jsonify({"ok": True})

@_flask_app.route("/api/devices/<did>/rename", methods=["POST"])
def api_rename_device(did):
    if did not in devices_db:
        return jsonify({"ok": False, "msg": "设备不存在"}), 404
    data = request.get_json(force=True)
    name = data.get("name", "").strip()
    if not name:
        return jsonify({"ok": False, "msg": "名称不能为空"}), 400
    devices_db[did]["name"] = name
    save_devices()
    return jsonify({"ok": True})

@_flask_app.route("/api/devices/<did>/auto_connect", methods=["POST"])
def api_set_auto_connect(did):
    if did not in devices_db:
        return jsonify({"ok": False, "msg": "设备不存在"}), 404
    data = request.get_json(force=True)
    devices_db[did]["auto_connect"] = bool(data.get("enabled", False))
    save_devices()
    return jsonify({"ok": True, "auto_connect": devices_db[did]["auto_connect"]})

# ── 路由：状态 & 控制 ──
@_flask_app.route("/api/status")
def api_status():
    inst = _get_active_instance()
    if not inst:
        return jsonify({"ok": False, "connected": False})
    try:
        data     = _get_props(inst, ["switch", "power", "energy", "temperature", "fault"])
        pw       = data.get("power")
        if pw is not None:
            data["power"] = round(float(pw), 1)
        kwh_raw  = data.get("energy")
        data["energy_kwh"] = round(kwh_raw * 0.01, 3) if kwh_raw is not None else None
        data["active_id"]  = active_id
        if active_id in devices_db:
            data["device_name"]  = devices_db[active_id]["name"]
            data["device_model"] = devices_db[active_id]["model"]
        return jsonify({"ok": True, "connected": True, **data})
    except Exception as e:
        return jsonify({"ok": False, "connected": True, "msg": str(e)}), 500

@_flask_app.route("/api/switch", methods=["POST"])
def api_switch():
    inst = _get_active_instance()
    if not inst:
        return jsonify({"ok": False, "msg": "设备未连接"}), 400
    data = request.get_json(force=True)
    on   = bool(data.get("on", True))
    try:
        _set_prop(inst, "switch", on)
        return jsonify({"ok": True, "on": on})
    except Exception as e:
        return jsonify({"ok": False, "msg": str(e)}), 500

# ── 路由：功率历史 ──
@_flask_app.route("/api/power_history")
def api_power_history():
    did  = request.args.get("id", active_id)
    mins = int(request.args.get("mins", 10))
    if not did or did not in power_histories:
        return jsonify({"ok": True, "history": []})
    pts = list(power_histories[did])
    if mins:
        cutoff = time.time() - mins * 60
        pts = [p for p in pts if p["t"] >= cutoff]
    return jsonify({"ok": True, "history": pts})

@_flask_app.route("/api/power_long")
def api_power_long():
    did   = request.args.get("id", active_id)
    hours = min(float(request.args.get("hours", 1)), 168)
    if not did or did not in long_histories:
        return jsonify({"ok": True, "history": [], "stats": {}})
    pts    = [p for p in long_histories[did] if p["t"] >= time.time() - hours * 3600]
    vals   = [p["w"] for p in pts]
    stats  = {}
    if vals:
        stats = {"max": round(max(vals),1), "min": round(min(vals),1),
                 "avg": round(sum(vals)/len(vals),1), "last": vals[-1], "count": len(vals)}
    return jsonify({"ok": True, "history": pts, "stats": stats})

@_flask_app.route("/api/power_stats")
def api_power_stats():
    did = request.args.get("id", active_id)
    if not did:
        return jsonify({"ok": False, "msg": "无活动设备"})
    now      = time.time()
    result   = {}
    rt_pts   = [p["w"] for p in list(power_histories.get(did, [])) if p["t"] >= now - 600]
    if rt_pts:
        result["10min"] = {"max": max(rt_pts), "min": min(rt_pts),
                           "avg": round(sum(rt_pts)/len(rt_pts),1), "count": len(rt_pts)}
    long_pts = list(long_histories.get(did, []))
    for label, seconds in [("1h",3600),("6h",21600),("24h",86400),("7d",604800)]:
        sub = [p["w"] for p in long_pts if p["t"] >= now - seconds]
        if sub:
            result[label] = {"max": max(sub), "min": min(sub),
                             "avg": round(sum(sub)/len(sub),1), "count": len(sub)}
    return jsonify({"ok": True, "stats": result})

# ── 路由：UI 设置（读写 config.json 中的 "ui" 节） ──
@_flask_app.route("/api/settings", methods=["GET"])
def api_get_settings():
    return jsonify({"ok": True, "settings": _cfg.get("ui", {})})

@_flask_app.route("/api/settings", methods=["POST"])
def api_save_settings():
    try:
        data       = request.get_json(force=True)
        _cfg["ui"] = data
        _save_config(_cfg)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "msg": str(e)}), 500


def _run_flask(host='127.0.0.1', port=0):
    global _flask_port
    import logging
    logging.getLogger('werkzeug').setLevel(logging.ERROR)
    import werkzeug.serving
    werkzeug.serving._log = lambda *a, **kw: None

    from werkzeug.serving import make_server
    server      = make_server(host, port, _flask_app, threaded=True)
    _flask_port = server.socket.getsockname()[1]
    server.serve_forever()


def _auto_connect_devices():
    """启动后自动连接标记了 auto_connect 的设备（后台线程）"""
    global active_id
    # 等待 Flask 完全就绪
    for _ in range(20):
        if _flask_port > 0:
            break
        time.sleep(0.1)
    time.sleep(0.5)   # 额外等一点，确保前端第一次 loadDevices 已发出

    to_connect = [did for did, dev in devices_db.items() if dev.get("auto_connect", False)]
    if not to_connect:
        return

    for did in to_connect:
        dev = devices_db.get(did)
        if not dev:
            continue
        try:
            inst = MiIODevice(dev["ip"], dev["token"], timeout=8)
            inst.handshake()
            r = inst.send("get_properties", [{"did": "prop", **PLUG_PROPS["switch"]}])
            if not r:
                continue
            if r[0].get("code") not in (0, None):
                continue
            with _lock:
                device_instances[did] = inst
            if did not in power_histories:
                power_histories[did] = deque(maxlen=MAX_REALTIME)
            active_id = did
            save_devices()   # 持久化 active_id
        except Exception:
            pass


# ═══════════════════════════════════════════
# 主窗口（PyQt5 壳）
# ═══════════════════════════════════════════
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("米家插座控制台")
        self.setMinimumSize(1000, 650)

        self.app_icon = QIcon()
        if os.path.exists(ICON_PATH):
            self.app_icon.addFile(ICON_PATH)
            self.setWindowIcon(self.app_icon)

        # 恢复窗口位置/尺寸
        ws = load_window_settings()
        self.resize(ws.get('width', 1200), ws.get('height', 780))
        x, y = ws.get('x'), ws.get('y')
        if x is not None and y is not None:
            from PyQt5.QtWidgets import QDesktopWidget
            scr = QDesktopWidget().availableGeometry()
            self.move(max(0, min(x, scr.width()-200)),
                      max(0, min(y, scr.height()-200)))

        self._browser = QWebEngineView()
        self._browser.settings().setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, True)
        self._browser.settings().setAttribute(QWebEngineSettings.JavascriptEnabled, True)
        self._browser.settings().setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, True)
        self.setCentralWidget(self._browser)

        self._setup_tray()

        # 定期自动保存
        self._save_timer = QTimer()
        self._save_timer.timeout.connect(self._auto_save)
        self._save_timer.start(5000)

        self._force_quit = False

    def load_url(self, url):
        self._browser.load(QUrl(url))

    def _setup_tray(self):
        self.tray = QSystemTrayIcon(self)
        self.tray.setIcon(self.app_icon if not self.app_icon.isNull() else QIcon())
        self.tray.setToolTip("米家插座控制台")
        menu = QMenu()
        act_show = QAction("显示主窗口", menu)
        act_show.triggered.connect(self._show_window)
        menu.addAction(act_show)
        menu.addSeparator()
        act_quit = QAction("退出", menu)
        act_quit.triggered.connect(self._force_quit_app)
        menu.addAction(act_quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda reason: self._show_window() if reason == QSystemTrayIcon.DoubleClick else None
        )
        self.tray.show()

    def _show_window(self):
        self.showNormal()
        self.activateWindow()
        self.raise_()

    def _force_quit_app(self):
        self._force_quit = True
        self._save_now()
        self.tray.hide()
        save_devices()          # 确保退出时保存设备
        for did in list(long_histories.keys()):
            _save_long_history(did)
        QApplication.quit()

    def closeEvent(self, event):
        if self._force_quit:
            event.accept()
        else:
            event.ignore()
            self.hide()
            self.tray.showMessage(
                "米家插座控制台",
                "已最小化到托盘，双击图标重新打开。",
                QSystemTrayIcon.Information, 2000
            )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._save_now()

    def moveEvent(self, event):
        super().moveEvent(event)
        self._save_now()

    def _save_now(self):
        save_window_settings({
            'width':  self.width(),
            'height': self.height(),
            'x':      self.x(),
            'y':      self.y(),
        })

    def _auto_save(self):
        self._save_now()


# ─────────────────────────────────────────
# 入口
# ─────────────────────────────────────────
def main():
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setFont(QFont("Microsoft YaHei UI", 10))

    flask_thread = threading.Thread(target=_run_flask, args=('127.0.0.1', 0), daemon=True)
    flask_thread.start()

    for _ in range(50):
        if _flask_port > 0:
            break
        time.sleep(0.1)

    if _flask_port == 0:
        sys.exit(1)

    threading.Thread(target=_sample_loop,         daemon=True).start()
    threading.Thread(target=_auto_connect_devices, daemon=True).start()

    window = MainWindow()
    window.show()
    window.load_url(f"http://127.0.0.1:{_flask_port}/")

    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
