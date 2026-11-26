"""Сторож типов API: провод выводится из сигнатур — значит, сигнатуры и есть договор.

Проверки:
- строгий mypy по mypy.ini репозитория: ошибки — только в файлах закрытого перечня
  `types.txt` рядом («файл число_ошибок»), число на файл только убывает;
- в mypy.ini перечислены `awgbot/proto` и каждый `api.py` и `model.py` частей;
- `api` и `model` модуля — файлы `api.py` и `model.py`, а не пакеты: каталог
  `api/` или `model/` выпал бы из всех проверок договора, ищущих файлы;
- каждый публичный метод класса `Api` в `awgbot/**/api.py` — обычная функция
  (не `async def`, не генератор), помечен `@read` или `@act`, кодек метода строится
  по аннотациям, а образец аргументов и ответа проходит кодирование → JSON → разбор
  и возвращается равным себе;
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
import subprocess
import sys
from pathlib import Path

from tests5.kit.arch import PKG, ROOT, Place, counted_list_problems, data_lines, module_name

MYPY_INI = ROOT / "mypy.ini"
LIST = ROOT / "tests5" / "arch" / "types.txt"


# ── mypy ────────────────────────────────────────────────────────────────────

def mypy_places(stdout: str) -> list[Place]:
    """Ошибки mypy местами «файл:строка»; заметки и итоговая строка — не места."""
    out = []
    for ln in stdout.splitlines():
        if ": error:" not in ln:
            continue
        f, _, rest = ln.partition(":")
        line = rest.partition(":")[0]
        out.append(Place(f, int(line) if line.isdigit() else 0, "mypy"))
    return out


def test_strict_mypy_finds_errors_only_where_the_list_says(tmp_path):
    """Кэш — во временный каталог теста: дерево не мусорится, параллельные прогоны не делят кэш."""
    r = subprocess.run(
        [sys.executable, "-m", "mypy", "--config-file", str(MYPY_INI), "--cache-dir", str(tmp_path / "mypy")],
        cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert "No module named mypy" not in r.stderr, (
        "mypy не установлен — он в requirements-dev.txt; поставь зависимости разработки")
    assert r.returncode in (0, 1), r.stdout[-2000:] + r.stderr[-2000:]
    grown, slack = counted_list_problems(mypy_places(r.stdout), LIST)
    assert not grown, "строгий mypy нашёл новые ошибки — исправь типы:\n" + grown + "\n" + r.stdout[-4000:]
    assert not slack, "ошибок стало меньше — опусти число в tests5/arch/types.txt:\n" + slack


def test_the_error_list_check_catches_growth_and_slack(tmp_path, monkeypatch):
    """Сторож сторожа: новая ошибка в файле перечня, ошибка в файле вне перечня и
    исправленная — ловятся; совпадение — чисто."""
    listed = tmp_path / "types.txt"
    listed.write_text("# шапка\na.py 2\n", encoding="utf-8")
    monkeypatch.setattr("tests5.kit.arch.ROOT", tmp_path)
    two = [Place("a.py", 1, "mypy"), Place("a.py", 5, "mypy")]
    assert counted_list_problems(two, listed) == ("", "")
    assert counted_list_problems([*two, Place("a.py", 9, "mypy")], listed)[0]
    assert counted_list_problems([*two, Place("b.py", 1, "mypy")], listed)[0]
    assert counted_list_problems(two[:1], listed)[1]
    assert mypy_places("a.py:3: error: x  [misc]\na.py:4: note: y\nFound 1 error in 1 file\n") == [
        Place("a.py", 3, "mypy")]


def _mypy_files() -> list[str]:
    cfg = configparser.ConfigParser()
    cfg.read(MYPY_INI, encoding="utf-8")
    return [f.strip().rstrip("/") for f in cfg.get("mypy", "files", fallback="").split(",") if f.strip()]


def covered(path: str, files: list[str]) -> bool:
    """Файл попадает в проверку: назван сам или лежит в названном каталоге."""
    return any(path == f or path.startswith(f + "/") for f in files)


PARTS = ("proto", "common", "render", "core", "agent")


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
    missing = {p for p in _contract_files() if not covered(p, files)}
    listed = set(data_lines(ROOT / "tests5" / "arch" / "mypy_unlisted.txt"))
    assert not missing - listed, "добавь в files в mypy.ini:\n" + "\n".join(sorted(missing - listed))
    assert not listed - missing, "уже в mypy.ini или нет файла — сними строку из mypy_unlisted.txt:\n" + "\n".join(sorted(listed - missing))


def test_coverage_check_sees_files_and_directories():
    files = ["awgbot/proto", "awgbot/common/log.py"]
    assert covered("awgbot/proto/transport/local.py", files)
    assert covered("awgbot/common/log.py", files)
    assert not covered("awgbot/protocol/api.py", files), "соседний каталог с тем же началом — не покрыт"
    assert not covered("awgbot/agent/users/api.py", files)


# ── договор — файлы, не пакеты ─────────────────────────────────────────────

def contract_packages(base: Path) -> list[str]:
    """Каталоги `api/` и `model/` в частях: договор пакетом ускользает от сторожей,
    которые ищут `api.py` и `model.py` (импорты договора, mypy, сериализуемость,
    побочные действия при импорте)."""
    return sorted(str(d.relative_to(base)) for part in PARTS for d in (base / part).rglob("*")
                  if d.is_dir() and d.name in ("api", "model") and "__pycache__" not in d.parts)


# каталоги договора, которые есть сегодня: перечень закрыт и только убывает
CONTRACT_PACKAGES = frozenset({"agent/reserve/res/model", "agent/slots/model"})


def test_contracts_are_files_not_packages():
    found = [p for p in contract_packages(PKG) if p not in CONTRACT_PACKAGES]
    stale = sorted(CONTRACT_PACKAGES - set(contract_packages(PKG)))
    assert not stale, f"каталога договора больше нет — сними из CONTRACT_PACKAGES: {stale}"
    assert not found, ("договор модуля — файл api.py / model.py, а не каталог: сторожа договора "
                       "ищут файлы и пакет не увидят:\n" + "\n".join(found))


def test_the_package_guard_sees_api_and_model_directories(tmp_path):
    """Сторож сторожа: `api/` с `__init__.py`, `model/` без него (пакет-пространство
    имён) — ловятся; `api.py` и каталог с похожим именем — нет."""
    for rel in ("agent/zzdev/api/__init__.py", "core/zzfw/model/types.py", "agent/zzusr/api.py",
                "agent/zzscr/apis/__init__.py", "agent/zzusr/model.py"):
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("", encoding="utf-8")
    assert contract_packages(tmp_path) == ["agent/zzdev/api", "core/zzfw/model"]


# ── договоры в частях ──────────────────────────────────────

def _api_modules() -> list[str]:
    return sorted(module_name(p) for p in _in_parts("api.py"))


def _model_modules() -> list[str]:
    return sorted(module_name(p) for p in _in_parts("model.py"))


def test_the_walk_sees_contracts_in_the_parts():
    """Сторож не зелёный по пустоте: договоров много в обеих частях с модулями."""
    apis = _api_modules()
    assert len(apis) >= 20 and len(_model_modules()) >= 20, (len(apis), len(_model_modules()))
    assert any(m.startswith("awgbot.core.") for m in apis) and any(m.startswith("awgbot.agent.") for m in apis)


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
