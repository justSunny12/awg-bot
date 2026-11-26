"""Сторож сериализуемости договоров: `Api` и модели модулей проходят провод без потерь.

Каждый публичный метод класса `Api` в `api.py` частей — обычная функция (не `async def`,
не генератор), помечен `@read` или `@act`, кодек метода строится по аннотациям, а образец
аргументов и ответа проходит кодирование → JSON → разбор и возвращается равным себе;
каждый dataclass, объявленный в `model.py` частей, — тот же круг, даже если на него не
ссылается ни одна операция. Строгий mypy и форма договоров — `test_types.py`.

Цена ошибки: тип, который кодек не передаёт или передаёт с потерей (кортеж вернулся
списком, перечисление — строкой), ломает вызов между частями только в бою.
"""
from __future__ import annotations

import importlib
import importlib.util
import inspect
import json
import sys
import textwrap
import typing
from pathlib import Path
from types import ModuleType

import pytest

from tests5.kit.arch import PKG, ROOT, data_lines, module_name, sample

# модули, чей образец сегодня круг не проходит: перечень закрыт в обе стороны
WIRE = frozenset(data_lines(ROOT / "tests5" / "arch" / "wire.txt"))

PARTS = ("proto", "common", "render", "core", "agent")


def _in_parts(name: str) -> list[Path]:
    return [p for part in PARTS for p in (PKG / part).rglob(name) if "__pycache__" not in p.parts]


# ── сериализуемость сигнатур ────────────────────────────────────────────────

def api_problems(module: ModuleType) -> list[str]:
    """Что в классе `Api` модуля не пройдёт по проводу; пусто — всё проходит."""
    from awgbot.proto.codec import MethodCodec
    cls = getattr(module, "Api", None)
    if not isinstance(cls, type):
        return [f"{module.__name__}: в api.py нет класса Api"]
    out: list[str] = []
    for name in sorted(dir(cls)):
        if name.startswith("_"):
            continue
        fn = getattr(cls, name)
        if not callable(fn):
            continue
        label = f"{module.__name__}.Api.{name}"
        body = inspect.unwrap(fn)
        if any(f(x) for x in (fn, body) for f in (inspect.iscoroutinefunction, inspect.isasyncgenfunction)):
            out.append(f"{label}: операция — async def; диспетчер зовёт операции синхронно")
            continue
        if inspect.isgeneratorfunction(fn) or inspect.isgeneratorfunction(body):
            out.append(f"{label}: операция — генератор; ответ операции — значение, не поток")
            continue
        if getattr(fn, "__op_kind__", None) not in ("read", "act"):
            out.append(f"{label}: нет вида — пометь @read или @act (awgbot.proto.ops)")
            continue
        try:
            codec = MethodCodec(fn, owner=module.__name__)
            hints = typing.get_type_hints(fn, include_extras=True)
        except Exception as e:                            # noqa: BLE001 — сторож называет любой отказ
            out.append(f"{label}: сигнатура не передаётся по проводу — {e}")
            continue
        try:
            kwargs = {p.name: (0 if p.name in codec.fd_params else sample(hints[p.name])) for p in codec.params}
            back = codec.decode_params(json.loads(json.dumps(codec.encode_params(kwargs))))
            if back != kwargs:
                out.append(f"{label}: аргументы вернулись другими: {kwargs!r} → {back!r}")
            if not codec.fd_result:
                value = sample(hints["return"])
                again = codec.decode_result(json.loads(json.dumps(codec.encode_result(value))))
                if again != value or type(again) is not type(value):
                    out.append(f"{label}: ответ вернулся другим: {value!r} → {again!r}")
        except Exception as e:                            # noqa: BLE001
            out.append(f"{label}: образец не прошёл круг кодирования — {e!r}")
    return out


def _api_modules() -> list[str]:
    return sorted(module_name(p) for p in _in_parts("api.py"))


@pytest.mark.parametrize("mod", _api_modules() or ["(api.py пока нет)"])
def test_every_api_class_is_wire_serialisable(mod):
    if mod.startswith("("):
        pytest.skip("в пакете ещё нет ни одного api.py — работает самопроверка ниже")
    problems = api_problems(importlib.import_module(mod))
    if mod in WIRE:
        assert problems, f"{mod} проходит круг — сними строку из tests5/arch/wire.txt"
        return
    assert not problems, "Api не передаётся по проводу:\n" + "\n".join(problems)


