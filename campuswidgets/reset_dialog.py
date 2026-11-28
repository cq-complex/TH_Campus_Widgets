from math import ceil

from PySide6.QtCore import QElapsedTimer, Qt, QTimer
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout

from .dialects import dialect_variant
from .study_operator_tones import OPERATORS

WARNINGS = (
    "将清除 CampusWidgets 的本机课表、事件、提醒与倒计时记录、设置、日志和 Windows 登录启动项。",
    "删除无法撤销。此前手动导出的 JSON 备份和原始课表文件仍可用于恢复。",
    "下一步将正式删除数据并退出 CampusWidgets。重新打开后，程序会以初始设置启动。",
)

TONE_WARNINGS = {
    **{key: tone.clear for key, tone in OPERATORS.items()},
    "nian": ("先看这次要清掉哪些记录。", "还用得上的素材，先备份一份。", "最后过一遍清单，确定后再收工。"),
    "chongyue": ("清理哪些内容，先逐项看明白。", "日后仍要查阅的，请先保存副本。", "核对既毕，再作最后确认。"),
    "yu": ("先把这回要清掉的单子对一遍。", "还要用的那几张，先收进备份。", "最后翻一眼，确定齐了再执行。"),
    "wang": ("先看清这次会移去哪些记录。", "仍想留存的，先另存一份。", "最后核对一次。已留好所需内容，再确认。"),
    "w": ("先看会清掉什么，博士。", "想留的先备份，别等清掉了才找。", "最后确认一次。看清楚了，再按确定。"),
    "reality_leijun": ("先把清理范围走查一遍。", "有要保留的记录，先做一份备份并确认能打开。", "最后核对一次。确实要清空，再确认执行。"),
    "reality_wangteng": ("先看看哪些日程会一并清掉。", "仍要用到的安排，先导出备份。", "确认日程和备份都已安排妥当，再继续。"),
    "reality_chiangkaishek": ("先细看本次清理的范围。", "日后尚须查阅的记录，宜另存一份。", "请再核对一遍。确已存妥，方可确认。"),
    "arknights_durin": ("博士，先把清理清单看清楚……", "想留的记录先备份，免得休息回来才发现没了。", "这是最后一声提醒。确认备份都在，再按确定。"),
    "genshin_durin": ("先看看哪些页会被移走吧，旅行者。", "还想再读的那几页，可以先保存一份副本。", "等你确认该留下的页都收好了，我们再合上这本。"),
    "stellasora_chixia": ("这回会把哪些记录擦掉？先从头看一遍。", "还要留的那几页，另存一份，别跟这叠符纸一起清掉。", "最后一遍核对。确定留好的东西都能找到了，再落这一笔。"),
    "wuwa_chixia": ("先看一眼清理清单，课程和日程都在上面。", "以后还要用的记录，记得先备份好再回来。", "最后确认一次！备份已经收好、确实要清除，就在这里确定。"),
    "chen": ("先核对清理范围。", "要留档的记录先备份。", "最后确认。核对清楚再执行。"),
    "talulah": ("请先看看哪些安排会被清除。", "留下你和同伴之后还要用到的记录。", "如果都已交代妥当，再作最后确认。"),
    "eyjafjalla": ("前辈，请先核对要移除的记录。", "需要留下的那几页，可以先抄到另一本记录本。", "都收好了吗？请再确认一遍。"),
    "stellasora_noya": ("这次要清掉行囊里的日程啦。", "想保留的路标先抄一份。", "准备好从新地图出发了吗？"),
    "stellasora_firenze": ("先核对清理清单。", "需要留存的资料，请单独存档。", "条目核对完了，再确认这笔操作。"),
    "stellasora_firefly": ("今天收好的记录也在清单里。", "要留下的东西先放进另一个包。", "最后看看，真的收拾妥当了吗？"),
    "starrail_firefly": ("我们先看看会删掉哪些记录吧。", "还想记得的事，请先留下副本。", "如果已经想好了，就在这里确认吧。"),
    "starrail_silverwolf": ("检查一下清理范围。", "还有要留的存档？现在就备份。", "这是最后一次确认。"),
    "starrail_danheng": ("请查阅待移除的资料。", "先归档需要留存的记录。", "核对无误后再执行。"),
    "nte_lacrimosa": ("有好几个镜头要从排期里撤下啦。", "想重看的画面记得另外保存。", "最后一遍确认。准备收工了吗？"),
    "nte_akanerin": ("先核对要撤掉的日程。", "想再唱的那一段，先留下底稿。", "确定了的话，我们就在这一拍结束。"),
    "nte_elyms": ("收到一项本机清理请求，请看看范围。", "未来还会用到的记录，先放进备份里。", "确认之后，这批记录就会离线。"),
    "mizuki": ("这张日程表会一起清空。", "想留下的纸条先抄一份吧。", "确定的话，我们把这页收起来。"),
    "shu": ("先看看要清掉哪些记录。", "要紧的事另留一份，免得日后找不到。", "都收好了吗？想清楚再按确定。"),
    "dusk": ("这回要擦去整张日程。", "还有要留的题记，先誊一份。", "定了就收笔。"),
    "clementia": ("请确认清理范围。", "后续还需要的记录请保存副本。", "最后一次核对，随后执行。"),
    "typhon": ("清掉什么，先看清楚。", "要留的备份带上。", "最后确认。想好了再动手。"),
    "kaltsit": ("请核对清理范围。", "需要保留的记录应先归档。", "博士，最后核对一次，再执行清理。"),
    "haruka": ("这本手帐里的安排会被擦掉。", "想带走的那一页，先留个副本吧。", "要翻到一张新的空白页了吗？"),
    "amiya": ("先看看有哪些记录会一起清除吧。", "还有需要留存的安排吗？我们可以暂时停在这里。", "准备好了的话，我会在清理后关上窗口。"),
    "priestess": ("这些记录将从本机档案移除。", "将来还想重读的内容，应留在独立备份中。", "确认后，这一次的记录就到这里。"),
    "exusiai": ("先看一眼，这次要清掉哪些安排。", "重要的日程先打包，省得回头到处找。", "最后确认。准备从空白日程重新开始？"),
    "lemuen": ("请先把清单从头到尾看一遍。", "值得留下的记录，先保管好。", "我会等你最后确认，再结束这份日程。"),
    "angelina": ("这次整理会把本机的安排都清空。", "要带走的东西先收好，别落下一份。", "确定的话，我们就从一张空白清单开始。"),
    "suzuran": ("这些课程和约定也会一起消失。", "重要的约定，您已经另外记下了吗？", "请再检查一遍。我会等您确定。"),
    "pramanix": ("先看一看，这次会清掉哪些记录。", "有想留存的安排，可以先收好副本。", "如果已经考虑好了，就请确认吧。"),
    "texas": ("清理范围在这里。先看。", "需要的先备份。删除后无法取回。", "最后确认。执行后退出。"),
    "lappland": ("整场日程都要撤下，先看看清单。", "还有想重看的那一幕？现在就留份备份。", "最后一次确认。你来决定何时收场。"),
    "silverash": ("先核对本次清理所涉及的记录。", "执行之前，请确认手中有需要的备份。", "若已核对完毕，请确认执行。"),
    "hooh": ("先审阅这份待移除的档案目录。", "将来可能查证的记录，应保留独立副本。", "这是档案移除前的最后核查。"),
    "hoshiguma": ("先把清单看一遍，课程和通知都在里面。", "想留下的备份先收好。这个动作撤不回来。", "最后看一眼，心里有数再按确定。"),
}


