"""wizard.py — мастер нового профиля как предмет: память ответов, черновик над текущим вопросом и сами вопросы.

Ответы живут в данных диалога (`bot/dialog.py`, вид `kb.CREATE`): имя, предел мест, предел трафика в ГБ (0 — без
предела). Какой вопрос сейчас — из них самих (`step`): первый неотвеченный, а отвечено всё — срок, он и заводит профиль.
«изменить» возвращает к своему вопросу, прочие ответы целы. Черновик рисуется без чтений агента; виды срока читает
только последний вопрос.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from aiogram.fsm.state import State

from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import KindLabel
from awgbot.bot import screens, ui
from awgbot.bot.agent import Link
from awgbot.bot.keyboards.bar import steps
from awgbot.bot.keyboards.profiles import create as kb
from awgbot.bot.keyboards.profiles.terms import MAIN
from awgbot.bot.middleware import ADMIN
from awgbot.bot.states import CreateClient
from awgbot.render.profiles import create as words
from awgbot.render.textfmt.fit import Step

BACK: Final = "back"                    # откуда начали: вид реестра — главная или список профилей
KEYS: Final = {kb.NAME: "name", kb.DEVICES: "limit", kb.TRAFFIC: "traffic_gb"}      # вопрос → ответ в данных диалога
TERM: Final = "term"                    # последний вопрос; ответ на него не хранится
STATES: Final[dict[str, State | None]] = {kb.NAME: CreateClient.name, kb.DEVICES: CreateClient.limit,
                                          kb.TRAFFIC: CreateClient.traffic, TERM: None}      # чей ввод ждём

Got = Mapping[str, Any]


def step(got: Got) -> str:
    """Первый неотвеченный вопрос."""
    return next((s for s, key in KEYS.items() if got.get(key) is None), TERM)


def answers(got: Got) -> tuple[str, int, int] | None:
    """(имя, мест, ГБ) — отвечено всё; нет — `None`."""
    if step(got) != TERM:
        return None
    name, devices, gb = (got[key] for key in KEYS.values())
    return str(name), int(devices), int(gb)


def back(got: Got) -> str:
    return str(got.get(BACK) or MAIN)


def host(got: Got) -> screens.Parts:
    """Черновик под слой вопроса: панели под слоем не бывает."""
    name, devices, gb = (got.get(key) for key in KEYS.values())
    return words.draft((*steps(ADMIN, "profiles"), Step(words.NEW)), name, devices, gb,
                       *(kb.change(s) for s in KEYS)), ui.rows()


async def pick(link: Link, got: Got, at: str) -> tuple[str, ...]:
    """Слой выбора вопроса `at` вместе с рядами."""
    if at == TERM:
        kinds: list[KindLabel] = await link.of(subscription_api.Api, "subscription").kinds()
        return *words.pick_term(), kb.periods([(str(k.kind), str(k.label)) for k in kinds], back(got))
    said = words.pick_devices() if at == kb.DEVICES else words.pick_traffic()
    return *said, kb.numbers(at, back(got))


def ask(at: str) -> tuple[str, ...]:
    """Слой ввода вопроса `at` без «Отмены»: её ставит показ."""
    return {kb.NAME: words.ask_name, kb.DEVICES: words.ask_devices, kb.TRAFFIC: words.ask_traffic}[at]()


__all__ = ["BACK", "KEYS", "STATES", "TERM", "answers", "ask", "back", "host", "pick", "step"]
