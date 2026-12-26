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

from PySide6.QtCore import QDate, QDateTime, QEventLoop, QLockFile, QObject, QPoint, QRect, QSettings, Qt, QTime, QTimer, QUrl, Slot
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from campuswidgets import __version__
from campuswidgets.theme_engine import ACCENTS, PRESETS, RETRAVELLER_THEMES, THEME_GROUPS
from campuswidgets.data import Store
from campuswidgets.data_reset import remove_data_files
from campuswidgets.course_options import CourseReminderDialog, SimilarAttendanceDialog
from campuswidgets.countdown import EDGE_MARGIN, QUOTA_CARD_ID, SLEEP_CARD_ID, TODO_CARD_ID
from campuswidgets.theme_engine import DAY_PREFIX, day_caption
from campuswidgets.theme_engine import DIALECTS
from campuswidgets.display import (
    LoginDisplayGate, RESET_DISPLAY, RESTART_DISPLAY_LABEL, RETRY_DISPLAY, prepare_windows_display, sample_display,
)
from campuswidgets.instance import InstanceListener, send_exit_request, take_over
from campuswidgets.quota import QuotaWindow
from campuswidgets.profile import (
    CompatibilityStartup, check_copied_database, copy_profile, mark_profile_version, newer_profile_version,
    validate_copied_store,
)
from campuswidgets.reset_dialog import ResetWarningDialog
from campuswidgets.recycle_dialog import RecycleDialog
from campuswidgets.retention import Retention
from campuswidgets.schedule_dialogs import TermCourseDialog, TermDialog
from campuswidgets.settings_dialog import SettingsDialog
from campuswidgets.term_manager import TermManagerDialog
from campuswidgets.theme_dialog import ThemeDialog
from campuswidgets.theme_rotation import RotationOptions
from campuswidgets.theme_rotation_dialog import ThemeRotationDialog
from campuswidgets.startup import WindowsStartup
from campuswidgets.typography import DEFAULT_FONT_SIZE, scaled_size
from campuswidgets.window import TODO_PAGE, WIDGETS_PAGE, CampusWindow, RecordDialog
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


