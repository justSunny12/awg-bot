"""notify.py — «🔔 Уведомления»: тихие часы, пороги алертов хоста, аварии на e-mail. Выключенный тумблер убирает свои
вложенные строки. Аварии на e-mail без ящика агент не включает — вместо отказа вопрос «подключить ящик?»."""
from __future__ import annotations

from typing import Final

from awgbot.agent.gw.mon.model import TEMP_ALERT_C
from awgbot.agent.health.model import ALERTS_ON, THRESHOLD_CPU, THRESHOLD_DISK, THRESHOLD_RAM
from awgbot.agent.notify.eventq.model import QUIET_END, QUIET_ON, QUIET_START
from awgbot.agent.notify.mail.model import FALLBACK, NO_MAILBOX
from awgbot.bot import screens
from awgbot.bot.agent import Link
from awgbot.bot.handlers.admin.settings import common
from awgbot.bot.keyboards.settings import mailbox
from awgbot.bot.keyboards.settings import terms as kb
from awgbot.bot.settings import section, values
from awgbot.bot.settings.values import Values
from awgbot.render.settings import mailbox as mailbox_words
from awgbot.render.settings import notify as words
from awgbot.render.settings import terms

SEC: Final = kb.NOTIFY
HOURS: Final = ((QUIET_START, words.START, words.START_ASK), (QUIET_END, words.END, words.END_ASK))
THRESHOLDS: Final = ((THRESHOLD_CPU, words.CPU, words.CPU_ASK, words.PCT), (THRESHOLD_RAM, words.RAM, words.RAM_ASK, words.PCT),
                     (THRESHOLD_DISK, words.DISK, words.DISK_ASK, words.PCT))
# порог перегрева исполняет агент шлюза: тумблер алертов хоста его не выключает, без шлюзов строка ни о чём
OVERHEAT: Final = (TEMP_ALERT_C, words.TEMP, words.TEMP_ASK, words.CELSIUS)


async def _seen(link: Link) -> Values:
    return await values.read(link, QUIET_ON, ALERTS_ON, FALLBACK, *(h[0] for h in HOURS), *(t[0] for t in THRESHOLDS),
                             OVERHEAT[0])


def _parts(v: Values, gateways: bool) -> screens.Parts:
    rows = [(words.QUIET, kb.switch(SEC, QUIET_ON, v.on(QUIET_ON)))]
    if v.on(QUIET_ON):
        rows += [(label, kb.value(SEC, s, terms.hour(v.num(s)))) for s, label, _ in HOURS]
    rows.append((words.ALERTS, kb.switch(SEC, ALERTS_ON, v.on(ALERTS_ON))))
    if v.on(ALERTS_ON):
        rows += [(label, kb.value(SEC, s, f"{v.num(s)}{unit}")) for s, label, _, unit in THRESHOLDS]
    if gateways:
        rows.append((words.TEMP, kb.value(SEC, TEMP_ALERT_C, f"{v.num(TEMP_ALERT_C)}{words.CELSIUS}")))
    rows += [(terms.ALERTS_MAIL, kb.switch(SEC, FALLBACK, v.on(FALLBACK))), (terms.EVENTS, kb.door(kb.EVENTS, words.OPEN))]
    return terms.page(kb.path(), terms.NOTIFY, rows, words.NOTE), common.under(gateways)


def _no_mailbox() -> section.Blocks:
    return *mailbox_words.ask(mailbox_words.FOR_ALERTS), mailbox.answers(SEC)


section.declare(section.Section(
    SEC, kb.kind(SEC), _seen, _parts,
    toggles=(section.Toggle(QUIET_ON, words.QUIET), section.Toggle(ALERTS_ON, words.ALERTS),
             section.Toggle(FALLBACK, terms.ALERTS_MAIL, asks={NO_MAILBOX: _no_mailbox})),
    fields=(*(section.hour(s, label, title, section.stored(s)) for s, label, title in HOURS),
            *(section.number(s, label, title, unit, section.stored(s)) for s, label, title, unit in (*THRESHOLDS, OVERHEAT)))))
