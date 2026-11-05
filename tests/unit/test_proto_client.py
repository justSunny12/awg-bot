"""Типизированная заглушка Api соседа (proto/client.py): `remote(Api, модуль,
транспорт)` — те же методы, аргументы по сигнатуре, ответ в типах модуля.

Цена ошибки: заглушка, отдающая словарь вместо `Item`, — код бота, который
проверка типов считает верным, а в бою падает на `.name`; умолчание,
подставленное клиентом, а не исполнителем, — устаревшее значение у клиента
прежней версии; ключ идемпотентности, не дошедший до провода, — двойное
устройство на двойном нажатии; отказ, превращённый в другое исключение, —
бот не отличит «занято» от «нет прав».
"""
import os

import pytest

from awgbot.proto.client import options, remote
from awgbot.proto.errors import ApiError
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.types import Page
from tests.protokit import BOT_ACTOR, Color, Item, ItemsApi, Who, assert_same, make_dispatcher, open_fds, read_all

pytestmark = pytest.mark.unit


class Recorder:
    """Транспорт-посредник: пропускает вызов в процесс и запоминает служебное."""

    def __init__(self, inner):
        self.inner = inner
        self.seen = []

    def call(self, method, params=None, **kw):
        self.seen.append((method, dict(params or {}), kw))
        return self.inner.call(method, params, **kw)


def _items(actor=BOT_ACTOR):
    d, api = make_dispatcher()
    ip = InProc(d, client="bot", part="bot")
    ip.hello()
    rec = Recorder(ip)
    return remote(ItemsApi, "items", rec, actor=(lambda: actor)), api, rec


def test_positional_and_keyword_arguments_and_typed_result():
    items, api, rec = _items()
    a = items.add("a", Color.GREEN)
    b = items.add(name="b", tags=("t",))
    assert_same(a, Item(1, "a", Color.GREEN))
    assert_same(b, Item(2, "b", Color.RED, ("t",)))
    assert_same(items.get(2), b)
    page = items.page(limit=1)
    assert isinstance(page, Page) and page.items == (a,) and page.next == 1


def test_defaults_are_left_to_the_executor():
    """Не названный аргумент не уходит по проводу: умолчание — у исполнителя."""
    items, _, rec = _items()
    items.add("a")
    method, params, _ = rec.seen[-1]
    assert method == "items.add" and params == {"name": "a"}


def test_actor_is_taken_per_call():
    items, _, _ = _items(actor="telegram:9")
    who = items.whoami()
    assert isinstance(who, Who) and who.actor == "telegram:9" and who.op == "items.whoami"


def test_options_set_idem_and_deadline_for_the_block_only():
    """Ключ и потолок — для вызовов внутри блока; повтор под тем же ключом не
    исполняется второй раз; вне блока ключа нет."""
    items, api, rec = _items()
    with options(idem="c:1:2:3", dl=1500):
        x = items.add("a")
        y = items.add("a")
    assert x == y and api.runs["add"] == 1
    assert rec.seen[-1][2]["idem"] == "c:1:2:3" and rec.seen[-1][2]["dl"] == 1500
    items.add("a")
    assert rec.seen[-1][2]["idem"] is None and rec.seen[-1][2]["dl"] is None
    assert api.runs["add"] == 2


def test_fd_argument_and_result():
    items, _, rec = _items()
    base = open_fds()
    r, w = os.pipe()
    assert items.write_fd(w, "через заглушку") == len("через заглушку".encode())
    os.close(w)
    assert read_all(r) == "через заглушку".encode()
    os.close(r)
    assert rec.seen[-1][1]["fd"] == 0 and len(rec.seen[-1][2]["fds"]) == 1
    fd = items.open_fd("ответ")
    assert isinstance(fd, int) and read_all(fd) == "ответ".encode()
    os.close(fd)
    assert open_fds() == base


def test_refusal_arrives_with_same_code_and_data():
    items, _, _ = _items()
    with pytest.raises(ApiError) as ei:
        items.get(404)
    assert ei.value.name == "failed" and ei.value.data == {"why": "нет", "id": 404}
    with pytest.raises(ApiError) as ei:
        items.refuse("busy", {"retry": 1})
    assert ei.value.name == "busy" and ei.value.data == {"retry": 1}


def test_wrong_argument_is_refused_before_sending():
    items, _, rec = _items()
    n = len(rec.seen)
    with pytest.raises(ApiError) as ei:
        items.add(5)
    assert ei.value.name == "invalid" and ei.value.data["path"] == "$.name"
    with pytest.raises(TypeError):
        items.add("a", nope=1)                           # нет такого аргумента у сигнатуры
    assert len(rec.seen) == n, "неверный вызов ушёл по проводу"


class Undecorated:
    def get(self, id: int) -> int:
        return id


class Nothing:
    def _hidden(self) -> int:
        return 0


def test_api_without_kinds_is_a_type_error():
    with pytest.raises(TypeError):
        remote(Undecorated, "u", Recorder(None))
    with pytest.raises(TypeError):
        remote(Nothing, "n", Recorder(None))
