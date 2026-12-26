"""Асинхронная заглушка договора (awgbot/proto/client.py, `aremote`) и вызов для пачки (`Call`).

- у заглушки ровно операции договора, каждая — корутина с подписью метода `Api` без `self`;
- вызов проходит транспорт в нити: цикл событий не ждёт, пока исполнитель занят (исполнитель
  дожидается события, которое ставит сам цикл);
- ответ — типы договора; аргумент не по сигнатуре — ошибка вызывающего (`TypeError`/`ValueError`) до
  транспорта; служебное `options` (ключ) доходит до исполнителя через нить; актор — от вызывающего;
- `.call(…)` собирает вызов без отправки: имя операции, вид, потолок по классу времени и аргументы
  провода — те же, что у самой заглушки; операцию с дескриптором в пачку не собрать; ответ не по
  сигнатуре — отказ соседа `internal{why: result_signature}`.

Цена ошибки: заглушка, которая зовёт транспорт прямо в корутине, останавливает бота целиком на время
каждого вызова агента; подпись, разошедшаяся с договором, ломает вызов только в бою.
"""
from __future__ import annotations

import asyncio
import inspect
import threading

import pytest

from awgbot.proto.client import Call, aremote, options
from awgbot.proto.errors import RemoteError
from awgbot.proto.ops import act, ops_of, read, time_ms
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.types import Fd
from tests5.proto._kit import BOT_ACTOR, Item, ItemsApi, make_dispatcher

pytestmark = pytest.mark.unit


class _Gate:
    """Исполнитель, который ждёт события снаружи."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.open = threading.Event()

    @read
    def wait(self) -> bool:
        self.entered.set()
        return self.open.wait(5)                     # True — отпустили, пока он ждал

    @act
    def poke(self, n: int) -> int:
        return n


def _items():
    d, api = make_dispatcher()
    transport = InProc(d, client="bot", part="bot", via="agent")
    transport.hello()
    return aremote(ItemsApi, "items", transport, actor=lambda: BOT_ACTOR), api


def test_the_stub_has_the_contract_operations_as_coroutines_with_the_same_signature():
    stub, _api = _items()
    for name, fn in ops_of(ItemsApi, "items").items():
        method = getattr(stub, name)
        want = inspect.signature(fn)
        assert inspect.iscoroutinefunction(method), name
        assert inspect.signature(method) == want.replace(parameters=list(want.parameters.values())[1:]), name
        assert method.__doc__ == fn.__doc__
    assert {n for n in vars(type(stub)) if not n.startswith("_")} == set(ops_of(ItemsApi, "items"))


async def test_a_call_returns_contract_types():
    stub, api = _items()
    added = await stub.add("first", tags=("a",))
    assert isinstance(added, Item) and added.name == "first" and added.tags == ("a",)
    assert await stub.get(added.id) == added
    with pytest.raises(RemoteError) as e:
        await stub.get(999)
    assert (e.value.name, e.value.via) == ("failed", "agent")


async def test_the_loop_is_free_while_the_executor_waits():
    from awgbot.proto.dispatch import Dispatcher
    gate = _Gate()
    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}), actor_rules={"bot": ("telegram:",)})
    d.add("gate", gate)
    stub = aremote(_Gate, "gate", InProc(d, client="bot", part="bot", via="agent"), actor=lambda: BOT_ACTOR)
    task = asyncio.create_task(stub.wait())
    assert await asyncio.to_thread(gate.entered.wait, 5), "исполнитель не начал"
    gate.open.set()                                  # ставит цикл событий, пока вызов идёт
    assert await task is True, "цикл ждал исполнителя: событие поставлено после срока"


async def test_a_wrong_argument_is_the_callers_error():
    stub, api = _items()
    with pytest.raises(TypeError):
        await stub.get()
    with pytest.raises(ValueError):
        await stub.add("x" * 33)
    assert api.runs.get("add") is None


async def test_the_key_of_options_reaches_the_executor_through_the_thread():
    stub, api = _items()
    with options(idem="k-1"):
        first = await stub.add("once")
        again = await stub.add("once")
    assert first == again and api.runs["add"] == 1
    who = await stub.whoami()
    assert who.actor == BOT_ACTOR and who.client == "bot"


def test_the_call_builder_gives_what_the_stub_would_send():
    stub, _api = _items()
    built = stub.add.call("n", tags=("t",))
    assert isinstance(built, Call)
    assert (built.op, built.kind, built.dl) == ("items.add", "act", time_ms(ItemsApi.add))
    assert built.params == {"name": "n", "tags": ["t"]}
    read_call = stub.get.call(3)
    assert (read_call.op, read_call.kind, read_call.params) == ("items.get", "read", {"id": 3})
    assert read_call.result({"id": 3, "name": "x", "color": "green", "tags": []}, "agent") == \
        Item(3, "x", "green", ())


def test_the_builder_refuses_fd_operations_and_bad_arguments():
    stub, _api = _items()
    with pytest.raises(ValueError):
        stub.write_fd.call(Fd(0), "x")
    with pytest.raises(ValueError):
        stub.open_fd.call("x")
    with pytest.raises(ValueError):
        stub.add.call("")
    with pytest.raises(TypeError):
        stub.get.call()


def test_an_answer_off_the_signature_is_the_neighbours_refusal():
    stub, _api = _items()
    with pytest.raises(RemoteError) as e:
        stub.get.call(1).result({"id": "one"}, "agent")
    assert (e.value.name, e.value.data["why"], e.value.via) == ("internal", "result_signature", "agent")
