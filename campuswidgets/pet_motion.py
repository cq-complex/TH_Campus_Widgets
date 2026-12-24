"""Contact-point physics for the desktop companion."""

from collections import deque
from dataclasses import dataclass
from math import ceil, hypot

GRAVITY = 1050.0
TERMINAL_SPEED = 1250.0
CONTACT_EPSILON = 1.0
DRAG_HISTORY = 0.12
MAX_THROW_X = 900.0
MAX_THROW_Y = 700.0
SHIMEJI_TICK = 0.04


class ShimejiMotion:
    """Use Shimeji's 40 ms cursor filter and drag/gravity recurrence."""

    def __init__(self):
        self.remainder = 0.0
        self.cursor = None
        self.velocity = (0, 0)

    def begin_drag(self, now, x, y):
        self.cursor = (now, x, y)
        self.velocity = (0, 0)
        self.remainder = 0.0

    def sample_cursor(self, now, x, y):
        last, old_x, old_y = self.cursor
        ticks = int((now - last + 1e-9) / SHIMEJI_TICK)
        if ticks <= 0:
            return
        vx, vy = self.velocity
        # A stalled UI must not retain a stale throw.
        for _ in range(min(ticks - 1, 16)):
            vx, vy = int(vx / 2), int(vy / 2)
        self.velocity = (int((vx + x - old_x) / 2), int((vy + y - old_y) / 2))
        self.cursor = (last + ticks * SHIMEJI_TICK, x, y)

    def launch_velocity(self):
        vx, vy = self.velocity
        return vx / SHIMEJI_TICK, vy / SHIMEJI_TICK

    def advance(self, x, y, vx, vy, elapsed, platforms, *, left, right, ceiling, floor):
        self.remainder += max(0.0, min(elapsed, 0.1))
        edges = sorted((*platforms, Platform(left, right + 1, floor)), key=lambda edge: edge.y)
        while self.remainder + 1e-9 >= SHIMEJI_TICK:
            self.remainder = max(0.0, self.remainder - SHIMEJI_TICK)
            x, y, vx, vy, landed = self.step(x, y, vx, vy, SHIMEJI_TICK, edges, left, right, ceiling, floor)
            if landed:
                self.remainder = 0.0
                return x, y, vx, vy, True
        return x, y, vx, vy, False

    def display_position(self, x, y, vx, vy, platforms, *, left, right, ceiling, floor):
        """Draw between fixed ticks without advancing the simulation or crossing a surface."""
        if not self.remainder:
            return x, y
        edges = sorted((*platforms, Platform(left, right + 1, floor)), key=lambda edge: edge.y)
        result = self.step(x, y, vx, vy, self.remainder, edges, left, right, ceiling, floor)
        return result[:2]

    @staticmethod
    def step(x, y, vx, vy, elapsed, edges, left, right, ceiling, floor):
        vx *= 0.95
        vy = 0.9 * vy + 2 / SHIMEJI_TICK
        dx, dy = vx * elapsed, vy * elapsed
        landing = landing_point(x, y, dx, dy, edges, left, right)
        if landing is not None:
            return *landing, 0.0, 0.0, True
        next_x = x + dx
        x = max(left, min(right, next_x))
        ceiling = min(ceiling, floor)
        y = max(ceiling, y + dy)
        if y > floor or y == floor and vy >= 0:
            return x, floor, 0.0, 0.0, True
        return x, y, vx if x == next_x else 0.0, vy if dy >= 0 or y > ceiling else 0.0, False


class DragMotion:
    """Estimate release velocity from the last few pointer positions."""

    def __init__(self):
        self.samples = deque(maxlen=16)

    def reset(self):
        self.samples.clear()

    def record(self, now, x, y):
        if self.samples and (x, y) == self.samples[-1][1:]:
            return
        self.samples.append((now, x, y))
        while len(self.samples) > 2 and now - self.samples[0][0] > DRAG_HISTORY:
            self.samples.popleft()

    def release(self, now, *, unlimited=False):
        if len(self.samples) < 2:
            return None
        first, x1, y1 = self.samples[0]
        last, x2, y2 = self.samples[-1]
        span, idle = last - first, now - last
        if not 0.012 <= span <= 2 * DRAG_HISTORY or idle >= DRAG_HISTORY:
            return None
        carry = min(1.0, (DRAG_HISTORY - idle) / 0.09)
        vx, vy = (x2 - x1) * carry / span, (y2 - y1) * carry / span
        if hypot(vx, vy) < 45:
            return None
        if unlimited:
            return vx, vy
        return min(MAX_THROW_X, max(-MAX_THROW_X, vx)), min(MAX_THROW_Y, max(-MAX_THROW_Y, vy))


@dataclass(frozen=True)
class Platform:
    left: float
    right: float
    y: float
    window: int | None = None
    origin: float = 0.0

    def contains(self, x):
        return self.left <= x < self.right


