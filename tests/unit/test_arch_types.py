"""Сторож типов API: провод выводится из сигнатур — значит, сигнатуры и есть договор.

Проверки:
- строгий mypy по mypy.ini репозитория проходит без единой ошибки;
- в mypy.ini перечислены `awgbot/proto` и каждый `api.py` и `model.py` частей
  новой структуры (переходный `awgbot/agent/models.py` — не модель модуля, а
  `model.py` прежних пакетов domain, infra, runtime, util — наследие; оба не
  требуются);
- `api` и `model` модуля — файлы `api.py` и `model.py`, а не пакеты: каталог
  `api/` или `model/` выпал бы из всех проверок договора, ищущих файлы;
- каждый публичный метод класса `Api` в `awgbot/**/api.py` — обычная функция
  (не `async def`, не генератор), помечен `@read` или `@act`, кодек метода строится по аннотациям, а образец аргументов и ответа
  проходит кодирование → JSON → разбор и возвращается равным себе;
- каждый dataclass, объявленный в `model.py` частей, — тот же круг, даже если
  на него не ссылается ни одна операция;
- секция `[mypy-awgbot.*.api,awgbot.*.model]` запрещает явный `Any` и
  действительно действует (проверка на подставном дереве).

Цена ошибки: метод без вида диспетчер откажется регистрировать на старте —
часть не поднимется у людей, а не в тестах; тип, который кодек не передаёт или
передаёт с потерей (кортеж вернулся списком, перечисление — строкой), ломает
вызов между частями только в бою, на первом реальном запросе; `api.py` вне
mypy тихо обходит строгую проверку, ради которой провод и выводится из типов.
"""
from __future__ import annotations

import configparser
import importlib
import inspect
import importlib.util
import json
import subprocess
import sys
import textwrap
import typing
from pathlib import Path
from types import ModuleType

import pytest

from tests.archkit import PKG, ROOT, module_name, sample

pytestmark = pytest.mark.unit

MYPY_INI = ROOT / "mypy.ini"


# ── mypy ────────────────────────────────────────────────────────────────────

