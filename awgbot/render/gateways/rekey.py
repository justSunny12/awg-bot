"""rekey.py — слова «🔑 Ключи линка»: у какого шлюза сменить ключи, вопрос перед сменой, её начало и отказы; отзыв смены,
которая ждёт шлюз.

Смена у шлюза, который несёт трафик, рвёт РФ-доступ на секунды: вопрос это говорит, а при живом резерве советует сначала
сделать активным его. Чем кончилась смена, скажет уведомление: здесь — только ушли ли ключи шлюзу сейчас. Имена шлюзов
экранируются здесь; во всплывашках — простой текст.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from awgbot.render.settings.service import KEYS
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.fit import Step

TITLE: Final = KEYS                         # экран называется кнопкой «Сервиса», которая его открывает
WHICH: Final = "У какого шлюза сменить ключи линка?"
NOTE: Final = ("Новые ключи, PSK и обфускация линка для того же устройства — если ключи могли утечь или обфускацию "
               "раскрыли. Шлюз примет их сам")
NONE: Final = "Сменить ключи линка не у кого — подходящих шлюзов нет"
CHANGE: Final = "🔑 Сменить"
ACTIVE_COST: Final = "Шлюз примет их сам; РФ-доступ прервётся на секунды. Не поднимется — обе стороны вернут прежние"
STANDBY_COST: Final = "Шлюз примет их сам. Не поднимется — обе стороны вернут прежние"
ADVICE: Final = "Есть живой резерв: сначала сделай его активным — смена пройдёт без обрыва"
SENT: Final = "Новые ключи ушли шлюзу"
WAITING: Final = "Новые ключи записаны — уйдут, когда шлюз появится"
BUSY: Final = "Смена ключей уже идёт"
# отзыв: ключи записаны, а шлюз их ещё не принял (выключен, не на связи)
RECALL: Final = "↩️ Отозвать"
RECALL_COST: Final = ("Пока шлюз не примет новые ключи, нельзя снять резервную копию, обновить шлюзы и сменить ключи другому "
                      "шлюзу. Линк останется на прежних ключах")
RECALLED: Final = "Смена ключей отозвана — линк на прежних ключах"
RECALL_LATE: Final = "шлюз уже переходит на новые ключи — дождись итога"
NOTHING: Final = "Смена ключей уже не ждёт — отзывать нечего"
# временные условия агента (`busy{why}`): ключи не выпущены, повтор после них имеет смысл
HELD: Final[dict[str, str]] = {
    "joining": "идёт подключение шлюза — смени ключи после него",
    "fleet": "идёт обновление шлюзов — смени ключи после него",
    "installing": "идёт установка обновления — смени ключи после неё",
}


def other(name: str) -> str:
    """Смена идёт у другого шлюза (`name` — простой текст): вторую агент не начнёт."""
    return f"Идёт смена ключей у {name} — дождись итога"


def not_issued(said: str) -> str:
    """Служба хоста не выпустила новые ключи; `said` — слова отказа без знака."""
    return f"новые ключи не выпущены: {said[:1].lower()}{said[1:]}"


def label(text: str) -> str:
    """Подпись места второй колонкой выбора."""
    return _e(text)


def page(steps: Sequence[Step], rows: Sequence[tuple[str, str]]) -> str:
    return "".join([rich.path(*steps), rich.para(WHICH), rich.table(rows), rich.quote(NOTE, more=True)])


def ask(name: str, *, active: bool, live: bool) -> tuple[str, ...]:
    """Вопрос: что будет с трафиком; `active` — шлюз несёт трафик, `live` — другой шлюз жив; `name` — простой текст."""
    head = rich.para(f"🔑 <b>Сменить ключи линка {_e(name)}?</b>")
    advice = (rich.para(ADVICE),) if active and live else ()
    return head, rich.para(ACTIVE_COST if active else STANDBY_COST), *advice


def ask_recall(name: str, since: str) -> tuple[str, ...]:
    """Вопрос об отзыве: чего ждёт смена и чему мешает; `since` — разметка «с какого момента», `name` — простой текст."""
    return (rich.para(f"🔑 <b>Отозвать смену ключей у {_e(name)}?</b>"),
            rich.para(f"Новые ключи ждут шлюз с {since}. {RECALL_COST}"))


def not_recalled(said: str) -> str:
    """Служба хоста не убрала новые ключи; `said` — слова отказа без знака."""
    return f"смена не отозвана: {said[:1].lower()}{said[1:]}"


__all__ = ["ACTIVE_COST", "ADVICE", "BUSY", "CHANGE", "HELD", "NONE", "NOTE", "NOTHING", "RECALL", "RECALLED", "RECALL_COST",
           "RECALL_LATE", "SENT", "STANDBY_COST", "TITLE", "WAITING", "WHICH", "ask", "ask_recall", "label",
           "not_issued", "not_recalled", "other", "page"]