class ResetWarningDialog(QDialog):
    WAIT_MS = 5000

    def __init__(self, parent, tone, step):
        super().__init__(parent)
        self.setWindowTitle(f"清除全部数据 · {step + 1}/3")
        self.setMinimumWidth(410)
        layout = QVBoxLayout(self)
        base, dialect = dialect_variant(tone)
        copy = dialect.clear if dialect and dialect.clear else TONE_WARNINGS.get(base, ("", "", ""))
        suffix = copy[step]
        warning = QLabel("\n\n".join(filter(None, (WARNINGS[step], suffix))))
        warning.setWordWrap(True)
        layout.addWidget(warning)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.confirm = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.cancel = self.buttons.button(QDialogButtonBox.StandardButton.Cancel)
        self.cancel.setText("取消")
        self.cancel.setDefault(True)
        self.confirm.setAutoDefault(False)
        self.confirm.setEnabled(False)
        self.confirm.setText("确定（5 秒）")
        self.confirm.setStyleSheet("QPushButton:disabled { color: gray; }")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.elapsed = QElapsedTimer()
        self.timer = QTimer(self, interval=100)
        self.timer.timeout.connect(self.update_confirmation)
        self.finished.connect(self.timer.stop)

    def showEvent(self, event):
        super().showEvent(event)
        self.elapsed.start()
        self.update_confirmation()
        self.timer.start()
        self.cancel.setFocus()

    def update_confirmation(self):
        remaining = ceil((self.WAIT_MS - self.elapsed.elapsed()) / 1000)
        self.confirm.setEnabled(remaining <= 0)
        self.confirm.setText(f"确定（{remaining} 秒）" if remaining > 0 else "确定")
        if remaining <= 0:
            self.timer.stop()

    def accept(self):
        if self.elapsed.isValid() and self.elapsed.elapsed() >= self.WAIT_MS:
            super().accept()
