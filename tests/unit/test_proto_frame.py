"""Кадр провода (proto/frame.py, proto/errors.py): строка JSON-RPC 2.0 ↔
запрос, ответ, отказ, извещение, пачка; служебный раздел `@`; потолки.

Цена ошибки: кадр, принятый «почти по форме», — запрос с номером-строкой,
на который ответ уходит не тому ждущему; раздел `@` с чужим ключом — канал
протащить что угодно мимо проверок; строка без потолка — память процесса
под чужие мегабайты; незнакомый код отказа, ставший исключением разбора, —
клиент, который падает на ответе соседа новее себя.
"""
import json
import sys

import pytest

from awgbot.proto import frame
from awgbot.proto.errors import CODES, NAMES, ApiError, invalid
from awgbot.proto.frame import MAX_BATCH, MAX_FDS, MAX_LINE, Meta, Request, Response

pytestmark = pytest.mark.unit


def _parse_wire(wire):
    return frame.parse(json.dumps(wire).encode())


def _refused(line, name):
    with pytest.raises(ApiError) as ei:
        frame.parse(line)
    assert ei.value.name == name, f"{line[:80]!r}: {ei.value.name} вместо {name}"
    return ei.value


def _frame_refused(wire):
    return _refused(json.dumps(wire).encode(), "frame")


# ── круговой проход ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("req", [
    Request("devices.add", {"profile": 12, "name": "iPhone"},
            Meta("telegram:123", "c:88:412:7", 5000, "b17>a52", 2), 17),
    Request("hello", {}, Meta(), 0),
    Request("events.push", {"seq": 912}),                          # извещение
    Request("a.b.c.d", {"x": [1, {"y": None}], "т": "ё"}, Meta(dl=1), 1),
], ids=["full", "hello", "notify", "nested"])
def test_request_round_trip(req):
    """Запрос после строки провода — тот же запрос, раздел `@` — тот же раздел."""
    line = frame.dump(req.to_wire())
    assert line.endswith(b"\n") and line.count(b"\n") == 1, "одна строка на сообщение"
    assert frame.parse(line.rstrip(b"\n")) == req


def test_notification_has_no_id_on_the_wire():
    wire = Request("events.push", {"seq": 1}).to_wire()
    assert "id" not in wire, "извещение с номером — ответ, которого никто не ждёт"


def test_empty_meta_is_not_written():
    assert frame.META not in Request("x.y", {"a": 1}, Meta(), 1).to_wire()["params"]


def test_response_and_error_round_trip():
    ok = frame.parse(frame.dump(Response(5, result={"a": [1, 2]}).to_wire()))
    assert ok == Response(5, result={"a": [1, 2]})
    with_fds = frame.parse(frame.dump(Response(6, result=0, fds=2).to_wire()))
    assert isinstance(with_fds, Response) and with_fds.fds == 2
    err = frame.parse(frame.dump(Response(7, error=ApiError("busy", {"retry": True})).to_wire()))
    assert isinstance(err, Response) and err.id == 7
    assert err.error.name == "busy" and err.error.code == -32010 and err.error.data == {"retry": True}


def test_error_without_data_omits_data():
    wire = Response(1, error=ApiError("denied")).to_wire()
    assert wire["error"] == {"code": -32011, "message": "denied"}


def test_error_with_null_id_is_a_frame():
    """Отказ на сообщение, номер которого не разобрать, идёт с `id: null`."""
    got = frame.parse(frame.dump(Response(None, error=ApiError("parse")).to_wire()))
    assert isinstance(got, Response) and got.id is None and got.error.name == "parse"


def test_batch_round_trip():
    reqs = [Request("items.get", {"id": i}, Meta("telegram:1"), i) for i in range(1, 4)]
    got = frame.parse(frame.dump([r.to_wire() for r in reqs]))
    assert got == reqs


# ── раздел @ ─────────────────────────────────────────────────────────────────
def test_meta_all_fields_round_trip():
    m = Meta("cli:root", "k" * 128, 1, "x1>a2>c3", MAX_FDS)
    assert Meta.from_wire(m.to_wire()) == m


