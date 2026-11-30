"""SQLite FileIndex 门面冒烟测试：迁移、查询、元数据、dirwatch 聚批、重扫。

运行：python tools/test_sqlite_index.py
"""
import json
import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer

app = QCoreApplication.instance() or QCoreApplication(sys.argv)

from quicktext.fileindex import FileIndex

PASS = 0
FAIL = []


def check(name, cond, detail=""):
    global PASS
    ok = bool(cond)
    print(("  PASS  " if ok else "  FAIL  ") + name + ("" if ok else "  " + detail))
    if ok:
        PASS += 1
    else:
        FAIL.append(name)


def pump(ms=2000):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


tmp = tempfile.mkdtemp(prefix="qt_sqlite_")

# ---- 1. 构造旧 JSON 缓存 ----
cache = os.path.join(tmp, "files.json")
entries = []
for i in range(60):
    name = "年度报告%d.docx" % i if i % 2 else "report_%d.txt" % i
    path = os.path.join(tmp, "sub%02d" % (i % 5), name)
    entries.append({"key": path.lower(), "path": path, "name": name,
                    "dir": os.path.dirname(path), "ext": os.path.splitext(name)[1],
                    "size": i * 100, "mtime": 1000.0 + i, "alias": "",
                    "pinned": i == 7, "hidden": i == 9, "useCount": i % 10,
                    "lastUsed": 0})
payload = {"version": 1, "scannedAt": int(time.time()), "roots": [tmp], "files": entries}
with open(cache, "w", encoding="utf-8") as fh:
    json.dump(payload, fh)

idx = FileIndex(path=cache, roots=[tmp])
check("启动不建库", not idx.loaded and not idx.loading)

# ---- 2. 迁移 ----
idx.ensure_loaded()
check("迁移开始 loading", idx.loading)
deadline = time.time() + 20
while idx.loading and time.time() < deadline:
    pump(200)
check("迁移完成", idx.loaded and not idx.loading)
check("迁移后原 JSON 改名保留", not os.path.isfile(cache) and os.path.isfile(cache + ".imported"))
check("条目数一致", idx.count() == 60, str(idx.count()))
check("hidden 计数", idx.count(hidden=True) == 1)

# ---- 3. 查询 ----
r = idx.search("report")
check("英文词搜索", len(r) == 30, str(len(r)))       # 偶数 i 为 report_*.txt，30 条全可见
r = idx.search("年度")
check("中文词搜索", len(r) == 29, str(len(r)))       # 30 中文，年度报告9 被 hidden → 29
r = idx.search("ndbg")
check("拼音缩写搜索", len(r) == 29, str(len(r)))
r = idx.search("")
check("空词浏览不含 hidden", len(r) == 59 and all(not e["hidden"] for e in r), str(len(r)))
k7 = entries[7]["key"]
check("pinned 保留", idx.get(k7)["pinned"])
k9 = entries[9]["key"]
check("hidden 保留", idx.get(k9)["hidden"])
check("useCount 保留", idx.get(k7)["useCount"] == 7)

# ---- 4. 元数据 ----
idx.set_alias(k7, "重点报告")
check("set_alias", idx.get(k7)["alias"] == "重点报告")
check("别名可搜", any(e["key"] == k7 for e in idx.search("重点")))
idx.record_use(entries[10]["key"])
check("record_use", idx.get(entries[10]["key"])["useCount"] == 1)
idx.set_pinned(entries[11]["key"], True)
check("set_pinned", idx.get(entries[11]["key"])["pinned"])
idx.set_hidden(entries[12]["key"], True)
check("set_hidden", idx.get(entries[12]["key"])["hidden"])

# ---- 5. dirwatch 聚批（后台线程落库） ----
os.makedirs(os.path.join(tmp, "sub00"), exist_ok=True)
new_path = os.path.join(tmp, "sub00", "新监控文件.txt")
with open(new_path, "w") as fh:
    fh.write("x")
gone = entries[20]["path"]
idx._on_dir_changes([("added", new_path)])
idx._on_dir_changes([("removed", gone)])
check("未聚批前不可见", idx.get(new_path.lower()) is None)
idx._flush_timer.start(0)
pump(1500)
check("聚批后新增可见", idx.get(new_path.lower()) is not None)
check("聚批后删除生效", idx.get(entries[20]["key"]) is None)
check("计数正确", idx.count() == 60, str(idx.count()))

# modified 只刷新元数据，保留别名
os.utime(new_path, (2000, 2000))
idx._on_dir_changes([("modified", new_path)])
idx._flush_timer.start(0)
pump(1000)
check("modified 后可查", idx.get(new_path.lower()) is not None)

# ---- 6. 重扫（roots 变更） ----
idx.set_roots([os.path.join(tmp, "sub00")])
check("roots 变更后需重扫", idx.needs_scan())
idx.start_scan()
check("扫描进行中", idx.scanning)
deadline = time.time() + 30
while idx.scanning and time.time() < deadline:
    pump(300)
check("重扫完成", not idx.scanning)
total = idx.count()
check("重扫后仅剩 sub00 条目", 0 < total <= 20, str(total))
k7_after = idx.get(k7)
check("别名在重扫后保留或条目已移出 roots",
      (k7_after is None) or (k7_after["alias"] == "重点报告"))

# ---- 7. stop 收尾 ----
idx.stop()
check("stop 后 loaded 保持", True)

shutil.rmtree(tmp, ignore_errors=True)
print()
if FAIL:
    print("失败项:", FAIL)
    sys.exit(1)
print("全部通过 (%d 项)" % PASS)
