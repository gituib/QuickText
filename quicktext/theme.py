"""界面样式：统一设计系统（v2 · 纸墨）

theme_index 语义（保持不变，兼容已保存的设置）：
    0 = 暖纸（浅色 · 米白底 + 墨黑主色）
    1 = 湖青（浅色 · 冷灰底 + 青绿主色，默认）
    >=2 = 深色（墨蓝底 + 青绿主色）

设计令牌分四层：底色/表面/边框 → 文本层级 → 主色与状态色 → 尺度（间距/圆角/字号）。
组件样式全部引用令牌，三套主题只换色不改结构。

v2 相对 v1 的变化：
- 显著的对比度修正：浅色的边框、正文、辅助文字重新取值，避免整屏发灰。
- 收敛的尺度系统：字号 11/12/13/15/20/28，圆角 6/8/10/12，间距 4 的倍数。
- 新增令牌：rail（导航条）、canvas（内容底板）、mask（遮罩）、shadow*（浮层投影）。
- 组件骨架重做：顶部命令栏、图标导航条、卡片式列表、分段控件、开关、行内标签。

对外函数：
    build_stylesheet(theme_index, scope)   主窗口 / 对话框 / 选择器 / 悬浮面板
    floating_stylesheet(theme_index)       悬浮面板（合并多段样式）
    card_stylesheet(theme_index)           无边框圆角窗口补充样式
    palette(theme_index)                   供 Python 代码取色的字典
    metrics()                              尺度令牌（与主题无关）
    icon(name, color, size)                生成 svg 图标文件并返回路径
"""
import os
import tempfile

# ---------------------------------------------------------------- 尺度令牌
# 像素值集中在此，QSS 与 Python 共用，避免各处手写魔法数字
METRICS = {
    "radius_sm": 6,
    "radius_md": 8,
    "radius_lg": 10,
    "radius_xl": 12,
    "rail_w": 76,      # 容纳 12px 四字导航项，留出左右余量避免换行
    "sidebar_w": 208,  # 分组侧栏展开宽度，收起时宽度归零
    "rail_item": 44,
    "topbar_h": 60,
    "row_h": 46,
    "control_h": 34,
    "gap": 8,
    "pad": 20,
}


def metrics() -> dict:
    return dict(METRICS)


# ---------------------------------------------------------------- 图标
# Qt 的 QSS url() 不支持 data URI，图标需落地为 svg 文件后引用。
# 图标统一用 24×24 网格、1.7 描边、圆端点的线性风格，避免各处混用表情/字符。
_ASSETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
_TEMP_ASSETS_DIR = os.path.join(tempfile.gettempdir(), "quicktext-assets")

_PATHS = {
    # 名称为语义名；坐标基于 24×24 视图
    "library": "<rect x='3.5' y='4.5' width='17' height='15' rx='3'/>"
               "<path d='M3.5 9.5h17'/><path d='M9 9.5v10'/>",
    "search": "<circle cx='10.5' cy='10.5' r='6.2'/><path d='M15.2 15.2L20 20'/>",
    "panel": "<rect x='3' y='4.5' width='18' height='15' rx='3'/>"
             "<path d='M14.5 4.5v15'/>",
    "settings": "<circle cx='12' cy='12' r='3.1'/>"
                "<path d='M12 3.2v2.1M12 18.7v2.1M4.8 12H2.7M21.3 12h-2.1"
                "M6.9 6.9L5.4 5.4M18.6 18.6l-1.5-1.5M17.1 6.9l1.5-1.5M5.4 18.6l1.5-1.5'/>",
    "pause": "<rect x='8' y='5' width='3' height='14' rx='1.2'/>"
             "<rect x='13' y='5' width='3' height='14' rx='1.2'/>",
    "play": "<path d='M8.5 5.6l10 6.4-10 6.4z'/>",
    "plus": "<path d='M12 5.5v13M5.5 12h13'/>",
    "more": "<circle cx='6' cy='12' r='1.4'/><circle cx='12' cy='12' r='1.4'/>"
            "<circle cx='18' cy='12' r='1.4'/>",
    "eye": "<path d='M2.6 12s3.6-6.4 9.4-6.4S21.4 12 21.4 12s-3.6 6.4-9.4 6.4S2.6 12 2.6 12z'/>"
           "<circle cx='12' cy='12' r='2.9'/>",
    "eye_off": "<path d='M4 4l16 16'/><path d='M9.9 5.9A9.6 9.6 0 0112 5.6"
               "c5.8 0 9.4 6.4 9.4 6.4a17 17 0 01-3 3.7'/>"
               "<path d='M6.2 7.6A16.6 16.6 0 002.6 12s3.6 6.4 9.4 6.4a9.7 9.7 0 003.5-.65'/>",
    "tag": "<path d='M4 4h7.6l8.4 8.4-7.6 7.6L4 11.6z'/><circle cx='8.2' cy='8.2' r='1.3'/>",
    "folder": "<path d='M3.5 7.5a2 2 0 012-2h3.8l2 2.3h7.2a2 2 0 012 2v8.2a2 2 0 01-2 2h-13a2 2 0 01-2-2z'/>",
    "check": "<path d='M5 12.6l4.2 4.1L19 6.9'/>",
    "chevron_down": "<path d='M6 9.5l6 6 6-6'/>",
    "chevron_right": "<path d='M9.5 6l6 6-6 6'/>",
    "panel_left": "<rect x='3' y='4.5' width='18' height='15' rx='3'/>"
                  "<path d='M9.5 4.5v15'/>",
    "grip": "<circle cx='9' cy='7' r='1.25'/><circle cx='15' cy='7' r='1.25'/>"
            "<circle cx='9' cy='12' r='1.25'/><circle cx='15' cy='12' r='1.25'/>"
            "<circle cx='9' cy='17' r='1.25'/><circle cx='15' cy='17' r='1.25'/>",
    "copy": "<rect x='9' y='9' width='11' height='11' rx='2.5'/>"
            "<path d='M15.5 6.6A2.6 2.6 0 0013 4H6.5A2.5 2.5 0 004 6.5V14a2.6 2.6 0 002.6 2.6'/>",
    "trash": "<path d='M4.5 7h15'/><path d='M9.5 7V5.2A1.2 1.2 0 0110.7 4h2.6a1.2 1.2 0 011.2 1.2V7'/>"
             "<path d='M6.5 7l.9 11.1A2 2 0 009.4 20h5.2a2 2 0 002-1.9L17.5 7'/>",
    "edit": "<path d='M4.5 19.5h4l10-10a2.3 2.3 0 10-3.3-3.3l-10 10z'/>"
            "<path d='M14.6 7.6l1.8 1.8'/>",
    "bolt": "<path d='M13.5 3L5 13.6h5.2L10.5 21 19 10.4h-5.2z'/>",
    "keyboard": "<rect x='2.6' y='6.5' width='18.8' height='11' rx='2.5'/>"
                "<path d='M6.5 10h.01M10 10h.01M13.5 10h.01M17 10h.01M8 13.8h8'/>",
    "x": "<path d='M6 6l12 12M18 6L6 18'/>",
    "minus": "<path d='M6 12h12'/>",
    "square": "<rect x='6' y='6' width='12' height='12' rx='2'/>",
    "arrow_left": "<path d='M14.5 6l-6 6 6 6'/>",
    "import": "<path d='M12 4v11'/><path d='M8 11.5l4 4 4-4'/><path d='M4.5 19.5h15'/>",
    "export": "<path d='M12 19V8'/><path d='M8 11.5l4-4 4 4'/><path d='M4.5 4.5h15'/>",
    "shield": "<path d='M12 3.5l7.5 3v6c0 4.4-3.2 7.3-7.5 8.5-4.3-1.2-7.5-4.1-7.5-8.5v-6z'/>",
    "sort": "<path d='M7 4.5v15'/><path d='M4 16.5l3 3 3-3'/><path d='M17 19.5v-15'/>"
            "<path d='M14 7.5l3-3 3 3'/>",
    "filter": "<path d='M3.5 5.5h17l-6.6 7.6v5.3l-3.8 2v-7.3z'/>",
    "clock": "<circle cx='12' cy='12' r='8.2'/><path d='M12 7.6V12l3 1.9'/>",
    "app": "<rect x='3.5' y='3.5' width='7' height='7' rx='2'/>"
           "<rect x='13.5' y='3.5' width='7' height='7' rx='2'/>"
           "<rect x='3.5' y='13.5' width='7' height='7' rx='2'/>"
           "<rect x='13.5' y='13.5' width='7' height='7' rx='2'/>",
    "file": "<path d='M6 3.5h7.2L19 9.3v11.2H6z'/><path d='M13 3.7v5.6h5.7'/>",
    "history": "<path d='M3.8 12a8.2 8.2 0 108.2-8.2'/><path d='M3.8 4.2V12h7.8'/>"
               "<path d='M12 7.8V12l3.1 1.9'/>",
    "enter": "<path d='M19 5.5v6.2a3 3 0 01-3 3H5.5'/><path d='M9 10.5l-4 4 4 4'/>",
    "pin": "<path d='M9 3.5h6l-1 5.2 3.4 3.1H6.6L10 8.7z'/><path d='M12 12.5V20.5'/>",
    "info": "<circle cx='12' cy='12' r='8.4'/><path d='M12 11v5.4'/>"
            "<circle cx='12' cy='7.9' r='.9' fill='CUR' stroke='none'/>",
    "warning": "<path d='M12 4.2l8.4 15H3.6z'/><path d='M12 9.4v4.6'/>"
               "<circle cx='12' cy='16.6' r='.9' fill='CUR' stroke='none'/>",
}


