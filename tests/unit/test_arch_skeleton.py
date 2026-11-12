"""Сторож каркаса трёх частей: пакеты на месте, реестр владения читается,
точка входа не запускает то, чего ещё нет, прежний путь `awgbot.core.*` пуст.

Что проверяется:
- пакеты core, agent, render, proto, common существуют и описаны в `__init__.py`;
- в awgbot/core пока только `__init__.py` и маяк `compat.py` — часть,
  работающая от root, наполняется своим этапом, а не случайным переносом;
- `owners.toml` загружается, владелец каждой записи — существующий модуль своей
  части (`agent.reserve` → awgbot/agent/reserve);
- `python -m awgbot <часть>` пока отказывает кодом 2 и ничего не создаёт, без
  части — прежний старт;
- `awgbot.core.config` и прочие прежние модули ушли, и их никто не импортирует
  (кроме маяка `awgbot.core.compat`).

Цена ошибки: юнит части, запущенный раньше срока, поднял бы полупустой процесс
от root рядом с живым ботом; импорт прежнего `awgbot.core.config` в забытом
месте падает только при вызове — у людей на хосте, а не в прогоне; запись
реестра на несуществующий модуль даёт сторожу владения пустое место, которому
«разрешено» всё.
"""
from __future__ import annotations

import ast
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.archkit import PKG, ROOT, imports, module_name

pytestmark = pytest.mark.unit

PARTS_PKGS = ("core", "agent", "render", "proto", "common")


# ── пакеты ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", PARTS_PKGS)
def test_each_part_package_exists_and_says_what_it_is(name):
    init = PKG / name / "__init__.py"
    assert init.is_file(), f"нет пакета awgbot/{name}"
    doc = ast.get_docstring(ast.parse(init.read_text(encoding="utf-8")))
    assert doc and len(doc) >= 40, (
        f"awgbot/{name}/__init__.py без описания: что часть делает и что ей можно импортировать")


# ── реестр владения ─────────────────────────────────────────────────────────

# Таблицы базы и ключи состояния записаны в реестр все сразу — раньше, чем их владельцы
# переехали: по реестру раскладывается состояние и выводятся перечни журнала, реплики и копий.
# Здесь — модули агента, которых ещё нет; опечатка в имени владельца в перечень не попадёт.
# Все владельцы переехали: перечень пуст. Вписать в него существующий модуль нельзя (сторож ниже).
AHEAD: frozenset[str] = frozenset()
AHEAD_KINDS = frozenset({"db", "state"})


def present_ahead(ahead: frozenset, pkg: Path = PKG) -> list[str]:
    """Имена из `ahead`, чей модуль уже есть: пакет с `__init__.py` или файл модуля."""
    out = []
    for name in sorted(ahead):
        path = pkg.joinpath(*name.split("."))
        if path.with_suffix(".py").is_file() or (path / "__init__.py").is_file():
            out.append(name)
    return out


def test_ahead_holds_only_modules_that_do_not_exist_yet():
    """Переехавший владелец снимается из AHEAD: иначе перечень пропускает запись реестра на модуль,
    который есть, но в котором переименовали или убрали владельца, — пустое место, которому «разрешено» всё."""
    there = present_ahead(AHEAD)
    assert not there, f"в AHEAD модули, которые уже есть, — сними их из перечня: {there}"


def test_the_ahead_check_sees_a_module_that_already_exists(tmp_path):
    """Сторож сторожа: существующий пакет и файл модуля ловятся, отсутствующий — нет."""
    (tmp_path / "agent" / "users").mkdir(parents=True)
    (tmp_path / "agent" / "users" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "agent" / "enums.py").write_text("", encoding="utf-8")
    (tmp_path / "agent" / "half").mkdir()                    # каталог без __init__.py — пакета нет
    ahead = frozenset({"agent.users", "agent.enums", "agent.half", "agent.nosuchmodule"})
    assert present_ahead(ahead, tmp_path) == ["agent.enums", "agent.users"]


def missing_owners(registry, pkg: Path = PKG, ahead: frozenset = frozenset()) -> list[str]:
    """Записи реестра, чей владелец не существующий пакет или модуль своей части; владелец
    таблицы или ключей состояния из `ahead` — модуль, который ещё переедет."""
    out = []
    for rec in registry.records:
        path = pkg.joinpath(*rec.owner.split("."))
        if rec.kind in AHEAD_KINDS and rec.owner in ahead:
            continue
        if not (path.with_suffix(".py").is_file() or (path / "__init__.py").is_file()):
            out.append(f'[{rec.kind}."{rec.name}"]: владелец {rec.owner} — нет awgbot/{rec.owner.replace(".", "/")}')
    return out


def test_the_owners_registry_loads_and_every_owner_exists():
    from awgbot.proto import owners
    owners.load.cache_clear()
    registry = owners.load()
    bad = missing_owners(registry, ahead=AHEAD)
    assert not bad, ("в owners.toml владелец указывает в пустоту — поправь запись или перенеси модуль "
                     "(будущий владелец таблицы или ключей состояния — в AHEAD):\n" + "\n".join(bad))
    unused = AHEAD - {rec.owner for rec in registry.records if rec.kind in AHEAD_KINDS}
    assert not unused, f"в AHEAD модули, которыми реестр не владеет ничем: {sorted(unused)}"


