"""Кодек провода (proto/codec.py): значение ↔ JSON по аннотации типа.

Сторожим три свойства. Круговой проход: любое допустимое значение любого
допустимого типа после кодирования, строки JSON и разбора возвращается тем же
значением того же типа — иначе устройство, сохранённое через бота, приходит
обратно с перечислением-строкой, кортежем-списком или `True` вместо `1`.
Строгость разбора: лишнее поле, не тот тип, выход за предел — отказ
`invalid` с путём до места; молча принятое «почти то» — это клиент другой
версии, который пишет в базу не то, что думает. Отказ недопустимого типа —
`SchemaError` при построении: `float`, `bytes`, нестрогий dataclass в
сигнатуре должны валить старт и сторожа, а не первый вызов в бою.
"""
import dataclasses
import enum
import json
import random
import typing
from dataclasses import dataclass, field
from datetime import datetime
from typing import Annotated, Any, Literal, NewType, Optional

import pytest

from awgbot.proto import codec
from awgbot.proto.codec import MethodCodec, SchemaError, decode, encode
from awgbot.proto.errors import ApiError
from awgbot.proto.types import (Actor, Addr4, Bytes, Fd, IfName, Max, Min, Moment, Net4, Page, Port, SHAPES,
                                WgKey)
from tests.protokit import Color, Item, assert_same, sample

pytestmark = pytest.mark.unit


# ── образцовые типы (на уровне модуля: аннотации разрешаются по его глобалам) ─
class Mode(enum.StrEnum):
    ON = "on"
    OFF = "off"


@dataclass(frozen=True)
class Inner:
    id: int
    name: str


@dataclass(frozen=True)
class Outer:
    inner: Inner
    items: tuple[Inner, ...]
    by_name: dict[str, Inner]
    note: str | None = None
    mode: Mode = Mode.ON
    extra: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class Net:
    addr: Addr4
    net: Net4
    port: Port
    key: WgKey
    iface: IfName
    since: Moment
    used: Bytes
    who: Actor


@dataclass(frozen=True)
class Limited:
    name: Annotated[str, Min(2), Max(5)]
    n: Annotated[int, Min(-3), Max(3)]
    tags: Annotated[tuple[str, ...], Max(2)]
    m: Annotated[dict[str, int], Min(1)]


@dataclass(frozen=True)
class SelfRef:
    value: int
    next: "SelfRef | None"


@dataclass(frozen=True)
class MutA:
    b: "MutB | None"


@dataclass(frozen=True)
class MutB:
    a: MutA


@dataclass
class Loose:
    id: int


@dataclass(frozen=True)
class WithFd:
    fd: Fd


@dataclass(frozen=True)
class WithFloat:
    x: float


@dataclass(frozen=True)
class NoInit:
    id: int
    derived: int = field(init=False, default=0)


# аннотация-строка, которую не разрешить по глобалам модуля
Unresolved = dataclasses.make_dataclass("Unresolved", [("x", "NoSuchType")], frozen=True)


class Level(enum.IntEnum):
    LOW = 1


Plain = NewType("Plain", str)

# каждый допустимый вид типа и их вложения — для кругового прохода
ROUND_TYPES = [
    int, str, bool, type(None),
    Literal["a", "b", 3, True],
    Color, Mode,
    tuple[int, ...], list[str], dict[str, int], tuple[tuple[str, ...], ...],
    int | None, Optional[str], list[int | None], dict[str, list[Mode]],
    Inner, Outer, Net, Limited, Item,
    Page[Item], Page[int], Page[Page[str]], Page[Inner] | None,
    Moment, Bytes, Addr4, Net4, Port, WgKey, IfName, Actor,
    Annotated[str, Max(3)], Annotated[int, Min(0), Max(10)], Annotated[list[int], Min(1), Max(3)],
    Annotated[Port, Max(1024)], tuple[Net, ...], dict[str, Page[Outer]],
]


def _wire(tp, value):
    return json.loads(json.dumps(encode(tp, value), ensure_ascii=False))


def _invalid(tp, wire):
    with pytest.raises(ApiError) as ei:
        decode(tp, wire)
    assert ei.value.name == "invalid", f"{tp!r} / {wire!r}: отказ {ei.value.name} вместо invalid"
    return ei.value.data


# ── круговой проход ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("tp", ROUND_TYPES, ids=repr)
def test_every_allowed_type_survives_the_wire_unchanged(tp):
    """Значение, прошедшее строку провода, равно исходному с точностью до типа
    на каждом уровне: иначе модель на той стороне не та, что у отправителя."""
    rng = random.Random(f"proto-codec:{tp!r}")
    for _ in range(60):
        value = sample(tp, rng)
        back = decode(tp, _wire(tp, value))
        assert_same(back, value)