def test_strict_mypy_passes_on_the_configured_files(tmp_path):
    """Кэш — во временный каталог теста: дерево не мусорится, параллельные
    прогоны не делят кэш."""
    r = subprocess.run(
        [sys.executable, "-m", "mypy", "--config-file", str(MYPY_INI), "--cache-dir", str(tmp_path / "mypy")],
        cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert "No module named mypy" not in r.stderr, (
        "mypy не установлен — он в requirements-dev.txt; поставь зависимости разработки")
    assert r.returncode == 0, "строгий mypy нашёл ошибки — исправь типы:\n" + r.stdout[-4000:] + r.stderr[-2000:]


def _mypy_files() -> list[str]:
    cfg = configparser.ConfigParser()
    cfg.read(MYPY_INI, encoding="utf-8")
    return [f.strip().rstrip("/") for f in cfg.get("mypy", "files", fallback="").split(",") if f.strip()]


def covered(path: str, files: list[str]) -> bool:
    """Файл попадает в проверку: назван сам или лежит в названном каталоге."""
    return any(path == f or path.startswith(f + "/") for f in files)


# части новой структуры: в прежних пакетах (domain, infra, runtime, util) `model.py` —
# не модель модуля, а наследие, уходящее переездом
PARTS = ("proto", "common", "render", "core", "agent", "bot")


def _in_parts(name: str) -> list[Path]:
    return [p for part in PARTS for p in (PKG / part).rglob(name) if "__pycache__" not in p.parts]


def _contract_files() -> list[str]:
    return sorted(str(p.relative_to(ROOT)) for name in ("api.py", "model.py") for p in _in_parts(name))


def test_mypy_config_is_strict_and_covers_proto():
    cfg = configparser.ConfigParser()
    cfg.read(MYPY_INI, encoding="utf-8")
    assert cfg.getboolean("mypy", "strict", fallback=False), "в mypy.ini снят strict — провод без строгих типов"
    assert covered("awgbot/proto/codec.py", _mypy_files()), "awgbot/proto выпал из files в mypy.ini"


def test_mypy_config_lists_every_api_and_model_file():
    """Новый `api.py` или `model.py` вне files — строгая проверка его не видит."""
    files = _mypy_files()
    missing = [p for p in _contract_files() if not covered(p, files)]
    assert not missing, "добавь в files в mypy.ini:\n" + "\n".join(missing)


def test_coverage_check_sees_files_and_directories():
    files = ["awgbot/proto", "awgbot/common/log.py"]
    assert covered("awgbot/proto/transport/local.py", files)
    assert covered("awgbot/common/log.py", files)
    assert not covered("awgbot/protocol/api.py", files), "соседний каталог с тем же началом — не покрыт"
    assert not covered("awgbot/agent/users/api.py", files)
    assert "awgbot/agent/models.py" not in _contract_files(), "переходный models.py — не модель модуля"


# ── договор — файлы, не пакеты ─────────────────────────────────────────────

def contract_packages(base: Path) -> list[str]:
    """Каталоги `api/` и `model/` в частях: договор пакетом ускользает от сторожей,
    которые ищут `api.py` и `model.py` (импорты договора, mypy, сериализуемость,
    побочные действия при импорте)."""
    return sorted(str(d.relative_to(base)) for part in PARTS for d in (base / part).rglob("*")
                  if d.is_dir() and d.name in ("api", "model") and "__pycache__" not in d.parts)


def test_contracts_are_files_not_packages():
    found = contract_packages(PKG)
    assert not found, ("договор модуля — файл api.py / model.py, а не каталог: сторожа договора "
                       "ищут файлы и пакет не увидят:\n" + "\n".join(found))


def test_the_package_guard_sees_api_and_model_directories(tmp_path):
    """Сторож сторожа: `api/` с `__init__.py`, `model/` без него (пакет-пространство
    имён) — ловятся; `api.py` и каталог с похожим именем — нет."""
    for rel in ("agent/zzdev/api/__init__.py", "core/zzfw/model/types.py", "agent/zzusr/api.py",
                "bot/zzscr/apis/__init__.py", "agent/zzusr/model.py"):
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("", encoding="utf-8")
    assert contract_packages(tmp_path) == ["agent/zzdev/api", "core/zzfw/model"]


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
            out.append(f"{label}: нет вида — пометь @read или @act (awgbot.proto.dispatch)")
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
    assert not problems, "Api не передаётся по проводу:\n" + "\n".join(problems)


_GOOD = '''
from __future__ import annotations
import enum
from dataclasses import dataclass
from typing import Annotated, Literal
from awgbot.proto.dispatch import act, read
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


# ── договоры в mypy ─────────────────────────────────────────────────────────

CONTRACT_SECTION = "mypy-awgbot.*.api,awgbot.*.model"


def test_mypy_config_forbids_explicit_any_in_contracts():
    cfg = configparser.ConfigParser()
    cfg.read(MYPY_INI, encoding="utf-8")
    assert cfg.has_section(CONTRACT_SECTION), f"в mypy.ini нет секции [{CONTRACT_SECTION}]"
    assert cfg.getboolean(CONTRACT_SECTION, "disallow_any_explicit", fallback=False), (
        "в договорах модулей снят disallow_any_explicit — явный Any прошёл бы mypy")
    assert covered("awgbot/common/version.py", _mypy_files()), "awgbot/common/version.py выпал из files"


def test_mypy_rejects_explicit_any_in_an_api_file_and_only_there(tmp_path):
    """Секция действительно действует: явный `Any` в `awgbot.x.api` — ошибка mypy,
    тот же текст в соседнем `awgbot.x.other` — нет."""
    pkg = tmp_path / "tree" / "awgbot" / "x"
    pkg.mkdir(parents=True)
    (pkg.parent / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    body = "from typing import Any\n\n\ndef f(a: Any) -> int:\n    return 1\n"
    (pkg / "api.py").write_text(body, encoding="utf-8")
    (pkg / "other.py").write_text(body, encoding="utf-8")
    r = subprocess.run(
        [sys.executable, "-m", "mypy", "--config-file", str(MYPY_INI), "--cache-dir", str(tmp_path / "mypy"),
         "awgbot/x/api.py", "awgbot/x/other.py"],
        cwd=tmp_path / "tree", capture_output=True, text=True, timeout=300)
    assert r.returncode == 1, r.stdout + r.stderr
    errors = [ln for ln in r.stdout.splitlines() if ": error:" in ln]
    assert len(errors) == 1 and errors[0].startswith("awgbot/x/api.py") and "Any" in errors[0], r.stdout
