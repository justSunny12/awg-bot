"""Токенная часть такта хвостов под замком переходов, одно чтение файла секретов на проход, токен заявки после кода
и при откате, «бот занят» без хвостов, последний ввод токена, вид заявки с введённым токеном.

Цена ошибки: такт, разбуженный коммитом верного кода, снимает только что введённый токен заявки или свежий токен
нового слота, затирает введённый на сервере токен переносом прежнего — шлюз остаётся без бота или на чужом; файл
секретов читается на каждое имя; токен, введённый после кода, становится хвостом, а откат отметки оставляет новый
токен уехать шлюзу; хвост чужой заявки запрещает годный бот; верный код увозит шлюзу не последний введённый токен;
экран не знает, что токен к заявке уже введён.
"""
from __future__ import annotations

import logging
import sqlite3
import threading

import pytest

from awgbot.agent.slots import _slot, _tails, starts
from awgbot.agent.slots import model as m
from awgbot.agent.slots.cfg import desired
from awgbot.agent.wire.gwchan import doc
from awgbot.proto.errors import ApiError

from .._make import TOKEN, why
from ._make import GW_ME, JOIN_TTL_S, OTHER_BOT_TOKEN, SAME_BOT_TOKEN, Session, code_for, first_of, three_slots
from .test_join_token import NEW_ME, SLOT_1, JOIN_1, _replace_with_new_token

STALE_TOKEN = "1234567893:DUMMYstaleDUMMYstaleDUMMYstaleDUMM"     # секрет слота без строки — хвост


def _ctx(w):
    return w.built.api._ctx


def _bot_section(w, n):
    ctx = _ctx(w)
    with ctx.store.snapshot():
        return desired.want(ctx, ctx.store.rows.get(int(n))).sections.get("bot")


def _code_of(w, j):
    gw = w.gws[j.slot]
    eph = first_of(Session(w, gw, j.slot).send(gw.join_hello(j.id)), "join_eph")
    return code_for(gw, eph, j.id)


def _pending_carry(w, monkeypatch):
    """Замена с новым токеном, код принят, перенос после коммита не удался: токен заявки ждёт такта."""
    j = _replace_with_new_token(w)
    code = _code_of(w, j)
    secrets = _ctx(w).secrets
    real = secrets.put
    with monkeypatch.context() as mp:
        mp.setattr(secrets, "put", lambda k, v: (_ for _ in ()).throw(OSError(5, "DUMMY")) if k == SLOT_1
                   else real(k, v))
        with w.acts():
            assert w.slots.join_code(1, j.id, code).result == "ok"
    assert (w.secrets().get(SLOT_1), w.secrets().get(JOIN_1)) == (TOKEN, OTHER_BOT_TOKEN)


class _Race:
    """Такт идёт в своём потоке и встаёт в выбранной точке (`pause`) — между решением и шагом; соперник идёт в своём.
    Замок переходов обёрнут: `moved` — соперник либо упёрся в замок, либо дошёл до конца. Без сна: только события."""

    def __init__(self, w, monkeypatch):
        self.ctx = _ctx(w)
        self.paused, self.go, self.moved = threading.Event(), threading.Event(), threading.Event()
        self.tick: threading.Thread | None = None
        real, race = self.ctx.live.lock, self

        class Lock:
            def __enter__(self):
                if not real.acquire(blocking=False):
                    race.moved.set()
                    real.acquire()
                return self

            def __exit__(self, *exc):
                real.release()

            def acquire(self, *a, **k):
                return real.acquire(*a, **k)

            def release(self):
                real.release()
        monkeypatch.setattr(self.ctx.live, "lock", Lock())

    def pause(self, monkeypatch, op, name):
        secrets = self.ctx.secrets
        real = getattr(secrets, op)

        def hooked(key, *a):
            if key == name and threading.current_thread() is self.tick and not self.paused.is_set():
                self.paused.set()
                assert self.go.wait(10)
            return real(key, *a)
        monkeypatch.setattr(secrets, op, hooked)

    def run(self, rival):
        errors: list[BaseException] = []

        def guarded(fn):
            def body():
                try:
                    fn()
                except BaseException as e:                # noqa: BLE001 — исход соперника — в основной поток
                    errors.append(e)
                finally:
                    self.moved.set()
            return body
        self.tick = threading.Thread(target=guarded(lambda: starts.links(self.ctx)))
        self.tick.start()
        assert self.paused.wait(10), "такт не дошёл до точки остановки"
        self.moved.clear()
        other = threading.Thread(target=guarded(rival))
        other.start()
        assert self.moved.wait(10)
        self.go.set()
        self.tick.join(10)
        other.join(10)
        assert not self.tick.is_alive() and not other.is_alive()
        if errors:
            raise errors[0]


# ── такт хвостов посреди чужого шага ─────────────────────────────────────────

