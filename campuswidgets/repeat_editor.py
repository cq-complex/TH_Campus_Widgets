from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QSpinBox, QWidget

from .event_options import INTERVAL_FIELDS, REPEAT_MODES


class RepeatEditor:
    def __init__(self, form, title, rule=None, *, interval_fields=INTERVAL_FIELDS):
        rule = rule or {}
        self.mode = QComboBox()
        self.mode.addItem("不重复", None)
        for key, label in REPEAT_MODES.items():
            self.mode.addItem(label, key)
        self.mode.setCurrentIndex(max(0, self.mode.findData(rule.get("mode"))))
        form.addRow(title, self.mode)
        days = QWidget()
        row = QHBoxLayout(days)
        row.setContentsMargins(0, 0, 0, 0)
        self.weekdays = [QCheckBox(label, checked=index in rule.get("weekdays", []))
                         for index, label in enumerate(("周一", "周二", "周三", "周四", "周五", "周六", "周日"))]
        for control in self.weekdays:
            row.addWidget(control)
        self.weeks = QSpinBox(minimum=1, maximum=520, value=rule.get("weeks", 2), suffix=" 周")
        custom = QWidget()
        row = QHBoxLayout(custom)
        row.setContentsMargins(0, 0, 0, 0)
        self.parts = {}
        for key, label, maximum in interval_fields:
            field = QSpinBox(maximum=maximum, value=rule.get(key, 0), suffix=f" {label}")
            row.addWidget(field)
            self.parts[key] = field
        repeat_rows = {"weekdays": days, "weeks": self.weeks, "custom": custom}
        for key, label in (("weekdays", "重复星期"), ("weeks", "重复周数"), ("custom", "重复间隔")):
            form.addRow(label, repeat_rows[key])

        def sync_repeat():
            mode = self.mode.currentData()
            for key, widget in repeat_rows.items():
                form.setRowVisible(widget, mode == key)

        self.mode.currentIndexChanged.connect(sync_repeat)
        sync_repeat()

    def rule(self):
        mode = self.mode.currentData()
        rule = {"mode": mode}
        if mode == "weekdays":
            rule["weekdays"] = [index for index, control in enumerate(self.weekdays) if control.isChecked()]
        elif mode == "weeks":
            rule["weeks"] = self.weeks.value()
        elif mode == "custom":
            rule.update({key: field.value() for key, field in self.parts.items()})
        return rule if mode else None
