"""Кнопки корня «🛰 Шлюзы»: имя шлюза — дверь в карточку, «переключить» у резерва, тумблер автопереключения, дверь к
адресам связи подсетей, ряды действий доступа.

«✅ Включить» несёт те же данные, что тумблер доступа: положение, которого хотят, и пишет его общий обработчик
тумблеров. «🔁 Перезапустить сейчас» — кнопка «🔧 Сервиса»: вопрос о перезапуске задаёт его раздел.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.routing.model import ENABLED, FAILOVER
from awgbot.bot import ui
from awgbot.bot.callbacks import SetCB
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.render.gateways import listing as words
from awgbot.render.gateways.terms import CHECK_PATH, SWITCH
from awgbot.render.panel.admin import RF_PARAMS, WHO_HAS_RF

# вопрос о перезапуске бота у «🔧 Сервиса» (`keyboards/settings/service.py`, ключ `bot`): его «да» — только из вопроса
_RESTART: Final = SetCB(sec=sections.SERVICE, act="do", key="bot")


def card(slot: int, label: str) -> str:
    """Имя шлюза — дверь в его карточку; `label` — простой текст."""
    return kb.word(label, kb.CARD, slot)


def switch(slot: int) -> str:
    return kb.word(SWITCH, kb.SWITCH_ASK, slot, kb.FROM_LIST)


def failover(on: bool) -> str:
    return sections.switch(kb.ROOT, FAILOVER, on)


def more(n: int) -> str:
    """«и ещё N» — к адресам связи подсетей всех шлюзов."""
    return kb.word(words.more(n), kb.PEERS, 0)


def deploy() -> str:
    return ui.row((words.DEPLOY, kb.do(kb.ROOT, kb.PROVISION)))


def restart() -> str:
    return ui.row((words.RESTART, _RESTART))


def enable() -> str:
    return ui.row((words.ENABLE, SetCB(sec=kb.ROOT, act="toggle", key=ENABLED.key, val=kb.ON)))


def join(first: bool) -> str:
    """Подключить шлюз: первый — словами о шлюзе, второй — резервом."""
    return ui.row((words.JOIN if first else words.SPARE, kb.at(kb.JOIN, 0)))


def access() -> str:
    return ui.row((WHO_HAS_RF, SetCB(sec=kb.USERS)), (RF_PARAMS, SetCB(sec=kb.PARAMS)))


def check() -> str:
    """«🔎 Проверить путь» — послойная проверка пути до выхода в интернет."""
    return ui.row((CHECK_PATH, kb.do(kb.ROOT, kb.PATH)))


__all__ = ["access", "card", "check", "deploy", "enable", "failover", "join", "more", "restart", "switch"]
