"""FileIndex 性能基准：旧实现（JSON 驻留）与新实现（SQLite）共用同一套测量。

用法：
    python tools/perf_baseline.py                 # 使用安装目录下的真实 files.json
    python tools/perf_baseline.py --impl sqlite   # 测新实现（需 P2 完成后）
    python tools/perf_baseline.py --entries 50000 # 截断条目数做小样本快测

测量项：
    parse       索引载入耗时 / RSS 增量（模拟 ensure_loaded）
    resident    载入完成后进程驻留内存
    payload     全量快照构建耗时（旧实现主线程 _payload；新实现不适用）
    dump        全量写盘耗时与字节数（旧实现 _SaveThread 每 ~15s 一次）
    search_*    空词 / 英文词 / 中文拼音词 / 布尔表达式的端到端延迟
    churn       模拟 dirwatch 连续 10 次变更的累计主线程成本与总落盘字节

输出 JSON 报告（默认 tools/perf_report_<impl>.json），供迁移前后对比。
"""
import argparse
import ctypes
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

DEFAULT_JSON = r"C:/software/QuickText/QuickText/data/files.json"
DEFAULT_DB = os.path.join(ROOT, "build", "perf_files.db")

_K32 = ctypes.windll.kernel32 if sys.platform == "win32" else None


def rss_mb():
    """当前进程工作集（MB）。Windows 用 psapi，其它平台退回 None。"""
    if _K32 is None:
        return 0.0
    class PMC(ctypes.Structure):
        # 必须与 Windows PROCESS_MEMORY_COUNTERS 逐字段对齐（64 位下 72 字节）：
        # DWORD cb + DWORD PageFaultCount + 8 × SIZE_T
        _fields_ = [("cb", ctypes.c_uint32),
                    ("PageFaultCount", ctypes.c_uint32),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t)]
    assert ctypes.sizeof(PMC) == 72, "PMC 结构布局错误"
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    _K32.GetCurrentProcess.restype = ctypes.c_void_p
    handle = _K32.GetCurrentProcess()
    fn = getattr(_K32, "K32GetProcessMemoryInfo", None)  # Win7+ 内核导出，优先
    if fn is None:
        fn = ctypes.windll.psapi.GetProcessMemoryInfo
    fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(PMC), ctypes.c_uint32]
    fn.restype = ctypes.c_bool
    if not fn(handle, ctypes.byref(pmc), pmc.cb):
        return 0.0
    return pmc.WorkingSetSize / 1024.0 / 1024.0


def timed(fn):
    t0 = time.perf_counter()
    out = fn()
    return out, time.perf_counter() - t0


