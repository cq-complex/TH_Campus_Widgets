"""Read-only balance and subscription queries. Keys live in the process environment."""
from decimal import Decimal
from functools import lru_cache
from math import ceil
import json
import os
import re
from datetime import datetime, timedelta, timezone

from PySide6.QtCore import QObject, Signal, QUrl
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkReply

from .credentials import credential
from .quota import QuotaWindow

BEIJING = timezone(timedelta(hours=8))
HOLIDAYS = {
    2026: ((101, 103), (215, 223), (404, 406), (501, 505), (619, 621), (925, 927), (1001, 1007)),
    2027: ((101, 103), (205, 213), (403, 405), (501, 505), (609, 609), (915, 915), (1001, 1007)),
}


def tariff(now):
    local = now.astimezone(BEIJING)
    day = local.month * 100 + local.day
    holiday = any(a <= day <= b for a, b in HOLIDAYS.get(local.year, ()))
    peak = local.weekday() < 5 and not holiday and (9 <= local.hour < 12 or 14 <= local.hour < 18)
    label = '高峰' if peak else '空闲（谷）'
    if local.year not in HOLIDAYS:
        label += '（未核对节假日）'
    return peak, (f'北京时间 {local:%H:%M} · {label}\n工作日（周一至五，节假日除外）'
                  ' 09:00–12:00、14:00–18:00 高峰，其余时段模型半价')


@lru_cache(maxsize=16)
def _boundaries(day):
    # Look through weekends and contiguous holidays in both directions.
    result = []
    for offset in range(-15, 16):
        morning = datetime.combine(day + timedelta(days=offset), datetime.min.time(), BEIJING)
        if tariff(morning.replace(hour=9))[0]:
            result.extend(morning.replace(hour=h) for h in (9, 12, 14, 18))
    return tuple(result)


def tariff_clock(now, lead, fun=False):
    local = now.astimezone(BEIJING)
    edges = _boundaries(local.date())
    start = next(t for t in reversed(edges) if t <= local)
    end = next(t for t in edges if t > local)
    peak = tariff(local)[0]
    remaining = ceil((end - local).total_seconds())
    total = int((end - start).total_seconds())
    advance = remaining <= lead
    names = ("梁文谷", "梁文峰") if fun else ("低谷时段", "高峰时段")
    return dict(current=names[peak], following=names[not peak], peak=peak, advance=advance,
                remaining=remaining, total=min(lead, total) if advance else total,
                until=end.strftime("%m-%d %H:%M"))


def balance_progress(amount, limit_fen):
    if amount is None or not limit_fen:
        return None
    fen = Decimal(amount) * 100
    if fen >= limit_fen:
        return None
    return int(max(fen, 0) * 10000 / limit_fen)


def parse_balance(payload):
    rows = []
    for item in payload['balance_infos']:
        currency = item['currency']
        amounts = [item[k] for k in ('total_balance', 'topped_up_balance', 'granted_balance')]
        if currency not in ('CNY', 'USD') or not all(re.fullmatch(r'-?\d+(?:\.\d+)?', v) for v in amounts):
            raise ValueError
        rows.append(f'余额 {amounts[0]} {currency} · 充值 {amounts[1]} · 赠金 {amounts[2]}')
    if not rows or type(payload['is_available']) is not bool:
        raise ValueError
    if not payload['is_available']:
        rows.append('账户余额暂不可用')
    return '\n'.join(rows)


def parse_plan(payload):
    if payload.get('success') is False:
        raise ValueError
    windows = {}
    for row in payload['data']['limits']:
        if row.get('type') != 'TOKENS_LIMIT':
            continue
        if row['unit'] == 3 and row['number'] == 5:
            label = '5 小时'
        elif row['unit'] == 6:
            label = '每周'
        else:
            continue
        used = float(row['percentage'])
        if not 0 <= used <= 100:
            raise ValueError
        stamp = float(row.get('nextResetTime') or 0)
        reset = datetime.fromtimestamp(stamp / 1000 if stamp > 1e11 else stamp) if stamp > 0 else None
        windows[label] = QuotaWindow(label, 100 - used, reset, provider="ZCode")
    if not windows:
        raise ValueError
    return tuple(windows.values())


class PlanReader(QObject):
    changed = Signal()
    endpoint = 'https://open.bigmodel.cn/api/monitor/usage/quota/limit'
    variable = 'ZHIPUAI_API_KEY'
    prefix = ''
    restricted = False

    def __init__(self, parent=None):
        super().__init__(parent)
        self.manager = QNetworkAccessManager(self)
        self.reply = None
        self.clear()

    @property
    def pending(self):
        return self.reply is not None

    def cancel(self):
        self.status = ''
        reply, self.reply = self.reply, None
        if reply is not None:
            reply.abort()

    def clear(self):
        self.cancel()
        self.windows = ()
        self.amounts = {}
        self.balance = self.status = ''
        self.updated = None

    def refresh(self, configured='', *, automatic=False):
        if self.pending:
            return
        self.automatic = automatic
        key = os.getenv(self.variable, '').strip() or credential(self.variable)
        if not key or not key.isascii() or not key.isprintable():
            self.status = f'请在小部件设置中配置密钥或设置 {self.variable}。'
            self.changed.emit()
            return
        request = QNetworkRequest(QUrl(self.endpoint))
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        request.setTransferTimeout(15000)
        request.setRawHeader(b'Authorization', (self.prefix + key).encode('ascii'))
        self.reply = self.manager.get(request)
        self.reply.finished.connect(self.finished)
        self.status = '正在查询…'
        self.changed.emit()

    def finished(self):
        reply = self.sender()
        reply.deleteLater()
        if reply is not self.reply:
            return
        self.reply = None
        code = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        if code != 200 or reply.error() != QNetworkReply.NetworkError.NoError:
            self.status = f'查询失败（{code or "网络异常"}），请检查网络和密钥。'
        else:
            try:
                self.accept_data(json.loads(bytes(reply.readAll())))
                self.updated = datetime.now()
                self.status = ''
            except (ValueError, TypeError, AttributeError, KeyError, OSError, OverflowError):
                self.status = '未获取有效额度，请核对账户与套餐。'
        self.changed.emit()

    def accept_data(self, payload):
        self.windows = parse_plan(payload)


class BalanceReader(PlanReader):
    endpoint = 'https://api.deepseek.com/user/balance'
    variable = 'DEEPSEEK_API_KEY'
    prefix = 'Bearer '

    def accept_data(self, payload):
        self.balance = parse_balance(payload)
        self.amounts = {row["currency"]: row["total_balance"] for row in payload["balance_infos"]}
