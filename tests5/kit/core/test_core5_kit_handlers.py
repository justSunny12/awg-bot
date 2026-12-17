"""Обработчик подставной программы (`handler="модуль:функция"`) грузится в её процессе, а срок
программы тесты сжимают (`core_scaled`, `AWG_CORE_TIME_SCALE`): модуль, который тянет pytest,
обвязку `tests5.kit` или код агента, под нагрузкой не укладывается в сжатый срок, и тест падает
отказом срока, которого не проверяет. Сторож: каждый обработчик, названный в тестах, на месте и
грузится одной стандартной библиотекой — так, как его загрузит подставная программа."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from tests5.kit.core import fakeprog

TESTS = Path(fakeprog.REPO) / "tests5"
NAMED = re.compile(r"""["']((?:tests5(?:\.\w+)+)|\w+):([A-Za-z_][A-Za-z0-9_]*)["']""")
PREFIX = re.compile(r"""^(\w+)\s*(?::[^=\n]+)?=\s*["'](tests5(?:\.\w+)+)["']""", re.M)
HEAVY = ("pytest", "_pytest", "awgbot", "nacl", "tests5.kit")
PROBE = """
import importlib, json, sys
sys.path.insert(0, {kit!r})
sys.path.insert(0, {repo!r})
module = importlib.import_module({module!r})
heavy = sorted(n for n in sys.modules if any(n == h or n.startswith(h + ".") for h in {heavy!r}))
print(json.dumps({{"missing": [f for f in {funcs!r} if not callable(getattr(module, f, None))], "heavy": heavy}}))
"""


def _resolves(module: str, func: str) -> bool:
    """Обработчик по пути пакета от корня — любой такой модуль; по голому имени — файл каталога
    обвязки (он у программы в пути) с этой функцией: строки вида «имя:слово» бывают и не
    обработчиками."""
    if module.startswith("tests5."):
        return Path(fakeprog.REPO).joinpath(*module.split(".")).with_suffix(".py").is_file()
    path = (Path(fakeprog.KIT) / module).with_suffix(".py")
    return path.is_file() and re.search(rf"(?m)^def {func}\(", path.read_text(encoding="utf-8")) is not None


def named_handlers() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for path in TESTS.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        pairs = [(m, f) for m, f in NAMED.findall(text) if _resolves(m, f)]
        for name, module in PREFIX.findall(text):
            pairs += [(module, f) for f in re.findall(r"\{" + name + r"\}:(\w+)", text)]
        for module, func in pairs:
            found.setdefault(module, set()).add(func)
    return found


def test_every_named_handler_is_there_and_loads_with_the_standard_library_only():
    handlers = named_handlers()
    assert {"tests5.core.update._marks", "tests5.core.iface._kernel", "hostprog"} <= set(handlers), \
        f"поиск обработчиков не видит известных: {sorted(handlers)}"
    bad = {}
    for module, funcs in sorted(handlers.items()):
        if module.rsplit(".", 1)[-1].startswith("test_"):
            bad[module] = "модуль теста"
            continue
        probe = PROBE.format(kit=fakeprog.KIT, repo=fakeprog.REPO, module=module, heavy=HEAVY, funcs=sorted(funcs))
        done = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True, timeout=30)
        if done.returncode != 0:
            bad[module] = done.stderr.strip().splitlines()[-1:]
            continue
        got = json.loads(done.stdout)
        if got["missing"] or got["heavy"]:
            bad[module] = got
    assert not bad, f"обработчики подставных программ не грузятся налегке: {bad}"