def _svg_icon(name: str, color: str, size: int = 16, stroke: float = 1.7) -> str:
    body = _PATHS.get(name, _PATHS["info"]).replace("CUR", color)
    return ("<svg xmlns='http://www.w3.org/2000/svg' width='%d' height='%d' viewBox='0 0 24 24' "
            "fill='none' stroke='%s' stroke-width='%s' stroke-linecap='round' "
            "stroke-linejoin='round'><g fill='none' stroke='%s'>%s</g></svg>"
            % (size, size, color, stroke, color, body))


def icon(name: str, color: str = "#12292C", size: int = 16, stroke: float = 1.7) -> str:
    """生成图标文件并返回可被 QSS url() / QIcon 使用的路径。按参数缓存，不重复写盘。"""
    tag = "%s-%s-%d-%s" % (name, color.lstrip("#"), size, str(stroke).replace(".", ""))
    body = _svg_icon(name, color, size, stroke)
    for directory in (_ASSETS_DIR, _TEMP_ASSETS_DIR):
        path = os.path.join(directory, "i-%s.svg" % tag)
        try:
            if not os.path.exists(path):
                os.makedirs(directory, exist_ok=True)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(body)
        except OSError:
            continue
        return path.replace("\\", "/")
    return os.path.join(_ASSETS_DIR, "i-%s.svg" % tag).replace("\\", "/")


def _svg_file(name: str, body: str) -> str:
    """兼容旧接口：直接写 svg 文件。"""
    for directory in (_ASSETS_DIR, _TEMP_ASSETS_DIR):
        path = os.path.join(directory, name)
        try:
            if not os.path.exists(path):
                os.makedirs(directory, exist_ok=True)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(body)
        except OSError:
            continue
        return path.replace("\\", "/")
    return os.path.join(_ASSETS_DIR, name).replace("\\", "/")


def _svg_chevron(color="#ffffff") -> str:
    return ("<svg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 12 12'>"
            "<path d='M2 4l4 4 4-4' fill='none' stroke='%s' stroke-width='1.8' "
            "stroke-linecap='round' stroke-linejoin='round'/></svg>" % color)


def _svg_check(color="#ffffff") -> str:
    return ("<svg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 12 12'>"
            "<path d='M2.5 6.2l2.3 2.3 4.7-5' fill='none' stroke='%s' stroke-width='1.9' "
            "stroke-linecap='round' stroke-linejoin='round'/></svg>" % color)


def _svg_search(color="#6A8185", inset=0) -> str:
    # Qt 的 QSS 不支持 background-position 的三值语法，也无法用 px 定位，
    # 因此把左侧留白直接画进 svg，配合 `left center` 得到稳定的内缩距离。
    size = 16 + inset
    return ("<svg xmlns='http://www.w3.org/2000/svg' width='%d' height='16' "
            "viewBox='0 0 %d 16'><g transform='translate(%d 0)'>"
            "<circle cx='7' cy='7' r='4.6' fill='none' stroke='%s' stroke-width='1.7'/>"
            "<path d='M10.6 10.6L14 14' fill='none' stroke='%s' stroke-width='1.7' "
            "stroke-linecap='round'/></g></svg>" % (size, size, inset, color, color))


# ---------------------------------------------------------------- 色板
# 湖青（默认）：冷灰底 + 白卡片 + 青绿主色。
# 对比度：正文 #10232A 对白 15.8:1；辅助文字 #5B7175 对白 5.4:1；边框 #D9E4E4 可辨但不抢。
LIGHT = {
    "primary": "#0E8C82",
    "primary_hover": "#0B7A72",
    "primary_pressed": "#095F59",
    "primary_soft": "#E4F4F2",
    "on_primary": "#FFFFFF",
    "accent": "#C2410C",
    "accent_hover": "#9A3412",
    "bg": "#F1F4F4",
    "canvas": "#F1F4F4",
    "surface": "#FFFFFF",
    "surface_alt": "#F7FAFA",
    "muted": "#EBF0F0",
    "muted_text": "#5B7175",
    "text": "#10232A",
    "text_soft": "#31484D",
    "border": "#DCE6E6",
    "border_strong": "#C2D3D3",
    "selected": "#E4F4F2",
    "selected_text": "#0A4B45",
    "row_hover": "#F2F8F8",
    "header_bg": "#FBFDFD",
    "header_text": "#5B7175",
    "scroll": "#CBD8D8",
    "scroll_hover": "#A7BAB9",
    "disabled": "#9AACAC",
    "danger": "#B42318",
    "danger_hover": "#DC2626",
    "danger_pressed": "#912018",
    "success": "#0E8C82",
    "warn": "#B45309",
    "check": "#FFFFFF",
    "chevron": "#5B7175",
    "pressed_bg": "#E2EFEE",
    "dialog_title_bg": "#FFFFFF",
    "dialog_title_text": "#10232A",
    "title_action_bg": "rgba(14,140,130,0.09)",
    "title_action_hover": "rgba(14,140,130,0.16)",
    "title_action_checked": "rgba(14,140,130,0.24)",
    "title_action_text": "#0A6E66",
    "hover_tint": "#F1F8F7",
    "sidebar": "#FFFFFF",
    "rail": "#0E2C2B",
    "rail_text": "#C9DEDA",
    "rail_text_hover": "#FFFFFF",
    "rail_hover": "rgba(255,255,255,0.10)",
    "rail_active": "#0E8C82",
    "rail_active_text": "#FFFFFF",
    "nav_text": "#4E6468",
    "nav_hover": "#EDF5F4",
    "nav_active": "#E4F4F2",
    "nav_active_text": "#0A4B45",
    "nav_section": "#5C7377",
    "brand_mark_bg": "#0E8C82",
    "brand_mark_text": "#FFFFFF",
    "chip_bg": "#EAF6F4",
    "chip_text": "#0B6B63",
    "chip_border": "#D3EBE8",
    "tag_bg": "#F2F6F6",
    "tag_text": "#4E6468",
    "mask": "rgba(16,35,42,0.06)",
    "shadow": "rgba(16,35,42,0.16)",
    "guide": "#B8C9C9",
    "keycap_bg": "#F4F8F8",
    "keycap_border": "#D3E0E0",
    "keycap_text": "#31484D",
    "focus_ring": "#0E8C82",
    "stripe": "#E4F4F2",
}

