from datetime import datetime, time, timedelta

EARLY_BEDTIME_CUTOFF = time(6)


def bedtime_schedule_day(now):
    if now.time() < EARLY_BEDTIME_CUTOFF:
        return now.date(), "today"
    return now.date() + timedelta(days=1), "tomorrow"


def next_bedtime(now, bedtime):
    today = datetime.combine(now.date(), bedtime)
    return today if now < today else today + timedelta(days=1)


def pending_wake_greeting(now, bedtime, wake_time):
    wake = datetime.combine(now.date(), wake_time)
    if wake <= now < min(next_bedtime(wake, bedtime), wake + timedelta(hours=3)):
        return wake
    return None


def pending_bedtime_reminder(now, bedtime, lead):
    target = next_bedtime(now, bedtime)
    if lead:
        return target if target - timedelta(seconds=lead) <= now else None
    previous = target - timedelta(days=1)
    return previous if now - previous < timedelta(minutes=1) else None
