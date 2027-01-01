import atexit
import multiprocessing
import os
import shutil
import sys
import threading
import time
import traceback

_UI_PATH = os.path.dirname(os.path.abspath(__file__))
if _UI_PATH not in sys.path:
    sys.path.append(_UI_PATH)
_PROJECT_ROOT = os.path.abspath(os.path.join(_UI_PATH, ".."))
if _PROJECT_ROOT not in sys.path:
    sys.path.append(_PROJECT_ROOT)
_APP_PATH = os.path.join(_PROJECT_ROOT, "app")
if _APP_PATH not in sys.path:
    sys.path.append(_APP_PATH)

if __name__ == "__main__":
    # Spawned ASR workers must run their task before the server/GUI entrypoint.
    multiprocessing.freeze_support()


_SINGLE_INSTANCE_HANDLE = None
_PROCESS_JOB_HANDLE = None


def _manage_child_processes() -> bool:
    """Keep workers and FFmpeg processes tied to the Windows GUI process lifetime."""
    global _PROCESS_JOB_HANDLE
    if os.name != "nt" or _PROCESS_JOB_HANDLE is not None:
        return True

    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimits),
            ("IoInfo", ctypes.c_ulonglong * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.CreateJobObjectW(None, None)
    if not handle:
        return False
    limits = ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not kernel32.SetInformationJobObject(handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)) or not kernel32.AssignProcessToJobObject(handle, kernel32.GetCurrentProcess()):
        kernel32.CloseHandle(handle)
        return False
    # Do not pass the handle to children; Windows closes this last handle on GUI exit.
    _PROCESS_JOB_HANDLE = handle
    return True


def _acquire_single_instance() -> bool:
    """Allow only one GUI process (worker-server children are exempt)."""
    global _SINGLE_INSTANCE_HANDLE
    if os.name != "nt":
        return True
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.GetLastError.restype = wintypes.DWORD
        # A stable name makes separate launches of the packaged EXE share the
        # same kernel mutex, while avoiding the Global namespace's permission
        # requirements on locked-down Windows accounts.
        name = "Local\\CapCap.SingleInstance"
        handle = kernel32.CreateMutexW(None, False, name)
        if not handle:
            return True
        _SINGLE_INSTANCE_HANDLE = handle
        return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
    except Exception:
        # A mutex failure should never prevent the application from starting.
        return True

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtWidgets import QApplication

# Keep the worker entrypoint before the GUI import.  In a windowed PyInstaller
# build importing main_window first can initialize Qt/UI resources and hide the
# actual worker startup error before the remote API server is reached.
if __name__ == "__main__" and ("--queue-worker" in sys.argv or os.getenv("CAPCAP_RUN_QUEUE_WORKER") == "1"):
    from queue_worker import main as queue_worker_main
    queue_worker_main()
    raise SystemExit(0)

if __name__ == "__main__" and ("--worker-server" in sys.argv or os.getenv("CAPCAP_RUN_REMOTE_API_SERVER") == "1"):
    from remote_api_server import main as remote_api_server_main

    remote_api_server_main()
    raise SystemExit(0)

def _set_windows_app_user_model_id():
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("notepower2k1.CapCap.App")
        except Exception:
            pass


if __name__ == "__main__":
    _set_windows_app_user_model_id()
    if not _acquire_single_instance():
        raise SystemExit(0)
    if not _manage_child_processes():
        print("[Cleanup] Windows could not enable automatic child-process cleanup.", file=sys.stderr)

from utils.display_utils import apply_application_dark_theme

__all__ = ["VideoTranslatorGUI"]


