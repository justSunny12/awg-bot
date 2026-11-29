"""Длинный опрос очереди (`notify.eventq.wait`) и остановка процесса: ожидание до срока опроса будится остановкой
(`Base.halt`) и отвечает тем, что есть.

Цена ошибки: опрос бота держит поток исполнителя до 25 с после сигнала — выход процесса ждёт его, а ответ
уходит в уже закрытое соединение.
"""
from __future__ import annotations

import threading
import time
from typing import Any

from tests5.service.notify import _make

LIMIT_S = 5.0


def test_a_long_poll_ends_within_a_second_of_the_stop_with_what_there_is(tmp_path, monkeypatch):
    st = _make.queue_stand(tmp_path)
    real, waiting = st.queue.wait, threading.Event()

    def wait(seconds: float, *, since: int) -> bool:
        waiting.set()
        return real(seconds, since=since)
    monkeypatch.setattr(st.queue, "wait", wait)
    got: list[Any] = []
    poll = threading.Thread(target=lambda: got.append(st.api.wait("telegram", timeout_s=25)), daemon=True)
    poll.start()
    assert waiting.wait(LIMIT_S), "опрос не дошёл до ожидания"
    began = time.monotonic()
    st.base.halt.set()
    poll.join(LIMIT_S)
    assert not poll.is_alive() and time.monotonic() - began <= 1.0, "остановка не разбудила длинный опрос"
    assert len(got) == 1 and got[0].events == ()
