"""seen.py — отметки привязки: «аккаунт написал адаптеру» (`seen`) и сверка имени (`stale`,
`label_refresh`).

«Диалог открыт» — один факт с адаптером (`seen_by`): какому боту аккаунт писал. Смена бота отметок
не стирает — прежние просто не о нём; читатель отметки сравнивает её с нынешним адаптером канала.
Пустая отметка значит «боту не писал»: события такому адресату ждут.

Отметку «написал» ставит только `seen` — на сообщении человека и при доставке ему сообщения.
Суточная сверка имени её не ставит (имя у Telegram читается и без диалога): она пишет имя и момент
сверки.

Отметка без перемен пишется не чаще раза в `SEEN_REFRESH_S`: `seen` зовётся на каждом
сообщении, и запись на каждом сделала бы чтение писателем. Решение «писать ли» принимается по
прочитанному без замка записи, а запись перепроверяет его под замком: параллельный вызов не
опередит, а сообщение без перемен не стоит базе ни замка, ни коммита.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Final

from awgbot.agent.access.model import OWNER
from awgbot.agent.identity.model import SEEN_REFRESH_S, BindingRef
from awgbot.agent.identity.rows import PROVIDERS
from awgbot.agent.identity.store import Row, Store
from awgbot.agent.kernel.clock import Clock
from awgbot.proto.errors import ApiError

ADAPTER: Final = "adapter:"
_REFRESH: Final = timedelta(seconds=SEEN_REFRESH_S)


def _due(clock: Clock, row: Row, label: str, handle: str, adapter: str) -> bool:
    """Отметку писать: имя, короткое имя или адаптер другие, отметки нет или она старше суток."""
    if row["label"] != label or row["handle"] != handle or row["seen_by"] != adapter or row["seen_at"] is None:
        return True
    try:
        return clock.now() - clock.parse(str(row["seen_at"])) >= _REFRESH
    except ValueError:
        return True                                        # момент не разобрать — отметки как бы нет


def seen(store: Store, clock: Clock, actor: str | None, provider: str, subject: str, label: str, handle: str,
         adapter: str) -> bool:
    """Человек отмечает только свою привязку; цикл интерфейса — любую."""
    if actor is None or (not actor.startswith(ADAPTER) and actor != f"{provider}:{subject}"):
        raise ApiError("denied", {"why": OWNER})
    row = store.binding(provider, subject)
    if row is None:
        return False
    if not _due(clock, row, label, handle, adapter):
        return True
    with store.tx(immediate=True):
        row = store.binding(provider, subject)
        if row is None:
            return False
        if _due(clock, row, label, handle, adapter):
            store.seen(provider, subject, label, handle, clock.moment(), adapter)
    return True


def stale(store: Store, clock: Clock, provider: str, before: str, limit: int) -> list[BindingRef]:
    """Привязки, имя которых сверяли раньше `before` или никогда, — старые первыми. Момент
    приводится к поясу хранения: моменты базы сравниваются строками."""
    try:
        edge: str = clock.moment(clock.parse(before))
    except ValueError:
        edge = before
    with store.snapshot():
        found = store.stale(provider, edge, limit)
    out: list[BindingRef] = []
    for row in found:
        known = PROVIDERS.get(str(row["provider"]))
        if known is not None:
            out.append(BindingRef(provider=known, subject=str(row["subject"]), label=str(row["label"]),
                                  handle=str(row["handle"])))
    return out


def label_refresh(store: Store, clock: Clock, provider: str, subject: str, label: str, handle: str) -> bool:
    with store.tx(immediate=True):
        return store.label(provider, subject, label, handle, clock.moment())
