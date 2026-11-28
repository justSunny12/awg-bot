"""Резервная копия сервера из чата бота шлюза: вид файла узнаёт агент, копия едет частями `rst_part` и ждёт ответа
`rst_done`, одна передача за раз, отказы — кодами.

Цена ошибки: копия сервера (с ключами) не доходит, а администратору сказано «принято»; две передачи перемешивают
части и сервер собирает мусор; чужой файл уходит серверу как копия; копия крупнее
предела Bot API забивает канал.
"""
from __future__ import annotations

import os
import threading
from typing import Any

import pytest

from awgbot.agent.gw.channel.model import RELAY_WAIT_S
from awgbot.agent.wire.gwchan import reasons, relay
from awgbot.proto.errors import ApiError
from tests5.kit import refused

from ._make import WAIT_S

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


class Relay:
    """`backup_relay` в своём потоке (операция долгая: ждёт ответа сервера)."""

    def __init__(self, ch, fd: int, name: str) -> None:
        self.result: list[Any] = []
        self.error: list[BaseException] = []
        self.thread = threading.Thread(target=self._run, args=(ch, fd, name), daemon=True)
        self.thread.start()

    def _run(self, ch, fd, name):
        try:
            self.result.append(ch.api.backup_relay(fd, name))
        except BaseException as e:            # noqa: BLE001
            self.error.append(e)

    def done(self, timeout: float = WAIT_S) -> bool:
        self.thread.join(timeout)
        return not self.thread.is_alive()


def _waits_for_the_answer(ch) -> bool:
    """Операция стоит в ожидании ответа сервера (шов ожидания сборки: срок — `RELAY_WAIT_S`)."""
    return ch.waiter.wait_asked(1) and RELAY_WAIT_S in ch.waiter.asked


def _why(e: BaseException) -> tuple[str, Any]:
    assert isinstance(e, ApiError), e
    return e.name, e.data.get("why")


def test_without_a_session_the_relay_is_offline(ch, tmp_path):
    ch.run()
    e = refused(ch.api.backup_relay, _file(tmp_path, "a.enc", _blob()), NAME)
    assert _why(e) == ("failed", "offline"), e


def test_a_server_backup_goes_in_parts_and_the_server_answer_ends_the_relay(ch, tmp_path):
    srv = ch.open()
    blob = _blob(2 * relay.PART + 10)
    r = Relay(ch, _file(tmp_path, "b.enc", blob), NAME)
    asm, parts = srv.relay_parts()
    assert asm.blob() == blob and asm.name == NAME and len(parts) == 3
    assert _waits_for_the_answer(ch) and r.thread.is_alive(), "передача кончилась, не дождавшись ответа сервера"
    srv.say("rst_done", {"id": parts[0]["id"], "ok": True})
    assert r.done(), "ответ сервера не завершил передачу"
    assert r.error == [] and r.result == [None], (r.result, r.error)


def test_a_server_refusal_comes_back_with_the_server_code(ch, tmp_path):
    srv = ch.open()
    r = Relay(ch, _file(tmp_path, "c.enc", _blob()), NAME)
    _, parts = srv.relay_parts()
    srv.say("rst_done", {"id": parts[0]["id"], "ok": False,
                         "why": reasons.pack_reason("rst", reasons.Reason("rate", n=60))})
    assert r.done()
    assert len(r.error) == 1 and _why(r.error[0]) == ("failed", "refused"), r.error
    assert r.error[0].data.get("code") == "rate", r.error[0].data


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
    r = Relay(ch, _file(tmp_path, name, blob), name)
    asm, parts = srv.relay_parts()
    assert asm.blob() == blob and asm.name == name and len(parts) == 2
    srv.say("rst_done", {"id": parts[0]["id"], "ok": True})
    assert r.done() and r.error == [] and r.result == [None], (r.result, r.error)


