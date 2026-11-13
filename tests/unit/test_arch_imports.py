"""Сторож направления импортов между частями.

Части говорят друг с другом только по проводу: `proto` — сам провод и словарь
типов, `common` — помощники без состояния, `render` — тексты событий; `core`
(хост, root), `agent` (данные и логика) и `bot` (Telegram) друг друга не
импортируют. Правила:

    proto  → proto, common            и стандартная библиотека, ничего стороннего
    common → common                   и стандартная библиотека, yaml / ruamel
    render → proto, common, render
    core   → proto, common, core      и стандартная библиотека, ничего стороннего
    agent  → proto, common, render, agent
    bot    → proto, common, render, bot и договоры модулей агента
             (`agent.<модуль>….api` / `….model`, не `kernel`, не `_…`)
    aiogram — только в bot

В счёт идут ленивые импорты внутри функций, относительные и строковые
(`importlib.import_module("…", "пакет")`, `__import__("…")`, позиционно и по
имени), а также цепочки атрибутов от импортированных имён
(`devices.store.insert()` после `from awgbot.agent import devices`).

Механика загрузки кода в частях proto, core, agent, bot, render, common
запрещена по упоминанию, а не по приёму: импорт `importlib` (и подмодулей),
`imp`, `zipimport`, `pkgutil`, `runpy`, `builtins`, `pydoc`, `code`, `marshal`;
имена `__import__`, `__builtins__`, `exec`, `eval`, `compile`; атрибуты
загрузчика; `sys.modules` в любой форме, в том числе строкой в `getattr`.
Такой импорт сторож не прочтёт, а перечень приёмов обхода бесконечен.
В новых модулях частей нет и опасных средств хоста: `from … import *`;
запуска процессов вне `core/os/` (`subprocess`, `multiprocessing`,
`os.system|popen|exec*|spawn*|posix_spawn*|fork*`,
`asyncio.create_subprocess_exec|shell`, `pty`,
`concurrent.futures.ProcessPoolExecutor`); `sqlite3` вне ядра агента,
хранилища модуля агента и `bot/store`; `ctypes`, `pickle`, `marshal`,
`shelve`, `site`; записи в `sys.path`.
Это растяжка против невнимательности, а не барьер против намеренного обхода:
нарочный обход статический разбор не остановит, от него защищает ревью.
Исключения — перечнем «файл: токены — зачем» в
tests/fixtures/arch_loader_exceptions.txt: только модули с начала переезда,
перечень закреплён и сверяется с деревом в обе стороны. Прежние пакеты
(domain, infra, runtime, util) сами не ограничиваются — они уходят переездом,
но новые части не вправе тянуть их.

Внутри частей с модулями (agent, core) чужой модуль — только `api` и
`model`: ни сам пакет `<X>` (его `__init__`), ни `<X>.store`, `<X>.jobs`,
`<X>.events` и прочее — импортом и цепочкой атрибутов. Ядро агента
(`agent.kernel`) и плоские переходные файлы — не модули; в боте закрыты только
хранилище и закрытое чужого пакета, `bot/store` открыт всей части.

Что нарушает правила сегодня, записано в tests/fixtures/arch_imports_legacy.txt.
Список только убывает: его длина — потолок `CEILING` ниже, а источник строки —
только модуль из перечня на начало переезда (tests/fixtures/arch_modules_at_start.txt).

Договор модуля агента (`agent/**/api.py`, `model.py`) при импорте тянет только
стандартную библиотеку, `proto`, `common` и чужие договоры — его импортирует
бот, и база, aiogram или ядро агента не должны оказаться в его процессе.
Договор (agent и core) импортируется без побочных действий: в чистом процессе
под `sys.addaudithook` — ни файла вне дерева пакета и стандартной библиотеки
(и ни одного на запись), ни сети, процесса, правки файловой системы,
окружения и базы.

Цена ошибки: импорт агента из core затянет в процесс root всю логику с её
зависимостями — то, ради чего root отделён, теряется молча; ленивый импорт
aiogram вне бота роняет шлюз без адаптера в момент вызова, а не на старте;
строка, дописанная в список «на время», становится разрешением навсегда.
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from tests.archkit import (PKG, ROOT, START, breaks, contract_imports, data_lines, dynamic_tricks, host_problems,
                           imports,
                           loader_tokens, module_name, part_of, pin_problem, RULES, start_modules)

pytestmark = pytest.mark.unit

LEGACY = ROOT / "tests" / "fixtures" / "arch_imports_legacy.txt"
# Строк в списке наследия ровно столько. Число только уменьшается: переехал импорт —
# убери строку и уменьши потолок на столько же.
CEILING = 106
# Снимок списка на начало ветки: список — всегда его подмножество; сам снимок закреплён.
LEGACY_START = ROOT / "tests" / "fixtures" / "arch_imports_legacy_start.txt"
LEGACY_START_PIN = ("dbcb7e77fb2cd2a6586eeb59515f11f15d8550f52c7f3d9048c783625cce9eb9", 264)
START_PIN = ("49ab1409b5daecd138b18a17e6ae43f24508e0842ee4b99dd5bf0b0de3508fd5", 657)


def _sources() -> list[Path]:
    return [p for p in sorted(PKG.rglob("*.py")) if "__pycache__" not in p.parts]


def _violations() -> dict[str, list[str]]:
    """{«источник -> цель»: [«файл:строка (почему)», …]} по всему пакету."""
    out: dict[str, list[str]] = {}
    for path in _sources():
        mod = module_name(path)
        for imp in imports(path):
            why = breaks(mod, imp.target)
            if why is not None:
                out.setdefault(f"{mod} -> {imp.target}", []).append(
                    f"{path.relative_to(ROOT)}:{imp.line} ({why})")
    return out


def _legacy_lines() -> list[str]:
    return [ln for ln in LEGACY.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.startswith("#")]


def ceiling_problem(count: int, ceiling: int) -> str | None:
    if count > ceiling:
        return (f"в списке наследия {count} строк при потолке {ceiling}: список только убывает — "
                "новое нарушение исправляется в коде")
    if count < ceiling:
        return f"в списке наследия {count} строк — уменьши потолок до {count}"
    return None


def newcomers(lines: list[str], start: frozenset[str]) -> list[str]:
    """Строки, чей источник — модуль, которого не было на начало переезда."""
    return [ln for ln in lines if ln.split(" -> ")[0] not in start]


def test_no_import_breaks_the_direction_outside_the_legacy_list():
    """Нового нарушения нет: каждое сегодняшнее — строкой в списке наследия."""
    legacy = set(_legacy_lines())
    fresh = {k: v for k, v in _violations().items() if k not in legacy}
    assert not fresh, (
        "импорт против направления частей — разведи через провод (proto) или перенеси "
        "общее в common; в список наследия новые нарушения не дописываются:\n"
        + "\n".join(f"{k}\n    {'; '.join(v)}" for k, v in sorted(fresh.items())))


def test_every_legacy_line_still_matches_an_import():
    """Список только убывает: переехавший импорт уносит свою строку, иначе
    строка потом прикроет такое же нарушение, вернувшееся обратно."""
    stale = sorted(set(_legacy_lines()) - set(_violations()))
    assert not stale, (
        "этих импортов больше нет — убери строки из tests/fixtures/arch_imports_legacy.txt:\n"
        + "\n".join(stale))


def test_the_legacy_list_is_sorted_unique_and_well_formed():
    """Строки «модуль -> модуль», без повторов и по порядку: дифф списка — ровно
    то, что переехало, без перестановок."""
    lines = _legacy_lines()
    bad = [ln for ln in lines if len(ln.split(" -> ")) != 2 or not ln.startswith("awgbot.")]
    assert not bad, f"строки не по форме «awgbot.источник -> цель»: {bad}"
    assert len(set(lines)) == len(lines), "повтор в списке наследия импортов"
    assert lines == sorted(lines), "список наследия импортов не отсортирован — отсортируй (sort)"


def test_the_legacy_list_is_exactly_at_its_ceiling():
    """Потолок не даёт дописать строку молча, а равенство — накопить запас:
    после переезда потолок опускается тем же коммитом."""
    problem = ceiling_problem(len(_legacy_lines()), CEILING)
    assert problem is None, problem


def test_only_modules_that_existed_before_the_move_have_legacy_lines():
    """Новый модуль — в любой части, в том числе в bot и common, — начинает
    чистым: строка наследия ему не положена."""
    hidden = newcomers(_legacy_lines(), start_modules())
    assert not hidden, (
        "источник строки — модуль, которого не было на начало переезда: нарушение исправляется "
        "в коде, а не записывается в список:\n" + "\n".join(hidden))


def outside_snapshot(lines: list[str], snapshot: list[str]) -> list[str]:
    return [ln for ln in lines if ln not in set(snapshot)]


@pytest.mark.parametrize("path, pin", [(START, START_PIN), (LEGACY_START, LEGACY_START_PIN)],
                         ids=["modules_at_start", "imports_legacy_start"])
def test_the_start_snapshots_are_pinned(path, pin):
    """Снимки на начало ветки не дописываются: иначе «новый» модуль или новая
    строка наследия проходят правкой снимка, а не кода."""
    problem = pin_problem(path, *pin)
    assert problem is None, problem


def test_the_legacy_list_is_a_subset_of_its_start_snapshot():
    """Строка, которой не было на начало ветки, — новое нарушение, даже если
    взамен убрана другая и длина в пределах потолка."""
    extra = outside_snapshot(_legacy_lines(), data_lines(LEGACY_START))
    assert not extra, ("в списке наследия строки, которых нет в снимке на начало ветки, — "
                       "нарушение исправляется в коде:\n" + "\n".join(extra))


def test_the_snapshot_guards_catch_a_swapped_line_and_an_edited_snapshot(tmp_path):
    """Сторож сторожа: подмена строки при той же длине и правка снимка ловятся."""
    snap = data_lines(LEGACY_START)
    swapped = snap[1:] + ["awgbot.bot.handlers.admin -> awgbot.infra.zzz"]
    assert outside_snapshot(swapped, snap) == ["awgbot.bot.handlers.admin -> awgbot.infra.zzz"]
    assert outside_snapshot(snap[:-5], snap) == []
    copy = tmp_path / "copy.txt"
    text = LEGACY_START.read_text(encoding="utf-8")
    copy.write_text(text, encoding="utf-8")
    assert pin_problem(copy, *LEGACY_START_PIN) is None
    copy.write_text(text + "awgbot.bot.zz -> awgbot.infra.db\n", encoding="utf-8")
    assert "не меняется" in (pin_problem(copy, *LEGACY_START_PIN) or "")
    copy.write_text(text.replace("awgbot.bot", "awgbot.bat", 1), encoding="utf-8")
    assert pin_problem(copy, *LEGACY_START_PIN) is not None, "та же длина, другое содержимое"


def test_the_list_guards_catch_padding_and_newcomers():
    """Сторож сторожа: строка сверх потолка, строка нового модуля и запас под
    потолком — каждое ловится."""
    assert ceiling_problem(263, 262) is not None
    assert "уменьши потолок до 261" in (ceiling_problem(261, 262) or "")
    assert ceiling_problem(262, 262) is None
    start = start_modules()
    lines = ["awgbot.bot.screens.devices -> awgbot.domain.services",
             "awgbot.agent.devices.api -> awgbot.infra.db",
             "awgbot.common.newhelper -> awgbot.infra.db",
             "awgbot.bot.handlers.admin -> awgbot.domain.services"]
    assert newcomers(lines, start) == lines[:3], newcomers(lines, start)


def test_the_start_list_is_the_old_tree_with_the_stage_one_moves():
    """Перечень на начало — снятый, а не дописываемый: новых частей в нём нет,
    переехавшие модули стоят под новыми именами."""
    text = START.read_text(encoding="utf-8")
    mods = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    assert mods == sorted(set(mods)), "перечень на начало не отсортирован или с повтором"
    start = frozenset(mods)
    assert {"awgbot.common.config", "awgbot.common.settings", "awgbot.common.compat", "awgbot.common.clock",
            "awgbot.agent.models", "awgbot.agent.enums", "awgbot.agent.blocks",
            "awgbot.agent.access_cache", "awgbot.bot.handlers.admin"} <= start
    new = [m for m in start if m.split(".")[1:2] in (["proto"], ["render"], ["core"])
           or m in ("awgbot.agent", "awgbot.common", "awgbot.common.log", "awgbot.common.timeouts",
                    "awgbot.common.version")]
    assert not new, f"в перечне на начало новые модули: {sorted(new)} — перечень не дописывается"


# ── механика загрузки кода в новых частях ──────────────────────────────────

LOADER_EXCEPTIONS = ROOT / "tests" / "fixtures" / "arch_loader_exceptions.txt"
LOADER_EXCEPTIONS_PIN = ("d0fb79b4f11c252d0e7e6bfd8629af418e16e12a591690f67fe139a30e03b8b3", 0)


def _in_parts() -> list[Path]:
    """Каждый файл частей proto, core, agent, bot, render, common — новый и переехавший."""
    return [p for p in _sources() if part_of(module_name(p)) in RULES]


def _new_structured() -> list[Path]:
    start = start_modules()
    return [p for p in _in_parts() if module_name(p) not in start]


def parse_exceptions(lines: list[str]) -> dict[str, frozenset[str]]:
    """«файл: токен, токен — зачем» → {файл: токены}; строка не по форме — ValueError."""
    out: dict[str, frozenset[str]] = {}
    for ln in lines:
        path, sep, rest = ln.partition(": ")
        tokens, dash, why = rest.partition(" — ")
        if not sep or not dash or not why.strip() or not tokens.strip() or path in out:
            raise ValueError(f"строка исключения не по форме «файл: токены — зачем» или повтор: {ln}")
        out[path] = frozenset(t.strip() for t in tokens.split(","))
    return out


def loader_problems(found: dict[str, frozenset[str]], allowed: dict[str, frozenset[str]],
                    start: frozenset[str]) -> list[str]:
    """Расхождения дерева с перечнем исключений: обращение вне перечня, лишний
    или устаревший токен перечня, исключение у модуля не с начала переезда."""
    out = []
    for path, tokens in sorted(found.items()):
        extra = tokens - allowed.get(path, frozenset())
        if extra:
            out.append(f"{path}: {', '.join(sorted(extra))} — обращение к загрузке кода вне перечня исключений")
    for path, tokens in sorted(allowed.items()):
        stale = tokens - found.get(path, frozenset())
        if stale:
            out.append(f"{path}: {', '.join(sorted(stale))} — в файле этого больше нет, убери из перечня")
        mod = module_name(ROOT / path)
        if mod not in start:
            out.append(f"{path}: модуля не было на начало переезда — исключение ему не положено")
    return out


def _found_in_tree() -> tuple[dict[str, frozenset[str]], list[str]]:
    found: dict[str, frozenset[str]] = {}
    detail: list[str] = []
    for p in _in_parts():
        hits = dynamic_tricks(p)
        if hits:
            found[str(p.relative_to(ROOT))] = loader_tokens(hits)
            detail += [f"{p.relative_to(ROOT)}:{h}" for h in hits]
    return found, detail


def test_parts_touch_code_loading_only_where_the_exception_list_says():
    """Динамический импорт не прочесть разбором — им обходится любое правило
    направления, а приёмов обхода бесконечно много; поэтому в частях запрещено
    само упоминание механики загрузки кода, кроме перечня исключений, и перечень
    совпадает с деревом в обе стороны."""
    found, detail = _found_in_tree()
    allowed = parse_exceptions(data_lines(LOADER_EXCEPTIONS))
    problems = loader_problems(found, allowed, start_modules())
    assert not problems, ("обращение к механике загрузки кода в частях запрещено — импортируй модуль явно; "
                          "перечень исключений не дописывается:\n" + "\n".join(problems)
                          + "\nвсе попадания:\n" + "\n".join(detail))
    assert any(module_name(p).startswith("awgbot.proto.") for p in _new_structured()), (
        "проверке нечего сторожить: новых модулей не нашлось")


def test_new_modules_touch_no_code_loading_at_all():
    """Модуль, которого не было на начало переезда, начинает чистым: ни одного
    обращения к загрузке кода, исключений ему нет."""
    bad = [f"{p.relative_to(ROOT)}:{hit}" for p in _new_structured() for hit in dynamic_tricks(p)]
    assert not bad, "обращение к механике загрузки кода в новом модуле:\n" + "\n".join(bad)


def test_the_loader_exception_list_is_pinned_sorted_and_well_formed():
    """Перечень не растёт молча: строки по форме, по порядку, файл закреплён —
    дописать исключение можно только правкой закрепления, на виду в диффе."""
    lines = data_lines(LOADER_EXCEPTIONS)
    assert lines == sorted(lines), "перечень исключений загрузки кода не отсортирован"
    parse_exceptions(lines)
    problem = pin_problem(LOADER_EXCEPTIONS, *LOADER_EXCEPTIONS_PIN)
    assert problem is None, problem


def test_the_loader_list_guard_catches_newcomers_stale_tokens_and_new_files():
    """Сторож сторожа: обращение в файле вне перечня, новый токен в файле из
    перечня, токен перечня, которого в файле больше нет, исключение нового
    модуля и строка не по форме — каждое ловится; совпадение — чисто."""
    start = start_modules()
    old = "awgbot/bot/sections/root.py"
    allowed = {old: frozenset({"importlib", "import_module"})}
    assert loader_problems({old: frozenset({"importlib", "import_module"})}, allowed, start) == []
    assert loader_problems({"awgbot/proto/x.py": frozenset({"exec"})}, allowed, start)[0].startswith(
        "awgbot/proto/x.py: exec")
    assert "__import__" in loader_problems({old: frozenset({"importlib", "import_module", "__import__"})},
                                           allowed, start)[0]
    assert "больше нет" in loader_problems({old: frozenset({"importlib"})}, allowed, start)[0]
    fresh = {"awgbot/proto/codec.py": frozenset({"exec"})}
    assert any("не было на начало" in p for p in loader_problems(fresh, fresh, start))
    for bad in ("awgbot/bot/x.py importlib — зачем", "awgbot/bot/x.py: importlib", "awgbot/bot/x.py: — зачем"):
        with pytest.raises(ValueError):
            parse_exceptions([bad])


def test_the_tree_scan_reaches_the_former_loaders_and_would_see_them_again():
    """Сторож не зелёный по пустоте: перечень исключений пуст, но сканер обходит
    файлы бота, где жила загрузка по строке, и поймал бы её прежний вид в каждом."""
    scanned = {str(p.relative_to(ROOT)) for p in _in_parts()}
    former = {
        "awgbot/bot/lists/__init__.py":
            "import importlib\nfor mod in ('agent', 'snap'):\n    importlib.import_module(f'{__name__}.kinds.{mod}')\n",
        "awgbot/bot/sections/__init__.py":
            "import importlib\ndef f(br):\n    mod, _, fn = br.main_screen.partition(':')\n"
            "    return getattr(importlib.import_module(mod), fn)\n",
        "awgbot/bot/sections/root.py":
            "async def f(br, services):\n    import importlib\n    mod, _, fn = br.root_text.partition(':')\n"
            "    return await getattr(importlib.import_module(mod), fn)(services)\n",
    }
    assert set(former) <= scanned, sorted(set(former) - scanned)
    for path, src in former.items():
        assert loader_tokens(dynamic_tricks(ROOT / path, src)) == {"importlib", "import_module"}, path
    found, detail = _found_in_tree()
    assert not found, detail


def test_the_dynamic_scan_sees_every_trick():
    """Сторож сторожа: каждое обращение к загрузке кода ловится, в том числе
    импорт `importlib` и литеральный `import_module`; `ast.literal_eval` — нет."""
    probe = PKG / "agent" / "probe.py"
    src = textwrap.dedent("""
        import importlib, importlib.util, runpy, sys, ast
        mod = "awgbot.infra.db"
        importlib.import_module(mod)
        importlib.import_module("awgbot." + "infra")
        importlib.import_module(f"awgbot.{mod}")
        importlib.import_module(".store", package=mod)
        __import__(name=mod)
        eval("1 + 1")
        exec("import awgbot.infra.db")
        runpy.run_module("awgbot.infra.db")
        runpy.run_path("/tmp/x.py")
        importlib.util.spec_from_file_location("x", "/tmp/x.py")
        sys.modules["awgbot.fake"] = object()
        importlib.import_module("awgbot.proto.types")
        importlib.import_module(".store", "awgbot.agent.devices")
        ast.literal_eval("1")
    """)
    hits = dynamic_tricks(probe, src)
    assert sorted({int(h.split(":")[0]) for h in hits}) == [2] + list(range(4, 17)), hits


# десять приёмов третьего ревью: ни один не называл запрещённый вызов по имени
REVIEW_TRICKS = {
    "find_spec_exec_module": "import importlib.util as u\ns = u.find_spec(name)\nm = u.module_from_spec(s)\n"
                             "s.loader.exec_module(m)\n",
    "getattr_alias": "import importlib as il\ngetattr(il, 'import_module')(name)\n",
    "vars_importlib": "import importlib\nvars(importlib)['import_module'](name)\n",
    "importlib_dict": "import importlib\nimportlib.__dict__['import_module'](name)\n",
    "builtins_subscript": "__builtins__['__import__'](name)\n",
    "source_file_loader": "from importlib.machinery import SourceFileLoader\nSourceFileLoader('x', p).load_module()\n",
    "sys_modules_read": "import sys\nsys.modules['awgbot.agent.devices.store'].insert()\n",
    "zipimport": "import zipimport\nzipimport.zipimporter(p).load_module('x')\n",
    "operator_attrgetter": "import operator, importlib\noperator.attrgetter('import_module')(importlib)(name)\n",
    "compile_function_type": "import types\nf = types.FunctionType(compile(src, 'x', 'exec'), {})\nf()\n",
}


@pytest.mark.parametrize("src", list(REVIEW_TRICKS.values()), ids=list(REVIEW_TRICKS))
def test_the_dynamic_scan_sees_the_review_tricks(src):
    """Сторож сторожа: каждый приём ревью ловится и без своей строки импорта —
    по упоминанию (последняя строка приёма сама по себе — тоже попадание)."""
    probe = PKG / "agent" / "zzusr" / "probe.py"
    assert dynamic_tricks(probe, src), f"не пойман приём:\n{src}"
    tail = src.strip().splitlines()[-1]
    if not tail.startswith("f()"):
        assert dynamic_tricks(probe, tail + "\n"), f"не поймана строка без импорта: {tail}"


@pytest.mark.parametrize("line", [
    "from importlib import import_module as load",
    "from builtins import __import__",
    "from builtins import exec as run",
    "load = importlib.import_module",
    "self.load = __import__",
    "run = eval",
    "getattr(importlib, 'import_' + 'module')('awgbot.infra.db')",
    "getattr(builtins, 'ex' + 'ec')('1')",
    "pkgutil.resolve_name('awgbot.infra.db:Database')",
    "from pkgutil import resolve_name",
    "pydoc.locate('awgbot.infra.db')",
    "from pydoc import locate",
    "builtins.exec('1')",
    "builtins.eval('1')",
    "builtins.__import__('awgbot.infra.db')",
    "run = builtins.exec",
    "sys.modules.update({'x': object()})",
    "sys.modules.setdefault('x', object())",
    "sys.modules.__setitem__('x', object())",
    # раньше пропускались как безвредные — теперь сама механика под запретом
    "from importlib import import_module",
    "import importlib as il\nil.import_module('awgbot.proto.types')",
    "x = sys.modules.get('awgbot.proto')",
    "from pkgutil import iter_modules",
    "from importlib import resources",
    "import importlib.resources",
    "from importlib.metadata import version",
    "import imp",
    "import runpy",
    "import marshal\nmarshal.loads(b)",
    "import code",
    "from sys import modules",
    "from sys import *",
    "import sys as s\ns.modules['x']",
    "getattr(sys, 'modules')",
    "getattr(sys, name)",
    "vars(sys)['modules']",
    "sys.__dict__['modules']",
    "operator.attrgetter('modules')(sys)",
    "globals()['__builtins__']['__import__']('x')",
    "globals().get('__builtins__')",
    "fn.__globals__['__builtins__']",
    "spec = __spec__",
    "__loader__.get_data('x')",
    "obj.exec_module(m)",
    "types.CodeType(*args)",
    "f.__code__",
    "compile('1', 'x', 'eval')",
    "setattr(mod, 'exec_module', fn)",
])
def test_the_dynamic_scan_sees_each_disguised_trick(line):
    """Сторож сторожа: импорт и исполнение под чужим именем, через getattr,
    builtins, pkgutil, pydoc, строкой, через `vars`/`__dict__`/`globals()` и
    любое обращение к `sys.modules` — каждое ловится."""
    hits = dynamic_tricks(PKG / "agent" / "probe.py", line + "\n")
    assert hits, f"не пойман приём: {line}"


@pytest.mark.parametrize("line", [
    "getattr(obj, 'name')",
    "value = ast.literal_eval('1')",
    "pattern = re.compile(r'x')",
    "import sys\nsys.exit(1)",
    "argv = sys.argv",
    "cfg['modules']",
    "getattr(cfg, 'modules')",
    "proc = await asyncio.create_subprocess_exec('nft', '-f', '-')",
    "code = 'invalid'",
    "raise ApiError(code, data)",
    "x = {'exec': 1}.keys()",
    '"""Здесь нет ни exec, ни importlib — это докстринг."""',
])
def test_the_dynamic_scan_spares_plain_code(line):
    """Похожее, но не загрузка кода: `re.compile`, `sys.argv`, ключ `modules`
    не у `sys`, переменная `code`, слово в докстринге — не попадание."""
    assert dynamic_tricks(PKG / "agent" / "probe.py", line + "\n") == [], line


def test_loader_tokens_name_what_was_touched():
    hits = dynamic_tricks(PKG / "agent" / "probe.py", "import importlib\nimportlib.import_module('x')\n")
    assert loader_tokens(hits) == {"importlib", "import_module"}, hits


def test_the_scan_sees_lazy_relative_type_checking_and_string_imports():
    """Сторож сторожа: ленивый, относительный, под TYPE_CHECKING и строковый
    импорт находятся; упоминание в строке-докстринге и пакет с похожим именем —
    нет."""
    probe = PKG / "proto" / "probe.py"
    src = ('"""Раньше бралось из awgbot.domain.services."""\n'
           "from typing import TYPE_CHECKING\n"
           "if TYPE_CHECKING:\n    from awgbot.infra.db import Database\n"
           "def f():\n    from awgbot.domain import notices\n    return notices\n"
           "def g():\n    from ..runtime import pollctl\n    return pollctl\n"
           "def h():\n    import importlib\n    return importlib.import_module('awgbot.util.timeutil')\n"
           "def k():\n    return __import__('aiogram')\n"
           "def m():\n    from . import codec\n    from awgbot.botany import leaf\n    return codec, leaf\n")
    found = [i.target for i in imports(probe, src)]
    assert "awgbot.infra.db" in found, found
    assert "awgbot.domain.notices" in found, found
    assert "awgbot.runtime.pollctl" in found, "относительный «..runtime» разрешается от пакета файла"
    assert "awgbot.util.timeutil" in found and "aiogram" in found, found
    assert "awgbot.proto.codec" in found, found
    mod = module_name(probe)
    hits = sorted(t for t in found if breaks(mod, t))
    assert hits == ["aiogram", "awgbot.botany.leaf", "awgbot.domain.notices", "awgbot.infra.db",
                    "awgbot.runtime.pollctl", "awgbot.util.timeutil"], hits
    assert not any("services" in t for t in found), "докстринг — не импорт"


def test_string_imports_resolve_against_the_named_package():
    """`import_module('.store', 'пакет')` и `package=` разрешаются от названного
    пакета, а не от пакета файла; имя по ключу `name=` — тоже импорт."""
    probe = PKG / "bot" / "screens" / "probe.py"
    src = textwrap.dedent("""
        import importlib
        importlib.import_module('.store', 'awgbot.agent.devices')
        importlib.import_module('..kernel.db', package='awgbot.agent.devices')
        importlib.import_module(name='awgbot.infra.db')
        __import__(name='awgbot.domain.services')
        importlib.import_module('.texts')
    """)
    found = [i.target for i in imports(probe, src)][1:]          # первый — сам importlib
    assert found == ["awgbot.agent.devices.store", "awgbot.agent.kernel.db", "awgbot.infra.db",
                     "awgbot.domain.services", "awgbot.bot.screens.texts"], found
    assert all(breaks(module_name(probe), t) for t in found[:4]), "бот не тянет ни store, ни ядро агента"


@pytest.mark.parametrize("source, target, bad", [
    ("awgbot.proto.frame", "awgbot.common.log", False),
    ("awgbot.proto.frame", "awgbot.render", True),
    ("awgbot.proto.frame", "awgbot.__version__", True),
    ("awgbot.common.version", "awgbot.__version__", False),
    ("awgbot.bot.screens.devices", "awgbot.agent.devices.api", False),
    ("awgbot.bot.screens.devices", "awgbot.agent.devices.model", False),
    ("awgbot.bot.screens.devices", "awgbot.agent.slots.cfg.model", False),
    ("awgbot.bot.screens.devices", "awgbot.agent.devices.store", True),
    ("awgbot.bot.screens.devices", "awgbot.agent.devices", True),
    ("awgbot.bot.screens.devices", "awgbot.agent.models", True),
    ("awgbot.bot.screens.devices", "awgbot.agent.api", True),
    ("awgbot.bot.screens.devices", "awgbot.agent.kernel.api", True),
    ("awgbot.bot.screens.devices", "awgbot.agent.kernel.db.model", True),
    ("awgbot.bot.screens.devices", "awgbot.agent._shared.model", True),
    ("awgbot.bot.screens.devices", "awgbot.agent.devices._inner.api", True),
    ("awgbot.bot.screens.devices", "awgbot.agent.devices._model", True),
    ("awgbot.render.fmt", "awgbot.agent.devices.model", True),
    ("awgbot.proto.frame", "yaml", True),
    ("awgbot.common.settings", "ruamel.yaml", False),
    ("awgbot.common.settings", "awgbot.proto.types", True),
    ("awgbot.common.config", "requests", True),
    ("awgbot.render", "awgbot.proto.types", False),
    ("awgbot.render.fmt", "awgbot.agent", True),
    ("awgbot.core.fw", "awgbot.agent.models", True),
    ("awgbot.core.fw", "awgbot.agent.devices.api", True),
    ("awgbot.core.fw", "yaml", True),
    ("awgbot.core.fw", "subprocess", False),
    ("awgbot.agent.users", "awgbot.render.fmt", False),
    ("awgbot.agent.users", "awgbot.core", True),
    ("awgbot.agent.users", "awgbot.bot", True),
    ("awgbot.agent.users", "aiogram.types", True),
    ("awgbot.bot.handlers", "aiogram.types", False),
    ("awgbot.bot.handlers", "awgbot.agent", True),
    ("awgbot.bot.handlers", "awgbot.domain.services", True),
    ("awgbot.domain.services", "awgbot.infra.db", False),
    ("awgbot.runtime.main", "aiogram", True),
    # переходные config и settings читают окружение установки при импорте
    ("awgbot.proto.hello", "awgbot.common.config", True),
    ("awgbot.proto.hello", "awgbot.common.settings", True),
    ("awgbot.core.fw", "awgbot.common.config", True),
    ("awgbot.render.fmt", "awgbot.common.settings", True),
    ("awgbot.proto.hello", "awgbot.common.version", False),
    ("awgbot.core.fw", "awgbot.common.clock", False),
    ("awgbot.render.fmt", "awgbot.common.compat", False),
    ("awgbot.agent.users.jobs", "awgbot.common.config", False),
    # Имена модулей в самопроверках — заведомо несуществующие (zz…): разбор ветвится
    # по существованию модуля на диске, и настоящие agent/devices/ его не сдвинут.
    # чужое хранилище и закрытое
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.store", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.store.rows", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev._apply", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzslot.link._wire", True),
    ("awgbot.agent.zzdev.jobs", "awgbot.agent.zzdev.store", False),
    ("awgbot.agent.zzdev.jobs", "awgbot.agent.zzdev._apply", False),
    ("awgbot.agent.zzdev.api", "awgbot.agent.zzusr.api", False),
    ("awgbot.agent.zzdev.api", "awgbot.agent.zzusr.model", False),
    ("awgbot.agent.models", "awgbot.agent.zzdev.store", False),
    ("awgbot.core.zzfw.api", "awgbot.core.zziface._apply", True),
    ("awgbot.core.zzfw.api", "awgbot.core.zzfw._rules", False),
    ("awgbot.bot.screens.devices", "awgbot.bot.store.nav", False),        # bot/store — хранилище всей части
    ("awgbot.bot.screens.devices", "awgbot.bot.screens._parts", False),
    ("awgbot.bot.screens.devices", "awgbot.bot.tg.__init__", False),
    # чужой модуль — только договор: api и model, в том числе вложенного модуля
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev", True),
    ("awgbot.agent.zzusr", "awgbot.agent.zzdev", True),
    ("awgbot.agent", "awgbot.agent.zzdev", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent._shared", True),
    ("awgbot.core.zzfw.api", "awgbot.core.zziface", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.api", False),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.model", False),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.jobs", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.events", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.rules", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.api._x", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzchan.zztg.api", False),    # вложенный модуль
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzres.zzquo.model", False),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzres.zzquo", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.store.model", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.jobs.api", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev.events.api", True),
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.zzdev._in.api", True),
    ("awgbot.agent.zzres.zzpair", "awgbot.agent.zzres.zzquo.store", False),  # свой модуль — верхний пакет
    ("awgbot.core.zzfw.api", "awgbot.core.zziface.apply", True),
    ("awgbot.core.zzfw.api", "awgbot.core.zziface.api", False),
    ("awgbot.core.zzfw.api", "awgbot.core.zziface.model", False),
    ("awgbot.bot.screens.devices", "awgbot.bot.handlers.common", False),  # в боте — только store и _
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.kernel", False),            # ядро агента — не модуль
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.kernel.db", False),
    ("awgbot.core.zzfw.api", "awgbot.core.os", False),                    # общие слои core — не модули
    ("awgbot.core.zzfw.api", "awgbot.core.os.run", False),
    ("awgbot.core.zzfw.api", "awgbot.core.templates.nft", False),
    ("awgbot.core.zzfw.api", "awgbot.core.keys", False),
    ("awgbot.core.zzfw.api", "awgbot.core.os._spawn", True),              # закрытое — и у общего слоя
    ("awgbot.agent.zzusr.jobs", "awgbot.agent.models", False),            # плоский переходный файл
    ("awgbot.core.zzfw.api", "awgbot.core.compat", False),                # плоский файл части
    ("awgbot.agent.zzdev.jobs", "awgbot.agent.zzdev", False),             # свой модуль
    ("awgbot.bot.screens.devices", "awgbot.bot.store", False),            # bot/store — всей части
    ("awgbot.bot.screens.devices", "awgbot.bot.keyboards", False),        # пакеты бота — не модули
    # бот из агента — тот же договор
    ("awgbot.bot.screens.devices", "awgbot.agent.zzchan.zztg.api", False),
    ("awgbot.bot.screens.devices", "awgbot.agent.zzdev.store.model", True),
    ("awgbot.bot.screens.devices", "awgbot.agent.zzdev.jobs.api", True),
    ("awgbot.bot.screens.devices", "awgbot.agent.zzdev.events.api", True),
    ("awgbot.bot.screens.devices", "awgbot.agent.models.api", True),
    # агент из core — тот же договор: он клиент core, исполнение core ему не нужно
    ("awgbot.agent.zzdev.ops", "awgbot.core.zziface.api", False),
    ("awgbot.agent.kernel.zzclient", "awgbot.core.zziface.model", False),
    ("awgbot.agent.zzdev.ops", "awgbot.core.zzfw.host.api", False),       # вложенный модуль
    ("awgbot.agent.zzdev.ops", "awgbot.core.zziface.ops", True),
    ("awgbot.agent.zzdev.ops", "awgbot.core.zziface", True),              # пакет модуля целиком
    ("awgbot.agent.zzdev.ops", "awgbot.core.zziface.store.model", True),
    ("awgbot.agent.zzdev.ops", "awgbot.core.zziface.api._x", True),
    ("awgbot.agent.zzdev.ops", "awgbot.core.os", True),                   # общий слой core — не модуль с договором
    ("awgbot.agent.zzdev.ops", "awgbot.core.os.api", True),
    ("awgbot.agent.zzdev.ops", "awgbot.core.server", True),               # плоский файл части
    ("awgbot.agent.zzdev.ops", "awgbot.core.compat", True),
    ("awgbot.agent.zzdev.ops", "awgbot.core._x.api", True),
    ("awgbot.bot.screens.devices", "awgbot.core.zziface.api", True),      # боту core не виден и договором
    ("awgbot.core.zzfw.ops", "awgbot.agent.zzdev.api", True),             # обратно — нельзя: core агента не знает
    ("awgbot.render.zzx", "awgbot.core.zziface.api", True),
    # сборка части (ASSEMBLY): плоский файл прямо в пакете части берёт исполнение своих модулей
    ("awgbot.core.server", "awgbot.core.zziface.ops", False),
    ("awgbot.core.main", "awgbot.core.zziface.ops", False),
    ("awgbot.agent.main", "awgbot.agent.zzdev.ops", False),
    ("awgbot.core.server", "awgbot.core.zzfw.host.apply", False),
    ("awgbot.core.server", "awgbot.core.zziface._impl", True),            # закрытое — и сборке нельзя
    ("awgbot.core.main", "awgbot.core.zziface._impl", True),
    ("awgbot.agent.main", "awgbot.agent.zzdev._apply", True),
    ("awgbot.core.server", "awgbot.core.zzfw.host._apply", True),
    ("awgbot.core.server", "awgbot.core._x", True),
    ("awgbot.core.server", "awgbot.agent.zzdev.ops", True),               # чужая часть — прежний отказ направления
    ("awgbot.core.zzfw.server", "awgbot.core.zziface.ops", True),         # то же имя глубже — не сборка
    ("awgbot.core.zzfw.main", "awgbot.core.zziface.ops", True),
    ("awgbot.core.tick", "awgbot.core.zziface.ops", True),                # другое имя — не сборка
])
def test_the_rules_follow_the_table(source, target, bad):
    """Таблица правил — по шапке файла: часть, цель, сторонний пакет, договор агента."""
    assert (breaks(source, target) is not None) is bad, (source, target, breaks(source, target))


def test_an_agent_contract_itself_does_not_take_core_contracts():
    """Агенту договоры core можно, а его собственным договорам (`api.py`, `model.py`) — нет: их
    импортирует бот, и core доехал бы до него следом."""
    path = PKG / "agent" / "zzdev" / "api.py"
    src = "from awgbot.core.zziface import api as iface_api\nfrom awgbot.core.zziface.model import Peer\n"
    hits = [h.split(": ")[1] for h in contract_imports(path, src)]
    assert len(hits) == 2 and hits[0] == "awgbot.core.zziface.api" and hits[1].startswith("awgbot.core.zziface.model"), hits
    assert breaks("awgbot.agent.zzdev.api", "awgbot.core.zziface.api") is None, "направление частей это позволяет"


def test_assembly_does_not_lift_the_direction_between_parts():
    """Сборка core не тянет исполнение агента: отказ — по направлению частей,
    исключение сборки его не снимает."""
    why = breaks("awgbot.core.server", "awgbot.agent.zzdev.ops")
    assert why is not None and why.startswith("core → agent"), why


@pytest.mark.parametrize("target", [
    "awgbot.bot.zzscr.store", "awgbot.bot.zzscr.store.rows", "awgbot.bot.zzscr._x",
    "awgbot.bot.zzscr.ops", "awgbot.bot.store", "awgbot.bot.keyboards",
])
def test_assembly_names_change_nothing_in_the_bot(target):
    """В боте пакеты — не модули с договором, и исключения сборки нет: файл
    `bot/main.py` подчиняется тем же правилам, что любой плоский файл бота —
    чужое `store` и закрытое ему так же нельзя."""
    assembly, plain = breaks("awgbot.bot.main", target), breaks("awgbot.bot.zzflat", target)
    assert (assembly is None) == (plain is None), \
        f"{target}: bot.main — {assembly!r}, другой плоский файл бота — {plain!r}"


FOREIGN_SOURCE = PKG / "agent" / "zzusr" / "probe.py"
BOT_SOURCE = PKG / "bot" / "zzscr" / "probe.py"


@pytest.mark.parametrize("src, flagged", [
    # чужой модуль импортом пакета (целиком), хранилище — атрибутом
    ("from awgbot.agent import zzdev\nzzdev.store.insert()\n", ["awgbot.agent.zzdev", "awgbot.agent.zzdev.store.insert"]),
    ("from awgbot.agent import zzdev as d\nd.store.rows.insert()\n",
     ["awgbot.agent.zzdev", "awgbot.agent.zzdev.store.rows.insert"]),
    # законный договор импортом, хранилище — полным путём атрибута
    ("import awgbot.agent.zzdev.api\nawgbot.agent.zzdev.store.insert()\n", ["awgbot.agent.zzdev.store.insert"]),
    ("import awgbot.agent.zzdev.api as dev\ndev._apply()\n", ["awgbot.agent.zzdev.api._apply"]),
    ("from awgbot.agent.zzdev import api\napi._cache.clear()\n", ["awgbot.agent.zzdev.api._cache.clear"]),
    ("from .. import zzdev\nzzdev.store.insert()\n", ["awgbot.agent.zzdev", "awgbot.agent.zzdev.store.insert"]),
    ("def f():\n    from awgbot.agent import zzslot\n    return zzslot.link._wire\n",
     ["awgbot.agent.zzslot", "awgbot.agent.zzslot.link._wire"]),
    # чужой модуль целиком
    ("import awgbot.agent.zzdev\n", ["awgbot.agent.zzdev"]),
    # чисто: договор чужого модуля (и вложенного), своё хранилище, ядро, чужие имена без импорта
    ("from awgbot.agent.zzdev import api\napi.list_devices()\n", []),
    ("import awgbot.agent.zzdev.api\nawgbot.agent.zzdev.api.list_devices()\n", []),
    ("from awgbot.agent.zzchan.zztg import api\napi.Api.send\n", []),
    ("from awgbot.agent.zzusr import store\nstore.insert()\n", []),
    ("from . import store\nstore.insert()\n", []),
    ("from awgbot.agent.kernel import db\ndb.connect()\n", []),
    # чужой модуль — только api и model: jobs, events и прочее — нет
    ("from awgbot.agent.zzdev import jobs\njobs.run()\n", ["awgbot.agent.zzdev.jobs", "awgbot.agent.zzdev.jobs.run"]),
    ("from awgbot.agent import zzdev\nzzdev.jobs.run()\n", ["awgbot.agent.zzdev", "awgbot.agent.zzdev.jobs.run"]),
    ("import awgbot.agent.zzdev.events\n", ["awgbot.agent.zzdev.events"]),
    ("import awgbot.agent.zzdev.api\nawgbot.agent.zzdev.events.emit()\n", ["awgbot.agent.zzdev.events.emit"]),
    ("from awgbot.core.zziface import apply\n", ["awgbot.core.zziface.apply"]),
    ("zzdev.store.insert()\n", []),
    ("self.store.insert()\n", []),
])
def test_attribute_chains_resolve_to_the_foreign_store(src, flagged):
    """Импорт законный, а хранилище, такты или события чужого модуля достаются
    атрибутом: цепочка от импортированного имени разворачивается в полный путь
    и судится как импорт (от чужого модуля — только api и model); без связи с
    импортом (`self.store`, имя ниоткуда) — не путь."""
    mod = module_name(FOREIGN_SOURCE)
    got = [i.target for i in imports(FOREIGN_SOURCE, src) if breaks(mod, i.target)]
    assert got == flagged, (src, got)


@pytest.fixture
def real_contract(tmp_path):
    """Подставное дерево с настоящими файлами договора: имя, взятое из `api.py`,
    разбор отличает от подмодуля только по диску."""
    for rel in ("__init__.py", "agent/__init__.py", "agent/zzdev/__init__.py", "agent/zzdev/api.py",
                "agent/zzdev/store.py", "agent/zzusr/__init__.py", "bot/__init__.py", "bot/zzscr/__init__.py"):
        f = tmp_path / "awgbot" / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("", encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("where, src, flagged", [
    ("agent", "from awgbot.agent.zzdev.api import store\nhelper(store)\n", ["awgbot.agent.zzdev.api.store"]),
    ("agent", "from awgbot.agent.zzdev.api import _impl\n", ["awgbot.agent.zzdev.api._impl"]),
    ("agent", "from awgbot.agent.zzdev.api import Api\n", []),
    ("agent", "from awgbot.agent.zzdev import store\n", ["awgbot.agent.zzdev.store"]),
    ("bot", "from awgbot.agent.zzdev.api import store\nstore.q()\n",
     ["awgbot.agent.zzdev.api.store", "awgbot.agent.zzdev.api.store.q"]),
    ("bot", "from awgbot.agent.zzdev import api\napi.store.q()\n", ["awgbot.agent.zzdev.api.store.q"]),
    ("bot", "from awgbot.agent.zzdev.api import Api\nApi.list\n", []),
])
def test_names_taken_from_a_contract_are_judged_like_paths(real_contract, where, src, flagged):
    """Договор импортирован законно, а из него берут то, что он лишь
    переэкспортирует, — хранилище или закрытое; в боте — то же через цепочку."""
    root = real_contract
    path = root / "awgbot" / where / ("zzusr" if where == "agent" else "zzscr") / "probe.py"
    mod = module_name(path, root)
    got = [i.target for i in imports(path, src, root=root) if breaks(mod, i.target)]
    assert got == flagged, (src, got)


def test_chain_targets_are_not_counted_for_modules_from_the_start():
    """Модули с начала переезда цепочками не судятся — их наследие закреплено
    списком импортов; тот же текст в новом модуле — нарушение."""
    src = "from awgbot.bot import texts\ntexts._e('x')\n"
    old = PKG / "bot" / "sections" / "updates.py"
    new = PKG / "bot" / "sections" / "probe_new.py"
    assert "awgbot.bot.sections.updates" in start_modules()
    assert [i.target for i in imports(old, src)] == ["awgbot.bot.texts"]
    assert "awgbot.bot.texts._e" in [i.target for i in imports(new, src)]


# ── договор модуля агента ──────────────────────────────────────────────────

def _agent_contracts() -> list[Path]:
    return [p for name in ("api.py", "model.py") for p in sorted((PKG / "agent").rglob(name))
            if "__pycache__" not in p.parts]


def test_agent_contracts_import_only_stdlib_proto_common_and_other_contracts():
    """Договор при импорте не тянет ни ядро агента, ни store, ни прежние пакеты —
    остальное только под `if TYPE_CHECKING:` или внутри функций."""
    bad = [f"{p.relative_to(ROOT)}:{hit}" for p in _agent_contracts() for hit in contract_imports(p)]
    assert not bad, ("договор модуля агента тянет лишнее при импорте — перенеси импорт в функцию "
                     "или под TYPE_CHECKING:\n" + "\n".join(bad))


_FAKE = {
    "agent/__init__.py": "",
    "agent/kernel/__init__.py": "",
    "agent/kernel/db.py": "import sqlite3\n",
    "agent/users/__init__.py": "",
    "agent/users/model.py": "from dataclasses import dataclass\n\n\n@dataclass(frozen=True)\nclass User:\n    id: int\n",
    "agent/users/store.py": "from awgfake.agent.kernel import db\n",
    "agent/devices/__init__.py": "",
    "agent/devices/api.py": textwrap.dedent("""\
        from __future__ import annotations
        from typing import TYPE_CHECKING
        import json
        from awgfake.agent.users.model import User
        from . import model
        if TYPE_CHECKING:
            from awgfake.agent.kernel.db import sqlite3
        try:
            import zlib
        except ImportError:
            zlib = None


        class Api:
            def get(self) -> User:
                from awgfake.agent.users import store
                return store
        """),
    "agent/devices/model.py": "X = 1\n",
    "agent/devices/bad.py": textwrap.dedent("""\
        import yaml
        from awgfake.agent.users import store
        from ..kernel import db
        if True:
            from awgfake.agent.kernel.db import sqlite3
        class Api:
            import aiogram
        X = __import__('awgfake.agent.users.store')
        from awgfake.common import config
        from awgfake.common.settings import get_bool
        from awgfake.common import log
        def f():
            import sqlite3
        """),
    "common/__init__.py": "",
    "common/config.py": "import os\nADMIN_ID = int(os.environ['ADMIN_ID'])\n",
    "common/settings.py": "",
    "common/log.py": "",
}


@pytest.fixture
def fake_tree(tmp_path):
    for rel, text in _FAKE.items():
        path = tmp_path / "awgfake" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (tmp_path / "awgfake" / "__init__.py").write_text("", encoding="utf-8")
    return tmp_path


def test_the_contract_scan_allows_the_contract_and_catches_the_rest(fake_tree):
    """Сторож сторожа: договор со стандартной библиотекой, чужой моделью,
    своей моделью, TYPE_CHECKING и ленивым импортом в функции — чист; импорт
    стороннего пакета, store, ядра (в том числе в `if`, в теле класса и
    строкой) — ловится, импорт внутри функции — нет."""
    root = fake_tree
    good = root / "awgfake" / "agent" / "devices" / "api.py"
    assert contract_imports(good, root=root, prefix="awgfake") == []
    bad = root / "awgfake" / "agent" / "devices" / "bad.py"
    hits = [h.split(": ")[1] for h in contract_imports(bad, root=root, prefix="awgfake")]
    assert hits == ["yaml", "awgfake.agent.users.store", "awgfake.agent.kernel.db",
                    "awgfake.agent.kernel.db", "aiogram", "awgfake.agent.users.store",
                    "awgfake.common.config", "awgfake.common.settings"], hits


HEAVY = ("sqlite3", "_sqlite3", "aiogram")


def heavy_after_import(module: str, path: Path, prefix: str = "awgbot") -> list[str]:
    """Что тяжёлого оказалось в `sys.modules` чистого процесса после импорта модуля."""
    code = textwrap.dedent(f"""
        import importlib, json, sys
        importlib.import_module({module!r})
        heavy = {HEAVY!r}
        own = ({prefix + '.agent.kernel'!r}, {prefix + '.infra'!r}, {prefix + '.domain'!r},
               {prefix + '.common.config'!r}, {prefix + '.common.settings'!r})
        print(json.dumps(sorted(m for m in sys.modules
              if m in heavy or m.split('.')[0] in heavy or any(m == o or m.startswith(o + '.') for o in own))))
    """)
    r = subprocess.run([sys.executable, "-c", code], cwd=path, capture_output=True, text=True, timeout=60,
                       env={"PYTHONPATH": str(path), "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"})
    assert r.returncode == 0, f"{module}: импорт упал\n{r.stderr[-2000:]}"
    return json.loads(r.stdout)


@pytest.mark.parametrize("path", _agent_contracts() or [None], ids=lambda p: str(p) if p else "нет-договоров")
def test_importing_an_agent_contract_pulls_in_nothing_heavy(path):
    """Бот импортирует договор агента ради типов: база, aiogram, ядро агента и
    прежние пакеты в его процесс через договор не попадают."""
    if path is None:
        pytest.skip("договоров агента ещё нет — работает самопроверка ниже")
    heavy = heavy_after_import(module_name(path), ROOT)
    assert heavy == [], f"{path.relative_to(ROOT)} при импорте тянет {heavy}"


def test_the_agent_package_itself_imports_light():
    """Пакет agent — родитель каждого договора: его `__init__` тоже ничего не тянет."""
    assert heavy_after_import("awgbot.agent", ROOT) == []


def test_the_heavy_import_check_sees_a_contract_that_drags_the_kernel(fake_tree):
    """Сторож сторожа на подставном пакете: чистый договор — пусто; договор,
    импортирующий store (а тот — ядро с sqlite3), — ловится."""
    assert heavy_after_import("awgfake.agent.devices.api", fake_tree, "awgfake") == []
    (fake_tree / "awgfake" / "agent" / "devices" / "model.py").write_text(
        "from awgfake.agent.users import store\n", encoding="utf-8")
    heavy = heavy_after_import("awgfake.agent.devices.model", fake_tree, "awgfake")
    assert "sqlite3" in heavy and "awgfake.agent.kernel.db" in heavy, heavy
    (fake_tree / "awgfake" / "agent" / "users" / "model.py").write_text(
        "from awgfake.common import settings\n", encoding="utf-8")
    assert heavy_after_import("awgfake.agent.users.model", fake_tree, "awgfake") == ["awgfake.common.settings"]


# ── договор импортируется без побочных действий ─────────────────────────────
#
# Имена в sys.modules видят только то, что договор потянул за собой; открытие
# файла, запуск процесса, сокет или база на уровне модуля проходят мимо. Поэтому
# договор импортируется в чистом процессе под `sys.addaudithook`: крюк записывает
# запретное событие и тут же его отменяет (исключением), так что проверка сама
# ничего не открывает, не запускает и не создаёт.

# события, недопустимые при импорте договора; open — отдельно (см. крюк)
SIDE_EVENTS = (
    "socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg", "socket.getaddrinfo",
    "socket.gethostbyname",
    "subprocess.Popen", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty", "os.system",
    "os.kill",
    "os.mkdir", "os.rename", "os.remove", "os.rmdir", "os.symlink", "os.link", "os.truncate",
    "os.chmod", "os.chown", "os.utime", "os.putenv", "os.unsetenv",
    "shutil.rmtree", "shutil.copyfile", "shutil.copytree", "shutil.move",
    "sqlite3.connect",
)

_SIDE_PROBE = textwrap.dedent("""
    import importlib, json, os, sys, sysconfig
    module, pkgdir = sys.argv[1], os.path.realpath(sys.argv[2])
    std = {os.path.realpath(sysconfig.get_paths()[k]) for k in ("stdlib", "platstdlib")}
    events = set(json.loads(sys.argv[3]))
    seen = []
    WRITE = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC

    def under(p, base):
        return p == base or p.startswith(base + os.sep)

    def hook(event, args):
        if event == "open":
            path, mode, flags = args
            if isinstance(path, int):
                return
            p = os.path.realpath(os.fsdecode(path))
            write = any(c in (mode or "") for c in "wax+") or bool((flags or 0) & WRITE)
            if write or not (under(p, pkgdir) or any(under(p, s) for s in std)):
                seen.append(f"open {p} ({'запись' if write else 'чтение'})")
                raise PermissionError("побочное действие при импорте договора")
        elif event in events:
            seen.append(event)
            raise PermissionError("побочное действие при импорте договора")

    sys.addaudithook(hook)
    try:
        importlib.import_module(module)
    except BaseException as e:                       # отменённое действие роняет импорт — это и есть находка
        if not seen:
            seen.append(f"импорт упал: {type(e).__name__}: {e}")
    print(json.dumps(seen))
