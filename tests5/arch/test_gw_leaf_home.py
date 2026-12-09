"""Листовые типы проверок шлюза — договор области `awgbot/agent/gw/model.py`; импорты в области направлены вниз.

Монитор (`gw.mon`) — верх области: модуль шлюза вне монитора не импортирует `awgbot.agent.gw.mon`, а сам дом
листовых типов не импортирует ни одного `awgbot.agent.gw.*`.

Цена ошибки: договор нижнего модуля, взявший тип у монитора, замыкает круг `gw.host ↔ gw.mon` — первый же импорт
договора шлюза в договоре монитора роняет старт процесса шлюза круговым импортом; дом листовых типов, взявший
договор с проводом, тянет провод в процесс бота.
"""
from __future__ import annotations

from pathlib import Path

from tests5.kit.arch import ROOT
from tests5.kit.arch.imports import imports

GW = ROOT / "awgbot/agent/gw"
HOME = GW / "model.py"
MON = "awgbot.agent.gw.mon"


def problems(files: dict[Path, str]) -> list[str]:
    out = []
    for path, src in files.items():
        rel = path.relative_to(ROOT).as_posix()
        for imp in imports(path, src):
            if path == HOME and imp.target.startswith("awgbot.agent.gw."):
                out.append(f"{rel}:{imp.line} → {imp.target} (дом листовых типов)")
            elif path.parent != GW / "mon" and GW / "mon" not in path.parents and \
                    (imp.target == MON or imp.target.startswith(MON + ".")):
                out.append(f"{rel}:{imp.line} → {imp.target} (монитор — верх области)")
    return out


def _tree() -> dict[Path, str]:
    return {p: p.read_text(encoding="utf-8") for p in sorted(GW.rglob("*.py")) if "__pycache__" not in p.parts}


def test_gateway_modules_below_the_monitor_do_not_import_it():
    files = _tree()
    assert len(files) >= 100 and HOME in files, f"обход видит {len(files)} файлов — сторож смотрит не туда"
    assert problems(files) == []


def test_a_planted_import_of_the_monitor_or_into_the_home_is_found():
    lan = GW / "lan/api.py"
    got = problems({lan: "from awgbot.agent.gw.mon.model import Check\n",
                    HOME: "from awgbot.agent.gw.host.model import Probe\n",
                    GW / "mon/rule.py": "from awgbot.agent.gw.mon.model import SOFT_GROUPS\n"})
    assert [g.split(" → ")[0] for g in got] == ["awgbot/agent/gw/lan/api.py:1", "awgbot/agent/gw/model.py:1"], got