# 暖纸：米白底 + 墨黑主色 + 朱砂强调，阅读更松弛。
PAPER = dict(LIGHT)
PAPER.update({
    "primary": "#2B2B29",
    "primary_hover": "#3F3F3B",
    "primary_pressed": "#171716",
    "primary_soft": "#EFEDE6",
    "on_primary": "#FBF9F4",
    "accent": "#B4462A",
    "accent_hover": "#94381F",
    "bg": "#F4F1EA",
    "canvas": "#F4F1EA",
    "surface": "#FFFDF8",
    "surface_alt": "#F8F5EE",
    "muted": "#EDE9E0",
    "muted_text": "#6B6259",
    "text": "#211F1B",
    "text_soft": "#443F37",
    "border": "#E2DCD0",
    "border_strong": "#CCC3B3",
    "selected": "#EAE5D9",
    "selected_text": "#211F1B",
    "row_hover": "#F8F5EE",
    "header_bg": "#FFFDF8",
    "header_text": "#6B6259",
    "scroll": "#D2CBBD",
    "scroll_hover": "#B5AC9B",
    "disabled": "#A79E92",
    "danger": "#A82A1E",
    "danger_hover": "#C23A2C",
    "danger_pressed": "#7F1F16",
    "success": "#3F6B45",
    "warn": "#9A5B12",
    "pressed_bg": "#E5DFD2",
    "title_action_bg": "rgba(43,43,41,0.07)",
    "title_action_hover": "rgba(43,43,41,0.13)",
    "title_action_checked": "rgba(43,43,41,0.20)",
    "title_action_text": "#3F3F3B",
    "hover_tint": "#F6F2E9",
    "sidebar": "#FFFDF8",
    "rail": "#24221E",
    "rail_text": "#C8BFAE",
    "rail_text_hover": "#FFF9F3",
    "rail_hover": "rgba(255,255,255,0.10)",
    "rail_active": "#B4462A",
    "rail_active_text": "#FFF9F3",
    "nav_text": "#574F45",
    "nav_hover": "#F4EFE4",
    "nav_active": "#EAE4D5",
    "nav_active_text": "#211F1B",
    "nav_section": "#6E6459",
    "brand_mark_bg": "#B4462A",
    "brand_mark_text": "#FFF9F3",
    "chip_bg": "#F0EADE",
    "chip_text": "#6B4A2E",
    "chip_border": "#E0D6C4",
    "tag_bg": "#F6F1E6",
    "tag_text": "#574F45",
    "mask": "rgba(33,31,27,0.06)",
    "shadow": "rgba(33,31,27,0.18)",
    "guide": "#CFC6B6",
    "keycap_bg": "#F8F4EB",
    "keycap_border": "#E0D7C7",
    "keycap_text": "#443F37",
    "focus_ring": "#B4462A",
    "stripe": "#EAE5D9",
    "chevron": "#6B6259",
    "check": "#FFF9F3",
})

# 深色：墨蓝底 + 青绿主色。正文 #E8F0F2 对底 14.9:1，辅助 #94A9B2 对底 6.6:1。
DARK = {
    "primary": "#2DD4BF",
    "primary_hover": "#5EEAD4",
    "primary_pressed": "#14B8A6",
    "primary_soft": "#123B38",
    "on_primary": "#04211F",
    "accent": "#FB923C",
    "accent_hover": "#FDBA74",
    "bg": "#0A1015",
    "canvas": "#0A1015",
    "surface": "#121C24",
    "surface_alt": "#17242E",
    "muted": "#1E2C37",
    "muted_text": "#94A9B2",
    "text": "#E8F0F2",
    "text_soft": "#B6C6CD",
    "border": "#243541",
    "border_strong": "#39505F",
    "selected": "#123B38",
    "selected_text": "#CFFAFE",
    "row_hover": "#16232C",
    "header_bg": "#101A21",
    "header_text": "#94A9B2",
    "scroll": "#2C3F4C",
    "scroll_hover": "#42606F",
    "disabled": "#64798A",
    "danger": "#F87171",
    "danger_hover": "#FCA5A5",
    "danger_pressed": "#EF4444",
    "success": "#2DD4BF",
    "warn": "#FBBF24",
    "check": "#04211F",
    "chevron": "#B6C6CD",
    "pressed_bg": "#22323D",
    "dialog_title_bg": "#121C24",
    "dialog_title_text": "#E8F0F2",
    "title_action_bg": "rgba(45,212,191,0.14)",
    "title_action_hover": "rgba(45,212,191,0.24)",
    "title_action_checked": "rgba(45,212,191,0.32)",
    "title_action_text": "#A7F3E8",
    "hover_tint": "#17242E",
    "sidebar": "#121C24",
    "rail": "#080D11",
    "rail_text": "#B7C9D2",
    "rail_text_hover": "#E8F0F2",
    "rail_hover": "rgba(255,255,255,0.08)",
    "rail_active": "#2DD4BF",
    "rail_active_text": "#04211F",
    "nav_text": "#9BB0BA",
    "nav_hover": "#16232C",
    "nav_active": "#14322F",
    "nav_active_text": "#CFFAFE",
    "nav_section": "#7E97A2",
    "brand_mark_bg": "#2DD4BF",
    "brand_mark_text": "#04211F",
    "chip_bg": "#15302E",
    "chip_text": "#7DE8DB",
    "chip_border": "#1E4440",
    "tag_bg": "#19262F",
    "tag_text": "#9BB0BA",
    "mask": "rgba(232,240,242,0.07)",
    "shadow": "rgba(0,0,0,0.55)",
    "guide": "#35505F",
    "keycap_bg": "#182731",
    "keycap_border": "#2B414E",
    "keycap_text": "#B6C6CD",
    "focus_ring": "#2DD4BF",
    "stripe": "#14322F",
}

# 旧名字保留，避免外部按名称引用时出错
TEAL = LIGHT
CLASSIC = PAPER


def _resolve(theme_index) -> dict:
    try:
        idx = int(theme_index)
    except (TypeError, ValueError):
        idx = 1
    if idx <= 0:
        return PAPER
    if idx == 1:
        return LIGHT
    return DARK


def palette(theme_index: int) -> dict:
    """返回主题色板（dict），供 Python 代码直接取色。"""
    return dict(_resolve(theme_index))


def _check(c) -> str:
    color = c["check"]
    return _svg_file("check-%s.svg" % color.lstrip("#"), _svg_check(color))


def _chevron(c) -> str:
    color = c.get("chevron") or c["muted_text"]
    return _svg_file("chevron-%s.svg" % color.lstrip("#"), _svg_chevron(color))


def _search(c, inset=0, color=None) -> str:
    color = (color or c["muted_text"]).lstrip("#")
    return _svg_file("search-%s-%d.svg" % (color, inset), _svg_search("#" + color, inset))


