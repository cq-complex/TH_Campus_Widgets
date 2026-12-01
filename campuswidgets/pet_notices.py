"""Translate reminder dispatch and recent timetable boundaries into companion cues."""

from datetime import datetime, time, timedelta

from .timetable import week_number

RECENT = timedelta(seconds=3)


def cue_values(name, moment, location=""):
    return dict(name=name, time=moment.strftime("%H:%M"), place=f" · {location}" if location else "")


class PetNoticeClock:
    def __init__(self):
        self.seen = set()
        self.last_prune = None

    def mark(self, cue, uid, moment):
        key = (cue, uid, moment)
        if key in self.seen:
            return False
        self.seen.add(key)
        return True

    def event_cues(self, now, reminders, countdowns, threshold_for):
        pending = {(row["id"], row["due"]): row for row in reminders}
        for row in countdowns:
            moment = datetime.fromisoformat(row["due"])
            lead = threshold_for(row)
            key = (row["id"], row["due"])
            remaining = moment - now
            threshold = timedelta(seconds=lead)
            if (timedelta(0) < remaining <= threshold
                    and self.mark("event_urgent", row["id"], moment)):
                pending.pop(key, None)
                yield "event_urgent", cue_values(row["name"], moment, row.get("location"))
        for row in pending.values():
            yield "event_reminder", cue_values(row["name"], datetime.fromisoformat(row["due"]), row.get("location"))

    def course_cues(self, now, table, term, legacy_courses, leads):
        if self.last_prune != now.date():
            self.last_prune = now.date()
            keep_after = now - timedelta(days=2)
            self.seen = {record for record in self.seen if record[2] >= keep_after}
        by_date = {}
        for cue, time_key, seconds in (
            ("course_before", "start", leads["start"]),
            ("course_start", "start", 0),
            ("course_ending", "end", leads["end"]),
            ("course_end", "end", 0),
        ):
            if cue in ("course_before", "course_ending") and seconds <= 0:
                continue
            lead = timedelta(seconds=seconds)
            through = now + lead
            days = [(through - RECENT).date(), through.date()]
            if cue == "course_ending":
                days.extend(((now - RECENT).date(), now.date()))
            for day in dict.fromkeys(days):
                if day not in by_date:
                    by_date[day] = (table.day_courses(term, week_number(term, day), day.weekday()) if term
                                    else legacy_courses(day.weekday()))
                for row in by_date[day]:
                    target = datetime.combine(day, time.fromisoformat(row[time_key]))
                    cue_at = target - lead
                    if cue == "course_ending":
                        started = datetime.combine(day, time.fromisoformat(row["start"]))
                        cue_at = max(cue_at, started + timedelta(seconds=5))
                    if (now - RECENT < cue_at <= now and (not seconds or now < target)
                            and self.mark(cue, row["id"], target)):
                        yield cue, cue_values(row["name"], target, row.get("room"))
