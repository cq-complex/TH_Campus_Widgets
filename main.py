import argparse
import logging
import os
import subprocess
import sys
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from PySide6.QtCore import QEventLoop, QLockFile, QPoint, QRect, QSettings, Qt, QTime, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from campuswidgets import __version__
from campuswidgets.appearance import ACCENTS, PRESETS, THEME_GROUPS
from campuswidgets.data import Store
from campuswidgets.data_reset import remove_data_files
from campuswidgets.course_options import CourseReminderDialog, SimilarAttendanceDialog
from campuswidgets.countdown import EDGE_MARGIN, QUOTA_CARD_ID, SLEEP_CARD_ID
from campuswidgets.display import LoginDisplayGate, RETRY_DISPLAY, prepare_windows_display, sample_display
from campuswidgets.quota import QuotaWindow
from campuswidgets.profile import (
    CompatibilityStartup, check_copied_database, copy_profile, mark_profile_version, newer_profile_version,
    validate_copied_store,
)
from campuswidgets.reset_dialog import ResetWarningDialog
from campuswidgets.recycle_dialog import RecycleDialog
from campuswidgets.schedule_dialogs import TermCourseDialog, TermDialog
from campuswidgets.settings_dialog import SettingsDialog
from campuswidgets.term_manager import TermManagerDialog
from campuswidgets.theme_dialog import ThemeDialog
from campuswidgets.startup import WindowsStartup
from campuswidgets.typography import DEFAULT_FONT_SIZE, scaled_size
from campuswidgets.window import CampusWindow, RecordDialog
from campuswidgets.widgets import WidgetOptions


def app_icon():
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#345bc2"))
    painter.drawRoundedRect(QRect(1, 1, 62, 62), 15, 15)
    painter.setPen(QPen(QColor("#ffffff"), 3))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(QRect(15, 19, 34, 30), 5, 5)
    for x in (24, 40):
        painter.drawLine(x, 15, x, 23)
    painter.drawLine(15, 28, 49, 28)
    painter.drawLine(25, 38, 30, 43)
    painter.drawLine(30, 43, 40, 33)
    painter.end()
    return QIcon(pixmap)


def verify_single_click_exit(app, window, now, *, from_settings):
    window.show()
    window.update_countdowns(now, force=True)
    if not window.countdown_overlay.isVisible():
        raise RuntimeError("Smoke test could not open an active overlay before quitting")

    def exit_from_settings():
        if window.settings_dialog is None:
            app.exit(27)
            return
        window.settings_dialog.exit_button.click()

    def open_settings():
        QTimer.singleShot(50, exit_from_settings)
        window.show_settings()

    watchdog = QTimer(singleShot=True, interval=2500)
    watchdog.timeout.connect(lambda: app.exit(28))
    watchdog.start()
    QTimer.singleShot(0, open_settings if from_settings else window.exit_action.trigger)
    status = app.exec()
    watchdog.stop()
    entry = "settings" if from_settings else "tray"
    if (status != 0 or not window.exiting or window.isVisible() or window.countdown_overlay.isVisible()
            or window.tray.isVisible() or window.timer.isActive() or window.overlay_topmost_timer.isActive()):
        raise RuntimeError(f"Smoke test could not quit from {entry} with one click (status={status})")


