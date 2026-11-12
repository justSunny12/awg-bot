"""Договор модуля отдельно от исполнения: `Dispatcher.add(module, Api, impl)` и
сверка сигнатур (proto/ops.py: `same_signature`, `kind_of`, `ops_of`).

Цена ошибки: кодек строится по договору, а зовётся исполнитель. Исполнитель,
который принимает не то, что обещает договор, — операция, у которой провод
пропускает одно, а метод ждёт другое: лишний параметр со значением по
умолчанию, которого клиент не может передать; переставленные параметры, где
номер интерфейса уходит именем; иной тип ответа, который заглушка клиента
разберёт в мусор или в `internal` на каждом вызове. Сборка обязана отказать
на старте, а не на первом вызове в бою. Лишний метод исполнителя, ставший
операцией, — дыра мимо договора и реестра владения.
"""
from typing import Annotated, Protocol

import pytest

from awgbot.proto.client import options, remote
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import RemoteError
from awgbot.proto.frame import Meta, Request
from awgbot.proto.ops import act, kind_of, ops_of, read, same_signature
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.types import Max
from tests.protokit import ItemsApi, make_dispatcher

pytestmark = pytest.mark.unit


# ── договор и исполнители ────────────────────────────────────────────────────
class ShelfApi(Protocol):
    @read
    def get(self, id: int, tag: Annotated[str, Max(8)], full: bool = False) -> str:
        """Запись полки."""

    @act
    def put(self, name: str) -> int:
        """Положить запись."""


class Shelf:
    """Исполнитель договора: без пометок вида, с лишним методом."""

    def __init__(self):
        self.calls: list[tuple] = []

    def get(self, id: int, tag: Annotated[str, Max(8)], full: bool = False) -> str:
        self.calls.append(("get", id, tag, full))
        return f"{id}:{tag}:{'full' if full else 'short'}"

    def put(self, name: str) -> int:
        self.calls.append(("put", name))
        return len(self.calls)

    def extra(self) -> int:                     # лишний: в договоре его нет
        self.calls.append(("extra",))
        return 0


class _Put:
    """Общая правильная половина вариантов: расходится только `get`."""

    def put(self, name: str) -> int:
        return 0


class NoGet(_Put):
    pass


class GetIsNumber(_Put):
    get = 5


class Renamed(_Put):
    def get(self, ident: int, tag: Annotated[str, Max(8)], full: bool = False) -> str:
        return ""


class Reordered(_Put):
    def get(self, tag: Annotated[str, Max(8)], id: int, full: bool = False) -> str:
        return ""


class ExtraParam(_Put):
    def get(self, id: int, tag: Annotated[str, Max(8)], full: bool = False, more: int = 0) -> str:
        return ""


class MissingParam(_Put):
    def get(self, id: int, tag: Annotated[str, Max(8)]) -> str:
        return ""


class OtherDefault(_Put):
    def get(self, id: int, tag: Annotated[str, Max(8)], full: bool = True) -> str:
        return ""


class OtherParamType(_Put):
    def get(self, id: str, tag: Annotated[str, Max(8)], full: bool = False) -> str:
        return ""


class OtherResult(_Put):
    def get(self, id: int, tag: Annotated[str, Max(8)], full: bool = False) -> int:
        return 0


class NoAnnotations(_Put):
    def get(self, id, tag, full=False):
        return ""


class Unreadable(_Put):
    def get(self, id: int, tag: Annotated[str, Max(8)], full: bool = False) -> str:
        return ""


Unreadable.get.__annotations__["id"] = "NoSuchType"       # имя, которого нет: аннотацию не разрешить


# расхождения сигнатуры: сверяются и сборкой, и `same_signature` напрямую
MISMATCHED = {
    "renamed": Renamed, "reordered": Reordered, "extra_param": ExtraParam, "missing_param": MissingParam,
    "other_default": OtherDefault, "other_param_type": OtherParamType, "other_result": OtherResult,
    "no_annotations": NoAnnotations,
}
# у исполнителя метода нет вовсе — это видит только сборка
NOT_A_METHOD = {"no_method": NoGet, "attribute_number": GetIsNumber}


