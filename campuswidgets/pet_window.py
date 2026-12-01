"""Transparent, non-activating desktop companion for CampusWidgets."""

from dataclasses import replace
from datetime import datetime, time
import logging
import sys
from time import monotonic

from PySide6.QtCore import QRect, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QImageReader, QPainter
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from .pet_assets import pet_skins
from .pet_state import ONE_SHOTS, PetOptions, PetState, in_sleep_period, pet_size_percent, walk_step
from .theme_engine import ENGINE

DRAW_SCALE = 0.72
WALK_SPEED = 50
MARGIN = 8
if sys.platform == "win32":
    import winsound
else:
    winsound = None


def walking_area(screen, work, height, obstacle=None, width=0, *, contact_height=None):
    """Use the Windows work-area floor and reserve the countdown's hit area."""
    contact = height if contact_height is None else contact_height
    floor = min(screen.bottom(), work.bottom()) + 1
    left, right = work.left() + MARGIN, work.right() + 1 - MARGIN
    if obstacle is not None and QRect(left, floor - contact, max(0, right - left), height).intersects(obstacle):
        before, after = min(right, obstacle.left() - MARGIN), max(left, obstacle.right() + 1 + MARGIN)
        segments = [(start, stop) for start, stop in ((left, before), (after, right)) if stop - start >= width]
        if segments:
            left, right = max(segments, key=lambda segment: segment[1] - segment[0])
        elif obstacle.top() - MARGIN - height >= work.top():
            floor = obstacle.top() - MARGIN - height + contact
    return left, max(left, right - width), floor


