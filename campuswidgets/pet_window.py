"""Transparent desktop companion for CampusWidgets."""

from collections import deque
from dataclasses import replace
from datetime import datetime, time
import logging
import sys
from time import monotonic

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QImage, QImageReader, QPainter
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from .pet_assets import pet_skins
from .pet_bubble import PetBubble
from .pet_motion import (DragMotion, Platform, ShimejiMotion, fall_step, follow_platform,
                         projectile_step, resolve_overlay, window_platforms)
from .pet_state import LOCOMOTION, ONE_SHOTS, RUN_FACTOR, PetOptions, PetState, in_sleep_period, pet_size_percent, walk_step
from .theme_engine import ENGINE

DRAW_SCALE = 0.72
KEY_WALK_MULTIPLIER = 1.6
PLATFORM_REFRESH = 0.15
MARGIN = 8
VISIBLE_ALPHA = bytes(0 if value < 24 else 1 for value in range(256))


def visible_frame_rows(frame):
    if frame.isNull():
        return None
    alpha = frame.convertToFormat(QImage.Format.Format_Alpha8)
    pixels = alpha.constBits()
    stride, width = alpha.bytesPerLine(), alpha.width()
    rows = [row for row in range(alpha.height())
            if bytes(pixels[row * stride:row * stride + width]).translate(VISIBLE_ALPHA).strip(b"\0")]
    return (rows[0], rows[-1] + 1) if rows else None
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
    surface_shown = Signal()
    open_main = Signal()
    open_settings = Signal()
    apply_theme = Signal(str)
    promote = Signal()
    keep_primary = Signal()
    remove_requested = Signal()
    resources_updated = Signal()

    def __init__(self, settings, routine, screen, obstacle, platform_rectangles=lambda: (), *, platform_frame=None,
                 agenda=lambda _: "", store=None, primary=None, slot=0):
        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setWindowTitle("CampusWidgets 桌面角色助手")
        self.primary = primary
        self.slot = slot
        self.settings = settings
        self.routine = routine
        self.agenda = agenda
        self.target_screen = screen
        self.obstacle = obstacle
        self.platform_rectangles = platform_rectangles
        self.platform_frame = platform_frame
        self.store = store
        self.skins = primary.skins if primary else (
            self.store.load_skins(ENGINE) if self.store is not None else pet_skins(ENGINE))
        self.resource_problems = ()
        self.options = PetOptions()
        self.skin = None
        self.available = set()
        self.state = None
        self.position = None
        self.level = None
        self.fall_speed = 0.0
        self.screen_name = None
        self.platform_key = None
        self.platform_deadline = 0
        self.platforms = ()
        self.support = None
        self.pointer_start = None
        self.pointer_offset = None
        self.dragging = False
        self.drag_motion = DragMotion()
        self.shimeji = ShimejiMotion()
        self.throw_velocity = None
        self.keys = set()
        self.direction = 1
        self.reader = None
        self.loop_interaction = False
        self.clip = None
        self.frame = QImage()
        self.placeholder = QImage()
        self.played_sound = False
        self.bubble = PetBubble(self)
        self.bubble_rows = {}
        self.bubble_deadline = 0
        self.bubble_queue = deque()
        self.fullscreen_hidden = False
        self.fullscreen_silent = False
        self.above_screen = False
        self.fullscreen_was_visible = False
        self.fullscreen_deferred = False
        self.greeting_index = 0
        self.screen_frame_key = None
        self.screen_frame = QImage()
        self.bubble.installEventFilter(self)
        self.timer = QTimer(self, interval=16, timerType=Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        if primary is None:
            self.configure(PetOptions.load(settings), persist=False)

    def configure(self, options, *, persist=True):
        skin = self.skins.get(options.skin_id) if options.skin_id else next(iter(self.skins.values()), None)
        options = replace(options, enabled=bool(options.enabled and skin),
                          skin_id=skin.id if skin else options.skin_id,
                          size_percent=pet_size_percent(options.size_percent))
        previous = self.options
        self.options = options
        if options.shimeji_motion != previous.shimeji_motion:
            self.shimeji.remainder = 0.0
        if not options.run_enabled and self.timer.isActive() and self.state.state == "run":
            self.request("relax")
        if not options.follow_window:
            self.support = None
        if previous.unlimited_throw and (not options.unlimited_throw or not options.throw_on_release):
            if self.throw_velocity is not None:
                self.level = None
                self.throw_velocity = None
                self.shimeji.remainder = 0.0
        if not options.throw_on_release:
            self.throw_velocity = None
        if not options.bubbles:
            self.clear_bubble()
        if persist and self.primary is None:
            self.fullscreen_deferred = False
            self.options.save(self.settings)
            self.settings.sync()
        if not options.enabled:
            self.stop()
        elif skin != self.skin or not self.timer.isActive():
            self.stop()
            self.skin = skin
            self.available = set(skin.clips)
            if "move" in self.available:
                self.available.add("run")
            self.state = PetState(monotonic())
            self.position = None
            self.level = None
            self.fall_speed = 0.0
            self.screen_name = None
            self.platform_key = None
            self.direction = skin.facing
            self.greeting_index = 0
            self.placeholder = QImage(str(skin.thumbnail))
            self.resize_pet()
            self.last_tick = monotonic()
            self.set_animation("relax", self.last_tick)
            self.timer.start()
            if options.floating and self.primary is not None:
                bounds = self.current_screen().availableGeometry()
                offset = int(max(0, bounds.width() - self.width()) * ((self.slot * 0.236068) % 1))
                self.place_floating(QPoint(bounds.left() + offset, bounds.center().y()))
            elif options.floating:
                self.place_floating(self.settings.value("pet/floating_position", type=QPoint) if
                                    self.settings.contains("pet/floating_position") else None)
            self.move_pet(0)
        elif options.floating != previous.floating or (
                options.floating and options.floating_animated != previous.floating_animated):
            corner = self.pos()
            self.keys.clear()
            self.finish_pointer()
            self.support = self.throw_velocity = None
            self.fall_speed = 0.0
            self.shimeji.remainder = 0.0
            now = monotonic()
            self.state.idle(now)
            self.loop_interaction = False
            self.stop_sound()
            self.set_animation("relax", now)
            if options.floating:
                self.place_floating(corner)
            else:
                self.position, self.level = corner.x(), corner.y() + self.contact_height()
            self.move_pet(0)
        elif options.size_percent != previous.size_percent:
            self.resize_pet()
            if options.floating:
                self.place_floating(self.pos())
            self.move_pet(0)
        if persist and self.timer.isActive() and not self.isVisible() and not self.fullscreen_hidden:
            self.move_pet(0)
        if options != previous:
            self.options_changed.emit(options)

    def refresh_skins(self):
        """Re-index packaged and locally managed companions after a resource change.

        Returns ``(loaded, problems, disabled)``; a broken or removed active skin
        only stops the companion, never the rest of the application.
        """
        self.skins = self.store.load_skins(ENGINE) if self.store is not None else pet_skins(ENGINE)
        problems = self.store.audit(self.skins) if self.store is not None else ()
        self.resource_problems = tuple(problems)
        wanted = self.options.skin_id
        disabled = bool(wanted and self.options.enabled and wanted not in self.skins)
        if disabled:
            self.configure(replace(self.options, enabled=False), persist=True)
        else:
            self.configure(self.options, persist=False)
        self.resources_updated.emit()
        return self.skins, self.resource_problems, disabled

    def stop(self):
        self.timer.stop()
        self.loop_interaction = False
        self.support = None
        self.clear_bubble()
        self.bubble_rows.clear()
        self.keys.clear()
        self.pointer_start = self.pointer_offset = None
        self.dragging = False
        self.drag_motion.reset()
        self.throw_velocity = None
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hide()
        self.reader = None
        self.clip = None
        self.frame = QImage()
        self.screen_frame = QImage()
        self.screen_frame_key = None
        self.stop_sound()

    def stop_sound(self):
        if winsound is not None and self.played_sound:
            try:
                winsound.PlaySound(None, 0)
            except RuntimeError:
                logging.debug("The companion sound could not be stopped")
            self.played_sound = False

    def sound(self):
        if (self.fullscreen_hidden or self.fullscreen_silent or winsound is None
                or not self.skin.sound or not self.skin.sound.is_file()):
            return
        try:
            winsound.PlaySound(str(self.skin.sound), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except RuntimeError:
            logging.warning("Could not play companion sound: %s", self.skin.id)
        else:
            self.played_sound = True

    def resize_pet(self):
        scale = DRAW_SCALE * self.options.size_percent * self.skin.resource_scale / (100 * self.skin.pixel_ratio)
        width, height = (max(1, round(value * scale)) for value in self.skin.size)
        if self.position is not None:
            self.position += (self.width() - width) / 2
        self.setFixedSize(width, height)
        self.update()

    def contact_height(self):
        if self.frame.isNull():
            return self.height()
        asset = "move" if self.clip == "run" else self.clip
        anchor = self.skin.baselines.get(asset)
        if anchor is None and asset == "sit" and self.skin.seat_y is not None:
            anchor = self.skin.seat_y
        if anchor is None:
            anchor = self.skin.anchor[1]
        return round(self.height() * anchor / self.skin.size[1])

    def current_screen(self):
        if self.screen_name is not None:
            for screen in QApplication.screens():
                if screen.name() == self.screen_name:
                    return screen
        return self.target_screen() or QApplication.primaryScreen()

    def visible_platforms(self, screen, contact, floor):
        geometry = screen.geometry()
        ratio = screen.devicePixelRatio()
        key = (screen.name(), geometry.getRect(), ratio, contact, floor)
        now = monotonic()
        top = screen.availableGeometry().top() + contact
        if now >= self.platform_deadline or key != self.platform_key:
            self.platform_deadline = now + PLATFORM_REFRESH
            self.platform_key = key
            self.platforms = window_platforms(self.platform_rectangles(), geometry.getRect(), ratio, top, floor)
            return self.platforms
        if self.support is not None and self.platform_frame is not None:
            handle = self.support.window
            frame = self.platform_frame(handle)
            if frame is not None:
                current = window_platforms((frame,), geometry.getRect(), ratio, top, floor)
                if not current or (current[0].origin, current[0].y) != (self.support.origin, self.support.y):
                    others = (edge for edge in self.platforms if edge.window != handle)
                    self.platforms = (*others, *current)
        return self.platforms

    def place_floating(self, corner, screen=None):
        screen = screen or (QApplication.screenAt(corner) if corner is not None else None) or self.current_screen()
        if screen is None:
            return
        self.screen_name = screen.name()
        bounds = screen.geometry()
        if corner is None:
            corner = bounds.center()
        self.move(max(bounds.left(), min(corner.x(), bounds.right() + 1 - self.width())),
                  max(bounds.top(), min(corner.y(), bounds.bottom() + 1 - self.height())))

    def move_pet(self, distance, *, elapsed=0.0, keyboard=0):
        if self.options.floating:
            self.above_screen = False
            self.setVisible(not (self.fullscreen_hidden or self.fullscreen_deferred))
            self.follow_bubble()
            return
        screen = self.current_screen()
        if screen is None:
            return
        self.screen_name = screen.name()
        obstacle = self.obstacle()
        contact = self.contact_height()
        geometry, work = screen.geometry(), screen.availableGeometry()
        low, high, floor = walking_area(geometry, work, self.height(), width=self.width(), contact_height=contact)
        floor_low, floor_high, safe_floor = walking_area(geometry, work, self.height(), obstacle, self.width(),
                                                          contact_height=contact)
        if self.level is None:
            self.level = safe_floor
            self.position = floor_low + (floor_high - floor_low) * ((0.18 + self.slot * 0.236068) % 1)
        half = self.width() / 2
        grounded_on_floor = self.level >= safe_floor and self.fall_speed == 0 and self.throw_velocity is None
        platforms = () if grounded_on_floor else self.visible_platforms(screen, contact, floor)
        if self.options.follow_window and self.throw_velocity is None and self.fall_speed == 0:
            moved = follow_platform(self.support, self.position + half, platforms)
            if moved is not None:
                centered, self.level = moved
                self.position = centered - half
        if obstacle is not None:
            overlay_y = obstacle.top() - self.height() + contact
            if work.top() + contact <= overlay_y < floor:
                overlay_edge = Platform(obstacle.left() - half, obstacle.right() + 1 + half, overlay_y)
                platforms = (*platforms, overlay_edge)
        self.position = max(low, min(high, self.position))
        previous_x, previous_y = self.position, self.level
        bounds = dict(left=low + half, right=high + half, ceiling=work.top() + contact, floor=floor)
        if self.throw_velocity is not None:
            if self.options.unlimited_throw:
                bounds["ceiling"] = float("-inf")
            advance = self.shimeji.advance if self.options.shimeji_motion else projectile_step
            x, self.level, vx, vy, landed = advance(
                self.position + half, self.level, *self.throw_velocity, elapsed, platforms,
                **bounds,
            )
            self.position = x - half
            self.throw_velocity = None if landed else (vx, vy)
        else:
            if keyboard:
                self.direction = keyboard
                self.position = max(low, min(high, self.position + keyboard * distance))
            elif distance:
                walk_low, walk_high = low, high
                if self.options.shimeji_actions:
                    edge = next((item for item in platforms if item.y == self.level
                                 and item.contains(self.position + half)), None)
                    if edge is not None:
                        edge_low = max(low, edge.left - half)
                        edge_high = min(high, edge.right - half - 1)
                        if edge_low <= edge_high:
                            walk_low, walk_high = edge_low, edge_high
                fraction = self.state.target_fraction if self.options.shimeji_actions else None
                if fraction is None:
                    self.position, self.direction = walk_step(self.position, self.direction, distance, walk_low, walk_high)
                else:
                    target = walk_low + fraction * max(0, walk_high - walk_low)
                    delta = target - self.position
                    self.direction = 1 if delta >= 0 else -1
                    if abs(delta) <= distance:
                        self.position = target
                        if not self.state.arrive(monotonic(), self.options, self.available):
                            self.state.idle(monotonic())
                    else:
                        self.position += self.direction * distance
            if self.options.shimeji_motion and self.level < floor:
                _, self.level, _, self.fall_speed, _ = self.shimeji.advance(
                    self.position + half, self.level, 0, self.fall_speed, elapsed, platforms,
                    **bounds,
                )
            else:
                self.level, self.fall_speed = fall_step(self.level, self.fall_speed, self.position + half, elapsed,
                                                       platforms, floor)
        if obstacle is not None:
            self.position, self.level, wall, vertical = resolve_overlay(
                previous_x, previous_y, self.position, self.level, obstacle.getRect(),
                self.width(), self.height(), contact, low, high, work.top() + contact, floor)
            if wall and not keyboard and distance:
                inward = -self.direction
                if self.options.shimeji_actions and self.state.target_fraction is not None:
                    if not self.state.arrive(monotonic(), self.options, self.available, inward=inward):
                        self.direction = inward
                        self.state.idle(monotonic())
                else:
                    self.direction = inward
            if vertical:
                self.fall_speed = 0.0
            if self.throw_velocity is not None and (wall or vertical):
                vx, vy = self.throw_velocity
                self.throw_velocity = None if vertical == "top" else (0 if wall else vx, 0 if vertical else vy)
        self.support = None
        if self.options.follow_window and self.throw_velocity is None and self.fall_speed == 0 and self.level < floor:
            self.support = next((edge for edge in platforms if edge.window is not None
                                 and edge.y == self.level and edge.contains(self.position + half)), None)
        draw_x, draw_y = self.position, self.level
        if self.options.shimeji_motion and (self.throw_velocity is not None or self.level < floor):
            velocity = self.throw_velocity or (0, self.fall_speed)
            draw_x, draw_y = self.shimeji.display_position(draw_x + half, draw_y, *velocity, platforms, **bounds)
            draw_x -= half
            if obstacle is not None:
                draw_x, draw_y, *_ = resolve_overlay(self.position, self.level, draw_x, draw_y, obstacle.getRect(),
                                                       self.width(), self.height(), contact, low, high, work.top() + contact, floor)
        x, y = round(draw_x), round(draw_y) - contact
        # Keep the physical height in the simulation, not in native window coordinates.
        self.above_screen = (self.throw_velocity is not None and self.options.unlimited_throw
                             and y + self.height() <= geometry.top())
        if self.above_screen:
            self.hide()
            self.bubble.hide()
            return
        if (x, y) != (self.x(), self.y()):
            self.move(x, y)
        if self.fullscreen_hidden or self.fullscreen_deferred:
            self.hide()
        elif not self.isVisible():
            self.show()
        self.follow_bubble()

    def set_fullscreen_hidden(self, hidden):
        if self.fullscreen_hidden == hidden:
            return
        self.fullscreen_hidden = hidden
        if hidden:
            self.fullscreen_was_visible = self.options.enabled and (self.isVisible() or self.above_screen)
            self.keys.clear()
            self.pointer_start = self.pointer_offset = None
            self.dragging = False
            self.drag_motion.reset()
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.clear_bubble()
            self.stop_sound()
            self.hide()
        elif self.timer.isActive():
            self.fullscreen_deferred = not self.fullscreen_was_visible
            if not self.fullscreen_deferred:
                self.move_pet(0)

    def set_fullscreen_silent(self, silent):
        if self.fullscreen_silent != silent:
            self.fullscreen_silent = silent
            if silent:
                self.clear_bubble()
                self.stop_sound()

    def clear_bubble(self):
        self.bubble_queue.clear()
        self.bubble_deadline = 0
        self.bubble.hide()

    def bubble_anchor(self):
        rect = self.frameGeometry()
        if self.frame.isNull():
            return rect
        action = "move" if self.clip == "run" else self.clip
        visible = self.bubble_rows.get(action)
        if visible is None:
            visible = visible_frame_rows(self.frame)
            if visible is None:
                return rect
            self.bubble_rows[action] = visible
        _, y, _, height = self.skin.frames[action]
        scale = rect.height() / self.skin.size[1]
        top, bottom = (rect.top() + round((y + row * height / self.frame.height()) * scale)
                       for row in visible)
        return QRect(rect.left(), top, rect.width(), max(1, bottom - top))

    def speak(self, cue, **values):
        if not self.options.bubbles or not self.timer.isActive() or self.fullscreen_hidden or self.fullscreen_silent:
            return
        if cue != "interact" and self.primary is None and hasattr(self, "targets"):
            for pet in self.targets():
                pet.speak_line(pet.skin.line(cue, **values))
            return
        if cue == "interact":
            now = datetime.now()
            sleeping = self.sleeping_hours(now)
            greeting = self.skin.greeting(now, sleeping, self.greeting_index)
            agenda = "" if sleeping else self.agenda(now)
            self.show_bubble(f"{greeting}\n{agenda}" if agenda else greeting)
            self.greeting_index += 1
        else:
            self.speak_line(self.skin.line(cue, **values))

    def speak_line(self, line):
        if (self.timer.isActive() and self.isVisible() and self.options.bubbles
                and not self.fullscreen_silent and not self.fullscreen_hidden and len(self.bubble_queue) < 8):
            self.bubble_queue.append(line)

    def show_bubble(self, text):
        self.bubble.label.setText(text)
        self.bubble_deadline = monotonic() + 5
        self.follow_bubble()

    def follow_bubble(self):
        screen = self.current_screen()
        if self.bubble_deadline and self.isVisible() and screen is not None:
            self.bubble.follow(screen.availableGeometry(), self.bubble_anchor(), self.obstacle(), self.skin.bubble_gap)
        elif self.bubble.isVisible():
            self.bubble.hide()

    def showEvent(self, event):
        super().showEvent(event)
        self.surface_shown.emit()

    def eventFilter(self, obj, event):
        if obj is self.bubble and event.type() == QEvent.Type.Show:
            self.surface_shown.emit()
        return super().eventFilter(obj, event)

    def set_animation(self, action, now):
        self.clip = action
        self.reader = None
        if action not in self.available:
            self.frame = QImage()
            self.update()
            return
        asset = "move" if action == "run" else action
        reader = QImageReader(str(self.skin.clips[asset]))
        frame = reader.read()
        # Cache frames retain their native dimensions even when mixed skins use a larger logical canvas.
        if frame.isNull() or not frame.hasAlphaChannel() or (frame.width(), frame.height()) != self.skin.native_sizes[asset]:
            self.available.discard(action)
            if asset == "move":
                self.available.difference_update(LOCOMOTION)
            logging.warning("Unusable companion clip: %s/%s", self.skin.id, action)
            if action != "relax":
                self.state.idle(now)
                self.set_animation("relax", now)
            else:
                self.frame = QImage()
                self.update()
            return
        self.reader, self.frame = reader, frame
        self.next_frame = now + self.frame_delay(reader)
        self.update()

    def frame_delay(self, reader):
        return max(0.010, reader.nextImageDelay() / 1000) / (RUN_FACTOR if self.clip == "run" else 1)

    def advance_animation(self, now):
        for _ in range(3):
            reader = self.reader
            if reader is None or now < self.next_frame:
                return
            scheduled = max(now - 0.05, self.next_frame)
            if not reader.canRead():
                if self.clip in ONE_SHOTS and not self.loop_interaction:
                    self.state.animation_ended(now)
                    scheduled = now
                self.set_animation(self.state.state, scheduled)
                continue
            frame = reader.read()
            if frame.isNull():
                self.available.discard(self.clip)
                if self.clip in LOCOMOTION:
                    self.available.difference_update(LOCOMOTION)
                self.state.idle(now)
                self.set_animation("relax", now)
                return
            self.frame = frame
            self.next_frame = scheduled + self.frame_delay(reader)
            self.update()

    def sleeping_hours(self, now):
        routine = self.routine()
        return in_sleep_period(now.time(), time.fromisoformat(routine.bedtime), time.fromisoformat(routine.wake_time))

    def tick(self):
        now = monotonic()
        if now >= self.bubble_deadline:
            if self.bubble_queue and self.isVisible():
                self.show_bubble(self.bubble_queue.popleft())
            elif self.bubble_deadline:
                self.bubble_deadline = 0
                self.bubble.hide()
        elapsed = min(0.1, now - self.last_tick)
        self.last_tick = now
        if self.pointer_start is not None and not QApplication.mouseButtons() & Qt.MouseButton.LeftButton:
            self.finish_pointer()
        if self.options.floating:
            if self.options.floating_animated:
                self.advance_animation(now)
            return
        if self.pointer_start is not None and self.options.shimeji_motion:
            cursor = QCursor.pos()
            self.shimeji.sample_cursor(now, cursor.x(), cursor.y())
        grounded = self.level is not None and self.fall_speed == 0 and self.throw_velocity is None
        if self.keys:
            self.state.last_interaction = now
        elif self.pointer_start is None:
            self.state.tick(now, self.sleeping_hours(datetime.now()), self.options, self.available, grounded=grounded)
            if self.state.facing is not None:
                self.direction, self.state.facing = self.state.facing, None
                self.update()
        if self.clip != self.state.state:
            self.set_animation(self.state.state, now)
        else:
            self.advance_animation(now)
        if self.pointer_start is None:
            direction = int(Qt.Key.Key_Right in self.keys) - int(Qt.Key.Key_Left in self.keys)
            distance = 0
            automatic = not self.keys and self.state.state in LOCOMOTION
            if direction or (automatic and (grounded or not self.options.shimeji_actions or self.state.manual_action)):
                pace = RUN_FACTOR if self.state.state == "run" else 1
                distance = self.skin.walk_speed * elapsed * pace * (KEY_WALK_MULTIPLIER if direction else 1)
            facing = self.direction
            self.move_pet(distance, elapsed=elapsed, keyboard=direction)
            if self.direction != facing:
                self.update()

    def request(self, action, *, loop=False):
        if not self.timer.isActive() or (action == "run" and not self.options.run_enabled):
            return
        if self.options.floating and (not self.options.floating_animated or action not in ("relax", "interact")):
            return
        self.loop_interaction = bool(loop and self.options.floating and action == "interact")
        if action == "interact":
            self.speak(action)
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
            x, y, width, height = self.skin.frames["move" if self.clip == "run" else self.clip]
            sx, sy = self.width() / self.skin.size[0], self.height() / self.skin.size[1]
            bounds = QRectF(x * sx, y * sy, width * sx, height * sy)
            dpi = self.devicePixelRatioF()
            pixels = QSize(max(1, round(bounds.width() * dpi)), max(1, round(bounds.height() * dpi)))
            key = (image.cacheKey(), pixels)
            if key != self.screen_frame_key:
                self.screen_frame = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied).scaled(
                    pixels, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
                self.screen_frame_key = key
            image = self.screen_frame
        painter.drawImage(bounds, image)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.activateWindow()
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self.pointer_start = event.globalPosition().toPoint()
            self.pointer_offset = event.position().toPoint()
            self.drag_motion.reset()
            now = monotonic()
            self.drag_motion.record(now, self.pointer_start.x(), self.pointer_start.y())
            self.shimeji.begin_drag(now, self.pointer_start.x(), self.pointer_start.y())
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.pointer_start is None:
            super().mouseMoveEvent(event)
            return
        point = event.globalPosition().toPoint()
        self.drag_motion.record(monotonic(), point.x(), point.y())
        if not self.dragging and (point - self.pointer_start).manhattanLength() < QApplication.startDragDistance():
            return
        if not self.dragging:
            self.release_keys()
            self.dragging = True
            self.support = None
            self.throw_velocity = None
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        screen = QApplication.screenAt(point) or self.current_screen()
        if screen is not None:
            self.screen_name = screen.name()
            corner = point - self.pointer_offset
            if self.options.floating:
                self.place_floating(corner, screen)
                self.follow_bubble()
                event.accept()
                return
            work = screen.availableGeometry()
            contact = self.contact_height()
            self.position = max(work.left(), min(corner.x(), max(work.left(), work.right() + 1 - self.width())))
            self.level = max(work.top() + contact, min(corner.y() + contact, work.bottom() + 1))
            self.fall_speed = 0.0
            self.move(round(self.position), round(self.level) - contact)
            self.follow_bubble()
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            click = self.pointer_start is not None and not self.dragging
            if self.dragging and self.options.shimeji_motion:
                point = event.globalPosition().toPoint()
                self.shimeji.sample_cursor(monotonic(), point.x(), point.y())
            self.finish_pointer(throw=True)
            if click:
                self.request("interact")
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def finish_pointer(self, *, throw=False):
        self.pointer_start = self.pointer_offset = None
        if self.dragging:
            self.dragging = False
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            now = monotonic()
            self.state.last_interaction = now
            self.throw_velocity = None
            self.shimeji.remainder = 0.0
            if self.options.floating:
                if self.primary is None:
                    self.settings.setValue("pet/floating_position", self.pos())
            elif throw and self.options.throw_on_release:
                velocity = self.drag_motion.release(now, unlimited=self.options.unlimited_throw)
                if self.options.shimeji_motion:
                    filtered = self.shimeji.launch_velocity()
                    # Quick flicks can end before the first 40 ms Shimeji sample.
                    if not self.options.unlimited_throw or velocity is None or velocity[1] >= 0:
                        velocity = filtered if any(filtered) else None
                self.throw_velocity = velocity
            if self.throw_velocity is not None and self.throw_velocity[0]:
                self.direction = 1 if self.throw_velocity[0] > 0 else -1
            self.platform_deadline = 0
            self.move_pet(0)
        self.drag_motion.reset()

    def keyPressEvent(self, event):
        if self.options.floating:
            event.ignore()
            return
        key = event.key()
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down) and self.pointer_start is None:
            if not event.isAutoRepeat():
                self.release_keys()
                self.request("relax" if key == Qt.Key.Key_Up else "sit")
            event.accept()
            return
        if key not in (Qt.Key.Key_Left, Qt.Key.Key_Right) or self.pointer_start is not None:
            super().keyPressEvent(event)
            return
        if not event.isAutoRepeat():
            now = monotonic()
            self.keys.add(key)
            self.direction = 1 if key == Qt.Key.Key_Right else -1
            self.state.request("move" if "move" in self.available else "relax", now, self.available)
            if self.clip != self.state.state:
                self.set_animation(self.state.state, now)
        event.accept()

    def keyReleaseEvent(self, event):
        key = event.key()
        if key not in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            super().keyReleaseEvent(event)
            return
        if not event.isAutoRepeat() and key in self.keys:
            if len(self.keys) == 1:
                self.release_keys()
            else:
                self.keys.discard(key)
        event.accept()

    def release_keys(self):
        if self.keys:
            self.keys.clear()
            self.state.request("relax", monotonic(), self.available)

    def focusOutEvent(self, event):
        self.release_keys()
        super().focusOutEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.open_main.emit()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        menu = QMenu(self.skin.label, self)
        menu.addSection(self.skin.label)
        for action, label in (("relax", "站立"), ("move", "行走"), ("run", "奔跑"), ("interact", "交互"),
                              ("sit", "坐下"), ("sleep", "睡觉"), ("special", "特殊动作")):
            item = menu.addAction(label)
            allowed = not self.options.floating or (self.options.floating_animated and action in ("relax", "interact"))
            item.setEnabled(allowed and (action == "relax" or (
                action in self.available and (action != "run" or self.options.run_enabled))))
            item.triggered.connect(lambda _, key=action: self.request(key))
        if self.options.floating and self.options.floating_animated and "interact" in self.available:
            menu.addAction("循环播放交互", lambda: self.request("interact", loop=True))
        menu.addSeparator()
        for floating, animated, label in ((False, False, "站立模式"), (True, False, "浮窗模式（静止）"),
                                         (True, True, "浮窗模式（动态）")):
            mode = menu.addAction(label)
            mode.setCheckable(True)
            mode.setChecked(self.options.floating == floating and (
                not floating or self.options.floating_animated == animated))
            mode.triggered.connect(lambda _, f=floating, a=animated:
                                   self.configure(replace(self.options, floating=f, floating_animated=a)))
        size_menu = QMenu("桌宠大小", menu)
        menu.addMenu(size_menu)
        for percent in sorted({50, 75, 100, 125, 150, 200, self.options.size_percent}):
            item = size_menu.addAction(f"{percent}%")
            item.setCheckable(True)
            item.setChecked(percent == self.options.size_percent)
            item.triggered.connect(lambda _, value=percent: self.configure(replace(self.options, size_percent=value)))
        menu.addSeparator()
        menu.addAction("桌宠设置…", self.open_settings.emit)
        theme = self.skin.theme_id
        menu.addAction("应用该桌宠对应的主题", lambda: self.apply_theme.emit(theme)).setEnabled(bool(theme))
        menu.addAction("设为主桌宠", self.promote.emit).setEnabled(self.primary is not None)
        menu.addAction("仅保留主桌宠", self.keep_primary.emit)
        menu.addAction("移除此桌宠", self.remove_requested.emit)
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(event.globalPos())