def window_platforms(rectangles, screen, ratio, top, floor):
    """Convert native rectangles in front-to-back Z order into visible top edges."""
    if ratio <= 0:
        return ()
    result = []
    foreground = []
    origin_x, origin_y, logical_width, _ = screen
    for x1, y1, x2, y2, *identity in rectangles:
        frame_left = origin_x + (x1 - origin_x) / ratio
        left = max(origin_x, frame_left)
        right = min(origin_x + logical_width, origin_x + (x2 - origin_x) / ratio)
        y = origin_y + (y1 - origin_y) / ratio
        bottom = origin_y + (y2 - origin_y) / ratio
        if left >= right or bottom <= origin_y or y >= floor:
            continue
        if top <= y:
            visible = [(left, right)]
            for cover_left, cover_top, cover_right, cover_bottom in foreground:
                if cover_top <= y < cover_bottom:
                    visible = [(a, b) for start, end in visible
                               for a, b in ((start, min(end, cover_left)), (max(start, cover_right), end))
                               if a < b]
            window = identity[0] if identity else None
            result.extend(Platform(a, b, y, window, frame_left if window is not None else 0.0)
                          for a, b in visible if b - a >= 8)
        foreground.append((left, y, right, bottom))
    return tuple(result)


def resolve_overlay(old_x, old_y, x, y, obstacle, width, height, contact, low, high, ceiling, floor):
    """Resolve a desktop obstacle in left-edge and foot-anchor coordinates."""
    left, top, w, h = obstacle
    left -= width
    right = left + width + w
    top -= height - contact
    bottom = top + height + h
    if old_y <= top < y:
        at_top = old_x + (x - old_x) * (top - old_y) / (y - old_y)
        if left < at_top < right:
            return at_top, top, False, "top"
    if y < bottom <= old_y:
        at_bottom = old_x + (x - old_x) * (bottom - old_y) / (y - old_y)
        if left < at_bottom < right:
            return at_bottom, bottom, False, "bottom"
    for side in (left, right):
        if (old_x <= left < x and side == left) or (x < right <= old_x and side == right):
            at_side = old_y + (y - old_y) * (side - old_x) / (x - old_x)
            if top < at_side < bottom:
                return side, y, True, None
    if not (left < x < right and top < y < bottom):
        return x, y, False, None
    # A manual drop can start inside the region. Pick the closest reachable edge.
    escapes = [(left, y, True, None, low <= left <= high),
               (right, y, True, None, low <= right <= high),
               (x, top, False, "top", ceiling <= top <= floor),
               (x, bottom, False, "bottom", ceiling <= bottom <= floor)]
    reachable = [item for item in escapes if item[-1]]
    if reachable:
        return min(reachable, key=lambda item: abs(item[0] - x) + abs(item[1] - y))[:4]
    return x, y, False, None


def follow_platform(support, x, platforms):
    """Keep the contact point at the same offset on the same window."""
    if support is None or support.window is None:
        return None
    for edge in platforms:
        if edge.window == support.window:
            moved_x = x + edge.origin - support.origin
            if edge.contains(moved_x):
                return moved_x, edge.y
    return None


def fall_step(y, speed, x, elapsed, platforms, floor):
    if y >= floor:
        return floor, 0.0
    elapsed = max(0.0, min(elapsed, 0.1))
    speed_after = min(TERMINAL_SPEED, speed + GRAVITY * elapsed)
    destination = min(floor, y + (speed + speed_after) * elapsed / 2)
    contact = min((edge.y for edge in platforms if edge.contains(x)
                   and y - CONTACT_EPSILON <= edge.y <= destination),
                  default=floor)
    if destination >= contact:
        return contact, 0.0
    return destination, speed_after


def landing_point(x, y, dx, dy, edges, left, right):
    if dy < 0:
        return None
    for edge in edges:
        if y - CONTACT_EPSILON <= edge.y <= y + dy:
            fraction = max(0.0, (edge.y - y) / dy) if dy else 0.0
            landing_x = max(left, min(right, x + dx * fraction))
            if edge.contains(landing_x):
                return landing_x, edge.y
    return None


def projectile_step(x, y, vx, vy, elapsed, platforms, *, left, right, ceiling, floor):
    """Advance a thrown contact point and sweep downward through supporting edges."""
    elapsed = max(0.0, min(elapsed, 0.1))
    steps = max(1, ceil(elapsed / 0.01))
    dt = elapsed / steps
    y = min(y, floor)
    ceiling = min(ceiling, floor)
    edges = sorted((*platforms, Platform(left, right + 1, floor)), key=lambda edge: edge.y)
    for _ in range(steps):
        end_vy = min(TERMINAL_SPEED, vy + GRAVITY * dt)
        next_y = y + (vy + end_vy) * dt / 2
        landing = landing_point(x, y, vx * dt, next_y - y, edges, left, right) if end_vy >= 0 else None
        if landing is not None:
            return *landing, 0.0, 0.0, True
        next_x = x + vx * dt
        x = max(left, min(right, next_x))
        if x != next_x:
            vx = 0.0
        y = max(ceiling, next_y)
        vy = 0.0 if next_y < ceiling else end_vy
    return x, y, vx, vy, False