def test_sample_is_deterministic_for_the_same_seed():
    """Генератор образцов — от зерна: упавший круговой проход воспроизводится
    тем же зерном, а не «иногда»."""
    a = [sample(Outer, random.Random(7)) for _ in range(3)]
    b = [sample(Outer, random.Random(7)) for _ in range(3)]
    assert a == b


def test_generic_page_keeps_items_typed():
    """`Page[Item]` — обобщённый dataclass: элементы приходят `Item`, курсор — целым."""
    page = Page((Item(1, "a", Color.GREEN, ("x",)),), 1)
    back = decode(Page[Item], _wire(Page[Item], page))
    assert_same(back, page)
    assert isinstance(back.items[0].color, Color), "перечисление пришло строкой"


def test_defaults_apply_when_field_is_absent_on_the_wire():
    """Поле с умолчанием можно не прислать: клиент прежней версии, не знающий
    нового поля с умолчанием, по-прежнему понятен."""
    got = decode(Outer, {"inner": {"id": 1, "name": "a"}, "items": [], "by_name": {}})
    assert got == Outer(Inner(1, "a"), (), {})
    assert got.extra == [] and got.mode is Mode.ON


def test_encode_writes_every_field_including_defaults():
    """Отправитель пишет все поля: получатель не обязан знать наши умолчания."""
    wire = encode(Outer, Outer(Inner(1, "a"), (), {}))
    assert set(wire) == {"inner", "items", "by_name", "note", "mode", "extra"}
    assert wire["mode"] == "on" and wire["note"] is None


# ── строгость разбора ────────────────────────────────────────────────────────
@pytest.mark.parametrize("tp,wire", [
    (int, True), (int, False), (int, "1"), (int, 1.0), (int, None),
    (bool, 1), (bool, 0), (bool, "true"),
    (str, 1), (str, None), (str, ["a"]),
    (type(None), 0), (type(None), ""),
    (Literal["a", 3, True], 1),          # 1 — не True
    (Literal["a", 3, True], "3"),
    (Literal["a", 3, True], "b"),
    (Color, "blue"), (Color, 1), (Color, "RED"),
    (tuple[int, ...], (1,)), (tuple[int, ...], {"0": 1}), (tuple[int, ...], [1, "2"]),
    (list[str], "abc"),
    (dict[str, int], [["a", 1]]), (dict[str, int], {"a": "1"}),
    (int | None, "1"),
], ids=repr)
def test_wrong_wire_type_is_refused(tp, wire):
    """bool не проходит за целое и наоборот, строка — за число, кортеж Python
    (его на проводе не бывает) — за массив: провод строгий в обе стороны."""
    _invalid(tp, wire)


@pytest.mark.parametrize("value,why", [(True, "bool за int"), (1.0, "float за int")])
def test_encode_refuses_bool_and_float_for_int(value, why):
    """Исполнитель не вернёт `True` вместо счётчика: кодирование ответа проверяет то же."""
    with pytest.raises(ApiError) as ei:
        encode(int, value)
    assert ei.value.name == "invalid", why


def test_encode_refuses_plain_str_for_strenum_and_list_for_tuple():
    """Ответ кодируется по аннотации: не то, что объявлено, — отказ, а не проход."""
    for tp, value in [(Color, "red"), (tuple[int, ...], [1]), (list[int], (1,)), (Inner, {"id": 1, "name": "a"})]:
        with pytest.raises(ApiError) as ei:
            encode(tp, value)
        assert ei.value.name == "invalid", f"{tp!r} / {value!r}"


def test_extra_field_is_refused_with_its_path():
    """Лишнее поле — отказ с путём до него: клиент новее, приславший поле, которого
    здесь нет, узнаёт, какое именно."""
    data = _invalid(Outer, {"inner": {"id": 1, "name": "a", "x": 1}, "items": [], "by_name": {}})
    assert data["path"] == "$.inner.x", data


def test_missing_field_without_default_is_refused_with_its_path():
    data = _invalid(Outer, {"inner": {"id": 1}, "items": [], "by_name": {}})
    assert data["path"] == "$.inner.name", data


