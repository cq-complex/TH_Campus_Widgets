from datetime import datetime, timedelta


def next_bedtime(now, bedtime):
    today = datetime.combine(now.date(), bedtime)
    return today if now < today else today + timedelta(days=1)


def pending_bedtime_reminder(now, bedtime, lead):
    target = next_bedtime(now, bedtime)
    if lead:
        return target if target - timedelta(seconds=lead) <= now else None
    previous = target - timedelta(days=1)
    return previous if now - previous < timedelta(minutes=1) else None