def run(app, folder, smoke=False, at_login=False, native_display=False, display_retried=False):
    folder.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(folder / "instance.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        if smoke:
            raise RuntimeError("Could not lock the smoke test directory")
        if at_login and lock.error() == QLockFile.LockError.LockFailedError:
            return 0
        QMessageBox.information(None, "CampusWidgets", "无法开启新实例。若程序已运行，请从系统托盘打开。")
        return 1
    try:
        newer = None if smoke else newer_profile_version(folder, __version__)
        if newer:
            dialog = QMessageBox(
                QMessageBox.Icon.Warning, "检测到新版数据",
                f"当前数据来自 CampusWidgets {newer}，正在启动 {__version__}。建议使用新版以获得完整体验。\n\n"
                "点击确定会尝试用一次性副本启动。原始数据、设置和开机启动项会保留，本次修改在退出后丢弃。",
                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
            )
            dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
            if dialog.exec() != QMessageBox.StandardButton.Ok:
                return 0
            try:
                with TemporaryDirectory(prefix="campuswidgets-compat-") as temporary:
                    copy_profile(folder, Path(temporary))
                    return run_profile(app, Path(temporary), compatibility=True, native_display=native_display)
            except Exception:
                if sys.stderr is not None:
                    logging.exception("Could not open the compatibility profile")
                QMessageBox.critical(None, "无法安全启动",
                                     f"当前版本无法安全读取数据副本。请使用 CampusWidgets {newer} 或更新版本。")
                return 1
        if not smoke:
            mark_profile_version(folder, __version__)
        return run_profile(app, folder, smoke=smoke, at_login=at_login,
                           native_display=native_display, display_retried=display_retried)
    finally:
        lock.unlock()


def run_profile(app, folder, smoke=False, at_login=False, native_display=False, display_retried=False,
                compatibility=False):
    handler = RotatingFileHandler(folder / "campuswidgets.log", maxBytes=512 * 1024,
                                  backupCount=2, encoding="utf-8")
    logging.basicConfig(handlers=[handler], level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", force=True)
    logging.info("CampusWidgets starting")
    settings = QSettings(str(folder / "settings.ini"), QSettings.Format.IniFormat)
    store = None
    window = None
    try:
        database = folder / "campuswidgets.sqlite3"
        if compatibility:
            settings.sync()
            if settings.status() != QSettings.Status.NoError:
                raise ValueError("无法读取设置副本。")
            check_copied_database(database)
        store = Store(database)
        if smoke:
            store.add_demo()
        if compatibility:
            validate_copied_store(store)
        startup = CompatibilityStartup() if compatibility else WindowsStartup(__file__)
        if not smoke and not at_login and not compatibility:
            try:
                startup.repair_existing()
            except OSError:
                logging.exception("Could not repair the startup entry")
        window = CampusWindow(store, settings, startup, app_icon(), compatibility=compatibility)
        if smoke:
            window.show()
            for group in ("courses", "events"):
                dialog = RecordDialog(group, None, store, window)
                dialog.name.setText("Smoke test")
                if group == "events":
                    dialog.kind.setCurrentIndex(dialog.kind.findData("school"))
                    dialog.location.setText("东区礼堂")
                    dialog.reminders.spins[-1][1].setValue(15)
                    dialog.reminders.add_button.click()
                    dialog.reminders.spins[-2][1].setValue(2)
                    dialog.reminders.spins[-1][1].setValue(5)
                    dialog.reminders.add_button.click()
                    dialog.delete_on_final.setChecked(True)
                    dialog.countdown.setChecked(True)
                dialog.save()
                if dialog.result() != RecordDialog.DialogCode.Accepted:
                    raise RuntimeError(f"Smoke test could not save {group}")
            window.refresh()
            window.switch(1)
            if window.tables["events"].rowCount() != 1 or window.tables["courses"].rowCount() < 1:
                raise RuntimeError("Smoke test could not display saved records")
            reopened_event = RecordDialog("events", store.events()[0], store, window)
            if (sorted(reopened_event.reminders.custom_values()) != [15, 125]
                    or not reopened_event.delete_on_final.isChecked() or not reopened_event.countdown.isChecked()):
                raise RuntimeError("Smoke test could not reopen custom reminders")
            if (reopened_event.kind.currentData() != "school" or reopened_event.location.text() != "东区礼堂"
                    or window.tables["events"].item(0, 3).text() != "东区礼堂"):
                raise RuntimeError("Smoke test could not display the school event and its location")
            if not reopened_event.reminders.remove_button.isEnabled():
                raise RuntimeError("Smoke test could not remove the initially selected custom reminder")
            reopened_event.reminders.remove_button.click()
            if len(reopened_event.reminders.custom_values()) != 1:
                raise RuntimeError("Smoke test could not remove a custom reminder without reselecting it")
            reopened_event.reminders.remove_button.click()
            for checkbox in reopened_event.reminders.checkboxes.values():
                checkbox.setChecked(False)
            if reopened_event.countdown.isEnabled():
                raise RuntimeError("Smoke test allowed a countdown without any advance reminders")
            window.tray.hide()
            test_due = (datetime.now() + timedelta(seconds=90)).isoformat(timespec="seconds")
            store.save("events", dict(name="社团招新演示", kind="school", due=test_due,
                                      leads=[120], location="东区礼堂", delete_on_final=True))
            window.tick()
            popup = window.reminder_popup
            if popup is None or not all(value in popup.text() for value in ("社团招新演示", "东区礼堂")):
                raise RuntimeError("Smoke test could not show the school event location in a reminder")
            popup.close()
            if not any(event["name"] == "社团招新演示" for event in store.events()):
                raise RuntimeError("Smoke test found an event missing after its last advance reminder")
            now = datetime.now().replace(microsecond=0)
            due = now + timedelta(seconds=45)
            store.save("events", dict(name="Countdown smoke test", kind="personal",
                                      due=due.isoformat(timespec="seconds"), leads=[45, 15], countdown=True,
                                      delete_on_final=True, location="示例活动中心"))
            store.claim_reminders(now)
            window.update_countdowns(now, force=True)
            overlay = window.countdown_overlay
            card = next(iter(overlay.cards.values()))
            if not overlay.isVisible() or card.remaining.text() != "00:00:45" or not card.remaining.styleSheet():
                raise RuntimeError("Smoke test could not render an urgent countdown")
            if "示例活动中心" not in card.details.text():
                raise RuntimeError("Smoke test could not show the location after the final advance reminder")
            if not any(event["id"] in overlay.cards for event in store.events()):
                raise RuntimeError("Smoke test found a countdown whose event was deleted prematurely")
            if window.window_order:
                native = window.window_order
                blocker = QWidget(None, Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)
                blocker.setGeometry(overlay.geometry())
                blocker.show()
                app.processEvents()
                overlay_handle, blocker_handle = int(overlay.winId()), int(blocker.winId())
                native.raise_without_focus(blocker_handle)
                if blocker_handle not in native.windows_above(overlay_handle):
                    raise RuntimeError("Smoke test could not detect a window covering the countdown")
                window.timer.stop()
                order_check = QEventLoop()
                probe = QTimer(interval=30)

                recovered = False

                def check_countdown_stacking():
                    nonlocal recovered
                    if blocker_handle not in native.windows_above(overlay_handle):
                        recovered = True
                        order_check.quit()

                probe.timeout.connect(check_countdown_stacking)
                probe.start()
                QTimer.singleShot(1250, order_check.quit)
                order_check.exec()
                probe.stop()
                window.timer.start()
                point = card.close_button.mapTo(overlay, card.close_button.rect().center())
                if not recovered or overlay.childAt(point) is not card.close_button:
                    raise RuntimeError("Smoke test could not recover the countdown hit target")
                window.auto_topmost_action.setChecked(False)
                native.raise_without_focus(blocker_handle)
                window.raise_topmost_action.trigger()
                if (window.topmost_timer.isActive() or window.overlay_topmost_timer.isActive()
                        or blocker_handle in native.windows_above(overlay_handle)):
                    raise RuntimeError("Smoke test could not restore stacking from the tray")
                blocker.close()
                window.auto_topmost_action.setChecked(True)
            event = store.events(event_id=card.event["id"])[0]
            store.save("events", dict(event, leads=[15]))
            window.update_countdowns(now, force=True)
            if overlay.isVisible():
                raise RuntimeError("Smoke test still showed a countdown after its triggered lead was removed")
            store.save("events", event)
            window.update_countdowns(now, force=True)
            snapshot = store.active_countdowns(now)[0]
            parallel_cues = [dict(snapshot, id=str(i), due=(now + timedelta(minutes=5, seconds=i)).isoformat(),
                                  note="多行倒计时提示\n第二行提示" if i == 1 else "提示")
                             for i in reversed(range(20))]
            overlay.update_events(parallel_cues, now)
            if window.window_order:
                window.timer.stop()
                overlay.selector.showPopup()
                app.processEvents()
                popup = overlay.selector.visible_popup()
                window.ensure_overlay_topmost(force=True)
                if (popup is None or not popup.isVisible()
                        or int(overlay.winId()) in window.window_order.windows_above(int(popup.winId()))):
                    raise RuntimeError("Smoke test could not keep the countdown selector open")
                overlay.selector.hidePopup()
                window.timer.start()
            overlay.selector.setCurrentIndex(5)
            if list(overlay.cards) != ["5"]:
                raise RuntimeError("Smoke test could not switch countdowns")
            overlay.set_mode("row")
            usable = overlay.screen().availableGeometry().width() - 2 * EDGE_MARGIN
            spacing = overlay.cards_layout.spacing()
            row_count = max(1, min(len(parallel_cues), (usable + spacing) // (245 + spacing)))
            if list(overlay.cards) != [str(index) for index in range(row_count)]:
                raise RuntimeError("Smoke test could not fit and sort parallel countdowns horizontally")
            app.processEvents()
            bottom = overlay.screen().availableGeometry().bottom()
            if any(card.mapToGlobal(card.rect().bottomLeft()).y() != bottom for card in overlay.cards.values()):
                raise RuntimeError("Smoke test could not align horizontal countdowns to the work area bottom")
            overlay.set_move_range(True)
            overlay.next_button.click()
            if list(overlay.cards)[0] != "1":
                raise RuntimeError("Smoke test could not move the horizontal countdown range")
            overlay.previous_button.click()
            if list(overlay.cards)[0] != "0":
                raise RuntimeError("Smoke test could not move back to the earliest event")
            overlay.set_mode("column")
            app.processEvents()
            cards = list(overlay.cards.values())
            if not cards or (len(cards) > 1 and cards[0].y() >= cards[1].y()):
                raise RuntimeError("Smoke test could not arrange countdowns vertically")
            if list(overlay.cards) != [str(index) for index in range(len(cards))]:
                raise RuntimeError("Smoke test could not sort vertical countdowns")
            overlay.set_font_size(11)
            app.processEvents()
            header = overlay.header
            if any(card.width() != header.width() or card.mapTo(overlay, QPoint()).x() != header.x()
                   for card in overlay.cards.values()):
                raise RuntimeError("Smoke test could not align the vertical countdown header and cards")
            overlay.set_font_size(DEFAULT_FONT_SIZE)
            latest = cards[-1]
            app.processEvents()
            if latest.mapToGlobal(latest.rect().bottomLeft()).y() != bottom:
                raise RuntimeError("Smoke test could not align the last vertical countdown to the work area bottom")
            overlay.set_move_range(False)
            overlay.minimize()
            if overlay.isVisible():
                raise RuntimeError("Smoke test could not minimize the countdown")
            window.restore_countdown_action.trigger()
            if not overlay.isVisible():
                raise RuntimeError("Smoke test could not restore the countdown")
            overlay.move(QPoint(30, 30))
            overlay.finish_drag()
            if settings.value("countdown_anchor") != overlay.geometry().bottomRight():
                raise RuntimeError("Smoke test could not save the dragged position")
            overlay.restore_position()
            if settings.contains("countdown_position") or settings.contains("countdown_anchor"):
                raise RuntimeError("Smoke test could not reset the dragged position")
            window.update_countdowns(now, force=True)
            next(iter(overlay.cards.values())).close_button.click()
            if store.active_countdowns(now) or overlay.isVisible():
                raise RuntimeError("Smoke test could not complete a countdown")
            window.update_countdowns(due, force=True)
            if overlay.isVisible():
                raise RuntimeError("Smoke test still showed the completed countdown")
            store.save("events", dict(name="Expiry smoke test", kind="personal",
                                      due=datetime.now().isoformat(timespec="seconds"), leads=[],
                                      delete_on_final=True))
            window.refresh()
            if not any(row["name"] == "Expiry smoke test" for row in window.rows["events"]):
                raise RuntimeError("Smoke test could not display the test event before cleanup")
            window.reminder_action.setChecked(False)
            window.last_event_expiry = None
            window.tick()
            if any(row["name"] == "Expiry smoke test" for row in window.rows["events"]):
                raise RuntimeError("Smoke test could not remove a due event with reminders switched off")
            window.reminder_action.setChecked(True)
            term_dialog = TermDialog(store.timetable, window)
            term_dialog.name.setText("Smoke semester")
            term_dialog.periods.count.setValue(9)
            term_dialog.save()
            window.load_terms(term_dialog.term_id)
            window.change_term()
            term = window.current_term()
            if term is None or len(term["periods"]) != 9:
                raise RuntimeError("Smoke test could not create or select a term")
            course_dialog = TermCourseDialog(store.timetable, window, term, 0)
            course_dialog.name.setText("Smoke course")
            course_dialog.teacher.setText("Demo teacher")
            course_dialog.room.setText("Demo room")
            course_dialog.last.setValue(2)
            course_dialog.weeks.setText("1,3")
            course_dialog.save()
            courses = store.timetable.day_courses(term, 1, 0)
            if len(courses) != 1 or courses[0]["last_period"] != 2:
                raise RuntimeError("Smoke test could not save a multiperiod course")
            copy = TermCourseDialog(store.timetable, window, term, 0, courses[0], copy=True)
            copy.weeks.setText("2")
            copy.save()
            window.switch(0)
            window.week_selector.setCurrentIndex(2)
            window.day.setCurrentIndex(1)
            if window.tables["courses"].rowCount() != 1 or not store.timetable.day_courses(term, 2, 0):
                raise RuntimeError("Smoke test could not display a copied course in another week")
            with store.db:
                next_course = dict(courses[0], name="Next smoke course", weeks=[1], first_period=3, last_period=3)
                next_course.pop("id")
                store.timetable.save_course(next_course)
            end = term["periods"][1][1]
            clock = datetime.fromisoformat(term["start_date"] + "T" + end) - timedelta(seconds=15)
            window.course_color_seconds["start"] = 1800
            window.course_countdown_action.setChecked(True)
            window.update_countdowns(clock, force=True)
            course_card = overlay.cards["courses"]
            if not course_card.title.text().startswith("本节下课") or "下节上课" not in course_card.next_course.text():
                raise RuntimeError("Smoke test could not show both course countdown targets")
            if "Demo room" not in course_card.details.text() or "Demo teacher" not in course_card.next_course.text():
                raise RuntimeError("Smoke test could not show course rooms and teachers")
            if (window.course_end_color not in course_card.remaining.styleSheet()
                    or "#e9474b" not in course_card.next_course.styleSheet()
                    or "下课" not in course_card.note.text() or "开课" not in course_card.other_note.text()):
                raise RuntimeError("Smoke test did not distinguish upcoming and finishing courses")
            if (course_card.progress.isHidden() or course_card.progress.bar.value() != 15
                    or course_card.progress.color != window.course_end_color
                    or course_card.other_progress.isHidden() or course_card.other_progress.bar.maximum() != 1800
                    or course_card.other_progress.color != "#e9474b"):
                raise RuntimeError("Smoke test could not show both course countdown progress bars")
            window.update_countdowns(clock - timedelta(minutes=5), force=True)
            if "专心听课" not in course_card.note.text() or "建议到课" not in course_card.details.text():
                raise RuntimeError("Smoke test did not show an in-class note before the urgent threshold")
            course_card.close_button.click()
            if not window.course_countdown_hidden:
                raise RuntimeError("Smoke test could not close the course countdown")
            window.restore_course_countdown_action.trigger()
            window.update_countdowns(clock, force=True)
            if window.course_countdown_hidden or "courses" not in overlay.cards:
                raise RuntimeError("Smoke test could not reopen the course countdown")
            window.course_countdown_action.setChecked(False)
            preferences = SettingsDialog(window)
            preferences.show()
            if preferences.tabs.count() != 6 or preferences.colors.count() != len(ACCENTS):
                raise RuntimeError("Smoke test could not open categorized settings")
            preferences.sleep_enabled.setChecked(True)
            preferences.bedtime.setTime(QTime(23, 15))
            preferences.save_widgets()
            window.switch(2)
            if (window.group != "widgets" or not window.widgets.sleep_box.isVisible()
                    or any(button.isVisible() for button in window.record_buttons)):
                raise RuntimeError("Smoke test could not display the widgets tab")
            sleep_now = datetime(2030, 1, 7, 22, 59, 59)
            if (not window.widgets.tick(sleep_now) or window.widgets.tick(sleep_now + timedelta(seconds=1))
                    or window.widgets.overlay_cards(sleep_now)[0]["id"] != SLEEP_CARD_ID):
                raise RuntimeError("Smoke test could not send a unique bedtime reminder or show its countdown")
            window.update_countdowns(sleep_now, force=True)
            if overlay.cards[SLEEP_CARD_ID].remaining.text() != "00:15:01":
                raise RuntimeError("Smoke test could not display the bedtime countdown")
            preferences.quota_enabled.setChecked(True)
            preferences.quota_overlay.setChecked(True)
            preferences.codex_path.setText(str(folder / "missing-codex.exe"))
            preferences.save_widgets()
            quota_reset = datetime.now().replace(microsecond=0) + timedelta(minutes=5, seconds=7)
            window.widgets.reader.windows = [
                QuotaWindow("5 小时", 72, quota_reset),
                QuotaWindow("每周", 38, quota_reset + timedelta(hours=2)),
            ]
            window.widgets.reader.updated = datetime.now()
            window.widgets.reader.status = ""
            window.widgets.update_quota()
            if (window.widgets.quota_countdown_rows(quota_reset - timedelta(seconds=307))[0][1] != 307
                    or window.widgets.quota_countdown_rows(quota_reset - timedelta(seconds=306))[0][1] != 306
                    or window.widgets.quota_countdown_rows(quota_reset)[0] != ("5 小时", 0, 180, True)):
                raise RuntimeError("Smoke test could not count down to the quota reset by the second")
            quota_urgent = quota_reset - timedelta(minutes=3)
            window.widgets.render_quota(quota_urgent)
            window.update_countdowns(quota_urgent, force=True)
            overlay.selector.setCurrentIndex(overlay.selector.findData(QUOTA_CARD_ID))
            quota_card = overlay.cards[QUOTA_CARD_ID]
            if ("5 小时 · 状态：足够" not in quota_card.note.text()
                    or "每周 · 状态：告急" not in window.widgets.quota_status.text()
                    or f"{quota_reset:%H:%M:%S}" not in quota_card.note.text()
                    or "即将重置" not in quota_card.note.text()
                    or quota_card.quota_countdown.rows[0][1].font().pixelSize() != 22
                    or not quota_card.quota_countdown.rows[0][1].styleSheet()
                    or window.widgets.quota_countdowns.rows[0][1].text() != "00:03:00"):
                raise RuntimeError("Smoke test could not show the same quota in both views")
            for rings, clocks in ((window.widgets.quota_rings, window.widgets.quota_countdowns),
                                  (quota_card.quota_rings, quota_card.quota_countdown)):
                rings.layout().activate()
                first, last = rings.rings.values()
                if ([ring.value for ring in rings.rings.values()] != [72, 38]
                        or [(row[2].bar.value(), row[2].bar.maximum(), row[2].color) for row in clocks.rows]
                        != [(180, 180, window.widgets.quota_green), (7380, 10800, window.widgets.quota_green)]):
                    raise RuntimeError("Smoke test could not show both quota rings and reset progress bars")
                if abs(first.x() - (rings.width() - last.x() - last.width())) > 1:
                    raise RuntimeError("Smoke test could not center the quota rings")
            preferences.font_size.setValue(18)
            if (window.font_size != 18 or settings.value("font_size", type=int) != 18 or app.font().pixelSize() != 18
                    or window.menu_button.font().pixelSize() != 18 or preferences.font_size.font().pixelSize() != 18
                    or window.brand.font().pixelSize() != scaled_size(21, 18)
                    or quota_card.quota_countdown.rows[0][1].font().pixelSize() != scaled_size(22, 18)
                    or window.widgets.quota_countdowns.rows[0][1].font().pixelSize() != scaled_size(22, 18)):
                raise RuntimeError("Smoke test could not apply the saved font size to the main window and overlays")
            preferences.reset_font_button.click()
            if (settings.value("font_size", type=int) != DEFAULT_FONT_SIZE
                    or quota_card.quota_countdown.rows[0][1].font().pixelSize() != 22):
                raise RuntimeError("Smoke test could not restore the default font size")
            overlay.cards[QUOTA_CARD_ID].close_button.click()
            if window.widgets.options.quota_overlay or not window.widgets.options.quota_enabled:
                raise RuntimeError("Smoke test could not hide just the quota overlay")
            window.widgets.configure(WidgetOptions())
            window.switch(0)
            if list(preferences.retention_parts) != ["months", "days", "hours", "minutes", "seconds"]:
                raise RuntimeError("Smoke test could not open the full retention controls")
            recycle = RecycleDialog(window, preferences)
            if recycle.table.rowCount() < 1:
                raise RuntimeError("Smoke test could not display deleted events in the recycle bin")
            recycle.table.selectRow(0)
            restored = recycle.selected()
            recycle.restore_button.click()
            if not any(event["name"] == restored["name"] for event in store.events()):
                raise RuntimeError("Smoke test could not restore an event using the recycle bin")
            if recycle.table.rowCount() < 1:
                raise RuntimeError("Smoke test could not verify permanent removal")
            recycle.table.selectRow(0)
            discarded = recycle.selected()
            QTimer.singleShot(0, lambda: QApplication.activeModalWidget().button(
                QMessageBox.StandardButton.Yes).click())
            recycle.discard_button.click()
            if any(item["id"] == discarded["id"] for item in recycle.items):
                raise RuntimeError("Smoke test could not permanently remove the selected item")
            recycle.close()
            with store.db:
                store.db.execute("INSERT INTO countdown_snapshots VALUES (?, ?, ?)",
                                 ("c03f7377-ab1c-4ed1-9954-7d6239f18428", "Legacy event", due.isoformat()))
            old_event = store.legacy_countdown_events(now)[0]
            recovery = RecordDialog("events", old_event, store, preferences)
            recovery.name.setText("Edited legacy event")
            recovery.save()
            if (not any(event["name"] == "Edited legacy event" for event in store.events())
                    or store.legacy_countdown_events(now)):
                raise RuntimeError("Smoke test could not edit and recover a legacy event")
            preferences.set_color("green")
            if window.theme_color != "green" or settings.value("appearance")["color"] != "green":
                raise RuntimeError("Smoke test could not apply a custom theme color")
            preferences.apply_preset("default")
            if (window.theme_color, window.tone) != ("blue", "default"):
                raise RuntimeError("Smoke test could not apply the theme preset")
            preferences.apply_preset("kaltsit")
            if ((window.theme_color, window.tone) != ("lime", "kaltsit")
                    or "博士" not in preferences.preview.text() or window.menu_button.text() != "应用设置"):
                raise RuntimeError("Smoke test could not apply the new theme and copy")
            preferences.apply_preset("haruka")
            if ((window.theme_color, window.tone) != ("pink", "haruka")
                    or "便签" not in preferences.preview.text()):
                raise RuntimeError("Smoke test could not apply the Haruka preset")
            gallery = ThemeDialog(window, preferences)
            gallery.theme_selected.connect(preferences.apply_preset)
            gallery.theme_selected.connect(gallery.refresh_selection)
            gallery.show()
            app.processEvents()
            if (gallery.tabs.count() != len(THEME_GROUPS) or set(gallery.cards) != set(PRESETS)
                    or any(avatar.pixmap().isNull() for avatar in gallery.avatars.values()) or gallery.grab().isNull()):
                raise RuntimeError("Smoke test could not display the theme gallery and avatars")
            if gallery.avatars["stellasora_firefly"].pixmap().toImage() == gallery.avatars["starrail_firefly"].pixmap().toImage():
                raise RuntimeError("Smoke test loaded the same avatar for the two Firefly themes")
            for key in PRESETS:
                label, color, tone = PRESETS[key]
                gallery.buttons[key].click()
                if ((window.theme_color, window.tone) != (color, tone)
                        or preferences.preview.text() != window.copy_text("test_message")
                        or gallery.buttons[key].isEnabled()):
                    raise RuntimeError(f"Smoke test could not apply {label}")
            gallery.close()
            for step in range(3):
                warning = ResetWarningDialog(preferences, "hoshiguma", step)
                warning.show()
                warning.accept()
                if warning.confirm.isEnabled() or not warning.isVisible():
                    raise RuntimeError("Smoke test could skip the reset waiting period")
                warning.reject()
            preferences.apply_preset("default")
            if window.menu_button.text() != "设置":
                raise RuntimeError("Smoke test could not restore default copy")
            with store.db:
                other_term = store.timetable.save_term(dict(
                    name="Second smoke semester", periods=term["periods"], week_count=term["week_count"],
                    start_date=term["start_date"],
                ))
            window.load_terms(term["id"])
            manager = TermManagerDialog(window, preferences)
            manager.reload(other_term)
            if (manager.terms.count() != 2 or manager.selected_term_id() != other_term
                    or window.current_term()["id"] != term["id"]):
                raise RuntimeError("Smoke test could not select a different term in the manager")
            manager.current_button.click()
            if window.current_term()["id"] != other_term or settings.value("selected_term") != other_term:
                raise RuntimeError("Smoke test could not set the current term from management")
            timing = CourseReminderDialog({"required": [65]}, preferences)
            field, times = timing.entries["required"]
            field.parts[-1][1].setValue(5)
            timing.add_time(field, times)
            if timing.values()["required"] != [65, 5] or timing.values()["optional"]:
                raise RuntimeError("Smoke test could not set multiple course reminders")
            timing.close()
            candidates = store.timetable.records(term["id"])
            batch = SimilarAttendanceDialog(candidates, "required", manager)
            batch.check_all(Qt.CheckState.Checked)
            for index, candidate in enumerate(candidates):
                batch.table.cellWidget(index, 3).setText(str(candidate["weeks"][0]))
            batch.apply_selected()
            if len(batch.selection) != len(candidates) or not all(len(weeks) == 1 for weeks in batch.selection.values()):
                raise RuntimeError("Smoke test could not select weeks for all similar courses")
            manager.close()
            preferences.close()
            window.set_theme_mode("dark")
            window.lock_action.trigger()
            if not window.locked or window.grip.isVisible() or settings.value("theme_mode") != "dark":
                raise RuntimeError("Smoke test could not apply appearance and window settings")
            app.processEvents()
            window.resize(460, 365)
            window.save_geometry()
            window.resize(420, 335)
            window.restore_window_geometry()
            if (window.width(), window.height()) != (460, 365):
                raise RuntimeError("Smoke test could not restore logical window size")
            backing = window.grab()
            if backing.isNull():
                raise RuntimeError("Smoke test could not render the window")
            if native_display:
                sample = sample_display(window)
                if not sample.matches():
                    raise RuntimeError(f"Windows and Qt disagree about display scale: {sample}")
                if abs(backing.width() - window.width() * sample.qt_ratio) > 1:
                    raise RuntimeError("Rendered window does not use the monitor scale")
            exit_now = datetime.now().replace(microsecond=0)
            store.save("events", dict(name="Exit smoke test", kind="personal",
                                      due=(exit_now + timedelta(minutes=5)).isoformat(timespec="seconds"),
                                      leads=[300], countdown=True))
            store.claim_reminders(exit_now)
            verify_single_click_exit(app, window, exit_now, from_settings=False)
            second_window = CampusWindow(store, settings, startup, app_icon())
            verify_single_click_exit(app, second_window, exit_now, from_settings=True)
            return 0
        sys.excepthook = report_error
        if at_login and native_display:
            gate = LoginDisplayGate()
            display_timer = QTimer(window, interval=250)
            shown = False

            def check_display():
                nonlocal shown
                if QApplication.activeModalWidget() is not None:
                    return
                now = monotonic()
                sample = sample_display(window)
                if shown or window.isVisible():
                    shown = True
                    state = gate.check_visible(sample, now, not display_retried and not QApplication.mouseButtons())
                else:
                    state = gate.check(sample, now, display_retried)
                if state == "wait":
                    return
                if state == "retry":
                    display_timer.stop()
                    logging.warning("Retrying login startup after a persistent DPI mismatch")
                    app.exit(RETRY_DISPLAY)
                elif state == "show":
                    window.restore_window_geometry()
                    window.show()
                    shown = True
                    display_timer.setInterval(1000)
                    logging.info("Window shown with %s", sample_display(window))
                else:
                    display_timer.stop()

            display_timer.timeout.connect(check_display)
            display_timer.start()
        else:
            window.show()
            if native_display:
                logging.info("Window shown with %s", sample_display(window))
        app_result = app.exec()
    except Exception:
        logging.exception("CampusWidgets failed")
        raise
    finally:
        try:
            if store is not None:
                store.db.close()
        finally:
            logging.info("CampusWidgets stopped")
            logging.getLogger().removeHandler(handler)
            handler.close()
        if window is not None and window.reset_requested and not compatibility:
            roaming = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "CampusWidgets"
            settings.sync()
            failures = remove_data_files((folder, roaming))
            try:
                startup.clear()
            except OSError:
                failures.append("Windows 登录启动项")
            if failures:
                QMessageBox.warning(None, "CampusWidgets", "以下数据未能清除：\n" + "\n".join(failures))
    return app_result


def report_error(exc_type, error, traceback):
    logging.error("Unhandled application error", exc_info=(exc_type, error, traceback))
    QMessageBox.critical(None, "CampusWidgets", "程序发生错误。详情见日志。")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", action="version", version=f"CampusWidgets {__version__}")
    parser.add_argument("--smoke-test", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--startup", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--display-retried", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    native_display = prepare_windows_display()
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication([sys.argv[0]])
    app.setApplicationName("CampusWidgets")
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    font = QFont("Microsoft YaHei UI")
    font.setPixelSize(DEFAULT_FONT_SIZE)
    app.setFont(font)
    app.setQuitOnLastWindowClosed(False)
    try:
        if args.smoke_test:
            with TemporaryDirectory(prefix="campuswidgets-smoke-") as directory:
                return run(app, Path(directory), smoke=True, native_display=native_display)
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        result = run(app, local / "CampusWidgets", at_login=args.startup,
                     native_display=native_display, display_retried=args.display_retried)
        if result == RETRY_DISPLAY:
            command = [sys.executable]
            if not getattr(sys, "frozen", False):
                command.append(str(Path(__file__).resolve()))
            command.extend(("--startup", "--display-retried"))
            env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
            extracted = getattr(sys, "_MEIPASS", None)
            if extracted:
                env["PATH"] = os.pathsep.join(path for path in env.get("PATH", "").split(os.pathsep)
                                              if os.path.normcase(path) != os.path.normcase(extracted))
            subprocess.Popen(command, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
            return 0
        return result
    except Exception:
        if sys.stderr is not None:
            logging.exception("CampusWidgets failed")
        if not args.smoke_test:
            QMessageBox.critical(None, "CampusWidgets", "程序无法安全启动。请检查数据目录的权限及其中的日志。")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