@pytest.mark.parametrize("wire,path", [
    ({"inner": {"id": "1", "name": "a"}, "items": [], "by_name": {}}, "$.inner.id"),
    ({"inner": {"id": 1, "name": "a"}, "items": [{"id": 1, "name": "a"}, {"id": 2, "name": 3}], "by_name": {}},
     "$.items[1].name"),
    ({"inner": {"id": 1, "name": "a"}, "items": [], "by_name": {"k": {"id": True, "name": "a"}}}, "$.by_name.k.id"),
    ({"inner": {"id": 1, "name": "a"}, "items": [], "by_name": {}, "mode": "maybe"}, "$.mode"),
    ({"inner": {"id": 1, "name": "a"}, "items": [], "by_name": {}, "extra": [1, None]}, "$.extra[1]"),
    ({"inner": {"id": 1, "name": "a"}, "items": [], "by_name": {}, "note": 5}, "$.note"),
    ({"inner": [], "items": [], "by_name": {}}, "$.inner"),
])
def test_refusal_path_points_to_the_exact_place(wire, path):
    """Путь в отказе — до места: по нему клиент рисует, какое поле не так."""
    assert _invalid(Outer, wire)["path"] == path


@pytest.mark.parametrize("tp,good,bad", [
    (Moment, ["2026-11-05T14:05:00+03:00", "2026-11-05T11:05:00+00:00", "2026-11-05T14:05:00-05:30"],
     ["2026-11-05T14:05:00", "вчера", "", 1730800000, "2026-11-05T14:05:00+03:00" + " " * 20,
      "2026-11-05T11:05:00Z", "2026-11-05 14:05:00+03:00", "2026-11-05T14:05:00.123456+03:00",
      "2026-11-05T14:05+03:00", "2026-11-05T14:05:00+0300", "20261105T140500+03:00"]),
    (Bytes, [0, 1, 1 << 50], [-1, True, "1"]),
    (Addr4, ["0.0.0.0", "10.0.0.1", "255.255.255.255"],
     ["256.1.1.1", "1.2.3", "01.2.3.4", "1.2.3.4/32", "::1", " 1.2.3.4", 167772161]),
    (Net4, ["10.0.0.0/24", "0.0.0.0/0", "192.168.1.7/32"],
     ["10.0.0.1/24", "10.0.0.0", "10.0.0.0/33", "10.0.0.0/024", "10.0.0.0/255.255.255.0", 1]),
    (Port, [1, 22, 65535], [0, 65536, -1, True, "22"]),
    (WgKey, ["A" * 43 + "=", "qwertyuiopasdfghjklzxcvbnm1234567890ABCDEFE="],
     ["A" * 43, "A" * 44, "!" * 43 + "=", "QUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFB"]),
    (IfName, ["awg0", "eth0.100", "wg-gw_1", "a" * 15], ["", "a" * 16, "eth 0", "awg/0", "awg:0"]),
    (Actor, ["telegram:1", f"telegram:{2 ** 63 - 1}", "cli:root", "apikey:abc123", "system:reserve.quorum"],
     ["telegram:0", "telegram:01", f"telegram:{2 ** 63}", "telegram:" + "9" * 19, "telegram:" + "9" * 20,
      "cli:user", "apikey:ABC", "system:", "bot:1", "", "telegram:1 "]),
], ids=lambda x: getattr(x, "__name__", None))
def test_alias_shape_is_checked_on_both_sides(tp, good, bad):
    """Псевдоним словаря несёт форму: адрес с битами хоста в сети, порт 0, ключ
    не на 32 байта не проходят ни разбор, ни кодирование ответа."""
    for v in good:
        assert decode(tp, v) == v, f"{tp.__name__}: {v!r} — верная форма отвергнута"
        assert encode(tp, v) == v
    for v in bad:
        _invalid(tp, v)
        with pytest.raises(ApiError):
            encode(tp, v)


def test_every_alias_of_the_vocabulary_has_a_shape_and_round_trips():
    """Каждый псевдоним словаря `proto.types` проверяется по форме: новый псевдоним
    без формы — дыра в разборе."""
    assert set(SHAPES) == {Moment, Bytes, Addr4, Net4, Port, WgKey, IfName, Actor}
    for tp in SHAPES:
        rng = random.Random(tp.__name__)
        for _ in range(20):
            v = sample(tp, rng)
            assert decode(tp, _wire(tp, v)) == v