def _ico(c, name, color_key="muted_text", size=16):
    return icon(name, c.get(color_key, c["muted_text"]), size)


_SCROLLBAR = """
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 4px 3px 4px 0; border: none; }}
QScrollBar::handle:vertical {{ background: {scroll}; min-height: 32px; border-radius: 4px; }}
QScrollBar::handle:vertical:hover {{ background: {scroll_hover}; }}
QScrollBar::handle:vertical:pressed {{ background: {scroll_hover}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; border: none; background: none; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0 4px 3px 4px; border: none; }}
QScrollBar::handle:horizontal {{ background: {scroll}; min-width: 32px; border-radius: 4px; }}
QScrollBar::handle:horizontal:hover {{ background: {scroll_hover}; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; border: none; background: none; }}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: none; }}
"""


# ---------------------------------------------------------------- 主窗口
def _main_qss(c):
    chevron = _chevron(c)
    search = _search(c, 14)
    m = METRICS
    return f"""
/* ---- 基础容器 ---- */
QWidget {{ font-family: "Microsoft YaHei UI", "Segoe UI", "PingFang SC", sans-serif;
    font-size: 13px; }}
QWidget#central {{ background: {c['canvas']}; border: none; }}
QMainWindow {{ background: {c['canvas']}; }}
QToolTip {{ background: {c['surface']}; color: {c['text']}; border: 1px solid {c['border_strong']};
    border-radius: 6px; padding: 5px 8px; font-size: 12px; }}

/* ---- 左侧图标导航条 ---- */
QWidget#rail {{ background: {c['rail']}; border: none; }}
QLabel#railMark {{ background: {c['primary']}; color: {c['on_primary']};
    border-radius: 11px; font-size: 15px; font-weight: 700; }}
/* 10px 中文在深色底上笔画必然粘连发虚：汉字字形需 ≥12px 才能让横竖落在完整像素格上。
   这里提到 12px，同时把文字色提到接近纯白，靠对比度而非字重来保证可读。 */
QToolButton#railItem {{ background: transparent; border: none; border-radius: 10px;
    padding: 4px 0 3px 0; color: {c['rail_text']}; font-size: 12px; }}
QToolButton#railItem:hover {{ background: {c['rail_hover']}; color: {c['rail_text_hover']}; }}
QToolButton#railItem:checked {{ background: {c['rail_active']}; color: {c['rail_active_text']}; }}
QToolButton#railItem[toggle="true"][switchedOn="true"] {{ background: {c['rail_hover']};
    color: {c['rail_active_text']}; }}
QToolButton#railItem:focus {{ border: 1px solid {c['rail_active_text']}; }}
QToolButton#railItem::menu-indicator {{ image: none; width: 0; }}
QFrame#railSep {{ background: rgba(255,255,255,0.10); border: none; }}

/* ---- 侧栏（分组） ---- */
QWidget#sidebar {{ background: {c['sidebar']}; border: none;
    border-right: 1px solid {c['border']}; }}
QLabel#sidebarTitle {{ color: {c['nav_section']}; font-size: 11px; font-weight: 700;
    letter-spacing: 1px; background: transparent; }}
QToolButton#sidebarAction {{ background: transparent; color: {c['muted_text']}; border: none;
    border-radius: 6px; padding: 0; }}
QToolButton#sidebarAction:hover {{ background: {c['nav_hover']}; color: {c['text']}; }}
QListWidget#groupList {{ background: transparent; border: none; outline: none; padding: 0; }}
QListWidget#groupList::item {{ color: {c['nav_text']}; padding: 0 10px; margin: 1px 0;
    border-radius: 7px; font-size: 13px; min-height: 32px; }}
QListWidget#groupList::item:hover {{ background: {c['nav_hover']}; color: {c['text']}; }}
QListWidget#groupList::item:selected {{ background: {c['nav_active']};
    color: {c['nav_active_text']}; font-weight: 500; }}

/* ---- 顶部命令栏 ---- */
QWidget#topbar {{ background: {c['surface']}; border: none;
    border-bottom: 1px solid {c['border']}; }}
QLabel#pageTitle {{ color: {c['text']}; font-size: 17px; font-weight: 700; }}
QLabel#pageSubtitle {{ color: {c['muted_text']}; font-size: 12px; }}
QFrame#vrule {{ background: {c['border']}; border: none; }}

/* ---- 内容区 ---- */
QWidget#content {{ background: {c['canvas']}; border: none; }}
QLabel#emptyTitle {{ color: {c['text']}; font-size: 15px; font-weight: 700;
    background: transparent; }}
QLabel#emptyBody {{ color: {c['muted_text']}; font-size: 12px; background: transparent; }}
QLabel#emptyGlyph {{ background: {c['primary_soft']}; border-radius: 22px; }}
QLabel#footNote {{ color: {c['muted_text']}; font-size: 11px; background: transparent; }}

/* ---- 菜单栏 ---- */
QMenuBar {{ background: {c['surface']}; color: {c['text_soft']}; border: none;
    padding: 2px 6px; font-size: 13px; }}
QMenuBar::item {{ color: {c['text_soft']}; background: transparent; padding: 5px 10px;
    border-radius: 6px; margin: 0 1px; }}
QMenuBar::item:selected {{ background: {c['selected']}; color: {c['selected_text']}; }}

/* ---- 状态栏 ---- */
QStatusBar {{ background: {c['surface']}; color: {c['muted_text']}; border: none;
    border-top: 1px solid {c['border']}; padding: 3px 16px; font-size: 11px;
    min-height: 22px; }}
QStatusBar QLabel {{ color: {c['muted_text']}; background: transparent; padding-right: 8px; }}
QStatusBar::item {{ border: none; }}
QSizeGrip {{ width: 0; height: 0; }}

/* ---- 搜索框：左侧放大镜，focus 时主色描边 ---- */
QLineEdit#search {{ background: {c['surface_alt']}; color: {c['text']};
    border: 1px solid {c['border']}; border-radius: {m['radius_md']}px;
    padding: 0 12px 0 36px; min-height: 32px; font-size: 13px;
    background-image: url("{search}"); background-repeat: no-repeat;
    background-position: left center;
    selection-background-color: {c['selected']}; selection-color: {c['selected_text']}; }}
QLineEdit#search:hover {{ border-color: {c['border_strong']}; }}
QLineEdit#search:focus {{ background: {c['surface']}; border: 1px solid {c['primary']};
    padding: 0 12px 0 36px; }}
QLineEdit#search:disabled {{ color: {c['disabled']}; background: {c['muted']}; }}

/* ---- 分段筛选 ---- */
QWidget#segmentBar {{ background: {c['muted']}; border-radius: {m['radius_md']}px; }}
QPushButton#segmentBtn {{ background: transparent; color: {c['muted_text']}; border: none;
    border-radius: 6px; padding: 0 13px; font-size: 12px; font-weight: 500; }}
QPushButton#segmentBtn:hover {{ color: {c['text']}; }}
QPushButton#segmentBtn:checked {{ background: {c['surface']}; color: {c['text']};
    font-weight: 700; }}
QLabel#hairline {{ background: {c['border']}; border: none; }}
QLabel#versionLabel {{ color: {c['nav_section']}; font-size: 10px; background: transparent; }}

/* ---- 按钮 ---- */
QPushButton[kind="ghost"] {{ background: {c['surface']}; color: {c['text_soft']};
    border: 1px solid {c['border']}; border-radius: {m['radius_md']}px;
    padding: 0 12px; min-height: 32px; font-weight: 500; font-size: 12px; }}
QPushButton[kind="ghost"]:hover {{ background: {c['hover_tint']};
    border-color: {c['border_strong']}; color: {c['text']}; }}
QPushButton[kind="ghost"]:pressed {{ background: {c['pressed_bg']}; }}
QPushButton[kind="ghost"]:focus {{ border-color: {c['primary']}; }}
QPushButton[kind="ghost"]:checked {{ background: {c['selected']};
    border-color: {c['primary']}; color: {c['selected_text']}; }}
QPushButton[kind="ghost"]:disabled {{ background: transparent; color: {c['disabled']};
    border-color: {c['border']}; }}

QPushButton[kind="primary"] {{ background: {c['primary']}; color: {c['on_primary']};
    border: 1px solid {c['primary']}; border-radius: {m['radius_md']}px; padding: 0 14px;
    min-height: 32px; font-weight: 700; font-size: 12px; }}
QPushButton[kind="primary"]:hover {{ background: {c['primary_hover']};
    border-color: {c['primary_hover']}; }}
QPushButton[kind="primary"]:pressed {{ background: {c['primary_pressed']};
    border-color: {c['primary_pressed']}; }}
QPushButton[kind="primary"]:focus {{ border: 1px solid {c['on_primary']}; }}
QPushButton[kind="primary"]:disabled {{ background: {c['muted']}; color: {c['disabled']};
    border-color: {c['border']}; }}

QPushButton[kind="quiet"] {{ background: transparent; color: {c['text_soft']};
    border: none; border-radius: {m['radius_md']}px; padding: 0 10px; min-height: 32px;
    font-weight: 500; font-size: 12px; }}
QPushButton[kind="quiet"]:hover {{ background: {c['hover_tint']}; color: {c['text']}; }}
QPushButton[kind="quiet"]:pressed {{ background: {c['pressed_bg']}; }}
QPushButton[kind="quiet"]:disabled {{ color: {c['disabled']}; background: transparent; }}

QPushButton[kind="danger"] {{ background: transparent; color: {c['danger']};
    border: none; border-radius: {m['radius_md']}px; padding: 0 10px; min-height: 32px;
    font-weight: 500; font-size: 12px; }}
QPushButton[kind="danger"]:hover {{ background: rgba(180,35,24,0.08); }}
QPushButton[kind="danger"]:pressed {{ background: rgba(180,35,24,0.16); }}
QPushButton[kind="danger"]:disabled {{ color: {c['disabled']}; background: transparent; }}

QToolButton#iconBtn {{ background: transparent; border: none;
    border-radius: {m['radius_sm']}px; padding: 0; }}
QToolButton#iconBtn:hover {{ background: {c['muted']}; }}
QToolButton#iconBtn:pressed {{ background: {c['pressed_bg']}; }}
QToolButton#iconBtn:checked {{ background: {c['selected']}; }}
QToolButton#iconBtn::menu-indicator {{ image: none; width: 0; }}

/* ---- 卡片式列表 ---- */
QWidget#listCard {{ background: {c['surface']}; border: 1px solid {c['border']};
    border-radius: {m['radius_xl']}px; }}
QTableWidget#phrases {{ background: transparent; alternate-background-color: transparent;
    border: none; outline: none; gridline-color: transparent;
    selection-background-color: transparent; color: {c['text']}; font-size: 13px; }}
QTableWidget#phrases::item {{ padding: 0 12px; border: none; background: transparent;
    color: {c['text']}; border-bottom: 1px solid {c['border']}; }}
QTableWidget#phrases::item:hover {{ background: {c['row_hover']}; }}
QTableWidget#phrases::item:selected {{ background: {c['selected']}; color: {c['selected_text']}; }}
QTableWidget#phrases::item:focus {{ outline: none; border: none; }}
QHeaderView {{ background: transparent; border: none; }}
QHeaderView::section {{ background: {c['header_bg']}; color: {c['header_text']};
    border: none; border-bottom: 1px solid {c['border']}; padding: 0 12px;
    font-weight: 500; font-size: 11px; letter-spacing: 0.5px; }}
QHeaderView::section:hover {{ background: {c['row_hover']}; color: {c['text']}; }}
QTableWidget QTableCornerButton::section {{ background: {c['header_bg']}; border: none; }}

/* ---- 输入框（主窗口内） ---- */
QLineEdit {{ background: {c['surface']}; color: {c['text']};
    border: 1px solid {c['border']}; border-radius: {m['radius_md']}px;
    padding: 0 10px; min-height: 30px; font-size: 13px;
    selection-background-color: {c['selected']}; selection-color: {c['selected_text']}; }}
QLineEdit:focus {{ border: 1px solid {c['primary']}; }}
QLineEdit:disabled {{ color: {c['disabled']}; background: {c['muted']}; }}

""" + _SCROLLBAR.format(**c)


