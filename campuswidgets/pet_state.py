"""Scheduling and animation state for the desktop companion."""

from dataclasses import asdict, dataclass
from random import Random

ONE_SHOTS = frozenset(("interact", "special"))
MAX_IDLE_SECONDS = 24 * 3600
MIN_PET_SIZE = 50
MAX_PET_SIZE = 200


def pet_size_percent(value):
    return min(MAX_PET_SIZE, max(MIN_PET_SIZE, value))


@dataclass(frozen=True)
class PetOptions:
    enabled: bool = False
    skin_id: str = ""
    auto_walk: bool = False
    auto_special: bool = False
    auto_sit: bool = False
    auto_sleep: bool = True
    sleep_idle: int = 600
    size_percent: int = 100
    bubbles: bool = True
    throw_on_release: bool = True
    shimeji_motion: bool = False
    follow_window: bool = True

    @classmethod
    def load(cls, settings):
        values = {key: settings.value(f"pet/{key}", value, type=type(value))
                  for key, value in asdict(cls()).items()}
        values["sleep_idle"] = min(MAX_IDLE_SECONDS, max(0, values["sleep_idle"]))
        values["size_percent"] = pet_size_percent(values["size_percent"])
        return cls(**values)

    def save(self, settings):
        for key, value in asdict(self).items():
            settings.setValue(f"pet/{key}", value)


def in_sleep_period(clock, bedtime, wake):
    if bedtime < wake:
        return bedtime <= clock < wake
    return bedtime > wake and (clock >= bedtime or clock < wake)


def walk_step(position, direction, distance, left, right):
    if right <= left:
        return float(left), direction
    span = right - left
    phase = (position - left if direction > 0 else 2 * span - (position - left)) + distance
    offset = phase % (2 * span)
    if offset < span:
        return left + offset, 1
    return left + 2 * span - offset, -1


class PetState:
    def __init__(self, now, rng=None):
        self.rng = rng if rng is not None else Random()
        self.last_interaction = now
        self.next_special = now + self.rng.uniform(70, 150)
        self.state = "relax"
        self.deadline = now + self.rng.uniform(8, 16)
        self.manual_sleep = False
        self.manual_action = False

    def idle(self, now):
        self.state = "relax"
        self.deadline = now + self.rng.uniform(8, 16)
        self.manual_sleep = False
        self.manual_action = False

    def begin(self, action, now, *, manual=False):
        self.state = action
        self.manual_action = manual
        self.manual_sleep = manual and action == "sleep"
        if action == "move":
            self.deadline = now + self.rng.uniform(6, 12)
        elif action == "sit":
            self.deadline = now + self.rng.uniform(12, 24)
        elif action == "special":
            self.next_special = now + self.rng.uniform(70, 150)

    def request(self, action, now, available):
        self.last_interaction = now
        if action == "relax":
            self.idle(now)
            return True
        if action not in available:
            if self.state == "sleep":
                self.idle(now)
            return False
        if action == self.state and action in ONE_SHOTS:
            return False
        self.begin(action, now, manual=True)
        return True

    def animation_ended(self, now):
        if self.state in ONE_SHOTS:
            self.idle(now)

    def tick(self, now, sleeping_hours, options, available):
        if self.state in ONE_SHOTS:
            return
        sleeping = options.auto_sleep and sleeping_hours and "sleep" in available
        if self.state == "sleep":
            if not self.manual_sleep and not sleeping:
                self.idle(now)
            return
        if sleeping and now - self.last_interaction >= options.sleep_idle:
            self.begin("sleep", now)
            return
        if self.state == "move" and not (self.manual_action or options.auto_walk):
            self.idle(now)
        elif self.state == "sit" and not (self.manual_action or options.auto_sit):
            self.idle(now)
        elif now >= self.deadline:
            if self.state != "relax":
                self.idle(now)
                return
            choices = [action for action, enabled in (
                ("move", options.auto_walk), ("sit", options.auto_sit),
                ("special", options.auto_special and now >= self.next_special),
            ) if enabled and action in available]
            if choices:
                self.begin(self.rng.choice(choices), now)
            else:
                self.idle(now)
