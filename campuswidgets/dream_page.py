from datetime import datetime
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel, QLineEdit, QComboBox,
    QPushButton, QCheckBox, QPlainTextEdit, QListWidget, QDialogButtonBox, QScrollArea,
)
from .search_choice import SearchChoice
from .dreams import FIELDS, RECALL, TYPES, ANSWER, tokens


def combo(items, value=None):
    box = QComboBox()
    box.addItems(items)
    if value is not None:
        box.setCurrentText(str(value))
    return box


def feedback(row, edited):
    if row["nightmare"] == "是":
        return "nightmare"
    if edited:
        return "update"
    if "愉快梦境" in tokens(row["types"]):
        return "pleasant"
    if row["recall"] in RECALL[1:3]:
        return "fuzzy"
    return "saved"


class DreamEditor(QDialog):
    def __init__(self, parent, row):
        super().__init__(parent)
        self.setWindowTitle("梦境记录 · 所有细节均可留空")
        self.resize(620, 690)
        layout = QVBoxLayout(self)
        scroll = QScrollArea(widgetResizable=True)
        content = QWidget()
        scroll.setWidget(content)
        layout.addWidget(scroll)
        form = QFormLayout(content)
        self.fields = {}
        for key,label,options in (("recall","回忆状态",RECALL), ("nightmare","记得噩梦",ANSWER),
                                  ("woke","因梦醒来",ANSWER), ("clarity","清晰度",["未知",*map(str,range(11))]),
                                  ("impact","醒后影响",["未知",*map(str,range(11))])):
            field = combo(options,row.get(key))
            form.addRow(label, field)
            self.fields[key] = field
        form.addRow(QLabel("未回忆起不等于没做梦。多项用逗号分隔，量表 0 表示明确为零。"))
        self.inputs = {}
        for key,label in FIELDS.items():
            field = QLineEdit(row.get(key,""))
            self.inputs[key] = field
            form.addRow(label,field)
            if key == "types":
                choices = combo(["添加类型…", *TYPES])
                choices.activated.connect(self.add_type)
                form.addRow("可多选或自填",choices)
        self.parts = list(row.get("parts") or [""])
        self.index = 0
        self.body = QPlainTextEdit()
        self.body.setPlainText(self.parts[0])
        self.body.setMinimumHeight(145)
        self.selector = SearchChoice("梦境片段")
        self.selector.currentIndexChanged.connect(self.switch)
        self.reload(0)
        form.addRow("正文 / 片段", self.selector)
        form.addRow(self.body)
        controls = QHBoxLayout()
        for label, fn in (("追加片段",self.append),("光标处分拆",self.split),("合并下一片段",self.merge)):
            controls.addWidget(QPushButton(label,clicked=fn))
        form.addRow(controls)
        form.addRow(QLabel("片段编号仅用于编辑，不代表发生顺序或独立梦境。"))
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def add_type(self, i):
        field = self.inputs["types"]
        if i and TYPES[i-1] not in tokens(field.text()):
            field.setText((field.text()+"、" if field.text() else "") + TYPES[i-1])

    def switch(self, i):
        self.parts[self.index] = self.body.toPlainText()
        self.index = i
        self.body.setPlainText(self.parts[i])

    def reload(self, i):
        self.selector.blockSignals(True)
        self.selector.clear()
        self.selector.addItems([f"片段 {n+1} / {len(self.parts)}" for n in range(len(self.parts))])
        self.selector.setCurrentIndex(i)
        self.selector.blockSignals(False)
        self.index = i
        self.body.setPlainText(self.parts[i])

    def append(self):
        self.parts[self.index] = self.body.toPlainText()
        self.parts.append("")
        self.reload(len(self.parts)-1)

    def split(self):
        cursor = self.body.textCursor()
        if cursor.atStart() or cursor.atEnd():
            return
        cursor.movePosition(cursor.MoveOperation.Start, cursor.MoveMode.KeepAnchor)
        pos = len(cursor.selectedText())
        text = self.body.toPlainText()
        self.parts[self.index:self.index+1] = [text[:pos], text[pos:]]
        self.reload(self.index+1)

    def merge(self):
        if self.index+1 < len(self.parts):
            self.parts[self.index] = self.body.toPlainText() + self.parts.pop(self.index+1)
            self.reload(self.index)

    def values(self):
        self.parts[self.index] = self.body.toPlainText()
        result = {k:f.text() for k,f in self.inputs.items()}
        result.update({k:f.currentText() for k,f in self.fields.items()})
        for k in ("clarity","impact"):
            result[k] = int(result[k]) if result[k].isdigit() else None
        if "噩梦" in tokens(result["types"]):
            result["nightmare"] = "是"
        return dict(result, parts=self.parts)


