"""应用入口。"""
import ctypes
import sys

from PySide6.QtGui import QFont, QIcon
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from . import winapi as W
from .app import AppController, IPC_NAME

_INSTANCE_HANDLE = None


def _acquire_single_instance():
    """用命名互斥量保证只运行一个实例（进程退出后自动释放）。"""
    global _INSTANCE_HANDLE
    if sys.platform != "win32":
        return True
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        _INSTANCE_HANDLE = kernel32.CreateMutexW(None, False,
                                                 r"Local\QuickText.SingleInstance")
        if not _INSTANCE_HANDLE:
            return True
        return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return True


def _signal_existing_instance():
    """唤醒已在运行的实例，把主窗口带到前台。"""
    sock = QLocalSocket()
    sock.connectToServer(IPC_NAME)
    if sock.waitForConnected(600):
        sock.write(b"show")
        sock.flush()
        sock.waitForBytesWritten(600)
        sock.disconnectFromServer()


def _install_app_font(app):
    """统一应用字体与渲染策略。

    Windows 上的中文发虚有两个常见来源，这里一并规避：
    1. Microsoft YaHei UI 只有 Regular / Light / Bold 三个真实字重。若请求 600 之类的
       中间字重，Qt 会合成加粗（笔画人为外扩），小字号下尤其毛糙。故一律落到 400/700。
    2. 关闭字体替换与合成，保证最终用的是系统里真实存在的字形，而不是被替换成
       度量不一致的字体——替换字体在小字号上更容易糊。
    """
    font = QFont("Microsoft YaHei UI", 10)
    font.setStyleHint(QFont.StyleHint.SansSerif)
    font.setWeight(QFont.Weight.Normal)
    # PreferMatch: 只接受真实存在的字体族，避免静默替换；PreferAntialias: 保留灰度抗锯齿
    font.setStyleStrategy(QFont.StyleStrategy.PreferMatch
                          | QFont.StyleStrategy.PreferAntialias)
    font.setHintingPreference(QFont.HintingPreference.PreferDefaultHinting)
    app.setFont(font)


def main():
    if sys.platform == "win32":
        # DPI 感知必须在 QApplication 之前设置，否则 Qt 已按错误度量建好字体缓存
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
    app = QApplication(sys.argv)
    app.setApplicationName(W.APP_NAME)
    app.setApplicationDisplayName(W.APP_TITLE)
    app.setOrganizationName(W.ORG_NAME)
    app.setQuitOnLastWindowClosed(False)
    _install_app_font(app)
    icon = W.app_icon_path()
    if icon:
        app.setWindowIcon(QIcon(icon))

    if not _acquire_single_instance():
        _signal_existing_instance()
        return 0

    try:
        controller = AppController(app)
    except Exception as exc:  # 数据文件损坏等致命错误
        QMessageBox.critical(None, W.APP_TITLE, "启动失败：%s" % exc)
        return 1

    app._controller = controller
    return app.exec()