_GOOD = '''
from __future__ import annotations
import enum
from dataclasses import dataclass
from typing import Annotated, Literal
from awgbot.proto.ops import act, read
from awgbot.proto.types import Bytes, Fd, Max, Min, Moment, Net4, Page, Port, WgKey


class Mode(enum.StrEnum):
    ON = "on"
    OFF = "off"


@dataclass(frozen=True)
class Peer:
    key: WgKey
    nets: tuple[Net4, ...]
    port: Port | None
    seen: Moment
    rx: Bytes
    mode: Mode
    tags: dict[str, Annotated[str, Max(32)]]


class Api:
    def __init__(self, db: object) -> None:
        self._db = db

    @read
    def peers(self, limit: Annotated[int, Min(1), Max(100)] = 20,
              after: int | None = None) -> Page[Peer]: ...

    @act
    def rename(self, peer: Annotated[str, Min(1), Max(64)], how: Literal["soft", "hard"],
               modes: list[Mode]) -> bool: ...

    @act
    def restore(self, archive: Fd, note: str = "") -> None: ...

    @read
    def dump(self) -> Fd: ...

    def _helper(self, x):
        return x
'''


def _load(tmp_path: Path, name: str, src: str) -> ModuleType:
    """Подставной модуль api из временного каталога: в sys.modules — на время
    теста, чтобы аннотации dataclass разрешались по своему модулю."""
    path = tmp_path / f"{name}.py"
    path.write_text(textwrap.dedent(src), encoding="utf-8")
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def fake_api(tmp_path):
    made: list[str] = []

    def make(src: str) -> ModuleType:
        name = f"_arch_probe_api_{len(made)}_{abs(hash(str(tmp_path)))}"
        made.append(name)
        return _load(tmp_path, name, src)
    yield make
    for name in made:
        sys.modules.pop(name, None)


def test_a_well_typed_api_passes_the_guard(fake_api):
    """Хороший Api — страница dataclass, псевдонимы, пределы, перечисление,
    Literal, необязательные, дескриптор аргументом и ответом — проходит."""
    assert api_problems(fake_api(_GOOD)) == []


@pytest.mark.parametrize("bad, why", [
    ("    @read\n    def load(self, share: float) -> int: ...\n", "float"),
    ("    @read\n    def load(self, share) -> int: ...\n", "нет аннотации"),
    ("    @read\n    def load(self, share: int): ...\n", "нет аннотации ответа"),
    ("    def load(self, share: int) -> int: ...\n", "@read или @act"),
    ("    @act\n    def load(self, *shares: int) -> int: ...\n", "только именуемые"),
    ("    @read\n    def load(self) -> Loose: ...\n", "замороженным"),
    ("    @read\n    def load(self, x: int | str) -> int: ...\n", "T | None"),
    ("    @read\n    def load(self) -> bytes: ...\n", "bytes"),
    ("    @read\n    async def load(self) -> int: ...\n", "async def"),
    ("    @act\n    async def load(self) -> int:\n        yield 1\n", "async def"),
    ("    @read\n    def load(self) -> int:\n        yield 1\n", "генератор"),
    ("    async def load(self) -> int: ...\n", "async def"),
])
def test_the_guard_catches_a_method_the_wire_cannot_carry(fake_api, bad, why):
    """Сторож сторожа: float, нет аннотации, нет вида, *args, незамороженный
    dataclass, объединение, bytes, `async def` и генератор — каждый ловится с
    понятной причиной."""
    src = (_GOOD + "\n\n@dataclass\nclass Loose:\n    n: int\n\n\n"
           "class Api(Api):\n" + bad)
    problems = api_problems(fake_api(src))
    assert len(problems) == 1 and "load" in problems[0] and why in problems[0], problems


def test_a_module_without_api_class_is_reported(fake_api):
    assert api_problems(fake_api("X = 1\n")) != [], "api.py без класса Api — тоже провал"


def test_the_round_trip_catches_a_lossy_codec(fake_api, monkeypatch):
    """Круг кодирования — не формальность: кодек, теряющий тип (кортеж вернулся
    списком), ловится, хотя кодек строится без ошибок."""
    from awgbot.proto import codec
    real = codec.MethodCodec.decode_result

    def lossy(self, wire):
        out = real(self, wire)
        return list(out.items) if hasattr(out, "items") and not isinstance(out, dict) else out
    monkeypatch.setattr(codec.MethodCodec, "decode_result", lossy)
    problems = api_problems(fake_api(_GOOD))
    assert any("peers" in p and "ответ" in p for p in problems), problems


