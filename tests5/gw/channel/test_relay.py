"""Резервная копия сервера из чата бота шлюза: вид файла узнаёт агент, приём отвечает сразу состоянием передачи,
копия едет частями `rst_part`, исход (ответ `rst_done`, молчание, обрыв) доводит такт `gw.channel.relay` ровно
одним событием `evt_gateway_copy_relay`; одна передача за раз; отказы входа — кодами.

Цена ошибки: копия сервера (с ключами) не доходит, а администратору сказано «принято»; вызов висит дольше своего
класса и человек видит «не ответил» при удачной передаче; медленная отправка съедает срок ответа сервера; части
идут дальше после сказанного исхода; две передачи перемешивают части и сервер собирает мусор; исход звучит дважды
или ни разу (перезапуск агента посреди передачи); чужой файл уходит серверу как копия; копия крупнее предела Bot API
забивает канал.
"""
from __future__ import annotations

import os
from typing import Any

import pytest

from awgbot.agent.gw.channel import session
from awgbot.agent.gw.channel.model import RELAY_WAIT_S, Relay
from awgbot.agent.gw.channel.relay import LOOK_S
from awgbot.agent.gw.channel.store import Store
from awgbot.agent.wire.gwchan import reasons, relay
from awgbot.proto.errors import ApiError
from tests5.kit import refused

from ._make import Ch, wait

HEAD = b"AWGBK1"                                     # догадка: начало резервной копии сервера (формат 1)
NAME = "awg-bot-backup-main-20260115_120000.tgz.enc"


def _file(tmp_path, name: str, data: bytes, size: int | None = None) -> int:
    path = tmp_path / name
    path.write_bytes(data)
    if size is not None:
        os.truncate(path, size)
    return os.open(path, os.O_RDONLY)


def _blob(n: int = relay.PART + 500) -> bytes:
    return HEAD + b"\x5a" * (n - len(HEAD))


def _why(e: BaseException) -> tuple[str, Any]:
    assert isinstance(e, ApiError), e
    return e.name, e.data.get("why")


def _record(ch: Ch) -> tuple[str, dict[str, Any]]:
    return Store(ch.st.kernel).relay()


def _start(ch: Ch, tmp_path, name: str, blob: bytes, file_name: str = NAME):
    """Принять передачу и пустить ход такта исхода (его будит приём)."""
    got = ch.api.backup_relay(_file(tmp_path, name, blob), file_name)
    assert "gw.channel.relay" in ch.st.sched.woken(), "приём не разбудил такт исхода"
    return got, ch.relay_tick()


def _waits_for_the_answer(ch: Ch, n: int = 1) -> bool:
    """Такт стоит в ожидании ответа сервера сроком `RELAY_WAIT_S` (шов ожидания сборки)."""
    return ch.waiter.wait_term(RELAY_WAIT_S, n)


# ── приём: ответ состоянием, отказы входа ────────────────────────────────────

@pytest.mark.parametrize("data, why", [(b"", "empty"), (None, "foreign")], ids=["empty", "foreign"])
def test_the_kind_of_the_file_is_judged_before_the_link(ch, tmp_path, data, why):
    """Порядок проверок: вид файла — раньше «нет связи»."""
    ch.run()
    body = data if data is not None else b"DUMMY plain text, not a backup\n" * 100
    e = refused(ch.api.backup_relay, _file(tmp_path, "z.bin", body), NAME if data is not None else "notes.txt")
    assert _why(e) == ("failed", why), e


def test_busy_and_offline_refuse_before_the_copy_is_cut_into_parts(ch, tmp_path, monkeypatch):
    """Занятость и связь — до нарезки: второй файл во время передачи и файл без связи частей не строят."""
    calls: list[str] = []
    split = relay.split

    def spy(blob, name):
        calls.append(name)
        return split(blob, name)
    monkeypatch.setattr(relay, "split", spy)
    ch.run()
    e = refused(ch.api.backup_relay, _file(tmp_path, "x1.enc", _blob()), NAME)
    assert _why(e) == ("unavailable", "offline") and calls == [], calls
    srv = ch.open()
    _, t = _start(ch, tmp_path, "x2.enc", _blob())
    _, parts = srv.relay_parts()
    e = refused(ch.api.backup_relay, _file(tmp_path, "x3.enc", _blob()), NAME)
    assert _why(e) == ("busy", "relay") and len(calls) == 1, calls
    srv.say("rst_done", {"id": parts[0]["id"], "ok": True})
    assert t.done()