class DreamPage(QWidget):
    def __init__(self, page):
        super().__init__()
        self.page = page
        self.owner = page.owner
        self.store = page.store.dreams
        layout = QVBoxLayout(self)
        self.sleep_key = None
        self.sleep = QPushButton(clicked=self.choose_sleep)
        layout.addWidget(self.sleep)
        filters = QHBoxLayout()
        self.search = QLineEdit(placeholderText="日期、类型、情绪、标签或关键词 · 空格组合")
        self.clarity = combo(["全部清晰度","未知",*map(str,range(11))])
        filters.addWidget(self.search)
        filters.addWidget(self.clarity)
        layout.addLayout(filters)
        self.list = QListWidget()
        layout.addWidget(self.list)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        self.add = QPushButton("新增",clicked=lambda:self.edit(True))
        bar.addWidget(self.add)
        bar.addWidget(QPushButton("查看 / 补充",clicked=lambda:self.edit(False)))
        bar.addWidget(QPushButton("移入回收站",clicked=self.delete))
        self.tips = QCheckBox("桌宠简短反馈",checked=self.owner.settings.value("dream/tips",True,type=bool))
        self.tips.toggled.connect(lambda v:self.owner.settings.setValue("dream/tips",v))
        bar.addWidget(self.tips)
        self.note = QLabel(wordWrap=True)
        self.note.setTextFormat(Qt.PlainText)
        layout.addWidget(self.note)
        self.list.itemDoubleClicked.connect(lambda *_:self.edit(False))
        self.search.textChanged.connect(self.filter)
        self.clarity.currentIndexChanged.connect(self.filter)


    def refresh(self, key=None):
        current = key or self.sleep_key
        self.sleep_key = current if current in self.page.rows else None
        self.sleep.setText("选择睡眠段… · " + self.period_label(self.sleep_key))
        self.filter()

    def period_label(self, key):
        if not key:
            return "全部睡眠"
        row = self.page.rows[key]
        kind = "长睡眠" if row["type"] == "long" else "短睡眠"
        return f"{kind} · {row['start'].replace('T',' ')} — {row['end'].replace('T',' ')}"

    def choose_sleep(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("选择睡眠段")
        dialog.resize(560, 420)
        layout = QVBoxLayout(dialog)
        search = QLineEdit(placeholderText="搜索日期、时间或长短睡眠")
        layout.addWidget(search)
        periods = QListWidget()
        layout.addWidget(periods)
        keys = [None, *self.page.keys]
        periods.addItems([self.period_label(k) for k in keys])
        periods.setCurrentRow(keys.index(self.sleep_key))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        periods.itemDoubleClicked.connect(dialog.accept)
        layout.addWidget(buttons)

        def narrow(query):
            first = -1
            for i in range(periods.count()):
                item = periods.item(i)
                item.setHidden(query.strip() not in item.text())
                if not item.isHidden() and first == -1:
                    first = i
            periods.setCurrentRow(first)
            buttons.button(QDialogButtonBox.Ok).setEnabled(first >= 0)

        search.textChanged.connect(narrow)
        if self.owner.exec_dialog(dialog) and periods.currentRow() >= 0:
            self.sleep_key = keys[periods.currentRow()]
            self.refresh()
        dialog.deleteLater()

    def filter(self):
        self.list.clear()
        self.rows = []
        key = self.sleep_key
        self.add.setEnabled(bool(self.page.keys))
        for row in reversed(self.store.rows(key)):
            day = self.page.rows[row["sleep_id"]]["end"][:10]
            clarity = "未知" if row.get("clarity") is None else str(row["clarity"])
            if self.clarity.currentIndex() and clarity != self.clarity.currentText():
                continue
            haystack = " ".join([day,row["recall"],*(row.get(k,"") for k in FIELDS),*row.get("parts",[])]).casefold()
            if not all(t in haystack for t in self.search.text().casefold().split()):
                continue
            self.rows.append(row)
            self.list.addItem(f"{day} · {row['recall']} · {row.get('title') or '未命名'}\n创建 {row['created']}   修改 {row['modified']}")
        self.note.setText("" if self.rows else "暂无匹配记录。未填写梦境信息不参与回忆率统计。")

    def edit(self, new):
        i = self.list.currentRow()
        if not new and i < 0:
            return
        if new and not self.sleep_key:
            self.choose_sleep()
            if not self.sleep_key:
                return
        old = None if new else self.rows[i]
        key = self.sleep_key if new else old["sleep_id"]
        editor = DreamEditor(self,old or {})
        try:
            if not self.owner.exec_dialog(editor):
                return
            row = self.store.save(key,editor.values(),old)
        finally:
            editor.deleteLater()
        self.filter()
        self.page.trends()
        cue = "dream."+feedback(row,not new)
        self.note.setText(self.owner.copy_text(cue)+" "+self.owner.copy_text("dream.care"))
        if self.tips.isChecked():
            self.owner.pet_text("dream.care" if cue == "dream.nightmare" else cue, single=True)

    def delete(self):
        i = self.list.currentRow()
        if i >= 0:
            self.store.delete(self.rows[i])
            self.filter()
            self.page.trends()
