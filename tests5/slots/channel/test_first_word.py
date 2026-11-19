"""Первое слово сессии сервера — только вид с нонсом; счёт канала не ждёт замка переходов.

Цена ошибки: отправитель, заставший сессию между приветствием и ответом `role` (фиксация смены ключей занимает
секунды), шлёт шлюзу слово без нонса — шлюз рвёт сессию; пока администратор меняет ключи одному слоту (шаг службы
хоста под замком переходов), встают сессии всех слотов — каждое слово ждёт замок ради счётчика байт.
"""
from __future__ import annotations

import threading

from awgbot.agent.slots.channel.session import Sess
from awgbot.agent.slots.live import Live
from awgbot.agent.wire import envelope


class _Conn:
    local, peer = "198.51.100.1", "198.51.100.2"

    def __init__(self) -> None:
        self.lines: list[bytes] = []
        self.closed = False

    def write(self, line: bytes, timeout_s: float) -> bool:
        self.lines.append(line)
        return True

    def close(self) -> None:
        self.closed = True


def _sess(live: Live | None = None) -> tuple[Sess, _Conn]:
    conn = _Conn()
    sess = Sess(slot=1, conn=conn, key=b"\x01" * 32, via=("198.51.100.1", 8787), kind="slot",   # type: ignore[arg-type]
                live=live or Live(), cn=envelope.new_nonce())
    return sess, conn


def test_a_word_without_the_nonce_field_does_not_go_first():
    sess, conn = _sess()
    assert sess.send("link_cancel", {"id": "0123456789abcdef"}, 1_700_000_000.0) is False
    assert conn.lines == [] and sess.alive, "слово без нонса ушло первым или сессия закрыта"


def test_the_channel_count_does_not_wait_for_the_transition_lock():
    live = Live()
    done = threading.Event()

    def count() -> None:
        live.channel_add(1, rx=10)
        assert live.tell_once("1:x") is True
        done.set()

    with live.lock:                                      # шаг службы хоста под замком переходов
        t = threading.Thread(target=count, daemon=True)
        t.start()
        assert done.wait(5), "счёт байт канала ждёт замок переходов"
    t.join(5)
    assert live.channel_bytes(1)[0] > 0
