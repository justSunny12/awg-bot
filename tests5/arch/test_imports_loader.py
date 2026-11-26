"""Сторож механики загрузки кода в частях.

В частях proto, core, agent, render, common запрещено само обращение к механике
загрузки и исполнения кода, а не приём: импорт `importlib` (и подмодулей), `imp`,
`zipimport`, `pkgutil`, `runpy`, `builtins`, `pydoc`, `code`, `marshal`; имена
`__import__`, `__builtins__`, `exec`, `eval`, `compile`; атрибуты загрузчика;
`sys.modules` в любой форме, в том числе строкой в `getattr`. Такой импорт сторож
направления не прочтёт, а перечень приёмов обхода бесконечен.

Это растяжка против невнимательности, а не барьер против намеренного обхода.
Исключения — перечнем «файл: токены — зачем» в `loader_exceptions.txt` рядом; он
сверяется с деревом в обе стороны и только убывает (потолок — `CEILING`).

Цена ошибки: модуль, загруженный по строке, обходит любое правило направления
частей — ни один сторож его импорт не видит.
"""
from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from tests5.kit.arch import PKG, ROOT, RULES, data_lines, dynamic_tricks, loader_tokens, module_name, part_of

LIST = ROOT / "tests5" / "arch" / "loader_exceptions.txt"
CEILING = 9                                             # строк перечня


def _in_parts() -> list[Path]:
    """Каждый файл частей proto, core, agent, render, common."""
    return [p for p in sorted(PKG.rglob("*.py")) if "__pycache__" not in p.parts and part_of(module_name(p)) in RULES]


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


def loader_problems(found: dict[str, frozenset[str]], allowed: dict[str, frozenset[str]]) -> list[str]:
    """Расхождения дерева с перечнем исключений: обращение вне перечня, лишний или устаревший токен."""
    out = []
    for path, tokens in sorted(found.items()):
        extra = tokens - allowed.get(path, frozenset())
        if extra:
            out.append(f"{path}: {', '.join(sorted(extra))} — обращение к загрузке кода вне перечня исключений")
    for path, tokens in sorted(allowed.items()):
        stale = tokens - found.get(path, frozenset())
        if stale:
            out.append(f"{path}: {', '.join(sorted(stale))} — в файле этого больше нет, убери из перечня")
    return out


def _found_in_tree() -> tuple[dict[str, frozenset[str]], list[str]]:
    found: dict[str, frozenset[str]] = {}
    detail: list[str] = []
    for p in _in_parts():
        hits = dynamic_tricks(p)
        if hits:
            found[p.relative_to(ROOT).as_posix()] = loader_tokens(hits)
            detail += [f"{p.relative_to(ROOT)}:{h}" for h in hits]
    return found, detail


def test_parts_touch_code_loading_only_where_the_exception_list_says():
    found, detail = _found_in_tree()
    problems = loader_problems(found, parse_exceptions(data_lines(LIST)))
    assert not problems, ("обращение к механике загрузки кода в частях запрещено — импортируй модуль явно; "
                          "перечень исключений не дописывается:\n" + "\n".join(problems)
                          + "\nвсе попадания:\n" + "\n".join(detail))


def test_the_exception_list_is_sorted_well_formed_and_at_its_ceiling():
    lines = data_lines(LIST)
    assert lines == sorted(lines), "перечень исключений загрузки кода не отсортирован"
    parse_exceptions(lines)
    assert len(lines) == CEILING, f"в перечне {len(lines)} строк при потолке {CEILING}: потолок — ровно длина"


def test_the_walk_sees_every_part_and_would_catch_a_planted_loader():
    """Сторож не зелёный по пустоте: обход видит файлы всех частей, и загрузка по строке,
    вписанная в настоящий файл без исключения, ловится."""
    files = _in_parts()
    assert len(files) >= 1000, f"обход видит {len(files)} файлов частей"
    assert {part_of(module_name(p)) for p in files} == set(RULES)
    allowed = parse_exceptions(data_lines(LIST))
    sample = next(p for p in files if p.relative_to(ROOT).as_posix() not in allowed and module_name(p).startswith("awgbot.proto."))
    rel = sample.relative_to(ROOT).as_posix()
    src = sample.read_text(encoding="utf-8") + "\nimport importlib\nimportlib.import_module('awgbot.agent.kernel')\n"
    assert loader_problems({rel: loader_tokens(dynamic_tricks(sample, src))}, allowed)


def test_the_loader_list_guard_catches_newcomers_and_stale_tokens():
    """Сторож сторожа: обращение в файле вне перечня, новый токен в файле из перечня,
    токен перечня, которого в файле больше нет, и строка не по форме — каждое ловится;
    совпадение — чисто."""
    old = "awgbot/agent/zzusr/x.py"
    allowed = {old: frozenset({"importlib", "import_module"})}
    assert loader_problems({old: frozenset({"importlib", "import_module"})}, allowed) == []
    assert loader_problems({"awgbot/proto/x.py": frozenset({"exec"})}, allowed)[0].startswith("awgbot/proto/x.py: exec")
    assert "__import__" in loader_problems({old: frozenset({"importlib", "import_module", "__import__"})}, allowed)[0]
    assert "больше нет" in loader_problems({old: frozenset({"importlib"})}, allowed)[0]
    for bad in ("awgbot/agent/x.py importlib — зачем", "awgbot/agent/x.py: importlib", "awgbot/agent/x.py: — зачем"):
        with pytest.raises(ValueError):
            parse_exceptions([bad])


def test_the_dynamic_scan_sees_every_trick():
    """Сторож сторожа: каждое обращение к загрузке кода ловится, в том числе
    импорт `importlib` и литеральный `import_module`; `ast.literal_eval` — нет."""
    probe = PKG / "agent" / "probe.py"
    src = textwrap.dedent("""
        import importlib, importlib.util, runpy, sys, ast
        mod = "awgbot.agent.kernel.db"
        importlib.import_module(mod)
        importlib.import_module("awgbot." + "agent")
        importlib.import_module(f"awgbot.{mod}")
        importlib.import_module(".store", package=mod)
        __import__(name=mod)
        eval("1 + 1")
        exec("import awgbot.agent.kernel.db")
        runpy.run_module("awgbot.agent.kernel.db")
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
    "getattr(importlib, 'import_' + 'module')('awgbot.agent.kernel.db')",
    "getattr(builtins, 'ex' + 'ec')('1')",
    "pkgutil.resolve_name('awgbot.agent.kernel.db:Kernel')",
    "from pkgutil import resolve_name",
    "pydoc.locate('awgbot.agent.kernel.db')",
    "from pydoc import locate",
    "builtins.exec('1')",
    "builtins.eval('1')",
    "builtins.__import__('awgbot.agent.kernel.db')",
    "run = builtins.exec",
    "sys.modules.update({'x': object()})",
    "sys.modules.setdefault('x', object())",
    "sys.modules.__setitem__('x', object())",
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
    assert dynamic_tricks(PKG / "agent" / "probe.py", line + "\n"), f"не пойман приём: {line}"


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
