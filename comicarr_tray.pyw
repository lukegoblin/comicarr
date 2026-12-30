import configparser
import ctypes
import os
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from PIL import Image, ImageDraw
import pystray

BASE_DIR = Path(os.environ.get("COMICARR_BASE_DIR", r"C:\ProgramData\Mylar3"))
BIN_DIR = BASE_DIR / "bin"
COMICARR_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("COMICARR_DATA_DIR", str(BASE_DIR / "data")))
LOGS_DIR = DATA_DIR / "logs"
PYTHON_EXE = Path(os.environ.get("COMICARR_PYTHON_EXE", str(BASE_DIR / "venv" / "Scripts" / "python.exe")))
MYLAR_SCRIPT = BIN_DIR / "Mylar.py"
CONFIG_INI = DATA_DIR / "config.ini"
ICON_ICO = COMICARR_DIR / "comicarr.ico"

COMICARR_PORT = int(os.environ.get("COMICARR_PORT", "8090"))
ENGINE_PORT = int(os.environ.get("COMICARR_ENGINE_PORT", "8091"))
MUTEX_NAME = "Local\\ComicarrTrayLauncherSingleInstanceMutex"
CREATE_NO_WINDOW = 0x08000000


def get_comics_dir():
    fallback = os.environ.get("COMICARR_COMICS_DIR", str(Path.home() / "Comics"))
    try:
        cp = configparser.ConfigParser(interpolation=None)
        cp.read(CONFIG_INI, encoding="utf-8")
        dest = cp.get("General", "destination_dir", fallback=fallback).strip()
        return Path(dest or fallback)
    except Exception:
        return Path(fallback)


def get_mylar_apikey():
    try:
        cp = configparser.ConfigParser(interpolation=None)
        cp.read(CONFIG_INI, encoding="utf-8")
        key = cp.get("API", "api_key", fallback="").strip()
        return key if key and key.lower() != "none" else None
    except Exception:
        return None


def http_ok(port, timeout=1.5):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=timeout) as r:
            return r.status < 500
    except Exception:
        return False


def acquire_single_instance():
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if kernel32.GetLastError() == 183:
        return None
    return handle


def create_tray_image():
    if ICON_ICO.exists():
        try:
            return Image.open(ICON_ICO)
        except Exception:
            pass
    img = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([6, 6, 122, 122], radius=24, fill=(229, 57, 53, 255))
    d.rounded_rectangle([28, 26, 98, 96], radius=12, fill=(255, 255, 255, 255))
    d.polygon([(62, 38), (48, 66), (60, 66), (56, 88), (78, 57), (65, 57)], fill=(229, 57, 53, 255))
    return img


def stop_managed_processes():
    apikey = get_mylar_apikey()
    if apikey:
        try:
            urllib.request.urlopen(
                f"http://127.0.0.1:{ENGINE_PORT}/api?apikey={apikey}&cmd=shutdown", timeout=2.5
            ).read()
            time.sleep(0.8)
        except Exception:
            pass

    ps_cmd = (
        "Get-CimInstance Win32_Process | Where-Object { "
        "$_.Name -in @('python.exe','pythonw.exe') -and $_.CommandLine -and ("
        "$_.CommandLine -like '*C:\\ProgramData\\Mylar3\\bin\\Mylar.py*' -or "
        "$_.CommandLine -like '*server:app*--port*8090*'"
        ") } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            creationflags=CREATE_NO_WINDOW,
            timeout=10,
            check=False,
        )
    except Exception:
        pass