@pytest.mark.parametrize("wire,field_,key", [
    ({"name": "a", "n": 0, "tags": [], "m": {"a": 1}}, "name", "min"),
    ({"name": "abcdef", "n": 0, "tags": [], "m": {"a": 1}}, "name", "max"),
    ({"name": "ab", "n": -4, "tags": [], "m": {"a": 1}}, "n", "min"),
    ({"name": "ab", "n": 4, "tags": [], "m": {"a": 1}}, "n", "max"),
    ({"name": "ab", "n": 0, "tags": ["a", "b", "c"], "m": {"a": 1}}, "tags", "max"),
    ({"name": "ab", "n": 0, "tags": [], "m": {}}, "m", "min"),
])
def test_limits_on_string_number_and_collection(wire, field_, key):
    """Предел — на длине строки и набора и на значении числа; отказ несёт его
    значение: клиент скажет «не длиннее 5», а не «что-то не так»."""
    data = _invalid(Limited, wire)
    assert data["path"] == f"$.{field_}" and key in data, data


def test_limits_hold_at_the_boundary():
    v = Limited("abcde", 3, ("a", "b"), {"a": 1})
    assert decode(Limited, _wire(Limited, v)) == v
    v = Limited("ab", -3, (), {"a": 1})
    assert decode(Limited, _wire(Limited, v)) == v


def test_limit_is_checked_on_encode_too():
    """Ответ длиннее объявленного предела — отказ у исполнителя, а не у клиента."""
    with pytest.raises(ApiError) as ei:
        encode(Annotated[str, Max(3)], "abcd")
    assert ei.value.name == "invalid" and ei.value.data.get("max") == 3


def test_int_is_bounded_to_64_bits():
    """Целое провода — в 64 бита: дальше оно не ляжет в SQLite и сломает запись."""
    for v in (2 ** 63 - 1, -(2 ** 63), 0):
        assert decode(int, v) == v and encode(int, v) == v
    for v in (2 ** 63, -(2 ** 63) - 1, 10 ** 30):
        _invalid(int, v)
        with pytest.raises(ApiError):
            encode(int, v)


def test_lone_surrogate_string_is_invalid():
    """Строка с одиночным суррогатом в UTF-8 не записывается: отказ разбора, а не
    сбой записи строки провода позже."""
    for v in ("\ud800", "a\udfffb"):
        _invalid(str, v)
        with pytest.raises(ApiError):
            encode(str, v)
    assert decode(str, "ё😀") == "ё😀"


def test_nested_limits_take_the_strictest():
    """Вложенные пределы складываются: внешний мягче — действует внутренний."""
    tp = Annotated[Annotated[str, Max(3), Min(2)], Max(5), Min(1)]
    assert decode(tp, "abc") == "abc"
    assert _invalid(tp, "abcd")["max"] == 3
    assert _invalid(tp, "a")["min"] == 2
    num = Annotated[Annotated[int, Min(10)], Min(0)]
    assert _invalid(num, 5)["min"] == 10


@dataclass(frozen=True)
class Checked:
    id: int

    def __post_init__(self):
        if self.id < 0:
            raise ValueError("id не может быть отрицательным")


def test_post_init_refusal_is_invalid():
    """Проверка модели в `__post_init__` — отказ `invalid` с путём, а не голое
    исключение, роняющее обработку."""
    assert decode(Checked, {"id": 1}) == Checked(1)
    data = _invalid(Checked, {"id": -1})
    assert data == {"path": "$", "why": "model", "want": "Checked"}, "текст исключения модели ушёл в отказ"
    data = _invalid(tuple[Checked, ...], [{"id": 1}, {"id": -5}])
    assert data["path"] == "$[1]"


# ── недопустимые типы ────────────────────────────────────────────────────────
@pytest.mark.parametrize("tp", [
    float, bytes, datetime, Any, object, complex, Level,
    Loose, WithFd, WithFloat, NoInit, Unresolved,
    dict[int, str], dict, list, tuple, tuple[int, str], tuple[int], tuple[()],
    int | str, int | str | None, typing.Union[int, bool],
    Plain, Fd, list[Fd], Fd | None,
    SelfRef, MutA, Page, list[float], dict[str, bytes],
    Literal[1.5], Literal[Mode.ON],
    Annotated[int, "max 3"], Annotated[bool, Max(1)], Annotated[Literal["a"], Max(1)],
    Annotated[int | None, Max(1)], Annotated[Inner, Max(1)],
], ids=repr)
def test_disallowed_type_fails_at_build_time(tp):
    """Недопустимый тип — `SchemaError` при построении кодека (на старте и в
    стороже), а не NameError, TypeError разбора или проход в бою."""
    with pytest.raises(SchemaError):
        codec._build(tp, {}, ())


def test_schema_error_is_raised_by_public_codec_of():
    with pytest.raises(SchemaError):
        codec.codec_of(float)