def __getattr__(name: str):
    if name == "VideoTranslatorGUI":
        try:
            from ui.main_window import VideoTranslatorGUI
        except ImportError:
            from main_window import VideoTranslatorGUI
        return VideoTranslatorGUI
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class _RuntimeLogCollector:
    """Tee terminal output into the GUI once its log panel is available."""

    def __init__(self):
        self._pending = []
        self._window = None
        self._file_path = ""
        self._file_lock = threading.Lock()
        self._file_handle = None
        self._file_buffer = []
        self._last_flush_ts = time.monotonic()
        # A windowed PyInstaller build has no terminal. Keep a small
        # session log beside the executable so startup failures are not
        # silently lost before the in-app Logs panel is available.
        try:
            from runtime_paths import workspace_root
            root = workspace_root()
            log_dir = os.path.join(root, "temp")
            os.makedirs(log_dir, exist_ok=True)
            self._file_path = os.path.join(log_dir, "capcap_runtime.log")
            self._file_handle = open(self._file_path, "w", encoding="utf-8")
            self._file_handle.write("[CapCap] Runtime log started.\n")
            self._file_handle.flush()
            atexit.register(self.close)
        except OSError:
            self._file_path = ""
            self._file_handle = None

    def flush_file(self, *, force: bool = True) -> None:
        with self._file_lock:
            if not self._file_buffer or self._file_handle is None:
                return
            try:
                self._file_handle.write("".join(self._file_buffer))
                self._file_buffer.clear()
                if force or (time.monotonic() - self._last_flush_ts) >= 0.25:
                    self._file_handle.flush()
                    self._last_flush_ts = time.monotonic()
            except OSError:
                pass

    def close(self) -> None:
        with self._file_lock:
            if self._file_handle is not None:
                try:
                    if self._file_buffer:
                        self._file_handle.write("".join(self._file_buffer))
                        self._file_buffer.clear()
                    self._file_handle.flush()
                except OSError:
                    pass
                try:
                    self._file_handle.close()
                except OSError:
                    pass
                self._file_handle = None

    def add(self, message: str) -> None:
        text = str(message or "").strip()
        if not text:
            return
        if getattr(self, "_file_handle", None) is not None:
            with self._file_lock:
                if self._file_handle is not None:
                    try:
                        self._file_buffer.append(text + "\n")
                        if len(self._file_buffer) >= 32 or (time.monotonic() - self._last_flush_ts) >= 0.25:
                            self._file_handle.write("".join(self._file_buffer))
                            self._file_buffer.clear()
                            self._file_handle.flush()
                            self._last_flush_ts = time.monotonic()
                    except OSError:
                        pass
        elif getattr(self, "_file_path", ""):
            try:
                with open(self._file_path, "a", encoding="utf-8") as handle:
                    handle.write(text + "\n")
            except OSError:
                pass
        if self._window is None:
            self._pending.append(text)
            self._pending = self._pending[-10000:]
            return
        self._window.runtime_log_received.emit(text)

    def attach(self, window) -> None:
        self._window = window
        for message in self._pending:
            window.runtime_log_received.emit(message)
        self._pending.clear()


class _LogTee:
    def __init__(self, stream, collector):
        self._stream = stream
        self._collector = collector
        self._partial = ""
        self._lock = threading.Lock()

    def write(self, data):
        text = str(data or "")
        if self._stream is not None:
            try:
                self._stream.write(text)
            except Exception:
                # Windowed PyInstaller builds may expose stdout/stderr as
                # None or as an already-closed stream. Runtime logs should
                # still reach the in-app collector in that case.
                pass
        completed_lines = []
        with self._lock:
            self._partial += text
            lines = self._partial.splitlines(keepends=True)
            self._partial = ""
            for line in lines:
                if line.endswith(("\n", "\r")):
                    completed_lines.append(line.rstrip())
                else:
                    self._partial = line
        for line in completed_lines:
            self._collector.add(line)
        return len(text)

    def flush(self):
        if self._stream is not None:
            try:
                self._stream.flush()
            except Exception:
                pass
        with self._lock:
            pending = self._partial
            self._partial = ""
        if pending:
            self._collector.add(pending)

    def isatty(self):
        return bool(self._stream is not None and getattr(self._stream, "isatty", lambda: False)())

    def fileno(self):
        if self._stream is None:
            raise OSError("No console stream is attached")
        return self._stream.fileno()

    def __getattr__(self, name):
        return getattr(self._stream, name)