class ComicarrTrayApp:
    def __init__(self, open_browser_on_start=True):
        self.open_browser_on_start = open_browser_on_start
        self.stop_event = threading.Event()
        self.restart_event = threading.Event()
        self.engine_proc = None
        self.ui_proc = None
        self.engine_log = None
        self.ui_log = None
        self.icon = None
        self.lock = threading.Lock()

    def _spawn_engine(self):
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        if self.engine_log:
            try:
                self.engine_log.close()
            except Exception:
                pass
        self.engine_log = open(LOGS_DIR / "mylar_engine.log", "a", encoding="utf-8", errors="replace")
        self.engine_log.write(f"\n--- Starting Mylar3 Engine (:{ENGINE_PORT}) at {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
        self.engine_log.flush()
        self.engine_proc = subprocess.Popen(
            [str(PYTHON_EXE), str(MYLAR_SCRIPT), "--nolaunch", "--datadir", str(DATA_DIR), "--port", str(ENGINE_PORT)],
            cwd=str(BIN_DIR),
            stdout=self.engine_log,
            stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW,
        )

    def _spawn_ui(self):
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        if self.ui_log:
            try:
                self.ui_log.close()
            except Exception:
                pass
        self.ui_log = open(LOGS_DIR / "comicarr_ui.log", "a", encoding="utf-8", errors="replace")
        self.ui_log.write(f"\n--- Starting Comicarr Web Suite (:{COMICARR_PORT}) at {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
        self.ui_log.flush()
        self.ui_proc = subprocess.Popen(
            [str(PYTHON_EXE), "-m", "uvicorn", "server:app", "--host", "0.0.0.0", "--port", str(COMICARR_PORT), "--log-level", "warning"],
            cwd=str(COMICARR_DIR),
            stdout=self.ui_log,
            stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW,
        )

    def _supervisor_loop(self):
        with self.lock:
            if not http_ok(ENGINE_PORT):
                self._spawn_engine()
            if not http_ok(COMICARR_PORT):
                self._spawn_ui()

        if self.open_browser_on_start:
            for _ in range(40):
                if self.stop_event.is_set():
                    return
                if http_ok(COMICARR_PORT, timeout=1.0):
                    webbrowser.open(f"http://localhost:{COMICARR_PORT}")
                    break
                time.sleep(0.5)

        while not self.stop_event.is_set():
            if self.restart_event.is_set():
                self.restart_event.clear()
                with self.lock:
                    stop_managed_processes()
                    time.sleep(1.2)
                    if not self.stop_event.is_set():
                        self._spawn_engine()
                        self._spawn_ui()
                continue

            # Keep Mylar3 engine healthy (accounting for internal os.execv restarts)
            if self.engine_proc is not None and self.engine_proc.poll() is not None:
                time.sleep(2.5)
                if not self.stop_event.is_set() and not self.restart_event.is_set():
                    if http_ok(ENGINE_PORT):
                        self.engine_proc = None
                    else:
                        with self.lock:
                            self._spawn_engine()
            elif self.engine_proc is None and not http_ok(ENGINE_PORT):
                time.sleep(2.5)
                if not self.stop_event.is_set() and not http_ok(ENGINE_PORT):
                    with self.lock:
                        self._spawn_engine()

            # Keep Comicarr FastAPI UI healthy
            if self.ui_proc is not None and self.ui_proc.poll() is not None:
                time.sleep(2.0)
                if not self.stop_event.is_set() and not self.restart_event.is_set() and not http_ok(COMICARR_PORT):
                    with self.lock:
                        self._spawn_ui()

            self.stop_event.wait(2.5)

    def on_open_ui(self, icon=None, item=None):
        webbrowser.open(f"http://localhost:{COMICARR_PORT}")

    def on_open_classic(self, icon=None, item=None):
        webbrowser.open(f"http://localhost:{ENGINE_PORT}")

    def on_restart(self, icon=None, item=None):
        self.restart_event.set()

    def on_open_comics(self, icon=None, item=None):
        comics_dir = get_comics_dir()
        comics_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(comics_dir))

    def on_open_data(self, icon=None, item=None):
        os.startfile(str(DATA_DIR))

    def on_open_logs(self, icon=None, item=None):
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(str(LOGS_DIR))

    def on_exit(self, icon=None, item=None):
        self.stop_event.set()
        threading.Thread(target=self._shutdown_and_quit, daemon=True).start()

    def _shutdown_and_quit(self):
        with self.lock:
            stop_managed_processes()
            for fp in (self.engine_log, self.ui_log):
                if fp:
                    try:
                        fp.close()
                    except Exception:
                        pass
        if self.icon:
            self.icon.stop()

    def run(self):
        threading.Thread(target=self._supervisor_loop, daemon=True).start()
        img = create_tray_image()
        menu = pystray.Menu(
            pystray.MenuItem("Open Comicarr Web UI", self.on_open_ui, default=True),
            pystray.MenuItem("Open Classic Mylar3 Engine", self.on_open_classic),
            pystray.MenuItem("Restart Comicarr", self.on_restart),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Open Comics Folder", self.on_open_comics),
            pystray.MenuItem("Open Data Folder", self.on_open_data),
            pystray.MenuItem("Open Logs Folder", self.on_open_logs),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Exit", self.on_exit),
        )
        self.icon = pystray.Icon("Comicarr", img, f"Comicarr (http://localhost:{COMICARR_PORT})", menu)
        self.icon.run()


def main():
    args = [a.lower() for a in sys.argv[1:]]
    no_browser = any(a in ("/nobrowser", "--nobrowser", "-nobrowser") for a in args)

    mutex = acquire_single_instance()
    if mutex is None:
        if not no_browser:
            webbrowser.open(f"http://localhost:{COMICARR_PORT}")
        return

    ComicarrTrayApp(open_browser_on_start=not no_browser).run()


if __name__ == "__main__":
    main()