def test_an_owner_ahead_of_its_move_is_let_through_only_for_tables_and_state():
    from awgbot.proto import owners
    reg = owners.parse('[db."users"]\nowner = "agent.nosuchmodule"\n'
                       '[state."st_x"]\nowner = "agent.nosuchmodule"\nkeys = ["x_key"]\n'
                       '[sock."x"]\nowner = "agent.nosuchmodule"\n')
    bad = missing_owners(reg, ahead=frozenset({"agent.nosuchmodule"}))
    assert len(bad) == 1 and bad[0].startswith('[sock."x"]'), bad


def test_the_owner_check_sees_a_dead_owner():
    """Сторож сторожа: запись на несуществующий модуль ловится, на существующий — нет."""
    from awgbot.proto import owners
    reg = owners.parse('[db."clients"]\nowner = "agent"\n'
                       '[db."users"]\nowner = "agent.nosuchmodule"\n'
                       '[tool."join"]\npart = "agent"\n'
                       '[sock."x"]\nowner = "core.compat"\n')
    bad = missing_owners(reg)
    assert len(bad) == 1 and "agent.nosuchmodule" in bad[0], bad


# ── точка входа ─────────────────────────────────────────────────────────────

def test_part_name_is_read_from_the_first_argument():
    from awgbot.__main__ import _part
    assert _part(["x"]) is None, "без аргумента — прежний старт"
    assert _part(["x", "core"]) == "core"
    assert _part(["x", "agent"]) == "agent" and _part(["x", "bot"]) == "bot"
    assert _part(["x", "что-то"]) is None, "не часть — прежний старт, а не отказ"