class DesktopPet(QWidget):
    options_changed = Signal(object)

    def __init__(self, settings, routine, screen, obstacle):
        flags = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                 | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setWindowTitle("CampusWidgets 桌面角色助手")
        self.settings = settings
        self.routine = routine
        self.target_screen = screen
        self.obstacle = obstacle
        self.skins = pet_skins(ENGINE)
        self.options = PetOptions()
        self.skin = None
        self.available = set()
        self.state = None
        self.position = None
        self.direction = 1
        self.reader = None
        self.clip = None
        self.frame = QImage()
        self.placeholder = QImage()
        self.played_sound = False
        self.timer = QTimer(self, interval=20, timerType=Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.configure(PetOptions.load(settings), persist=False)

    def configure(self, options, *, persist=True):
        skin = self.skins.get(options.skin_id) or next(iter(self.skins.values()), None)
        options = replace(options, enabled=bool(options.enabled and skin), skin_id=skin.id if skin else "",
                          size_percent=pet_size_percent(options.size_percent))
        previous = self.options
        self.options = options
        if persist:
            self.options.save(self.settings)
            self.settings.sync()
        if not options.enabled:
            self.stop()
        elif skin != self.skin or not self.timer.isActive():
            self.stop()
            self.skin = skin
            self.available = set(skin.clips)
            self.state = PetState(monotonic())
            self.position = None
            self.direction = 1
            self.placeholder = QImage(str(skin.thumbnail))
            self.resize_pet()
            self.last_tick = monotonic()
            self.set_animation("relax", self.last_tick)
            self.timer.start()
            self.move_pet(0)
        elif options.size_percent != previous.size_percent:
            self.resize_pet()
            self.move_pet(0)
        if options != previous:
            self.options_changed.emit(options)

    def stop(self):
        self.timer.stop()
        self.hide()
        self.reader = None
        self.clip = None
        self.frame = QImage()
        if winsound is not None and self.played_sound:
            try:
                winsound.PlaySound(None, 0)
            except RuntimeError:
                logging.debug("The companion sound could not be stopped")
            self.played_sound = False

    def sound(self):
        if winsound is None or not self.skin.sound or not self.skin.sound.is_file():
            return
        try:
            winsound.PlaySound(str(self.skin.sound), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except RuntimeError:
            logging.warning("Could not play companion sound: %s", self.skin.id)
        else:
            self.played_sound = True

    def resize_pet(self):
        scale = DRAW_SCALE * self.options.size_percent / 100
        width, height = (max(1, round(value * scale)) for value in self.skin.size)
        if self.position is not None:
            self.position += (self.width() - width) / 2
        self.setFixedSize(width, height)
        self.update()

    def contact_height(self):
        if self.clip == "sit" and not self.frame.isNull() and self.skin.seat_y is not None:
            return round(self.height() * self.skin.seat_y / self.skin.size[1])
        return self.height()

    def move_pet(self, distance):
        screen = self.target_screen() or QApplication.primaryScreen()
        if screen is None:
            return
        obstacle = self.obstacle()
        contact = self.contact_height()
        low, high, floor = walking_area(screen.geometry(), screen.availableGeometry(), self.height(),
                                        obstacle, self.width(), contact_height=contact)
        if self.position is None:
            self.position = low + (high - low) * 0.18
        self.position = max(low, min(high, self.position))
        if distance:
            self.position, self.direction = walk_step(self.position, self.direction, distance, low, high)
        # Standing poses clear the taskbar. The seated contact point rests on its rim.
        x, y = round(self.position), floor - contact
        if (x, y) != (self.x(), self.y()):
            self.move(x, y)
        blocked = obstacle is not None and QRect(x, y, self.width(), self.height()).intersects(obstacle)
        if blocked:
            self.hide()
        elif not self.isVisible():
            self.show()

    def set_animation(self, action, now):
        self.clip = action
        self.reader = None
        if action not in self.available:
            self.frame = QImage()
            self.update()
            return
        reader = QImageReader(str(self.skin.clips[action]))
        frame = reader.read()
        if frame.isNull() or not frame.hasAlphaChannel() or (frame.width(), frame.height()) != self.skin.size:
            self.available.discard(action)
            logging.warning("Unusable companion clip: %s/%s", self.skin.id, action)
            if action != "relax":
                self.state.idle(now)
                self.set_animation("relax", now)
            else:
                self.frame = QImage()
                self.update()
            return
        self.reader, self.frame = reader, frame
        self.next_frame = now + max(0.010, reader.nextImageDelay() / 1000)
        self.update()

    def advance_animation(self, now):
        reader = self.reader
        if reader is None or now < self.next_frame:
            return
        if not reader.canRead():
            if self.clip in ONE_SHOTS:
                self.state.animation_ended(now)
            self.set_animation(self.state.state, now)
            return
        frame = reader.read()
        if frame.isNull():
            self.available.discard(self.clip)
            self.state.idle(now)
            self.set_animation("relax", now)
            return
        self.frame = frame
        elapsed = max(0.010, reader.nextImageDelay() / 1000)
        self.next_frame = max(now - 0.05, self.next_frame) + elapsed
        self.update()

    def tick(self):
        now = monotonic()
        elapsed = min(0.1, now - self.last_tick)
        self.last_tick = now
        routine = self.routine()
        sleeping = in_sleep_period(datetime.now().time(), time.fromisoformat(routine.bedtime),
                                   time.fromisoformat(routine.wake_time))
        self.state.tick(now, sleeping, self.options, self.available)
        if self.clip != self.state.state:
            self.set_animation(self.state.state, now)
        else:
            self.advance_animation(now)
        self.move_pet(elapsed * WALK_SPEED if self.state.state == "move" else 0)

    def request(self, action):
        if not self.timer.isActive():
            return
        now = monotonic()
        if self.state.request(action, now, self.available):
            if action == "interact":
                self.sound()
            if self.clip != self.state.state:
                self.set_animation(self.state.state, now)
        elif self.clip != self.state.state:
            self.set_animation(self.state.state, now)
        self.move_pet(0)

    def paintEvent(self, _event):
        image = self.frame if not self.frame.isNull() else self.placeholder
        if image.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self.direction < 0:
            pivot = self.width() * self.skin.anchor[0] / self.skin.size[0]
            painter.translate(2 * pivot, 0)
            painter.scale(-1, 1)
        if self.frame.isNull():
            size = image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            bounds = QRect((self.width() - size.width()) // 2, self.height() - size.height(),
                           size.width(), size.height())
        else:
            bounds = self.rect()
        painter.drawImage(bounds, image)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.request("interact")
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event):
        menu = QMenu(self.skin.label, self)
        menu.addSection(self.skin.label)
        for action, label in (("relax", "站立"), ("move", "行走"), ("interact", "交互"),
                              ("sit", "坐下"), ("sleep", "睡觉"), ("special", "特殊动作")):
            item = menu.addAction(label)
            item.setEnabled(action == "relax" or action in self.available)
            item.triggered.connect(lambda _, key=action: self.request(key))
        menu.addSeparator()
        size_menu = QMenu("桌宠大小", menu)
        menu.addMenu(size_menu)
        for percent in sorted({50, 75, 100, 125, 150, 200, self.options.size_percent}):
            item = size_menu.addAction(f"{percent}%")
            item.setCheckable(True)
            item.setChecked(percent == self.options.size_percent)
            item.triggered.connect(lambda _, value=percent: self.configure(replace(self.options, size_percent=value)))
        menu.addAction("关闭桌面角色助手", lambda: self.configure(replace(self.options, enabled=False)))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(event.globalPos())
