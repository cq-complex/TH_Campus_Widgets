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

    def release(self, now):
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
        return min(MAX_THROW_X, max(-MAX_THROW_X, vx)), min(MAX_THROW_Y, max(-MAX_THROW_Y, vy))


@dataclass(frozen=True)
class Platform:
    left: float
    right: float
    y: float

    def contains(self, x):
        return self.left <= x < self.right


def window_platforms(rectangles, screen, ratio, top, floor):
    """Convert native rectangles in front-to-back Z order into visible top edges."""
    if ratio <= 0:
        return ()
    result = []
    foreground = []
    origin_x, origin_y, logical_width, _ = screen
    for x1, y1, x2, y2 in rectangles:
        left = max(origin_x, origin_x + (x1 - origin_x) / ratio)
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
            result.extend(Platform(a, b, y) for a, b in visible if b - a >= 8)
        foreground.append((left, y, right, bottom))
    return tuple(result)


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
        if next_y >= y and end_vy >= 0:
            for edge in edges:
                if not y - CONTACT_EPSILON <= edge.y <= next_y:
                    continue
                fraction = max(0.0, (edge.y - y) / (next_y - y)) if next_y > y else 0.0
                landing_x = max(left, min(right, x + vx * dt * fraction))
                if edge.contains(landing_x):
                    return landing_x, edge.y, 0.0, 0.0, True
        next_x = x + vx * dt
        x = max(left, min(right, next_x))
        if x != next_x:
            vx = 0.0
        y = max(ceiling, next_y)
        vy = 0.0 if next_y < ceiling else end_vy
    return x, y, vx, vy, False