@pytest.mark.parametrize("wire", [
    [], "x", {"extra": 1},
    {"actor": ""}, {"actor": "a" * 97}, {"actor": 1},
    {"idem": ""}, {"idem": "k" * 129}, {"idem": 5},
    {"dl": 0}, {"dl": -1}, {"dl": True}, {"dl": 1.5}, {"dl": "100"},
    {"rid": "B17"}, {"rid": "b"}, {"rid": "b17>"}, {"rid": "b" + "1" * 13},
    {"rid": ">".join(["b1"] * 9)}, {"rid": 17},
    {"fds": -1}, {"fds": MAX_FDS + 1}, {"fds": True},
], ids=repr)
def test_meta_refuses_wrong_values(wire):
    """Каждое поле `@` проверяется: лишний ключ, пустой актор, нулевой потолок,
    дескрипторов больше потолка — кадр не принят."""
    with pytest.raises(ApiError) as ei:
        Meta.from_wire(wire)
    assert ei.value.name == "frame"


def test_meta_null_is_empty():
    assert Meta.from_wire(None) == Meta()


def test_meta_in_request_params_is_checked():
    _frame_refused({"jsonrpc": "2.0", "id": 1, "method": "a.b", "params": {"@": {"who": "x"}}})


# ── не JSON и не кадр ────────────────────────────────────────────────────────
@pytest.mark.parametrize("line", [b"", b"{", b"not json", b"\xff\xfe", b"{\"a\":1}{\"b\":2}"],
                         ids=["empty", "brace", "text", "bytes", "two"])
def test_not_json_is_parse(line):
    """Не JSON (в том числе вложенность, на которой падает разборщик) — `parse`,
    а не исключение, роняющее соединение."""
    _refused(line, "parse")


GOOD = {"jsonrpc": "2.0", "id": 1, "method": "items.get", "params": {"id": 1}}


def _with(**over):
    out = dict(GOOD)
    for k, v in over.items():
        if v is ...:
            out.pop(k, None)
        else:
            out[k] = v
    return out


@pytest.mark.parametrize("wire", [
    5, "x", None,
    _with(jsonrpc=...), _with(jsonrpc="1.0"), _with(jsonrpc=2.0),
    _with(id="1"), _with(id=-1), _with(id=True), _with(id=1.5),
    _with(method="Items.get"), _with(method=""), _with(method="items..get"), _with(method="a.b.c.d.e"),
    _with(method="1items"), _with(method=5), _with(method="items.get "), _with(method="a" * 33),
    _with(params=[1]), _with(params="x"), _with(params=None),
    _with(extra=1),
    {"jsonrpc": "2.0", "id": 1, "result": 1, "error": {"code": -32010}},
    {"jsonrpc": "2.0", "id": 1},
    {"jsonrpc": "2.0", "result": 1},
    {"jsonrpc": "2.0", "id": 1, "result": 1, "x": 1},
    {"jsonrpc": "2.0", "id": 1, "error": "busy"},
    {"jsonrpc": "2.0", "id": 1, "error": {"code": -32010}, "@": {"fds": 1}},
    {"jsonrpc": "2.0", "id": 1, "result": 1, "@": {"fds": MAX_FDS + 1}},
], ids=repr)
def test_not_a_frame_is_frame(wire):
    """JSON есть, кадра нет: номер строкой, отрицательный или bool, метод не по
    форме, params не объект, result и error вместе, ни того ни другого, лишний
    ключ — `frame`."""
    _frame_refused(wire)


def test_params_may_be_absent():
    got = _parse_wire({"jsonrpc": "2.0", "id": 3, "method": "items.page"})
    assert got == Request("items.page", {}, Meta(), 3)


def test_method_of_four_segments_is_accepted():
    assert _parse_wire(_with(method="a.b_1.c2.d")).method == "a.b_1.c2.d"


# ── потолки ──────────────────────────────────────────────────────────────────
def test_dump_ceiling_is_exact():
    """Строка вместе с переводом — не длиннее `MAX_LINE`: на байт больше — `limit`
    у отправителя, до сокета."""
    fits = "x" * (MAX_LINE - 3)                       # "…" + \n = MAX_LINE
    assert len(frame.dump(fits)) == MAX_LINE
    with pytest.raises(ApiError) as ei:
        frame.dump("x" * (MAX_LINE - 2))
    assert ei.value.name == "limit" and ei.value.data["max"] == MAX_LINE


def test_parse_ceiling():
    with pytest.raises(ApiError) as ei:
        frame.parse(b" " * (MAX_LINE + 1))
    assert ei.value.name == "limit"


def test_batch_size_bounds():
    one = Request("items.get", {"id": 1}, Meta(), 1).to_wire()
    assert len(frame.parse(json.dumps([one] * MAX_BATCH).encode())) == MAX_BATCH
    _frame_refused([one] * (MAX_BATCH + 1))
    _frame_refused([])


