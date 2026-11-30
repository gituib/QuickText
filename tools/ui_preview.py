"""UI 重构用的渲染检查脚本：把主窗口、短语对话框、设置对话框渲染成 PNG。

用法：
    python tools/ui_preview.py [输出目录] [主题序号...]

会在离屏环境里构造真实控件（使用临时数据目录，不触碰用户的真实数据），
按指定尺寸抓图，便于逐项核对字号、间距、对齐与状态。
"""
import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["APPDATA"] = os.path.join(tempfile.gettempdir(), "quicktext_ui_preview")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from quicktext import theme as theme_mod  # noqa: E402
from quicktext.mainwindow import MainWindow  # noqa: E402
from quicktext.phrase_dialog import PhraseDialog  # noqa: E402
from quicktext.settings_dialog import SettingsDialog  # noqa: E402
from quicktext.store import PhraseStore, new_phrase  # noqa: E402

SAMPLE = [
    ("客户回访开场", "客服", "HZ_王先生您好，我是售后专员小林，打扰您两分钟回访一下上周的安装情况。", 0x11, 0x48),
    ("微", "客服", "wx", 0, 0),
    ("报价单签字页", "商务", "王总您好，附件报价单已按上次沟通的折扣调整，麻烦您在第三页签字后回传，谢谢。", 0x0B,
     0x51),
    ("售后地址", "售后", "浙江省杭州市滨江区江南大道 588 号 3 幢 12 层 1203 室", 0, 0),
    ("日报模板", "工作", "今日完成：\n1. \n2. \n明日计划：\n1. ", 0x0C, 0x44),
    ("工单编号格式", "售后", "{date}-WB-{uuid}", 0, 0),
    ("会议纪要开头", "工作", "会议时间：{datetime}\n参会人：\n议题：", 0, 0),
    ("密码占位", "个人", None, 0x0E, 0x50),
    ("退款话术", "客服", "已为您提交退款申请，3 个工作日内原路退回，请留意账户变动。", 0, 0),
    ("长文本示例", "工作", "这是一段较长的示例正文，用来检查表格里文字省略、行高与截断是否自然，不应把行撑高" * 2, 0, 0),
]


def build_store():
    store = PhraseStore()
    store.phrases = []
    for name, group, text, mods, vk in SAMPLE:
        phrase = new_phrase(name, mods, vk, text if text is not None else "HZ_NAP@1#2$3!")
        phrase["group"] = group
        if text is None:
            phrase["enabled"] = False
        store.phrases.append(phrase)
    store.settings["extraGroups"] = ["待整理"]
    store.settings["hidePhraseText"] = True
    for name in ("客服", "商务"):
        pass
    return store


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "shots")
    themes = [int(t) for t in sys.argv[2:]] or [1]
    os.makedirs(out, exist_ok=True)

    app = QApplication(sys.argv[:1])
    store = build_store()

    for idx in themes:
        store.settings["uiTheme"] = idx

        win = MainWindow(store)
        win.resize(1180, 760)
        win.show()
        app.processEvents()
        win.refresh()
        app.processEvents()
        win.grab().save(os.path.join(out, "main-%d.png" % idx))

        # 空状态
        store.phrases, backup = [], store.phrases
        win.refresh()
        app.processEvents()
        win.grab().save(os.path.join(out, "main-empty-%d.png" % idx))
        store.phrases = backup
        win.refresh()

        # 搜索无结果
        win.search.setText("找不到的关键词")
        app.processEvents()
        win.refresh()
        app.processEvents()
        win.grab().save(os.path.join(out, "main-noresult-%d.png" % idx))
        win.search.clear()
        win.refresh()

        dlg = PhraseDialog(store, store.phrases[0], win, idx)
        dlg.resize(620, 760)
        dlg.show()
        app.processEvents()
        dlg.grab().save(os.path.join(out, "phrase-%d.png" % idx))
        dlg.close()

        st = SettingsDialog(store, idx, win)
        st.resize(600, 700)
        st.show()
        app.processEvents()
        st.grab().save(os.path.join(out, "settings-%d.png" % idx))
        st.close()

        win.close()
        win.deleteLater()
        app.processEvents()

    QTimer.singleShot(0, app.quit)
    print("已输出到", out)


if __name__ == "__main__":
    main()