def _dispatcher(**kw):
    kw.setdefault("classes", frozenset({"agent"}))
    kw.setdefault("primary", frozenset({"agent"}))
    return Dispatcher(**kw)


# ── сборка: раздельный вид ───────────────────────────────────────────────────
def test_split_contract_ops_run_on_the_implementation_through_the_client_stub():
    """Договор — `Protocol` без тел, исполнитель — отдельный объект: заглушка
    клиента по тому же договору проходит весь круг через `InProc`, исполняет
    метод исполнителя, а вид операции берётся из договора (у исполнителя
    пометок нет — иначе действие ушло бы мимо журнала действий)."""
    impl = Shelf()
    d = _dispatcher()
    d.add("shelf", ShelfApi, impl)
    assert set(d.ops) == {"shelf.get", "shelf.put"}, f"операции: {sorted(d.ops)}"
    assert (d.ops["shelf.get"].kind, d.ops["shelf.put"].kind) == ("read", "act"), "вид — не из договора"
    stub = remote(ShelfApi, "shelf", InProc(d, client="agent", part="agent", via="core"))
    assert stub.get(7, "red", full=True) == "7:red:full"
    assert stub.get(8, "blue") == "8:blue:short", "значение по умолчанию договора не дошло до исполнителя"
    with options(idem="k1"):
        assert stub.put("a") == 3
    with options(idem="k1"):
        assert stub.put("a") == 3, "повтор действия с тем же ключом исполнился заново"
    assert impl.calls == [("get", 7, "red", True), ("get", 8, "blue", False), ("put", "a")]


def test_codec_follows_the_contract_and_refuses_before_the_implementation():
    """Аргумент вне предела договора (`Max(8)`) не доходит до исполнителя: у
    заглушки — `ValueError`, у сырого вызова — `invalid`."""
    impl = Shelf()
    d = _dispatcher()
    d.add("shelf", ShelfApi, impl)
    ip = InProc(d, client="agent", part="agent", via="core")
    with pytest.raises(ValueError):
        remote(ShelfApi, "shelf", ip).get(1, "x" * 9)
    with pytest.raises(RemoteError) as ei:
        ip.call("shelf.get", {"id": 1, "tag": "x" * 9})
    assert ei.value.name == "invalid", ei.value
    with pytest.raises(RemoteError) as ei:
        ip.call("shelf.get", {"id": "1", "tag": "x"})
    assert ei.value.name == "invalid", "строка вместо числа прошла мимо кодека договора"
    assert impl.calls == [], "исполнитель позван с аргументом не по договору"


def test_extra_implementation_methods_do_not_become_ops():
    """Лишний метод исполнителя — не операция: неизвестна ровно как несуществующая."""
    impl = Shelf()
    d = _dispatcher()
    d.add("shelf", ShelfApi, impl)
    assert "shelf.extra" not in d.ops
    resp, _ = d.handle(Session("agent"), Request("shelf.extra", {}, Meta(), 1))
    assert resp.error is not None and resp.error.name == "unknown_op", resp
    assert impl.calls == [], "лишний метод исполнителя исполнился с провода"


def test_contract_class_without_implementation_is_refused():
    with pytest.raises(TypeError, match="shelf"):
        _dispatcher().add("shelf", ShelfApi)


def test_implementation_given_with_an_object_instead_of_a_contract_is_refused():
    """`add("m", объект, исполнитель)` — договором может быть только класс:
    иначе неясно, по чему строить кодек."""
    with pytest.raises(TypeError, match="shelf"):
        _dispatcher().add("shelf", Shelf(), Shelf())


def test_implementation_given_as_a_class_is_refused():
    """Исполнитель — объект: класс на его месте прошёл бы сверку сигнатур (она
    идёт по функциям класса) и упал бы на первом вызове — без `self`."""
    with pytest.raises(TypeError, match="shelf"):
        _dispatcher().add("shelf", ShelfApi, Shelf)


