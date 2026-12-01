"""应用入口。"""
import ctypes
import os
import sys
import time
import traceback

from PySide6.QtCore import qInstallMessageHandler, QtMsgType
from PySide6.QtGui import QFont, QIcon
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from . import winapi as W
from .app import AppController, IPC_NAME

_INSTANCE_HANDLE = None


def _crash_log_path():
    """崩溃日志写到配置目录，与数据文件同级，便于用户找到。"""
    try:
        d = W.config_dir()
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, "crash.log")
    except Exception:
        return os.path.join(os.path.expanduser("~"), "QuickText_crash.log")


def _write_crash(source, text):
    """追加一条崩溃/警告记录，带时间戳。"""
    try:
        with open(_crash_log_path(), "a", encoding="utf-8") as f:
            f.write("\n%s [%s]\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), source))
            f.write(text)
            f.write("\n")
    except Exception:
        pass


def _live_thread_report():
    """QThread 致命错误时列出仍存活的线程，便于定位是哪一类线程被提前析构。"""
    import gc
    from PySide6.QtCore import QThread
    lines = []
    seen = set()
    for obj in gc.get_objects():
        try:
            if not isinstance(obj, QThread) or id(obj) in seen:
                continue
            seen.add(id(obj))
            lines.append("%s objectName=%r running=%s" % (
                type(obj).__name__, obj.objectName(), obj.isRunning()))
        except Exception:
            continue
    return "\n".join(lines) or "(无存活 QThread 对象)"


def _install_crash_handlers():
    """安装三层崩溃捕获：sys.excepthook + Qt 消息处理器 + QApplication aboutToQuit。

    程序打包后 console=False，未捕获异常和 qFatal 都会静默退出。
    这里把它们全部落盘到 crash.log，方便定位退出原因。
    """
    # 1. Python 层未捕获异常
    def _excepthook(exc_type, exc_value, exc_tb):
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        _write_crash("excepthook", text)
        # 仍然调用默认行为（打印到 stderr），保持开发模式可见
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = _excepthook

    # 2. Qt 层 qFatal / qWarning / qCritical
    def _msg_handler(msg_type, context, message):
        labels = {
            QtMsgType.QtDebugMsg: "QtDebug",
            QtMsgType.QtInfoMsg: "QtInfo",
            QtMsgType.QtWarningMsg: "QtWarning",
            QtMsgType.QtCriticalMsg: "QtCritical",
            QtMsgType.QtFatalMsg: "QtFatal",
        }
        label = labels.get(msg_type, "QtUnknown")
        # qFatal 默认会 abort 进程；全部记录但只对严重级别落盘
        if msg_type in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg,
                        QtMsgType.QtFatalMsg):
            _write_crash(label, message)
        # Fatal 消息也写入后再走默认行为（abort）
        if msg_type == QtMsgType.QtFatalMsg:
            _write_crash("QtFatal-abort", "进程即将终止")
            if "QThread" in message:
                _write_crash("QThread-alive", _live_thread_report())

    qInstallMessageHandler(_msg_handler)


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
    # 崩溃日志必须在最早阶段安装：QApplication 构造前就能捕获部分 Qt 警告
    _install_crash_handlers()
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

    # 3. 记录退出时机：aboutToQuit 在事件循环结束、进程退出前触发
    def _on_quit():
        import threading
        threads = threading.enumerate()
        info = "退出时存活线程: %s\n进程 PID: %d" % (
            ", ".join(t.name for t in threads), os.getpid())
        _write_crash("aboutToQuit", info)

    app.aboutToQuit.connect(_on_quit)

    return app.exec()
