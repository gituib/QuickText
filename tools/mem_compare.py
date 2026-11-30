"""对比旧（启动即加载）与新（懒加载）两种模式的进程常驻内存。"""
import ctypes, ctypes.wintypes, os, sys, json, tempfile, time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def rss_mb():
    import psutil
    return psutil.Process().memory_info().rss / 1048576

mode = sys.argv[1]  # old / new

from PySide6.QtWidgets import QApplication
app = QApplication(sys.argv)
t0 = time.perf_counter()
from quicktext.fileindex import FileIndex

tmp = tempfile.mkdtemp(prefix="qt_mem_")
cache = os.path.join(tmp, "files.json")
with open(cache, "w", encoding="utf-8") as fh:
    json.dump({"version": 1, "scannedAt": int(time.time()), "roots": [tmp],
               "files": [{"key": f"d:/虚拟目录/文件{i}.txt".lower(),
                          "path": f"D:/虚拟目录/文件{i}.txt", "name": f"文件{i}.txt",
                          "dir": "D:/虚拟目录", "ext": ".txt", "size": 1, "mtime": 1.0,
                          "alias": "", "pinned": False, "hidden": False,
                          "useCount": 0, "lastUsed": 0} for i in range(50_000)]}, fh)

if mode == "old":
    idx = FileIndex(path=cache, roots=[tmp])
    idx.load()  # 旧版启动时的同步全量加载
    load_time = time.perf_counter() - t0
    n = len(idx.files)
else:
    idx = FileIndex(path=cache, roots=[tmp])  # 新版：启动时什么都不加载
    load_time = time.perf_counter() - t0
    n = len(idx.files)

import py_compile
time.sleep(1)  # 让后台线程（若有）稳定
print(f"mode={mode}  常驻内存={rss_mb():.0f} MB  启动耗时={load_time*1000:.0f} ms  已载条目={n}")