@pytest.mark.parametrize("variant", sorted({**MISMATCHED, **NOT_A_METHOD}))
def test_implementation_not_matching_the_contract_is_refused_at_build(variant):
    """Каждое расхождение исполнителя с договором — `TypeError` при сборке с
    именем операции, а не сбой на первом вызове."""
    impl = {**MISMATCHED, **NOT_A_METHOD}[variant]()
    with pytest.raises(TypeError, match=r"shelf\.get"):
        _dispatcher().add("shelf", ShelfApi, impl)


def test_clients_apply_in_split_form_and_unknown_op_entry_is_refused():
    """Реестр владения действует и в раздельном виде: открытая гостю операция
    видна гостю, неоткрытая — нет; запись для несуществующей операции —
    `TypeError` (опечатка в реестре не должна молча ничего не открыть)."""
    impl = Shelf()
    d = _dispatcher(classes=frozenset({"agent", "guest"}), primary=frozenset({"agent"}))
    d.add("shelf", ShelfApi, impl, clients={"shelf.get": frozenset({"agent", "guest"})})
    assert d.ops["shelf.get"].clients == frozenset({"agent", "guest"})
    assert d.ops["shelf.put"].clients == frozenset({"agent"}), "операция без записи открыта не только основным"
    guest = Session("guest")
    resp, _ = d.handle(guest, Request("shelf.get", {"id": 1, "tag": "a"}, Meta(), 1))
    assert resp.error is None and resp.result == "1:a:short", resp
    resp, _ = d.handle(guest, Request("shelf.put", {"name": "x"}, Meta(), 2))
    assert resp.error is not None and resp.error.name == "unknown_op", "гостю открыто то, чего реестр не открывал"
    with pytest.raises(TypeError, match="shelf.nope"):
        _dispatcher().add("shelf", ShelfApi, Shelf(), clients={"shelf.nope": frozenset({"agent"})})


def test_single_object_form_still_works():
    """Прежний вид — договор и исполнение в одном классе — как раньше."""
    d, api = make_dispatcher()
    assert {f"items.{n}" for n in ops_of(ItemsApi, "items")} == set(d.ops)
    assert d.ops["items.add"].fn.__self__ is api, "операция зовётся не у переданного объекта"


# ── ops.py напрямую ──────────────────────────────────────────────────────────
def test_same_signature_is_silent_on_a_match():
    assert same_signature("shelf.get", ShelfApi.get, Shelf.get) is None
    assert same_signature("shelf.put", ShelfApi.put, Shelf.put) is None


@pytest.mark.parametrize("variant", sorted(MISMATCHED))
def test_same_signature_names_the_op_on_every_mismatch(variant):
    with pytest.raises(TypeError, match=r"shelf\.get"):
        same_signature("shelf.get", ShelfApi.get, MISMATCHED[variant].get)


def test_same_signature_with_unreadable_annotations_is_a_type_error():
    """Аннотация, которую не разрешить (имя не определено), — `TypeError` с
    именем операции, а не `NameError` из глубины сборки."""
    with pytest.raises(TypeError, match=r"shelf\.get"):
        same_signature("shelf.get", ShelfApi.get, Unreadable.get)
    with pytest.raises(TypeError, match=r"shelf\.get"):
        _dispatcher().add("shelf", ShelfApi, Unreadable())


def test_kind_of_reads_the_mark():
    assert kind_of(ShelfApi.get) == "read"
    assert kind_of(ShelfApi.put) == "act"


def test_ops_of_protocol_takes_only_marked_methods():
    """Служебные имена `Protocol` (`_is_protocol`, `__init__` и прочие) —
    не операции: иначе сборка отказала бы или завела операцию `__init__`."""
    assert set(ops_of(ShelfApi, "shelf")) == {"get", "put"}
    from awgbot.core.iface import api as iface_api
    assert set(ops_of(iface_api.Api, "iface")) == {"names", "show", "handshake", "params", "conf_peers", "allowed", "addrs", "heads", "open_text", "psk", "live_addrs",
                                                     "addrs_all", "peer_put", "peer_del", "peer_allowed_live",
                                                     "peer_endpoint_live", "addr_put", "addr_del", "restart", "postup_drop", "define", "retire"}