def bench_json(entries_cap):
    """旧实现基线：files.json → FileIndex(dict 驻留)。"""
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance() or QCoreApplication([])
    from quicktext.fileindex import FileIndex

    report = {"impl": "json"}
    idx = FileIndex(path=DEFAULT_JSON)

    before = rss_mb()
    _, dt = timed(idx.load)
    after = rss_mb()
    report["parse"] = {"seconds": round(dt, 2), "rss_delta_mb": round(after - before, 1)}
    report["entries"] = len(idx.files)
    if entries_cap and len(idx.files) > entries_cap:
        idx.files = idx.files[:entries_cap]
        idx._by_key = {e["key"]: e for e in idx.files}
        report["entries"] = len(idx.files)
    report["resident_after_load_mb"] = round(after, 1)

    # 全量快照构建（旧实现里发生在主线程）
    _, dt = timed(lambda: FileIndex._payload(idx))
    report["payload_build_seconds"] = round(dt, 3)

    # 全量写盘：紧凑 JSON（旧实现 _SaveThread 的工作量，GIL 全程被占）
    payload = FileIndex._payload(idx)
    tmp = os.path.join(ROOT, "build", "perf_dump_tmp.json")
    os.makedirs(os.path.dirname(tmp), exist_ok=True)

    def _dump():
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
        return os.path.getsize(tmp)

    size, dt = timed(_dump)
    report["full_dump"] = {"seconds": round(dt, 2), "bytes": size}
    os.remove(tmp)

    # 搜索延迟（与真实使用一致：limit=60）
    def _search_ms(kw):
        _, dt = timed(lambda: idx.search(kw, limit=60))
        return round(dt * 1000, 1)

    report["search_ms"] = {
        "empty": _search_ms(""),
        "english": _search_ms("report"),
        "pinyin": _search_ms("sj"),
        "boolean": _search_ms("报告 !pdf ext:docx"),
    }

    # 模拟 dirwatch 增量：10 次「新增一个文件」触发 10 次保存链
    probe = idx.files[0] if idx.files else None
    if probe:
        fake = os.path.dirname(probe["path"]) + os.sep + "__perf_new__.txt"

        def _churn_once():
            idx._on_dir_changes([("added", fake)])
            idx.save()   # 同步等待：含 _payload 构建 + 内联写盘（近似主线程成本上界）

        # save 会调度后台线程，这里用 flush 等待保证计量完整
        def _churn_round():
            for i in range(10):
                idx._on_dir_changes([("added", fake)])
                idx.files.pop()
                idx._by_key.pop(fake.lower(), None)
                idx.scannedAt = int(time.time())
                FileIndex._payload(idx)   # 每次变更后的主线程 payload 成本

        _, dt = timed(_churn_round)
        report["churn_10x_payload_seconds"] = round(dt, 3)

    report["resident_final_mb"] = round(rss_mb(), 1)
    return report


def bench_sqlite(entries_cap):
    """新实现基线：files.db → FileIndex(SQLite 门面)。P2 完成后启用。"""
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance() or QCoreApplication([])
    from quicktext.fileindex import FileIndex

    report = {"impl": "sqlite"}
    db_path = DEFAULT_DB
    if not os.path.isfile(db_path):
        raise SystemExit("未找到 %s，请先运行 tools/perf_migrate.py 生成测试库" % db_path)
    idx = FileIndex(path=db_path)

    before = rss_mb()
    _, dt = timed(idx.ensure_loaded)
    after = rss_mb()
    report["open_seconds"] = round(dt, 3)
    report["rss_delta_mb"] = round(after - before, 1)
    report["entries"] = idx.count() if hasattr(idx, "count") else len(idx.visible_files())
    report["resident_after_load_mb"] = round(after, 1)

    def _search_ms(kw):
        _, dt = timed(lambda: idx.search(kw, limit=60))
        return round(dt * 1000, 1)

    report["search_ms"] = {
        "empty": _search_ms(""),
        "english": _search_ms("report"),
        "pinyin": _search_ms("sj"),
        "boolean": _search_ms("报告 !pdf ext:docx"),
    }

    # 增量写入成本：100 次「dirwatch 新增」聚批提交后的总落盘与耗时
    probe_row = idx.search("report", limit=1)
    if probe_row:
        d = os.path.dirname(probe_row[0]["path"])
        fake = d + os.sep + "__perf_new__.txt"

        def _churn():
            for i in range(100):
                idx._on_dir_changes([("added", fake)])
        _, dt = timed(_churn)
        report["churn_100x_seconds"] = round(dt, 3)
        idx.flush()
        report["db_size_mb"] = round(os.path.getsize(db_path) / 1048576.0, 1)

    report["resident_final_mb"] = round(rss_mb(), 1)
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--impl", choices=["json", "sqlite"], default="json")
    ap.add_argument("--entries", type=int, default=0, help="截断条目数（0=全量）")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    fn = bench_sqlite if args.impl == "sqlite" else bench_json
    report = fn(args.entries)
    out = args.out or os.path.join(ROOT, "tools", "perf_report_%s.json" % args.impl)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print("\n报告已写入", out)


if __name__ == "__main__":
    main()
