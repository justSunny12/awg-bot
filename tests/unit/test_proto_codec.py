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
from awgbot.proto.types import (Actor, Addr4, Bytes, Fd, IfAddr4, IfName, Max, Min, Moment, Net4, Page, Port, SHAPES,
                                STR_MAX, WgKey)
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
    Moment, Bytes, Addr4, Net4, IfAddr4, Port, WgKey, IfName, Actor,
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
    (IfAddr4, ["10.0.0.1/24", "169.254.88.1/26", "10.0.0.0/24", "192.168.1.7/32", "0.0.0.0/0"],
     ["10.0.0.1", "10.0.0.1/33", "10.0.0.1/024", "10.0.0.1/255.255.255.0", " 10.0.0.1/24", "10.0.0.1/24 ",
      "10.0.0.1/24\n", "10.0.0.1/24 # x", "fd00::1/64", "garbage", "", 1]),
    (Port, [1, 22, 65535], [0, 65536, -1, True, "22"]),
    (WgKey, ["A" * 43 + "=", "qwertyuiopasdfghjklzxcvbnm1234567890ABCDEFE="],
     ["A" * 43, "A" * 44, "!" * 43 + "=", "QUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFB"]),
    (IfName, ["awg0", "eth0.100", "wg-gw_1", "a" * 15, "0a"],
     ["", "a" * 16, "eth 0", "awg/0", "awg:0", "-awg0", "--help", ".awg", "_awg"]),   # имя уходит аргументом команды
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


@pytest.mark.parametrize("v,ok", [
    ("guest:alpha", True), ("guest:a", True), ("guest:srv-2_b", True), ("guest:" + "a" * 32, True),
    ("guest:", False), ("guest:Alpha", False), ("guest:-a", False), ("guest:_a", False), ("guest:a b", False),
    ("guest:" + "a" * 33, False), ("guest:а", False), ("guest:a:b", False), ("guests:a", False),
])
def test_guest_agent_actor_shape(v, ok):
    """Гостевой агент действует как `guest:<сторона>`, сторона — строчные латинские
    буквы, цифры, `-` и `_`, с буквы или цифры, до 32 знаков. Шире — и в журнал
    действий и в области ключей попадают имена, которые не сверить ни с одной
    стороной; уже — гостевой агент не назовёт себя вовсе."""
    if ok:
        assert decode(Actor, v) == v and encode(Actor, v) == v, f"{v!r} — верная форма отвергнута"
    else:
        _invalid(Actor, v)
        with pytest.raises(ApiError):
            encode(Actor, v)


def test_every_alias_of_the_vocabulary_has_a_shape_and_round_trips():
    """Каждый псевдоним словаря `proto.types` проверяется по форме: новый псевдоним
    без формы — дыра в разборе."""
    assert set(SHAPES) == {Moment, Bytes, Addr4, Net4, IfAddr4, Port, WgKey, IfName, Actor}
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