def test_without_a_session_the_relay_is_unavailable_and_nothing_is_written(ch, tmp_path):
    ch.run()
    e = refused(ch.api.backup_relay, _file(tmp_path, "a.enc", _blob()), NAME)
    assert _why(e) == ("unavailable", "offline"), e
    assert _record(ch) == ("", {}) and ch.api.relay() is None
    ch.st.tick("gw.channel.relay")
    assert ch.relay_events() == []


def test_the_relay_answers_at_once_with_its_state_and_ends_with_one_event(ch, tmp_path):
    srv = ch.open()
    srv.peer.hold(0)                             # ни одна часть не сдаётся: ответ — до сервера
    blob = _blob(2 * relay.PART + 10)
    got, t = _start(ch, tmp_path, "b.enc", blob)
    since = ch.clock.moment()
    assert got == Relay(phase="sending", since=since), got
    assert ch.api.relay() == Relay(phase="sending", since=since)
    srv.peer.release()
    asm, parts = srv.relay_parts()
    assert asm.blob() == blob and asm.name == NAME and len(parts) == 3
    assert _waits_for_the_answer(ch) and ch.api.relay() == Relay(phase="answer", since=since)
    assert ch.relay_events() == [], "исход сказан до ответа сервера"
    srv.say("rst_done", {"id": parts[0]["id"], "ok": True})
    assert t.done() and t.error == [], t.error
    assert ch.relay_events() == [("done", {})]
    assert ch.api.relay() is None and _record(ch) == ("", {})


def test_the_record_holds_only_the_number_and_the_moment(ch, tmp_path):
    srv = ch.open()
    srv.peer.hold(0)
    _, t = _start(ch, tmp_path, "r.enc", _blob())
    raw, rec = _record(ch)
    assert set(rec) == {"id", "at"} and rec["at"] == ch.clock.moment(), rec
    assert len(raw) < 128, "в записи передачи — больше номера и момента"
    srv.peer.release()
    _, parts = srv.relay_parts()
    assert rec["id"] == parts[0]["id"]
    srv.say("rst_done", {"id": parts[0]["id"], "ok": True})
    assert t.done()


# ── исходы ───────────────────────────────────────────────────────────────────

def test_the_answer_term_counts_from_the_last_part(ch, tmp_path):
    """Части идут дольше `RELAY_WAIT_S`, сервер отвечает через 100 с после последней — удача, не обрыв."""
    srv = ch.open()
    srv.peer.hold(1)
    _, t = _start(ch, tmp_path, "s.enc", _blob(3 * relay.PART))
    assert ch.waiter.wait_term(LOOK_S), "такт не встал в ожидание отправки"
    ch.advance(RELAY_WAIT_S + 30)
    assert not t.done(0.05) and ch.relay_events() == [], "медленная отправка съела срок ответа"
    srv.peer.release()
    _, parts = srv.relay_parts()
    assert _waits_for_the_answer(ch)
    ch.advance(100)
    srv.say("rst_done", {"id": parts[0]["id"], "ok": True})
    assert t.done() and ch.relay_events() == [("done", {})], ch.relay_events()


def test_a_silent_server_is_no_answer_after_its_term_and_the_session_stays(ch, tmp_path):
    srv = ch.open()
    _, t = _start(ch, tmp_path, "j.enc", _blob())
    srv.relay_parts()
    assert _waits_for_the_answer(ch)
    ch.advance(RELAY_WAIT_S - 1)
    assert not t.done(0.05) and ch.relay_events() == [], "исход раньше срока ответа"
    ch.advance(2)
    assert t.done(), "такт висит дольше срока ответа сервера"
    assert ch.relay_events() == [("failed", {"reason": "no_answer"})], ch.relay_events()
    assert not srv.peer.closed and ch.api.state().online, "срок ответа на копию закрыл сессию"


