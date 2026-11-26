"""cand_blind.py — слепота своего зонда к линии второй стороны: одно суждение для стороны кандидата (взгляд машине),
снимка фактов `quorum_cand` и карточки.

Свой зонд слеп, когда пробы подряд не уходят из сокета либо голосующего на интерфейсе зонда нет вовсе дольше предела
(`lead_moves.blind_limit` по своим цифрам): слепой взгляд — не «не вижу», а «не знаю», и машина получает его как
`new`. Пока идёт приём её пользователей, зонд смотрит в свой же клон — слепотой это не считается.

Память — в процессе: с какого момента голосующего нет (монотонные часы) и сказано ли о слепоте. После перезапуска
срок «голосующего нет» идёт заново. Голосующего спрашивают до взятия своего замка: у него свой замок памяти.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Callable, Final

from awgbot.agent.reserve.quorum.cand_needs import OwnSeenRead
from awgbot.agent.reserve.quorum.lead_moves import blind_limit
from awgbot.agent.reserve.quorum.probe_model import probe_iface
from awgbot.agent.wire.quorum.nodes import Side
from awgbot.agent.wire.quorum.probe import View
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.reserve")


@dataclass(frozen=True)
class OwnLook:
    """Свой взгляд на бот второй стороны, каким его получает машина: взгляд (слеп либо голосующего нет — `new`), с
    какого момента он держится и эпоха — как у голосующего (нет его — `None`), слеп ли зонд."""
    view: View
    since: Moment | None
    epoch: int | None
    blind: bool


class OwnEye:
    def __init__(self, seen: OwnSeenRead, mono: Callable[[], float]) -> None:
        self._seen: Final = seen
        self._mono: Final = mono
        self._lock: Final = threading.Lock()
        self._gone: float | None = None                  # голосующего нет с этого момента
        self._told = False                               # о слепоте сказано: строка — раз на эпизод
        self._since: float | None = None                 # зонд слеп с этого момента по последнему суждению

    def _clear(self) -> None:
        with self._lock:
            self._gone = None
            self._since = None

    def look(self, side: Side | None, *, hosting: bool, up_s: int) -> OwnLook:
        """`side` — линия второй стороны (пары нет — `None`); `hosting` — приём её пользователей идёт; `up_s` —
        свои цифры."""
        if side is None:
            self._clear()
            return OwnLook("new", None, None, False)
        seen = self._seen(probe_iface(side, "h"))
        if hosting:
            self._clear()
            if seen is None:
                return OwnLook("new", None, None, False)
            return OwnLook(seen.view, seen.since, seen.epoch, False)
        limit = blind_limit(up_s)
        now = self._mono()
        with self._lock:
            if seen is None:
                if self._gone is None:
                    self._gone = now
                for_s = now - self._gone
            else:
                self._gone = None
                for_s = float(seen.blind_s)
            blind = for_s >= limit
            turned = blind != self._told
            self._told = blind
            self._since = now - for_s if blind else None
        if turned and blind:
            log.warning("%s for_s=%d limit_s=%d", "qcand_blind", int(for_s), limit)
        elif turned:
            log.info("%s", "qcand_sees")
        if seen is None:
            return OwnLook("new", None, None, blind)
        return OwnLook("new" if blind else seen.view, seen.since, seen.epoch, blind)

    def blind_since(self) -> float | None:
        """С какого момента (монотонные часы) свой зонд слеп — по последнему суждению `look`; не слеп, идёт приём её
        пользователей, пары нет либо суждения ещё не было — `None`. Чтение: памяти эпизодов не трогает, строк не пишет,
        голосующего не спрашивает."""
        with self._lock:
            return self._since


__all__ = ["OwnEye", "OwnLook"]
