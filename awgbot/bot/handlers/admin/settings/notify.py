"""notify.py — «🔔 Уведомления»: тихие часы, пороги алертов хоста, аварии на e-mail. Выключенный тумблер убирает свои
вложенные строки. Аварии на e-mail без ящика агент не включает — вместо отказа вопрос «подключить ящик?»."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from awgbot.agent.gw.mon.model import TEMP_ALERT_C
from awgbot.agent.health.model import ALERTS_ON, THRESHOLD_CPU, THRESHOLD_DISK, THRESHOLD_RAM
from awgbot.agent.notify.eventq.model import QUIET_END, QUIET_ON, QUIET_START
from awgbot.agent.notify.mail.model import FALLBACK, NO_MAILBOX
from awgbot.agent.settings.model import Setting
from awgbot.agent.slots import api as slots_api
from awgbot.bot import screens
from awgbot.bot.agent import Link
from awgbot.bot.handlers.admin.settings import common
from awgbot.bot.keyboards.settings import mailbox
from awgbot.bot.keyboards.settings import terms as kb
from awgbot.bot.reads import batch_ok
from awgbot.bot.settings import section, values
from awgbot.bot.settings.values import Values
from awgbot.render.settings import mailbox as mailbox_words
from awgbot.render.settings import notify as words
from awgbot.render.settings import terms

SEC: Final = kb.NOTIFY
HOURS: Final = ((QUIET_START, words.START, words.START_ASK), (QUIET_END, words.END, words.END_ASK))
# порог перегрева — для шлюзов: пока не подключён ни один, строки нет; тумблер алертов хоста — общий, шлюзам его передаёт сервер
THRESHOLDS: Final = ((THRESHOLD_CPU, words.CPU, words.CPU_ASK, words.PCT), (TEMP_ALERT_C, words.TEMP, words.TEMP_ASK, words.CELSIUS),
                     (THRESHOLD_RAM, words.RAM, words.RAM_ASK, words.PCT), (THRESHOLD_DISK, words.DISK, words.DISK_ASK, words.PCT))


@dataclass(frozen=True)
class Seen:
    """`slots` — подключён ли шлюз: вкладка «🛰» бывает и без него, а перегреваться без него нечему."""
    v: Values
    slots: bool


async def _seen(link: Link) -> Seen:
    got, slots = batch_ok(await link.batch(
        values.call(link, QUIET_ON, ALERTS_ON, FALLBACK, *(h[0] for h in HOURS), *(t[0] for t in THRESHOLDS)),
        link.of(slots_api.Api, "slots").list.call()), "")
    return Seen(Values(got), bool(slots))


def _now(s: Setting[int]) -> Callable[[Seen], int]:
    return lambda seen: seen.v.num(s)


def _parts(seen: Seen, gateways: bool) -> screens.Parts:
    v = seen.v
    rows = [(words.QUIET, kb.switch(SEC, QUIET_ON, v.on(QUIET_ON)))]
    if v.on(QUIET_ON):
        rows += [(label, kb.value(SEC, s, terms.hour(v.num(s)))) for s, label, _ in HOURS]
    rows.append((words.ALERTS, kb.switch(SEC, ALERTS_ON, v.on(ALERTS_ON))))
    if v.on(ALERTS_ON):
        rows += [(label, kb.value(SEC, s, f"{v.num(s)}{unit}")) for s, label, _, unit in THRESHOLDS
                 if seen.slots or s is not TEMP_ALERT_C]
    rows += [(terms.ALERTS_MAIL, kb.switch(SEC, FALLBACK, v.on(FALLBACK))), (terms.EVENTS, kb.door(kb.EVENTS, words.OPEN))]
    return terms.page(kb.path(), terms.NOTIFY, rows, words.NOTE), common.under(gateways)


def _no_mailbox() -> section.Blocks:
    return *mailbox_words.ask(mailbox_words.FOR_ALERTS), mailbox.answers(SEC)


section.declare(section.Section(
    SEC, kb.kind(SEC), _seen, _parts,
    toggles=(section.Toggle(QUIET_ON, words.QUIET), section.Toggle(ALERTS_ON, words.ALERTS),
             section.Toggle(FALLBACK, terms.ALERTS_MAIL, asks={NO_MAILBOX: _no_mailbox})),
    fields=(*(section.hour(s, label, title, _now(s)) for s, label, title in HOURS),
            *(section.number(s, label, title, unit, _now(s)) for s, label, title, unit in THRESHOLDS))))
