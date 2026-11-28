"""Каждый модуль `tools/*.py` импортируется.

Цена ошибки: инструменты терминала (`awg-bot admin`, `repair`, …) не зовёт ни один тест — договор агента теряет
имя, на которое опирается инструмент, и прогон зелёный, а аварийная команда на хосте падает `ImportError` ровно
тогда, когда она нужна. Импорт — в отдельном процессе: модуль с побочным действием при импорте не задевает
процесс прогона, а упавший импорт не оставляет полуготовых модулей в `sys.modules`. Битых нет ни одного.
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit

ROOT = pathlib.Path(__file__).resolve().parents[2]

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
    bad = {n: err for n, err in imported.items() if err}
    assert not bad, f"инструменты терминала не импортируются: {bad}"
