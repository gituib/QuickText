"""搜索排序与使用习惯加权。

频次取对数增长并封顶，最近使用按 14 天半衰期连续衰减；
两者结合后最高 87 分，不会盖过精确/前缀匹配的基础分。
"""
import math
import time

_HALF_LIFE_DAYS = 14.0
_MAX_DAYS = 90.0
_FREQ_FACTOR = 14.0
_FREQ_CAP = 60.0
_RECENCY_CAP = 60.0
_FREQ_RATIO = 0.45


def smart_weight(entry, now=None):
    """返回 0..87 的排序加权：最近高频项最高，长期未用项趋近于零。"""
    count = int(entry.get("useCount") or 0)
    last = int(entry.get("lastUsed") or 0)
    if count <= 0 and last <= 0:
        return 0.0
    freq = min(math.log1p(max(0, count)) * _FREQ_FACTOR, _FREQ_CAP) * _FREQ_RATIO
    if last <= 0:
        return freq
    days = max(0.0, ((now or time.time()) - last) / 86400.0)
    recency = 0.0 if days > _MAX_DAYS else _RECENCY_CAP * (0.5 ** (days / _HALF_LIFE_DAYS))
    return freq + recency
