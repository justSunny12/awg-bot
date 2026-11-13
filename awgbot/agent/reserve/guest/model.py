"""model.py — тип ответа чтения гостевого экземпляра (`reserve.guest_state`): где он работает и почему.

Состояние присылает бот резерва по локальному каналу, и живёт оно в памяти процесса гостевого
экземпляра (тело `guest_state`). Чтение отдаёт его как есть: причина переезда, сервер основы глазами
резерва и рычаг возврата — те же слова, что прислал резерв (их набор ведёт он), момент — строкой, как
пришёл; слова и время для человека рисует бот.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from awgbot.agent.reserve.model import PeerName
from awgbot.proto.types import Max

GuestWord = Annotated[str, Max(32)]                      # слово состояния, как его прислал резерв; пусто — не назвал
GuestAt = Annotated[str, Max(40)]                        # момент строкой ISO, как его прислал резерв; пусто — не назвал


@dataclass(frozen=True)
class GuestState:
    """Первая строка главной гостевого экземпляра: резерв, который несёт нагрузку (`name`), с какого
    момента (`since`), почему пользователи переехали (`reason`: `dead`, `button`, `rf`, `code`…), что
    резерв знает о сервере основы (`primary`: `alive`, `rf`, `dead`…) и рычаг возврата (`return_mode`:
    `button`, `immediate`…). Резерв ещё ничего не прислал или это не гостевой экземпляр — поля пусты."""
    name: PeerName
    since: GuestAt
    reason: GuestWord
    primary: GuestWord
    return_mode: GuestWord


__all__ = ["GuestAt", "GuestState", "GuestWord"]