# ---------------------------------------------------------------- 菜单弹层
def _menu_qss(c):
    """QMenu 样式：主窗口、对话框（含托盘菜单）与速启弹窗共用。"""
    return f"""
QMenu {{ background: {c['surface']}; color: {c['text']}; border: 1px solid {c['border_strong']};
    border-radius: 10px; padding: 5px; }}
QMenu::item {{ background: transparent; color: {c['text']}; padding: 7px 26px 7px 12px;
    border-radius: 6px; font-size: 13px; }}
QMenu::item:selected {{ background: {c['selected']}; color: {c['selected_text']}; }}
QMenu::item:disabled {{ color: {c['disabled']}; }}
QMenu::separator {{ height: 1px; background: {c['border']}; margin: 5px 8px; }}
QMenu::indicator {{ width: 14px; height: 14px; }}
QMenu::icon {{ padding-left: 8px; }}
"""


# ---------------------------------------------------------------- 对话框
def _dialog_qss(c):
    chevron = _chevron(c)
    check = _check(c)
    m = METRICS
    return f"""
QDialog, QMessageBox {{ background: {c['canvas']}; color: {c['text']}; font-size: 13px; }}
QDialog QLabel, QMessageBox QLabel {{ color: {c['text']}; background: transparent; }}
QLabel#dialogTitle {{ color: {c['text']}; font-size: 20px; font-weight: 700; }}
QLabel#dialogSubtitle {{ color: {c['muted_text']}; font-size: 12px; }}
QLabel#hint {{ color: {c['muted_text']}; font-size: 11px; }}
QLabel#sectionLabel {{ color: {c['text_soft']}; font-size: 11px; font-weight: 700;
    letter-spacing: 1px; }}
QLabel#fieldLabel {{ color: {c['text_soft']}; font-size: 12px; font-weight: 500; }}
QFrame#formCard {{ background: {c['surface']}; border: 1px solid {c['border']};
    border-radius: {m['radius_xl']}px; }}
QFrame#fieldRow {{ background: transparent; border: none;
    border-bottom: 1px solid {c['border']}; }}
QWidget#settingsBody {{ background: transparent; }}
QWidget#settingsFooter {{ background: {c['surface']}; border-top: 1px solid {c['border']}; }}
QWidget#settingsHead {{ background: {c['surface']}; border-bottom: 1px solid {c['border']}; }}
QWidget#settingsNav {{ background: {c['surface_alt']}; border: none;
    border-right: 1px solid {c['border']}; }}
QWidget#settingsHost, QWidget#settingsPage, QStackedWidget#settingsStack {{
    background: transparent; }}
QPushButton#settingsNavItem {{ background: transparent; color: {c['nav_text']}; border: none;
    border-radius: 7px; padding: 0 12px; text-align: left; font-size: 13px; font-weight: 500; }}
QPushButton#settingsNavItem:hover {{ background: {c['nav_hover']}; color: {c['text']}; }}
QPushButton#settingsNavItem:checked {{ background: {c['nav_active']};
    color: {c['nav_active_text']}; font-weight: 700; }}
QLabel#pageHeading {{ color: {c['text']}; font-size: 16px; font-weight: 700; }}
QLabel#settingName {{ color: {c['text']}; font-size: 13px; font-weight: 500; }}
QWidget#settingRow {{ background: transparent; border: none;
    border-bottom: 1px solid {c['border']}; }}
QFrame#settingRow {{ background: transparent; border: none;
    border-bottom: 1px solid {c['border']}; }}
QScrollArea#settingsScroll {{ background: transparent; border: none; }}
QScrollArea#settingsScroll > QWidget > QWidget {{ background: transparent; }}

QDialog QLineEdit, QDialog QPlainTextEdit, QDialog QTextEdit, QMessageBox QLineEdit {{
    background: {c['surface']}; color: {c['text']}; border: 1px solid {c['border']};
    border-radius: {m['radius_md']}px; padding: 0 10px; min-height: 32px; font-size: 13px;
    selection-background-color: {c['selected']}; selection-color: {c['selected_text']}; }}
QDialog QLineEdit:focus {{ border: 1px solid {c['primary']}; }}
QDialog QPlainTextEdit:focus, QDialog QTextEdit:focus {{ border: 1px solid {c['primary']}; }}
QDialog QLineEdit:hover, QDialog QPlainTextEdit:hover, QDialog QTextEdit:hover {{
    border-color: {c['border_strong']}; }}
QDialog QLineEdit:disabled, QDialog QPlainTextEdit:disabled, QDialog QTextEdit:disabled {{
    color: {c['disabled']}; background: {c['muted']}; }}
QDialog QPlainTextEdit, QDialog QTextEdit {{ padding: 8px 10px; }}

QDialog QComboBox {{ background: {c['surface']}; color: {c['text']};
    border: 1px solid {c['border']}; border-radius: {m['radius_md']}px;
    padding: 0 30px 0 10px; min-height: 32px; font-size: 13px; }}
QDialog QComboBox:hover {{ border-color: {c['border_strong']}; }}
QDialog QComboBox:focus {{ border: 1px solid {c['primary']}; }}
QDialog QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right;
    width: 26px; border: none; background: transparent; }}
QDialog QComboBox::down-arrow {{ image: url("{chevron}"); width: 10px; height: 10px; }}
QDialog QComboBox QAbstractItemView {{ background: {c['surface']}; color: {c['text']};
    border: 1px solid {c['border_strong']}; border-radius: 8px; padding: 4px; outline: none;
    selection-background-color: {c['selected']}; selection-color: {c['selected_text']}; }}
QDialog QComboBox QAbstractItemView::item {{ padding: 6px 8px; min-height: 24px;
    border-radius: 6px; }}
QDialog QComboBox QAbstractItemView::item:hover {{ background: {c['row_hover']}; }}
QDialog QComboBox QAbstractItemView::item:selected {{ background: {c['selected']};
    color: {c['selected_text']}; }}

QDialog QCheckBox, QMessageBox QCheckBox {{ color: {c['text']}; background: transparent;
    spacing: 9px; font-size: 13px; }}
QDialog QCheckBox:disabled, QMessageBox QCheckBox:disabled {{ color: {c['disabled']}; }}
QDialog QCheckBox::indicator, QMessageBox QCheckBox::indicator {{
    width: 17px; height: 17px; border: 1px solid {c['border_strong']}; border-radius: 5px;
    background: {c['surface']}; }}
QDialog QCheckBox::indicator:hover, QMessageBox QCheckBox::indicator:hover {{
    border-color: {c['primary']}; }}
QDialog QCheckBox::indicator:checked, QMessageBox QCheckBox::indicator:checked {{
    background: {c['primary']}; border-color: {c['primary']}; image: url({check}); }}
QDialog QCheckBox::indicator:disabled, QMessageBox QCheckBox::indicator:disabled {{
    background: {c['muted']}; border-color: {c['border']}; }}

QDialog QGroupBox {{ background: transparent; border: none; padding: 0; margin: 0;
    font-weight: 700; color: {c['text']}; font-size: 13px; }}
QDialog QGroupBox::title {{ subcontrol-origin: margin; subcontrol-position: top left;
    left: 0px; padding: 0; color: {c['text_soft']}; font-weight: 700;
    font-size: 11px; letter-spacing: 1px; background: transparent; }}

QDialog QPushButton, QMessageBox QPushButton {{ background: {c['surface']}; color: {c['text_soft']};
    border: 1px solid {c['border_strong']}; border-radius: {m['radius_md']}px; padding: 0 20px;
    font-weight: 500; min-height: 32px; min-width: 76px; font-size: 13px; }}
QDialog QPushButton:hover, QMessageBox QPushButton:hover {{ background: {c['hover_tint']};
    border-color: {c['primary']}; color: {c['text']}; }}
QDialog QPushButton:pressed, QMessageBox QPushButton:pressed {{ background: {c['pressed_bg']}; }}
QDialog QPushButton:focus, QMessageBox QPushButton:focus {{ border-color: {c['primary']}; }}
QDialog QPushButton:disabled, QMessageBox QPushButton:disabled {{ color: {c['disabled']};
    background: {c['muted']}; border-color: {c['border']}; }}
QDialog QPushButton#primary, QDialog QPushButton:default, QMessageBox QPushButton:default {{
    background: {c['primary']}; color: {c['on_primary']}; border: 1px solid {c['primary']}; }}
QDialog QPushButton#primary:hover, QDialog QPushButton:default:hover,
QMessageBox QPushButton:default:hover {{ background: {c['primary_hover']};
    border-color: {c['primary_hover']}; color: {c['on_primary']}; }}
QDialog QPushButton#primary:pressed, QDialog QPushButton:default:pressed,
QMessageBox QPushButton:default:pressed {{ background: {c['primary_pressed']};
    border-color: {c['primary_pressed']}; }}
QDialog QPushButton#primary:disabled, QDialog QPushButton:default:disabled {{
    background: {c['muted']}; color: {c['disabled']}; border-color: {c['border']}; }}
QDialog QPushButton[kind="quiet"] {{ background: transparent; color: {c['text_soft']};
    border: none; min-width: 0; }}
QDialog QPushButton[kind="quiet"]:hover {{ background: {c['hover_tint']}; color: {c['text']}; }}

QScrollArea {{ background: transparent; border: none; }}
""" + _SCROLLBAR.format(**c) + f"""
QToolTip {{ background: {c['surface']}; color: {c['text']}; border: 1px solid {c['border_strong']};
    border-radius: 6px; padding: 5px 8px; font-size: 12px; }}
"""


