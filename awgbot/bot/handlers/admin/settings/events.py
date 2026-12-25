"""events.py — «👥 События профилей»: о чём из жизни профилей сообщать администратору. Одно касание — одно событие."""
from __future__ import annotations

from typing import Final

from awgbot.agent.people.model import TELL_ACTIVATION
from awgbot.agent.subscription.model import TELL_GRACE
from awgbot.agent.traffic.model import TELL_BONUS, TELL_OVER
from awgbot.bot import screens
from awgbot.bot.agent import Link
from awgbot.bot.handlers.admin.settings import common
from awgbot.bot.keyboards.settings import terms as kb
from awgbot.bot.settings import section, values
from awgbot.bot.settings.values import Values
from awgbot.render.settings import events as words
from awgbot.render.settings import terms

SEC: Final = kb.EVENTS
TOLD: Final = ((TELL_ACTIVATION, words.ACTIVATION), (TELL_GRACE, words.GRACE), (TELL_OVER, words.OVER), (TELL_BONUS, words.BONUS))


async def _seen(link: Link) -> Values:
    return await values.read(link, *(s for s, _ in TOLD))


def _parts(v: Values, gateways: bool) -> screens.Parts:
    rows = [(label, kb.switch(SEC, s, v.on(s))) for s, label in TOLD]
    return (terms.page(kb.path((kb.NOTIFY, terms.NOTIFY)), terms.EVENTS, rows, words.NOTE, lead=words.LEAD),
            common.under(gateways))


section.declare(section.Section(SEC, kb.kind(SEC), _seen, _parts, toggles=tuple(section.Toggle(s, label) for s, label in TOLD)))