def test_the_tick_keeps_a_join_token_put_while_it_was_dropping_a_tail(make, monkeypatch):
    w = make(settings=three_slots())
    w.slot(1)
    with w.acts():
        w.slots.join_bot_put(2, TOKEN)
    w.clock.shift(seconds=JOIN_TTL_S + 60)               # прежний токен заявки — хвост
    race = _Race(w, monkeypatch)
    race.pause(monkeypatch, "drop", "GW_JOIN_BOT_TOKEN_2")

    def rival():
        with w.acts():
            w.slots.join_bot_put(2, SAME_BOT_TOKEN)
    race.run(rival)
    assert w.secrets().get("GW_JOIN_BOT_TOKEN_2") == SAME_BOT_TOKEN, "такт снял токен, введённый посреди его шага"


def test_the_tick_keeps_the_fresh_slot_token_of_a_new_number(make, monkeypatch):
    w = make(settings=three_slots())
    w.slot(1)
    j = w.issue().join
    with w.acts():
        w.slots.join_bot_put(j.slot, OTHER_BOT_TOKEN)
    w.token_put(j.slot, STALE_TOKEN)
    code = _code_of(w, j)
    race = _Race(w, monkeypatch)
    race.pause(monkeypatch, "drop", f"GW_BOT_TOKEN_{j.slot}")

    def rival():
        with w.acts():
            assert w.slots.join_code(j.slot, j.id, code).result == "ok"
    race.run(rival)
    assert w.secrets().get(f"GW_BOT_TOKEN_{j.slot}") == OTHER_BOT_TOKEN, "такт снял токен слота, ставший живым"
    assert w.secrets().get(f"GW_JOIN_BOT_TOKEN_{j.slot}") is None


def test_the_tick_carry_does_not_overwrite_a_token_put_on_the_server(w, monkeypatch):
    _pending_carry(w, monkeypatch)
    race = _Race(w, monkeypatch)
    race.pause(monkeypatch, "put", SLOT_1)

    def rival():
        with w.acts():
            w.slots.bot_put(1, SAME_BOT_TOKEN, GW_ME)
    race.run(rival)
    assert w.secrets().get(SLOT_1) == SAME_BOT_TOKEN, "перенос затёр токен, введённый на сервере"
    assert _bot_section(w, 1) == doc.BotSec(p="telegram", token=SAME_BOT_TOKEN)


def test_two_carries_move_the_token_once_and_quietly(w, monkeypatch, caplog):
    _pending_carry(w, monkeypatch)
    race = _Race(w, monkeypatch)
    race.pause(monkeypatch, "put", SLOT_1)
    caplog.set_level(logging.WARNING, logger="awgbot.agent.slots")
    caplog.clear()                                        # отказ переноса при коде — подготовка, не предмет
    race.run(lambda: race.ctx.parts.bot.carry(m.SlotId(1)))
    assert (w.secrets().get(SLOT_1), w.secrets().get(JOIN_1)) == (OTHER_BOT_TOKEN, None)
    assert not [r for r in caplog.records if "не перенесён" in r.getMessage()], "второй перенос — ложный отказ"


# ── одно чтение файла на проход ──────────────────────────────────────────────

def _count(monkeypatch, w):
    secrets = _ctx(w).secrets
    got = {"read": 0, "write": 0}
    for op, kind in (("get", "read"), ("items", "read"), ("put", "write"), ("drop", "write")):
        real = getattr(secrets, op)

        def counted(*a, _real=real, _kind=kind):
            got[_kind] += 1
            return _real(*a)
        monkeypatch.setattr(secrets, op, counted)
    return got


def test_the_tick_and_the_tails_read_the_secret_file_once(make, monkeypatch):
    w = make(settings=three_slots())
    for n in (1, 2, 3):
        w.slot(n)
        w.token_put(n, f"12345678{n}0:DUMMYdummyDUMMYdummyDUMMYdummyDUM")
    got = _count(monkeypatch, w)
    starts.links(_ctx(w))
    assert got == {"read": 1, "write": 0}, "такт читает файл секретов на каждое имя"
    got.update(read=0)
    _tails.numbers(_ctx(w))
    assert got["read"] == 1


def test_a_right_code_reads_the_secret_file_once(w, monkeypatch):
    j = _replace_with_new_token(w)
    code = _code_of(w, j)
    got = _count(monkeypatch, w)
    with w.acts():
        assert w.slots.join_code(1, j.id, code).result == "ok"
    assert got == {"read": 1, "write": 2}, "верный код перечитывает файл секретов"


def test_a_token_check_reads_the_secret_file_once(make, monkeypatch):
    w = make(settings=three_slots())
    for n in (1, 2, 3):
        w.slot(n)
    monkeypatch.setattr(_slot, "later", lambda *a: None)  # документ после записи читает свой токен — не проверка
    got = _count(monkeypatch, w)
    with w.acts():
        w.slots.bot_put(1, TOKEN, GW_ME)
    assert got["read"] == 1


