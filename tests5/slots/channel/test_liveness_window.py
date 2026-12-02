"""«На связи» против снимка базы (`channel`, `channels`): строка канала читается снимком базы, сессии — реестром в
памяти. Реестр читается до снимка: сессия, которую он назвал живой, к этому времени уже записана (запись о сессии
коммитится раньше, чем сессия встаёт живой), и снимок, начатый после, эту запись видит. Сессия, чьей записи в снимке
нет, закрылась, пока читали, — «на связи» не говорится. Итог: «на связи» — всегда с моментом открытия сессии.

Цена ошибки: сессия, открывшаяся, пока читается строка, даёт «на связи» без момента открытия — вернувшийся шлюз
судится без минуты на ответ, как молчащий; закрывшаяся — «на связи» без сессии.
"""
from __future__ import annotations

from contextlib import contextmanager

import pytest

from tests5.slots._gw import again
from tests5.slots._make import moment

from ._make import until

READS = {"channel": lambda w: w.slots.channel(1), "channels": lambda w: w.slots.channels()[0]}


def _store(w):
    return w.built.api._ctx.parts.channel._ctx.store


def _on_next_snapshot(w, monkeypatch, fn, *, inside):
    """Один раз на следующем снимке базы слотов: `fn` — сразу после входа в снимок (`inside`) либо перед ним."""
    store = _store(w)
    real = store.snapshot
    left = [fn]

    @contextmanager
    def snap():
        todo = left.pop() if left else None
        if todo is not None and not inside:
            todo()
        with real():
            if todo is not None and inside:
                todo()
            yield
    monkeypatch.setattr(store, "snapshot", snap)


def _since(w):
    return (_store(w).state.obj("gwlink_session", 1) or {}).get("since")


@pytest.mark.parametrize("read", READS)
def test_a_session_opened_after_the_snapshot_began_is_not_online_without_its_moment(w, monkeypatch, read):
    w.usable_slot(1)
    w.live(1)
    w.listen()
    _on_next_snapshot(w, monkeypatch, lambda: w.session(1), inside=True)
    ch = READS[read](w)
    assert not (ch.online and ch.since is None), "сессия без записи в снимке названа «на связи» без момента"
    assert ch.online is False
    ch = READS[read](w)
    assert (ch.online, ch.since) == (True, moment(w.clock.now())), "следующее чтение не увидело открытую сессию"


@pytest.mark.parametrize("read", READS)
def test_a_session_closed_after_the_registry_was_read_is_not_online(w, monkeypatch, read):
    w.usable_slot(1)
    w.live(1)
    w.listen()
    conn, _ = w.session(1)

    def close():
        conn.close()
        assert until(lambda: _since(w) is None), "запись о сессии не снялась вслед за шлюзом"
    _on_next_snapshot(w, monkeypatch, close, inside=False)
    ch = READS[read](w)
    assert (ch.online, ch.since) == (False, None), "закрытая сессия названа «на связи»"


@pytest.mark.parametrize("read", READS)
def test_a_session_displaced_after_the_registry_was_read_names_the_moment_of_the_new_one(w, monkeypatch, read):
    gw = w.usable_slot(1)
    w.live(1)
    w.listen()
    w.session(1)
    at = moment(w.clock.shift(minutes=1))

    def displace():
        w.session(1, again(gw))
        assert until(lambda: _since(w) == at), "новая сессия не записала своё открытие"
    _on_next_snapshot(w, monkeypatch, displace, inside=False)
    ch = READS[read](w)
    assert (ch.online, ch.since) == (True, at), "вытеснение назвало момент прежней сессии"
