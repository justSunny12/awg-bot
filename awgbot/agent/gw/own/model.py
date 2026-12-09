"""model.py — типы договора gw.own: свои домены VPN-транзита (в туннель / напрямую), общие для всех шлюзов сервера.

Канон один на все шлюзы и правила слияния правок — у сервера (`slots/snapshot/own.py`); здесь — правка помощником,
сверка файлов с правками мимо агента, очередь правок серверу, канон от сервера, догрузка адресов. Строки итога правки
составляет бот по кодам (`DomainOutcome`), не помощник.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.gw.channel.model import Broken
from awgbot.agent.wire.gwchan.ownlists import Domain, OwnKind, RejectWhy
from awgbot.core.lan.model import DomainOutcome
from awgbot.proto.types import Max, Min, SysText

Cmd = Literal["add", "ru", "del"]                # в туннель / напрямую / убрать
DOMAINS_MAX: Final = 500
Domains = Annotated[tuple[Domain, ...], Min(1), Max(DOMAINS_MAX)]
# синхронизация: выключена / сверено / первый канон ещё не пришёл / правки ждут подтверждения / нет связи с
# сервером / сервер прислал канон старее своих правок / применение сломалось / сервер отверг домены / помощник
# старого образца (полного списка не умеет)
Sync = Literal["off", "synced", "first", "pending", "no_link", "stale_server", "failed", "rejected", "old_script"]
Tail = Literal["", "online", "offline"]          # куда уйдёт правка другим шлюзам: хвоста нет / сразу / при связи


@dataclass(frozen=True)
class Item:
    kind: OwnKind
    domain: Domain


@dataclass(frozen=True)
class Rejected:
    domain: Domain
    why: RejectWhy


@dataclass(frozen=True)
class Own:
    """Свои списки: сколько доменов каждого вида (по файлам резолвера, `lan.lists_state`; служба хоста не ответила —
    `None`: «не прочитано», а не «списки пусты»), включена ли синхронизация и её состояние, правок в очереди, поломка
    применения (код и текст системы), что сервер не принял. `unfilled` — последний вызов помощника (канон сервера или
    правка) записал списки, а набор адресов не перестроил (`fill_skipped`): трафик к доменам может идти прежним путём;
    снимается следующим вызовом без предупреждения, отказ помощника его не трогает."""
    vpn: Annotated[int, Min(0)] | None
    ru: Annotated[int, Min(0)] | None
    active: bool
    sync: Sync
    pending: Annotated[int, Min(0)]
    broken: Broken
    detail: SysText
    rejected: tuple[Rejected, ...]
    unfilled: bool = False


@dataclass(frozen=True)
class Result:
    domain: Annotated[str, Max(253)]
    outcome: DomainOutcome


@dataclass(frozen=True)
class Edited:
    """Итог правки: по каждому домену — исход; `tail` — куда уйдёт правка другим шлюзам; `unread` — правка прошла,
    а построчный итог помощника не прочитан: в `results` только не домены, исходы остальных неизвестны (не «ничего
    не изменилось»); `unfilled` — правка записана, а набор адресов локальной сети сразу не наполнен (помощник
    предупредил `fill_skipped`): трафик к доменам правки может идти прежним путём до следующей перестройки набора."""
    results: tuple[Result, ...]
    tail: Tail
    unread: bool = False
    unfilled: bool = False


# отказы `edit`
NO_HELPER: Final = "no_helper"                   # failed{why}: помощника своих списков нет на диске
NOT_WRITTEN: Final = "not_written"               # failed{why, broken, detail}: файлы не тронуты
FILL_S: Final = 1800                             # догрузка адресов новых доменов — фоновым заданием, по одному
SETTINGS: Final = ()

__all__ = ["Cmd", "DOMAINS_MAX", "Domains", "Edited", "FILL_S", "Item", "NOT_WRITTEN", "NO_HELPER", "Own", "Rejected",
           "Result", "SETTINGS", "Sync", "Tail"]