# ---------------------------------------------------------------- 标题栏
def _titlebar_qss(c):
    return f"""
QWidget#dialogTitleBar {{ background: {c['dialog_title_bg']};
    border-bottom: 1px solid {c['border']}; }}
QLabel#dialogTitleLabel {{ color: {c['dialog_title_text']}; font-weight: 700; font-size: 13px;
    background: transparent; }}
QPushButton#dialogCaptionClose {{ background: transparent; border: none; border-radius: 6px;
    padding: 0px; color: {c['text_soft']}; }}
QPushButton#dialogCaptionClose:hover {{ background: {c['danger']}; color: {c['on_primary']}; }}
QPushButton#dialogCaptionClose:pressed {{ background: {c['danger_pressed']}; }}
QWidget#mainTitleBar {{ background: {c['surface']}; border-bottom: 1px solid {c['border']}; }}
QLabel#mainTitleLabel {{ color: {c['text']}; font-weight: 700; font-size: 13px;
    background: transparent; }}
QPushButton#captionMin, QPushButton#captionMax {{ background: transparent; border: none;
    border-radius: 6px; color: {c['text_soft']}; }}
QPushButton#captionMin:hover, QPushButton#captionMax:hover {{ background: {c['muted']};
    color: {c['text']}; }}
QPushButton#captionMin:pressed, QPushButton#captionMax:pressed {{ background: {c['pressed_bg']}; }}
QPushButton#captionClose {{ background: transparent; border: none; border-radius: 6px;
    padding: 0px; color: {c['text_soft']}; }}
QPushButton#captionClose:hover {{ background: {c['danger']}; color: {c['on_primary']}; }}
QPushButton#captionClose:pressed {{ background: {c['danger_pressed']}; }}
"""


