"""Local meal, drink and caffeine journal."""
import json
import sqlite3
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from pathlib import Path
from statistics import mean

from PySide6.QtCore import QDateTime, QItemSelectionModel
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateTimeEdit, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
    QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .life_stats import daily_execution
from .search_choice import SearchChoice
from .interface_copy import choose_file, confirm, message
from .nutrition import (BEVERAGES, FOOD_TYPES, KINDS, MEALS, NUTRIENTS, SOURCES, TYPES, associations, clean_food, intake,
                        known_totals, optional_number)
from .sleep_analysis import daily_sleep_totals, display_duration
from .sleep_page import date_field

SOURCES_TEXT = (
    '<a href="https://www.who.int/news-room/fact-sheets/detail/healthy-diet">WHO 饮食资料</a> · '
    '<a href="https://www.cdc.gov/healthy-weight-growth/water-healthy-drinks/">CDC 饮水资料</a> · '
    '<a href="https://pmc.ncbi.nlm.nih.gov/articles/PMC3805807/">咖啡因与睡眠研究</a>'
)


def button(layout, label, callback):
    control = QPushButton(label, autoDefault=False)
    control.clicked.connect(callback)
    layout.addWidget(control)
    return control


def choice(values, current=None):
    combo = SearchChoice("选择项目") if len(values) > 10 else QComboBox()
    for key, title in values.items():
        combo.addItem(title, key)
    combo.setCurrentIndex(max(0, combo.findData(current)))
    return combo


def field(form, label, value=None):
    entry = QLineEdit("" if value is None else str(value))
    form.addRow(label, entry)
    return entry


