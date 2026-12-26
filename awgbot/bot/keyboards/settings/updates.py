"""updates.py — кнопки «⬆️ Обновлений»: тумблер уведомлений своим действием (ключа у него нет — пишет его
`updates.mute`), срок проверки слоем выбора, имя шлюза — дверью в его карточку. Кнопки хода — `fleet.py`."""
from __future__ import annotations

from typing import Final

from awgbot.agent.updates.model import POLL_SCHEDULE
from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB
from awgbot.bot.keyboards.gateways import terms as gw
from awgbot.bot.keyboards.settings import terms
from awgbot.render import chat
from awgbot.render.settings import updates as words

SEC: Final = terms.UPDATES
QUIET: Final = "mute"                     # тумблер уведомлений: кнопка несёт положение, которого хотят


def mute(on: bool) -> str:
    """Значение строки «Уведомлять»: `on` — уведомления идут сейчас."""
    return terms.lever(SEC, QUIET, on)


def schedule(shown: str) -> str:
    """Срок проверки — словом, которое открывает слой выбора."""
    return terms.picks(SEC, POLL_SCHEDULE, shown)


def schedules() -> str:
    """Ряды слоя срока: день, неделя, месяц, отмена."""
    return (ui.row(*((label, terms.choice(SEC, POLL_SCHEDULE, word)) for word, label in words.PICKS))
            + ui.row((chat.NO, CancelCB(kind=terms.kind(SEC)))))


def gateway(name: str, slot: int) -> str:
    """Имя шлюза — дверью в его карточку; `name` — простой текст."""
    return gw.word(name, gw.CARD, slot)


__all__ = ["QUIET", "SEC", "gateway", "mute", "schedule", "schedules"]