def verify_single_click_exit(app, window, now, *, from_settings, reset_display=False):
    window.show()
    window.update_countdowns(now, force=True)
    if not window.countdown_overlay.isVisible():
        raise RuntimeError("Smoke test could not open an active overlay before quitting")

    def exit_from_settings():
        if window.settings_dialog is None:
            app.exit(27)
            return
        button = window.settings_dialog.reset_display_button if reset_display else window.settings_dialog.exit_button
        button.click()

    def open_settings():
        QTimer.singleShot(50, exit_from_settings)
        window.show_settings()

    watchdog = QTimer(singleShot=True, interval=2500)
    watchdog.timeout.connect(lambda: app.exit(28))
    watchdog.start()
    action = window.reset_display_action if reset_display else window.exit_action
    QTimer.singleShot(0, open_settings if from_settings else action.trigger)
    status = app.exec()
    watchdog.stop()
    entry = "settings" if from_settings else "tray"
    expected = RESET_DISPLAY if reset_display else 0
    if (status != expected or not window.exiting or window.isVisible() or window.countdown_overlay.isVisible()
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
        if lock.error() != QLockFile.LockError.LockFailedError:
            QMessageBox.warning(None, "CampusWidgets", "无法锁定数据目录。请检查目录权限。")
            return 1
        owner = lock.getLockInfo()
        pid = owner[0] if owner else 0
        answer = QMessageBox.question(None, "CampusWidgets 已在运行",
                                      "是否退出正在运行的 CampusWidgets 并打开此实例？",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return 0
        if not take_over(lock, folder, pid):
            QMessageBox.warning(None, "CampusWidgets", "原实例未能自动退出。请从系统托盘退出原实例后重试。"
                                "早于 0.14.0 的版本不支持自动交接。")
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
                    return run_profile(app, Path(temporary), compatibility=True, native_display=native_display,
                                       instance_folder=folder)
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
                compatibility=False, instance_folder=None):
    handler = RotatingFileHandler(folder / "campuswidgets.log", maxBytes=512 * 1024,
                                  backupCount=2, encoding="utf-8")
    logging.basicConfig(handlers=[handler], level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", force=True)
    logging.info("CampusWidgets starting")
    settings = QSettings(str(folder / "settings.ini"), QSettings.Format.IniFormat)
    store = None
    window = None
    listener = None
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
        startup = CompatibilityStartup() if smoke or compatibility else WindowsStartup(__file__)
        if not smoke and not at_login and not compatibility:
            try:
                startup.repair_existing()
            except OSError:
                logging.exception("Could not repair the startup entry")
        if smoke:
            settings.setValue("appearance", {"color": "green", "tone": "endfield_zhuangfangyi"})
        if getattr(sys, "frozen", False) and not smoke and not compatibility:
            from campuswidgets.legacy_pets import migrate_previous
            from campuswidgets.pet_store import PetStore
            old = Path(sys.executable).parent.parent / "0.23.9" / "CampusWidgets.exe"
            if old.is_file() and not settings.value("pet/migrated024", False, type=bool):
                try:
                    migrate_previous(old, PetStore(Path(folder) / "pets"))
                    settings.setValue("pet/migrated024", True)
                except (OSError, ValueError):
                    logging.exception("Companion migration incomplete")
                    QMessageBox.warning(None, "桌宠迁移", "本地资源已保留。请在桌宠资源管理中检查并手动迁移。")
        window = CampusWindow(store, settings, startup, app_icon(), compatibility=compatibility,
                              pet_store=Path(folder) / "pets")
        if not smoke:
            listener = InstanceListener(instance_folder or folder, window.close_application, window)
        if smoke:
            if (window.theme_color != "grass_green"
                    or settings.value("appearance") != {"color": "grass_green", "tone": "endfield_zhuangfangyi"}):
                raise RuntimeError("Smoke test could not update Zhuang Fangyi's previous green preset")
            window.set_appearance("blue", "default")
            window.show()
            for group in ("courses", "events"):
                dialog = RecordDialog(group, None, store, window)
                dialog.name.setText("Smoke test")
                if group == "events":
                    dialog.kind.setCurrentIndex(dialog.kind.findData("school"))
                    dialog.location.setText("东区礼堂")
                    dialog.travel.setValue(20)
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
            if (reopened_event.travel.value() != 20 or reopened_event.kind.currentData() != "school" or reopened_event.location.text() != "东区礼堂"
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
            travel_record = dict(card.record, travel_minutes=1, color_seconds=120)
            card.update_clock(travel_record, due - timedelta(seconds=121))
            if card.next_course.isHidden() or not card.other_progress.isHidden():
                raise RuntimeError("Departure clock or progress had the wrong visibility outside the red interval")
            card.update_clock(travel_record, due - timedelta(seconds=90))
            if ("距出发 00:00:30" not in card.departure_value.text() or due.strftime("%Y-%m-%d") not in card.next_course.text()
                    or card.other_progress.isHidden()
                    or card.other_progress.bar.value() != 30 or card.other_progress.bar.maximum() != 60):
                raise RuntimeError("Departure countdown or progress did not match travel time")
            card.update_clock(dict(travel_record, travel_minutes=0), now)
            if "示例活动中心" not in card.details.text():
                raise RuntimeError("Smoke test could not show the location after the final advance reminder")
            if not any(event["id"] in overlay.cards for event in store.events()):
                raise RuntimeError("Smoke test found a countdown whose event was deleted prematurely")
            verify_reminder_clicks(app, window)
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
                window.set_overlay_topmost_mode("normal")
                window.raise_topmost_action.trigger()
                if (native.is_topmost(overlay_handle)
                        or blocker_handle not in native.windows_above(overlay_handle)
                        or window.settings.value("countdown_topmost_mode") != "normal"):
                    raise RuntimeError("Smoke test could not place a normal-pinned countdown behind a topmost window")
                regular = QWidget(None, Qt.WindowType.Tool)
                regular.setGeometry(overlay.geometry())
                regular.show()
                regular_handle = int(regular.winId())
                native.raise_without_focus(regular_handle, after=native.HWND_TOP)
                window.ensure_overlay_topmost(force=True)
                if (regular_handle in native.windows_above(overlay_handle)
                        or blocker_handle not in native.windows_above(overlay_handle)):
                    raise RuntimeError("Smoke test could not restore normal pinning over a regular window")
                native.raise_without_focus(regular_handle, after=native.HWND_TOP)
                set_order = native.set_window_pos

                def ignore_ordinary_raise(handle, after, *args):
                    if handle == overlay_handle and after == native.HWND_TOP:
                        return True
                    return set_order(handle, after, *args)

                native.set_window_pos = ignore_ordinary_raise
                try:
                    window.raise_topmost_action.trigger()
                finally:
                    native.set_window_pos = set_order
                if (native.is_topmost(overlay_handle) or regular_handle in native.windows_above(overlay_handle)
                        or blocker_handle not in native.windows_above(overlay_handle)):
                    raise RuntimeError("Smoke test could not recover normal pinning after HWND_TOP had no effect")
                regular.close()
                overlay.selector.showPopup()
                app.processEvents()
                popup = overlay.selector.visible_popup()
                if popup is None:
                    raise RuntimeError("Smoke test could not open the normal-pinned countdown selector")
                popup_handle = int(popup.winId())
                if (blocker_handle not in native.windows_above(popup_handle)
                        or popup_handle not in native.windows_above(overlay_handle)):
                    raise RuntimeError("Smoke test could not keep the normal-pinned selector between the blocker and overlay")
                overlay.selector.hidePopup()
                window.set_overlay_topmost_mode("full")
                if blocker_handle in native.windows_above(overlay_handle):
                    raise RuntimeError("Smoke test could not switch back to full pinning")
                blocker.close()
                window.auto_topmost_action.setChecked(True)
            theme_mode = window.theme_mode
            for mode in ("light", "dark", theme_mode):
                window.set_theme_mode(mode)
                app.processEvents()
                if not overlay.isVisible() or not callable(card.event):
                    raise RuntimeError("Smoke test could not update the visible countdown palette")
            event = store.events(event_id=card.record["id"])[0]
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
            window.timer.stop()
            overlay.update_events(parallel_cues, now)
            if window.window_order:
                app.processEvents()
                overlay.selector.showPopup()
                app.processEvents()
                popup = overlay.selector.visible_popup()
                window.ensure_overlay_topmost(force=True)
                if popup is None or not popup.isVisible():
                    raise RuntimeError(f"Smoke test could not keep the countdown selector open (items: {overlay.selector.count()})")
                if int(overlay.winId()) in window.window_order.windows_above(int(popup.winId())):
                    raise RuntimeError("Smoke test found the countdown overlay above its selector")
                overlay.selector.hidePopup()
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
            from PySide6.QtGui import QWheelEvent
            wheel = QWheelEvent(QPoint(), QPoint(), QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
                                Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.ScrollUpdate, False)
            app.sendEvent(overlay.scroll.viewport(), wheel)
            if overlay.range_start != 1:
                raise RuntimeError("Wheel did not move the visible interval")
            overlay.restore_position()
            if overlay.range_start:
                raise RuntimeError("Restore did not reset the interval")
            for corner in ("top_left", "top_right", "bottom_left", "bottom_right"):
                overlay.set_corner(corner)
                area = overlay.screen().availableGeometry()
                frame = overlay.geometry()
                if ((frame.top() != area.top() if corner.startswith("top") else frame.bottom() != area.bottom())
                        or (frame.left() != area.left() + EDGE_MARGIN if corner.endswith("left")
                            else frame.right() != area.right() - EDGE_MARGIN)):
                    raise RuntimeError(f"Incorrect overlay position: {corner}")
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
            countdown_settings = SettingsDialog(window)
            if (window.reset_display_action.text() != RESTART_DISPLAY_LABEL
                    or countdown_settings.reset_display_button.text() != RESTART_DISPLAY_LABEL):
                raise RuntimeError("Smoke test found an incorrect restart action label")
            visible_card = next(iter(overlay.cards.values()))
            countdown_settings.show_countdown_current_time.setChecked(False)
            if (not visible_card.current.isHidden() or visible_card.target.isHidden()
                    or settings.value("countdown_show_current_time", type=bool)):
                raise RuntimeError("Smoke test could not hide the countdown clock while retaining the target")
            countdown_settings.show_countdown_current_time.setChecked(True)
            if visible_card.current.isHidden():
                raise RuntimeError("Smoke test could not restore the countdown clock")
            overlay.minimize()
            countdown_settings.reopen_countdown_button.click()
            if not overlay.isVisible():
                raise RuntimeError("Smoke test could not reopen the countdown from Settings")
            overlay.move(QPoint(30, 30))
            overlay.finish_drag()
            if settings.value("countdown_anchor") != overlay.geometry().bottomRight():
                raise RuntimeError("Smoke test could not save the dragged position")
            overlay.restore_position()
            if settings.contains("countdown_position") or settings.contains("countdown_anchor"):
                raise RuntimeError("Smoke test could not reset the dragged position")
            window.timer.start()
            window.update_countdowns(now, force=True)
            next(iter(overlay.cards.values())).close_button.click()
            if store.active_countdowns(now) or overlay.isVisible():
                raise RuntimeError("Smoke test could not complete a countdown")
            if countdown_settings.reopen_countdown_button.isEnabled():
                raise RuntimeError("Smoke test allowed reopening an empty countdown from Settings")
            countdown_settings.close()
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
            window.day_steps[1].click()
            window.week_steps[0].click()
            if window.day.currentIndex() != 2 or window.week_selector.currentData() != 1:
                raise RuntimeError("Smoke test could not step through weekdays and weeks")
            window.day_steps[0].click()
            window.week_steps[1].click()
            if window.day.currentIndex() != 1 or window.week_selector.currentData() != 2:
                raise RuntimeError("Smoke test could not step back to the previous schedule selection")
            window.day_steps[0].click()
            if window.day.currentIndex() != 7 or window.week_selector.currentData() != 1:
                raise RuntimeError("Smoke test could not move from Monday to the previous Sunday")
            window.day_steps[1].click()
            if (window.day.currentIndex() != 1 or window.week_selector.currentData() != 2
                    or window.tables["courses"].rowCount() != 1):
                raise RuntimeError("Smoke test could not move from Sunday to the next Monday")
            window.week_selector.setCurrentIndex(1)
            window.day_steps[0].click()
            first_day = datetime.fromisoformat(term["start_date"]).date()
            if (window.schedule_date(datetime.now().date(), term) != first_day - timedelta(days=1)
                    or window.tables["courses"].rowCount() != 0 or "学期外" not in window.day_label.text()):
                raise RuntimeError("Smoke test could not navigate to the day before the term")
            window.today_button.click()
            today = datetime.now().date()
            if (window.day.currentIndex() != 0 or window.week_selector.currentIndex() != 0
                    or window.schedule_date(today, term) != today):
                raise RuntimeError("Smoke test could not restore both schedule selectors with Today")
            window.term_selector.setCurrentIndex(window.term_selector.findData("legacy"))
            window.day.setCurrentIndex(1)
            window.day_steps[0].click()
            if window.schedule_date(today, None) != today - timedelta(days=today.weekday() + 1):
                raise RuntimeError("Smoke test could not step outside the current week without a term")
            window.day_steps[1].click()
            if window.schedule_date(today, None) != today - timedelta(days=today.weekday()):
                raise RuntimeError("Smoke test could not return to the current week without a term")
            window.set_current_term(term["id"])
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
            if course_card.progress.isHidden() or course_card.progress.color != course_card.colors["muted"]:
                raise RuntimeError("The current course progress did not show before the blue interval")
            if "专心听课" not in course_card.note.text() or "建议到课" not in course_card.details.text():
                raise RuntimeError("Smoke test did not show an in-class note before the urgent threshold")
            overlay.set_show_current_time(False)
            if not course_card.current.isHidden() or course_card.target.isHidden():
                raise RuntimeError("Smoke test could not hide the course clock while retaining the target")
            overlay.set_show_current_time(True)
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
            if preferences.tabs.count() != 8 or preferences.colors.count() != len(ACCENTS):
                raise RuntimeError("Smoke test could not open categorized settings")
            if not preferences.apply_button.isHidden():
                raise RuntimeError("Smoke test found Apply on the appearance tab")
            from types import SimpleNamespace
            from unittest.mock import patch
            with patch.object(window.desktop_pet, "routine",
                              return_value=SimpleNamespace(bedtime="00:00", wake_time="00:00")):
                verify_desktop_companion(app, window, preferences)
            verify_sleep_management(app, window)
            verify_nutrition(window)
            verify_mood(window, app)
            verify_life_report(window, app)
            from campuswidgets.activity_page import ActivityEditor
            exercise = window.activity_page
            editor = ActivityEditor(exercise, {})
            editor.plan.setChecked(True)
            row = exercise.store.save(editor.collect())
            exercise.refresh()
            exercise.setCurrentIndex(1)
            exercise.setCurrentIndex(0)
            if not exercise.chart.rowCount() or exercise.view.rowCount() != 1:
                raise RuntimeError("Activity page did not refresh")
            from unittest.mock import patch as activity_patch
            with activity_patch.object(window, "notify") as notification:
                exercise.notify("start", row["name"])
                exercise.notify("rest")
                exercise.notify("done", row["name"])
                if notification.call_count != 3:
                    raise RuntimeError("Missing activity notification")
            exercise.store.delete(row)
            exercise.refresh()
            verify_staged_settings(window)
            todo_id = store.todos.add("Smoke task")
            store.todos.add("Smoke child", todo_id)
            window.todo.refresh()
            window.switch(TODO_PAGE)
            if window.group != "todos" or TODO_PAGE + 1 != WIDGETS_PAGE:
                raise RuntimeError("Smoke test could not open the todo tab before widgets")
            preferences.show_todo_overlay.click()
            todo_card = overlay.cards[TODO_CARD_ID]
            parent_item = window.todo.tree.topLevelItem(0)
            overlay_item = todo_card.todo_preview.topLevelItem(0)
            parent_item.setCheckState(0, Qt.CheckState.Checked)
            if (parent_item.child(0).checkState(0) != Qt.CheckState.Checked
                    or "1/1" not in overlay_item.text(0)
                    or overlay_item.child(0).checkState(0) != Qt.CheckState.Checked):
                raise RuntimeError("Smoke test could not synchronize parent and preview completion")
            overlay_item.setCheckState(0, Qt.CheckState.Unchecked)
            app.processEvents()
            if (parent_item.child(0).checkState(0) != Qt.CheckState.Unchecked
                    or parent_item.checkState(0) != Qt.CheckState.Unchecked
                    or "0/1" not in overlay_item.text(0)
                    or overlay_item.child(0).checkState(0) != Qt.CheckState.Unchecked):
                raise RuntimeError("Smoke test could not clear parent and preview completion")
            todo_card.close_button.click()
            if preferences.show_todo_overlay.isChecked() or TODO_CARD_ID in [entry["id"] for entry in overlay.events]:
                raise RuntimeError("Smoke test could not hide the todo preview")
            preferences.tabs.setCurrentIndex(4)
            if preferences.apply_button.isHidden():
                raise RuntimeError("Smoke test could not find Apply on the data tab")
            preferences.todo_recycle_delay.set_seconds(3723)
            preferences.todo_hide_delay.set_seconds(7)
            retention_days = window.retention.days + 1
            preferences.retention_parts["days"].setValue(retention_days)
            QTimer.singleShot(0, lambda: QApplication.activeModalWidget().button(
                QMessageBox.StandardButton.Yes).click())
            preferences.apply_button.click()
            if (settings.value("todo_recycle_delay", type=int) != 3723
                    or settings.value("todo_overlay_hide_delay", type=int) != 7
                    or settings.value("recycle_retention/days", type=int) != retention_days):
                raise RuntimeError("Smoke test could not save both data settings from the footer")
            preferences.todo_recycle_delay.set_seconds(0)
            preferences.todo_hide_delay.set_seconds(0)
            preferences.todo_auto_recycle.setChecked(False)
            preferences.apply_button.click()
            parent_item.setCheckState(0, Qt.CheckState.Checked)
            window.tick()
            if not store.todos.rows():
                raise RuntimeError("Smoke test recycled a task while automatic recycling was disabled")
            preferences.todo_auto_recycle.setChecked(True)
            preferences.apply_button.click()
            if store.todos.rows() or window.todo.tree.topLevelItemCount():
                raise RuntimeError("Smoke test could not automatically recycle the completed task")
            preferences.tabs.setCurrentIndex(5)
            if preferences.apply_button.isHidden():
                raise RuntimeError("Smoke test could not find Apply on the widgets tab")
            preferences.tabs.setCurrentIndex(preferences.sleep_tab)
            preferences.sleep_enabled.setChecked(True)
            preferences.bedtime.setTime(QTime(23, 15))
            preferences.apply_button.click()
            from campuswidgets.window import SLEEP_PAGE
            window.switch(SLEEP_PAGE)
            if window.group != "sleep" or not window.sleep_page.routine_box.isVisible():
                raise RuntimeError("Missing sleep routine on sleep health page")
            preferences.tabs.setCurrentIndex(5)
            window.switch(WIDGETS_PAGE)
            if (window.group != "widgets" or window.sleep_page.routine_box.isVisible()
                    or any(button.isVisible() for button in window.record_buttons)):
                raise RuntimeError("Smoke test could not display the widgets tab")
            sleep_now = datetime(2030, 1, 7, 22, 59, 59)
            if (not window.widgets.tick(sleep_now) or window.widgets.tick(sleep_now + timedelta(seconds=1))
                    or window.widgets.overlay_cards(sleep_now)[0]["id"] != SLEEP_CARD_ID):
                raise RuntimeError("Smoke test could not send a unique bedtime reminder or show its countdown")
            window.update_countdowns(sleep_now, force=True)
            if overlay.cards[SLEEP_CARD_ID].remaining.text() != "00:15:01":
                raise RuntimeError("Smoke test could not display the bedtime countdown")
            preferences.show_countdown_current_time.setChecked(False)
            if not overlay.cards[SLEEP_CARD_ID].current.isHidden():
                raise RuntimeError("Smoke test could not hide the bedtime clock")
            preferences.show_countdown_current_time.setChecked(True)
            preferences.quota_enabled.setChecked(True)
            if preferences.quota_provider.currentData() != "codex":
                raise RuntimeError("Agent quota did not select the existing Codex provider")
            preferences.quota_overlay.setChecked(True)
            # Click the real controls before Apply, without starting any extra provider.
            extra = ("antigravity", "deepseek", "zcode")
            for key in extra:
                preferences.quota_checks[key].click()
            for key, floating in preferences.overlay_checks.items():
                for expected in (False, True, False, True):
                    floating.click()
                    if (floating.isChecked() != expected or preferences.auto_checks[key].isChecked() != expected
                            or any(not box.isChecked() for other, box in preferences.auto_checks.items()
                                   if other != key)):
                        raise RuntimeError("Quota overlay click did not sync just its own auto-query")
            for key in extra:
                preferences.quota_checks[key].click()
            preferences.codex_path.setText(str(folder / "missing-codex.exe"))
            preferences.apply_button.click()
            codex = window.widgets.quotas["codex"]
            for _ in range(10):
                if not codex.reader.pending:
                    break
                app.processEvents()
            if codex.reader.pending:
                raise RuntimeError("Smoke test did not finish the automatic quota retries")
            codex.reader.status = ""
            preferences.quota_refresh_button.click()
            if "找不到 Codex" not in preferences.quota_result.text():
                raise RuntimeError("Smoke test could not request a quota refresh from Settings")
            codex.reader.status = ""
            window.tray.hide()
            window.quota_refresh_action.trigger()
            if window.quota_tray_pending or "找不到 Codex" not in codex.reader.status:
                raise RuntimeError("Smoke test could not request a quota refresh from the tray")
            window.tray.show()
            quota_reset = datetime.now().replace(microsecond=0) + timedelta(minutes=5, seconds=7)
            codex.reader.windows = [
                QuotaWindow("5 小时", 72, quota_reset),
                QuotaWindow("每周", 38, quota_reset + timedelta(hours=2)),
            ]
            codex.reader.updated = datetime.now()
            codex.reader.status = ""
            codex.update_quota()
            if (codex.quota_countdown_rows(quota_reset - timedelta(seconds=307))[0][1] != 307
                    or codex.quota_countdown_rows(quota_reset - timedelta(seconds=306))[0][1] != 306
                    or codex.quota_countdown_rows(quota_reset)[0] != ("5 小时", 0, 180, True)):
                raise RuntimeError("Smoke test could not count down to the quota reset by the second")
            quota_urgent = quota_reset - timedelta(minutes=3)
            codex.render_quota(quota_urgent)
            window.update_countdowns(quota_urgent, force=True)
            overlay.selector.setCurrentIndex(overlay.selector.findData(QUOTA_CARD_ID))
            quota_card = overlay.cards[QUOTA_CARD_ID]
            if quota_card.quota_refresh_button.isHidden():
                raise RuntimeError("Smoke test could not find the quota overlay refresh button")
            if ("5 小时 · 状态：足够" not in quota_card.note.text()
                    or "每周 · 状态：告急" not in codex.quota_status.text()
                    or f"{quota_reset:%H:%M:%S}" not in quota_card.note.text()
                    or "即将重置" not in quota_card.note.text()
                    or quota_card.quota_countdown.rows[0][1].font().pixelSize() != 22
                    or not quota_card.quota_countdown.rows[0][1].styleSheet()
                    or codex.quota_countdowns.rows[0][1].text() != "00:03:00"):
                raise RuntimeError("Smoke test could not show the same quota in both views")
            for rings, clocks in ((codex.quota_rings, codex.quota_countdowns),
                                  (quota_card.quota_rings, quota_card.quota_countdown)):
                rings.layout().activate()
                first, last = rings.rings.values()
                if ([ring.value for ring in rings.rings.values()] != [72, 38]
                        or [(row[2].bar.value(), row[2].bar.maximum(), row[2].color) for row in clocks.rows]
                        != [(180, 180, codex.quota_green), (7380, 10800, codex.quota_green)]):
                    raise RuntimeError("Smoke test could not show both quota rings and reset progress bars")
                if abs(first.x() - (rings.width() - last.x() - last.width())) > 1:
                    raise RuntimeError("Smoke test could not center the quota rings")
                if [(row[3].value(), row[3].maximum(), row[3].isHidden()) for row in clocks.rows] != [
                        (180, 18000, False), (7380, 604800, False)]:
                    raise RuntimeError("The warning interval changed the full quota cycle scale")
                early = quota_reset - timedelta(seconds=9000)
                clocks.update_rows(codex.quota_countdown_rows(early), codex.quota_green, codex.quota_periods())
                if (not clocks.rows[0][2].isHidden() or clocks.rows[0][3].value() != 9000
                        or "50%" not in clocks.rows[0][3].toolTip()):
                    raise RuntimeError("The full cycle did not show time remaining before the warning")
                clocks.update_rows(codex.quota_countdown_rows(quota_urgent), codex.quota_green, ())
                if not clocks.rows[0][3].isHidden() or clocks.rows[0][2].isHidden():
                    raise RuntimeError("Disabling full cycle progress also disabled the warning")
                clocks.update_rows(codex.quota_countdown_rows(quota_reset), codex.quota_green, codex.quota_periods())
                if not clocks.rows[0][3].isHidden() or not clocks.rows[0][2].isHidden():
                    raise RuntimeError("Stale progress remained after reset")
            both_windows = codex.reader.windows
            weekly_only = [QuotaWindow("每周", 99.99, quota_reset)]
            for windows in (weekly_only, [], both_windows[:1], both_windows):
                codex.reader.windows = windows
                codex.render_quota(quota_urgent)
                quota_card.update_clock(codex.overlay_card(quota_urgent), quota_urgent)
                for rings in (codex.quota_rings, quota_card.quota_rings):
                    rings.layout().activate()
                    visible = [ring for ring in rings.rings.values() if not ring.isHidden()]
                    if (rings.isHidden() != (not windows)
                            or [ring.value for ring in visible] != [w.remaining for w in windows]):
                        raise RuntimeError("Quota rings did not follow available windows")
                    if len(visible) == 1:
                        ring = visible[0]
                        if windows is weekly_only and "99.99%" not in ring.toolTip():
                            raise RuntimeError("Weekly quota lost fractional precision")
                        if abs(2 * ring.x() + ring.width() - rings.width()) > 1:
                            raise RuntimeError("Single quota ring was not centered")
            preferences.font_size.setValue(18)
            if (window.font_size != 18 or settings.value("font_size", type=int) != 18 or app.font().pixelSize() != 18
                    or window.menu_button.font().pixelSize() != 18 or preferences.font_size.font().pixelSize() != 18
                    or window.brand.font().pixelSize() != scaled_size(21, 18)
                    or quota_card.quota_countdown.rows[0][1].font().pixelSize() != scaled_size(22, 18)
                    or codex.quota_countdowns.rows[0][1].font().pixelSize() != scaled_size(22, 18)):
                raise RuntimeError("Smoke test could not apply the saved font size to the main window and overlays")
            preferences.reset_font_button.click()
            if (settings.value("font_size", type=int) != DEFAULT_FONT_SIZE
                    or quota_card.quota_countdown.rows[0][1].font().pixelSize() != 22):
                raise RuntimeError("Smoke test could not restore the default font size")
            codex.reader.status = ""
            quota_card.quota_refresh_button.click()
            if "找不到 Codex" not in codex.reader.status:
                raise RuntimeError("Smoke test could not request a quota refresh from the overlay")
            codex.reader.automatic = True
            codex.reader.phase = "retry"
            codex.reader.retry.start(60000)
            overlay.cards[QUOTA_CARD_ID].close_button.click()
            if codex.reader.pending or codex.reader.retry.isActive():
                raise RuntimeError("Hiding a quota left an automatic retry running")
            if (window.widgets.options.quota_overlay or not window.widgets.options.quota_enabled
                    or codex.timer.isActive() or codex.auto_query or preferences.auto_checks["codex"].isChecked()):
                raise RuntimeError("Smoke test could not hide just the quota overlay")
            from dataclasses import replace as replace_options
            from unittest.mock import patch as temporary_patch
            saved_options = window.widgets.options
            with (temporary_patch.dict("os.environ", DEEPSEEK_API_KEY="", ZHIPUAI_API_KEY=""),
                  temporary_patch("campuswidgets.online_quota.credential", return_value="")):
                for provider, expected in (("deepseek", "北京时间"), ("zcode", "ZHIPUAI_API_KEY")):
                    preferences.quota_provider.setCurrentIndex(preferences.quota_provider.findData(provider))
                    window.widgets.configure(replace_options(saved_options, quota_provider=provider))
                    if expected not in window.widgets.quotas[provider].quota_status.text():
                        raise RuntimeError("Quota provider selection did not refresh the card")
                    if provider == "deepseek":
                        from campuswidgets.online_quota import BEIJING
                        for _ in range(5):
                            preferences.deepseek_progress.click()
                            preferences.deepseek_fun.click()
                        if preferences.deepseek_lead.isEnabled() or not preferences.widget_options().deepseek_fun:
                            raise RuntimeError("DeepSeek controls did not track repeated changes")
                        preferences.deepseek_progress.click()
                        preferences.deepseek_fun.click()
                        panel = window.widgets.quotas[provider]
                        panel.reader.accept_data(dict(is_available=True, balance_infos=[
                            dict(currency="CNY", total_balance="5", topped_up_balance="5", granted_balance="0")]))
                        panel.render_quota(datetime(2026, 12, 14, 8, 55, tzinfo=BEIJING))
                        display = panel.balance_display
                        if (display.funds.value() != 5000 or display.clock.text() != "00:05:00"
                                or display.progress.color == panel.quota_green):
                            raise RuntimeError("Missing DeepSeek low balance or peak forecast")
                preferences.quota_provider.setCurrentIndex(preferences.quota_provider.findData("codex"))
                preferences.quota_overlay.click()
                for key in ("deepseek", "zcode"):
                    for _ in range(5):
                        preferences.quota_checks[key].click()
                preferences.apply_button.click()
                providers = window.widgets.quotas
                if (set(providers) != {"codex", "deepseek", "zcode"}
                        or set(WidgetOptions.load(settings).overlay_providers) != set(providers)):
                    raise RuntimeError("Multi-provider selection was not persisted")
                deepseek = providers["deepseek"]
                deepseek.reader.amounts = {"CNY": "0"}
                deepseek.update_quota()
                window.update_countdowns(datetime.now(), force=True)
                ids = [row["id"] for row in overlay.events if "quota_provider" in row]
                if len(set(ids)) != 3 or ids[0] != deepseek.card_id:
                    raise RuntimeError("Low DeepSeek balance did not move to the front")
                overlay.selector.setCurrentIndex(overlay.selector.findData(deepseek.card_id))
                with (temporary_patch.object(deepseek.reader, "refresh") as refresh,
                      temporary_patch.object(providers["zcode"].reader, "refresh") as other):
                    overlay.cards[deepseek.card_id].quota_refresh_button.click()
                    refresh.assert_called_once()
                    other.assert_not_called()
                overlay.cards[deepseek.card_id].close_button.click()
                if (set(window.widgets.options.overlay_providers) != {"codex", "zcode"}
                        or preferences.overlay_checks["deepseek"].isChecked()
                        or len(window.widgets.quotas) != 3 or deepseek.timer.isActive()
                        or preferences.auto_checks["deepseek"].isChecked()
                        or not all(providers[key].timer.isActive() for key in ("codex", "zcode"))
                        or WidgetOptions.load(settings).quota_paused != "deepseek"):
                    raise RuntimeError("Hiding one quota affected the others")
                with temporary_patch.object(deepseek.reader, "refresh") as refresh:
                    deepseek.refresh_quota()
                    deepseek.tick(datetime.now())
                    refresh.assert_not_called()
                    deepseek.refresh_quota_once()
                    refresh.assert_called_once()
                for key in ("codex", "zcode"):
                    preferences.quota_checks[key].click()
                if preferences.quota_overlay.isChecked() or preferences.widget_options().overlay_providers:
                    raise RuntimeError("Removing other providers exposed a hidden balance")
                preferences.quota_overlay.click()
                if preferences.widget_options().overlay_providers != ("deepseek",):
                    raise RuntimeError("Could not restore the remaining provider")
                preferences.quota_checks["codex"].click()
                preferences.quota_checks["deepseek"].click()
                preferences.quota_overlay.setChecked(False)
            window.widgets.configure(WidgetOptions())
            window.switch(0)
            if list(preferences.retention_parts) != ["months", "days", "hours", "minutes", "seconds"]:
                raise RuntimeError("Smoke test could not open the full retention controls")
            recycle = RecycleDialog(window, preferences)
            recycle.category.setCurrentIndex(recycle.category.findText("待办"))
            if recycle.table.rowCount() != 1 or recycle.items[0]["kind"] != "todo":
                raise RuntimeError("Smoke test could not filter the recycle bin by todo")
            recycle.table.selectRow(0)
            recycle.restore_button.click()
            root = window.todo.tree.topLevelItem(0)
            if recycle.table.rowCount() or root is None or root.childCount() != 1 or root.checkState(0) != Qt.CheckState.Unchecked:
                raise RuntimeError("Smoke test could not restore the task and its child as incomplete")
            recycle.category.setCurrentIndex(recycle.category.findText("事件"))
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
            gallery.show()
            app.processEvents()
            current_card = gallery.cards[window.tone]
            viewport = gallery.theme_pages[window.tone].viewport()
            if not viewport.rect().contains(current_card.mapTo(viewport, current_card.rect().center())):
                raise RuntimeError("Theme gallery did not reveal the active character")
            if (gallery.tabs.count() != len(THEME_GROUPS) or set(gallery.cards) != set(PRESETS)
                    or any(avatar.pixmap().isNull() for avatar in gallery.avatars.values()) or gallery.grab().isNull()):
                raise RuntimeError("Smoke test could not display the theme gallery and avatars")
            if gallery.width() != min(1080, preferences.screen().availableGeometry().width() - 40):
                raise RuntimeError("Smoke test found an unexpected theme gallery width")
            for index, (label, keys) in enumerate(THEME_GROUPS.items()):
                if (gallery.tabs.tabText(index) != label
                        or (not keys and gallery.tabs.widget(index).text() != "敬请期待")):
                    raise RuntimeError("Smoke test could not display the ordered theme groups and placeholders")
            for first, second in (("stellasora_firefly", "starrail_firefly"), ("stellasora_chixia", "wuwa_chixia"),
                                  ("arknights_durin", "genshin_durin"), ("ceobe", "endfield_kay"),
                                  ("ukusik", "arknights_territoriya"), *RETRAVELLER_THEMES.items()):
                if gallery.avatars[first].pixmap().toImage() == gallery.avatars[second].pixmap().toImage():
                    raise RuntimeError(f"Smoke test loaded the same avatar for {PRESETS[first][0]} and {PRESETS[second][0]}")
            for key in PRESETS:
                label, color, tone = PRESETS[key]
                gallery.buttons[key].click()
                if ((window.theme_color, window.tone) != (color, tone)
                        or settings.value("appearance") != {"color": color, "tone": tone}
                        or preferences.preview.text() != window.copy_text("test_message")
                        or window.empty["courses"].text() != window.copy_text("empty_courses")
                        or gallery.buttons[key].isEnabled()):
                    raise RuntimeError(f"Smoke test could not apply {label}")
            for original, retraveller in RETRAVELLER_THEMES.items():
                for source, target, tab in ((original, retraveller, "明日方舟：终末地"),
                                            (retraveller, original, "明日方舟")):
                    gallery.jump_buttons[source].click()
                    page = gallery.tabs.currentWidget()
                    card = gallery.cards[target]
                    center = card.mapTo(page.viewport(), card.rect().center())
                    if (gallery.tabs.tabText(gallery.tabs.currentIndex()) != tab
                            or window.tone != PRESETS[target][2] or window.theme_color != PRESETS[target][1]
                            or gallery.buttons[target].isEnabled() or not page.viewport().rect().contains(center)):
                        raise RuntimeError(f"Smoke test could not jump to and apply {target}")
            if set(gallery.effects) != set(DIALECTS):
                raise RuntimeError("Smoke test could not display exactly the supported theme effects")
            gallery.buttons["nian"].click()
            original_preview = preferences.preview.text()
            original_empty = window.empty["courses"].text()
            gallery.effects["nian"].click()
            if (not window.dialect_enabled("nian") or window.dialect_enabled("dusk")
                    or window.theme_color != "red" or window.tone != "nian"
                    or window.countdown_overlay.tone != "nian/dialect"
                    or preferences.preview.text() != DIALECTS["nian"].preview
                    or gallery.previews["nian"].text() != DIALECTS["nian"].preview
                    or window.empty["courses"].text() == original_empty
                    or window.empty["courses"].text() != window.copy_text("empty_courses")
                    or not preferences.dialect_toggle.isChecked()
                    or not settings.value("theme_effects/nian/dialect", type=bool)):
                raise RuntimeError("Smoke test could not enable and synchronize the Sichuan text variant")
            gallery.buttons["dusk"].click()
            if preferences.dialect_toggle.isChecked() or window.text_tone() != "dusk":
                raise RuntimeError("Smoke test applied one operator's dialect to another")
            gallery.buttons["nian"].click()
            preferences.dialect_toggle.click()
            if (gallery.effects["nian"].isChecked() or preferences.preview.text() != original_preview
                    or window.empty["courses"].text() != original_empty
                    or window.countdown_overlay.tone != "nian"):
                raise RuntimeError("Smoke test could not turn off the dialect effect from Settings")
            for key in ("lin", "swire"):
                gallery.buttons[key].click()
                if gallery.effects[key].isChecked():
                    raise RuntimeError(f"Smoke test unexpectedly enabled the Cantonese effect for {key}")
                gallery.effects[key].click()
                if (window.text_tone() != f"{key}/dialect"
                        or preferences.preview.text() != DIALECTS[key].preview
                        or window.countdown_overlay.tone != f"{key}/dialect"):
                    raise RuntimeError(f"Smoke test could not apply the Cantonese effect for {key}")
            gallery.buttons["lin"].click()
            preferences.dialect_toggle.click()
            if window.dialect_enabled("lin") or not window.dialect_enabled("swire"):
                raise RuntimeError("Smoke test could not toggle the new dialects independently")
            gallery.close()
            rotation_dialog = ThemeRotationDialog(window, preferences)
            rotation_dialog.new_set()
            if rotation_dialog.presets:
                raise RuntimeError("Smoke test selected themes in a new rotation set")
            picker = ThemeDialog(window, rotation_dialog, selected=())
            if picker.jump_buttons:
                raise RuntimeError("Smoke test found apply buttons in the random theme selection")
            if picker.effects:
                raise RuntimeError("Smoke test exposed appearance editing when selecting a rotation range")
            picker.set_all(True)
            if set(picker.selected_keys()) != set(PRESETS):
                raise RuntimeError("Smoke test could not select all rotation themes")
            picker.set_all(False)
            picker.buttons["default"].setChecked(True)
            picker.buttons["w"].setChecked(True)
            if picker.selected_keys() != ("default", "w"):
                raise RuntimeError("Smoke test could not select a cross-category rotation range")
            picker.close()
            rotation_dialog.close()
            preferences.apply_preset("default")
            window.theme_rotation.configure(
                RotationOptions(True, "custom", interval=Retention(days=0, seconds=1), presets=("default", "w")),
                datetime(2030, 1, 1),
            )
            window.rotate_theme(datetime(2030, 1, 1, 0, 0, 1))
            if (window.tone, window.theme_color, preferences.tones.currentData()) != ("w", "red", "w"):
                raise RuntimeError("Smoke test could not rotate to a different preset and update Settings")
            window.theme_rotation.configure(RotationOptions(), datetime.now())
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
            store.save_day("倒数日测试", "2030-02-01", show_on_desktop=True)
            window.switch(2)
            window.countdown_days.refresh(datetime(2030, 1, 30).date())
            if window.group != "days" or window.countdown_days.table.item(0, 2).text() != "还有 2 天":
                raise RuntimeError("Smoke test could not display days before widgets")
            day_key = DAY_PREFIX + store.countdown_days()[0]["id"]
            window.set_appearance("lavender", "lin")
            window.set_dialect_enabled("lin", True)
            overlay.set_mode("switch")
            for stamp, number, color in (
                (datetime(2030, 1, 25), "还有 7 天", "#ffffff"),
                (datetime(2030, 1, 26), "还有 6 天", "#85cefa"),
                (datetime(2030, 2, 1), "就是今天", "#ffffff"),
                (datetime(2030, 2, 2), "已过 1 天", "#ffb57b"),
            ):
                window.update_countdowns(stamp, force=True)
                overlay.selector.setCurrentIndex(overlay.selector.findData(day_key))
                card = overlay.cards[day_key]
                if (card.remaining.text() != number or color not in card.remaining.styleSheet()
                        or card.note.text() != day_caption("lin/dialect")):
                    raise RuntimeError("Smoke test could not display the date-only countdown colors and voice")
            card.close_button.click()
            if store.countdown_days(desktop_only=True) or not store.countdown_days():
                raise RuntimeError("Smoke test deleted or failed to hide a pinned countdown day")
            store.save_day("每月倒数日", "2030-01-31", show_on_desktop=True, repeat={"mode": "monthly"})
            recurring = store.countdown_days(desktop_only=True)[0]
            recurring_key = DAY_PREFIX + recurring["id"]
            for stamp, target in ((datetime(2030, 2, 27, 23, 59, 59), "2030-02-28"),
                                  (datetime(2030, 2, 28), "2030-03-31")):
                window.countdown_days.refresh(stamp.date())
                window.update_countdowns(stamp, force=True)
                overlay.selector.setCurrentIndex(overlay.selector.findData(recurring_key))
                if (window.countdown_days.table.item(0, 1).text() != target
                        or overlay.cards[recurring_key].record["day_date"] != target):
                    raise RuntimeError("Smoke test could not roll the recurring day over at midnight")
            store.delete_day(recurring["id"])
            window.set_appearance("blue", "default")
            window.switch(1)
            task_due = datetime(2031, 1, 1, 12)
            task = RecordDialog("events", None, store, window)
            if task.reminder_priority.currentData() != "high":
                raise RuntimeError("New assignments must default to high priority")
            personal = preferences.event_priorities["personal"]
            personal.setCurrentIndex(1)
            personal.activated.emit(1)
            task.kind.setCurrentIndex(task.kind.findData("personal"))
            if task.reminder_priority.currentData() != "high":
                raise RuntimeError("Custom event priority was not saved")
            personal.setCurrentIndex(0)
            personal.activated.emit(0)
            task.kind.setCurrentIndex(task.kind.findData("exam"))
            if task.reminder_priority.currentData() != "normal":
                raise RuntimeError("New events lost their type defaults")
            task.kind.setCurrentIndex(task.kind.findData("assignment"))
            task.reminder_priority.setCurrentIndex(0)
            task.name.setText("Interval smoke test")
            task.due.setDateTime(QDateTime(task_due))
            task.countdown.setChecked(True)
            task.event_options.interval.setChecked(True)
            task.event_options.end.setDateTime(QDateTime(task_due + timedelta(minutes=5)))
            task.event_options.url.setText("https://example.org/class")
            if task.allow_route.isEnabled():
                raise RuntimeError("Smoke test allowed route planning without a location")
            task.location.setText("东区 A&B")
            if not task.allow_route.isEnabled() or task.allow_route.isChecked():
                raise RuntimeError("Smoke test could not enable the route planning option without opting in")
            task.allow_route.setChecked(True)
            task.save()
            event = next(item for item in store.events() if item["name"] == "Interval smoke test")
            reopened_task = RecordDialog("events", event, store, window)
            if reopened_task.reminder_priority.currentData() != "normal":
                raise RuntimeError("Reopening an assignment replaced its priority")
            if not reopened_task.allow_route.isChecked():
                raise RuntimeError("Smoke test could not reopen saved route permission")
            reopened_task.deleteLater()
            window.settings.setValue("event_colors/assignment/start_color_seconds", 25)
            now = task_due - timedelta(seconds=15)
            store.claim_reminders(now)
            window.update_countdowns(now, force=True)
            overlay.set_mode("switch")
            overlay.selector.setCurrentIndex(overlay.selector.findData(event["id"]))
            card = overlay.cards[event["id"]]
            if ("作业截止" not in card.details.text() or card.link_button.isHidden()
                    or card.route_button.isHidden() or card.progress.color != "#e9474b" or card.progress.bar.maximum() != 25):
                raise RuntimeError("Smoke test could not show the interval start, link and event type")

            class RouteProbe(QObject):
                url = b""

                @Slot(QUrl)
                def capture(self, url):
                    self.url = bytes(url.toEncoded())

            probe = RouteProbe()
            QDesktopServices.setUrlHandler("https", probe, "capture")
            try:
                card.route_button.click()
            finally:
                QDesktopServices.unsetUrlHandler("https")
            if probe.url != b"https://map.baidu.com/search?querytype=s&wd=%E4%B8%9C%E5%8C%BA%20A%26B":
                raise RuntimeError("Smoke test did not dispatch the expected Baidu Maps search")
            urgent_start = card.note.text()
            window.update_countdowns(task_due - timedelta(seconds=26), force=True)
            normal_start = overlay.cards[event["id"]].note.text()
            window.update_countdowns(task_due, force=True)
            current_card = overlay.cards[event["id"]]
            normal_end = current_card.note.text()
            if (current_card.progress.isHidden() or current_card.progress.bar.maximum() != 300
                    or current_card.progress.bar.value() != 300 or current_card.progress.color != current_card.colors["muted"]):
                raise RuntimeError("Interval progress did not start at its full length")
            window.update_countdowns(task_due + timedelta(minutes=4, seconds=40), force=True)
            card = overlay.cards[event["id"]]
            if (card.progress.color != window.course_end_color or card.progress.bar.maximum() != 300
                    or not card.title.text().startswith("距结束")):
                raise RuntimeError("Smoke test could not switch the interval to its end countdown")
            notes = {urgent_start, normal_start, normal_end, card.note.text()}
            if len(notes) != 4 or not all(note and len(note.splitlines()) == 1 for note in notes):
                raise RuntimeError("Smoke test did not show one distinct event note for each urgency and phase")
            card.close_button.click()
            if not store.events(event_id=event["id"])[0].get("completed"):
                raise RuntimeError("Smoke test could not complete the interval using its end countdown")
            verify_planning_tools(app, window, store)
            verify_adaptive_planner(app, window, store)
            verify_workflow_links(app, window, store)
            exit_now = datetime.now().replace(microsecond=0)
            store.save("events", dict(name="Exit smoke test", kind="personal",
                                      due=(exit_now + timedelta(minutes=5)).isoformat(timespec="seconds"),
                                      leads=[300], countdown=True))
            store.claim_reminders(exit_now)
            verify_single_click_exit(app, window, exit_now, from_settings=False)
            second_window = CampusWindow(store, settings, startup, app_icon())
            verify_single_click_exit(app, second_window, exit_now, from_settings=True)
            reset_window = CampusWindow(store, settings, startup, app_icon())
            verify_single_click_exit(app, reset_window, exit_now, from_settings=True, reset_display=True)
            reset_window = CampusWindow(store, settings, startup, app_icon())
            verify_single_click_exit(app, reset_window, exit_now, from_settings=False, reset_display=True)
            instance_window = CampusWindow(store, settings, startup, app_icon())
            listener = InstanceListener(folder, instance_window.close_application, instance_window)
            if not listener.isActive() or not send_exit_request(folder, os.getpid()):
                raise RuntimeError("Smoke test could not send a same-user instance handover request")
            watchdog = QTimer(singleShot=True, interval=2500)
            watchdog.timeout.connect(lambda: app.exit(29))
            watchdog.start()
            status = app.exec()
            watchdog.stop()
            if status or not instance_window.exiting:
                raise RuntimeError("Smoke test could not shut down the existing instance over local IPC")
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
                    window.prepare_shutdown()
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
        if listener is not None:
            listener.close()
        try:
            if store is not None:
                store.db.close()
        finally:
            logging.info("CampusWidgets stopped")
            logging.getLogger().removeHandler(handler)
            handler.close()
        if window is not None and window.reset_requested and not (smoke or compatibility):
            roaming = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "CampusWidgets"
            settings.sync()
            failures = remove_data_files((folder, roaming))
            from campuswidgets.credentials import credential
            for variable in ("DEEPSEEK_API_KEY", "ZHIPUAI_API_KEY"):
                try:
                    credential(variable, "")
                except OSError:
                    failures.append("Windows 凭据 " + variable)
            try:
                startup.clear()
            except OSError:
                failures.append("Windows 登录启动项")
            if failures:
                QMessageBox.warning(None, "CampusWidgets", "以下数据未能清除：\n" + "\n".join(failures))
    return app_result


_error_popup_open = False


def report_error(exc_type, error, traceback):
    global _error_popup_open
    logging.error("Unhandled application error", exc_info=(exc_type, error, traceback))
    if _error_popup_open:
        return
    _error_popup_open = True
    try:
        QMessageBox.critical(None, "CampusWidgets", "程序发生错误。详情见日志。")
    finally:
        _error_popup_open = False


def verify_life_report(window, app):
    import json
    from unittest.mock import patch
    from campuswidgets.life_page import LifeDialog
    from campuswidgets.window import LIFE_PAGE

    window.switch(LIFE_PAGE)
    page = window.life_page
    if page.report is None or any(not b.isHidden() for b in window.tabs[:LIFE_PAGE]):
        raise RuntimeError("Life overview did not switch to its own section")
    dialog = LifeDialog(window, "week")
    dialog.show()
    try:
        dialog.tabs.setCurrentIndex(1)
        for i in range(dialog.mode_chart.count()):
            dialog.mode_chart.setCurrentIndex(i)
            app.processEvents()
            dialog.chart.grab()
        dialog.tabs.setCurrentIndex(3)
        dialog.format.setCurrentIndex(1)
        data = json.loads(dialog.content)
        if ("mood" in data["groups"] or "private smoke sample" in dialog.content
                or "daily" in data["current"]):
            raise RuntimeError("Private data appeared in the default life report")
        with patch.object(window, "pet_text") as send:
            dialog.feedback()
            send.assert_called_once_with("life.week", single=True)
        dialog.mode.setCurrentIndex(dialog.mode.findData("custom"))
        dialog.end.setDate(dialog.start.date().addDays(-1))
        if dialog.content or dialog.tabs.isEnabled():
            raise RuntimeError("Invalid dates retained a previous report")
    finally:
        dialog.close()
        dialog.deleteLater()
        window.switch(0)
    if page.report is not None:
        raise RuntimeError("Life dashboard retained data after navigation")


def verify_mood(window, app):
    from campuswidgets.mood_page import MoodEditor
    from campuswidgets.window import PAGE_INDEX

    if hasattr(window.widgets, "sleep_box"):
        raise RuntimeError("Deprecated routine accessor remains")
    window.switch(PAGE_INDEX["mood"])
    page = window.mood_page
    editor = MoodEditor(page, {})
    editor.scores["stress"].setValue(0)
    editor.scores["mood"].setValue(6)
    editor.fields["tags"].setText("平静、期待")
    editor.note.setPlainText("private smoke sample")
    for index in range(editor.kind.count()):
        editor.kind.setCurrentIndex(index)
        if editor.target.count():
            editor.attach()
    item = page.store.save(editor.collect())
    editor.deleteLater()
    page.refresh()
    if page.view.rowCount() != 1 or page.view.item(0, 2).text() != "0":
        raise RuntimeError("Mood check-in was not visible")
    page.setCurrentIndex(1)
    for index in range(page.period.count()):
        page.period.setCurrentIndex(index)
        app.processEvents()
        if not page.plot.points:
            raise RuntimeError("Missing mood trend")
    page.setCurrentIndex(0)
    page.store.save(dict(item, hidden=True))
    page.refresh()
    if page.view.rowCount():
        raise RuntimeError("Hidden check-in was displayed")
    for _ in range(6):
        page.reveal.click()
    page.reveal.click()
    if page.view.rowCount() != 1:
        raise RuntimeError("Could not reveal private check-in")
    window.switch(0)
    if page.reveal.isChecked() or page.view.rowCount():
        raise RuntimeError("Private view did not close")
    page.store.delete(item["id"])


def verify_nutrition(window):
    from unittest.mock import patch
    from campuswidgets.nutrition import TYPES
    from campuswidgets.nutrition_page import EntryEditor, FoodEditor
    from campuswidgets.window import NUTRITION_PAGE, PAGE_TABS

    page = window.nutrition_page
    if len(PAGE_TABS) != window.pages.count() or len(window.tabs) != window.pages.count():
        raise RuntimeError("Navigation, page names and stacked pages do not match")
    for index, (group, _) in enumerate(PAGE_TABS):
        window.switch(index)
        if group != window.group:
            raise RuntimeError("Incorrect group after switching pages")
    window.switch(NUTRITION_PAGE)
    page.tabs.setCurrentIndex(1)
    food = FoodEditor(page, {})
    window.last_view = None
    QTimer.singleShot(0, window.tick)
    QTimer.singleShot(50, food.reject)
    window.exec_dialog(food)
    if window.last_view is None:
        raise RuntimeError("Timer refresh failed while the food editor was open")
    food.name.setText("测试酸奶")
    food.unit.setText("mL")
    food.base.setText("100")
    food.amount.setText("150")
    food.standard["蛋白质", "g"].setText("3")
    food.energy_unit.setCurrentIndex(food.energy_unit.findData("kJ"))
    food.energy.setText("418.4")
    food.food_type.setCurrentIndex(food.food_type.findData("drink"))
    spec = food.collect()
    if spec["food_type"] != "drink" or ["能量", "kJ", 418.4] not in spec["nutrients"]:
        raise RuntimeError("Food editor lost the selected energy unit or food type")
    first = page.store.save(TYPES[1], spec)
    second = page.store.save(TYPES[1], dict(spec, name="测试饮料"))
    food.deleteLater()
    page.refresh()
    page.food_manage.setChecked(True)
    table = page.tables[TYPES[1]]
    from PySide6.QtCore import QItemSelectionModel
    for index, row in enumerate(page.visible_rows[TYPES[1]]):
        if row["id"] in (first, second):
            table.selectionModel().select(table.model().index(index, 0),
                                          QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
    with patch.object(window, "exec_dialog", return_value=False) as preview:
        page.preview_foods()
        import json
        from PySide6.QtWidgets import QPlainTextEdit
        data = json.loads(preview.call_args.args[0].findChild(QPlainTextEdit).toPlainText())
        if {row["id"] for row in data[TYPES[1]]} != {first, second}:
            raise RuntimeError("Batch food preview did not show the selected JSON")
    page.food_manage.setChecked(False)
    editor = EntryEditor(page, {"items": [spec]})
    editor.name.setText("测试早餐")
    editor.meal.setCurrentIndex(editor.meal.findData("breakfast"))
    entry = editor.collect()
    key = page.store.save(TYPES[0], entry)
    editor.deleteLater()
    page.refresh(key)
    if page.selected(TYPES[0])["id"] != key or "蛋白质  4.5 g" not in page.report.toPlainText():
        raise RuntimeError("Nutrition journal did not show a saved meal and its calculated protein")
    at = datetime.fromisoformat(entry["at"])
    entries, _ = window.timeline_schedule(at - timedelta(minutes=1), at + timedelta(minutes=1))
    if not any(item.kind == "nutrition" and item.id == key for item in entries):
        raise RuntimeError("Actual meal was missing from the timetable")
    with (patch.object(page, "config", dict(page.config, enabled=False, water=True, break_alert=True)),
          patch.object(page, "notify") as notify):
        window.widgets.pomodoro.break_started.emit()
        notify.assert_called_once_with("nutrition.rest")
    page.store.delete(TYPES[0], key, datetime.now())


def verify_sleep_management(app, window):
    import json

    from unittest.mock import patch

    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QDialogButtonBox, QLineEdit, QPlainTextEdit, QTableWidget, QToolTip
    from campuswidgets.recycle_dialog import RecycleDialog
    from campuswidgets.calendar_schedule import schedule_range
    from campuswidgets.sleep_page import SleepEditor
    from campuswidgets.window import SLEEP_PAGE

    page = window.sleep_page
    editor = SleepEditor(page, None)
    editor.kind.setCurrentIndex(1)
    if editor.details.isEnabled() or not editor.end.isEnabled():
        raise RuntimeError("A short sleep did not disable the optional inputs")
    editor.kind.setCurrentIndex(0)
    editor.durations["rem_seconds"][0].setText("1")
    editor.durations["rem_seconds"][1].setText("5.5")
    editor.awake.setPlainText("02:00–02:20")
    editor.values["average_hrv_ms"].setText("42")
    editor.values["hrv_baseline_min_ms"].setText("50")
    editor.values["hrv_baseline_max_ms"].setText("85")
    editor.values["fatigue"].setText("4")
    editor.accept()
    if not editor.result() or (editor.record["sleep_seconds"], editor.record["rem_seconds"]) != (27600, 3930):
        raise RuntimeError("Sleep editor did not calculate a cross-midnight sleep")
    record = editor.record
    key = page.store.save(record)
    editor.deleteLater()
    window.switch(SLEEP_PAGE)
    page.refresh(key)
    stamp = record["end"][:10]
    with (patch.object(page, "target", return_value=480),
          patch.object(page.store, "ratings", return_value={stamp: {"sleep_score": 95}}),
          patch.object(window.desktop_pet, "speak") as pet,
          patch.object(window, "show_reminder_popup") as popup):
        page.trigger_sleep_advice()
        if pet.call_args.args != ("shortfall",) or stamp not in popup.call_args.args[1]:
            raise RuntimeError("The sleep advice action did not replay the selected day's reminder")
        page.trigger_rating_advice()
        if pet.call_args.args != ("rating_a",) or "95 分" not in popup.call_args.args[1]:
            raise RuntimeError("The sleep rating action did not replay the selected day's rating")
    page.tab.setCurrentIndex(1)
    app.processEvents()
    if "主睡眠 1 天" not in page.report.toPlainText() or not page.plot.values:
        raise RuntimeError("Sleep trends were not refreshed from local storage")
    plot = page.plot
    last = plot.plot_area()
    def hover(x):
        point = QPoint(x, last.center().y())
        event = QMouseEvent(QEvent.Type.MouseMove, QPointF(point), QPointF(plot.mapToGlobal(point)),
                            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        app.sendEvent(plot, event)

    with patch.object(QToolTip, "showText") as tooltip:
        hover(last.right())
        if not tooltip.called or "7 小时 40 分" not in tooltip.call_args.args[1]:
            raise RuntimeError("Hovering the sleep chart did not show the source duration")
        hover(last.left())
        if "无记录" not in tooltip.call_args.args[1]:
            raise RuntimeError("Hovering over a date with missing data did not mark it as missing")
        page.trend_metric.setCurrentIndex(page.trend_metric.findData("overview"))
        hover(last.right())
        if len(plot.series) != 7 or "长睡眠合计  7 小时 40 分" not in tooltip.call_args.args[1]:
            raise RuntimeError("Sleep overview is missing a daily series or its hover detail")
        page.trend_metric.setCurrentIndex(page.trend_metric.findData("average_hrv_ms"))
        app.processEvents()
        last = plot.plot_area()
        hover(last.right())
        if (not all(value in tooltip.call_args.args[1] for value in
                    ("HRV  42 ms", "基线下限  50 ms", "基线上限  85 ms"))
                or set(plot.baselines.values()) != {(50, 85)}
                or page.trend_metric.findData("hrv_baseline_min_ms") != -1
                or page.trend_metric.findData("hrv_baseline_max_ms") != -1):
            raise RuntimeError("The combined sleep HRV chart did not show the measured value and both bounds")
        hover(last.left())
        if tooltip.call_args.args[1].count("无记录") != 3:
            raise RuntimeError("A date without HRV or a baseline should report all three values as missing")
        page.trend_metric.setCurrentIndex(0)
    previous_theme = window.theme_color, window.tone
    previous_dialect = window.dialect_enabled("nian")
    stats = page.report.toPlainText().split("\n\n", 1)[1]
    try:
        window.set_appearance(PRESETS["nian"][1], "nian")
        window.set_dialect_enabled("nian", False)
        normal = page.report.toPlainText().split("\n\n", 1)[0]
        window.set_dialect_enabled("nian", True)
        dialect, after = page.report.toPlainText().split("\n\n", 1)
        if dialect == normal or "整周写结尾" not in dialect or stats != after:
            raise RuntimeError("Sleep analysis did not switch dialect independently of the statistics")
    finally:
        window.set_dialect_enabled("nian", previous_dialect)
        window.set_appearance(*previous_theme)
    start = datetime.fromisoformat(record["start"])
    finish = datetime.fromisoformat(record["end"])
    entries, _ = schedule_range(window.store, start, finish, sleep_plan=(None, None))
    actual = [entry for entry in entries if entry.kind == "sleep_actual"]
    if len(actual) != 2:
        raise RuntimeError("The timeline did not exclude awake segments")
    window.open_timeline_entry(actual[0])
    if window.group != "sleep" or page.selected() != key or page.tab.currentIndex() != 0:
        raise RuntimeError("The timeline did not navigate to the sleep record")
    original_exec = window.exec_dialog

    def inspect_export(dialog):
        preview = json.loads(dialog.findChild(QPlainTextEdit).toPlainText())
        if preview["records"].get(key) != record:
            raise RuntimeError("The sleep export preview lost data")
        return False

    window.exec_dialog = inspect_export
    try:
        page.export_range()
        analysis_opened = []

        def inspect_analysis(dialog):
            table = dialog.findChild(QTableWidget)
            if (table is None or (table.rowCount(), table.columnCount()) != (4, 4)
                    or table.item(0, 1).text() != "1 小时 5 分 30 秒"):
                raise RuntimeError("Sleep analysis did not render a four-column phase table")
            analysis_opened.append(True)
            return False

        window.exec_dialog = inspect_analysis
        page.single()
        if not analysis_opened:
            raise RuntimeError("Sleep analysis did not open")
        feedback = []
        old_speak = window.desktop_pet.speak
        window.desktop_pet.speak = lambda cue, **values: feedback.append((cue, values))

        def fill_rating(dialog):
            dialog.findChild(QLineEdit, "sleep_score").setText("80")
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()
            return dialog.result()

        window.exec_dialog = fill_rating
        try:
            page.ratings()
            page.ratings()
            if feedback != [("rating_b", {"score": "80"})]:
                raise RuntimeError("Saving a new score did not trigger exactly one tier-specific pet message")
        finally:
            window.desktop_pet.speak = old_speak
    finally:
        window.exec_dialog = original_exec
    page.store.delete(key, datetime.now())
    page.refresh()
    recycle = RecycleDialog(window, window)
    try:
        row = next(index for index, item in enumerate(recycle.items) if item["kind"] == "sleep")
        def inspect_recycled(dialog):
            details = dialog.findChild(QPlainTextEdit)
            if not details.isReadOnly() or record["start"] not in details.toPlainText():
                raise RuntimeError("The recycle bin preview did not show the archived sleep record")
            return False
        window.exec_dialog = inspect_recycled
        recycle.table.cellDoubleClicked.emit(row, 0)
        if key in page.store.records() or recycle.items[row]["kind"] != "sleep":
            raise RuntimeError("Previewing the recycle bin restored a deleted item")
    finally:
        window.exec_dialog = original_exec
        recycle.close()
        recycle.deleteLater()
    window.switch(0)


def verify_staged_settings(window):
    original = window.widgets.options, window.desktop_pet.options, window.todo_hide_delay
    dialog = SettingsDialog(window)
    try:
        dialog.show()
        dialog.sleep_enabled.setChecked(not original[0].sleep_enabled)
        dialog.pet_throw.setChecked(not original[1].throw_on_release)
        dialog.todo_hide_delay.set_seconds(0)
        dialog.close()
        if (window.widgets.options, window.desktop_pet.options, window.todo_hide_delay) != original:
            raise RuntimeError("Closing settings applied pending edits")
        dialog.show()
        dialog.ok_button.click()
        if (dialog.isVisible() or window.widgets.options.sleep_enabled == original[0].sleep_enabled
                or window.desktop_pet.options.throw_on_release == original[1].throw_on_release
                or window.todo_hide_delay != 0):
            raise RuntimeError("OK did not save pending edits across settings tabs")
    finally:
        dialog.deleteLater()
        window.widgets.configure(original[0])
        window.desktop_pet.configure(original[1])
        window.todo_hide_delay = original[2]
        window.settings.setValue("todo_overlay_hide_delay", original[2])


def verify_desktop_companion(app, window, preferences):
    from PySide6.QtGui import QContextMenuEvent
    from PySide6.QtTest import QTest
    from campuswidgets.pet_window import walking_area
    from campuswidgets.pet_dialog import crop_pet_thumbnail

    from campuswidgets.pet_assets import birthday_voices
    if len(birthday_voices()) != 8:
        raise RuntimeError("Missing companion birthday text supplement")
    pet = window.desktop_pet
    if getattr(sys, "frozen", False):
        if pet.skins or pet.isVisible() or preferences.pet_skin.count():
            raise RuntimeError("Unexpected bundled companion media")
        old = Path(sys.executable).parent.parent / "0.23.9" / "CampusWidgets.exe"
        if old.exists():
            from campuswidgets.legacy_pets import migrate_previous
            migrate_previous(old, pet.store)
            pet.refresh_skins()
            if len(pet.skins) != 7 or any(not s.sound.is_file() for s in pet.skins.values()):
                raise RuntimeError("Legacy media unavailable after migration")
        return
    if pet.isVisible() or preferences.pet_skin.count() != 7:
        raise RuntimeError("Desktop companion defaults or registered outfits were incorrect")
    verify_pet_gallery_and_changelog(window, preferences)
    preferences.tabs.setCurrentIndex(6)
    exusiai = "arknights/exusiai/exusiai_the_new_covenant/"
    preferences.pet_skin.setCurrentIndex(preferences.pet_skin.findData(exusiai + "base"))
    preferences.pet_enabled.setChecked(True)
    preferences.pet_actions["sleep"].setChecked(False)
    preferences.apply_button.click()
    app.processEvents()
    preview = preferences.pet_thumbnail.pixmap().toImage()
    icon = preferences.pet_skin.itemIcon(preferences.pet_skin.currentIndex()).pixmap(
        preferences.pet_skin.iconSize()).toImage()
    if (not preferences.pet_throw.isChecked() or preview.isNull() or icon.isNull()
            or crop_pet_thumbnail(preview).height() < 0.95 * preview.height()
            or crop_pet_thumbnail(icon).height() < 0.9 * icon.height()):
        raise RuntimeError("The companion preview retained transparent padding or throw was disabled by default")
    if (not pet.isVisible() or pet.clip != "relax" or not pet.frame.hasAlphaChannel()
            or pet.frame.pixelColor(0, 0).alpha() != 0
            or not pet.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            or pet.y() + pet.contact_height() > pet.screen().availableGeometry().bottom() + 1):
        raise RuntimeError("Desktop companion could not start a transparent idle animation over the work area")
    base_size = pet.size()
    center = pet.rect().center()
    request = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, center, pet.mapToGlobal(center))
    QApplication.sendEvent(pet, request)
    menu = QApplication.activePopupWidget()
    if menu is None or next(action for action in menu.actions() if action.text() == "特殊动作").isEnabled():
        raise RuntimeError("Missing optional animations were not disabled in the companion's menu")
    sizes = next(action.menu() for action in menu.actions() if action.text() == "桌宠大小")
    next(action for action in sizes.actions() if action.text() == "150%").trigger()
    menu.close()
    if pet.width() <= base_size.width() or preferences.pet_size.value() != 150:
        raise RuntimeError("Right-click resizing did not update the desktop companion and Settings")
    preferences.pet_size.setValue(100)
    preferences.apply_button.click()
    played = []
    play = pet.sound
    pet.sound = lambda: played.append(pet.skin.sound.name)
    from unittest.mock import patch
    try:
        with patch.object(window.store.todos, "rows", return_value=[
                dict(title="气泡待办验证", completed_at=None, due_at=None)]), patch(
                "campuswidgets.window.choice", side_effect=lambda items: items[0]):
            QTest.mouseClick(pet, Qt.MouseButton.LeftButton, pos=center)
    finally:
        pet.sound = play
    if pet.clip != "interact" or played != ["interact.wav"] or pet.size() != base_size:
        raise RuntimeError("Clicking the companion did not start its own interaction and sound on a fixed canvas")
    if (not pet.bubble.isVisible() or "老板" not in pet.bubble.label.text()
            or "待办 · 气泡待办验证" not in pet.bubble.label.text()):
        raise RuntimeError("The default outfit did not show its greeting and a pending agenda item")
    stamp = pet.next_frame
    for _ in range(90):
        pet.advance_animation(stamp)
        stamp += 0.07
    if pet.clip != "relax":
        raise RuntimeError("Companion interaction did not return to the idle loop")

    def verify_seat():
        pet.request("sit")
        seat = pet.contact_height()
        screen = pet.target_screen()
        _, _, floor = walking_area(screen.geometry(), screen.availableGeometry(), pet.height(),
                                    pet.obstacle(), pet.width(), contact_height=seat)
        if pet.clip != "sit" or seat >= pet.height() or pet.y() + seat != floor:
            raise RuntimeError("Desktop companion did not align its seat to the selected edge")

    verify_seat()
    QTest.keyClick(pet, Qt.Key.Key_Up)
    if pet.clip != "relax":
        raise RuntimeError("The Up key did not make the companion stand")
    QTest.keyClick(pet, Qt.Key.Key_Down)
    if pet.clip != "sit":
        raise RuntimeError("The Down key did not make the companion sit")
    verify_seat()
    reader = pet.reader
    preferences.pet_size.setValue(167)
    preferences.apply_button.click()
    verify_seat()
    if (pet.reader is not reader or pet.width() <= base_size.width()
            or window.settings.value("pet/size_percent", type=int) != 167):
        raise RuntimeError("Resizing a seated companion restarted playback or did not save the custom size")
    preferences.pet_skin.setCurrentIndex(preferences.pet_skin.findData(exusiai + "the_legend_seeker"))
    preferences.pet_size.setValue(100)
    preferences.apply_button.click()
    verify_seat()
    pet.request("special")
    if pet.clip != "special" or pet.skin.outfit != "寻翼之歌":
        raise RuntimeError("The registered alternate outfit could not play its own special action")
    verify_companion_movement(app, window, preferences)
    verify_companion_bubbles(app, window, preferences)
    preferences.pet_bubbles.setChecked(True)
    preferences.apply_button.click()
    verify_companion_sleep(pet)
    verify_angelina_companions(window, preferences)
    verify_amiya_companions(app, window, preferences)
    verify_pet_resource_store(app, window, preferences)
    preferences.pet_enabled.setChecked(False)
    preferences.apply_button.click()
    if pet.isVisible() or pet.timer.isActive() or window.settings.value("pet/enabled", type=bool):
        raise RuntimeError("Desktop companion could not be disabled from Settings")
    preferences.tabs.setCurrentIndex(0)


def verify_pet_gallery_and_changelog(window, preferences):
    from PySide6.QtWidgets import QGroupBox, QPushButton, QTextBrowser
    from campuswidgets.pet_dialog import PetDialog

    pet = window.desktop_pet
    original_options = pet.options
    original_theme = window.theme_color, window.tone
    original_exec = window.exec_dialog
    summer = "arknights/angelina/angelina/summer_flower_fa017"
    base = "arknights/exusiai/exusiai_the_new_covenant/base"

    def inspect(dialog):
        if isinstance(dialog, PetDialog):
            forms = {group.title() for group in dialog.findChildren(QGroupBox)}
            if (dialog.tabs.count() != 1 or dialog.tabs.tabText(0) != "明日方舟"
                    or len(forms) != 4 or "阿米娅" not in forms or set(dialog.cards) != set(pet.skins)):
                raise RuntimeError("Pet gallery did not group the registered outfits by IP and form")
            key, label = target
            button = next(item for item in dialog.cards[key].findChildren(QPushButton) if item.text() == label)
            button.click()
        else:
            viewer = dialog.findChild(QTextBrowser)
            if viewer is None or not all(value in viewer.toPlainText() for value in (__version__, "0.20.6", "0.0.0")):
                raise RuntimeError("The in-app changelog did not render the bundled history")

    window.exec_dialog = inspect
    try:
        preferences.show_changelog()
        preferences.pet_size.setValue(original_options.size_percent + 1)
        target = summer, "应用桌宠"
        preferences.show_pets()
        if pet.options.size_percent != original_options.size_percent:
            raise RuntimeError("Selecting a pet applied unrelated settings")
        if (not pet.options.enabled or pet.options.skin_id != summer or (window.theme_color, window.tone) != original_theme
                or preferences.pet_skin.currentData() != summer
                or preferences.pet_size.value() != original_options.size_percent + 1):
            raise RuntimeError("Selecting only a pet did not preserve the active theme")
        target = base, "同时应用对应主题"
        preferences.show_pets()
        if pet.options.skin_id != base or (window.theme_color, window.tone) != PRESETS["exusiai"][1:]:
            raise RuntimeError("Applying a pet with its theme did not select the matching preset")

        preferences.pet_enabled.setChecked(False)
        preferences.show_pets()
        if not preferences.pet_enabled.isChecked() or not pet.options.enabled:
            raise RuntimeError("Reapplying the same pet did not override a pending disable")
        for key in (base, summer):
            preferences.pet_skin.setCurrentIndex(preferences.pet_skin.findData(key))
            preferences.add_companion()
        if [p.options.skin_id for p in window.extra_pets] != [base, summer]:
            raise RuntimeError("Companion lineup mismatch")
        window.extra_pets[1].promote.emit()
        if pet.options.skin_id != summer:
            raise RuntimeError("Could not promote secondary companion")
        window.extra_pets[1].promote.emit()
        window.extra_pets[0].remove_requested.emit()
        pet.remove_requested.emit()
        if window.extra_pets or pet.options.skin_id != summer or not pet.options.enabled:
            raise RuntimeError("Companion promotion failed")
        pet.remove_requested.emit()
        if pet.options.enabled:
            raise RuntimeError("Last companion remained enabled")
    finally:
        window.exec_dialog = original_exec
        pet.configure(original_options)
        preferences.pet_size.setValue(original_options.size_percent)
        preferences.pet_skin.setCurrentIndex(preferences.pet_skin.findData(original_options.skin_id))
        window.set_appearance(*original_theme)


def verify_amiya_companions(app, window, preferences):
    pet = window.desktop_pet
    prefix = "arknights/amiya/amiya/"
    caster = pet.skins[prefix + "base"]
    voices = []
    play = pet.sound
    pet.sound = lambda: voices.append(pet.skin.sound.parent.name)
    try:
        for outfit, voice_dir, visual_dir in (
                ("base", "base", "base"), ("base_guard", "base_guard", "base"),
                ("medic__solo_around_the_world", "base_medic", "medic__solo_around_the_world")):
            preferences.pet_skin.setCurrentIndex(preferences.pet_skin.findData(prefix + outfit))
            preferences.apply_button.click()
            app.processEvents()
            if (pet.skin.id != prefix + outfit or pet.skin.thumbnail.parent.name != visual_dir
                    or pet.frame.isNull()):
                raise RuntimeError("Amiya's outfit did not load its resolved thumbnail and animation")
            if outfit == "base_guard" and pet.skin.clips != caster.clips:
                raise RuntimeError("Guard Amiya did not inherit caster animation")
            pet.request("interact")
            if pet.clip != "interact" or "博士" not in pet.bubble.label.text():
                raise RuntimeError("Amiya's personal greeting or interaction animation failed")
            pet.request("relax")
            pet.request("sit")
            if pet.clip != "sit" or pet.contact_height() != round(pet.height() * pet.skin.seat_y / pet.skin.size[1]):
                raise RuntimeError("Amiya's sitting contact was not preserved")
            pet.request("relax")
            if outfit == "medic__solo_around_the_world":
                pet.request("special")
                if pet.clip != "special" or pet.frame.isNull():
                    raise RuntimeError("Amiya's Solo Around the World special animation failed")
        if voices != ["base", "base_guard", "base_medic"]:
            raise RuntimeError("Amiya's outfit did not use the expected voice directories")
    finally:
        pet.sound = play


def verify_pet_resource_store(app, window, preferences):
    import json
    from tempfile import TemporaryDirectory

    from campuswidgets.pet_resources_dialog import PetResourcesDialog
    from campuswidgets.theme_engine import ENGINE

    store, desktop = window.pet_store, window.desktop_pet
    key = "arknights/amiya/amiya/base_guard"
    original = desktop.options.skin_id
    if store is None or store.scan():
        raise RuntimeError("Smoke test found no local companion resource library")
    skins, problems, disabled = desktop.refresh_skins()
    if len(skins) != 7 or problems or disabled:
        raise RuntimeError("Refreshing the local library changed the packaged companion index")
    record = store.migrate_builtin(desktop.skins[key], ENGINE)
    if record is None or record.id != key or store.status(record) != "仅语音与文案" or store.integrity(key):
        raise RuntimeError("A built-in companion was not migrated into the local library")
    desktop.refresh_skins()
    preferences.pet_skin.setCurrentIndex(preferences.pet_skin.findData(key))
    preferences.apply_button.click()
    app.processEvents()
    caster = desktop.skins["arknights/amiya/amiya/base"]
    if (desktop.skin.id != key or desktop.skin.sound != record.folder / "interact.wav"
            or desktop.skin.clips != caster.clips or preferences.pet_skin.count() != 7):
        raise RuntimeError("A migrated companion did not combine its local voice with packaged animation")
    original_width = desktop.width()
    store.set_tuning(key, {"walk_speed": 90, "facing": -1, "resource_scale": 1.5, "bubble_gap": -12,
                           "actions": {"relax": {"scale": 1.25, "dy": -10}, "sit": {"dx": 17}}})
    desktop.refresh_skins()
    if (desktop.skin.walk_speed != 90 or desktop.skin.facing != -1 or desktop.skin.resource_scale != 1.5
            or desktop.width() <= original_width or desktop.skin.bubble_gap != -12
            or (record.folder / "tuning.json").exists() or not (store.folder / "tuning.json").is_file()):
        raise RuntimeError("Companion tuning was not stored apart from its resources")
    with TemporaryDirectory() as folder:
        target = store.export_skin(store.record(key), Path(folder))
        exported = json.loads((target / "skin.json").read_text(encoding="utf-8"))
        if (sorted(exported["export"]["originals"]) != ["dialogue.json", "interact.wav"]
                or exported["export"]["render_cache"] or not exported["export"]["render_cache_regenerable"]):
            raise RuntimeError("Exporting a companion mislabelled its generated animation cache")
        items = store.inspect_import(target.parent.parent, game="arknights", character="amiya")
        if [(item.skin, item.status) for item in items] != [("base_guard", "duplicate")]:
            raise RuntimeError("Re-importing an exported companion was not recognised as a duplicate")
    dialog = PetResourcesDialog(desktop, preferences)
    try:
        dialog.refresh()
        if (dialog.table.rowCount() != len(store.scan()) or dialog.skin_choice.count() != 7
                or str(store.folder) not in dialog.header.text()):
            raise RuntimeError("The companion resource library did not show its own records")
        dialog.action_choice.setCurrentIndex(dialog.action_choice.findData("relax"))
        dialog.scale_value.setValue(1.6)
        if not dialog.scale_custom.isChecked():
            raise RuntimeError("Editing the current action did not enable its own scale")
        preview = dialog.current_skin()
        tuned = dialog.resolve(key, dialog.candidate_tuning(preview))
        before, after = preview.frames["relax"], tuned.frames["relax"]
        if (dialog.preview.pixmap().isNull() or dialog.preview.pixmap().width() < 1
                or abs(after[2] * 1.25 - before[2] * 1.6) > 4):
            raise RuntimeError("The companion tuning preview did not follow the editing form")
        dialog.action_choice.setCurrentIndex(dialog.action_choice.findData("sit"))
        if (dialog.scale_custom.isChecked() or dialog.dy_custom.isChecked()
                or dialog.dy_value.value() != 0 or dialog.dx_value.value() != 17):
            raise RuntimeError("Tuning values leaked between companion actions")
        dialog.scale_value.setValue(2.35)
        dialog.dx_value.setValue(500)
        draft = dialog.candidate_tuning(preview)["actions"]
        if draft["sit"]["dx"] != 500 or draft["sit"]["scale"] != 2.35 or draft["relax"]["scale"] != 1.25:
            raise RuntimeError("Action zoom or extended offsets changed another action")
        dialog.load_tuning_form()
        if dialog.dx_value.value() != 17 or dialog.resource_size.value() != 150 or dialog.bubble_gap.value() != -12:
            raise RuntimeError("Could not reload applied companion tuning")
        dialog.action_choice.setCurrentIndex(dialog.action_choice.findData("relax"))
        if dialog.dx_custom.isChecked() or dialog.scale_value.value() != 1.25:
            raise RuntimeError("Could not restore the previous action's applied tuning")
        dialog.preview_zoom.setCurrentIndex(dialog.preview_zoom.findData(-1))
        original_width = dialog.preview.pixmap().width()
        dialog.resource_size.setValue(100)
        if dialog.preview.pixmap().width() >= original_width:
            raise RuntimeError("Live desktop scaling did not update")
        dialog.resource_size.setValue(150)
        dialog.preview_zoom.setCurrentIndex(dialog.preview_zoom.findData(1))
        if dialog.preview.pixmap().size().toTuple() != dialog.current_skin().size:
            raise RuntimeError("Companion 1:1 preview did not use the canvas's native pixel dimensions")
        dialog.step_preview(1)
        if dialog.preview_frame.maximum() < 3 or dialog.preview_index != 2:
            raise RuntimeError("The animation preview did not report or advance its frame position")
        dialog.preview_slider.setValue(7)
        dialog.seek_preview(7)
        if dialog.preview_index != 7 or dialog.preview_frame.value() != 7:
            raise RuntimeError("The preview slider did not select the requested frame")
        dialog.preview_frame.setValue(3)
        dialog.seek_preview(3)
        if dialog.preview_index != 3 or dialog.preview_slider.value() != 3:
            raise RuntimeError("The frame input did not seek backwards")
        before_bubble = dialog.preview.pixmap().toImage()
        dialog.preview_bubble.setChecked(True)
        if dialog.preview.pixmap().toImage() == before_bubble:
            raise RuntimeError("The speech bubble was missing from the animation preview")
    finally:
        dialog.deleteLater()
    store.delete_skin(key)
    skins, problems, disabled = desktop.refresh_skins()
    if len(skins) != 7 or problems or disabled or store.scan() or store.tuning(key):
        raise RuntimeError("Deleting a local companion also removed the packaged skins")
    if ENGINE.themes["amiya"].folder not in desktop.skin.sound.parents:
        raise RuntimeError("Deleting a local companion did not fall back to its packaged voice")
    preferences.pet_skin.setCurrentIndex(preferences.pet_skin.findData(original))
    preferences.apply_button.click()
    if desktop.options.skin_id != original or not desktop.isVisible():
        raise RuntimeError("The companion resource smoke test did not restore the selected skin")


def verify_angelina_companions(window, preferences):
    pet = window.desktop_pet
    old_tick, old_wake, old_notify = window.widgets.tick, window.widgets.wake_greeting, window.notify
    window.widgets.tick = lambda _: "睡前提醒"
    window.widgets.wake_greeting = lambda _: "起床问候"
    window.notify = lambda *_args, **_kw: None
    try:
        for form, outfit, copy in (
            ("angelina", "summer_flower_fa017", "便签"),
            ("angelina_the_mellow_wish", "base", "旅行小记"),
        ):
            key = f"arknights/angelina/{form}/{outfit}"
            preferences.pet_skin.setCurrentIndex(preferences.pet_skin.findData(key))
            preferences.pet_bubbles.setChecked(True)
            preferences.apply_button.click()
            if (pet.skin.id != key or pet.clip != "relax" or not pet.frame.hasAlphaChannel()
                    or pet.skin.sound.parent.name != "base" or pet.skin.sound.parent.parent.name != form):
                raise RuntimeError("An Angelina outfit did not load its own animation and same-form voice")
            pet.speak("interact")
            if copy not in pet.bubble.label.text():
                raise RuntimeError("An Angelina outfit did not load its own form dialogue")
            window.tick()
            options = window.widgets.options
            expected = [
                pet.skin.line("bedtime", time=options.bedtime[:5]),
                pet.skin.line("wake", time=options.wake_time[:5]),
            ]
            if list(pet.bubble_queue)[:2] != expected:
                raise RuntimeError("The routine greetings did not reach the selected form's speech bubble")
            pet.clear_bubble()
    finally:
        window.widgets.tick, window.widgets.wake_greeting, window.notify = old_tick, old_wake, old_notify


def verify_companion_sleep(pet):
    from dataclasses import replace
    from types import SimpleNamespace

    routine = pet.routine
    options = pet.options
    now = datetime.now()
    pet.routine = lambda: SimpleNamespace(
        bedtime=(now - timedelta(minutes=1)).time().isoformat(),
        wake_time=(now + timedelta(minutes=1)).time().isoformat(),
    )
    try:
        pet.request("relax")
        pet.configure(replace(options, auto_sleep=True, sleep_idle=0), persist=False)
        pet.tick()
        if pet.clip != "sleep" or pet.frame.isNull():
            raise RuntimeError("The desktop companion did not start its cached sleep action during sleep hours")
        pet.request("interact")
        if pet.bubble.label.text() != pet.skin.greeting(datetime.now(), True):
            raise RuntimeError("Clicking during sleep hours did not show the dedicated bedtime dialogue")
    finally:
        pet.routine = routine
        pet.configure(options, persist=False)
        pet.request("relax")


def verify_companion_bubbles(app, window, preferences):
    pet = window.desktop_pet
    pet.request("interact")
    if not pet.bubble.isVisible() or "小蓝" not in pet.bubble.label.text():
        raise RuntimeError("The alternate outfit did not show its own greeting")
    if not pet.bubble.windowFlags() & Qt.WindowType.WindowTransparentForInput:
        raise RuntimeError("The companion speech bubble intercepts input")
    pet.speak("event_urgent", name="浮窗验证", time="00:00", place=" · 教室")
    pet.bubble_deadline = 1
    pet.tick()
    if "浮窗验证" not in pet.bubble.label.text() or "教室" not in pet.bubble.label.text():
        raise RuntimeError("The queued urgent event did not replace the greeting")
    order = window.window_order
    if order is not None:
        flags = Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.FramelessWindowHint
        blocker = QWidget(None, flags)
        blocker.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        blocker.setGeometry(pet.frameGeometry().united(pet.bubble.frameGeometry()))
        blocker.show()
        try:
            app.processEvents()
            blocker_handle = int(blocker.winId())
            pet_handles = [int(widget.winId()) for widget in (pet, pet.bubble)]
            order.raise_without_focus(blocker_handle)
            if not all(blocker_handle in order.windows_above(handle) for handle in pet_handles):
                raise RuntimeError("The topmost test window could not cover the desktop companion")
            active = app.activeWindow()
            window.ensure_desktop_pet_topmost()
            if (any(blocker_handle in order.windows_above(handle) for handle in pet_handles)
                    or app.activeWindow() != active):
                raise RuntimeError("The desktop companion did not recover its native order without focus")
        finally:
            blocker.close()
    pet.bubble_deadline = 1
    pet.tick()
    if pet.bubble.isVisible():
        raise RuntimeError("The companion speech bubble did not expire")
    preferences.pet_bubbles.setChecked(False)
    preferences.apply_button.click()
    pet.request("interact")
    if pet.bubble.isVisible() or pet.options.bubbles:
        raise RuntimeError("Disabling companion speech did not suppress the greeting")


def verify_companion_movement(app, window, preferences):
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest

    pet = window.desktop_pet
    screen = pet.current_screen()
    work, geometry = screen.availableGeometry(), screen.geometry()
    pet.request("relax")
    contact = pet.contact_height()
    platform_top = max(work.top() + contact + 40, work.center().y())
    center = QPoint(work.left() + work.width() // 3, platform_top - contact // 2 - 25)
    ratio = screen.devicePixelRatio()

    def native(x, y):
        return (round(geometry.x() + (x - geometry.x()) * ratio),
                round(geometry.y() + (y - geometry.y()) * ratio))

    real_platforms, real_frame = pet.platform_rectangles, pet.platform_frame
    if window.window_order:
        probe = QWidget()
        probe.resize(240, 140)
        probe.move(center.x(), platform_top)
        probe.show()
        app.processEvents()
        x, y = native(*probe.frameGeometry().getRect()[:2])
        if not any(abs(left - x) <= 20 and abs(top - y) <= 20
                   for left, top, *_ in real_platforms()):
            raise RuntimeError("Windows window enumeration did not expose a visible application frame")
        probe.hide()
        probe.deleteLater()
    first = native(center.x() - 130, platform_top)
    last = native(center.x() + 170, platform_top + 150)
    pet.platform_rectangles = lambda: [(*first, *last, 42)]
    pet.platform_deadline = 0

    def drag_and_release(*, momentum):
        button = Qt.MouseButton.LeftButton
        local = QPointF(pet.rect().center())
        origin = QPointF(pet.mapToGlobal(local.toPoint()))
        QApplication.sendEvent(pet, QMouseEvent(QEvent.Type.MouseButtonPress, local, origin, button, button,
                                               Qt.KeyboardModifier.NoModifier))
        QApplication.sendEvent(pet, QMouseEvent(QEvent.Type.MouseMove, local, QPointF(center),
                                               Qt.MouseButton.NoButton, button, Qt.KeyboardModifier.NoModifier))
        pet.drag_motion.reset()
        if momentum:
            stamp = monotonic()
            pet.drag_motion.record(stamp - 0.05, center.x() - 12, center.y() + 12)
            pet.drag_motion.record(stamp, center.x(), center.y())
        QApplication.sendEvent(pet, QMouseEvent(QEvent.Type.MouseButtonRelease, local, QPointF(center), button,
                                               Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))

    try:
        drag_and_release(momentum=False)
        if pet.dragging or pet.level >= platform_top or pet.clip == "interact":
            raise RuntimeError("Dragging the companion did not release it above the ledge")
        y = pet.level
        pet.move_pet(0, elapsed=0.05)
        if not y < pet.level < platform_top:
            raise RuntimeError("The companion did not accelerate from its release point")
        for _ in range(12):
            pet.move_pet(0, elapsed=0.05)
        if abs(pet.level - platform_top) > 1 or pet.fall_speed:
            raise RuntimeError("The companion fell through the first available ledge")
        pet.request("sit")
        if abs(pet.y() + pet.contact_height() - platform_top) > 1:
            raise RuntimeError("The sitting anchor did not stay on the window ledge")
        start = pet.position
        QTest.keyPress(pet, Qt.Key.Key_Right)
        pet.last_tick -= 0.08
        pet.tick()
        QTest.keyRelease(pet, Qt.Key.Key_Right)
        if pet.position <= start or pet.direction != 1 or pet.keys:
            raise RuntimeError("Holding and releasing a direction key did not move the selected companion")
        previous_x = pet.position
        shifted_first = native(center.x() - 106, platform_top - 25)
        shifted_last = native(center.x() + 194, platform_top + 125)
        pet.platform_frame = lambda handle: (*shifted_first, *shifted_last, handle)
        pet.platform_deadline = monotonic() + 60
        pet.move_pet(0, elapsed=0.016)
        if abs(pet.level - (platform_top - 25)) > 1 or abs(pet.position - previous_x - 24) > 1:
            raise RuntimeError("The seated pet did not follow the window upwards and sideways")
        pet.platform_rectangles = lambda: [(*first, *last, 42)]
        pet.platform_deadline = 0
        pet.move_pet(0, elapsed=0.05)
        preferences.pet_follow_window.setChecked(False)
        preferences.apply_button.click()
        if pet.options.follow_window or pet.support is not None:
            raise RuntimeError("Settings could not disable window following")
        pet.platform_rectangles = lambda: [(*shifted_first, *shifted_last, 42)]
        pet.platform_deadline = 0
        pet.move_pet(0, elapsed=0.05)
        if not platform_top < pet.level < work.bottom() + 1:
            raise RuntimeError("The companion did not fall after the window moved with following disabled")
        preferences.pet_follow_window.setChecked(True)
        preferences.apply_button.click()
        pet.platform_frame = lambda _: None
        pet.request("relax")
        pet.platform_rectangles = lambda: [(*first, *last)]
        drag_and_release(momentum=True)
        x, y = pet.position, pet.level
        pet.move_pet(0, elapsed=0.04)
        if pet.throw_velocity is None or pet.position <= x or pet.level >= y:
            raise RuntimeError("The desktop companion did not inherit the upward and horizontal drag momentum")
        for _ in range(20):
            pet.move_pet(0, elapsed=0.05)
        if pet.throw_velocity is not None or abs(pet.level - platform_top) > 1:
            raise RuntimeError("The thrown companion did not settle on the ledge")
        preferences.pet_unlimited.setChecked(True)
        preferences.apply_button.click()
        if not pet.options.unlimited_throw:
            raise RuntimeError("Unlimited throws did not apply")
        pet.throw_velocity = (0, -3000)
        for _ in range(20):
            pet.move_pet(0, elapsed=0.05)
        if not pet.above_screen or pet.isVisible():
            raise RuntimeError("The companion stopped at the top edge")
        for _ in range(200):
            pet.move_pet(0, elapsed=0.05)
            if pet.throw_velocity is None:
                break
        if pet.above_screen or not pet.isVisible() or abs(pet.level - platform_top) > 1:
            raise RuntimeError("The companion did not reappear on its platform")
        preferences.pet_unlimited.setChecked(False)
        preferences.pet_throw.setChecked(False)
        preferences.pet_motion.setCurrentIndex(1)
        preferences.apply_button.click()
        drag_and_release(momentum=True)
        x, y = pet.position, pet.level
        pet.move_pet(0, elapsed=0.05)
        if (window.settings.value("pet/throw_on_release", True, type=bool) or pet.throw_velocity is not None
                or not window.settings.value("pet/shimeji_motion", type=bool)
                or pet.position != x or abs(pet.level - y - 2) > 0.001):
            raise RuntimeError("Shimeji mode did not produce a straight fixed-step drop with throwing disabled")
        preferences.pet_motion.setCurrentIndex(0)
        preferences.pet_throw.setChecked(True)
        preferences.pet_run.setChecked(True)
        preferences.pet_actions_mode.setCurrentIndex(1)
        preferences.apply_button.click()
        pet.request("run")
        if not pet.options.shimeji_actions or pet.clip != "run" or pet.reader is None:
            raise RuntimeError("The Shimeji action mode or manual run could not be enabled")
        run_delay = pet.frame_delay(pet.reader)
        pet.request("move")
        if abs(pet.frame_delay(pet.reader) - 2 * run_delay) > .0001:
            raise RuntimeError("Running did not use twice the walking animation rate")
        preferences.pet_run.setChecked(False)
        preferences.pet_actions_mode.setCurrentIndex(0)
        preferences.apply_button.click()
        pet.request("relax")
        pet.request("run")
        if pet.clip != "relax":
            raise RuntimeError("The disabled run action could still start")
        from unittest.mock import patch
        fake_overlay = QRect(center.x() - 110, platform_top + 25, 220, 110)
        for _mode in (False, True):
            preferences.pet_motion.setCurrentIndex(int(_mode))
            preferences.apply_button.click()
            pet.platform_rectangles = lambda: ()
            pet.platform_deadline = 0
            pet.throw_velocity = None
            pet.position = center.x() - pet.width() / 2
            pet.level = fake_overlay.top() - pet.height() + pet.contact_height() - 30
            pet.fall_speed = 0
            with patch.object(pet, "obstacle", return_value=fake_overlay):
                for _ in range(12):
                    pet.move_pet(0, elapsed=.05)
                    if not pet.isVisible():
                        raise RuntimeError("Companion disappeared while falling towards the countdown")
                expected = fake_overlay.top() - pet.height() + pet.contact_height()
                if abs(pet.level - expected) > 1 or abs(pet.position + pet.width() / 2 - center.x()) > 1:
                    raise RuntimeError("Companion did not land above the countdown without shifting sideways")
        preferences.pet_motion.setCurrentIndex(0)
        preferences.pet_display_mode.setCurrentIndex(1)
        preferences.apply_button.click()
        drag_and_release(momentum=True)
        position = pet.pos()
        next_frame = pet.next_frame
        pet.request("interact")
        QTest.keyClick(pet, Qt.Key.Key_Down)
        pet.move_pet(120, elapsed=.1)
        pet.tick()
        if not pet.options.floating or pet.pos() != position or pet.clip != "relax" or pet.next_frame != next_frame:
            raise RuntimeError("Floating pet moved or animated after a drag and action requests")
        preferences.pet_display_mode.setCurrentIndex(2)
        preferences.apply_button.click()
        position = pet.pos()
        first_frame = pet.frame.cacheKey()
        from unittest.mock import patch
        with patch("campuswidgets.pet_window.monotonic", return_value=pet.next_frame + .001):
            pet.tick()
        if pet.pos() != position or pet.frame.cacheKey() == first_frame:
            raise RuntimeError("Animated floating pet did not play its idle clip in place")
        pet.request("interact", loop=True)
        for _ in range(240):
            pet.advance_animation(pet.next_frame + .001)
        if pet.clip != "interact" or pet.pos() != position:
            raise RuntimeError("Floating interaction did not loop in place")
        pet.request("interact")
        for _ in range(240):
            if pet.clip == "relax":
                break
            pet.advance_animation(pet.next_frame + .001)
        if pet.clip != "relax" or pet.pos() != position:
            raise RuntimeError("Stopping the floating interaction did not restore idle")
        preferences.pet_display_mode.setCurrentIndex(0)
        preferences.apply_button.click()
    finally:
        pet.platform_rectangles, pet.platform_frame = real_platforms, real_frame
        pet.platform_deadline = 0


def verify_reminder_clicks(app, window):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialog

    overlay = window.countdown_overlay
    saved_mode = overlay.topmost_mode
    prior_silence = window.fullscreen_silent
    window.fullscreen_silent = True
    try:
        from unittest.mock import patch
        with patch.object(window.tray, "isVisible", return_value=False):
            window.notify("高", "priority", high=True)
            if not window.reminder_popup or not window.reminder_popup.isVisible():
                raise RuntimeError("High priority alert lost during fullscreen silence")
            window.notify("普通", "ordinary")
            if window.reminder_popup.text() != "priority":
                raise RuntimeError("Normal event bypassed fullscreen silence")
            window.reminder_popup.hide()
    finally:
        window.fullscreen_silent = prior_silence
    for mode in ("normal", "full"):
        window.set_overlay_topmost_mode(mode)
        window.show_reminder_popup("起床问候", "07:40 · 早上好。")
        popup = window.reminder_popup
        popup.move(overlay.frameGeometry().topLeft())
        window.place_reminder_popup()
        app.processEvents()
        if not popup.isVisible() or popup.windowModality() != Qt.WindowModality.NonModal:
            raise RuntimeError("Reminder popup blocked other application windows")
        if popup.frameGeometry().intersects(overlay.frameGeometry()):
            raise RuntimeError("Reminder popup still overlaps the countdown")
        button = overlay.minimize_button
        center = button.rect().center()
        if window.window_order:
            window.ensure_overlay_topmost(force=True)
            hit = QApplication.widgetAt(button.mapToGlobal(center))
            if hit is not None and hit.window() is popup:
                raise RuntimeError("Native hit test found the reminder over the countdown")
        QTest.mouseClick(overlay.windowHandle(), Qt.MouseButton.LeftButton, pos=button.mapTo(overlay, center))
        if not overlay.minimized or not popup.isVisible():
            raise RuntimeError("Countdown did not respond while the reminder was visible")
        overlay.reveal()
        popup.close()
    window.set_overlay_topmost_mode(saved_mode)

    dialog = QDialog(window)

    def interact_with_overlay():
        button = overlay.minimize_button
        QTest.mouseClick(overlay.windowHandle(), Qt.MouseButton.LeftButton,
                         pos=button.mapTo(overlay, button.rect().center()))
        dialog.accept()

    QTimer.singleShot(0, interact_with_overlay)
    window.exec_dialog(dialog)
    if not overlay.minimized:
        raise RuntimeError("A confirmation scoped to the main window blocked the countdown")
    overlay.reveal()


def verify_adaptive_planner(app, window, store):
    from unittest.mock import patch

    from types import SimpleNamespace
    from PySide6.QtWidgets import QMessageBox
    from campuswidgets.adaptive_dialog import PlanDialog

    with (patch.object(window, "pet_plan_reminders", return_value=True),
          patch.object(window.desktop_pet, "skin", SimpleNamespace(id="arknights/exusiai/form/skin")),
          patch.object(window.desktop_pet, "speak_line") as bubble,
          patch.object(window.adaptive_reminder_action, "isChecked", return_value=False),
          patch.object(window, "notify") as system_notice):
        window.adaptive_notice("start", name="作业")
        if system_notice.called or bubble.call_args.args != ("老板，「作业」发车！这一单送到了再看下一张。",):
            raise RuntimeError("Planner pet reminder could not use the pet theme independently")

    day = datetime.now().date() + timedelta(days=2)
    task = store.todos.add("自适应日程验证")
    store.todos.set_planning(task, priority=2, estimate_minutes=30, deadline_at=None,
                             splittable=True, allow_replan=True)
    dialog = PlanDialog(window, day)
    try:
        dialog.budget.setValue(30)
        dialog.meals.setChecked(False)
        with patch.object(store, "events", return_value=[]):
            dialog.generate()
        if not dialog.previews or store.adaptive.rows(day):
            raise RuntimeError("Adaptive preview did not remain unsaved")
        accepted = False
        for index in range(dialog.table.rowCount()):
            key = dialog.table.item(index, 2).data(Qt.ItemDataRole.UserRole)
            if type(key) is int:
                block, _ = dialog.previews[key]
                keep = block.task_id == task and not accepted
                dialog.table.item(index, 0).setCheckState(Qt.CheckState.Checked if keep else Qt.CheckState.Unchecked)
                accepted |= keep
        if not accepted:
            raise RuntimeError("The new todo was not used for the adaptive preview")
        with patch.object(window, "exec_dialog", return_value=QMessageBox.StandardButton.Yes):
            dialog.commit_preview()
        [row] = store.adaptive.rows(day)
        entries, _ = window.timeline_schedule(datetime.combine(day, QTime(0, 0).toPython()),
                                              datetime.combine(day + timedelta(days=1), QTime(0, 0).toPython()))
        if not any(entry.id == row["id"] and entry.kind == "plan_auto" for entry in entries):
            raise RuntimeError("Confirmed adaptive plan was missing from the shared timeline")
        dialog.undo()
        if store.adaptive.rows(day):
            raise RuntimeError("Adaptive undo did not remove the confirmed preview")
        from campuswidgets.adaptive_plan import ASSIGNMENT_PREFIX, PlanBlock
        beginning = datetime.combine(day, QTime(10, 0).toPython())
        store.adaptive.accept(day, [PlanBlock("专注验证", "study", beginning, beginning + timedelta(minutes=15), task)],
                              datetime.now(), lambda: [])
        [linked] = store.adaptive.rows(day)
        pomodoro = window.widgets.pomodoro
        pomodoro.reset()
        if not window.start_adaptive_focus(linked["id"]):
            raise RuntimeError("Adaptive block could not start the existing Pomodoro")
        pomodoro.toggle()
        if store.pomodoro_plan_block() != linked["id"]:
            raise RuntimeError("Paused Pomodoro did not retain the adaptive plan link")
        pomodoro.reset()
        # Use a dated homework reference from the existing Events model in both directions.
        today = datetime.now().date()
        from campuswidgets.planning_context import assignment_tasks
        due = datetime.combine(today + timedelta(days=1), QTime(10, 0).toPython())
        event_id = "e16c3498-3f7b-4d12-a9c5-9b38430c5280"
        store.save("events", dict(id=event_id, name="作业专注验证", kind="assignment", due=due.isoformat(), leads=[]))
        [homework] = assignment_tasks(store.events(event_id=event_id), {}, {})
        from campuswidgets.study_plan_dialog import StudyLinkDialog
        # A remaining planned block can still be used to log focus even when its planned time has elapsed.
        morning = datetime.combine(today, QTime(10, 0).toPython())
        store.adaptive.accept(today, [PlanBlock(homework.title, "study", morning, morning + timedelta(minutes=15),
                                               homework.id)], morning - timedelta(minutes=1), lambda: [])
        [homework_block] = store.adaptive.pending_assignment_blocks(today)
        if not window.start_adaptive_focus(homework_block["id"]) or pomodoro.study_task_title != homework.title:
            raise RuntimeError("A saved assignment could not start a linked focus session")
        pomodoro.reset()

        def choose_assignment(link):
            if isinstance(link, StudyLinkDialog):
                link.tasks.setCurrentIndex(link.tasks.findData(ASSIGNMENT_PREFIX + homework_block["id"]))
                if not link.auto_complete.isEnabled() and link.tasks.currentIndex() > 0:
                    link.accept()
                    return True
            return False

        with patch.object(window, "exec_dialog", side_effect=choose_assignment):
            window.edit_pomodoro_study_link()
        if pomodoro.plan_block_id != homework_block["id"] or pomodoro.state() != "start":
            raise RuntimeError("A manual focus session could not link to today's assignment")
        pomodoro.toggle()
        pomodoro.toggle()
        if store.pomodoro_plan_block() != homework_block["id"]:
            raise RuntimeError("The paused focus lost its assignment link")
        pomodoro.reset()
        store.complete_countdown(event_id, due.isoformat())
        if window.window_order is not None:
            overlay = window.countdown_overlay
            overlay.minimize()
            from campuswidgets.window_order import FullscreenWindow
            fullscreen = FullscreenWindow(1, "borderless")
            with (patch.object(window.window_order, "foreground_fullscreen", return_value=fullscreen),
                  patch.object(window.window_order, "on_monitor", return_value=True),
                  patch.object(window, "show_reminder_popup") as popup):
                window.check_fullscreen()
                app.processEvents()
                if not all(widget.fullscreen_hidden for widget in (overlay, window.desktop_pet)) or overlay.isVisible():
                    raise RuntimeError("Fullscreen did not suppress both surfaces")
                window.notify("全屏", "应静音")
                if popup.called or not window.fullscreen_silent:
                    raise RuntimeError("Fullscreen did not observe the quiet notification setting")
                window.check_adaptive_notices(beginning, beginning)
                window.update_countdowns(beginning, force=True)
                if window.last_countdown_update != beginning:
                    raise RuntimeError("Fullscreen incorrectly paused countdown updates")
            with (patch.object(window.window_order, "foreground_fullscreen", return_value=None),
                  patch.object(window, "notify") as delivered):
                window.check_fullscreen()
                window.check_adaptive_notices(beginning + timedelta(seconds=1), beginning + timedelta(seconds=1))
                if delivered.called:
                    raise RuntimeError("Outdated fullscreen planner reminders were played on exit")
                if any(widget.fullscreen_hidden for widget in (overlay, window.desktop_pet)) or not overlay.minimized:
                    raise RuntimeError("Exiting fullscreen lost the user's minimized state")
            with (patch.object(window.window_order, "foreground_fullscreen", return_value=fullscreen),
                  patch.object(window.window_order, "on_monitor", side_effect=lambda handle, monitor: handle == int(overlay.winId()))):
                window.check_fullscreen()
                if not overlay.fullscreen_hidden or window.desktop_pet.fullscreen_hidden:
                    raise RuntimeError("Fullscreen hiding ignored the surface's monitor")
            with patch.object(window.window_order, "foreground_fullscreen", return_value=None):
                window.check_fullscreen()
            overlay.reveal()
    finally:
        dialog.close()
        dialog.deleteLater()
        store.todos.delete(task)


def verify_workflow_links(app, window, store):
    from PySide6.QtWidgets import QDialog
    from unittest.mock import patch
    from campuswidgets.search_choice import ChoiceDialog, SearchChoice
    box = SearchChoice("搜索测试")
    box.setParent(window)
    for i in range(15):
        box.addItem(f"项目 {i} / 分组 {i % 3}", i)
    activated = []
    box.activated.connect(activated.append)

    def choose():
        dialog = app.activeModalWidget()
        if isinstance(dialog, ChoiceDialog):
            dialog.search.setText("分组 14")
            if dialog.ok.isEnabled():
                dialog.ok.click()
            else:
                dialog.reject()
        elif isinstance(dialog, QDialog):
            dialog.reject()

    QTimer.singleShot(0, choose)
    box.showPopup()
    if box.currentData() != 14 or activated != [14]:
        raise RuntimeError("Search selection did not preserve the matching item's original ID")
    box.deleteLater()
    panel = window.widgets.pomodoro
    panel.reset()
    a, b = store.todos.add("First focus"), store.todos.add("Second focus")
    with patch("campuswidgets.pomodoro.monotonic", return_value=100) as clock, patch(
            "campuswidgets.pomodoro.wall_clock", return_value=datetime.now().timestamp()) as wall:
        if not panel.start_focus(15, task=store.todos.get(a)):
            raise RuntimeError("Direct task focus did not start")
        clock.return_value += 60
        wall.return_value += 60
        if not panel.set_study_link(b, False):
            raise RuntimeError("Could not relink an active session")
        clock.return_value += 30
        wall.return_value += 30
        panel.toggle()
        clock.return_value += 90
        wall.return_value += 90
        panel.reset()
    if [store.todos.get(k)["manual_focus_ms"] for k in (a, b)] != [60000, 30000]:
        raise RuntimeError("Task focus time included a pause or was charged to the wrong task")


def verify_planning_tools(app, window, store):
    from PySide6.QtTest import QTest
    from campuswidgets.countdown_days import CountdownDayEditor
    from campuswidgets.course_catalog_dialog import CourseCatalogDialog
    from campuswidgets.countdown import SleepCourseTable, TIMELINE_CARD_ID
    from campuswidgets.pomodoro import POMODORO_CARD_ID
    from campuswidgets.study_plan_dialog import StudyFocusDialog, StudyLinkDialog, StudyPlanDialog
    from campuswidgets.timeline_dialog import TimelineDialog

    normal_font = window.font_size
    for font_size in (11, 20):
        window.set_font_size(font_size, persist=False)
        editor = CountdownDayEditor(store, {}, window, adding=True)
        editor.show()
        app.processEvents()
        size, hint = editor.size(), editor.sizeHint()
        for mode in ("weeks", "weekly", "weekdays", "custom", "monthly", None):
            editor.repeat.mode.setCurrentIndex(editor.repeat.mode.findData(mode))
            app.processEvents()
            if editor.size() != size or editor.sizeHint() != hint:
                raise RuntimeError(f"Countdown day editor layout shifted for {mode} at font size {font_size}")
        editor.close()
        editor.deleteLater()
    window.set_font_size(normal_font, persist=False)

    day = datetime.now().date() + timedelta(days=2)
    date_control = QDate(day.year, day.month, day.day)
    monday = day - timedelta(days=day.weekday())
    with store.db:
        term = store.timetable.save_term(dict(name="Planning smoke term", start_date=monday.isoformat(),
                                              week_count=2, periods=[["09:00", "09:45"]]))
        store.timetable.save_course(dict(term_id=term, name="Planning smoke course", weekday=day.weekday(),
                                         weeks=[1, 2], first_period=1, last_period=1, room="A", teacher="B",
                                         course_type="tutorial", attendance="required"))
    window.load_terms(preferred=term)
    [category] = store.timetable.catalog.categories(term)
    overview = CourseCatalogDialog(window)
    if (overview.category.currentData() != category["id"]
            or overview.table.rowCount() != 1 or overview.table.item(0, 1).text() != "习题课"):
        raise RuntimeError("Course overview did not display the current term's course classification")
    from unittest.mock import patch
    from campuswidgets.day_review import DayReview
    overview.search.setText("absent keyword")
    if overview.current() is not None:
        raise RuntimeError("Filtered course is still selected")
    overview.reset()
    overview.week.setCurrentIndex(2)
    overview.search.setText("Planning B A")
    selected = overview.current()["id"]
    prefilled = []

    def inspect_assignment(dialog):
        prefilled.append((dialog.submission.currentData(), dialog.location.text(), dialog.due.date().toPython()))
        return False

    with patch.object(window, "exec_dialog", side_effect=inspect_assignment):
        overview.add_event("assignment")
    overview.jump(0)
    if prefilled != [(selected, "A", day + timedelta(days=7))] or overview.picked != (term, day + timedelta(days=7), selected):
        raise RuntimeError("Course navigation and assignment prefill disagree")
    overview.close()
    overview.deleteLater()
    review = DayReview(window, day, ["campus"])
    if not review.metrics.rowCount() or not any(e.kind == "course" for e in review.entries):
        raise RuntimeError("Day review did not connect class time and the course timeline")
    review.deleteLater()
    sleep_now = datetime.combine(day, QTime(0, 0).toPython()) - timedelta(hours=1)
    _heading, _note, lessons = window.widgets.sleep_schedule(sleep_now, window.current_term())
    sleep_table = SleepCourseTable()
    sleep_table.set_lessons(lessons)
    if (sleep_table.rowCount() != 1 or sleep_table.item(0, 2).text() != "必须到课"
            or "A · B" not in sleep_table.item(0, 1).text()):
        raise RuntimeError("Bedtime table omitted the course details or attendance type")
    sleep_table.deleteLater()

    submission = RecordDialog("events", None, store, window)
    submission.due.setDateTime(QDateTime(date_control, QTime(13, 0)))
    course = store.timetable.records(term)[0]
    course_id = course["id"]
    from campuswidgets.schedule_dialogs import TermCourseDialog
    term_record = next(row for row in store.timetable.terms() if row["id"] == term)
    quiz_editor = TermCourseDialog(store.timetable, window, term_record, course["weekday"], course)
    quiz_editor.quiz.setChecked(True)
    quiz_editor.quiz_start.setTime(QTime(9, 5))
    quiz_editor.quiz_end.setTime(QTime(9, 20))
    quiz_editor.save()
    quiz_editor.deleteLater()
    quiz_rows = store.course_quiz_records(course_id)
    if len(quiz_rows) != 1:
        raise RuntimeError("Course editor did not generate one quiz event")
    reopened = TermCourseDialog(store.timetable, window, term_record, course["weekday"], course)
    if (not reopened.quiz.isChecked() or reopened.quiz_start.time() != QTime(9, 5)
            or reopened.quiz_end.time() != QTime(9, 20)):
        raise RuntimeError("Course editor did not restore the quiz declaration")
    reopened.deleteLater()
    store.delete("events", quiz_rows[0]["id"])
    index = submission.submission.findData(course_id)
    if index <= 0:
        raise RuntimeError("The assignment editor did not offer the course on its due date")
    submission.submission.setCurrentIndex(index)
    submission.submission.activated.emit(index)
    if submission.location.text() != "A" or submission.due.time() != QTime(9, 0):
        raise RuntimeError("Choosing an in-class submission did not fill the classroom and class time")
    submission.deleteLater()

    exam_editor = RecordDialog("events", None, store, window)
    exam_editor.name.setText("Planning smoke exam")
    exam_editor.kind.setCurrentIndex(exam_editor.kind.findData("exam"))
    exam_editor.category.setCurrentIndex(exam_editor.category.findData(category["id"]))
    exam_editor.due.setDateTime(QDateTime(date_control, QTime(13, 0)))
    exam_editor.save()
    exam_editor.deleteLater()
    exam = next(row for row in store.events() if row["name"] == "Planning smoke exam")
    if exam.get("category_id") != category["id"]:
        raise RuntimeError("Exam editor did not save the course category")

    planning = StudyPlanDialog(window)
    planning.show()
    for index in range(planning.exam.count()):
        if planning.exam.itemData(index)["id"] == exam["id"]:
            planning.exam.setCurrentIndex(index)
            break
    planning.scope.setPlainText("Topics\nPractice")
    planning.first.setDate(date_control)
    planning.opens.setTime(QTime(8, 45))
    planning.closes.setTime(QTime(11, 0))
    planning.minutes.setValue(30)
    planning.block.setValue(15)
    before = len(store.todos.rows())
    planning.generate()
    if (planning.preview.rowCount() != 2 or not planning.save_button.isEnabled()
            or len(store.todos.rows()) != before):
        raise RuntimeError("Study plan preview created tasks before confirmation or missed free time")
    planning.save_button.click()
    if planning.tabs.currentIndex() != 1 or planning.sessions.rowCount() != 2:
        raise RuntimeError("Study plan did not save confirmed blocks as todos")
    planning.sessions.selectRow(0)
    task_id = planning.session_rows[0]["id"]
    manual_task_id = planning.session_rows[1]["id"]
    pomodoro = window.widgets.pomodoro
    pomodoro.reset()
    original_minutes = pomodoro.durations["focus"].value()
    ready = []

    def start_from_preview():
        preview = QApplication.activeModalWidget()
        if isinstance(preview, StudyFocusDialog):
            ready.append((preview.task["id"], pomodoro.state(), preview.minutes.value()))
            preview.start.click()

    QTimer.singleShot(0, start_from_preview)
    planning.focus_button.click()
    if (ready != [(task_id, "start", 15)] or pomodoro.state() != "pause" or pomodoro.duration() != 900
            or pomodoro.durations["focus"].value() != original_minutes or pomodoro.study_task_id != task_id):
        raise RuntimeError("Study session did not start the existing Pomodoro at the selected duration")
    pomodoro.toggle()
    if store.pomodoro_focus_minutes() != 15 or tuple(store.pomodoro_focus_task()) != (task_id, 1):
        raise RuntimeError("Paused study focus duration or linked task was not saved")
    pomodoro.reset()
    if store.todos.get(task_id)["completed_at"]:
        raise RuntimeError("Stopping a study timer early completed its todo")
    planning.close()
    planning.deleteLater()
    window.switch(TODO_PAGE)
    window.todo.refresh(task_id)
    QTimer.singleShot(5, start_from_preview)
    window.todo.tree.itemDoubleClicked.emit(window.todo.tree.currentItem(), 0)
    app.processEvents()
    if len(ready) != 2 or pomodoro.study_task_id != task_id:
        raise RuntimeError("Double-clicking the study todo did not prepare its focus preview")
    pomodoro.update_clock(pomodoro.session.deadline)
    if not store.todos.get(task_id)["completed_at"]:
        raise RuntimeError("Finishing a linked focus timer did not complete the study todo")
    pomodoro.reset()

    def choose_manual_task():
        link = QApplication.activeModalWidget()
        if isinstance(link, StudyLinkDialog):
            link.tasks.setCurrentIndex(link.tasks.findData(manual_task_id))
            link.auto_complete.setChecked(False)
            link.accept()

    QTimer.singleShot(0, choose_manual_task)
    pomodoro.study_link_button.click()
    if pomodoro.state() != "start" or pomodoro.study_task_id != manual_task_id:
        raise RuntimeError("Could not choose a study todo before starting a manual focus")
    pomodoro.toggle_button.click()
    if pomodoro.duration() != original_minutes * 60 or pomodoro.study_task_id != manual_task_id:
        raise RuntimeError("Linking a manual timer changed its duration")
    pomodoro.toggle_button.click()
    paused = pomodoro.session.paused
    overlay = window.countdown_overlay
    overlay.reveal_entry(POMODORO_CARD_ID)
    QTimer.singleShot(5, choose_manual_task)
    overlay.cards[POMODORO_CARD_ID].pomodoro_link_button.click()
    app.processEvents()
    if pomodoro.session.paused != paused or tuple(store.pomodoro_focus_task()) != (manual_task_id, 0):
        raise RuntimeError("Could not change or persist a paused manual timer link from the overlay")
    pomodoro.toggle_button.click()
    pomodoro.update_clock(pomodoro.session.deadline)
    if store.todos.get(manual_task_id)["completed_at"]:
        raise RuntimeError("Manual focus completed its todo despite the disabled option")
    pomodoro.reset()

    from unittest.mock import patch
    from campuswidgets.quota import QuotaWindow

    simulated_midnight = datetime.combine(day, QTime(0, 5).toPython())
    with patch.object(window, "quota_windows", return_value=[QuotaWindow("5 小时", 45, simulated_midnight)]):
        window.timeline_overlay_action.setChecked(True)
        window.update_countdowns(simulated_midnight, force=True)
        window.countdown_overlay.reveal_entry(TIMELINE_CARD_ID)
        timeline_card = window.countdown_overlay.cards[TIMELINE_CARD_ID]
        mini = timeline_card.timeline
        with patch.object(window, "exec_dialog", return_value=False) as opened:
            timeline_card.timeline_open_button.click()
            app.processEvents()
            if not opened.called or not isinstance(opened.call_args.args[0], TimelineDialog):
                raise RuntimeError("The desktop timeline button did not open the full timeline")
        window.update_countdowns(simulated_midnight, force=True)
        if (mini.start.date() == mini.end.date() or
                abs(mini.y(simulated_midnight) - (mini.y(mini.start) + mini.y(mini.end)) / 2) > 1):
            raise RuntimeError("Desktop timeline was not centered across midnight")
        if not any(item.data(0) and item.data(0).kind == "quota" for item in mini.scene.items()):
            raise RuntimeError("Desktop timeline did not include the quota reset")
        mini.set_now_position("upper")
        upper = mini.mapFromScene(0, mini.y(simulated_midnight)).y()
        if abs(upper - mini.viewport().height() * 0.18) > 2:
            raise RuntimeError("The desktop timeline could not place the red line above center")
        bar = mini.verticalScrollBar()
        bar.triggerAction(bar.SliderAction.SliderSingleStepAdd)
        manual_position = bar.value()
        mini.update_now(simulated_midnight + timedelta(seconds=15))
        if mini.follow_now or manual_position != bar.value():
            raise RuntimeError("The desktop timeline lost its manually scrolled position")
        extent = mini.scene.sceneRect()
        extent.setWidth(extent.width() + 600)
        mini.scene.setSceneRect(extent)
        horizontal = mini.horizontalScrollBar()
        horizontal.setValue(horizontal.maximum())
        if horizontal.value() <= horizontal.minimum():
            raise RuntimeError("Wide timeline could not scroll horizontally")
        mini.restore_position()
        if horizontal.value() != horizontal.minimum():
            raise RuntimeError("Timeline restore position did not scroll to the left edge")
        if not mini.follow_now or bar.value() == manual_position:
            raise RuntimeError("The desktop timeline could not resume following the current time")
        window.timeline_overlay_action.setChecked(False)
        timeline = TimelineDialog(window)
        timeline.day.setDate(date_control)
        timeline.show()
        app.processEvents()
    reset_entry = next((item for item in timeline.entries if item.kind == "quota"), None)
    if reset_entry is None or reset_entry.start != simulated_midnight:
        raise RuntimeError("The main timeline did not include the quota reset")
    exam_entry = next(item for item in timeline.scene.items()
                      if item.data(0) is not None and item.data(0).id == exam["id"])
    center = exam_entry.sceneBoundingRect().center()
    timeline.canvas.centerOn(center)
    QTest.mouseDClick(timeline.canvas.viewport(), Qt.MouseButton.LeftButton, pos=timeline.canvas.mapFromScene(center))
    if timeline.picked is None or timeline.picked.id != exam["id"]:
        raise RuntimeError("Timeline could not open the selected event")
    timeline.close()
    timeline.deleteLater()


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
        if result in (RETRY_DISPLAY, RESET_DISPLAY):
            command = [sys.executable]
            if not getattr(sys, "frozen", False):
                command.append(str(Path(__file__).resolve()))
            if result == RETRY_DISPLAY:
                command.extend(("--startup", "--display-retried"))
            env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
            extracted = getattr(sys, "_MEIPASS", None)
            if extracted:
                env["PATH"] = os.pathsep.join(path for path in env.get("PATH", "").split(os.pathsep)
                                              if os.path.normcase(path) != os.path.normcase(extracted))
            try:
                subprocess.Popen(command, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except OSError:
                logging.exception("Could not relaunch CampusWidgets to reset DPI")
                QMessageBox.critical(None, "CampusWidgets", "无法自动重启。请重新打开 CampusWidgets。")
                return 1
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
