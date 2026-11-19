"""keys.py — ключи пары (`Keys`): поколения `M` и `K`, прямая и ящик кода, отметка «ключ мог стать известен второй
стороне», доли ключа кворума, конверты под `M`, ключ канала пары и отпечаток ключей линка.

`K` меняется после каждого возврата; `M` — когда пакет открывали без моего `K`, при снятии или замене держателя
точки, по «🔄 Сменить код» и после восстановления из копии. Новое поколение `M` — всегда новый `K`, ящик кода
вокруг нового `M` и пустой момент показа кода; прямая кода и сам код меняются только с `code` (или когда прямой
нет — после восстановления из копии). Ящик кворума здесь не хранится: кворум просит доли `shares` под новый `M` сам.

Отметка `Exposure` ставится на текущее поколение и не понижается («по коду» поверх «по точкам» остаётся «по
коду»); снимает её только новое поколение — тогда же `st.exposed` второй стороны о прежнем поколении перестаёт
совпадать, и путь домой второй раз поколение не меняет.

Записи — в ключи `rsv_keys` и `rsv_code` швом состояния. «Прочитал — изменил — записал» идёт одной транзакцией ядра
с замком записи с первой строки (`BEGIN IMMEDIATE`): два потока не теряют поколение друг друга, а замка в памяти,
который мог бы встретиться с замком базы, нет. Вызов с курсором вызывающего пишет в его транзакцию: транзакция ядра
— на поток, и вложенная транзакция фиксируется вместе с внешней. Чтение обеих записей сразу — снимком.

Событий ключи не выпускают: о новом коде говорит кворум (по смене поколения прямой кода), о смене токена DNS —
переход автомата по исходу `effect:keys`. Секреты (`M`, `K`, точки, ящики, код) не попадают в отказы (`KeysError`
несёт только код) и исходы действий (`KeysDone` — только поколения и отпечаток).
"""
from __future__ import annotations

import base64
import hashlib
from dataclasses import replace
from typing import Callable, Final, TypeVar

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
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
from awgbot.proto.types import Moment

OWNER: Final = "reserve"                       # имя модуля в рамке транзакции (`Commit.owners`)
_LINK_PRINT: Final = b"awgbot-pair-keys-print-v1"     # отпечаток ключей линка пары — своей персонализацией
_NONE: Final = Gens(m=0, k=0, mf="", code=0)
_ACTS: Final = (KeysRenew, KeysNewK, KeysForeign, KeysExposed)

T = TypeVar("T")


