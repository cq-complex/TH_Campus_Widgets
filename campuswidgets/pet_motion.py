"""Contact-point physics for the desktop companion."""

from dataclasses import dataclass

GRAVITY = 1050.0
TERMINAL_SPEED = 1250.0
CONTACT_EPSILON = 1.0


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
