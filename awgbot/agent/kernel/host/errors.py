"""errors.py — отказ службы хоста модулю агента: одна форма у всех модулей.

Служба хоста отвечает двумя каналами и ничем третьим (`core/model.py`): отказ операции
(`ApiError` провода: операция не начата или её исход неизвестен) и исход исполнения `Ran[H]`
(исполнитель запускался — ответом операции или итогом задания). Клиент ядра переводит отказ
один в один в `HostRefusal`; слов для человека здесь нет (они — `render/words/host.py` и
`bot/texts/refusals/host.py` по `code` и `why`); в ядре из слов — только слово errno (`os_word`),
частью `detail`.

«Не узнать ≠ нет»: отказ чтения службы хоста отрицательным фактом не становится — сторона
хоста модуля либо отдаёт отказ операции модуля, либо поле `None`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.types import Max, SysText

# Вид отказа службы хоста — имя отказа провода. `limit` — ответ или вход больше предела договора
# («уменьши запрос»); `stale` — поколение не новее принятого («перечитай и повтори»).
HostCode = Literal["unavailable", "busy", "invalid", "failed", "timeout", "denied", "limit", "stale"]


@dataclass(frozen=True)
class HostRefusal:
    """Отказ службы хоста. `op` — операция службы хоста («update.apply»); `code` — вид отказа;
    `why` — её код причины из закрытых перечней `core/model.py` (`BusyWhy`, `UnavailableWhy`,
    `FailedWhy`, `InvalidWhy`, `DeniedWhy`, `LimitWhat`; пусто — не назван); `detail` — текст
    ошибки системы (слово errno, хвост вывода программы): показывается отдельной обрезанной
    строкой, решений по нему нет; `path` — файл хоста, который служба хоста назвала в данных
    отказа (`failed{why: read | write, path}`: какой конфиг не прочитан при выгрузке копии, какой
    файл не записан); пусто — не назван."""
    op: Annotated[str, Max(64)]
    code: HostCode
    why: Annotated[str, Max(64)] = ""
    detail: SysText = ""
    path: Annotated[str, Max(4096)] = ""


class HostRefused(Exception):
    """Исключение стороны хоста модуля: несёт `HostRefusal`. Тело модуля либо разбирает его
    (по `code`/`why` — своим кодом отказа), либо отпускает — тогда хук диспетчера `refuse`
    отдаёт клиенту `api_error(refusal)`."""

    refusal: HostRefusal

    def __init__(self, refusal: HostRefusal) -> None: ...


def refusal(op: str, e: RemoteError) -> HostRefusal:
    """Перевод отказа провода службы хоста один в один: `code` — имя отказа, `why`, `detail` и
    `path` — из данных отказа (прочие данные не вливаются)."""
    ...


def api_error(refusal: HostRefusal) -> ApiError:
    """Отказ операции модуля агента: `unavailable{via: "core", op, code, why, detail}` (и `path`,
    когда служба хоста его назвала)."""
    ...


def later(refusal: HostRefusal) -> bool:
    """Отказ временный — повтор имеет смысл: `busy` либо `unavailable{why: absent | connect |
    unsent}` (одно правило на все модули)."""
    ...


__all__ = ["HostCode", "HostRefusal", "HostRefused", "api_error", "later", "refusal"]
