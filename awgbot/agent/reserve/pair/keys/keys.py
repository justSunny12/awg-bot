"""keys.py — ключи пары (`Keys`): поколения `M` и `K`, прямая и ящик кода, отметка «ключ мог стать известен второй
стороне», доли ключа кворума, конверты под `M`, ключ канала пары и отпечаток ключей линка.

`K` меняется после каждого возврата; `M` — когда пакет открывали без моего `K`, при снятии или замене держателя
точки, по «🔄 Сменить код» и после восстановления из копии. Новое поколение `M` — всегда новый `K` и ящик кода
вокруг нового `M`; прямая кода и сам код меняются только с `code`. Ящик кворума здесь не хранится: кворум просит
доли `shares` под новый `M` сам.

Отметка `Exposure` ставится на текущее поколение и не понижается («по коду» поверх «по точкам» остаётся «по
коду»); снимает её только новое поколение — тогда же `st.exposed` второй стороны о прежнем поколении перестаёт
совпадать, и путь домой второй раз поколение не меняет.

Записи — в ключ `rsv_keys` швом состояния. Вызов с курсором вызывающего пишет в его транзакцию: транзакция ядра —
на поток, и шов состояния внутри уже открытой транзакции потока вкладывается в неё, а не фиксирует сам. Чтение
— изменение — запись одного ключа идут под замком объекта: два потока не теряют поколение друг друга.

Секреты (`M`, `K`, точки, ящики, код) не попадают в отказы (`KeysError` несёт только код), события, журнал и
исходы действий (`KeysDone` — только поколения и отпечаток).
"""
from __future__ import annotations

import base64
import hashlib
import threading
from dataclasses import replace
from typing import Callable, Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.pair.api import PairHost
from awgbot.agent.reserve.pair.keys import crypto, record
from awgbot.agent.reserve.pair.keys.crypto import Rand
from awgbot.agent.reserve.pair.keys.model import (EV_DONE, K_LEN, M_LEN, RESERVE_X, CodeBox, CodeText,
                                                  ExposedBy, Exposure, Gen, GenWhy, Gens, KeysAct, KeysDone, KeysError,
                                                  KeysExposed, KeysForeign, KeysNewK, KeysRenew, KWhy, MPrint, Share,
                                                  Shares)
from awgbot.agent.reserve.pair.keys.record import Rec
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.wire.keys import pair_key
from awgbot.agent.wire.pair.st import StExposed
from awgbot.common import shamir
from awgbot.proto import events as ev
from awgbot.proto.types import Moment

_LINK_PRINT: Final = b"awgbot-pair-keys-print-v1"     # отпечаток ключей линка пары — своей персонализацией
_NONE: Final = Gens(m=0, k=0, mf="", code=0)


