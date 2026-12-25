"""monitor.py — «🩺 Мониторинг»: частота опроса, сколько плохих замеров до алерта, порог простоя AWG и его звук."""
from __future__ import annotations

from typing import Final

from awgbot.agent.health.model import ALERT_STREAK
from awgbot.agent.peers.model import DOWN_ALERT_LOUD, DOWN_ALERT_MINUTES
from awgbot.agent.settings.model import MONITOR_MINUTES
from awgbot.bot import screens
from awgbot.bot.agent import Link
from awgbot.bot.handlers.admin.settings import common
from awgbot.bot.keyboards.settings import terms as kb
from awgbot.bot.settings import section, values
from awgbot.bot.settings.values import Values
from awgbot.render.settings import monitor as words
from awgbot.render.settings import terms

SEC: Final = kb.MONITOR


async def _seen(link: Link) -> Values:
    return await values.read(link, MONITOR_MINUTES, ALERT_STREAK, DOWN_ALERT_MINUTES, DOWN_ALERT_LOUD)


def _parts(v: Values, gateways: bool) -> screens.Parts:
    rows = [(words.POLL, kb.value(SEC, MONITOR_MINUTES, terms.every(v.num(MONITOR_MINUTES)))),
            (words.STREAK, kb.value(SEC, ALERT_STREAK, words.streak(v.num(ALERT_STREAK)))),
            (words.OUTAGE, kb.value(SEC, DOWN_ALERT_MINUTES, words.outage(v.num(DOWN_ALERT_MINUTES)))),
            (words.LOUD, kb.switch(SEC, DOWN_ALERT_LOUD, v.on(DOWN_ALERT_LOUD)))]
    return terms.page(kb.path(), terms.MONITOR, rows, words.NOTE), common.under(gateways)


section.declare(section.Section(
    SEC, kb.kind(SEC), _seen, _parts, toggles=(section.Toggle(DOWN_ALERT_LOUD, words.LOUD, words.LOUD_SAID),),
    fields=(section.number(MONITOR_MINUTES, words.POLL, words.POLL_ASK, words.MINUTES, section.stored(MONITOR_MINUTES)),
            section.number(ALERT_STREAK, words.STREAK, words.STREAK_ASK, "", section.stored(ALERT_STREAK)),
            section.number(DOWN_ALERT_MINUTES, words.OUTAGE, words.OUTAGE_ASK, words.MINUTES,
                           section.stored(DOWN_ALERT_MINUTES)))))