def _capture_runtime_output():
    collector = _RuntimeLogCollector()
    sys.stdout = _LogTee(sys.stdout, collector)
    sys.stderr = _LogTee(sys.stderr, collector)

    original_thread_hook = getattr(threading, "excepthook", None)
    if original_thread_hook is not None:
        def _thread_exception_hook(args):
            collector.add(f"[Unhandled Thread Error] {args.exc_type.__name__}: {args.exc_value}")
            original_thread_hook(args)
        threading.excepthook = _thread_exception_hook
    return collector




def _app_root() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _bootstrap_env(app_root: str) -> None:
    from runtime_paths import workspace_root
    env_dir = workspace_root()
    env_path = os.path.join(env_dir, ".env")
    env_example_path = os.path.join(app_root, ".env_example")

    if not os.path.exists(env_path) and os.path.exists(env_example_path):
        try:
            shutil.copyfile(env_example_path, env_path)
        except OSError:
            pass

    if not os.path.exists(env_path):
        env_path = os.path.join(app_root, ".env")
        if not os.path.exists(env_path):
            return

    try:
        with open(env_path, "r", encoding="utf-8") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                if not key:
                    continue
                os.environ.setdefault(key, value.strip())
    except OSError:
        pass


try:
    from i18n import t
except ImportError:
    from ui.i18n import t


def launch_editor_for_video(target_video: str, runtime_logs=None) -> "VideoTranslatorGUI":
    app_instance = QApplication.instance()
    if app_instance is not None:
        from ui.help import install_help_system
        install_help_system(app_instance)
    from editor_factory import create_editor
    win = create_editor()
    if runtime_logs is not None:
        runtime_logs.attach(win)
    win.load_video_project(target_video)
    return win


if __name__ == "__main__":
    app_root = _app_root()
    _bootstrap_env(app_root)
    os.chdir(app_root)
    runtime_logs = _capture_runtime_output()
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(True)
    from controllers.usage_controller import install_usage_reporting
    install_usage_reporting(app)
    apply_application_dark_theme(app)

    from PySide6.QtGui import QIcon
    from runtime_paths import asset_path
    from utils.display_utils import (
        build_contrasting_window_icon,
        install_dialog_icon_filter,
        install_selection_wheel_guard,
    )

    install_selection_wheel_guard(app)

    app_icon_path = asset_path("capcap.ico")
    if not os.path.exists(app_icon_path):
        app_icon_path = asset_path("capcap.png")
    if os.path.exists(app_icon_path):
        # Set default app window icon to contrasting black for standard light title bar dialogs/windows
        app.setWindowIcon(build_contrasting_window_icon(app_icon_path, is_dark_bg=False))
        # Install global filter ensuring all popups and dialogs automatically display the black icon
        install_dialog_icon_filter(app, app_icon_path)

    from ui.help import install_help_system
    install_help_system(app)

    try:
        from ui.onboarding import run_first_run_welcome_if_needed, run_startup_splash
    except ImportError:
        from onboarding import run_first_run_welcome_if_needed, run_startup_splash

    def _import_canonical(primary: str, fallback: str, fromlist: list[str]):
        try:
            return __import__(primary, fromlist=fromlist)
        except ImportError:
            return __import__(fallback, fromlist=fromlist)

    main_thread_steps = [
        (78, "Loading Launcher...", lambda: _import_canonical("ui.views.launcher", "views.launcher", ["show_launcher"])),
        (90, "Loading Editor engine...", lambda: _import_canonical("ui.main_window", "main_window", ["VideoTranslatorGUI"])),
        (96, "Starting CapCap...", lambda: None),
    ]
    run_startup_splash(app, main_thread_steps=main_thread_steps)

    try:
        from ui.views.launcher import _load_recent_projects, show_launcher, LauncherWindow
    except ImportError:
        from views.launcher import _load_recent_projects, show_launcher, LauncherWindow

    run_first_run_welcome_if_needed(has_recent_projects=bool(_load_recent_projects()))

    video_path = show_launcher(None)
    if not video_path:
        from services.usage_telemetry import client
        client.flush_on_exit()
        os._exit(0)

    LauncherWindow.add_recent(None, video_path)

    window = launch_editor_for_video(video_path, runtime_logs)
    exit_code = app.exec()
    os._exit(exit_code)
