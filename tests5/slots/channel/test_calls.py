"""`relay(slot, line, act, wait_ms)` — вызов агента шлюза через канал, сторона сервера: строка провода агента уходит
живой сессии слота одним словом `call` и ждёт слова `ret` с тем же номером от того же устройства.

Отказы — `unavailable{via: gateway, why}`: нет слота, чужая линия, нет сессии — сразу, без ожидания; сессия кончилась,
пока ждали ответа на чтение, — сразу (ответ чтения шлюз шлёт обычным словом, с сессией он пропал); ответа нет за
срок — `timeout`. Ответ на действие шлюз кладёт в очередь обязательных слов: обрыв сессии вызов с действием не
кончает, ответ новой сессии того же устройства принимается, ответ другого устройства — нет.

Цена ошибки: нажатие во вкладке шлюза висит до срока, когда шлюза нет на связи; «Восстановить», переподнявшее линк,
отвечает «ответа нет», хотя шлюз всё сделал и ответил; ответ прежнего устройства слота (замена машины) выдаётся за
ответ нового; поздний ответ рвёт сессию или достаётся следующему вызову.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import Future
from typing import Any

import pytest

from awgbot.agent.slots.channel.calls import VIA
from awgbot.agent.wire.gwchan.calls import RPC_MAX
from awgbot.proto.errors import ApiError
from tests5.slots._make import Gw, key

from ._make import again, alive_word, until

LINE = '{"jsonrpc":"2.0","id":7,"method":"health.get","params":{"@":{"actor":"telegram:5"}}}'
ANSWER = '{"jsonrpc":"2.0","id":7,"result":{"ok":true}}'
LONG_S = 10_000                                           # мс: срок, до которого тест не доживает
SHORT_MS = 400                                            # мс: срок, который тест ждёт целиком


def _relay(w: Any, slot: int, line: str = LINE, *, act: bool = False, wait_ms: int = LONG_S) -> Future[Any]:
    done: Future[Any] = Future()

    def run() -> None:
        try:
            done.set_result(w.slots.relay(slot, line, act, wait_ms))
        except BaseException as e:                       # noqa: BLE001 — исход вызова — в будущее теста
            done.set_exception(e)
    threading.Thread(target=run, daemon=True).start()
    return done


def _why(fut: Future[Any], timeout: float = 5.0) -> tuple[str, Any, Any]:
    with pytest.raises(ApiError) as e:
        fut.result(timeout)
    return e.value.name, e.value.data.get("via"), e.value.data.get("why")


def _call(conn: Any, timeout: float = 5.0) -> Any:
    """Следующее слово `call` шлюзу: его пишет поток вызова, а не читатель сессии — ждём строку по факту прихода."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        raw = conn.end.recv(0.05)
        if raw is None:
            time.sleep(0.01)
            continue
        msg = conn.gw.take(raw)
        conn.got.append(msg)
        if msg.kind == "call":
            return msg
    raise AssertionError("слово call шлюзу не пришло")


def _ret(conn: Any, cid: str, resp: str = ANSWER) -> None:
    assert conn.send(conn.gw.word("ret", {"id": cid, "resp": resp}))


def test_the_line_goes_as_one_call_word_and_the_answer_comes_back(w):
    w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    fut = _relay(w, 1)
    call = _call(conn)
    assert call.body["req"] == LINE, "строка провода дошла до шлюза не как есть"
    assert len(call.body["id"]) == 16
    _ret(conn, call.body["id"])
    assert fut.result(5) == ANSWER


def test_a_slot_that_does_not_exist_is_refused_at_once(w):
    w.usable_slot(1)
    w.listen()
    started = time.monotonic()
    assert _why(_relay(w, 2)) == ("unavailable", VIA, "no_slot")
    assert time.monotonic() - started < LONG_S / 1000 / 2


def test_a_gateway_off_line_is_refused_at_once(w):
    w.usable_slot(1)
    w.listen()
    started = time.monotonic()
    assert _why(_relay(w, 1)) == ("unavailable", VIA, "offline")
    assert time.monotonic() - started < LONG_S / 1000 / 2


def test_a_gateway_of_another_line_is_refused_with_line(w):
    gw = w.usable_slot(1)
    w.listen()
    other = w.connect(1, again(gw, line="6.0.0", agent="6.0.0"))
    other.hello()
    assert other.closed()
    assert until(lambda: not w.slots.get(1).usable)
    assert _why(_relay(w, 1)) == ("unavailable", VIA, "line")