# ── модели модулей ──────────────────────────────────────────────────────────

def model_problems(module: ModuleType) -> list[str]:
    """Каждый dataclass, объявленный в `model.py`, передаётся по проводу без
    потерь — и тот, на который пока не ссылается ни одна операция."""
    import dataclasses

    from awgbot.proto.codec import codec_of
    out: list[str] = []
    for name, obj in sorted(vars(module).items()):
        if not (isinstance(obj, type) and dataclasses.is_dataclass(obj) and obj.__module__ == module.__name__):
            continue
        label = f"{module.__name__}.{name}"
        params = getattr(obj, "__parameters__", ())
        tp = obj[tuple(int for _ in params)] if params else obj   # обобщённую — с целым на месте параметров
        try:
            codec = codec_of(tp)
            value = sample(tp)
            back = codec.dec(json.loads(json.dumps(codec.enc(value, "$"))), "$")
        except Exception as e:                            # noqa: BLE001 — сторож называет любой отказ
            out.append(f"{label}: модель не передаётся по проводу — {e}")
            continue
        if back != value or type(back) is not type(value):
            out.append(f"{label}: образец вернулся другим: {value!r} → {back!r}")
    return out


def _model_modules() -> list[str]:
    return sorted(module_name(p) for p in _in_parts("model.py"))


@pytest.mark.parametrize("mod", _model_modules() or ["(model.py пока нет)"])
def test_every_model_dataclass_is_wire_serialisable(mod):
    if mod.startswith("("):
        pytest.skip("в частях ещё нет ни одного model.py — работает самопроверка ниже")
    problems = model_problems(importlib.import_module(mod))
    if mod in WIRE:
        assert problems, f"{mod} проходит круг — сними строку из tests5/arch/wire.txt"
        return
    assert not problems, "модель не передаётся по проводу:\n" + "\n".join(problems)


_MODEL = '''
from __future__ import annotations
import enum
from dataclasses import dataclass
from typing import Annotated, Generic, TypeVar
from awgbot.proto.types import Max, Moment, Net4
from datetime import date

T = TypeVar("T")


class Kind(enum.StrEnum):
    A = "a"


@dataclass(frozen=True)
class Unused:
    """На неё не ссылается ни одна операция — проверяется всё равно."""
    at: Moment
    nets: tuple[Net4, ...]
    kind: Kind
    note: Annotated[str, Max(10)] | None = None


@dataclass(frozen=True)
class Box(Generic[T]):
    items: tuple[T, ...]
'''


def test_a_well_typed_model_passes(fake_api):
    assert model_problems(fake_api(_MODEL)) == []


@pytest.mark.parametrize("bad, why", [
    ("from typing import Any\n\n\n@dataclass(frozen=True)\nclass Loose:\n    x: Any\n", "Any"),
    ("@dataclass\nclass Loose:\n    x: int\n", "замороженным"),
    ("@dataclass(frozen=True)\nclass Loose:\n    x: float\n", "float"),
    ("@dataclass(frozen=True)\nclass Loose:\n    when: date\n", "date"),
])
def test_the_model_guard_catches_a_field_the_wire_cannot_carry(fake_api, bad, why):
    """Сторож сторожа: поле `Any`, незамороженный dataclass, float, дата — ловятся,
    хотя ни одна операция на модель не ссылается."""
    problems = model_problems(fake_api(_MODEL + "\n\n" + bad))
    assert len(problems) == 1 and "Loose" in problems[0] and why in problems[0], problems


@pytest.mark.parametrize("name", ["Seconds", "WgPriv", "WgKey", "Port", "Moment"])
def test_a_shaped_sample_passes_the_shape_of_its_own_type(name):
    """Образец псевдонима словаря — значение, которое принимает проверка формы самого типа."""
    from awgbot.proto import types as t
    tp = getattr(t, name)
    assert t.SHAPES[tp](sample(tp)), name


def test_a_sample_with_a_shape_check_meets_it():
    """У исхода исполнения инвариант между полями (при `ok` назван `how`, но не `why`): образец
    обнуляет необязательное поле, а не нарушает форму, — кодек его примет."""
    from awgbot.core.model import Ran
    ran = sample(Ran[int])
    assert ran.wire_problem() is None and ran.end == "ok" and ran.how is not None and ran.why is None, ran


def test_the_wire_list_names_only_existing_contracts():
    assert WIRE <= set(_api_modules()) | set(_model_modules()), sorted(WIRE - set(_api_modules()) - set(_model_modules()))