class Keys:
    def __init__(self, kernel: Kernel, state: State, host: PairHost, store: PairStore, clock: Clock, *,
                 guest_k: Callable[[], bytes | None] | None, rand: Rand) -> None:
        self._kernel: Final = kernel
        self._state: Final = state
        self._host: Final = host
        self._store: Final = store
        self._clock: Final = clock
        self._guest_k: Final = guest_k
        self._rand: Final = rand

    # ── записи ───────────────────────────────────────────────────────────────
    def _load(self) -> Rec:
        return record.load(self._state.get(record.KEY), self._state.get(record.CODE_KEY))

    def _keys(self) -> Rec:
        """Только `rsv_keys` (поля кода пусты)."""
        return record.load(self._state.get(record.KEY), None)

    def _both(self) -> Rec:
        """Обе записи одним снимком: ящик кода и поколение `M` — одного состояния базы."""
        with self._kernel.snapshot():
            return self._load()

    def _save(self, rec: Rec) -> None:
        self._state.put(record.KEY, record.dump(rec))
        if rec.has_code:
            self._state.put(record.CODE_KEY, record.dump_code(rec), skip_same=True)
        else:
            self._state.delete(record.CODE_KEY)

    def _change(self, fn: Callable[[Rec], tuple[Rec | None, T]]) -> T:
        """Прочитать обе записи, изменить, записать — одной транзакцией с замком записи с первой строки (внутри
        транзакции вызывающего — вложенной в неё). `fn` отдаёт (новая запись или `None` — писать нечего, ответ).
        Отказ замка или записи — `KeysError("store")` без текста базы."""
        try:
            with self._kernel.tx(immediate=True, owner=OWNER):
                new, out = fn(self._load())
                if new is not None:
                    self._save(new)
                return out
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
        """Новое поколение `M` и `K`, ящик кода вокруг нового `M`, момент показа кода пуст, отметка снята; с `code`
        или без прямой (восстановление из копии) — новая прямая кода."""
        m = self._rand(M_LEN)
        line = self._line(rec)
        c_gen = rec.c_gen
        if code or line is None:
            line, c_gen = crypto.new_line(self._rand), rec.c_gen + 1
        return replace(rec, m=m, m_gen=rec.m_gen + 1, k=self._rand(K_LEN), k_gen=rec.k_gen + 1, c_gen=c_gen,
                       mc=line.secret, ma=line.slope, cbox=crypto.seal_m(crypto.cbox_key(line.secret), m, self._rand),
                       shown=None, exp=None)

    @staticmethod
    def _need(rec: Rec) -> Rec:
        if not rec.has:
            raise KeysError("none")
        return rec

    # ── ключи переезда ───────────────────────────────────────────────────────
    def m(self) -> bytes | None:
        rec = self._keys()
        return rec.m if rec.has else None

    def k(self) -> bytes | None:
        if self._guest_k is not None:
            got = self._guest_k()
            return got if got else None
        rec = self._keys()
        return rec.k if rec.has else None

    def gens(self) -> tuple[int, int]:
        rec = self._keys()
        return (rec.m_gen, rec.k_gen) if rec.has else (0, 0)

    def info(self) -> Gens:
        return self._info(self._keys())

    def m_print(self, m: bytes) -> MPrint:
        try:
            return crypto.m_print(m)
        except ValueError:
            raise KeysError("form") from None

    def init(self, cur: object) -> Gens:
        def fn(_: Rec) -> tuple[Rec, Gens]:
            m = self._rand(M_LEN)
            line = crypto.new_line(self._rand)
            rec = Rec(m=m, m_gen=1, k=self._rand(K_LEN), k_gen=1, c_gen=1, mc=line.secret, ma=line.slope,
                      cbox=crypto.seal_m(crypto.cbox_key(line.secret), m, self._rand))
            return rec, self._info(rec)
        return self._change(fn)

    def renew(self, why: GenWhy, *, code: bool, cur: object | None = None) -> Gens:
        def fn(rec: Rec) -> tuple[Rec, Gens]:
            new = self._renewed(self._need(rec), code=code)
            return new, self._info(new)
        return self._change(fn)

    def new_k(self, why: KWhy, cur: object | None = None) -> Gens:
        def fn(rec: Rec) -> tuple[Rec, Gens]:
            new = replace(self._need(rec), k=self._rand(K_LEN), k_gen=rec.k_gen + 1)
            return new, self._info(new)
        return self._change(fn)

    def drop(self, cur: object) -> None:
        try:
            with self._kernel.tx(immediate=True, owner=OWNER):
                self._state.delete(record.KEY)
                self._state.delete(record.CODE_KEY)
        except Exception as e:                       # noqa: BLE001 — отказ записи кодом
            raise KeysError("store") from e

    # ── аварийный код ────────────────────────────────────────────────────────
    def _code_of(self, rec: Rec) -> CodeText:
        line = self._line(rec)
        if not rec.has or line is None or not rec.cbox:
            return ""
        return crypto.code_of(line)

    def code(self) -> CodeText:
        return self._code_of(self._both())

    def code_renew(self, why: GenWhy) -> CodeText:
        def fn(rec: Rec) -> tuple[Rec, CodeText]:
            new = self._renewed(self._need(rec), code=True)
            return new, self._code_of(new)
        return self._change(fn)

    def code_box(self) -> CodeBox | None:
        rec = self._both()
        line = self._line(rec)
        if not rec.has or line is None or not rec.cbox:
            return None
        return CodeBox(point=line.point(RESERVE_X)[1].hex(), box=rec.cbox.hex(), gen=rec.m_gen,
                       mf=crypto.m_print(rec.m))

    def shown(self) -> Moment | None:
        return record.load(None, self._state.get(record.CODE_KEY)).shown

    def shown_put(self, at: Moment) -> None:
        self._change(lambda rec: (replace(rec, shown=at), None))

    # ── доли ключа кворума ───────────────────────────────────────────────────
    def shares(self, xs: tuple[int, ...], t: int) -> Shares:
        holders = tuple(int(x) for x in xs)
        if int(t) < 2 or int(t) > len(holders):
            raise ValueError("порог вне 2…число держателей")
        if any(not 1 <= x <= 254 for x in holders) or len(set(holders)) != len(holders):
            raise ValueError("точки держателей — разные x от 1 до 254")
        rec = self._need(self._keys())
        poly = crypto.new_poly(int(t), self._rand)
        points = tuple(Share(x=x, y=poly.point(x)[1].hex()) for x in holders)
        box = crypto.seal_m(crypto.qbox_key(poly.secret), rec.m, self._rand)
        return Shares(t=int(t), points=points, box=box.hex(), qf=crypto.q_print(poly.secret), gen=rec.m_gen)

    # ── «ключ мог стать известен второй стороне» ─────────────────────────────
    def marked(self) -> Exposure | None:
        return self._marked(self._keys())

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
        def fn(rec: Rec) -> tuple[Rec | None, bool]:
            new = self._with_mark(rec, by, why)
            return new, new is not None
        return self._change(fn)

    def exposed_in(self, ex: StExposed | None) -> bool:
        if ex is None:
            return False

        def fn(rec: Rec) -> tuple[Rec | None, bool]:
            if not rec.has:
                return None, False
            hit: ExposedBy | None = None
            if ex.code is not None and int(ex.code) == rec.m_gen:
                hit = "code"
            elif ex.share is not None and int(ex.share) == rec.m_gen:
                hit = "share"
            new = None if hit is None else self._with_mark(rec, hit, "foreign_open")
            return new, new is not None
        return self._change(fn)

    @staticmethod
    def _with_seen(rec: Rec, by: ExposedBy, m_gen: Gen) -> Rec | None:
        if int(m_gen) <= 0:
            return None
        if by == "code":
            return None if rec.seen_code == int(m_gen) else replace(rec, seen_code=int(m_gen))
        return None if rec.seen_share == int(m_gen) else replace(rec, seen_share=int(m_gen))

    def exposed_mark(self, by: ExposedBy, m_gen: Gen) -> bool:
        def fn(rec: Rec) -> tuple[Rec | None, bool]:
            new = self._with_seen(rec, by, m_gen)
            return new, new is not None
        return self._change(fn)

    def exposed(self) -> StExposed | None:
        rec = self._keys()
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
        if not isinstance(op, _ACTS):
            raise TypeError(f"не действие ключей: {type(op).__name__}")

        def fn(rec: Rec) -> tuple[Rec | None, KeysDone]:
            was = rec.outcome(key)
            if was is not None:
                return None, was                     # повтор после перезапуска или повтор движка: прежний исход
            new, done = self._act(rec, op)
            return new.with_done(key, done), done
        return Event(EV_DONE, self._change(fn))

    def _act(self, rec: Rec, op: KeysAct) -> tuple[Rec, KeysDone]:
        """(запись после действия, исход)."""
        if isinstance(op, KeysRenew):
            if not rec.has:
                return rec, KeysDone("renew", False, _NONE)
            rec = self._renewed(rec, code=op.code)
            return rec, KeysDone("renew", True, self._info(rec))
        if isinstance(op, KeysNewK):
            if not rec.has:
                return rec, KeysDone("new_k", False, _NONE)
            rec = replace(rec, k=self._rand(K_LEN), k_gen=rec.k_gen + 1)
            return rec, KeysDone("new_k", True, self._info(rec))
        if isinstance(op, KeysForeign):
            exp = self._marked(rec)
            if not rec.has or (op.own_go and exp is None):
                return rec, KeysDone("foreign", False, self._info(rec))
            # по точкам вторая сторона узнала `Mq` и `M` — новый `M`, код прежний; по коду — узнала `Mc`: и прямая
            # кода с кодом заново
            rec = self._renewed(rec, code=op.by_code or (exp is not None and exp.by == "code"))
            return rec, KeysDone("foreign", True, self._info(rec))
        rec = self._with_seen(rec, op.by, op.m_gen) or rec
        return rec, KeysDone("exposed", False, self._info(rec))


__all__ = ["Keys"]