def test_a_break_mid_transfer_is_cut(ch, tmp_path):
    """Ушла часть, а не вся копия: «связь оборвалась» — человек присылает файл снова."""
    srv = ch.open()
    srv.peer.hold(1)
    _, t = _start(ch, tmp_path, "f.enc", _blob(3 * relay.PART))
    srv.take("rst_part")
    srv.peer.close()
    assert t.done(), "обрыв посреди передачи повесил такт"
    assert ch.relay_events() == [("failed", {"reason": "cut"})], ch.relay_events()


def test_a_break_after_everything_went_is_no_answer(ch, tmp_path):
    """Все части ушли, ответа нет — сервер мог успеть принять копию: это не «оборвалась передача»."""
    srv = ch.open()
    _, t = _start(ch, tmp_path, "g.enc", _blob())
    srv.relay_parts()
    assert _waits_for_the_answer(ch)
    srv.peer.close()
    assert t.done()
    assert ch.relay_events() == [("failed", {"reason": "no_answer"})], ch.relay_events()


def test_a_server_refusal_comes_with_the_server_code(ch, tmp_path):
    srv = ch.open()
    _, t = _start(ch, tmp_path, "c.enc", _blob())
    _, parts = srv.relay_parts()
    srv.say("rst_done", {"id": parts[0]["id"], "ok": False,
                         "why": reasons.pack_reason("rst", reasons.Reason("rate", n=60))})
    assert t.done()
    assert ch.relay_events() == [("failed", {"reason": "refused", "code": "rate", "n": 60})], ch.relay_events()


def test_a_refusal_carries_what_it_is_about(ch, tmp_path):
    """Осмотр копии на сервере не прошёл: причина осмотра едет кодом в `k`; не по форме кода — не едет, а исход
    всё равно звучит."""
    srv = ch.open()
    for name, about, want in (("c1.enc", "wrong_phrase", {"k": "wrong_phrase"}), ("c2.enc", "Not A Code!", {})):
        _, t = _start(ch, tmp_path, name, _blob())
        _, parts = srv.relay_parts()
        srv.say("rst_done", {"id": parts[0]["id"], "ok": False,
                             "why": reasons.pack_reason("rst", reasons.Reason("unreadable", k=about))})
        assert t.done()
        assert ch.relay_events()[-1] == ("failed", {"reason": "refused", "code": "unreadable", **want})


def test_an_answer_before_the_last_part_stops_the_parts_in_the_queue(ch, tmp_path):
    """Сервер отказал, пока части ещё стоят в очереди отправки: после исхода они не идут (ушла разве что та, что
    уже писалась в сокет)."""
    srv = ch.open()
    srv.peer.hold(0)
    _, t = _start(ch, tmp_path, "w.enc", _blob(4 * relay.PART))
    tid = _record(ch)[1]["id"]
    srv.say("rst_done", {"id": tid, "ok": False, "why": reasons.pack_reason("rst", reasons.Reason("superseded"))})
    assert t.done() and ch.relay_events() == [("failed", {"reason": "refused", "code": "superseded"})]
    srv.peer.release()
    went = [m.kind for m in ch.mark()].count("rst_part")
    assert went <= 1, f"после исхода ушло частей: {went} из 4"


def test_after_the_outcome_no_part_goes_further(ch, tmp_path, monkeypatch):
    """Итог ставит «ответил раньше»: очередь отправки сессии оставшиеся части не шлёт."""
    answered: list[Any] = []
    put_parts = session.Sess.put_parts

    def spy(self, kind, bodies, done, sent):
        answered.append(done)
        return put_parts(self, kind, bodies, done, sent)
    monkeypatch.setattr(session.Sess, "put_parts", spy)
    srv = ch.open()
    _, t = _start(ch, tmp_path, "o.enc", _blob())
    srv.relay_parts()
    assert _waits_for_the_answer(ch)
    ch.advance(RELAY_WAIT_S + 1)
    assert t.done() and ch.relay_events() == [("failed", {"reason": "no_answer"})]
    assert len(answered) == 1 and answered[0].is_set(), "итог не остановил отправку частей"
    assert [m.kind for m in ch.mark()] == [], "после итога ушло ещё что-то"