def test_bad_member_of_a_batch_is_parsed_as_broken_with_its_id():
    """Негодный элемент пачки не роняет разбор остальных: он остаётся отказом под
    своим номером, если номер читается."""
    one = Request("items.get", {"id": 1}, Meta(), 1).to_wire()
    got = _parse_wire([one, {"jsonrpc": "2.0", "id": "2", "method": "items.get"},
                       {"jsonrpc": "2.0", "id": 3, "method": "Bad"}])
    assert got[0] == Request("items.get", {"id": 1}, Meta(), 1)
    assert isinstance(got[1], frame.Broken) and got[1].id is None and got[1].error.data["why"] == "id"
    assert isinstance(got[2], frame.Broken) and got[2].id == 3 and got[2].error.data["why"] == "method"


# ── dump ─────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("value", [float("nan"), float("inf"), {1, 2}, b"x", object(), "\ud800"],
                         ids=["nan", "inf", "set", "bytes", "object", "surrogate"])
def test_dump_of_non_json_is_internal(value):
    """Не JSON (в том числе NaN и строка, которую не записать в UTF-8) — `internal`
    у отправителя, а не TypeError или строка, которую сосед не разберёт."""
    with pytest.raises(ApiError) as ei:
        frame.dump({"result": value})
    assert ei.value.name == "internal"


def test_dump_is_compact_utf8():
    assert frame.dump({"a": "ё"}) == '{"a":"ё"}\n'.encode()


# ── коды отказов ─────────────────────────────────────────────────────────────
def test_codes_are_unique_and_in_ranges():
    assert len(NAMES) == len(CODES), "два имени на один код"
    std = {"parse": -32700, "frame": -32600, "unknown_op": -32601, "invalid": -32602, "internal": -32603}
    for name, num in CODES.items():
        assert std.get(name, num) == num
        assert name in std or -32029 <= num <= -32010, f"{name}: {num} вне своего диапазона"


def test_unknown_error_name_is_a_programming_error():
    with pytest.raises(ValueError):
        ApiError("nope")


@pytest.mark.parametrize("code", [-1, -32099, "busy", True, None, -32010.0])
def test_unknown_wire_code_becomes_internal_with_original(code):
    """Код соседа новее нашего словаря — `internal` с исходными кодом и словом, а
    не падение разбора."""
    e = ApiError.from_wire(code, "brand_new", {"x": 1})
    assert e.name == "internal"
    assert e.data["code"] == code and e.data["message"] == "brand_new" and e.data["x"] == 1


def test_known_wire_code_keeps_name_and_drops_non_dict_data():
    e = ApiError.from_wire(-32017, "conflict", ["not", "dict"])
    assert e.name == "conflict" and e.data == {}


def test_invalid_helper():
    e = invalid("$.a", "почему")
    assert e.name == "invalid" and e.data == {"path": "$.a", "why": "почему"}


# ── проверка у отправителя ───────────────────────────────────────────────────
@pytest.mark.parametrize("meta", [Meta(idem="k" * 129), Meta(actor=""), Meta(dl=0), Meta(rid="B1"),
                                  Meta(fds=MAX_FDS + 1)], ids=repr)
def test_meta_checked_refuses_before_sending(meta):
    """Отправитель проверяет раздел `@` тем же правилом, что получатель: отказ виден
    сразу у себя, а не загадочным `frame` от соседа."""
    with pytest.raises(ApiError) as ei:
        meta.checked()
    assert ei.value.name == "frame"


def test_meta_checked_returns_equal_meta():
    m = Meta("telegram:1", "k" * 128, 5, "b1>a2", 2)
    assert m.checked() == m


@pytest.mark.parametrize("name,ok", [("items.get", True), ("a.b.c.d", True), ("a", True), ("a.b.c.d.e", False),
                                     ("Items.get", False), ("items." + "x" * 32, True),
                                     ("items." + "x" * 33, False), ("", False)])
def test_valid_method(name, ok):
    assert frame.valid_method(name) is ok


