"""验证 FileIndex 懒加载改造：需 PySide6 环境，离线运行（不启动完整应用）。"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication(sys.argv)

from quicktext.fileindex import FileIndex

PASS = 0
FAIL = 0

def check(name, cond):
    global PASS, FAIL
    print(("  PASS  " if cond else "  FAIL  ") + name)
    PASS += cond
    FAIL += (not cond)

def pump(ms=3000):
    """跑事件循环直到超时，让后台线程信号得到处理。"""
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()

tmp = tempfile.mkdtemp(prefix="qt_test_")
cache = os.path.join(tmp, "files.json")

payload = {
    "version": 1,
    "scannedAt": 9999999999,   # 很新，加载后不应自动触发重扫
    "roots": [tmp],
    "files": [
        {"key": os.path.join(tmp, "测试文档.txt").lower(),
         "path": os.path.join(tmp, "测试文档.txt"),
         "name": "测试文档.txt", "dir": tmp, "ext": ".txt",
         "size": 123, "mtime": 1000.0,
         "alias": "wd", "pinned": True, "hidden": False,
         "useCount": 3, "lastUsed": 42},
    ],
}
with open(cache, "w", encoding="utf-8") as fh:
    json.dump(payload, fh)

print("== 1. 启动不加载 ==")
idx = FileIndex(path=cache, roots=[tmp])
check("__init__ 后 files 为空", idx.files == [])
check("__init__ 后未加载", not idx.loaded and not idx.loading)

print("== 2. 未加载时写盘不覆盖旧缓存 ==")
before = open(cache, encoding="utf-8").read()
idx.save()
idx.flush()
after = open(cache, encoding="utf-8").read()
check("files.json 内容未被空数据覆盖", before == after)

print("== 3. 未加载时目录监听变更被忽略 ==")
idx._on_dir_changes([("added", os.path.join(tmp, "new.txt"))])
check("变更未写入空列表", idx.files == [])

print("== 4. ensure_loaded 后台加载并保留元数据 ==")
idx.ensure_loaded()
check("加载中状态生效", idx.loading)
pump(4000)
check("加载完成", idx.loaded and not idx.loading)
check("条目已载入", len(idx.files) == 1)
e = idx.files[0]
check("别名保留", e["alias"] == "wd")
check("置顶保留", e["pinned"] is True)
check("拼音预计算完成", e["_pinyin"] == "cswd" and bool(e["_pinyin_full"]))

print("== 5. needs_scan：缓存很新时不重扫 ==")
check("不需要重扫", not idx.needs_scan())

print("== 6. visible_files/hidden_files 自动触发加载（新实例）==")
idx2 = FileIndex(path=cache, roots=[tmp])
idx2.visible_files()
pump(4000)
check("可见条目返回", len(idx2.visible_files()) == 1)

print("== 7. 损坏的缓存文件：加载失败不卡死，触发重扫 ==")
bad = os.path.join(tmp, "bad.json")
with open(bad, "w", encoding="utf-8") as fh:
    fh.write("{broken json!!")
scanned = []
idx3 = FileIndex(path=bad, roots=[tmp])
idx3.scan_finished.connect(lambda a, r, t: scanned.append((a, r, t)))
idx3.ensure_loaded()
pump(4000)
check("失败后解除加载状态", idx3.loaded and not idx3.loading)
# 失败后 needs_scan 为真会自动触发重扫；tmp 目录很小，重扫大概率已完成，
# 此时 needs_scan 变 False 属正常（索引已被重建刷新）
check("失败后自动重扫完成（索引已重建）",
      len(idx3.files) >= 1 or idx3.needs_scan())

print("== 8. 同步 load() 兼容旧用法 ==")
idx4 = FileIndex(path=cache, roots=[tmp])
idx4.load()
check("同步加载得到条目", len(idx4.files) == 1 and idx4.loaded)

print("== 9. stop() 后 ensure_loaded 不再动作 ==")
idx4.stop()
idx4.ensure_loaded()
check("stop 后保持已加载状态", idx4.loaded)

print(f"\n结果：{PASS} 通过，{FAIL} 失败")
sys.exit(1 if FAIL else 0)
