"""速搜窗口反复开合回归测试：关窗时搜索线程仍在运行，不得拖垮进程。

历史 bug：_SearchWorker 以 LauncherDialog 为父对象，关窗 deleteLater 时
线程还在跑 → Qt 在 QThread 析构里 qFatal("QThread: Destroyed while thread
is still running") → 整个进程无声退出（托盘图标消失、无 WER 崩溃报告）。
修法：closeEvent 把仍在运行的 worker 摘出父子关系，由 finished 信号回收。
"""
import gc
import os
import shutil
import sys
import tempfile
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


def _wait_thread(app, getter, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline and getter() is not None:
        app.processEvents()
        time.sleep(0.002)
    return getter() is None


def test_fileindex_threads(app):
    """高频扫描/聚批/监听重启：旧版在自定义信号回调里删线程，长跑会 qFatal。"""
    from quicktext.filedb import FileDB
    from quicktext.fileindex import FileIndex, _live_threads, _orphan_threads

    tmp = tempfile.mkdtemp(prefix="qt_thread_life_")
    try:
        target = os.path.join(tmp, "target.txt")
        with open(target, "w", encoding="utf-8") as fh:
            fh.write("x")
        idx = FileIndex(path=os.path.join(tmp, "files.db"), roots=[tmp])
        idx._ready = True
        idx._db = FileDB(idx.db_path)

        for i in range(120):
            action = "added" if i % 2 == 0 else "removed"
            idx._pending_changes.append((action, target))
            idx._flush_changes()
            assert _wait_thread(app, lambda: idx._flush_thread), "聚批线程未回收"
            if i % 10 == 0:
                gc.collect()
        print("PASS: 120 轮聚批写库，线程均正常回收")

        for i in range(20):
            assert idx.start_scan([tmp]), "扫描线程应启动"
            assert _wait_thread(app, lambda: idx._scan_thread), "扫描线程未回收"
            gc.collect()
        assert not idx.scanning, "扫描状态未复位"
        print("PASS: 20 轮全量扫描，线程均正常回收")

        a = os.path.join(tmp, "watch_a")
        b = os.path.join(tmp, "watch_b")
        os.makedirs(a, exist_ok=True)
        os.makedirs(b, exist_ok=True)
        idx.set_roots([a])
        idx.start_watch()
        first = idx._watcher
        for i in range(10):
            idx.set_roots([b if i % 2 else a])
            idx.start_watch()
            assert idx._watcher is not first or i == 0
            first = idx._watcher
            gc.collect()
        idx.stop()
        app.processEvents()
        gc.collect()
        assert not _orphan_threads, "孤儿线程未清空"
        assert not any(t.isRunning() for t in _live_threads), "仍有运行中的线程被保留"
        print("PASS: 10 轮监听重启与退出收尾，无运行中线程残留")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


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

    test_fileindex_threads(app)


if __name__ == "__main__":
    main()
