"""memory.py — память сопряжения в процессе: разовые ключи X25519 сессии сопряжения, код и ключ сопряжения, ключи линка
к `pair_ok` у пригласившего, принятый конверт `pair_ok` у принявшего, чем принявший ведёт сессию сопряжения.

Секреты живут только здесь: ни в строке автомата, ни в событиях, отказах и журнале; `repr` их не показывает. После
перезапуска памяти нет — сопряжение начинают заново (у принявшего `pairing_link` — `None`). Память одна на процесс и
привязана к номеру приглашения; её часть, выведенная из разовых ключей, — к номеру сессии сопряжения (`sid`): новая
сессия — новые разовые ключи, новый код и ключ сопряжения.

Слово сессии сначала считается «примеркой» (`trying`): снимок фактов перехода видит её, а в память она ложится, только
если переход случился (`put`) — несостоявшийся переход памяти не трогает.
"""
from __future__ import annotations

import hashlib
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Iterator, Literal

from awgbot.agent.wire import sas
from awgbot.agent.wire.pair.pairing import PairOkBox
from awgbot.agent.wire.pair.words import PairHello
from awgbot.core.link.model import PairKeys
from awgbot.proto.types import Addr4, Net4

Role = Literal["inviter", "acceptor"]


@dataclass(frozen=True)
class Joining:
    """Принявший: что он знает из строки приглашения и чем ведёт сессию сопряжения — адрес пригласившего в /30, порт
    его линка, подсеть линка, ключ подписи сессии сопряжения (из закрытого ключа своей стороны линка приглашения),
    свой разовый ключ и свой `pair_hello`."""
    addr: Addr4
    cidr: Net4
    host: str
    port: int
    version: str
    line: str
    hello: PairHello
    key: bytes = field(repr=False)
    priv: bytes = field(repr=False)
    pub: bytes = field(repr=False)


@dataclass(frozen=True)
class Live:
    """Память одного приглашения. `sid` — сессия сопряжения, к которой привязаны разовые ключи, код и ключ
    сопряжения; `peer_eph` — разовый ключ второй стороны этой сессии; `own_pub`, `own_priv` — разовая пара
    пригласившего этой сессии; `staged` — ключи линка к `pair_ok` (пригласивший, переживают сессию); `accept` —
    принятый конверт `pair_ok` (принявший); `addr` — адрес, с которого ядро видит вторую сторону линка приглашения
    (пригласивший, на каждом `pair_hello`; не узнать — пусто)."""
    id: str
    role: Role
    sid: str = ""
    addr: str = ""
    joining: Joining | None = None
    code: str = field(default="", repr=False)
    kp: bytes = field(default=b"", repr=False)
    peer_eph: bytes = field(default=b"", repr=False)
    own_pub: bytes = field(default=b"", repr=False)
    own_priv: bytes = field(default=b"", repr=False)
    staged: PairKeys | None = field(default=None, repr=False)
    accept: PairOkBox | None = field(default=None, repr=False)

    def eph_print(self) -> str:
        """Отпечаток разового ключа второй стороны (пригласивший запоминает его кодом: повтор `pair_hello` после кода
        — тем же ключом)."""
        return hashlib.sha256(self.peer_eph).hexdigest() if self.peer_eph else ""


def inviter_session(live: Live, sid: str, a_eph: bytes) -> Live:
    """Пригласивший принял `pair_hello` сессии `sid`: новая разовая пара, общий секрет, код и ключ сопряжения.
    Ключи линка к `pair_ok` (`staged`) переживают сессию. Разовый ключ не 32 байта — `ValueError`."""
    priv, pub = sas.new_pair()
    k = sas.shared(priv, a_eph)
    return replace(live, sid=sid, peer_eph=a_eph, own_priv=priv, own_pub=pub, accept=None,
                   code=sas.code(live.id, None, a_eph, pub, k, tag=sas.PAIR_SAS_TAG),
                   kp=sas.pair_key(live.id, k, tag=sas.PAIR_KEY_TAG))


def acceptor_session(live: Live, sid: str, i_eph: bytes) -> Live:
    """Принявший получил `pair_eph` сессии `sid`: код и ключ сопряжения из своей разовой пары и ключа пригласившего.
    Памяти принявшего нет или ключ не 32 байта — `ValueError`."""
    j = live.joining
    if j is None:
        raise ValueError("joining")
    k = sas.shared(j.priv, i_eph)
    return replace(live, sid=sid, peer_eph=i_eph, accept=None,
                   code=sas.code(live.id, None, j.pub, i_eph, k, tag=sas.PAIR_SAS_TAG),
                   kp=sas.pair_key(live.id, k, tag=sas.PAIR_KEY_TAG))


class Memory:
    """Память сопряжения процесса. Чтение — `now()` (примерка своего потока, если идёт, иначе записанное)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._live: Live | None = None
        self._local = threading.local()

    def __repr__(self) -> str:
        live = self.now()
        return f"Memory(id={live.id if live else ''!r}, sid={live.sid if live else ''!r})"

    def now(self) -> Live | None:
        cand = getattr(self._local, "cand", None)
        if cand is not None:
            return cand if isinstance(cand, Live) else None
        with self._lock:
            return self._live

    def of(self, invite_id: str) -> Live | None:
        """Память этого приглашения; другого или нет — `None`."""
        live = self.now()
        return live if live is not None and invite_id and live.id == invite_id else None

    @contextmanager
    def trying(self, cand: Live) -> Iterator[None]:
        """Примерка на время одного перехода своего потока."""
        self._local.cand = cand
        try:
            yield
        finally:
            self._local.cand = None

    def put(self, live: Live | None) -> None:
        with self._lock:
            self._live = live

    def keep_only(self, invite_id: str) -> None:
        """Память не этого приглашения (или любого, если пусто) — прочь."""
        with self._lock:
            if self._live is not None and (not invite_id or self._live.id != invite_id):
                self._live = None

    def hint(self) -> bool:
        """Подсказка вызывающего своему переходу: зона второй стороны занята (снять её при удалении пары)."""
        return bool(getattr(self._local, "zone", False))

    @contextmanager
    def zone_hint(self, busy: bool) -> Iterator[None]:
        self._local.zone = busy
        try:
            yield
        finally:
            self._local.zone = False


__all__ = ["Joining", "Live", "Memory", "Role", "acceptor_session", "inviter_session"]
