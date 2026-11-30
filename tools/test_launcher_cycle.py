"""速搜窗口反复开合回归测试：关窗时搜索线程仍在运行，不得拖垮进程。

历史 bug：_SearchWorker 以 LauncherDialog 为父对象，关窗 deleteLater 时
线程还在跑 → Qt 在 QThread 析构里 qFatal("QThread: Destroyed while thread
is still running") → 整个进程无声退出（托盘图标消失、无 WER 崩溃报告）。
修法：closeEvent 把仍在运行的 worker 摘出父子关系，由 finished 信号回收。
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from quicktext import launcher as L


class SlowIndex:
    """故意慢的假索引：search 里 sleep，保证关窗瞬间线程必然还在跑。"""

    def __init__(self):
        self.scan_progress = None
        self.loading = False
        self.scanning = False

    def search(self, keyword, limit=20):
        time.sleep(0.6)
        return [{"kind": "file", "key": "k%d" % i, "entry": {
                     "alias": "", "pinned": False, "path": "C:\\x\\f%d.txt" % i,
                     "dir": "C:\\x"},
                 "name": "f%d.txt" % i, "path": "C:\\x\\f%d.txt" % i,
                 "sub": "文件"} for i in range(3)]

    def get(self, key):
        return None

    def hidden_apps(self):
        return []

    def hidden_count(self):
        return 0


class NoIndex(SlowIndex):
    def search(self, keyword, limit=20):
        return []


def main():
    app = QApplication(sys.argv)
    store = type("S", (), {"settings": {}, "schedule_save": lambda self: None})()
    slow_files = SlowIndex()
    live = [0]

    for cycle in range(6):
        dlg = L.LauncherDialog(NoIndex(), slow_files, 1, store=store)
        dlg.show_launcher()
        dlg.search.setText("报告")          # 触发防抖 → 后台线程
        app.processEvents()
        time.sleep(0.05)                     # 让防抖到期、线程开跑
        app.processEvents()
        assert dlg._worker_running, "线程应已启动"
        live.append(dlg._worker)
        dlg.close()                          # 线程仍在跑时关窗（旧版在这里 qFatal）
        app.processEvents()
        # 模拟 app._on_launcher_closed 的销毁路径
        dlg.deleteLater()
        app.processEvents()
        # 等孤儿线程自然结束并被回收
        deadline = time.time() + 3
        while time.time() < deadline and L._orphan_workers:
            app.processEvents()
            time.sleep(0.02)
        if not L._orphan_workers:
            print("cycle %d ok: 关窗时运行中的线程被安全回收" % cycle)

    assert not L._orphan_workers, "孤儿线程未清空：%r" % L._orphan_workers
    print("PASS: 反复开合速搜 6 次，进程存活且无线程泄漏")


if __name__ == "__main__":
    main()