def test_frame_refusal_of_request_keeps_its_id():
    """Отказ кадра запроса с читаемым номером привязан к номеру: клиент получает
    его сразу, а не ждёт до потолка времени."""
    with pytest.raises(ApiError) as ei:
        frame.parse(b'{"jsonrpc":"2.0","id":17,"method":"Bad.Name"}')
    assert ei.value.name == "frame" and ei.value.ident == 17
    with pytest.raises(ApiError) as ei:
        frame.parse(b'{"jsonrpc":"2.0","id":"17","method":"a.b"}')
    assert ei.value.ident is None
    with pytest.raises(ApiError) as ei:
        frame.parse(b'{"jsonrpc":"2.0","id":3,"result":1,"error":{}}')
    assert ei.value.ident is None, "номер ответа — не номер запроса"


# ── вес строки и потолок контейнеров ─────────────────────────────────────────
def test_containers_and_weight():
    """Вес — длина и цена значений: 96 на объект или список, 40 на запятую, 72 на
    двоеточие, 28 на кавычку."""
    line = b'[{"a":1},[1,2],"x"]'
    assert frame.containers(line) == 3
    assert frame.weight(line) == len(line) + 96 * 3 + 40 * 3 + 72 * 1 + 28 * 4
    assert frame.containers(b'{"a":"[[["}') == 4, "скобки в строках — тоже в счёт (оценка сверху)"


def _deep_size(o, seen):
    if id(o) in seen:
        return 0
    seen.add(id(o))
    n = sys.getsizeof(o)
    if isinstance(o, dict):
        n += sum(_deep_size(k, seen) + _deep_size(v, seen) for k, v in o.items())
    elif isinstance(o, list):
        n += sum(_deep_size(x, seen) for x in o)
    return n


SHAPES_OF_VALUES = {
    "empty_objs": [{} for _ in range(3000)],
    "empty_lists": [[] for _ in range(3000)],
    "nested": [[[i]] for i in range(2000)],
    "short_strs": ["ab%d" % i for i in range(3000)],
    "two_char_strs": [chr(97 + i % 26) + chr(97 + i // 26 % 26) for i in range(3000)],
    "ints": [1000 + i for i in range(3000)],
    "floats": [i + 0.5 for i in range(3000)],
    "dict_keys": {"k%d" % i: i for i in range(3000)},
    "objs_1_key": [{"a": i} for i in range(3000)],
    "objs_3_keys": [{"id": i, "name": "n%d" % i, "on": True} for i in range(2000)],
    "pairs": [[i, i] for i in range(2000)],
    "nulls": [None] * 3000,
    "bools": [True, False] * 1500,
    "obj_of_objs": {"k%d" % i: {} for i in range(2000)},
}


@pytest.mark.parametrize("name", list(SHAPES_OF_VALUES))
def test_weight_is_not_below_the_real_memory(name):
    """Оценка веса — не ниже памяти разобранного для каждой формы значений: бюджет
    соединения по ней держит память исполнителя, а не её половину."""
    line = json.dumps(SHAPES_OF_VALUES[name], separators=(",", ":")).encode()
    real = _deep_size(json.loads(line), set())
    assert real <= frame.weight(line), f"{name}: факт {real} больше оценки {frame.weight(line)}"


@pytest.mark.parametrize("line", [b"[" * (frame.MAX_CONTAINERS + 1) + b"]" * (frame.MAX_CONTAINERS + 1),
                                  b"[" + b",".join([b"{}"] * frame.MAX_CONTAINERS) + b"]"],
                         ids=["deep", "wide"])
def test_parse_refuses_too_many_containers_before_parsing(line):
    """Больше `MAX_CONTAINERS` объектов и списков — `limit{containers}` до разбора:
    память под негодное не выделяется, глубокая вложенность — не `parse`."""
    assert frame.MAX_CONTAINERS == 65536
    with pytest.raises(ApiError) as ei:
        frame.parse(line)
    assert (ei.value.name, ei.value.data) == ("limit", {"why": "containers", "max": frame.MAX_CONTAINERS})


def test_containers_at_the_ceiling_pass():
    wire = {"jsonrpc": "2.0", "id": 1, "method": "a.b", "params": {"x": [[] for _ in range(frame.MAX_CONTAINERS - 3)]}}
    line = frame.dump(wire).rstrip(b"\n")
    assert frame.containers(line) == frame.MAX_CONTAINERS
    assert isinstance(frame.parse(line), Request), "ровно на потолке — разбирается"


def test_dump_refuses_too_many_containers():
    with pytest.raises(ApiError) as ei:
        frame.dump([[] for _ in range(frame.MAX_CONTAINERS)])
    assert (ei.value.name, ei.value.data["why"]) == ("limit", "containers")