# ── предел строки по умолчанию ───────────────────────────────────────────────
# Строка без своего предела в договоре — не длиннее STR_MAX байт UTF-8. Цена
# ошибки: без предела одна строка съедает потолок строки провода и бюджет
# соединения, и большое поле молча перестаёт ехать у всех; предел в знаках
# вместо байт пропускает вчетверо больше на эмодзи и вдвое — на кириллице.
ASCII_OK = "a" * STR_MAX
ASCII_OVER = "a" * (STR_MAX + 1)
CYR_OK = "я" * (STR_MAX // 2)                  # два байта на знак: ровно STR_MAX байт
CYR_OVER = "я" * (STR_MAX // 2 + 1)
WIDE_OK = "😀" * (STR_MAX // 4)                # четыре байта на знак
WIDE_OVER = "😀" * (STR_MAX // 4 + 1)

Text = Annotated[str, Max(200_000)]             # псевдоним с пределом автора


@dataclass(frozen=True)
class Note:
    body: str


@dataclass(frozen=True)
class Box:
    note: Note
    tags: list[str]
    seq: tuple[str, ...]
    attrs: dict[str, str]
    maybe: str | None = None


@dataclass(frozen=True)
class Report:
    text: Annotated[Text, Min(1)]
    title: Annotated[str, Min(1)]


def _box(**kw):
    return Box(**{"note": Note("n"), "tags": [], "seq": (), "attrs": {}, **kw})


def _box_wire(**kw):
    return {"note": {"body": "n"}, "tags": [], "seq": [], "attrs": {}, "maybe": None, **kw}


# (тип, значение Python, значение провода, путь до строки)
PLACES = [
    pytest.param(str, lambda s: s, lambda s: s, "$", id="str"),
    pytest.param(str | None, lambda s: s, lambda s: s, "$", id="optional"),
    pytest.param(list[str], lambda s: ["ok", s], lambda s: ["ok", s], "$[1]", id="list"),
    pytest.param(tuple[str, ...], lambda s: ("ok", s), lambda s: ["ok", s], "$[1]", id="tuple"),
    pytest.param(dict[str, str], lambda s: {"k": s}, lambda s: {"k": s}, "$.k", id="dict-value"),
    pytest.param(Note, lambda s: Note(s), lambda s: {"body": s}, "$.body", id="model-field"),
    pytest.param(Box, lambda s: _box(note=Note(s)), lambda s: _box_wire(note={"body": s}),
                 "$.note.body", id="nested-model"),
    pytest.param(Box, lambda s: _box(tags=["a", s]), lambda s: _box_wire(tags=["a", s]),
                 "$.tags[1]", id="model-list"),
    pytest.param(Box, lambda s: _box(seq=(s,)), lambda s: _box_wire(seq=[s]),
                 "$.seq[0]", id="model-tuple"),
    pytest.param(Box, lambda s: _box(attrs={"k": s}), lambda s: _box_wire(attrs={"k": s}),
                 "$.attrs.k", id="model-dict"),
    pytest.param(Box, lambda s: _box(maybe=s), lambda s: _box_wire(maybe=s), "$.maybe", id="model-optional"),
]


def _refused_above_max(fn, *a):
    with pytest.raises(ApiError) as ei:
        fn(*a)
    assert ei.value.name == "invalid", f"отказ {ei.value.name} вместо invalid"
    return ei.value.data


@pytest.mark.parametrize("tp,py,wire,path", PLACES)
@pytest.mark.parametrize("ok", [ASCII_OK, CYR_OK, WIDE_OK], ids=["ascii", "cyrillic", "wide"])
def test_string_exactly_at_default_limit_passes_both_ways(tp, py, wire, path, ok):
    """Строка ровно в STR_MAX байт проходит в любом месте и в обе стороны:
    предел — включительно, иначе поле ровно на пределе ломается у одной стороны."""
    assert encode(tp, py(ok)) == wire(ok), f"{path}: кодирование строки на пределе"
    assert decode(tp, wire(ok)) == py(ok), f"{path}: разбор строки на пределе"


@pytest.mark.parametrize("tp,py,wire,path", PLACES)
@pytest.mark.parametrize("over", [ASCII_OVER, CYR_OVER, WIDE_OVER], ids=["ascii", "cyrillic", "wide"])
def test_string_one_char_over_default_limit_is_refused_both_ways_with_path(tp, py, wire, path, over):
    """На знак больше — отказ `invalid{path, above_max, max}` и у кодирующего, и у
    разбирающего, с путём до самой строки: клиент видит, какое поле велико."""
    want = {"path": path, "why": "above_max", "max": STR_MAX}
    assert _refused_above_max(encode, tp, py(over)) == want, "кодирование пропустило или не то место"
    assert _refused_above_max(decode, tp, wire(over)) == want, "разбор пропустил или не то место"


def test_limit_is_counted_in_bytes_not_chars():
    """Кириллица короче STR_MAX знаков, но длиннее STR_MAX байт, — отказ: предел
    меряет провод, а не знаки."""
    s = "я" * (STR_MAX - 1)
    assert len(s) < STR_MAX
    assert _refused_above_max(decode, str, s)["max"] == STR_MAX
    assert _refused_above_max(encode, str, s)["max"] == STR_MAX


def test_method_argument_and_result_obey_default_limit_both_ways():
    """Аргумент и ответ метода — та же строка провода: предел и у клиента до
    отправки, и у исполнителя на разборе и на ответе."""
    class Api:
        def put(self, text: str) -> str: ...

    mc = MethodCodec(Api.put)
    assert mc.decode_params({"text": CYR_OK}) == {"text": CYR_OK}
    assert mc.encode_result(ASCII_OK) == ASCII_OK
    want = {"path": "$.text", "why": "above_max", "max": STR_MAX}
    assert _refused_above_max(mc.encode_params, {"text": CYR_OVER}) == want
    assert _refused_above_max(mc.decode_params, {"text": ASCII_OVER}) == want
    want = {"path": "$", "why": "above_max", "max": STR_MAX}
    assert _refused_above_max(mc.encode_result, CYR_OVER) == want
    assert _refused_above_max(mc.decode_result, ASCII_OVER) == want


def test_explicit_max_above_default_lets_big_string_through():
    """Предел автора больше STR_MAX — решение договора: большая строка проходит в
    обе стороны, и предел автора считается в знаках, как всегда."""
    tp = Annotated[str, Max(STR_MAX)]
    big = "я" * STR_MAX                               # вдвое больше STR_MAX байт
    assert encode(tp, big) == big and decode(tp, big) == big, "предел по умолчанию наложился на явный"
    tp = Annotated[str, Max(200_000)]
    s = "x" * 150_000
    assert encode(tp, s) == s and decode(tp, s) == s
    assert decode(list[tp], [s]) == [s] and decode(dict[str, tp], {"k": s}) == {"k": s}
    data = _refused_above_max(decode, tp, "x" * 200_001)
    assert data["max"] == 200_000, data


def test_explicit_max_below_default_is_the_one_that_acts():
    tp = Annotated[str, Max(10)]
    assert decode(tp, "x" * 10) == "x" * 10
    assert _refused_above_max(decode, tp, "x" * 11)["max"] == 10
    assert _refused_above_max(encode, tp, "x" * 11)["max"] == 10


def test_min_without_max_keeps_default_limit():
    """Нижний предел без верхнего — не разрешение на любую длину."""
    tp = Annotated[str, Min(1)]
    assert decode(tp, ASCII_OK) == ASCII_OK
    assert _refused_above_max(decode, tp, ASCII_OVER)["max"] == STR_MAX
    assert _refused_above_max(encode, tp, CYR_OVER)["max"] == STR_MAX
    assert "min" in _refused_above_max(decode, tp, ""), "нижний предел перестал действовать"


def test_alias_with_max_inside_min_acts_as_one_author_limit():
    """Псевдоним `Text` с пределом автора, обёрнутый ещё в `Min`, — один предел
    автора: большое проходит, его предел и `Min` действуют, а соседнее поле без
    `Max` по-прежнему под пределом по умолчанию."""
    big = "x" * 150_000
    r = Report(big, "t")
    assert decode(Report, _wire(Report, r)) == r, "псевдоним с Max потерял предел автора под Min"
    assert _invalid(Report, {"text": "x" * 200_001, "title": "t"}) == {
        "path": "$.text", "why": "above_max", "max": 200_000}
    assert "min" in _invalid(Report, {"text": "", "title": "t"})
    assert _invalid(Report, {"text": "a", "title": ASCII_OVER}) == {
        "path": "$.title", "why": "above_max", "max": STR_MAX}


@pytest.mark.parametrize("tp,key", [
    (dict[str, int], "k" * (STR_MAX + 1)),
    (dict[str, int], "я" * (STR_MAX // 2 + 1)),
    (dict[str, Text], "k" * (STR_MAX + 1)),           # предел значения ключ не снимает
])
def test_key_over_default_limit_is_refused_both_ways(tp, key):
    """Ключ словаря — тоже строка провода: длинный ключ — отказ `key`, а не
    обход предела через имя вместо значения."""
    assert _refused_above_max(decode, tp, {key: 1 if tp is dict[str, int] else "v"}) == {"path": "$", "why": "key"}
    assert _refused_above_max(encode, tp, {key: 1 if tp is dict[str, int] else "v"}) == {"path": "$", "why": "key"}
    ok = "я" * (STR_MAX // 2)
    assert decode(dict[str, int], {ok: 1}) == {ok: 1}, "ключ ровно на пределе отвергнут"


def test_dispatcher_refuses_big_result_and_big_argument_without_declared_limit():
    """Сквозь диспетчер: операция без объявленного предела, вернувшая большую
    строку, — клиенту `internal{result_signature}`, а не строка, валящая провод;
    большая строка аргументом — `invalid{above_max}`, и метод не исполнен."""
    from awgbot.proto.dispatch import Dispatcher, Session
    from awgbot.proto.ops import act, read
    from awgbot.proto.frame import Meta, Request

    class Texts:
        def __init__(self):
            self.taken = []

        @read
        def give(self, n: int) -> str:
            return "я" * n

        @act
        def take(self, text: str) -> int:
            self.taken.append(len(text))
            return len(text)

    api = Texts()
    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}))
    d.add("t", api)
    s = Session("bot")
    resp, _ = d.handle(s, Request("t.give", {"n": STR_MAX // 2}, Meta(), 1))
    assert resp.error is None and resp.result == CYR_OK, resp.error
    resp, _ = d.handle(s, Request("t.give", {"n": STR_MAX // 2 + 1}, Meta(), 2))
    assert resp.error is not None and resp.error.name == "internal", resp
    assert resp.error.data.get("why") == "result_signature", resp.error.data
    resp, _ = d.handle(s, Request("t.take", {"text": CYR_OVER}, Meta(), 3))
    assert resp.error is not None and resp.error.name == "invalid", resp
    assert resp.error.data == {"path": "$.text", "why": "above_max", "max": STR_MAX}, resp.error.data
    assert api.taken == [], "метод исполнен с аргументом сверх предела"
    resp, _ = d.handle(s, Request("t.take", {"text": CYR_OK}, Meta(), 4))
    assert resp.error is None and api.taken == [STR_MAX // 2], resp.error