@pytest.mark.parametrize("name, data", [
    ("awg-gw-bundle.sh", b"#!/bin/sh\n# awg-gw-bundle DUMMY\n" * 50),
    ("x.bin", b"AWGGWB1\n" + b"\x5a" * 600),
], ids=["bundle-name", "bundle-head"])
def test_a_gateway_configuration_file_is_foreign_and_nothing_goes(ch, tmp_path, name, data):
    ch.open()
    e = refused(ch.api.backup_relay, _file(tmp_path, "h.bin", data), name)
    assert _why(e) == ("failed", "foreign"), e
    assert [m.kind for m in ch.mark()] == []


def test_a_break_mid_transfer_is_cut(ch, tmp_path):
    """Ушла часть, а не вся копия: «связь оборвалась» — человек присылает файл снова."""
    srv = ch.open()
    srv.peer.hold(1)                             # шлюзу — одна строка, следующая не сдаётся до обрыва
    r = Relay(ch, _file(tmp_path, "f.enc", _blob(3 * relay.PART)), NAME)
    srv.take("rst_part")
    srv.peer.close()
    assert r.done(), "обрыв посреди передачи повесил операцию"
    assert len(r.error) == 1 and _why(r.error[0]) == ("failed", "cut"), r.error


def test_a_break_after_everything_went_is_no_answer(ch, tmp_path):
    """Все части ушли, ответа нет — сервер мог успеть принять копию и спросить в чате своего бота: это не
    «оборвалась передача» (как и прежде, человеку говорят разное)."""
    srv = ch.open()
    r = Relay(ch, _file(tmp_path, "g.enc", _blob()), NAME)
    srv.relay_parts()
    assert _waits_for_the_answer(ch)
    srv.peer.close()
    assert r.done()
    assert len(r.error) == 1 and _why(r.error[0]) == ("failed", "no_answer"), r.error


def test_one_relay_at_a_time(ch, tmp_path):
    srv = ch.open()
    r = Relay(ch, _file(tmp_path, "h.enc", _blob()), NAME)
    _, parts = srv.relay_parts()
    e = refused(ch.api.backup_relay, _file(tmp_path, "i.enc", _blob()), NAME)
    assert _why(e) == ("busy", "relay"), e
    srv.say("rst_done", {"id": parts[0]["id"], "ok": True})
    assert r.done() and r.error == []


def test_a_silent_server_ends_the_relay_after_its_term(ch, tmp_path):
    """Ответа нет `RELAY_WAIT_S` по часам шлюза — операция кончается отказом, а не висит."""
    srv = ch.open()
    r = Relay(ch, _file(tmp_path, "j.enc", _blob()), NAME)
    srv.relay_parts()
    assert _waits_for_the_answer(ch) and r.thread.is_alive()
    ch.advance(RELAY_WAIT_S - 1)
    assert r.thread.is_alive() and ch.waiter.waiting, "передача кончилась раньше срока ответа"
    ch.advance(2)
    assert r.done(), "передача висит дольше срока ответа сервера"
    assert len(r.error) == 1 and _why(r.error[0]) == ("failed", "no_answer"), r.error
    assert not srv.peer.closed and ch.api.state().online, "срок ответа на копию закрыл сессию"


def test_after_a_relay_the_next_one_goes(ch, tmp_path):
    srv = ch.open()
    for name in ("k.enc", "l.enc"):
        r = Relay(ch, _file(tmp_path, name, _blob()), NAME)
        _, parts = srv.relay_parts()
        srv.say("rst_done", {"id": parts[0]["id"], "ok": True})
        assert r.done() and r.error == []


def test_nothing_is_kept_on_the_gateway(ch, tmp_path):
    """Копия на шлюзе не хранится: после передачи в каталоге данных агента нет её байт."""
    srv = ch.open()
    blob = _blob()
    src = tmp_path / "src"
    src.mkdir()
    r = Relay(ch, _file(src, "m.enc", blob), NAME)
    _, parts = srv.relay_parts()
    srv.say("rst_done", {"id": parts[0]["id"], "ok": True})
    assert r.done()
    for path in ch.tmp_path.rglob("*"):
        if path.is_file():
            assert blob[:4096] not in path.read_bytes(), f"копия осталась на шлюзе: {path}"
