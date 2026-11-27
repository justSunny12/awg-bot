"""Каждый модуль `tools/*.py` импортируется.

Цена ошибки: инструменты терминала (`awg-bot admin`, `repair`, …) не зовёт ни один тест — договор агента теряет
имя, на которое опирается инструмент, и прогон зелёный, а аварийная команда на хосте падает `ImportError` ровно
тогда, когда она нужна. Импорт — в отдельном процессе: модуль с побочным действием при импорте не задевает
процесс прогона, а упавший импорт не оставляет полуготовых модулей в `sys.modules`.

Битые — закрытым перечнем, только вниз: перечень не растёт выше потолка, а исправленный или удалённый файл
в перечне — красный.
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit

ROOT = pathlib.Path(__file__).resolve().parents[2]

# Только вниз: файлы удаляет подключение аварийных команд (их импорт сломан снятыми именами договора стены).
BROKEN = frozenset({"tools.firewall", "tools.firewall_trial"})
BROKEN_CEILING = 2

_PROBE = """
import importlib, json, sys
out = {}
for name in sys.argv[1:]:
    try:
        importlib.import_module(name)
        out[name] = ""
    except BaseException as e:
        out[name] = f"{type(e).__name__}: {e}"
print(json.dumps(out))
"""


def _modules() -> list[str]:
    return sorted(f"tools.{p.stem}" for p in (ROOT / "tools").glob("*.py") if p.stem != "__init__")


@pytest.fixture(scope="module")
def imported() -> dict[str, str]:
    names = _modules()
    r = subprocess.run([sys.executable, "-c", _PROBE, *names], cwd=ROOT, capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0, r.stderr
    got: dict[str, str] = json.loads(r.stdout.strip().splitlines()[-1])
    return got


def test_the_guard_sees_the_tools():
    assert len(_modules()) >= 5, f"сторож не видит инструментов: {_modules()}"


def test_every_tool_imports(imported):
    bad = {n: err for n, err in imported.items() if err and n not in BROKEN}
    assert not bad, f"инструменты терминала не импортируются: {bad}"


def test_the_broken_list_only_shrinks(imported):
    assert len(BROKEN) <= BROKEN_CEILING, "перечень битых только вниз"
    healed = sorted(n for n in BROKEN if n not in imported or not imported[n])
    assert not healed, f"файл исправлен или удалён — убери из перечня: {healed}"