# ---------------------------------------------------------------- 选择器
def _picker_qss(c):
    search = _search(c, 13)
    m = METRICS
    return f"""
QDialog#picker {{ background: transparent; border: none; }}
QFrame#pickerCard {{ background: {c['surface']}; border: 1px solid {c['border_strong']};
    border-radius: 14px; }}
QWidget#pickerHeader {{ background: transparent; }}
QLabel#pickerTitle {{ color: {c['text']}; font-size: 15px; font-weight: 700;
    background: transparent; }}
QLabel#pickerHint {{ color: {c['muted_text']}; font-size: 11px; background: transparent; }}
QLineEdit#pickerSearch {{ background: {c['surface_alt']}; color: {c['text']};
    border: 1px solid {c['border']}; border-radius: {m['radius_md']}px;
    padding: 0 10px 0 36px; min-height: 34px; font-size: 13px;
    background-image: url("{search}"); background-repeat: no-repeat;
    background-position: left center;
    selection-background-color: {c['selected']}; selection-color: {c['selected_text']}; }}
QLineEdit#pickerSearch:focus {{ background: {c['surface']};
    border: 1px solid {c['primary']}; }}
QListWidget#pickerList {{ background: transparent; color: {c['text']};
    border: none; outline: none; padding: 2px; }}
QListWidget#pickerList::item {{ padding: 0 10px; border-radius: 8px; }}
QListWidget#pickerList::item:hover:!selected {{ background: {c['row_hover']}; }}
QListWidget#pickerList::item:selected {{ background: {c['selected']};
    color: {c['selected_text']}; }}
""" + _SCROLLBAR.format(**c)


# ---------------------------------------------------------------- 悬浮面板
def _floating_qss(c):
    check = _check(c)
    search = _search(c, 12)
    m = METRICS
    return f"""
QWidget#floatingPanel {{ background: transparent; border: none; }}
QFrame#panelCard {{ background: {c['surface']}; border: 1px solid {c['border_strong']};
    border-radius: 14px; }}
QWidget#floatingHeader {{ background: {c['surface']}; border: none;
    border-top-left-radius: 13px; border-top-right-radius: 13px;
    border-bottom: 1px solid {c['border']}; }}
QLabel#floatingTitle {{ color: {c['text']}; font-weight: 700; font-size: 14px;
    background: transparent; }}
QLabel#statusText {{ color: {c['chip_text']}; background: {c['chip_bg']};
    border: 1px solid {c['chip_border']}; border-radius: 6px; padding: 1px 7px;
    font-size: 10px; font-weight: 500; }}
QWidget#floatingBody {{ background: {c['surface']}; border: none;
    border-bottom-left-radius: 13px; border-bottom-right-radius: 13px; }}
QScrollArea#phraseScroll, QWidget#phraseViewport, QWidget#listHost {{
    background: {c['surface']}; border: none; }}
QFrame#phraseRow {{ background: {c['surface']}; border: 1px solid {c['border']};
    border-radius: 9px; }}
QFrame#phraseRow:hover {{ background: {c['row_hover']}; border-color: {c['border_strong']}; }}
QFrame#phraseRow[current="true"] {{ background: {c['selected']};
    border-color: {c['primary']}; }}
QFrame#phraseRow[current="true"] QLabel#phraseText {{ color: {c['selected_text']}; }}
QFrame#rowAccent {{ background: {c['primary']}; border: none;
    border-top-left-radius: 8px; border-bottom-left-radius: 8px; }}
QLabel#phraseText {{ color: {c['text']}; background: transparent; border: none; }}
QLabel#rowTag {{ color: {c['tag_text']}; background: {c['tag_bg']};
    border: 1px solid {c['border']}; border-radius: 5px; padding: 0px 5px;
    font-size: 10px; font-weight: 500; }}
QPushButton#rowAction {{ color: {c['text_soft']}; background: transparent;
    border: 1px solid {c['border']}; border-radius: 6px; padding: 2px 4px;
    min-height: 20px; max-height: 24px; font-size: 11px; font-weight: 500; }}
QPushButton#rowAction:hover {{ background: {c['selected']}; border-color: {c['primary']};
    color: {c['selected_text']}; }}
QPushButton#rowAction:pressed {{ background: {c['pressed_bg']}; }}
QPushButton#rowType {{ color: {c['on_primary']}; background: {c['primary']};
    border: 1px solid {c['primary']}; border-radius: 6px; padding: 2px 4px;
    min-height: 20px; max-height: 24px; font-size: 11px; font-weight: 700; }}
QPushButton#rowType:hover {{ background: {c['primary_hover']}; border-color: {c['primary_hover']}; }}
QPushButton#rowType:pressed {{ background: {c['primary_pressed']}; }}
QLineEdit#search {{ background: {c['surface_alt']}; color: {c['text']};
    border: 1px solid {c['border']}; border-radius: {m['radius_md']}px;
    padding: 0 10px 0 32px; min-height: 28px; font-size: 12px;
    background-image: url("{search}"); background-repeat: no-repeat;
    background-position: left center;
    selection-background-color: {c['selected']}; selection-color: {c['selected_text']}; }}
QLineEdit#search:focus {{ background: {c['surface']}; border: 1px solid {c['primary']}; }}
QPushButton#primaryPause {{ background: {c['surface']}; color: {c['text_soft']};
    border: 1px solid {c['border_strong']}; border-radius: 7px; padding: 4px 10px;
    text-align: center; font-weight: 500; font-size: 12px; }}
QPushButton#primaryPause:hover {{ background: {c['hover_tint']}; border-color: {c['primary']};
    color: {c['text']}; }}
QPushButton#primaryPause:pressed {{ background: {c['pressed_bg']}; }}
QPushButton#primaryPause[paused="true"] {{ background: {c['warn']}; color: #FFFFFF;
    border-color: {c['warn']}; }}
QPushButton#primaryPause[paused="true"]:hover {{ background: {c['warn']};
    color: #FFFFFF; }}
QPushButton#titleAction {{ color: {c['title_action_text']}; border: none; border-radius: 6px;
    font-size: 13px; font-weight: 500; background: {c['title_action_bg']}; }}
QToolButton#titleAction {{ color: {c['title_action_text']}; border: none; border-radius: 6px;
    font-size: 14px; font-weight: 500; background: {c['title_action_bg']}; padding: 0px; }}
QToolButton#titleAction:hover {{ background: {c['title_action_hover']}; }}
QToolButton#titleAction:pressed {{ background: {c['title_action_checked']}; }}
QToolButton#titleAction:checked {{ background: {c['title_action_checked']}; }}
QPushButton#titleAction:hover {{ background: {c['title_action_hover']}; }}
QPushButton#titleAction:pressed {{ background: {c['title_action_checked']}; }}
QPushButton#titleAction:checked {{ background: {c['title_action_checked']}; }}

QFrame#settingsPopup {{ background: {c['surface']}; border: 1px solid {c['border_strong']};
    border-radius: 12px; }}
QFrame#settingsPopup QLabel {{ color: {c['text']}; background: transparent; }}
QFrame#settingsPopup QCheckBox {{ color: {c['text']}; background: transparent; spacing: 8px; }}
QFrame#settingsPopup QCheckBox::indicator {{ width: 16px; height: 16px;
    border: 1px solid {c['border_strong']}; border-radius: 5px; background: {c['surface']}; }}
QFrame#settingsPopup QCheckBox::indicator:hover {{ border-color: {c['primary']}; }}
QFrame#settingsPopup QCheckBox::indicator:checked {{ background: {c['primary']};
    border-color: {c['primary']}; image: url({check}); }}
QFrame#settingsPopup QSpinBox {{ background: {c['surface_alt']}; color: {c['text']};
    border: 1px solid {c['border']}; border-radius: 6px; padding: 2px 6px; min-width: 52px; }}
QFrame#settingsPopup QSpinBox:focus {{ border-color: {c['primary']}; }}
QFrame#settingsPopup QSpinBox::up-button, QFrame#settingsPopup QSpinBox::down-button {{
    width: 0px; border: none; background: transparent; }}
QFrame#settingsPopup QSpinBox::up-arrow, QFrame#settingsPopup QSpinBox::down-arrow {{
    width: 0px; height: 0px; }}
QFrame#settingsPopup QSlider::groove:horizontal {{ height: 4px; background: {c['muted']};
    border-radius: 2px; }}
QFrame#settingsPopup QSlider::sub-page:horizontal {{ background: {c['primary']};
    border-radius: 2px; }}
QFrame#settingsPopup QSlider::handle:horizontal {{ background: {c['primary']}; width: 14px;
    margin: -5px 0; border-radius: 7px; }}
QFrame#settingsPopup QSlider::handle:horizontal:hover {{ background: {c['primary_hover']}; }}
QLabel#settingsLabel {{ color: {c['text_soft']}; font-weight: 700; font-size: 12px; }}
"""


