"""Scheduling and animation state for the desktop companion."""

from dataclasses import asdict, dataclass
from random import Random

RUN_FACTOR = 2.0
TURN_PAUSE = 0.9
LOCOMOTION = ("move", "run")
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
    unlimited_throw: bool = False
    shimeji_motion: bool = False
    follow_window: bool = True
    run_enabled: bool = False
    shimeji_actions: bool = False
    floating: bool = False
    floating_animated: bool = False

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
        self.target_fraction = None
        self.sit_at_target = False
        self.deadline = now + self.rng.uniform(8, 16)
        self.manual_sleep = False
        self.manual_action = False
        self.turn_stage = None
        self.facing = None

    def idle(self, now):
        self.turn_stage = self.facing = None
        self.state = "relax"
        self.target_fraction = None
        self.sit_at_target = False
        self.deadline = now + self.rng.uniform(8, 16)
        self.manual_sleep = False
        self.manual_action = False

    def begin(self, action, now, *, manual=False):
        self.turn_stage = self.facing = None
        self.state = action
        self.target_fraction = None
        self.sit_at_target = False
        self.manual_action = manual
        self.manual_sleep = manual and action == "sleep"
        if action in LOCOMOTION:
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

    def arrive(self, now, options, available, *, inward=None):
        if not options.shimeji_actions or self.state not in LOCOMOTION or self.manual_action:
            return False
        if self.sit_at_target and options.auto_sit and "sit" in available:
            if inward is None:
                inward = 1 if (self.target_fraction or 0) < .5 else -1
            self.idle(now)
            self.turn_stage = ("before", inward)
            self.deadline = now + TURN_PAUSE
            return True
        return False

    def tick(self, now, sleeping_hours, options, available, *, grounded=True):
        if self.state in ONE_SHOTS:
            return
        if self.turn_stage is not None:
            stage, inward = self.turn_stage
            if not grounded or not options.shimeji_actions or not options.auto_sit or "sit" not in available:
                self.idle(now)
            elif now >= self.deadline:
                if stage == "before":
                    self.facing = inward
                    self.turn_stage = ("after", inward)
                    self.deadline = now + TURN_PAUSE
                else:
                    self.begin("sit", now)
            return
        sleeping = options.auto_sleep and sleeping_hours and "sleep" in available
        if self.state == "sleep":
            if not self.manual_sleep and not sleeping:
                self.idle(now)
            return
        if sleeping and now - self.last_interaction >= options.sleep_idle:
            self.begin("sleep", now)
            return
        if self.state == "run" and not options.run_enabled:
            self.idle(now)
        elif self.state in LOCOMOTION and not (self.manual_action or options.auto_walk):
            self.idle(now)
        elif self.state == "sit" and not (self.manual_action or options.auto_sit):
            self.idle(now)
        elif now >= self.deadline:
            if self.state != "relax":
                if grounded and self.arrive(now, options, available):
                    return
                self.idle(now)
                return
            if options.shimeji_actions and not grounded:
                return
            choices = [(action, weight) for action, enabled, weight in (
                ("move", options.auto_walk, 100), ("run", options.auto_walk and options.run_enabled, 100),
                ("sit", options.auto_sit, 200), ("special", options.auto_special and now >= self.next_special, 50),
            ) if enabled and action in available]
            if options.shimeji_actions:
                choices.append(("relax", 200))
            if choices:
                actions, weights = zip(*choices)
                action = self.rng.choices(actions, weights=weights)[0] if options.shimeji_actions else self.rng.choice(actions)
                if action == "relax":
                    self.idle(now)
                else:
                    self.begin(action, now)
                    if options.shimeji_actions and action in LOCOMOTION:
                        self.deadline = now + 90
                        self.sit_at_target = options.auto_sit and "sit" in available and self.rng.random() < .5
                        self.target_fraction = self.rng.choice((.06, .94)) if self.sit_at_target else self.rng.uniform(.05, .95)
            else:
                self.idle(now)