# ── кодек метода ─────────────────────────────────────────────────────────────
class Sig:
    def add(self, profile: int, name: Annotated[str, Max(8)], color: Color = Color.RED,
            *, tags: tuple[str, ...] = ()) -> Item: ...

    def nothing(self) -> None: ...

    def upload(self, fd: Fd, size: Bytes) -> int: ...

    def download(self, name: str) -> Fd: ...

    def two(self, a: Fd, b: Fd) -> None: ...


def test_method_params_by_name_with_defaults():
    """Аргументы по именам; не присланный аргумент с умолчанием не появляется —
    метод возьмёт своё умолчание."""
    mc = MethodCodec(Sig.add, owner="items")
    assert mc.label == "items.add"
    wire = mc.encode_params({"profile": 1, "name": "ab"})
    assert wire == {"profile": 1, "name": "ab"}
    got = mc.decode_params({"profile": 1, "name": "ab", "color": "green", "tags": ["x"]})
    assert_same(got, {"profile": 1, "name": "ab", "color": Color.GREEN, "tags": ("x",)})


@pytest.mark.parametrize("wire,path,why", [
    ({"profile": 1, "name": "ab", "zzz": 1}, "$.zzz", "extra_arg"),
    ({"name": "ab"}, "$.profile", "missing_arg"),
    ({"profile": "1", "name": "ab"}, "$.profile", None),
    ({"profile": 1, "name": "abcdefghi"}, "$.name", None),
])
def test_method_params_refusals(wire, path, why):
    mc = MethodCodec(Sig.add)
    with pytest.raises(ApiError) as ei:
        mc.decode_params(wire)
    assert ei.value.name == "invalid" and ei.value.data["path"] == path, ei.value.data
    if why:
        assert ei.value.data["why"] == why


def test_method_params_must_be_an_object():
    with pytest.raises(ApiError) as ei:
        MethodCodec(Sig.add).decode_params([1, "ab"])
    assert ei.value.name == "invalid"


def test_method_result_round_trip_and_none():
    mc = MethodCodec(Sig.add)
    item = Item(1, "a", Color.GREEN)
    assert_same(mc.decode_result(json.loads(json.dumps(mc.encode_result(item)))), item)
    nothing = MethodCodec(Sig.nothing)
    assert nothing.encode_result(None) is None
    with pytest.raises(ApiError):
        nothing.encode_result(0)


def test_fd_as_argument_and_as_result():
    """Дескриптор — аргументом (по проводу номер среди приложенных) или ответом
    целиком; список аргументов-дескрипторов — в порядке объявления."""
    up = MethodCodec(Sig.upload)
    assert up.fd_params == ("fd",) and not up.fd_result
    assert up.decode_params({"fd": 0, "size": 10}) == {"fd": 0, "size": 10}
    with pytest.raises(ApiError):
        up.decode_params({"fd": -1, "size": 10})
    with pytest.raises(ApiError):
        up.decode_params({"fd": True, "size": 10})
    down = MethodCodec(Sig.download)
    assert down.fd_result and down.fd_params == ()
    assert MethodCodec(Sig.two).fd_params == ("a", "b")


def _f_varargs(self, *args: int) -> None: ...
def _f_kwargs(self, **kw: int) -> None: ...
def _f_posonly(self, a: int, /) -> None: ...
def _f_noann(self, a) -> None: ...
def _f_noret(self, a: int): ...
def _f_float(self, a: float) -> None: ...
def _f_ret_bytes(self) -> bytes: ...
def _f_fd_default(self, fd: Fd = Fd(0)) -> None: ...
def _f_unresolved(self, a: int) -> None: ...


_f_unresolved.__annotations__["a"] = "NoSuchName"


@pytest.mark.parametrize("fn", [_f_varargs, _f_kwargs, _f_posonly, _f_noann, _f_noret, _f_float, _f_ret_bytes,
                                _f_fd_default, _f_unresolved], ids=lambda f: f.__name__)
def test_method_signature_outside_the_wire_is_a_schema_error(fn):
    """*args, **kwargs, аргумент без аннотации, ответ без аннотации, неразрешимая
    аннотация — ошибка описания при регистрации, а не сюрприз в вызове."""
    with pytest.raises(SchemaError):
        MethodCodec(fn)


def test_codec_is_built_once_per_type():
    """Кодек строится один раз: разбор в бою не обходит аннотации заново."""
    assert codec.codec_of(Outer) is codec.codec_of(Outer)
    assert dataclasses.is_dataclass(Outer)