def test_an_unreadable_secret_file_refuses_the_bot_read_by_contract(w, monkeypatch):
    w.slot(1)
    monkeypatch.setattr(_ctx(w).secrets, "get", lambda k: (_ for _ in ()).throw(OSError(5, "DUMMY")))
    with pytest.raises(ApiError) as e:
        w.slots.bot(1)
    assert why(e) == ("failed", m.BOT) and e.value.data.get("bot") == "refused"


# ── токен к заявке после кода и при откате отметки ───────────────────────────

def test_a_token_after_the_code_is_refused_as_joined(w):
    j = _replace_with_new_token(w)
    with w.acts():
        assert w.slots.join_code(1, j.id, _code_of(w, j)).result == "ok"
    with w.acts(), pytest.raises(ApiError) as e:
        w.slots.join_bot_put(1, SAME_BOT_TOKEN)
    assert why(e) == ("failed", m.JOINED)
    assert w.secrets().get(JOIN_1) is None, "токен после кода записан: через срок он стал бы хвостом"


@pytest.mark.parametrize("before", [None, OTHER_BOT_TOKEN])
def test_a_refused_mark_leaves_the_join_secret_as_it_was(w, monkeypatch, before):
    w.slot(1)
    w.token_put(1)                                       # бот у слота: секрета заявки до ввода нет
    w.issue(kind="replace", slot=1)
    if before is not None:
        with w.acts():
            w.slots.join_bot_put(1, before)
    monkeypatch.setattr(_ctx(w).parts.join, "bot_hold",
                        lambda *a: (_ for _ in ()).throw(sqlite3.OperationalError("DUMMY disk I/O error")))
    with w.acts(), pytest.raises(sqlite3.OperationalError):
        w.slots.join_bot_put(1, SAME_BOT_TOKEN)
    assert w.secrets().get(JOIN_1) == before, "откат отметки оставил новый секрет заявки"


def test_a_busy_base_refuses_before_the_secret_file(w, monkeypatch):
    w.slot(1)
    w.token_put(1)                                       # бот у слота: секрета заявки до ввода нет
    w.issue(kind="replace", slot=1)
    store = _ctx(w).store
    real = store.tx

    def tx(*, immediate=False):
        if immediate:
            raise sqlite3.OperationalError("DUMMY database is locked")
        return real(immediate=immediate)
    monkeypatch.setattr(store, "tx", tx)
    got = _count(monkeypatch, w)
    with w.acts(), pytest.raises(sqlite3.OperationalError):
        w.slots.join_bot_put(1, OTHER_BOT_TOKEN)
    assert got["write"] == 0 and w.secrets().get(JOIN_1) is None


# ── «бот занят», последний ввод, вид заявки ──────────────────────────────────

@pytest.mark.parametrize("op, n", [("join_bot_put", 3), ("bot_put", 1)])
def test_a_tail_join_token_of_another_number_is_not_taken(make, op, n):
    w = make(settings=three_slots())
    w.slot(1)
    with w.acts():
        w.slots.join_bot_put(2, TOKEN)
    w.clock.shift(seconds=JOIN_TTL_S + 60)               # отметка истекла, заявки нет: секрет номера 2 — хвост
    with w.acts():
        getattr(w.slots, op)(n, SAME_BOT_TOKEN)


def test_a_server_token_during_the_join_wins_after_the_code(w):
    j = _replace_with_new_token(w)
    with w.acts():
        w.slots.bot_put(1, SAME_BOT_TOKEN, GW_ME)
    assert w.secrets().get(JOIN_1) is None, "токен заявки пережил ввод токена слота"
    got = w.slots.join(1)
    assert got is not None and (got.bot_token, got.bot_me) == (False, None)
    with w.acts():
        assert w.slots.join_code(1, j.id, _code_of(w, j)).result == "ok"
    assert w.secrets().get(SLOT_1) == SAME_BOT_TOKEN
    assert _bot_section(w, 1) == doc.BotSec(p="telegram", token=SAME_BOT_TOKEN), "шлюзу уехал не последний ввод"


def test_the_join_tells_a_token_was_put_and_its_bot(w):
    w.slot(1)
    w.token_put(1)                                       # бот у слота: секрета заявки до ввода нет
    w.issue(kind="replace", slot=1)
    got = w.slots.join(1)
    assert got is not None and (got.bot_token, got.bot_me) == (False, None)
    with w.acts():
        w.slots.join_bot_put(1, OTHER_BOT_TOKEN, NEW_ME)
    got = w.slots.join(1)
    assert got is not None and got.bot_token is True
    assert got.bot_me == m.BotIdent(provider="telegram", handle=NEW_ME.username, name=NEW_ME.name)
