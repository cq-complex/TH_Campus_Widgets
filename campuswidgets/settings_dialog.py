from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, QSize, Qt, QTime
from PySide6.QtGui import QColor, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGridLayout, QGroupBox, QLabel,
    QDoubleSpinBox, QFrame, QHBoxLayout, QLineEdit, QMessageBox, QPushButton, QScrollArea, QSpinBox,
    QTabWidget, QTextBrowser, QTimeEdit, QVBoxLayout, QWidget,
)

from .search_choice import SearchChoice
from . import __version__
from .theme_engine import ACCENTS, PRESETS, TONES
from .theme_engine import DEFAULT_DAY_THRESHOLD
from .theme_engine import DIALECTS
from .data import KINDS
from .display import RESTART_DISPLAY_LABEL
from .event_editor import EventColorDialog, PRIORITIES, event_priority_default
from .pomodoro import PROGRESS_MODES
from .pet_state import MAX_PET_SIZE, MIN_PET_SIZE, PetOptions
from .pet_dialog import PetDialog, crop_pet_thumbnail
from .pet_resources_dialog import PetResourcesDialog
from .interface_copy import choose_file, message, rephrase_widgets
from .retention import RETENTION_FIELDS, Retention
from .reset_dialog import ResetWarningDialog
from .term_manager import TermManagerDialog
from .theme_dialog import ThemeDialog
from .theme_rotation_dialog import ThemeRotationDialog
from .typography import DEFAULT_FONT_SIZE, MAX_FONT_SIZE, MIN_FONT_SIZE
from .course_options import DurationInput
from .todo import MAX_RECYCLE_HOURS
from .widgets import QUOTA_PROVIDERS, WidgetOptions


class SettingsDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window_owner = window
        self.setWindowTitle("CampusWidgets 设置")
        self.setMinimumWidth(485)
        outer = QVBoxLayout(self)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs, 1)

        appearance = self.page("外观")
        self.theme_button = self.command("浏览主题…", self.show_themes)
        appearance.addRow("更改主题", self.theme_button)
        self.button(appearance, "随机主题…", self.show_theme_rotation)
        self.colors = self.choice(appearance, "更改主题颜色", {key: item.label for key, item in ACCENTS.items()},
                                  window.theme_color, self.set_color)
        for index, color in enumerate(ACCENTS.values()):
            swatch = QPixmap(12, 12)
            swatch.fill(QColor(color.light))
            self.colors.setItemIcon(index, QIcon(swatch))
        self.tones = self.choice(appearance, "更改语气风格", TONES, window.tone, self.set_tone)
        self.appearance_form = appearance
        self.dialect_toggle = QCheckBox()
        self.dialect_toggle.setProperty("tone_dynamic", True)
        self.dialect_toggle.toggled.connect(lambda enabled: window.set_dialect_enabled(window.tone, enabled))
        appearance.addRow("特殊效果", self.dialect_toggle)
        self.choice(appearance, "明暗模式", {"system": "跟随系统", "light": "浅色", "dark": "深色"},
                    window.theme_mode, window.set_theme_mode)
        font_controls = QWidget()
        font_row = QHBoxLayout(font_controls)
        font_row.setContentsMargins(0, 0, 0, 0)
        self.font_size = QSpinBox()
        self.font_size.setRange(MIN_FONT_SIZE, MAX_FONT_SIZE)
        self.font_size.setSuffix(" 像素")
        self.font_size.setValue(window.font_size)
        self.font_size.valueChanged.connect(window.set_font_size)
        font_row.addWidget(self.font_size)
        self.reset_font_button = self.command("恢复默认字号", lambda: self.font_size.setValue(DEFAULT_FONT_SIZE))
        font_row.addWidget(self.reset_font_button)
        font_row.addStretch(1)
        appearance.addRow("字号", font_controls)
        self.preview = QLabel()
        self.preview.setWordWrap(True)
        appearance.addRow("语气预览", self.preview)
        self.sync_appearance()
        window.appearance_changed.connect(self.sync_appearance)

        reminders = self.page("提醒")
        self.toggle(reminders, window.reminder_action)
        self.toggle(reminders, window.app_reminder_action)
        self.button(reminders, "设置课前提醒…", window.edit_course_notices)
        self.button(reminders, "测试提醒", window.test_reminder)

        defaults = QGroupBox("新建事件的默认提醒优先级")
        priority_form = QFormLayout(defaults)
        self.event_priorities = {}
        for kind, label in KINDS.items():
            self.event_priorities[kind] = self.choice(
                priority_form, label, PRIORITIES, event_priority_default(window.settings, kind),
                lambda value, key=kind: window.settings.setValue(f"event_priority/{key}", value))
        reminders.addRow(defaults)

        countdown = self.page("倒计时")
        reopen_action = window.restore_countdown_action
        self.reopen_countdown_button = self.command("重新打开倒计时", reopen_action.trigger)
        self.reopen_countdown_button.setEnabled(reopen_action.isEnabled())
        reopen_action.enabledChanged.connect(self.reopen_countdown_button.setEnabled)
        countdown.addRow(self.reopen_countdown_button)
        self.choice(countdown, "显示方式", {"switch": "切换显示", "row": "横向并排", "column": "竖向排列"},
                    window.countdown_overlay.mode, window.countdown_overlay.set_mode)
        self.overlay_topmost = self.choice(countdown, "浮窗置顶方式", {"full": "完全置顶", "normal": "一般置顶"},
                                           window.countdown_overlay.topmost_mode, window.set_overlay_topmost_mode)
        self.overlay_topmost.setToolTip("一般置顶：浮窗位于普通窗口上方，给其他置顶窗口让位。")
        self.overlay_topmost.setEnabled(window.window_order is not None)
        self.overlay_corner = self.choice(countdown, "部件默认位置",
            {"bottom_right": "右下角", "top_right": "右上角", "top_left": "左上角", "bottom_left": "左下角"},
            window.countdown_overlay.corner, window.countdown_overlay.set_corner)
        self.move_countdown_range = QCheckBox("支持移动显示区间")
        self.move_countdown_range.setChecked(window.countdown_overlay.move_range)
        self.move_countdown_range.toggled.connect(window.countdown_overlay.set_move_range)
        self.move_countdown_range.setToolTip("并排显示时，可用鼠标滚轮切换区间。还原会回到第一项。")
        countdown.addRow(self.move_countdown_range)
        self.show_countdown_current_time = QCheckBox("显示当前时间")
        self.show_countdown_current_time.setToolTip("在课程、事件和睡眠倒计时中显示当前时间")
        self.show_countdown_current_time.setChecked(window.countdown_overlay.show_current_time)
        self.show_countdown_current_time.toggled.connect(window.countdown_overlay.set_show_current_time)
        countdown.addRow(self.show_countdown_current_time)
        self.toggle(countdown, window.course_countdown_action)
        self.show_todo_overlay = self.toggle(countdown, window.todo_overlay_action)
        self.show_timeline_overlay = self.toggle(countdown, window.timeline_overlay_action)
        self.timeline_minutes = QSpinBox(minimum=15, maximum=360, value=window.timeline_minutes, suffix=" 分钟")
        self.timeline_minutes.setToolTip("设定浮窗可见的时间跨度，靠上时会多显示接下来的日程。")
        self.timeline_minutes.valueChanged.connect(window.set_timeline_minutes)
        countdown.addRow("时间轴前后各显示", self.timeline_minutes)
        self.timeline_now_position = QComboBox()
        self.timeline_now_position.addItem("居中", "center")
        self.timeline_now_position.addItem("靠上", "upper")
        self.timeline_now_position.setCurrentIndex(int(window.timeline_now_position == "upper"))
        self.timeline_now_position.currentIndexChanged.connect(
            lambda: window.set_timeline_now_position(self.timeline_now_position.currentData()))
        countdown.addRow("时间轴红线位置", self.timeline_now_position)
        for phase, label in (("start", "上课前变红"), ("end", "下课前变天蓝")):
            duration = DurationInput(window.course_color_seconds[phase])
            for _, spin in duration.parts:
                spin.valueChanged.connect(lambda _, phase=phase, field=duration:
                                          window.set_course_color_seconds(phase, field.seconds()))
            countdown.addRow(label, duration)
        countdown.addRow(QLabel("变色时间设为 00:00:00 时，课程倒计时保持原色。"))
        self.button(countdown, "设置各类事件的默认变色时间…", self.change_event_colors)
        self.day_color_threshold = QSpinBox()
        self.day_color_threshold.setRange(1, 36500)
        self.day_color_threshold.setSuffix(" 天")
        self.day_color_threshold.setValue(window.settings.value("day_color_threshold", DEFAULT_DAY_THRESHOLD, type=int))
        self.day_color_threshold.setToolTip("剩余天数小于此值时显示天蓝色。")
        self.day_color_threshold.valueChanged.connect(self.set_day_color_threshold)
        countdown.addRow("倒数日天蓝色阈值", self.day_color_threshold)
        self.button(countdown, "还原倒计时窗口位置", window.countdown_overlay.restore_position)

        behavior = self.page("窗口与启动")
        self.toggle(behavior, window.startup_action)
        self.toggle(behavior, window.top_action)
        self.toggle(behavior, window.auto_topmost_action)
        self.toggle(behavior, window.fullscreen_action)
        self.toggle(behavior, window.fullscreen_silent_action)
        self.toggle(behavior, window.adaptive_reminder_action)
        self.toggle(behavior, window.lock_action)
        self.reset_display_button = self.command(RESTART_DISPLAY_LABEL, window.reset_display_action.trigger)
        self.reset_display_button.setToolTip("保存设置并重启程序，重新读取显示器缩放。")
        behavior.addRow(self.reset_display_button)
        self.button(behavior, "隐藏到托盘", lambda: (self.accept(), window.hide_to_tray()))
        self.exit_button = self.command("退出 CampusWidgets", window.close_application)
        behavior.addRow(self.exit_button)
        behavior.addRow(QLabel(f"CampusWidgets {__version__}"))
        self.changelog_button = self.command("更新日志…", self.show_changelog)
        behavior.addRow(self.changelog_button)

        data_tab = self.tabs.count()
        data = self.page("课表与数据")
        self.command_grid(data, "学期", (
            ("学期管理…", self.manage_terms),
            ("默认节次和时间…", lambda: window.edit_term(defaults=True, parent=self)),
        ))
        data_commands = (
            ("导入 JSON…", window.import_json),
            ("添加示例课程", window.add_demo),
        )
        if not window.compatibility:
            data_commands = (data_commands[0], ("导出 JSON…", window.export_json), data_commands[1])
        self.command_grid(data, "导入、导出与示例", data_commands)
        self.button(data, "回收站…", lambda: window.show_recycle_bin(self))
        retention = QWidget()
        fields = QHBoxLayout(retention)
        fields.setContentsMargins(0, 0, 0, 0)
        self.retention_parts = {}
        for key, unit, maximum in RETENTION_FIELDS:
            spin = QSpinBox()
            spin.setRange(0, maximum)
            spin.setValue(getattr(window.retention, key))
            spin.setSuffix(" " + unit)
            spin.setAccessibleName(unit)
            spin.setWrapping(False)
            fields.addWidget(spin)
            self.retention_parts[key] = spin
        data.addRow("回收站保留时间", retention)
        retention.setToolTip("月份按日历计算。全部为 0 时，删除的项目无保留时间。")
        self.todo_auto_recycle = QCheckBox("已完成待办自动移入回收站")
        self.todo_auto_recycle.setChecked(window.todo_auto_recycle)
        self.todo_recycle_delay = DurationInput(window.todo_recycle_delay, maximum_hours=MAX_RECYCLE_HOURS)
        self.todo_recycle_delay.setToolTip("从勾选完成时起计算。设为 0 时，会在下次检查时移入回收站。")
        self.todo_recycle_delay.setEnabled(window.todo_auto_recycle)
        self.todo_auto_recycle.toggled.connect(self.todo_recycle_delay.setEnabled)
        data.addRow(self.todo_auto_recycle)
        self.todo_hide_delay = DurationInput(window.todo_hide_delay, maximum_hours=MAX_RECYCLE_HOURS)
        self.todo_hide_delay.setToolTip("从勾选完成时起计算，只影响待办浮窗。")
        data.addRow("待办完成后隐藏浮窗条目", self.todo_hide_delay)
        data.addRow("待办完成后保留", self.todo_recycle_delay)
        if window.compatibility:
            data.addRow(QLabel("兼容模式。本次修改会在退出时丢弃。"))
        else:
            self.button(data, "清除全部数据…", self.confirm_data_reset)
        widgets_tab = self.tabs.count()
        widgets = self.page("小部件")
        self.widget_settings(widgets, window.widgets.options)
        self.pet_tab = pet_tab = self.tabs.count()
        pet = self.page("桌面助手")
        self.pet_settings(pet, window.desktop_pet)
        self.sleep_tab = self.tabs.count()
        self.routine_settings(self.page("睡眠健康"), window.widgets.options)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Apply)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_button.setText("确定")
        buttons.accepted.connect(self.apply_and_close)
        self.apply_button = buttons.button(QDialogButtonBox.StandardButton.Apply)
        self.apply_button.setText("应用")
        self.apply_button.setAutoDefault(False)
        apply_actions = {data_tab: self.save_data_settings, widgets_tab: self.save_widgets,
                         pet_tab: self.save_pet, self.sleep_tab: self.save_routine}

        def apply_tab():
            action = apply_actions.get(self.tabs.currentIndex())
            if action is not None:
                action()

        self.apply_button.clicked.connect(apply_tab)
        self.tabs.currentChanged.connect(lambda index: self.apply_button.setVisible(index in apply_actions))
        self.apply_button.setVisible(self.tabs.currentIndex() in apply_actions)
        outer.addWidget(buttons)
        rephrase_widgets(self, window.text_tone())
        self.resize(540, min(530, self.screen().availableGeometry().height() - 40))

    def manage_terms(self):
        dialog = TermManagerDialog(self.window_owner, self)
        try:
            self.window_owner.exec_dialog(dialog)
        finally:
            dialog.deleteLater()

    def routine_settings(self, form, options):
        self.sleep_enabled = QCheckBox("启用作息")
        self.sleep_enabled.setChecked(options.sleep_enabled)
        form.addRow(self.sleep_enabled)
        self.bedtime = QTimeEdit(QTime.fromString(options.bedtime, "HH:mm:ss"))
        self.bedtime.setDisplayFormat("HH:mm:ss")
        self.sleep_lead = DurationInput(options.sleep_lead)
        self.sleep_lead.parts[0][1].setMaximum(23)
        self.sleep_alert = QCheckBox("发送睡前提醒")
        self.sleep_alert.setChecked(options.sleep_alert)
        self.sleep_overlay = QCheckBox("在浮窗显示睡眠倒计时")
        self.sleep_overlay.setChecked(options.sleep_overlay)
        form.addRow("每日预定睡眠时间", self.bedtime)
        form.addRow("睡前提前时间", self.sleep_lead)
        self.sleep_lead.setToolTip("设为 0 时，到点发送通知，倒计时提前 1 分钟显示。")
        form.addRow(self.sleep_alert)
        form.addRow(self.sleep_overlay)
        self.wake_time = QTimeEdit(QTime.fromString(options.wake_time, "HH:mm:ss"))
        self.wake_time.setDisplayFormat("HH:mm:ss")
        self.wake_greeting = QCheckBox(self.window_owner.copy_text("routine.enable_wake"))
        self.wake_greeting.setChecked(options.wake_greeting)
        form.addRow(self.window_owner.copy_text("routine.wake_time"), self.wake_time)
        form.addRow(self.wake_greeting)
        self.wake_log = QCheckBox("起床后提醒记录前夜睡眠", checked=options.wake_log)
        self.wake_log.setToolTip("起床后 3 小时内最多提醒一次。已记录当天醒来的长睡眠时跳过。")
        form.addRow(self.wake_log)

        for widget in (self.bedtime, self.sleep_lead, self.sleep_alert, self.sleep_overlay,
                       self.wake_time, self.wake_greeting, self.wake_log):
            widget.setEnabled(options.sleep_enabled)
            self.sleep_enabled.toggled.connect(widget.setEnabled)

    def widget_settings(self, form, options):
        self.pomodoro_enabled = QCheckBox(self.window_owner.copy_text("pomodoro.title"))
        self.pomodoro_enabled.setChecked(options.pomodoro_enabled)
        form.addRow(self.pomodoro_enabled)
        self.pomodoro_progress = QComboBox()
        for mode, key in PROGRESS_MODES.items():
            self.pomodoro_progress.addItem(self.window_owner.copy_text(key), mode)
        self.pomodoro_progress.setCurrentIndex(self.pomodoro_progress.findData(options.pomodoro_progress_mode))
        self.pomodoro_progress.setEnabled(options.pomodoro_enabled)
        self.pomodoro_enabled.toggled.connect(self.pomodoro_progress.setEnabled)
        form.addRow(self.window_owner.copy_text("pomodoro.progress_mode"), self.pomodoro_progress)
        self.pomodoro_overlay = QCheckBox(self.window_owner.copy_text("pomodoro.overlay"))
        self.pomodoro_overlay.setChecked(options.pomodoro_overlay)
        self.pomodoro_overlay.setEnabled(options.pomodoro_enabled)
        self.pomodoro_enabled.toggled.connect(self.pomodoro_overlay.setEnabled)
        form.addRow(self.pomodoro_overlay)
        self.pomodoro_summary = QSpinBox(minimum=0, maximum=60, suffix=" 秒")
        self.pomodoro_summary.setSpecialValueText("关闭")
        self.pomodoro_summary.setValue(options.pomodoro_summary_seconds)
        self.pomodoro_summary.setEnabled(options.pomodoro_enabled and options.pomodoro_overlay)
        for checkbox in (self.pomodoro_enabled, self.pomodoro_overlay):
            checkbox.toggled.connect(lambda: self.pomodoro_summary.setEnabled(
                self.pomodoro_enabled.isChecked() and self.pomodoro_overlay.isChecked()))
        form.addRow(self.window_owner.copy_text("pomodoro.summary_duration"), self.pomodoro_summary)
        self.quota_enabled = QCheckBox("启用 Agent 额度查询")
        self.quota_enabled.setChecked(options.quota_enabled)
        self.quota_provider = QComboBox()
        for provider, (label, _) in QUOTA_PROVIDERS.items():
            self.quota_provider.addItem(label, provider)
        self.quota_provider.setCurrentIndex(self.quota_provider.findData(options.quota_provider))
        self.quota_overlay = QCheckBox("在浮窗显示额度")
        self.quota_overlay.setChecked(options.quota_overlay)
        self.quota_interval = QSpinBox()
        self.quota_interval.setRange(30, 3600)
        self.quota_interval.setSuffix(" 秒")
        self.quota_interval.setValue(options.quota_interval)
        self.codex_path = QLineEdit(options.codex_path)
        self.codex_path.setPlaceholderText("留空自动查找")
        executable = QWidget()
        path_layout = QHBoxLayout(executable)
        path_layout.setContentsMargins(0, 0, 0, 0)
        path_layout.addWidget(self.codex_path)
        path_layout.addWidget(self.command("浏览…", self.find_codex))
        self.antigravity_path = QLineEdit(options.antigravity_path)
        self.antigravity_path.setPlaceholderText("留空自动查找")
        antigravity_executable_row = QWidget()
        antigravity_layout = QHBoxLayout(antigravity_executable_row)
        antigravity_layout.setContentsMargins(0, 0, 0, 0)
        antigravity_layout.addWidget(self.antigravity_path)
        antigravity_layout.addWidget(self.command("浏览…", self.find_antigravity))
        form.addRow(self.quota_enabled)
        form.addRow(self.quota_overlay)
        choices = QGroupBox("同时查询（可多选）")
        grid = QGridLayout(choices)
        self.quota_checks = {}
        self.overlay_checks = {}
        self.auto_checks = {}
        for row, (key, (label, _)) in enumerate(QUOTA_PROVIDERS.items()):
            selected = QCheckBox(label, checked=key in options.providers)
            floating = QCheckBox("浮窗", checked=key not in options.quota_hidden.split(","))
            auto = QCheckBox("自动查询", checked=key not in options.quota_paused.split(","))
            auto.setToolTip("隐藏额度浮窗会关闭此项。关闭后仍可手动查询。")
            self.auto_checks[key] = auto
            # Select clicked(bool) explicitly. Programmatic reloads must not toggle auto-query.
            floating.clicked[bool].connect(auto.setChecked)
            grid.addWidget(auto, row, 2)
            grid.addWidget(selected, row, 0)
            grid.addWidget(floating, row, 1)
            self.quota_checks[key] = selected
            self.overlay_checks[key] = floating
            selected.toggled.connect(self.sync_quota_choices)
            floating.toggled.connect(self.sync_quota_choices)
        form.addRow(choices)
        self.quota_enabled.toggled.connect(self.sync_quota_choices)
        self.quota_overlay.toggled.connect(self.sync_quota_choices)
        self.quota_overlay.clicked[bool].connect(self.toggle_visible_queries)
        self.window_owner.widgets.overlay_changed.connect(self.load_overlay_checks)
        self.sync_quota_choices()
        form.addRow("自动查询间隔", self.quota_interval)
        form.addRow("配置提供商", self.quota_provider)
        self.quota_provider.setToolTip("仅切换下方配置。实际查询的提供商由上方勾选项决定。")
        self.quota_cycle = QCheckBox("显示完整重置周期进度条")
        self.quota_cycle.setChecked(options.quota_cycle_progress)
        self.quota_cycle.setToolTip("主窗口和浮窗同步显示剩余时间占整个周期的比例。临近重置的绿色进度另计。")
        form.addRow(self.quota_cycle)
        self.quota_pace = QCheckBox("动态额度提醒")
        self.quota_pace.setChecked(options.quota_pace_enabled)
        self.pace_percent = QSpinBox()
        self.pace_percent.setRange(1, 100)
        self.pace_percent.setSuffix("%")
        self.pace_percent.setValue(options.quota_pace_percent)
        self.pace_percent.setToolTip("剩余额度占比低于剩余时间占比 × 此比例时提示。进入绿色重置区间后停止。")
        form.addRow(self.quota_pace)
        form.addRow("剩余时间占比 ×", self.pace_percent)
        self.quota_pace.toggled.connect(self.pace_percent.setEnabled)
        self.pace_percent.setEnabled(options.quota_enabled and options.quota_pace_enabled)
        self.quota_enabled.toggled.connect(lambda on: self.pace_percent.setEnabled(on and self.quota_pace.isChecked()))
        self.deepseek_low = QDoubleSpinBox(minimum=0, maximum=1000000, decimals=2, suffix=" 元")
        self.deepseek_low.setSpecialValueText("关闭")
        self.deepseek_low.setValue(options.deepseek_low_fen / 100)
        self.deepseek_low.setToolTip("人民币余额低于此值时优先显示，变红并显示进度条。设为 0 关闭。")
        self.deepseek_fun = QCheckBox("玩梗显示（梁文峰 / 梁文谷）", checked=options.deepseek_fun)
        self.deepseek_progress = QCheckBox("显示峰谷倒计时与进度条", checked=options.deepseek_progress)
        self.deepseek_lead = DurationInput(options.deepseek_lead)
        self.deepseek_lead.setToolTip("切换前改用下一时段的颜色，按此时长显示进度。设为 0 关闭预告。")
        form.addRow("余额低于", self.deepseek_low)
        form.addRow(self.deepseek_fun)
        form.addRow(self.deepseek_progress)
        form.addRow("提前切换提示色", self.deepseek_lead)
        self.deepseek_fields = (self.deepseek_low, self.deepseek_fun, self.deepseek_progress, self.deepseek_lead)
        def enable_lead():
            self.deepseek_lead.setEnabled(self.deepseek_progress.isChecked() and self.quota_enabled.isChecked())
        self.deepseek_progress.toggled.connect(enable_lead)
        self.quota_enabled.toggled.connect(enable_lead)
        enable_lead()
        self.quota_threshold_inputs = {}
        for suffix, label, hours in (("short", "5 小时", 5), ("weekly", "每周", 168)):
            for key, purpose in (("color", "变绿"), ("pet", "桌宠提醒")):
                field = f"quota_{key}_{suffix}"
                threshold = DurationInput(getattr(options, field), maximum_hours=hours)
                threshold.setToolTip("按距离额度重置的剩余时间触发。填 0 可关闭此项。")
                self.quota_threshold_inputs[field] = (threshold, hours * 3600)
                form.addRow(f"{label}额度 · 重置前{purpose}", threshold)
        form.addRow("Codex 程序", executable)
        form.addRow("Antigravity CLI", antigravity_executable_row)
        hint = QLabel(wordWrap=True)
        form.insertRow(form.getWidgetPosition(self.quota_provider)[0] + 1, hint)

        def manage_key():
            from .credentials import credential
            from PySide6.QtWidgets import QInputDialog
            provider = self.quota_provider.currentData()
            variable = QUOTA_PROVIDERS[provider][1].variable
            key, ok = QInputDialog.getText(self, self.quota_provider.currentText(),
                "立即保存到 Windows 凭据管理器。留空确定可删除。环境变量优先。",
                QLineEdit.EchoMode.Password)
            if ok:
                try:
                    credential(variable, key.strip())
                except (OSError, ValueError):
                    message(self, "warning", "密钥", "无法保存，请检查格式及 Windows 凭据管理器。")
                    return
                panel = self.window_owner.widgets.quotas.get(provider)
                if panel is not None:
                    panel.reader.clear()
                    panel.update_quota()
                    panel.refresh_quota()

        manage = self.command("配置或清除 API 密钥…", manage_key)
        form.insertRow(form.getWidgetPosition(hint)[0]+1, manage)

        def provider_changed():
            provider = self.quota_provider.currentData()
            for field in self.deepseek_fields:
                form.setRowVisible(field, provider == "deepseek")
            manage.setVisible(provider in ("deepseek", "zcode"))
            hint.setText({"antigravity": "通过本机 Antigravity CLI（agy usage --json）查询额度，需先登录 Google 账号。",
                          "deepseek": "配置 DeepSeek 密钥，查询同一账户的 API 余额。",
                          "zcode": "配置智谱密钥，使用中国站 Coding Plan 密钥。"}.get(provider, ""))
            hint.setVisible(provider != "codex")
            form.setRowVisible(self.quota_cycle, provider != "deepseek")
            form.setRowVisible(self.quota_pace, provider in ("codex", "antigravity"))
            form.setRowVisible(self.pace_percent, provider in ("codex", "antigravity"))
            form.setRowVisible(executable, provider == "codex")
            form.setRowVisible(antigravity_executable_row, provider == "antigravity")
            for editor, _ in self.quota_threshold_inputs.values():
                form.setRowVisible(editor, provider != "deepseek")

        self.quota_provider.currentIndexChanged.connect(provider_changed)
        provider_changed()
        for widget in (*self.deepseek_fields[:-1], self.quota_cycle, self.quota_pace, self.quota_provider, self.quota_overlay, self.quota_interval,
                       *(editor for editor, _ in self.quota_threshold_inputs.values())):
            widget.setEnabled(options.quota_enabled)
            self.quota_enabled.toggled.connect(widget.setEnabled)
        self.quota_result = QLabel(wordWrap=True)
        self.quota_result.setProperty("tone_dynamic", True)
        self.quota_refresh_button = self.command("立即刷新查询一次额度", self.window_owner.widgets.refresh_quota_once)
        form.addRow(self.quota_refresh_button)
        form.addRow(self.quota_result)
        self.window_owner.widgets.quota_changed.connect(self.sync_quota_result)
        self.sync_quota_result()

    def pet_settings(self, form, pet):
        options = pet.options
        self.pet_enabled = QCheckBox("启用桌面角色助手", checked=options.enabled)
        form.addRow(self.pet_enabled)
        self.choice(form, "气泡接收", {"main":"仅主桌宠", "random":"随机一个桌宠", "all":"全部桌宠"},
                    self.window_owner.settings.value("pet/delivery", "main"),
                    lambda mode: self.window_owner.settings.setValue("pet/delivery", mode))
        self.pet_skin = SearchChoice("桌宠形态与服装")
        self.pet_skin.setIconSize(QSize(44, 44))
        previews = self.fill_pet_skins(pet, options.skin_id)
        form.addRow("角色与服装", self.pet_skin)
        self.pet_browser = self.command("浏览桌宠…", self.show_pets)
        self.pet_browser.setEnabled(bool(pet.skins))
        form.addRow(self.pet_browser)
        form.addRow(self.command("添加所选桌宠（可重复）", self.add_companion))
        self.pet_resources = self.command("桌宠资源管理…", self.show_pet_resources)
        form.addRow(self.pet_resources)
        self.pet_size = QSpinBox(minimum=MIN_PET_SIZE, maximum=MAX_PET_SIZE, value=options.size_percent, suffix="%")
        form.addRow("桌宠大小", self.pet_size)
        topmost = self.choice(form, "桌宠置顶方式", {"full": "完全置顶", "normal": "一般置顶"},
                              self.window_owner.settings.value("pet/topmost_mode", "full"),
                              self.window_owner.set_pet_topmost_mode)
        topmost.setEnabled(self.window_owner.window_order is not None)
        self.pet_bubbles = QCheckBox("显示桌宠对话气泡", checked=options.bubbles)
        form.addRow(self.pet_bubbles)
        self.pet_plan_notices = QCheckBox("桌宠提醒已保存的自适应日程",
                                         checked=self.window_owner.pet_plan_reminders())
        self.pet_plan_notices.toggled.connect(
            lambda enabled: self.window_owner.settings.setValue("pet/plan_reminders", enabled))
        form.addRow(self.pet_plan_notices)
        self.pet_throw = QCheckBox("拖动松手时抛出", checked=options.throw_on_release)
        self.pet_throw.setToolTip("关闭后，桌宠会从松手位置自然下落。")
        form.addRow(self.pet_throw)
        self.pet_unlimited = QCheckBox("抛出高度不限（可飞出屏幕）", checked=options.unlimited_throw)
        self.pet_unlimited.setToolTip("快速上抛时可越过屏幕顶部，稍后自然落回。关闭此选项可立即召回。")
        form.addRow(self.pet_unlimited)
        self.pet_follow_window = QCheckBox("随支撑窗口移动", checked=options.follow_window)
        self.pet_follow_window.setToolTip("关闭后仍可站在窗口上，窗口移开时桌宠会自然下落。")
        form.addRow(self.pet_follow_window)
        self.pet_motion = QComboBox()
        self.pet_motion.addItems(("CampusWidgets 原有逻辑", "Shimeji 风格"))
        self.pet_motion.setCurrentIndex(int(options.shimeji_motion))
        self.pet_motion.setToolTip("Shimeji 风格会在抛出和下落时加入空气阻力。")
        form.addRow("抛出／下落方式", self.pet_motion)
        self.pet_display_mode = QComboBox()
        self.pet_display_mode.addItems(("站立模式", "浮窗模式（静止）", "浮窗模式（动态）"))
        self.pet_display_mode.setCurrentIndex(1 + int(options.floating_animated) if options.floating else 0)
        self.pet_display_mode.setToolTip("浮窗可自由拖动。动态浮窗播放待机和交互动画，位置保持固定。")
        form.addRow("桌宠模式", self.pet_display_mode)
        self.pet_actions_mode = QComboBox()
        self.pet_actions_mode.addItems(("原有动作", "Shimeji 风格动作"))
        self.pet_actions_mode.setCurrentIndex(int(options.shimeji_actions))
        self.pet_actions_mode.setToolTip("在落地后按权重选择站立、坐下、行走或奔跑，到边缘可先坐下再移动。")
        form.addRow("移动与动作模式", self.pet_actions_mode)
        self.pet_run = QCheckBox("启用奔跑（动画与移动均为 2 倍速）", checked=options.run_enabled)
        form.addRow(self.pet_run)
        form.addRow(QLabel("左键选中后，← / → 移动，↑ 站立，↓ 坐下。", wordWrap=True))
        self.pet_thumbnail = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.pet_thumbnail.setFixedHeight(110)
        form.addRow(self.pet_thumbnail)
        self.pet_actions = {}
        for key, label, enabled in (
            ("move", "自动行走", options.auto_walk), ("special", "随机播放特殊动作", options.auto_special),
            ("sit", "自动坐下", options.auto_sit), ("sleep", "睡眠时段自动睡觉", options.auto_sleep),
        ):
            field = QCheckBox(label, checked=enabled)
            self.pet_actions[key] = field
            form.addRow(field)
        self.pet_sleep_idle = DurationInput(options.sleep_idle)
        self.pet_sleep_idle.setToolTip("从上次点击或发出动作指令起计算。睡眠和起床时间沿用睡眠健康页的作息设置。")
        form.addRow("入睡前无交互时间", self.pet_sleep_idle)

        def refresh_skin():
            key = self.pet_skin.currentData()
            skin = pet.skins.get(key)
            self.pet_enabled.setEnabled(skin is not None)
            self.pet_bubbles.setEnabled(bool(skin and self.pet_enabled.isChecked()))
            self.pet_throw.setEnabled(bool(skin and self.pet_enabled.isChecked()))
            self.pet_unlimited.setEnabled(self.pet_throw.isEnabled() and self.pet_throw.isChecked()
                                          and self.pet_display_mode.currentIndex() == 0)
            self.pet_motion.setEnabled(self.pet_throw.isEnabled())
            self.pet_follow_window.setEnabled(self.pet_throw.isEnabled())
            self.pet_actions_mode.setEnabled(self.pet_throw.isEnabled())
            self.pet_run.setEnabled(bool(skin and "move" in skin.clips and self.pet_enabled.isChecked()))
            if skin:
                preview = previews.get(key)
                ratio = self.pet_thumbnail.devicePixelRatioF()
                size = round(106 * ratio)
                pixmap = QPixmap.fromImage((preview or QImage()).scaled(
                    size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
                pixmap.setDevicePixelRatio(ratio)
                self.pet_thumbnail.setPixmap(pixmap)
                self.pet_thumbnail.setAccessibleName(skin.label)
            for action, field in self.pet_actions.items():
                field.setEnabled(bool(skin and action in skin.clips and self.pet_enabled.isChecked()))
            sleep = self.pet_actions["sleep"]
            self.pet_sleep_idle.setEnabled(sleep.isEnabled() and sleep.isChecked())

        self.pet_skin.currentIndexChanged.connect(refresh_skin)
        self.pet_enabled.toggled.connect(refresh_skin)
        self.pet_throw.toggled.connect(refresh_skin)
        self.pet_display_mode.currentIndexChanged.connect(refresh_skin)
        self.pet_actions["sleep"].toggled.connect(refresh_skin)
        pet.options_changed.connect(self.sync_pet_options)
        refresh_skin()

    def add_companion(self):
        owner = self.window_owner
        owner.add_companion(self.pet_skin.currentData())
        self.pet_skin.setCurrentIndex(self.pet_skin.findData(owner.desktop_pet.options.skin_id))

    def sync_pet_options(self, options):
        self.pet_skin.setCurrentIndex(self.pet_skin.findData(options.skin_id))
        self.pet_enabled.setChecked(options.enabled)
        self.pet_size.setValue(options.size_percent)
        self.pet_display_mode.setCurrentIndex(1 + int(options.floating_animated) if options.floating else 0)

    def pet_options(self):
        return PetOptions(
            enabled=self.pet_enabled.isChecked(), skin_id=self.pet_skin.currentData() or "",
            auto_walk=self.pet_actions["move"].isChecked(), auto_sit=self.pet_actions["sit"].isChecked(),
            auto_special=self.pet_actions["special"].isChecked(), auto_sleep=self.pet_actions["sleep"].isChecked(),
            sleep_idle=self.pet_sleep_idle.seconds(), size_percent=self.pet_size.value(),
            bubbles=self.pet_bubbles.isChecked(), throw_on_release=self.pet_throw.isChecked(),
            unlimited_throw=self.pet_unlimited.isChecked(),
            shimeji_motion=self.pet_motion.currentIndex() == 1, follow_window=self.pet_follow_window.isChecked(),
            run_enabled=self.pet_run.isChecked(), shimeji_actions=self.pet_actions_mode.currentIndex() == 1,
            floating=self.pet_display_mode.currentIndex() > 0,
            floating_animated=self.pet_display_mode.currentIndex() == 2,
        )

    def save_pet(self):
        options = self.pet_options()
        pet = self.window_owner.desktop_pet
        if options != pet.options:
            pet.configure(options)

    def toggle_visible_queries(self, enabled):
        for key, floating in self.overlay_checks.items():
            if self.quota_checks[key].isChecked() and floating.isChecked():
                self.auto_checks[key].setChecked(enabled)

    def sync_quota_choices(self):
        enabled = self.quota_enabled.isChecked()
        selected = [k for k, box in self.quota_checks.items() if box.isChecked()]
        visible = [k for k in selected if self.overlay_checks[k].isChecked()]
        if selected and not visible and self.quota_overlay.isChecked():
            # Removing the only floating provider must not expose a previously hidden balance.
            if self.sender() is self.quota_overlay:
                self.overlay_checks[selected[0]].setChecked(True)
            else:
                self.quota_overlay.setChecked(False)
            return
        for key, box in self.quota_checks.items():
            last = selected == [key]
            box.setEnabled(enabled and not last)
            box.setToolTip("至少保留一项。可先勾选其他提供商，或关闭额度查询。" if last else "")
            floating = self.overlay_checks[key]
            self.auto_checks[key].setVisible(key in selected)
            self.auto_checks[key].setEnabled(enabled and key in selected)
            floating.setVisible(key in selected)
            floating.setEnabled(enabled and self.quota_overlay.isChecked() and key in selected
                                and visible != [key])
            floating.setToolTip("可取消上方「在浮窗显示额度」隐藏全部。" if visible == [key] else "")

    def load_overlay_checks(self):
        options = self.window_owner.widgets.options
        self.quota_overlay.setChecked(options.quota_overlay)
        for key, box in self.overlay_checks.items():
            box.setChecked(key not in options.quota_hidden.split(","))
            self.auto_checks[key].setChecked(key not in options.quota_paused.split(","))

    def sync_quota_result(self):
        self.quota_result.setText(self.window_owner.widgets.quota_result())

    def find_codex(self):
        path = choose_file(self, "选择 Codex 程序", "Codex (codex.exe)")
        if path:
            self.codex_path.setText(path)

    def find_antigravity(self):
        path = choose_file(self, "选择 Antigravity CLI 程序", "Antigravity CLI (agy.exe)")
        if path:
            self.antigravity_path.setText(path)

    def widget_options(self):
        previous = self.window_owner.widgets.options.quota_provider
        selected = [k for k, box in self.quota_checks.items() if box.isChecked()]
        if not selected:
            selected = [previous]
        primary = previous if previous in selected else selected[0]
        hidden = [k for k in selected if not self.overlay_checks[k].isChecked()]
        show_overlay = self.quota_overlay.isChecked() and len(hidden) < len(selected)
        return WidgetOptions(
            pomodoro_enabled=self.pomodoro_enabled.isChecked(),
            pomodoro_overlay=self.pomodoro_overlay.isChecked(),
            pomodoro_summary_seconds=self.pomodoro_summary.value(),
            pomodoro_progress_mode=self.pomodoro_progress.currentData(),
            sleep_enabled=self.sleep_enabled.isChecked(), bedtime=self.bedtime.time().toString("HH:mm:ss"),
            sleep_lead=self.sleep_lead.seconds(), sleep_alert=self.sleep_alert.isChecked(),
            sleep_overlay=self.sleep_overlay.isChecked(), quota_enabled=self.quota_enabled.isChecked(),
            wake_log=self.wake_log.isChecked(),
            wake_greeting=self.wake_greeting.isChecked(), wake_time=self.wake_time.time().toString("HH:mm:ss"),
            quota_overlay=show_overlay, quota_interval=self.quota_interval.value(),
            deepseek_low_fen=round(self.deepseek_low.value() * 100),
            deepseek_fun=self.deepseek_fun.isChecked(),
            deepseek_progress=self.deepseek_progress.isChecked(),
            deepseek_lead=self.deepseek_lead.seconds(),
            quota_cycle_progress=self.quota_cycle.isChecked(),
            quota_pace_enabled=self.quota_pace.isChecked(),
            quota_pace_percent=self.pace_percent.value(),
            quota_provider=primary,
            quota_extra=",".join(k for k in selected if k != primary),
            quota_paused=",".join(k for k in selected if not self.auto_checks[k].isChecked()),
            quota_hidden=",".join(hidden) if len(hidden) < len(selected) else "",
            codex_path=self.codex_path.text().strip(),
            antigravity_path=self.antigravity_path.text().strip(),
            **{key: min(limit, editor.seconds()) for key, (editor, limit) in self.quota_threshold_inputs.items()},
        )

    def save_routine(self):
        self.save_widgets(routine_only=True)

    def save_widgets(self, *, routine_only=False, all_pages=False):
        widgets = self.window_owner.widgets
        options = self.widget_options()
        if not all_pages:
            routine_keys = ("sleep_enabled", "bedtime", "sleep_lead", "sleep_alert",
                            "sleep_overlay", "wake_greeting", "wake_time", "wake_log")
            base, source = (widgets.options, options) if routine_only else (options, widgets.options)
            options = replace(base, **{key: getattr(source, key) for key in routine_keys})
        if options != widgets.options:
            widgets.configure(options)

    def apply_and_close(self):
        if self.save_data_settings():
            self.save_widgets(all_pages=True)
            self.save_pet()
            self.accept()

    def show_themes(self):
        dialog = ThemeDialog(self.window_owner, self)
        dialog.theme_selected.connect(self.apply_preset)
        try:
            self.window_owner.exec_dialog(dialog)
        finally:
            dialog.deleteLater()

    def fill_pet_skins(self, pet, selected=None):
        """(Re)build the companion combo, keeping preview images addressable by skin ID."""
        previews = getattr(self, "pet_previews", {})
        previews.clear()
        current = selected if selected is not None else self.pet_skin.currentData()
        self.pet_skin.blockSignals(True)
        self.pet_skin.clear()
        for key, skin in pet.skins.items():
            preview = crop_pet_thumbnail(QImage(str(skin.thumbnail)))
            previews[key] = preview
            self.pet_skin.addItem(QIcon(QPixmap.fromImage(preview)), skin.label, key)
            self.pet_skin.setItemData(self.pet_skin.count() - 1, skin.label, Qt.ItemDataRole.ToolTipRole)
        self.pet_skin.blockSignals(False)
        self.pet_skin.setCurrentIndex(max(0, self.pet_skin.findData(current)))
        self.pet_previews = previews
        return previews

    def show_pet_resources(self):
        dialog = PetResourcesDialog(self.window_owner.desktop_pet, self)
        dialog.resources_changed.connect(lambda: self.fill_pet_skins(self.window_owner.desktop_pet))
        try:
            self.window_owner.exec_dialog(dialog)
        finally:
            dialog.deleteLater()

    def show_pets(self):
        dialog = PetDialog(self.window_owner.desktop_pet, self)
        dialog.skin_selected.connect(self.apply_pet_selection)
        try:
            self.window_owner.exec_dialog(dialog)
        finally:
            dialog.deleteLater()

    def apply_pet_selection(self, key, with_theme):
        pet = self.window_owner.desktop_pet
        if key not in pet.skins:
            return
        self.pet_skin.setCurrentIndex(self.pet_skin.findData(key))
        draft_size = self.pet_size.value()
        pet.configure(replace(pet.options, enabled=True, skin_id=key))
        self.pet_enabled.setChecked(True)
        self.pet_size.setValue(draft_size)
        if with_theme:
            self.apply_preset(pet.skins[key].theme_id)

    def show_changelog(self):
        path = Path(__file__).resolve().parents[1] / "CHANGELOG.md"
        try:
            markdown = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            message(self, "warning", "更新日志", "无法读取更新日志。")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("更新日志")
        layout = QVBoxLayout(dialog)
        viewer = QTextBrowser()
        viewer.setOpenLinks(False)
        viewer.setMarkdown(markdown)
        layout.addWidget(viewer)
        controls = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        controls.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        controls.accepted.connect(dialog.accept)
        layout.addWidget(controls)
        screen = self.screen().availableGeometry()
        dialog.resize(min(720, screen.width() - 40), min(580, screen.height() - 40))
        try:
            self.window_owner.exec_dialog(dialog)
        finally:
            dialog.deleteLater()

    def show_theme_rotation(self):
        dialog = ThemeRotationDialog(self.window_owner, self)
        try:
            self.window_owner.exec_dialog(dialog)
        finally:
            dialog.deleteLater()

    def change_event_colors(self):
        dialog = EventColorDialog(self.window_owner.settings, KINDS, self)
        try:
            if self.window_owner.exec_dialog(dialog):
                self.window_owner.update_countdowns(datetime.now(), force=True)
        finally:
            dialog.deleteLater()

    def confirm_data_reset(self):
        for step in range(3):
            dialog = ResetWarningDialog(self, self.window_owner.text_tone(), step)
            accepted = self.window_owner.exec_dialog(dialog) == QDialog.DialogCode.Accepted
            dialog.deleteLater()
            if not accepted:
                return
        self.window_owner.request_data_reset()

    def save_data_settings(self):
        window = self.window_owner
        hide_delay = self.todo_hide_delay.seconds()
        recycle_delay = self.todo_recycle_delay.seconds()
        value = Retention(**{key: field.value() for key, field in self.retention_parts.items()})
        auto = self.todo_auto_recycle.isChecked()
        if (value, auto, recycle_delay, hide_delay) == (
                window.retention, window.todo_auto_recycle, window.todo_recycle_delay, window.todo_hide_delay):
            return True
        if recycle_delay < hide_delay:
            message(self, "warning", "请检查待办延时", "待办回收延时须大于或等于浮窗隐藏延时。")
            return False
        if value != window.retention:
            dialog = QMessageBox(
                QMessageBox.Icon.Question, "更改回收站保留时间",
                "新规则也适用于回收站中的现有项目。达到新期限的项目将永久移除。确定应用？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self,
            )
            dialog.setDefaultButton(QMessageBox.StandardButton.No)
            if window.exec_dialog(dialog) != QMessageBox.StandardButton.Yes:
                return False
        window.retention = value
        for key, amount in asdict(value).items():
            window.settings.setValue(f"recycle_retention/{key}", amount)
        window.todo_auto_recycle = auto
        window.todo_recycle_delay = recycle_delay
        window.todo_hide_delay = hide_delay
        window.settings.setValue("todo_auto_recycle", window.todo_auto_recycle)
        window.settings.setValue("todo_recycle_delay", window.todo_recycle_delay)
        window.settings.setValue("todo_overlay_hide_delay", hide_delay)
        window.settings.sync()
        window.last_event_expiry = None
        window.tick()
        return True

    def page(self, name):
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(14, 13, 14, 13)
        form.setVerticalSpacing(8)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setWidget(page)
        self.tabs.addTab(scroll, name)
        return form

    @staticmethod
    def command_grid(form, title, commands):
        box = QGroupBox(title)
        layout = QGridLayout(box)
        for index, (label, callback) in enumerate(commands):
            layout.addWidget(SettingsDialog.command(label, callback), index // 2, index % 2)
        form.addRow(box)

    def set_day_color_threshold(self, days):
        window = self.window_owner
        window.settings.setValue("day_color_threshold", days)
        window.update_countdowns(datetime.now(), force=True)

    @staticmethod
    def choice(form, label, entries, current, callback):
        box = SearchChoice(label)
        box.setProperty("tone_options", True)
        for key, name in entries.items():
            box.addItem(name, key)
        box.setCurrentIndex(max(0, box.findData(current)))
        box.activated.connect(lambda index: callback(box.itemData(index)))
        form.addRow(label, box)
        return box

    @staticmethod
    def toggle(form, action):
        checkbox = QCheckBox(action.property("tone_source_text") or action.text())
        checkbox.setChecked(action.isChecked())
        checkbox.setEnabled(action.isEnabled())
        checkbox.clicked.connect(lambda: action.trigger())
        action.toggled.connect(checkbox.setChecked)
        form.addRow(checkbox)
        return checkbox

    @staticmethod
    def button(form, label, callback):
        form.addRow(SettingsDialog.command(label, callback))

    @staticmethod
    def command(label, callback):
        button = QPushButton(label)
        button.setAutoDefault(False)
        button.clicked.connect(callback)
        return button

    def apply_preset(self, preset):
        if preset in PRESETS:
            _, color, tone = PRESETS[preset]
            self.window_owner.set_appearance(color, tone)

    def set_color(self, color):
        self.window_owner.set_appearance(color, self.window_owner.tone)

    def set_tone(self, tone):
        self.window_owner.set_appearance(self.window_owner.theme_color, tone)

    def sync_appearance(self):
        window = self.window_owner
        self.colors.setCurrentIndex(self.colors.findData(window.theme_color))
        self.tones.setCurrentIndex(self.tones.findData(window.tone))
        self.preview.setText(window.copy_text("test_message"))
        dialect = DIALECTS.get(window.tone)
        with QSignalBlocker(self.dialect_toggle):
            self.dialect_toggle.setChecked(window.dialect_enabled(window.tone))
        self.appearance_form.setRowVisible(self.dialect_toggle, dialect is not None)
        if dialect is not None:
            self.dialect_toggle.setText(f"切换干员文本（{dialect.name}）")
            self.dialect_toggle.setToolTip(dialect.classification)