def test_a_line_longer_than_the_word_takes_is_refused_without_sending(w):
    w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    assert _why(_relay(w, 1, "x" * (RPC_MAX + 1)))[0] == "limit"
    assert alive_word(w, conn, conn.gw)
    assert "call" not in [m.kind for m in conn.got]


def test_a_read_ends_with_the_session(w):
    """Сессия кончилась — вызов чтений получает `closed` сразу, а не по сроку."""
    w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    fut = _relay(w, 1)
    _call(conn)
    started = time.monotonic()
    conn.close()
    assert _why(fut) == ("unavailable", VIA, "closed")
    assert time.monotonic() - started < LONG_S / 1000 / 2


def test_an_action_outlives_the_session_and_takes_the_answer_of_the_next(w):
    """Ответ действия шлюз шлёт первыми словами новой сессии: тот же шлюз, тот же ключ — ответ принят."""
    gw = w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    fut = _relay(w, 1, act=True)
    cid = _call(conn).body["id"]
    conn.close()
    assert until(lambda: not w.slots.channel_alive(1))
    assert not fut.done(), "обрыв сессии кончил вызов с действием"
    back, _ = w.session(1, again(gw))
    _ret(back, cid)
    assert fut.result(5) == ANSWER


def test_the_answer_of_another_device_is_dropped(w):
    """Слот сменил устройство: ответ новой машины на вызов, ушедший прежней, не принимается — срок."""
    w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    fut = _relay(w, 1, act=True, wait_ms=1500)
    cid = _call(conn).body["id"]
    conn.close()
    assert until(lambda: not w.slots.channel_alive(1))
    new = Gw(1, w.clock, priv=key(0x77))
    w.gws[1] = new
    other, _ = w.session(1, new)
    _ret(other, cid)
    assert _why(fut) == ("unavailable", VIA, "timeout")
    assert alive_word(w, other, new), "ответ другого устройства сбил его сессию"


def test_no_answer_in_time_is_a_timeout_and_a_late_answer_is_dropped(w):
    w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    fut = _relay(w, 1, wait_ms=SHORT_MS)
    cid = _call(conn).body["id"]
    assert _why(fut) == ("unavailable", VIA, "timeout")
    _ret(conn, cid)
    assert alive_word(w, conn, conn.gw), "поздний ответ сбил сессию"
    again_fut = _relay(w, 1)
    second = _call(conn).body["id"]
    assert second != cid
    _ret(conn, second, ANSWER.replace("true", "false"))
    assert again_fut.result(5) == ANSWER.replace("true", "false"), "поздний ответ достался следующему вызову"


def test_two_calls_wait_side_by_side_and_each_gets_its_own_answer(w):
    w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    first, second = _relay(w, 1), _relay(w, 1, LINE.replace('"id":7', '"id":8'))
    ids = {m.body["req"]: m.body["id"] for m in (_call(conn), _call(conn))}
    _ret(conn, ids[LINE.replace('"id":7', '"id":8')], "8")
    _ret(conn, ids[LINE], "7")
    assert (first.result(5), second.result(5)) == ("7", "8")


def test_a_stopped_channel_ends_a_waiting_action_at_once_as_closed(w):
    """Обрыв сессии вызов с действием не кончает (ответ придёт новой сессией), а остановка канала — кончает: ответа
    ждать больше некому, нажатие не висит до срока."""
    w.usable_slot(1)
    run = w.listen()
    conn, _ = w.session(1)
    fut = _relay(w, 1, act=True)
    _call(conn)
    started = time.monotonic()
    run.halt()
    assert _why(fut) == ("unavailable", VIA, "closed")
    assert time.monotonic() - started < LONG_S / 1000 / 2, "ждущее действие дожидалось срока после остановки"


def test_a_channel_started_again_in_the_same_process_takes_calls(w):
    """Упавшую задачу канала планировщик поднимает в том же процессе: шлюз снова на связи — и вызовы ему идут."""
    gw = w.usable_slot(1)
    run = w.listen()
    w.session(1)
    run.halt()
    w.listen()
    conn, _ = w.session(1, again(gw))
    fut = _relay(w, 1)
    _ret(conn, str(_call(conn).body["id"]))
    assert fut.result(5) == ANSWER