class Editor(QDialog):
    def __init__(self, owner, title):
        super().__init__(owner)
        self.owner = owner
        self.value = None
        self.setWindowTitle(title)
        body = QVBoxLayout(self)
        scroll = QScrollArea(widgetResizable=True)
        contents = QWidget()
        self.form = QFormLayout(contents)
        scroll.setWidget(contents)
        body.addWidget(scroll, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        body.addWidget(buttons)
        self.resize(560, 570)

    def save(self):
        try:
            self.value = self.collect()
        except (ValueError, TypeError) as error:
            message(self, "warning", self.windowTitle(), str(error))
            return
        self.accept()


class FoodEditor(Editor):
    def __init__(self, owner, row):
        super().__init__(owner, "食品及计量")
        self.name = field(self.form, "食品名称", row.get("name"))
        self.brand = field(self.form, "品牌", row.get("brand"))
        self.food_type = choice(FOOD_TYPES, row.get("food_type", "other"))
        self.form.addRow("食品类型", self.food_type)
        self.unit = field(self.form, "计量单位", row.get("unit"))
        self.unit.setPlaceholderText("g、mL、份、袋等")
        self.base = field(self.form, "每多少单位的营养值", row.get("base"))
        self.base.setPlaceholderText("例如 100 或 1 · 可留空")
        self.amount = field(self.form, "实际食用量（同单位）", row.get("amount"))
        self.source = choice({key: key for key in SOURCES}, row.get("source"))
        self.form.addRow("数据来源", self.source)
        self.reference = field(self.form, "出处或来源说明", row.get("reference"))
        self.favorite = QCheckBox("收藏食品", checked=bool(row.get("favorite")))
        self.form.addRow(self.favorite)
        existing = {(n, u): value for n, u, value in row.get("nutrients", [])}
        current_energy = "kJ" if ("能量", "kJ") in existing and existing.get(("能量", "kcal")) is None else "kcal"
        self.energy_unit = choice({"kcal": "kcal", "kJ": "kJ"}, current_energy)
        self.energy = QLineEdit("" if existing.get(("能量", current_energy)) is None
                                else str(existing["能量", current_energy]))
        energy_row = QHBoxLayout()
        energy_row.addWidget(self.energy, 1)
        energy_row.addWidget(self.energy_unit)
        self.form.addRow("能量", energy_row)
        self.standard = {(n, u): field(self.form, f"{n}（{u}）", existing.get((n, u)))
                         for n, u in NUTRIENTS.items() if n != "能量"}
        extra = "\n".join(f"{n} | {u} | {v if v is not None else ''}" for (n, u), v in existing.items()
                          if (n, u) not in self.standard and (n, u) not in (("能量", "kJ"), ("能量", "kcal")))
        self.extra = QPlainTextEdit(extra, placeholderText="每行：名称 | 单位 | 数值（可空）")
        self.extra.setFixedHeight(85)
        self.form.addRow("其他营养", self.extra)

    def collect(self):
        nutrients = [[n, u, editor.text().strip()] for (n, u), editor in self.standard.items()
                     if editor.text().strip()]
        if self.energy.text().strip():
            nutrients.append(["能量", self.energy_unit.currentData(), self.energy.text().strip()])
        for line in self.extra.toPlainText().splitlines():
            if line.strip():
                parts = [value.strip() for value in line.split("|")]
                if len(parts) != 3:
                    raise ValueError("其他营养每行须为：名称 | 单位 | 数值。")
                nutrients.append(parts)
        return clean_food(dict(name=self.name.text(), brand=self.brand.text(), unit=self.unit.text(),
                               base=self.base.text().strip(), amount=self.amount.text().strip(), source=self.source.currentData(),
                               reference=self.reference.text(), favorite=self.favorite.isChecked(),
                               food_type=self.food_type.currentData(), nutrients=nutrients))


class EntryEditor(Editor):
    def __init__(self, page, record, *, combo=False):
        super().__init__(page, "编辑餐食组合" if combo else "饮食记录")
        self.page, self.combo = page, combo
        self.record = record
        self.items = list(record.get("items", []))
        self.name = field(self.form, "名称", record.get("name"))
        if not combo:
            types = {key: label for key, label in KINDS.items() if (key == "meal" and page.config["enabled"]) or
                     (key in ("water", "drink") and page.config["water"]) or
                     (key == "caffeine" and page.config["caffeine"]) or key == record.get("kind")}
            self.kind = choice(types, record.get("kind"))
            self.meal = choice(MEALS, record.get("meal", "other"))
            self.at = QDateTimeEdit(QDateTime(datetime.fromisoformat(record["at"])) if record.get("at")
                                    else QDateTime.currentDateTime(), calendarPopup=True, displayFormat="yyyy-MM-dd HH:mm")
            for label, widget in (("分类", self.kind), ("餐次", self.meal), ("时间", self.at)):
                self.form.addRow(label, widget)
            self.ml = field(self.form, "饮品容量（mL）", record.get("ml"))
            self.cost = field(self.form, "花费", record.get("cost"))
            self.beverage = choice(BEVERAGES, record.get("beverage", "other"))
            self.form.addRow("饮品或咖啡因来源", self.beverage)
            self.caffeine = field(self.form, "额外咖啡因（mg）", record.get("caffeine"))
            self.caffeine.setPlaceholderText("食品明细已含咖啡因时留空，避免重复计入")
            self.source = choice({key: key for key in SOURCES}, record.get("source", "用户估算"))
            self.form.addRow("额外咖啡因来源", self.source)
            self.caffeine.setEnabled(page.config["caffeine"])
            self.source.setEnabled(page.config["caffeine"])
            self.place = field(self.form, "地点", record.get("place"))
            self.note = field(self.form, "备注", record.get("note"))
        foods = sorted(page.store.rows("nutrition_food"), key=lambda item: (not item["favorite"], item["name"]))
        self.foods = choice({item["id"]: f"{'★ ' if item['favorite'] else ''}{item['name']} · {item['brand']}"
                             for item in foods})
        self.food_rows = {item["id"]: item for item in foods}
        pick = QHBoxLayout()
        pick.addWidget(self.foods, 1)
        button(pick, "加食品", self.pick_food).setEnabled(bool(foods))
        button(pick, "手动添加", self.add_food)
        self.form.addRow("食物", pick)
        if not combo:
            presets = page.store.rows("nutrition_combo")
            self.combos = choice({item["id"]: item["name"] for item in presets})
            self.combo_rows = {item["id"]: item for item in presets}
            pick = QHBoxLayout()
            pick.addWidget(self.combos, 1)
            button(pick, "加入组合", self.add_combo).setEnabled(bool(presets))
            self.form.addRow(pick)
        self.list = QListWidget()
        self.list.setMinimumHeight(100)
        self.form.addRow(self.list)
        actions = QHBoxLayout()
        button(actions, "编辑所选", self.edit_food)
        button(actions, "移除所选", self.remove_food)
        self.form.addRow(actions)
        self.refresh_items()

    def refresh_items(self):
        self.list.clear()
        for item in self.items:
            totals = " · ".join(f"{key[0]} {value:.3g} {key[1]}" for key, value in intake(item).items())
            amount = "用量未知" if item["amount"] is None else f"{item['amount']:g} {item['unit']}"
            self.list.addItem(f"{item['name']} · {amount} · {totals or '摄入量未算出'}")

    def edit_item(self, item, index=None):
        editor = FoodEditor(self, item)
        if self.page.owner.exec_dialog(editor):
            if index is None:
                self.items.append(editor.value)
            else:
                self.items[index] = editor.value
            self.refresh_items()
        editor.deleteLater()

    def pick_food(self):
        self.edit_item(self.food_rows[self.foods.currentData()])

    def add_food(self):
        self.edit_item({})

    def edit_food(self):
        index = self.list.currentRow()
        if index >= 0:
            self.edit_item(self.items[index], index)

    def remove_food(self):
        index = self.list.currentRow()
        if index >= 0:
            self.items.pop(index)
            self.refresh_items()

    def add_combo(self):
        self.items.extend(self.combo_rows[self.combos.currentData()]["items"])
        self.refresh_items()

    def collect(self):
        result = dict(self.record, name=self.name.text().strip(), items=self.items)
        if not result["name"]:
            raise ValueError("请填写名称。")
        if not self.combo:
            result.update(kind=self.kind.currentData(), meal=self.meal.currentData(),
                          at=self.at.dateTime().toString("yyyy-MM-dd'T'HH:mm:ss"),
                          ml=optional_number(self.ml.text().strip()), cost=optional_number(self.cost.text().strip()),
                          beverage=self.beverage.currentData(), caffeine=optional_number(self.caffeine.text().strip()), source=self.source.currentData(),
                          place=self.place.text(), note=self.note.text())
            if not self.page.config["caffeine"] and "id" not in result:
                result["caffeine"] = None
        elif not self.items:
            raise ValueError("组合至少需要一种食品。")
        return result


class NutritionSettings(Editor):
    def __init__(self, page):
        super().__init__(page, "饮食健康设置")
        self.config = page.config
        self.flags = {}
        for key, label in (("enabled", "启用饮食记录与三餐窗口"), ("water", "启用饮水管理"),
                           ("caffeine", "启用咖啡因管理"), ("meals_alert", "用餐窗口提醒"),
                           ("water_alert", "定时饮水提醒"), ("break_alert", "番茄钟休息时提醒饮水"),
                           ("caffeine_alert", "睡前咖啡因参考时间提醒")):
            editor = QCheckBox(label, checked=self.config[key])
            self.flags[key] = editor
            self.form.addRow(editor)
        self.water_goal = field(self.form, "饮用水记录目标（mL，0 为关闭）", self.config["water_goal"])
        self.quick = field(self.form, "快捷饮水量（逗号分隔）", ", ".join(map(str, self.config["quick_water"])))
        self.water_interval = field(self.form, "饮水提醒间隔（分钟）", self.config["water_interval"])
        self.caffeine_hours = field(self.form, "睡前参考间隔（小时）", self.config["caffeine_hours"])
        self.windows = {key: field(self.form, f"{MEALS[key]}（开始、结束、分钟）", ", ".join(map(str, values)))
                        for key, values in self.config["windows"].items()}
        self.targets = {key: field(self.form, f"{key}（{unit}）每日参考下限,上限",
                                   ", ".join("" if n is None else str(n) for n in self.config["targets"].get(key, (None, None))))
                        for key, unit in NUTRIENTS.items()}

    def collect(self):
        from .nutrition import clean_config

        def parts(editor):
            return [value.strip() for value in editor.text().replace("，", ",").split(",")]

        config = {key: box.isChecked() for key, box in self.flags.items()}
        config.update(water_goal=int(self.water_goal.text()), water_interval=int(self.water_interval.text()),
                      caffeine_hours=int(self.caffeine_hours.text()),
                      quick_water=[int(value) for value in parts(self.quick) if value], windows={}, targets={})
        for key, editor in self.windows.items():
            start, end, length = parts(editor)
            config["windows"][key] = (start, end, int(length))
        for key, editor in self.targets.items():
            if not editor.text().strip():
                continue
            bounds = [optional_number(value) for value in parts(editor)]
            if any(value is not None for value in bounds):
                config["targets"][key] = bounds
        return clean_config(config)


class NutritionPage(QWidget):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner, self.store = owner, owner.store.nutrition
        self.config = self.store.config()
        self.last_tick = None
        self.tables = {}
        self.visible_rows = {}
        layout = QVBoxLayout(self)
        toolbar = QHBoxLayout()
        button(toolbar, "饮食健康设置", self.settings_dialog)
        button(toolbar, "导入 JSON…", self.import_file)
        button(toolbar, "导出 JSON…", self.export_file)
        toolbar.addStretch()
        layout.addLayout(toolbar)
        self.status = QLabel(wordWrap=True)
        layout.addWidget(self.status)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        for title, kind, headers in (
            ("饮食记录", TYPES[0], ("时间", "分类 / 餐次", "名称", "饮品 / 支出")),
            ("食品库", TYPES[1], ("名称", "类型", "品牌", "数据来源", "基准")),
            ("餐食组合", TYPES[2], ("名称", "食品")),
        ):
            page = QWidget()
            panel = QVBoxLayout(page)
            if kind == TYPES[1]:
                self.search = QLineEdit(placeholderText="搜索食品、品牌或来源")
                self.search.textChanged.connect(self.refresh_tables)
                panel.addWidget(self.search)
            table = QTableWidget(0, len(headers))
            table.setHorizontalHeaderLabels(headers)
            table.horizontalHeader().setStretchLastSection(True)
            table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
            table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            table.cellDoubleClicked.connect(lambda *_, key=kind: self.edit(key))
            self.tables[kind] = table
            panel.addWidget(table)
            controls = QHBoxLayout()
            add = button(controls, "新增", lambda checked=False, key=kind: self.edit(key, new=True))
            edit = button(controls, "编辑", lambda checked=False, key=kind: self.edit(key))
            remove = button(controls, "移入回收站", lambda checked=False, key=kind: self.delete(key))
            if kind == TYPES[1]:
                self.food_single_buttons = (add, edit)
                self.food_delete = remove
                self.food_manage = QPushButton("管理", checkable=True)
                self.food_manage.toggled.connect(self.set_food_management)
                controls.addWidget(self.food_manage)
                self.food_preview = button(controls, "预览所选 JSON…", self.preview_foods)
                self.food_preview.hide()
            if kind == TYPES[0]:
                button(controls, "保存为组合", self.save_combo)
            controls.addStretch()
            panel.addLayout(controls)
            if kind == TYPES[0]:
                self.quick_row = QHBoxLayout()
                panel.addLayout(self.quick_row)
            self.tabs.addTab(page, title)
        chart = QWidget()
        body = QVBoxLayout(chart)
        controls = QHBoxLayout()
        self.period = choice({1: "今日", 7: "最近 7 天", 30: "最近 30 天", 0: "本月", -1: "自定义日期"}, 7)
        self.first = date_field(date.today() - timedelta(days=6))
        self.last = date_field(date.today())
        self.metric_choice = choice({**{key: f"{key}（{unit}）" for key, unit in NUTRIENTS.items()},
                              "饮用水": "饮用水（mL）", "其他饮品": "其他饮品（mL）", "花费": "饮食支出",
                              "餐次": "用餐记录数", "睡眠": "睡眠（小时）", "专注": "专注（分钟）",
                              "完成": "完成日程数"})
        for widget in (self.period, self.first, self.last, self.metric_choice):
            controls.addWidget(widget)
        body.addLayout(controls)
        self.chart = QTableWidget(0, 6)
        self.chart.setHorizontalHeaderLabels(("日期", "已知值", "睡眠 h", "专注 min", "日程", "相对本区间最大值"))
        self.chart.horizontalHeader().setStretchLastSection(True)
        self.chart.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        body.addWidget(self.chart, 2)
        self.report = QPlainTextEdit(readOnly=True)
        body.addWidget(self.report, 1)
        sources = QLabel(SOURCES_TEXT, openExternalLinks=True)
        body.addWidget(sources)
        self.tabs.addTab(chart, "统计与关联")
        for signal in (self.period.currentIndexChanged, self.first.dateChanged, self.last.dateChanged,
                       self.metric_choice.currentIndexChanged):
            signal.connect(self.refresh_trends)
        self.tabs.currentChanged.connect(self.refresh_trends)
        self.refresh()

    def query(self, callback, *, refresh=True):
        try:
            result = callback()
        except (OSError, sqlite3.Error, ValueError) as error:
            message(self, "warning", "饮食健康", str(error))
            return None
        if refresh:
            self.refresh()
        return result

    def refresh(self, key=None):
        self.config = self.store.config()
        self.status.setText("饮食、饮水和咖啡因均已停用，历史记录仍可查看和导出。")
        self.status.setVisible(not any(self.config[key] for key in ("enabled", "water", "caffeine")))
        self.refresh_tables()
        while self.quick_row.count():
            item = self.quick_row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if self.config["water"]:
            for amount in self.config["quick_water"]:
                button(self.quick_row, f"+ {amount} mL 水", lambda checked=False, ml=amount: self.add_water(ml))
            self.quick_row.addStretch()
        if key:
            for index, row in enumerate(self.visible_rows[TYPES[0]]):
                if row["id"] == key:
                    self.tabs.setCurrentIndex(0)
                    self.tables[TYPES[0]].selectRow(index)
                    break
        self.refresh_trends()

    def refresh_tables(self):
        for kind, table in self.tables.items():
            selection = {row["id"] for row in self.selected_foods()} if kind == TYPES[1] else set()
            selected = self.selected(kind) if kind != TYPES[1] else None
            if kind == TYPES[1]:
                table.clearSelection()
            records = self.store.rows(kind)
            if kind == TYPES[1]:
                query = self.search.text().strip().casefold()
                records = [row for row in records if query in " ".join(
                    [*(row[key] for key in ("name", "brand", "source", "reference")),
                     FOOD_TYPES.get(row.get("food_type"), "其他")]).casefold()]
                records.sort(key=lambda row: (not row["favorite"], row["name"].casefold()))
            self.visible_rows[kind] = records
            table.setRowCount(len(records))
            for index, row in enumerate(records):
                if kind == TYPES[0]:
                    extra = " · ".join(f"{row[key]:g} {unit}" for key, unit in (("ml", "mL"), ("cost", "支出"))
                                       if row[key] is not None)
                    category = KINDS[row["kind"]]
                    if row["kind"] == "meal":
                        category += f" / {MEALS[row['meal']]}"
                    elif row["kind"] in ("caffeine", "drink"):
                        category += f" / {BEVERAGES[row['beverage']]}"
                    cols = (row["at"].replace("T", " "), category, row["name"], extra or "—")
                elif kind == TYPES[1]:
                    cols = (("★ " if row["favorite"] else "") + row["name"], FOOD_TYPES.get(row.get("food_type"), "其他"),
                            row["brand"], row["source"],
                            f"每 {row['base']:g} {row['unit']}" if row["base"] else "—")
                else:
                    cols = (row["name"], "、".join(item["name"] for item in row["items"]))
                for column, value in enumerate(cols):
                    table.setItem(index, column, QTableWidgetItem(value))
                if row["id"] in selection:
                    table.selectionModel().select(table.model().index(index, 0),
                                                  QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
                elif selected and row["id"] == selected["id"]:
                    table.selectRow(index)

    def set_food_management(self, active):
        table = self.tables[TYPES[1]]
        table.clearSelection()
        table.setSelectionMode(table.SelectionMode.MultiSelection if active else table.SelectionMode.SingleSelection)
        self.food_manage.setText("完成管理" if active else "管理")
        self.food_delete.setText("批量移入回收站" if active else "移入回收站")
        self.food_preview.setVisible(active)
        for control in self.food_single_buttons:
            control.setEnabled(not active)

    def selected_foods(self):
        table = self.tables[TYPES[1]]
        rows = self.visible_rows.get(TYPES[1], [])
        return [rows[index.row()] for index in table.selectionModel().selectedRows()
                if 0 <= index.row() < len(rows)]

    def preview_foods(self):
        rows = self.selected_foods()
        if not rows:
            return
        payload = json.dumps({"version": 1, TYPES[1]: rows}, ensure_ascii=False, indent=2) + "\n"
        dialog = QDialog(self)
        dialog.setWindowTitle(f"预览食品 JSON · {len(rows)} 项")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QPlainTextEdit(payload, readOnly=True))
        actions = QHBoxLayout()
        actions.addStretch()

        def export_selected():
            path = choose_file(dialog, "导出所选食品 JSON", "JSON (*.json)", filename="所选食品.json")
            if path:
                self.query(lambda: Path(path).write_text(payload, encoding="utf-8"), refresh=False)

        button(actions, "导出 JSON…", export_selected)
        button(actions, "关闭", dialog.reject)
        layout.addLayout(actions)
        dialog.resize(620, 480)
        self.owner.exec_dialog(dialog)
        dialog.deleteLater()

    def selected(self, kind):
        if kind == TYPES[1]:
            return next(iter(self.selected_foods()), None)
        index = self.tables[kind].currentRow()
        records = self.visible_rows.get(kind, [])
        return records[index] if 0 <= index < len(records) else None

    def edit(self, kind, *, new=False, initial=None):
        if kind == TYPES[1] and self.food_manage.isChecked():
            return
        if (kind == TYPES[0] and not any(self.config[key] for key in ("enabled", "water", "caffeine"))
                or kind != TYPES[0] and not self.config["enabled"]):
            return
        row = initial if initial is not None else {} if new else self.selected(kind)
        if row is None:
            return
        editor = FoodEditor(self, row) if kind == TYPES[1] else EntryEditor(self, row, combo=kind == TYPES[2])
        if self.owner.exec_dialog(editor):
            self.query(lambda: self.store.save(kind, dict(row, **editor.value)))
        editor.deleteLater()

    def delete(self, kind):
        if kind == TYPES[1] and self.food_manage.isChecked():
            rows = self.selected_foods()
            if rows and confirm(self, "移入回收站", f"将选中的 {len(rows)} 项食品移入回收站？"):
                self.query(lambda: self.store.delete_many(kind, (row["id"] for row in rows), datetime.now()))
            return
        row = self.selected(kind)
        if row and confirm(self, "移入回收站", f"将「{row['name']}」移入回收站？"):
            self.query(lambda: self.store.delete(kind, row["id"], datetime.now()))

    def save_combo(self):
        row = self.selected(TYPES[0])
        if row and row["items"]:
            self.edit(TYPES[2], initial=dict(name=row["name"], items=row["items"]))

    def add_water(self, ml):
        self.query(lambda: self.store.save(TYPES[0], dict(name="饮用水", kind="water", ml=ml,
                                                         at=datetime.now().isoformat(timespec="seconds"))))

    def settings_dialog(self):
        editor = NutritionSettings(self)
        if self.owner.exec_dialog(editor):
            self.query(lambda: self.store.set_config(editor.value))
        editor.deleteLater()

    def import_file(self):
        path = choose_file(self, "导入饮食健康 JSON", "JSON (*.json)")
        if path:
            count = self.query(lambda: self.store.import_data(json.loads(Path(path).read_text(encoding="utf-8-sig"))))
            if count is not None:
                message(self, "information", "饮食健康", f"新增 {count} 条，本地已有记录保留。")

    def export_file(self):
        path = choose_file(self, "导出饮食健康 JSON", "JSON (*.json)", filename="饮食健康.json")
        if path:
            self.query(lambda: Path(path).write_text(json.dumps(self.store.export(), ensure_ascii=False, indent=2),
                                                       encoding="utf-8"), refresh=False)

    def refresh_trends(self):
        span = self.period.currentData()
        self.first.setEnabled(span < 0)
        self.last.setEnabled(span < 0)
        first, last = (self.first.date().toPython(), self.last.date().toPython()) if span < 0 else (
            date.today() - timedelta(days=span - 1) if span else date.today().replace(day=1), date.today())
        if first > last or (last - first).days > 365:
            self.chart.setRowCount(0)
            self.report.setPlainText("请选择顺序正确、最长 366 天的日期区间。")
            return
        rows = self.store.rows(TYPES[0], first, last)
        grouped = defaultdict(list)
        for row in rows:
            grouped[row["at"][:10]].append(row)
        sleep = self.owner.store.sleep.records(first=first, last=last + timedelta(days=1))
        totals = daily_sleep_totals(sleep.values())
        nights = {}
        for row in sleep.values():
            key = row["start"][:10]
            if row["type"] == "long" and (key not in nights or row["sleep_seconds"] > nights[key]["sleep_seconds"]):
                nights[key] = row

        def readings(items):
            nutrients, _, _ = known_totals(items)
            values = {name: nutrients.get((name, unit)) for name, unit in NUTRIENTS.items()}
            for kind, label in (("water", "饮用水"), ("drink", "其他饮品")):
                known = [row["ml"] for row in items if row["kind"] == kind and row["ml"] is not None]
                values[label] = sum(known) if known else None
            costs = [row["cost"] for row in items if row["cost"] is not None]
            values["花费"] = sum(costs) if costs else None
            values["餐次"] = sum(row["kind"] == "meal" for row in items) if items else None
            return values

        points, caffeine_pairs, meal_pairs, fatigue_pairs, timing_fatigue_pairs = [], [], [], [], []
        regularity_pairs = []
        meal_midpoints = {}
        for meal, (opens, closes, _length) in self.config["windows"].items():
            beginning, ending = time.fromisoformat(opens), time.fromisoformat(closes)
            meal_midpoints[meal] = (beginning.hour * 60 + beginning.minute + ending.hour * 60 + ending.minute) / 2
        plan_completed = plan_total = focus_minutes = 0
        execution = daily_execution(self.owner.store, first, last, focus=self.owner.widgets.options.pomodoro_enabled)
        metric = self.metric_choice.currentData()
        meal_times = defaultdict(list)
        for offset in range((last - first).days + 1):
            day = first + timedelta(days=offset)
            key = day.isoformat()
            items = grouped[key]
            values = readings(items)
            night = nights.get(key)
            meals = [row for row in items if row["kind"] == "meal"]
            for row in meals:
                minutes = time.fromisoformat(row["at"][11:])
                meal_times[row["meal"]].append(minutes.hour * 60 + minutes.minute)
            if night and values["咖啡因"] is not None:
                caffeine_pairs.append((values["咖啡因"], night["sleep_seconds"]))
                if "fatigue" in night:
                    fatigue_pairs.append((values["咖啡因"], night["fatigue"]))
            if night and meals:
                offsets = [abs(int(row["at"][11:13]) * 60 + int(row["at"][14:16]) - meal_midpoints[row["meal"]])
                           for row in meals if row["meal"] in meal_midpoints]
                if offsets:
                    regularity_pairs.append((mean(offsets), night["sleep_seconds"]))
                latest = max(row["at"] for row in meals)
                if latest <= night["start"]:
                    gap = (datetime.fromisoformat(night["start"]) - datetime.fromisoformat(latest)).total_seconds() / 60
                    meal_pairs.append((gap, night["sleep_seconds"]))
                    if "fatigue" in night:
                        timing_fatigue_pairs.append((gap, night["fatigue"]))
            values["睡眠"] = totals[key] / 3600 if key in totals else None
            point = execution.get(day, {})
            values["专注"] = point.get("focus")
            values["完成"] = point.get("done")
            plan_completed += point.get("done", 0)
            plan_total += point.get("planned", 0)
            focus_minutes += point.get("focus", 0)
            points.append((key, values[metric], values["睡眠"], values["专注"], values["完成"], point.get("planned")))
        self.chart.clearContents()
        self.chart.setRowCount(len(points))
        maximum = max((point[1] for point in points if point[1] is not None), default=0)
        for index, (day, value, slept, focused, done, planned) in enumerate(points):
            self.chart.setItem(index, 0, QTableWidgetItem(day))
            self.chart.setItem(index, 1, QTableWidgetItem("无记录" if value is None else f"{value:.4g}"))
            self.chart.setItem(index, 2, QTableWidgetItem("—" if slept is None else f"{slept:.2f}"))
            self.chart.setItem(index, 3, QTableWidgetItem(f"{focused:.1f}" if focused is not None else "—"))
            self.chart.setItem(index, 4, QTableWidgetItem("—" if done is None else f"{done}/{planned}"))
            if value is not None:
                bar = QProgressBar(maximum=100, value=round(value * 100 / maximum) if maximum else 0,
                                   textVisible=False)
                bar.setAccessibleName(f"{day} {metric} {value:.4g}")
                self.chart.setCellWidget(index, 5, bar)
        values, counts, components = known_totals(rows)
        summary = ["营养合计仅含可计算的已知值。明细缺失时，统计可能低估；未知项保留为空。",
                   f"{first} 至 {last} · {len(rows)} 条记录"]
        for key in dict.fromkeys([*NUTRIENTS.items(), *values.keys()]):
            name, unit = key
            total = f"{values[key]:.4g} {unit}（{counts[key]}/{components} 项明细）" if key in values else "未知"
            bounds = self.config["targets"].get(name)
            if bounds:
                total += " · 每日个人参考 " + "–".join("—" if n is None else f"{n:g}" for n in bounds) + f" {unit}"
            summary.append(f"{name}  {total}")
        for key, label in MEALS.items():
            if minutes := meal_times[key]:
                typical = round(sum(minutes) / len(minutes))
                spread = max(minutes) - min(minutes)
                summary.append(f"{label} {len(minutes)} 次 · 平均 {typical//60:02d}:{typical%60:02d} · 时段跨度 {spread} 分钟")
        costs = [row["cost"] for row in rows if row["cost"] is not None]
        summary.append(f"支出合计 {sum(costs):g}（{len(costs)}/{len(rows)} 条已知）" if costs else "支出未记录")
        drinks = readings(rows)
        for label in ("饮用水", "其他饮品"):
            if drinks[label] is not None:
                summary.append(f"{label}合计 {drinks[label]:g} mL")
        today_water = readings(self.store.rows(TYPES[0], date.today(), date.today()))["饮用水"]
        if self.config["water"] and self.config["water_goal"]:
            amount = "未记录" if today_water is None else f"{today_water:g} mL"
            summary.append(f"今日饮用水 {amount} / 记录目标 {self.config['water_goal']} mL")
        if first == last:
            for name, (lower, upper) in self.config["targets"].items():
                key = name, NUTRIENTS[name]
                if key not in values or counts[key] < components:
                    continue
                total = values[key]
                relation = "低于" if lower is not None and total < lower else "高于" if upper is not None and total > upper else "处于"
                summary.append(f"{name}已记录量{relation}个人参考范围。")
        focus_text = f"{focus_minutes:.1f} 分钟" if any("focus" in p for p in execution.values()) else "无记录"
        plan_text = f"{plan_completed}/{plan_total}" if plan_total else "无记录"
        summary.extend(("", "历史关联（仅用已记录的配对数据，相关性不能说明因果）",
                        "咖啡因已知量 / 当晚主睡眠：" + associations(caffeine_pairs),
                        "咖啡因已知量 / 醒后疲劳：" + associations(fatigue_pairs),
                        "末餐至主睡眠间隔 / 当晚主睡眠：" + associations(meal_pairs),
                        "末餐至主睡眠间隔 / 醒后疲劳：" + associations(timing_fatigue_pairs),
                        "三餐时间偏离窗口中点 / 当晚主睡眠：" + associations(regularity_pairs),
                        f"同期已记录睡眠 {display_duration(sum(totals.get(point[0], 0) for point in points))} · "
                        f"番茄钟专注 {focus_text} · 日程完成 {plan_text}",
                        "参考建议：观察多日规律，保持食物多样和日常饮水。可按自己的作息调整记录目标。"))
        if self.config["caffeine"]:
            summary.append(self.caffeine_guidance(datetime.now()))
        self.report.setPlainText("\n".join(summary))

    def caffeine_cutoff(self, today):
        bedtime = time.fromisoformat(self.owner.widgets.options.bedtime)
        night = datetime.combine(today + timedelta(days=bedtime < time(6)), bedtime)
        return night - timedelta(hours=self.config["caffeine_hours"])

    def caffeine_guidance(self, now):
        cutoff = self.caffeine_cutoff(now.date())
        first = now.date() - timedelta(days=3)
        recent = self.owner.store.sleep.records(first=first, last=now.date())
        totals = daily_sleep_totals(recent.values())
        short = sum(seconds < self.owner.sleep_page.target() * 60 for seconds in totals.values())
        note = (f"近期有记录的 {len(totals)} 天中，{short} 天低于个人睡眠目标。"
                if totals else "近期睡眠记录不足。")
        return (f"按计划就寝计算，今天的咖啡因参考截止为 {cutoff:%m-%d %H:%M}。"
                f"{note}如果发现晚喝影响睡眠，可尝试提早。参考研究使用固定剂量，"
                "实际反应随用量、时机及个人而异。")

    def notify(self, key, **values):
        from .theme_engine import phrasing
        if self.owner.fullscreen_silent:
            return
        self.owner.notify("饮食健康", self.owner.copy_text(key, **values), page=self.owner.pages.indexOf(self))
        pet = self.owner.desktop_pet
        if pet.skin is not None:
            tone = self.owner.text_tone(pet.skin.id.split("/")[1])
            self.owner.pet_text(key, **values)

    def tick(self, now):
        config = self.config
        minute = now.replace(second=0, microsecond=0)
        if self.last_tick == minute:
            return
        self.last_tick = minute
        try:
            today = now.date()
            day = today.isoformat()
            if config["enabled"] and config["meals_alert"]:
                recorded = {record["meal"] for record in self.store.rows(TYPES[0], today, today)
                            if record["kind"] == "meal"}
                for key, (start, _end, _length) in config["windows"].items():
                    if key not in recorded and minute.time() == time.fromisoformat(start):
                        if self.store.claim(f"{day}:{key}", now):
                            self.notify(f"nutrition.{key}")
            routine = self.owner.widgets.options
            wake = time.fromisoformat(routine.wake_time)
            bed = time.fromisoformat(routine.bedtime)
            awake = wake <= now.time() < bed if wake < bed else now.time() >= wake or now.time() < bed
            if config["water"] and config["water_alert"] and awake:
                elapsed = (now.hour * 60 + now.minute - wake.hour * 60 - wake.minute) % 1440
                if elapsed >= config["water_interval"] and elapsed % config["water_interval"] == 0:
                    if self.store.claim(f"{minute.isoformat()}:water", now):
                        self.notify("nutrition.water")
            if config["caffeine"] and config["caffeine_alert"] and awake:
                cutoffs = [self.caffeine_cutoff(today), self.caffeine_cutoff(today + timedelta(days=1))]
                if any(minute == stamp.replace(second=0, microsecond=0) for stamp in cutoffs):
                    if self.store.claim(f"{day}:caffeine", now):
                        self.notify("nutrition.caffeine")
        except sqlite3.Error:
            return

    def break_reminder(self):
        if self.config["water"] and self.config["break_alert"]:
            self.notify("nutrition.rest")