# ---------------------------------------------------------------- 速搜（应用与文件）
def _launcher_qss(c):
    check = _check(c)
    search = _search(c, 16)
    m = METRICS
    return f"""
QDialog#launcher {{ background: transparent; border: none; }}
QFrame#launcherCard {{ background: {c['surface']}; border: 1px solid {c['border_strong']};
    border-radius: 16px; }}
QLineEdit#launcherSearch {{ background: transparent; color: {c['text']};
    border: none; border-bottom: 1px solid {c['border']}; border-radius: 0px;
    padding: 0 14px 0 44px; font-size: 16px; min-height: 52px;
    background-image: url("{search}"); background-repeat: no-repeat;
    background-position: left center;
    selection-background-color: {c['selected']}; selection-color: {c['selected_text']}; }}
QLineEdit#launcherSearch:focus {{ border-bottom: 1px solid {c['primary']}; }}
QListWidget#launcherList {{ background: transparent; color: {c['text']};
    border: none; outline: none; padding: 2px; }}
QListWidget#launcherList::item {{ border: none; }}
QLabel#launcherError {{ color: {c['danger']}; font-size: 12px; background: transparent; }}
QLabel#sectionLabel {{ color: {c['text_soft']}; font-size: 13px; font-weight: 700;
    background: transparent; }}
QLabel#hint {{ color: {c['muted_text']}; font-size: 12px; background: transparent; }}
QPushButton#launcherHidden {{ color: {c['primary']}; background: transparent; border: none;
    padding: 2px 6px; font-size: 12px; font-weight: 500; }}
QPushButton#launcherFilter {{ border: 1px solid {c['border']}; border-radius: {m['radius_md']}px;
    padding: 0 12px; min-height: 26px; font-size: 12px; background: transparent;
    color: {c['muted_text']}; font-weight: 500; }}
QPushButton#launcherFilter:checked {{ background: {c['selected']};
    border-color: {c['primary']}; color: {c['selected_text']}; }}
QPushButton#launcherFilter:hover {{ border-color: {c['primary']}; }}
QPushButton#launcherHidden:hover {{ color: {c['primary_hover']}; }}

QDialog {{ background: {c['canvas']}; color: {c['text']}; font-size: 13px; }}
QDialog QLabel {{ color: {c['text']}; background: transparent; }}
QLabel#hiddenTitle {{ color: {c['text_soft']}; font-weight: 700; }}
QListWidget#hiddenList {{ background: {c['surface']}; color: {c['text']};
    border: 1px solid {c['border']}; border-radius: 9px; outline: none; padding: 4px; }}
QListWidget#hiddenList::item {{ padding: 6px 8px; border-radius: 6px; }}
QListWidget#hiddenList::item:selected {{ background: {c['selected']};
    color: {c['selected_text']}; }}
QListWidget#hiddenList::indicator {{ width: 15px; height: 15px;
    border: 1px solid {c['border_strong']}; border-radius: 4px; background: {c['surface']}; }}
QListWidget#hiddenList::indicator:checked {{ background: {c['primary']};
    border-color: {c['primary']}; image: url({check}); }}
QDialog QPushButton {{ background: {c['surface']}; color: {c['text_soft']};
    border: 1px solid {c['border_strong']}; border-radius: {m['radius_md']}px;
    padding: 0 18px; min-height: 32px; font-weight: 500; font-size: 13px; }}
QDialog QPushButton:hover {{ background: {c['hover_tint']}; border-color: {c['primary']};
    color: {c['text']}; }}
QDialog QPushButton:default {{ background: {c['primary']}; color: {c['on_primary']};
    border-color: {c['primary']}; }}
QDialog QPushButton:default:hover {{ background: {c['primary_hover']};
    border-color: {c['primary_hover']}; color: {c['on_primary']}; }}
QDialog QPushButton:disabled {{ color: {c['disabled']}; background: {c['muted']};
    border-color: {c['border']}; }}
""" + _SCROLLBAR.format(**c)


def build_stylesheet(theme_index: int, scope: str = "main") -> str:
    c = _resolve(theme_index)
    parts = []
    if scope in ("main", "all"):
        parts.append(_main_qss(c))
    if scope in ("dialog", "all"):
        parts.append(_dialog_qss(c))
    if scope in ("dialog", "main", "all"):
        parts.append(_titlebar_qss(c))
    if scope in ("picker", "all"):
        parts.append(_picker_qss(c))
    if scope in ("launcher", "all"):
        parts.append(_launcher_qss(c))
    if scope in ("floating", "all"):
        parts.append(_floating_qss(c))
    # 托盘菜单、右键菜单与速启弹窗分属不同作用域，QMenu 规则需各自带上
    if scope in ("main", "dialog", "launcher", "all"):
        parts.append(_menu_qss(c))
    return "\n".join(parts)


# 浮动面板复用主窗口的基础与滚动条样式，面板专属规则必须排在最后才不被覆盖
def floating_stylesheet(theme_index: int) -> str:
    c = _resolve(theme_index)
    return "\n".join([_main_qss(c), _titlebar_qss(c), _floating_qss(c)])


def _card_qss(c):
    """无边框圆角卡片（选择器弹窗等）。"""
    return f"""
QDialog#picker {{ background: transparent; border: none; }}
QFrame#pickerCard {{ background: {c['surface']}; border: 1px solid {c['border_strong']};
    border-radius: 14px; }}
"""


def card_stylesheet(theme_index: int) -> str:
    """供无边框圆角窗口使用的补充样式（可在既有样式之后追加）。"""
    return _card_qss(_resolve(theme_index))