@pytest.mark.parametrize("part", ["agent", "bot"])             # core — уже процесс: его старт проверяют тесты core
def test_running_a_part_refuses_with_code_2_and_touches_nothing(tmp_path, part):
    cwd, home = tmp_path / "cwd", tmp_path / "home"
    cwd.mkdir()
    home.mkdir()
    env = {**os.environ, "PYTHONPATH": str(ROOT), "HOME": str(home), "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, "-m", "awgbot", part], cwd=cwd, env=env,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 2, f"python -m awgbot {part}: код {r.returncode}, ждали 2\n{r.stderr[-2000:]}"
    assert part in r.stderr, "отказ называет часть — человек в журнале должен понять, что не запустилось"
    left = sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*") if p.is_file())
    assert left == [], f"отказ части оставил файлы: {left}"


# ── прежний путь awgbot.core ────────────────────────────────────────────────

def test_the_old_config_module_is_gone():
    assert importlib.util.find_spec("awgbot.core.config") is None, (
        "awgbot/core/config.py вернулся — конфигурация живёт в awgbot.common.config")
    assert importlib.util.find_spec("awgbot.core.settings") is None, "настройки — в awgbot.common.settings"


# имена модулей прежнего `awgbot/core` (до деления на части): они переехали в common и agent,
# а под этим путём теперь живёт часть core со своими модулями
# прежний `awgbot.core.zone` (пояс показа) переехал в `awgbot.common.clock`; имя `awgbot.core.zone` теперь у
# пакета гостевой зоны резерва (этап 2, шаг (г)) — его импорты законны, сторож имя не трогает
OLD_CORE = frozenset({"config", "settings", "clock", "models", "enums", "blocks", "access_cache"})


def old_core_imports(path: Path, src: str | None = None) -> list[str]:
    """Импорты прежних модулей `awgbot.core.<имя из OLD_CORE>` в файле — в любом виде."""
    src = path.read_text(encoding="utf-8") if src is None else src
    hits = [f"{i.line}: {i.target}" for i in imports(path, src)
            if i.target.startswith("awgbot.core.") and i.target.split(".")[2] in OLD_CORE]
    mod = module_name(path)
    pkg = mod if path.name == "__init__.py" else mod.rpartition(".")[0]
    for node in ast.walk(ast.parse(src)):
        # `from awgbot.core import config` — модуля нет, разбор импортов отдаёт «awgbot.core»
        if isinstance(node, ast.ImportFrom):
            head = node.module or ""
            if node.level:
                base = pkg.split(".")
                base = base[:len(base) - (node.level - 1)] if node.level > 1 else base
                head = ".".join(base + ([node.module] if node.module else []))
            if head == "awgbot.core":
                hits += [f"{node.lineno}: awgbot.core.{a.name}" for a in node.names if a.name in OLD_CORE]
    return sorted(set(hits))


def _product_files() -> list[Path]:
    return [p for d in (PKG, ROOT / "tools") for p in sorted(d.rglob("*.py")) if "__pycache__" not in p.parts]


def test_nothing_imports_the_old_core_modules():
    bad = [f"{p.relative_to(ROOT)}:{h}" for p in _product_files() for h in old_core_imports(p)]
    assert not bad, ("импорт прежнего awgbot.core — config, settings, clock и compat живут в awgbot.common, "
                     "модели — в awgbot.agent:\n" + "\n".join(bad))


def test_the_old_core_scan_sees_every_form():
    """Сторож сторожа: `from awgbot.core import config`, `import awgbot.core.settings`,
    относительный, ленивый и строкой — находятся; маяк compat — нет."""
    probe = PKG / "agent" / "probe.py"
    src = ("from awgbot.core import compat\n"
           "import awgbot.core.compat\n"
           "def f():\n    from awgbot.core import config, compat\n"
           "    import awgbot.core.settings\n"
           "    from ..core import clock\n"
           "    import importlib\n    return importlib.import_module('awgbot.core.models')\n")
    hits = sorted(h.split(": ")[1] for h in old_core_imports(probe, src))
    assert hits == ["awgbot.core.clock", "awgbot.core.config", "awgbot.core.models", "awgbot.core.settings"], hits


# ── точка входа без рантайма ────────────────────────────────────────────────

def module_level_imports(src: str) -> list[str]:
    """Импорты, исполняемые при загрузке модуля вне блока `if __name__ == "__main__":`
    и вне функций."""
    out = []

    def walk(body):
        for st in body:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if isinstance(st, ast.If) and isinstance(st.test, ast.Compare) and isinstance(st.test.left, ast.Name) \
                    and st.test.left.id == "__name__":
                continue
            if isinstance(st, ast.Import):
                out.extend(a.name for a in st.names)
            elif isinstance(st, ast.ImportFrom):
                out.append(st.module or "")
            for field in ("body", "orelse", "finalbody"):
                walk(getattr(st, field, []) or [])
            for h in getattr(st, "handlers", []) or []:
                walk(h.body)
    walk(ast.parse(src).body)
    return out


def test_the_entry_point_does_not_import_the_runtime_at_module_level():
    """Запуск части не должен читать env и конфигурацию прежнего процесса: рантайм
    грузится только в прежнем старте."""
    found = module_level_imports((PKG / "__main__.py").read_text(encoding="utf-8"))
    bad = [m for m in found if m == "awgbot.runtime" or m.startswith("awgbot.runtime.")]
    assert not bad, f"awgbot/__main__.py импортирует рантайм при загрузке: {bad} — перенеси в main()"


def test_the_module_level_scan_sees_top_level_and_spares_functions_and_main():
    src = ("import sys\nfrom awgbot.runtime.main import main\n"
           "try:\n    import awgbot.runtime.x\nexcept ImportError:\n    pass\n"
           "def f():\n    from awgbot.runtime import y\n"
           "if __name__ == '__main__':\n    from awgbot.runtime import z\n")
    assert module_level_imports(src) == ["sys", "awgbot.runtime.main", "awgbot.runtime.x"]


@pytest.mark.parametrize("part,code", [("core", 1), ("agent", 2), ("bot", 2)])
def test_running_a_part_loads_no_runtime(tmp_path, part, code):
    """Поведенчески: после запуска части в процессе нет ни одного модуля рантайма,
    конфигурации прежнего процесса и aiogram. Части `agent` и `bot` отказывают
    (код 2); core стартует по-настоящему и здесь не поднимается — каталога его
    сокета нет (код 1), — но к этому моменту он уже загрузил всё своё."""
    script = ("import runpy, sys\n"
            f"sys.argv = ['awgbot', {part!r}]\n"
            "try:\n    runpy.run_module('awgbot', run_name='__main__')\n"
            "except SystemExit as e:\n    code = e.code\n"
            "print(code, sorted(m for m in sys.modules if m.startswith(('awgbot.runtime', 'awgbot.common.config', "
            "'awgbot.common.settings', 'awgbot.infra', 'awgbot.domain', 'awgbot.bot', 'aiogram'))))\n")
    r = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=60,
                       env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1",
                            "AWG_CORE_STATE": str(tmp_path / "state"),
                            "AWG_CORE_SOCK": str(tmp_path / "нет-такого" / "core.sock")})
    assert r.stdout.strip() == f"{code} []", f"python -m awgbot {part}: {r.stdout.strip()!r}\n{r.stderr[-2000:]}"


@pytest.mark.parametrize("part", ["core", "agent", "bot"])
def test_a_part_refuses_cleanly_even_with_a_broken_environment(tmp_path, part):
    """Негодный ADMIN_ID и несуществующий каталог конфигурации прежнему старту
    фатальны; запуск части их не читает — код 2 и одна строка, без трассы."""
    env = {**os.environ, "PYTHONPATH": str(ROOT), "HOME": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1",
           "ADMIN_ID": "x", "AWG_BOT_CONF_DIR": str(tmp_path / "нет-такого"),
           "AWG_CORE_AGENT_UID": "x"}                        # core читает только своё окружение: негодное — тоже код 2
    r = subprocess.run([sys.executable, "-m", "awgbot", part], cwd=tmp_path, env=env,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 2, f"код {r.returncode}, ждали 2\n{r.stderr[-2000:]}"
    assert "Traceback" not in r.stderr, f"отказ части с трассой:\n{r.stderr[-2000:]}"
    assert part in r.stderr
    assert not (tmp_path / "нет-такого").exists(), "запуск части создал каталог конфигурации"