# ── одна за раз, перезапуск, остановка ───────────────────────────────────────

def test_one_relay_at_a_time_and_busy_ends_only_after_the_event(ch, tmp_path):
    srv = ch.open()
    seen: list[Any] = []
    emit = ch.st.events.emit

    def watched(kind, variant="", fields=None, **kw):
        seen.append(ch.api.relay())
        return emit(kind, variant, fields, **kw)
    ch.st.events.emit = watched
    _, t = _start(ch, tmp_path, "h.enc", _blob())
    _, parts = srv.relay_parts()
    e = refused(ch.api.backup_relay, _file(tmp_path, "i.enc", _blob()), NAME)
    assert _why(e) == ("busy", "relay"), e
    srv.say("rst_done", {"id": parts[0]["id"], "ok": True})
    assert t.done() and ch.relay_events() == [("done", {})]
    assert len(seen) == 1 and seen[0] is not None, "занятость снята раньше события"
    assert ch.api.relay() is None
    _, t2 = _start(ch, tmp_path, "k.enc", _blob())
    _, parts = srv.relay_parts()
    srv.say("rst_done", {"id": parts[0]["id"], "ok": True})
    assert t2.done() and ch.relay_events() == [("done", {}), ("done", {})]


def test_one_event_per_accepted_relay(ch, tmp_path):
    srv = ch.open()
    _, t = _start(ch, tmp_path, "p.enc", _blob())
    _, parts = srv.relay_parts()
    srv.say("rst_done", {"id": parts[0]["id"], "ok": True})
    srv.say("rst_done", {"id": parts[0]["id"], "ok": False})
    assert t.done()
    ch.st.tick("gw.channel.relay")
    ch.st.tick("gw.channel.relay")
    assert ch.relay_events() == [("done", {})]


def test_a_record_left_by_a_restart_ends_with_one_cut(make, tmp_path):
    """Агент перезапущен посреди передачи: запись в базе без передачи в памяти — один `cut` на старте. Новый
    процесс — новая сборка над той же записью (стенд поднимает базу заново — запись переносится как есть)."""
    first = make()
    srv = first.open()
    srv.peer.hold(0)
    first.api.backup_relay(_file(tmp_path, "q.enc", _blob()), NAME)
    raw, rec = _record(first)
    assert raw, "приём не записал намерение"
    first.close()
    again = make(clock=first.clock)
    store = Store(again.st.kernel)
    with store.tx():
        store.relay_put(str(rec["id"]), str(rec["at"]))
    assert again.relay_events() == []
    again.st.tick("gw.channel.relay")
    again.st.tick("gw.channel.relay")
    assert again.relay_events() == [("failed", {"reason": "cut"})], again.relay_events()
    assert _record(again) == ("", {}) and again.api.relay() is None


def test_a_relay_before_the_start_tick_waits_for_the_old_outcome(ch, tmp_path):
    """Запись прежней передачи без её памяти ещё не сказана: новая — `busy`, такт говорит `cut`, затем новая идёт."""
    srv = ch.open()
    store = Store(ch.st.kernel)
    with store.tx():
        store.relay_put("0123456789ab", ch.clock.moment())
    e = refused(ch.api.backup_relay, _file(tmp_path, "t.enc", _blob()), NAME)
    assert _why(e) == ("busy", "relay"), e
    assert "gw.channel.relay" in ch.st.sched.woken()
    ch.st.tick("gw.channel.relay")
    assert ch.relay_events() == [("failed", {"reason": "cut"})]
    _, t = _start(ch, tmp_path, "u.enc", _blob())
    _, parts = srv.relay_parts()
    srv.say("rst_done", {"id": parts[0]["id"], "ok": True})
    assert t.done() and ch.relay_events() == [("failed", {"reason": "cut"}), ("done", {})]


