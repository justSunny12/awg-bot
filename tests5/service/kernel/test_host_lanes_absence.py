"""Возврат службы хоста — общий для обеих сторон клиента (обычные вызовы и длинные чтения); отметки отсутствия
и отступы проб у сторон свои.

Цена ошибки: служба хоста перезапустилась (обновление, откат), её возврат замечен длинным чтением, а обычный
вызов ещё отказывает `absent` без пробы, пока не выйдет его отступ, — такт, разбуженный возвратом, уходит на свой
долгий повтор, ожидание задания кончается на минуты позже.

Часы подставные: ожидание пробы двигает их, а не держит поток; сокет — подставной, его «на месте» переключает тест.
"""
from __future__ import annotations

import functools

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.core.host import api as host_api
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.patient import Patient


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


class Socket:
    """Сокет службы хоста: на месте — отвечает, нет — отказ соединения; `calls` — дошедшие до сокета вызовы."""

    def __init__(self) -> None:
        self.up = False
        self.calls = 0
        self.fail: RemoteError | None = None             # отказ, который сокет отдаёт вместо ответа

    def conn(self, path: str, *, part: str, via: str) -> "Conn":
        return Conn(self, via)


class Conn:
    def __init__(self, sock: Socket, via: str) -> None:
        self._sock = sock
        self.via = via

    def call(self, method, params=None, *, actor=None, idem=None, dl=None, fds=()):
        self._sock.calls += 1
        if self._sock.fail is not None:
            raise self._sock.fail
        if not self._sock.up:
            raise RemoteError("unavailable", {"why": "connect"}, via=self.via)
        return [22], []


@pytest.fixture
def rig(monkeypatch):
    from awgbot.agent.kernel.host import client as client_mod
    clock, sock = Clock(), Socket()
    monkeypatch.setattr(client_mod, "SyncClient", sock.conn)
    monkeypatch.setattr(client_mod, "Patient", functools.partial(Patient, clock=clock.now, sleep=clock.sleep))
    client = client_mod.HostClient.connect("DUMMY.sock")
    yield clock, sock, client
    client.close()


def _sides(client):
    return client.of("host", host_api.Api), client.waiting("host", host_api.Api)


def _refused(side) -> str:
    with pytest.raises(HostRefused) as e:
        side.sshd_listening()
    assert e.value.refusal.code == "unavailable"
    return e.value.refusal.why


def _gone_long_ago(clock, sides) -> None:
    """Служба хоста пропала давно (дольше окна, которое вызов пережидает): обе стороны её не застали."""
    for side in sides:
        _refused(side)
    clock.t = 100.0


def test_a_return_seen_by_the_long_read_lets_the_ordinary_call_probe_at_once(rig):
    clock, sock, client = rig
    calls, long_ = _sides(client)
    _gone_long_ago(clock, (calls, long_))
    _refused(long_)                                     # длинное чтение пробует и не застаёт
    clock.t = 105.0
    _refused(calls)                                     # обычный вызов — тоже нет
    clock.t = 111.0
    sock.up = True
    assert long_.sshd_listening() == (22,)
    before = sock.calls
    assert calls.sshd_listening() == (22,), "возврат замечен длинным чтением, а обычный вызов отказал без пробы"
    assert sock.calls == before + 1
    assert calls.sshd_listening() == (22,), "после возврата второй вызов отказал без пробы"


def test_a_return_seen_by_an_ordinary_call_lets_the_long_read_probe_at_once(rig):
    clock, sock, client = rig
    calls, long_ = _sides(client)
    _gone_long_ago(clock, (calls, long_))
    _refused(calls)
    clock.t = 105.0
    _refused(long_)
    clock.t = 111.0
    sock.up = True
    assert calls.sshd_listening() == (22,)
    assert long_.sshd_listening() == (22,), "возврат замечен обычным вызовом, а длинное чтение отказало без пробы"


def test_without_a_return_the_call_is_refused_at_once_without_a_probe(rig):
    clock, sock, client = rig
    calls, long_ = _sides(client)
    _gone_long_ago(clock, (calls, long_))
    _refused(long_)
    clock.t = 105.0
    _refused(calls)
    clock.t = 111.0
    _refused(long_)                                     # проба длинного чтения: всё ещё нет
    before = sock.calls
    assert _refused(calls) == "absent"
    assert sock.calls == before, "пробу этого отступа уже сделало длинное чтение, а вызов пошёл в сокет"


@pytest.mark.parametrize("name, data", [("timeout", {}), ("unavailable", {"why": "io"}), ("busy", {"why": "pool"})])
def test_a_refusal_that_does_not_show_the_host_service_is_not_a_return_for_the_other_side(rig, name, data):
    """Свой таймаут, оборванный после отправки вызов, занятые свои соединения — не ответ службы хоста: отметка
    другой стороны стоит, её вызов отказывает сразу, а не идёт пробой к отсутствующей службе."""
    clock, sock, client = rig
    calls, long_ = _sides(client)
    _gone_long_ago(clock, (calls, long_))
    _refused(long_)
    clock.t = 105.0
    _refused(calls)
    clock.t = 111.0
    sock.fail = RemoteError(name, data, via="core")
    with pytest.raises(HostRefused) as e:
        long_.sshd_listening()
    assert e.value.refusal.code == name
    sock.fail = None
    before = sock.calls
    assert _refused(calls) == "absent"
    assert sock.calls == before, f"отказ {name} одной стороны снял отметку другой"


def test_subscribers_woken_by_the_return_find_the_mark_already_lifted(rig):
    """Такт, разбуженный возвратом, сразу зовёт службу хоста обычным вызовом: он должен пройти, а не получить
    `absent` от отметки, которую ещё не сняли."""
    clock, sock, client = rig
    calls, long_ = _sides(client)
    woke: list[object] = []

    def on_back() -> None:
        try:
            woke.append(calls.sshd_listening())
        except HostRefused as e:
            woke.append(e.refusal.why)

    client.on_back(on_back)
    _gone_long_ago(clock, (calls, long_))
    _refused(long_)
    clock.t = 105.0
    _refused(calls)
    clock.t = 111.0
    sock.up = True
    assert long_.sshd_listening() == (22,)
    assert woke == [(22,)], "подписчик разбужен раньше, чем снята отметка отсутствия"


def test_an_absence_seen_by_one_side_does_not_make_the_other_wait_longer_for_a_quick_return(rig):
    """Пропажа, замеченная одной стороной, у другой — не дольше прежнего: служба хоста вернулась в окне, которое
    вызов пережидает, и вызов другой стороны получает ответ, а не отказ."""
    clock, sock, client = rig
    calls, long_ = _sides(client)
    sock.up = True
    assert calls.sshd_listening() == (22,) and long_.sshd_listening() == (22,)
    sock.up = False
    clock.t = 200.0
    _refused(long_)
    sock.up = True
    assert calls.sshd_listening() == (22,), "пропажа, замеченная длинным чтением, отняла ответ у обычного вызова"
    assert clock.t - 200.0 <= 10.0
