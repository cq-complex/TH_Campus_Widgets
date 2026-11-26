from calendar import monthrange
from dataclasses import dataclass
from datetime import timedelta

RETENTION_FIELDS = (("months", "月", 1200), ("days", "日", 36500), ("hours", "时", 23),
                    ("minutes", "分", 59), ("seconds", "秒", 59))


@dataclass(frozen=True)
class Retention:
    months: int = 0
    days: int = 30
    hours: int = 0
    minutes: int = 0
    seconds: int = 0

    def expires(self, deleted):
        if self.months:
            year, month = divmod(deleted.year * 12 + deleted.month - 1 + self.months, 12)
            month += 1
            deleted = deleted.replace(year=year, month=month, day=min(deleted.day, monthrange(year, month)[1]))
        return deleted + timedelta(days=self.days, hours=self.hours, minutes=self.minutes, seconds=self.seconds)