def test_a_stopping_agent_leaves_the_outcome_to_the_next_start(ch, tmp_path):
    srv = ch.open()
    _, t = _start(ch, tmp_path, "v.enc", _blob())
    srv.relay_parts()
    assert _waits_for_the_answer(ch)
    assert ch.runner is not None and ch.runner.halt(2.0)
    assert t.done() and t.error == [], t.error
    assert ch.relay_events() == [], "останавливающийся агент решил исход"
    assert _record(ch)[0], "запись снята без исхода"


# ── вид файла ────────────────────────────────────────────────────────────────

def test_an_empty_file_is_refused_and_nothing_goes(ch, tmp_path):
    ch.open()
    e = refused(ch.api.backup_relay, _file(tmp_path, "d.enc", b""), NAME)
    assert _why(e) == ("failed", "empty"), e
    assert [m.kind for m in ch.mark()] == []


def test_a_file_over_twenty_megabytes_is_refused_and_nothing_goes(ch, tmp_path):
    ch.open()
    e = refused(ch.api.backup_relay, _file(tmp_path, "e.enc", HEAD, size=relay.MAX_BYTES + 1), NAME)
    assert _why(e) == ("failed", "big"), e
    assert [m.kind for m in ch.mark()] == []


@pytest.mark.parametrize("name, why", [(NAME, "big"), ("notes.txt", "foreign")], ids=["copy", "foreign"])
def test_the_relay_limit_is_the_wire_limit(ch, tmp_path, monkeypatch, name, why):
    """Предел файла у шлюза — тот же, что у нарезки и сборки на сервере: подменённый в проводе предел действует
    на шлюзе сразу; файл на байт длиннее — отказ с видом и ничего не уходит."""
    ch.open()
    monkeypatch.setattr(relay, "MAX_BYTES", 4096)
    e = refused(ch.api.backup_relay, _file(tmp_path, "n.enc", _blob(4097)), name)
    assert _why(e) == ("failed", why), e
    assert [m.kind for m in ch.mark()] == []


def test_a_foreign_file_is_refused_and_nothing_goes(ch, tmp_path):
    ch.open()
    e = refused(ch.api.backup_relay, _file(tmp_path, "notes.txt", b"DUMMY plain text, not a backup\n" * 100),
                "notes.txt")
    assert _why(e) == ("failed", "foreign"), e
    assert [m.kind for m in ch.mark()] == []


def test_a_copy_named_as_a_gateway_copy_goes_like_a_server_copy(ch, tmp_path):
    """Вида копии по имени нет: файл с подписью копии уходит серверу частями, что в нём — решает сервер."""
    srv = ch.open()
    name = "awg-bot-backup-gw-20260115_120000.tgz.enc"
    blob = _blob()
    _, t = _start(ch, tmp_path, name, blob, name)
    asm, parts = srv.relay_parts()
    assert asm.blob() == blob and asm.name == name and len(parts) == 2
    srv.say("rst_done", {"id": parts[0]["id"], "ok": True})
    assert t.done() and ch.relay_events() == [("done", {})]


@pytest.mark.parametrize("name, data", [
    ("awg-gw-bundle.sh", b"#!/bin/sh\n# awg-gw-bundle DUMMY\n" * 50),
    ("x.bin", b"AWGGWB1\n" + b"\x5a" * 600),
], ids=["bundle-name", "bundle-head"])
def test_a_gateway_configuration_file_is_foreign_and_nothing_goes(ch, tmp_path, name, data):
    ch.open()
    e = refused(ch.api.backup_relay, _file(tmp_path, "h.bin", data), name)
    assert _why(e) == ("failed", "foreign"), e
    assert [m.kind for m in ch.mark()] == []


def test_nothing_is_kept_on_the_gateway(ch, tmp_path):
    """Копия на шлюзе не хранится: после передачи в каталоге данных агента нет её байт."""
    srv = ch.open()
    blob = _blob()
    src = tmp_path / "src"
    src.mkdir()
    _, t = _start(ch, src, "m.enc", blob)
    _, parts = srv.relay_parts()
    srv.say("rst_done", {"id": parts[0]["id"], "ok": True})
    assert t.done() and wait(lambda: ch.api.relay() is None)
    for path in ch.tmp_path.rglob("*"):
        if path.is_file():
            assert blob[:4096] not in path.read_bytes(), f"копия осталась на шлюзе: {path}"
