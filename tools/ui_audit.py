"""渲染图定量检查：统计主色块面积、空白带、行位置，辅助判断布局问题。

用法： python tools/ui_audit.py <图片路径> [...]
输出：尺寸、顶部/左侧区域的主色分布、若干横向扫描线上的色块分段（推断控件边界）。
"""
import sys
from collections import Counter

from PySide6.QtGui import QImage


def load(path):
    img = QImage(path)
    if img.isNull():
        raise SystemExit("无法读取 %s" % path)
    if img.format() != QImage.Format_RGB32:
        img = img.convertToFormat(QImage.Format_RGB32)
    return img


def px(img, x, y):
    return (img.pixel(x, y) >> 16 & 0xFF, img.pixel(x, y) >> 8 & 0xFF, img.pixel(x, y) & 0xFF)


def hexs(c):
    return "#%02X%02X%02X" % c


def audit(path, rows=None, cols=None):
    img = load(path)
    w, h = img.width(), img.height()
    print("=" * 70)
    print("%s  %dx%d" % (path, w, h))

    overall = Counter(px(img, x, y) for y in range(0, h, 3) for x in range(0, w, 3))
    print("前 6 色（采样）：")
    for color, n in overall.most_common(6):
        print("   %s  %5.1f%%" % (hexs(color), 100.0 * n / sum(overall.values())))

    # 横向扫描线：按颜色变化推断分段
    for y in (rows or [int(h * r) for r in (0.08, 0.16, 0.24, 0.5, 0.92)]):
        runs, last, start = [], None, 0
        for x in range(w):
            c = px(img, x, y)
            if last is None:
                last = c
            elif c != last:
                if x - start >= 3:
                    runs.append((start, x - 1, last))
                last, start = c, x
        if w - start >= 3:
            runs.append((start, w - 1, last))
        big = [r for r in runs if r[1] - r[0] >= 6]
        print("y=%-4d 分段 %d 个：%s" % (
            y, len(runs), " | ".join("%d-%d %s" % (a, b, hexs(c)) for a, b, c in big[:14])))

    # 纵向扫描线：检查左侧留白/内容起点
    for x in (cols or [int(w * c) for c in (0.02, 0.1, 0.5, 0.96)]):
        runs, last, start = [], None, 0
        for y in range(h):
            c = px(img, x, y)
            if last is None:
                last = c
            elif c != last:
                if y - start >= 4:
                    runs.append((start, y - 1, last))
                last, start = c, y
        if h - start >= 4:
            runs.append((start, h - 1, last))
        print("x=%-4d 分段 %d 个：%s" % (
            x, len(runs), " | ".join("%d-%d %s" % (a, b, hexs(c)) for a, b, c in runs[:16])))


if __name__ == "__main__":
    for p in sys.argv[1:]:
        audit(p)