class Keys:
    def __init__(self, state: State, host: PairHost, store: PairStore, events: Emitter, clock: Clock, *,
                 guest_k: Callable[[], bytes | None] | None, rand: Rand,
                 pkg_m_gen: Callable[[], int] | None, dns_auto: Callable[[], bool] | None) -> None:
        self._state: Final = state
        self._host: Final = host
        self._store: Final = store
        self._events: Final = events
        self._clock: Final = clock
        self._guest_k: Final = guest_k
        self._rand: Final = rand
        self._pkg_m_gen: Final = pkg_m_gen
        self._dns_auto: Final = dns_auto
        self._lock: Final = threading.RLock()

    # ── запись ───────────────────────────────────────────────────────────────
    def _rec(self) -> Rec:
        return record.load(self._state.get(record.KEY))

    def _save(self, rec: Rec) -> None:
        try:
            self._state.put(record.KEY, record.dump(rec))
        except KeysError:
            raise
        except Exception as e:                       # noqa: BLE001 — отказ записи кодом, без текста базы
            raise KeysError("store") from e

    @staticmethod
    def _line(rec: Rec) -> shamir.Line | None:
        if len(rec.mc) != M_LEN or len(rec.ma) != M_LEN:
            return None
        return shamir.Line(rec.mc, rec.ma)

    @staticmethod
    def _info(rec: Rec) -> Gens:
        if not rec.has:
            return _NONE
        return Gens(m=rec.m_gen, k=rec.k_gen, mf=crypto.m_print(rec.m), code=rec.c_gen)

    def _renewed(self, rec: Rec, *, code: bool) -> Rec:
        """Новое поколение `M` и `K`, ящик кода вокруг нового `M`; с `code` — новая прямая и момент показа пуст."""
        m = self._rand(M_LEN)
        line = self._line(rec)
        c_gen, shown = rec.c_gen, rec.shown
        if code or line is None:
            line, c_gen, shown = crypto.new_line(self._rand), rec.c_gen + 1, None
        return replace(rec, m=m, m_gen=rec.m_gen + 1, k=self._rand(K_LEN), k_gen=rec.k_gen + 1, c_gen=c_gen,
                       mc=line.secret, ma=line.slope, cbox=crypto.seal_m(crypto.cbox_key(line.secret), m, self._rand),
                       shown=shown, exp=None)

    # ── ключи переезда ───────────────────────────────────────────────────────
    def m(self) -> bytes | None:
        rec = self._rec()
        return rec.m if rec.has else None

    def k(self) -> bytes | None:
        if self._guest_k is not None:
            got = self._guest_k()
            return got if got else None
        rec = self._rec()
        return rec.k if rec.has else None

    def gens(self) -> tuple[int, int]:
        rec = self._rec()
        return (rec.m_gen, rec.k_gen) if rec.has else (0, 0)

    def info(self) -> Gens:
        return self._info(self._rec())

    def m_print(self, m: bytes) -> MPrint:
        try:
            return crypto.m_print(m)
        except ValueError:
            raise KeysError("form") from None

    def init(self, cur: object) -> Gens:
        # `cur` — транзакция вызывающего на этом потоке: шов состояния пишет в неё (см. шапку)
        with self._lock:
            m = self._rand(M_LEN)
            line = crypto.new_line(self._rand)
            rec = Rec(m=m, m_gen=1, k=self._rand(K_LEN), k_gen=1, c_gen=1, mc=line.secret, ma=line.slope,
                      cbox=crypto.seal_m(crypto.cbox_key(line.secret), m, self._rand))
            self._save(rec)
            return self._info(rec)

    def renew(self, why: GenWhy, *, code: bool, cur: object | None = None) -> Gens:
        with self._lock:
            rec = self._rec()
            if not rec.has:
                raise KeysError("none")
            rec = self._renewed(rec, code=code)
            self._save(rec)
            return self._info(rec)

    def new_k(self, why: KWhy, cur: object | None = None) -> Gens:
        with self._lock:
            rec = self._rec()
            if not rec.has:
                raise KeysError("none")
            rec = replace(rec, k=self._rand(K_LEN), k_gen=rec.k_gen + 1)
            self._save(rec)
            return self._info(rec)

    def drop(self, cur: object) -> None:
        with self._lock:
            try:
                self._state.delete(record.KEY)
            except Exception as e:                   # noqa: BLE001 — отказ записи кодом
                raise KeysError("store") from e

    # ── аварийный код ────────────────────────────────────────────────────────
    def code(self) -> CodeText:
        rec = self._rec()
        line = self._line(rec)
        if not rec.has or line is None or not rec.cbox:
            return ""
        return crypto.code_of(line)

    def code_renew(self, why: GenWhy) -> CodeText:
        with self._lock:
            self.renew(why, code=True)
            return self.code()

    def code_box(self) -> CodeBox | None:
        rec = self._rec()
        line = self._line(rec)
        if not rec.has or line is None or not rec.cbox:
            return None
        return CodeBox(point=line.point(RESERVE_X)[1].hex(), box=rec.cbox.hex(), gen=rec.m_gen,
                       mf=crypto.m_print(rec.m))

    def shown(self) -> Moment | None:
        return self._rec().shown

    def shown_put(self, at: Moment) -> None:
        with self._lock:
            self._save(replace(self._rec(), shown=at))

    # ── доли ключа кворума ───────────────────────────────────────────────────
    def shares(self, xs: tuple[int, ...], t: int) -> Shares:
        holders = tuple(int(x) for x in xs)
        if int(t) < 2 or int(t) > len(holders):
            raise ValueError("порог вне 2…число держателей")
        if any(not 1 <= x <= 254 for x in holders) or len(set(holders)) != len(holders):
            raise ValueError("точки держателей — разные x от 1 до 254")
        rec = self._rec()
        if not rec.has:
            raise KeysError("none")
        poly = crypto.new_poly(int(t), self._rand)
        points = tuple(Share(x=x, y=poly.point(x)[1].hex()) for x in holders)
        box = crypto.seal_m(crypto.qbox_key(poly.secret), rec.m, self._rand)
        return Shares(t=int(t), points=points, box=box.hex(), qf=crypto.q_print(poly.secret), gen=rec.m_gen)

    # ── «ключ мог стать известен второй стороне» ─────────────────────────────
    def marked(self) -> Exposure | None:
        return self._marked(self._rec())

    @staticmethod
    def _marked(rec: Rec) -> Exposure | None:
        return rec.exp if rec.has and rec.exp is not None and rec.exp.gen == rec.m_gen else None

    def _with_mark(self, rec: Rec, by: ExposedBy, why: GenWhy) -> Rec | None:
        """Запись с отметкой о текущем поколении; не меняется (нет ключей, та же или «код» поверх «точек») —
        `None`."""
        if not rec.has:
            return None
        now = self._marked(rec)
        if now is not None and (now.by == "code" or by == now.by):
            return None
        return replace(rec, exp=Exposure(by=by, why=why, gen=rec.m_gen, at=self._clock.moment()))

    def mark(self, by: ExposedBy, why: GenWhy) -> bool:
        with self._lock:
            rec = self._with_mark(self._rec(), by, why)
            if rec is None:
                return False
            self._save(rec)
            return True

    def exposed_in(self, ex: StExposed | None) -> bool:
        if ex is None:
            return False
        with self._lock:
            rec = self._rec()
            if not rec.has:
                return False
            hit: ExposedBy | None = None
            if ex.code is not None and int(ex.code) == rec.m_gen:
                hit = "code"
            elif ex.share is not None and int(ex.share) == rec.m_gen:
                hit = "share"
            return hit is not None and self.mark(hit, "foreign_open")

    def _with_seen(self, rec: Rec, by: ExposedBy, m_gen: Gen) -> Rec | None:
        if int(m_gen) <= 0:
            return None
        if by == "code":
            return None if rec.seen_code == int(m_gen) else replace(rec, seen_code=int(m_gen))
        return None if rec.seen_share == int(m_gen) else replace(rec, seen_share=int(m_gen))

    def exposed_mark(self, by: ExposedBy, m_gen: Gen) -> bool:
        with self._lock:
            rec = self._with_seen(self._rec(), by, m_gen)
            if rec is None:
                return False
            self._save(rec)
            return True

    def exposed(self) -> StExposed | None:
        rec = self._rec()
        if not rec.seen_share and not rec.seen_code:
            return None
        return StExposed(share=rec.seen_share or None, code=rec.seen_code or None)

    # ── конверты под `M` ─────────────────────────────────────────────────────
    def _m_or(self, m: bytes | None) -> bytes:
        if m is None:
            got = self.m()
            if got is None:
                raise KeysError("none")
            return got
        if len(m) != M_LEN:
            raise KeysError("form")
        return m

    def seal(self, plain: bytes, m: bytes | None = None) -> bytes:
        return crypto.seal(crypto.box_key(self._m_or(m)), plain, self._rand)

    def open(self, blob: bytes, m: bytes | None = None) -> bytes:
        key = crypto.box_key(self._m_or(m))
        try:
            return crypto.unseal(key, blob)
        except ValueError:
            raise KeysError("seal") from None

    # ── ключи линка пары ─────────────────────────────────────────────────────
    def _link_secret(self) -> tuple[bytes, bytes | None] | None:
        """(закрытый ключ своей стороны, общий ключ) линка пары; линка нет — `None`; не прочитаны — `link`."""
        link = self._store.link()
        if link is None:
            return None
        try:
            got = self._host.keys(link)
            priv = base64.b64decode(str(got.priv), validate=True)
            psk = None if got.psk is None else base64.b64decode(str(got.psk), validate=True)
        except (HostRefused, ValueError):
            raise KeysError("link") from None
        return priv, psk

    def channel_key(self) -> bytes | None:
        link = self._store.link()
        if link is None:
            return None
        try:
            got = self._host.keys(link)
            # общий ключ после смены ключей сопряжения; до неё — закрытый ключ своей стороны (он же в приглашении)
            return pair_key(str(got.psk) if got.psk else str(got.priv))
        except (HostRefused, ValueError):
            raise KeysError("link") from None

    def link_print(self) -> MPrint:
        secret = self._link_secret()
        if secret is None:
            return ""
        priv, psk = secret
        # 8 байт хеша с персонализацией: по отпечатку ключа не восстановить, смену любого из двух он видит
        return hashlib.sha256(_LINK_PRINT + priv + b"\n" + (psk or b"")).digest()[:8].hex()

    # ── действия автоматов ───────────────────────────────────────────────────
    def execute(self, op: KeysAct, key: str) -> Event:
        with self._lock:
            rec = self._rec()
            was = rec.outcome(key)
            if was is not None:
                return Event(EV_DONE, was)
            rec, done, rotate = self._act(rec, op)
            self._save(rec.with_done(key, done))
        if rotate:
            # токен DNS-записи был у второго сервера в конверте пакета: при автоматической записи — сменить
            self._events.emit(ev.evt_reserveSwitch_dns_token_rotation_needed, "",
                              {"peer": str(self._store.peer_name())})
        return Event(EV_DONE, done)

    def _act(self, rec: Rec, op: KeysAct) -> tuple[Rec, KeysDone, bool]:
        """(запись после действия, исход, нужно ли событие о токене DNS)."""
        if isinstance(op, KeysRenew):
            if not rec.has:
                return rec, KeysDone("renew", False, _NONE), False
            rec = self._renewed(rec, code=op.code)
            return rec, KeysDone("renew", True, self._info(rec)), False
        if isinstance(op, KeysNewK):
            if not rec.has:
                return rec, KeysDone("new_k", False, _NONE), False
            rec = replace(rec, k=self._rand(K_LEN), k_gen=rec.k_gen + 1)
            return rec, KeysDone("new_k", True, self._info(rec)), False
        if isinstance(op, KeysForeign):
            exp = self._marked(rec)
            foreign = not op.own_go
            if not rec.has or (not foreign and exp is None):
                return rec, KeysDone("foreign", False, self._info(rec)), False
            # по точкам вторая сторона узнала `Mq` и `M` — новый `M`, код прежний; по коду — узнала `Mc`: и прямая
            # кода с кодом заново
            code = op.by_code or (exp is not None and exp.by == "code")
            rec = self._renewed(rec, code=code)
            rotate = self._dns_auto is not None and self._dns_auto()
            return rec, KeysDone("foreign", True, self._info(rec)), rotate
        if isinstance(op, KeysExposed):
            m_gen = self._pkg_m_gen() if self._pkg_m_gen is not None else 0
            rec = self._with_seen(rec, op.by, m_gen) or rec
            return rec, KeysDone("exposed", False, self._info(rec)), False
        raise TypeError(f"не действие ключей: {type(op).__name__}")


__all__ = ["Keys"]