""")


def contract_side_effects(module: str, path: Path, prefix: str = "awgbot") -> list[str]:
    """Что договор делает при импорте: открытие файла вне дерева пакета и
    стандартной библиотеки (и любое на запись), сеть, процессы, правка файловой
    системы и окружения, база. Пусто — ничего."""
    r = subprocess.run([sys.executable, "-c", _SIDE_PROBE, module, str(path / prefix), json.dumps(SIDE_EVENTS)],
                       cwd=path, capture_output=True, text=True, timeout=60,
                       env={"PYTHONPATH": str(path), "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"})
    assert r.returncode == 0, f"{module}: проба упала\n{r.stderr[-2000:]}"
    return json.loads(r.stdout.strip().splitlines()[-1])


def _all_contracts() -> list[Path]:
    return [p for part in ("agent", "core") for name in ("api.py", "model.py")
            for p in sorted((PKG / part).rglob(name)) if "__pycache__" not in p.parts]


@pytest.mark.parametrize("path", _all_contracts() or [None], ids=lambda p: str(p) if p else "нет-договоров")
def test_importing_a_contract_has_no_side_effects(path):
    """Договор импортирует чужой процесс ради типов и сигнатур: файл, сокет,
    процесс или база при импорте сработают у бота — с его правами и в его
    каталоге, а не там, где их ждали."""
    if path is None:
        pytest.skip("договоров ещё нет — работает самопроверка ниже")
    effects = contract_side_effects(module_name(path), ROOT)
    assert effects == [], f"{path.relative_to(ROOT)} при импорте делает: {effects}"


_SIDE_GOOD = textwrap.dedent("""\
    from __future__ import annotations
    import json, enum
    from dataclasses import dataclass
    from pathlib import Path
    from . import model
    SCHEMA = Path(__file__).with_name("shape.json").read_text(encoding="utf-8")
    """)


@pytest.fixture
def side_tree(tmp_path):
    pkg = tmp_path / "awgzz" / "agent" / "zzdev"
    pkg.mkdir(parents=True)
    for d in (tmp_path / "awgzz", tmp_path / "awgzz" / "agent", pkg):
        (d / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "model.py").write_text("from dataclasses import dataclass\n\n\n@dataclass(frozen=True)\n"
                                  "class Dev:\n    id: int\n", encoding="utf-8")
    (pkg / "shape.json").write_text("{}", encoding="utf-8")
    (pkg / "api.py").write_text(_SIDE_GOOD, encoding="utf-8")
    return tmp_path


def test_a_clean_contract_has_no_side_effects(side_tree):
    """Сторож сторожа, зелёная сторона: стандартная библиотека, своя модель и
    чтение файла из дерева пакета — не побочные действия."""
    assert contract_side_effects("awgzz.agent.zzdev.api", side_tree, "awgzz") == []


@pytest.mark.parametrize("line, event", [
    ("open('/etc/hosts').read()", "open /"),
    ("open(Path(__file__).with_name('log.txt'), 'w')", "(запись)"),
    ("import os; os.open(str(Path(__file__).with_name('x')), os.O_WRONLY | os.O_CREAT)", "(запись)"),
    ("import os; os.makedirs(str(Path(__file__).with_name('cache')))", "os.mkdir"),
    ("import os; os.rename(str(Path(__file__).with_name('shape.json')), 'x')", "os.rename"),
    ("import os; os.remove(str(Path(__file__).with_name('shape.json')))", "os.remove"),
    ("import subprocess; subprocess.run(['true'])", "subprocess.Popen"),
    ("import os; os.system('true')", "os.system"),
    ("import os; os.execv('/bin/true', ['true'])", "os.exec"),
    ("import os; os.fork()", "os.fork"),
    ("import socket; socket.socket().connect(('192.0.2.1', 9))", "socket.connect"),
    ("import socket; socket.socket().bind(('127.0.0.1', 0))", "socket.bind"),
    ("import sqlite3; sqlite3.connect(':memory:')", "sqlite3.connect"),
    ("import os; os.environ['AWG_X'] = '1'", "os.putenv"),
])
def test_the_side_effect_probe_catches_each_action(side_tree, line, event):
    """Сторож сторожа: каждое побочное действие на уровне модуля договора
    ловится с названием события и отменяется крюком до того, как случится."""
    api = side_tree / "awgzz" / "agent" / "zzdev" / "api.py"
    api.write_text(_SIDE_GOOD + line + "\n", encoding="utf-8")
    effects = contract_side_effects("awgzz.agent.zzdev.api", side_tree, "awgzz")
    assert any(event in e for e in effects), (line, effects)
    pkg = api.parent
    assert sorted(p.name for p in pkg.iterdir() if p.name != "__pycache__") == [
        "__init__.py", "api.py", "model.py", "shape.json"], "крюк отменил действие — в дереве ничего не появилось"



# ── опасные средства хоста в новых модулях ─────────────────────────────────

# Тела, переехавшие в агент текстом как есть вместе со своим исключением: файл → (средство, зачем).
# Перечень закрыт и только сокращается: те же файлы названы в перечнях сторожей процессов и sqlite3,
# новое средство в том же файле или новый файл — отказ.
HOST_MEANS_MOVED: dict[str, tuple[str, str]] = {
    "awgbot/agent/reserve/pair/compat.py": ("sqlite3", "проба JSON-функций в базе в памяти — сверка пары"),
    "awgbot/agent/reserve/guest/guest.py": ("sqlite3", "снимок базы гостя для возврата основе"),
    "awgbot/agent/reserve/package/merge_ops.py": ("sqlite3", "слияние базы гостя с базой основы — над файлами"),
    "awgbot/agent/reserve/package/bot.py": ("sqlite3", "пакет переезда: копия базы и её очистка в отдельном файле"),
    "awgbot/agent/backups/_archive.py": ("sqlite3", "снимок базы в архив копии: backup API в отдельный файл и вырезка в нём"),
    "awgbot/agent/backups/plan.py": ("sqlite3", "план восстановления: база копии и рабочая база только на чтение"),
    "awgbot/agent/backups/merge/__init__.py": ("sqlite3", "слияние копии с текущей базой — над файлом результата"),
    "awgbot/agent/backups/merge/data.py": ("sqlite3", "слияние: перенос таблиц между файлами баз"),
    "awgbot/agent/backups/merge/report.py": ("sqlite3", "слияние: итог по файлу результата"),
    "awgbot/agent/backups/merge/reserve.py": ("sqlite3", "слияние: состояние пары из текущей базы в результат"),
}


def _host_hits() -> dict[str, list[str]]:
    return {str(p.relative_to(ROOT)): host_problems(module_name(p), p.read_text(encoding="utf-8"))
            for p in _new_structured()}


def test_new_modules_use_no_dangerous_host_means():
    """Процесс, запущенный не из core/os, обходит единственное место, где
    проверяются аргументы и права; база вне хранилищ — второй владелец данных;
    pickle и ctypes исполняют чужое; правка sys.path подменяет импорт; `import *`
    прячет, откуда имя, — и правило направления его не видит."""
    bad = []
    for path, hits in _host_hits().items():
        means = HOST_MEANS_MOVED.get(path, ("", ""))[0]
        bad += [f"{path}:{hit}" for hit in hits if not (means and hit.split(": ", 1)[1].startswith(means + " "))]
    assert not bad, "опасное средство хоста в новом модуле:\n" + "\n".join(bad)


def test_the_moved_host_means_list_only_shrinks():
    """Строка перечня, которой средство уже не нужно, — готовое разрешение следующему."""
    found = _host_hits()
    stale = [path for path, (means, _why) in HOST_MEANS_MOVED.items()
             if not any(hit.split(": ", 1)[1].startswith(means + " ") for hit in found.get(path, []))]
    assert not stale, "средство больше не берётся — сними строку: " + ", ".join(stale)
    assert len(HOST_MEANS_MOVED) <= 10, "перечень перенесённых исключений только сокращается"


@pytest.mark.parametrize("module, line", [
    ("awgbot.agent.zzdev.jobs", "from awgbot.agent.zzdev.api import *"),
    ("awgbot.proto.zz", "from .codec import *"),
    ("awgbot.bot.zzscr", "from os.path import *"),
    ("awgbot.agent.zzdev.jobs", "import subprocess"),
    ("awgbot.agent.zzdev.jobs", "from subprocess import run"),
    ("awgbot.core.zzfw", "import subprocess as sp"),
    ("awgbot.core.zzfw", "import multiprocessing.pool"),
    ("awgbot.agent.zzdev.jobs", "import os\nos.system('x')"),
    ("awgbot.agent.zzdev.jobs", "import os as o\no.execv('/bin/x', ['x'])"),
    ("awgbot.agent.zzdev.jobs", "os.spawnlp(os.P_WAIT, 'x')"),
    ("awgbot.agent.zzdev.jobs", "os.posix_spawnp('x', ['x'], {})"),
    ("awgbot.agent.zzdev.jobs", "os.fork()"),
    ("awgbot.agent.zzdev.jobs", "os.forkpty()"),
    ("awgbot.agent.zzdev.jobs", "os.popen('x')"),
    ("awgbot.agent.zzdev.jobs", "from os import execvp"),
    ("awgbot.render.zz", "await asyncio.create_subprocess_exec('x')"),
    ("awgbot.render.zz", "await loop.create_subprocess_shell('x')"),
    ("awgbot.render.zz", "from asyncio import create_subprocess_exec"),
    ("awgbot.agent.zzdev.jobs", "from concurrent.futures import ProcessPoolExecutor"),
    ("awgbot.agent.zzdev.jobs", "import concurrent.futures\nconcurrent.futures.ProcessPoolExecutor()"),
    ("awgbot.agent.zzdev.jobs", "from concurrent import futures\nfutures.ProcessPoolExecutor(2)"),
    ("awgbot.agent.zzdev.jobs", "import pty"),
    ("awgbot.agent.zzdev.jobs", "from pty import spawn"),
    ("awgbot.agent.zzdev.jobs", "import sqlite3"),
    ("awgbot.agent.zzdev.api", "from sqlite3 import connect"),
    ("awgbot.bot.zzscr.view", "import sqlite3"),
    ("awgbot.core.zzfw", "import sqlite3"),
    ("awgbot.agent.zzstorex", "import sqlite3"),
    ("awgbot.common.zz", "import ctypes"),
    ("awgbot.proto.zz", "import pickle"),
    ("awgbot.proto.zz", "from pickle import loads"),
    ("awgbot.proto.zz", "import marshal"),
    ("awgbot.agent.zzdev.store", "import shelve"),
    ("awgbot.core.os.run", "import site"),
    ("awgbot.agent.zzdev.jobs", "import sys\nsys.path.append('/x')"),
    ("awgbot.agent.zzdev.jobs", "sys.path.insert(0, '/x')"),
    ("awgbot.agent.zzdev.jobs", "sys.path.extend(['/x'])"),
    ("awgbot.agent.zzdev.jobs", "sys.path = ['/x']"),
    ("awgbot.agent.zzdev.jobs", "sys.path += ['/x']"),
    ("awgbot.agent.zzdev.jobs", "sys.path[0] = '/x'"),
    ("awgbot.agent.zzdev.jobs", "import sys as s\ns.path.insert(0, '/x')"),
    ("awgbot.agent.zzdev.jobs", "from sys import path"),
])
def test_the_host_scan_catches_each_means(module, line):
    """Сторож сторожа: каждое средство ловится вне своего места."""
    assert host_problems(module, line + "\n"), (module, line)


@pytest.mark.parametrize("module, line", [
    ("awgbot.core.os", "import subprocess\nsubprocess.run(['x'])"),
    ("awgbot.core.os.run", "import os\nos.execv('/bin/x', ['x'])"),
    ("awgbot.core.os.spawn", "await asyncio.create_subprocess_exec('x')"),
    ("awgbot.core.os.pool", "from concurrent.futures import ProcessPoolExecutor\nimport pty"),
    ("awgbot.agent.zzdev.jobs", "from concurrent.futures import ThreadPoolExecutor"),
    ("awgbot.agent.kernel.db", "import sqlite3"),
    ("awgbot.agent.kernel", "import sqlite3"),
    ("awgbot.agent.zzdev.store", "import sqlite3"),
    ("awgbot.agent.zzdev.store.rows", "import sqlite3"),
    ("awgbot.agent.zzres.zzquo.store", "import sqlite3"),
    ("awgbot.bot.store", "import sqlite3"),
    ("awgbot.bot.store.nav", "import sqlite3"),
    ("awgbot.agent.zzdev.jobs", "import os\nos.environ.get('X')\nos.path.join('a', 'b')"),
    ("awgbot.agent.zzdev.jobs", "import sys\nprint(sys.path[0])"),
    ("awgbot.agent.zzdev.jobs", "from awgbot.agent.zzdev.api import Api"),
    ("awgbot.agent.zzdev.jobs", "self.fork = 1\nx.system"),
])
def test_the_host_scan_spares_the_places_that_own_the_means(module, line):
    """Процессы — в core/os, база — в ядре агента и хранилищах; обычное
    чтение `sys.path`, `os.path`, `os.environ` и чужие атрибуты с похожими
    именами — не попадание."""
    assert host_problems(module, line + "\n") == [], (module, line, host_problems(module, line + "\n"))


def test_the_host_scan_has_new_modules_to_check():
    """Сторож не зелёный по пустоте: новые модули есть, и средство, вписанное в
    один из них, ловится."""
    news = _new_structured()
    assert news
    sample_path = next(p for p in news if module_name(p).startswith("awgbot.proto."))
    src = sample_path.read_text(encoding="utf-8") + "\nimport subprocess\n"
    assert host_problems(module_name(sample_path), src)
