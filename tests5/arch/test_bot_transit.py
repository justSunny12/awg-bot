"""Сторож транзита: что бот получает в свой процесс, импортируя договор агента.

Бот импортирует договоры модулей агента (`api.py`, `model.py`) ради сигнатур и типов. Каждый договор,
импортированный в чистом процессе, тянет за собой только стандартную библиотеку, `awgbot.proto`,
`awgbot.common` (без `config` и `settings` — они читают окружение установки), `awgbot.render`,
договоры агента и их пакеты. Что сверх этого тянет сегодня — закрытый перечень `bot_transit.txt`
(«договор → цель»; сторонний пакет — именем верхнего пакета без его двоичных `_…`, провод агента —
`awgbot.agent.wire.*`, модуль с пакетами — одним модулем; подмодули договора-пакета — сам договор), он закрыт в обе стороны и только убывает: договор перестал тянуть
цель — строка снимается и потолок опускается тем же коммитом. Импортировать эти цели сам бот не
вправе — это правило направления (`test_imports.py`).

Цена ошибки: договор, потянувший ядро агента, базу или тело службы хоста, приносит их в процесс бота —
с правами бота и мимо границы, ради которой бот отделён от агента.
"""
from __future__ import annotations

import functools
import json
import subprocess
import sys
import textwrap
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import tests5.kit.arch as arch
from tests5.kit.arch import PKG, ROOT, STDLIB, closed_list_problems, module_name
from tests5.kit.arch.parts import is_bot_agent_contract

LIST = ROOT / "tests5" / "arch" / "bot_transit.txt"
CEILING = 66                                            # строк перечня

_PROBE = textwrap.dedent("""
    import importlib, json, sys
    before = set(sys.modules)
    importlib.import_module(sys.argv[1])
    print(json.dumps(sorted(set(sys.modules) - before)))
""")


def pulled(module: str, path: Path) -> list[str]:
    """Модули, появившиеся в `sys.modules` чистого процесса после импорта `module`."""
    r = subprocess.run([sys.executable, "-c", _PROBE, module], cwd=path, capture_output=True, text=True, timeout=60,
                       env={"PYTHONPATH": str(path), "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"})
    assert r.returncode == 0, f"{module}: импорт упал\n{r.stderr[-2000:]}"
    return list(json.loads(r.stdout.strip().splitlines()[-1]))


def _allowed(m: str, prefix: str) -> bool:
    bits = m.split(".")
    if bits[0] != prefix:
        return bits[0] in STDLIB
    if len(bits) == 1:
        return True
    if bits[1] in ("proto", "render"):
        return True
    if bits[1] == "common":
        return not (len(bits) > 2 and bits[2] in ("config", "settings"))
    # договор-пакет (`slots/model/`): его подмодули — сам договор, а не транзит
    heads = [i for i, b in enumerate(bits) if i >= 3 and b in ("api", "model")]
    return bool(heads) and is_bot_agent_contract(".".join(bits[:heads[0] + 1]), prefix)


def _target(m: str, prefix: str) -> str:
    bits = m.split(".")
    if bits[0] != prefix:
        return bits[0]
    if bits[1:3] == ["agent", "wire"]:
        return f"{prefix}.agent.wire.*"
    return m


def beyond(new: list[str], prefix: str = "awgbot") -> set[str]:
    """Цели сверх разрешённого. Пакет — предок другого подтянутого модуля — не цель сам по себе: он
    пришёл как путь к модулю (договору или цели), а что тянет его `__init__`, видно отдельными модулями."""
    seen = set(new)
    bad = {m for m in new if not _allowed(m, prefix)}
    bad = {m for m in bad if m.split(".")[0] != prefix or not any(x.startswith(m + ".") for x in seen)}
    out = {_target(m, prefix) for m in bad}
    # закрытый верхний модуль стороннего пакета (`_sodium`, `_cffi_backend`) — двоичная часть пакета,
    # названного в той же строке; один, без открытого пакета рядом, он — цель
    public = {t for t in out if "." not in t and not t.startswith("_")}
    return {t for t in out if not (public and "." not in t and t.startswith("_"))}


def _contracts() -> list[Path]:
    return [p for name in ("api.py", "model.py") for p in sorted((PKG / "agent").rglob(name))
            if "__pycache__" not in p.parts]


def _rows(path: Path, root: Path, prefix: str = "awgbot") -> set[str]:
    rel = path.relative_to(root).as_posix()
    return {f"{rel} → {t}" for t in beyond(pulled(module_name(path, root), root), prefix)}


@functools.lru_cache(maxsize=1)
def _found() -> frozenset[str]:
    with ThreadPoolExecutor(max_workers=8) as pool:
        return frozenset(r for rows in pool.map(lambda p: _rows(p, ROOT), _contracts()) for r in rows)


def test_agent_contracts_carry_nothing_beyond_the_list():
    grown, _ = closed_list_problems(_found(), LIST, CEILING)
    assert not grown, ("договор агента тянет в процесс бота лишнее — перенеси импорт в функцию "
                       "или под TYPE_CHECKING:\n" + grown)


def test_the_transit_list_only_shrinks():
    _, gone = closed_list_problems(_found(), LIST, CEILING)
    assert not gone, gone


def test_the_walk_sees_the_agent_contracts():
    """Сторож не зелёный по пустоте: договоров много, и каждый импортируется в чистом процессе."""
    assert len(_contracts()) >= 40, f"договоров агента {len(_contracts())}"


_FAKE = {
    "__init__.py": "",
    "proto/__init__.py": "",
    "proto/types.py": "X = 1\n",
    "common/__init__.py": "",
    "common/log.py": "",
    "common/config.py": "import os\nHOME = os.environ.get('HOME')\n",
    "render/__init__.py": "",
    "agent/__init__.py": "",
    "agent/kernel/__init__.py": "",
    "agent/kernel/db.py": "import sqlite3\n",
    "agent/users/__init__.py": "",
    "agent/users/model.py": "from dataclasses import dataclass\n\n\n@dataclass(frozen=True)\nclass User:\n    id: int\n",
    "agent/users/needs.py": "X = 1\n",
    "agent/devices/__init__.py": "",
    "agent/devices/api.py": ("import json\nfrom awgfake.proto import types\nfrom awgfake.common import log\n"
                             "from awgfake import render\nfrom awgfake.agent.users.model import User\n"),
    "agent/devices/model.py": "X = 1\n",
}


@pytest.fixture
def fake_tree(tmp_path):
    for rel, text in _FAKE.items():
        path = tmp_path / "awgfake" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("line, target", [
    ("from awgfake.agent.kernel import db\n", "awgfake.agent.kernel.db"),
    ("from awgfake.common import config\n", "awgfake.common.config"),
    ("from awgfake.agent.users import needs\n", "awgfake.agent.users.needs"),
    ("import nacl.signing\n", "nacl"),
])
def test_the_probe_catches_what_a_contract_drags_in(fake_tree, line, target):
    """Сторож сторожа на подставном пакете: договор со стандартной библиотекой, proto, common, render
    и чужой моделью — чист; ядро агента, config, чужой порт `needs` и сторонний пакет — цели."""
    model = fake_tree / "awgfake" / "agent" / "devices" / "model.py"
    assert _rows(model, fake_tree, "awgfake") == set()
    assert _rows(fake_tree / "awgfake" / "agent" / "devices" / "api.py", fake_tree, "awgfake") == set()
    model.write_text(line, encoding="utf-8")
    assert _rows(model, fake_tree, "awgfake") == {f"awgfake/agent/devices/model.py → {target}"}


def test_the_list_is_closed_both_ways(fake_tree, monkeypatch):
    """Сторож сторожа: договор, переставший тянуть `nacl`, — «сними строку»; новая цель — «нет в перечне»."""
    model = fake_tree / "awgfake" / "agent" / "devices" / "model.py"
    model.write_text("import nacl.signing\n", encoding="utf-8")
    monkeypatch.setattr(arch, "ROOT", fake_tree)
    lst = fake_tree / "bot_transit.txt"
    lst.write_text("# шапка\nawgfake/agent/devices/model.py → nacl\n", encoding="utf-8")
    assert closed_list_problems(_rows(model, fake_tree, "awgfake"), lst, 1) == ("", "")
    model.write_text("X = 1\n", encoding="utf-8")
    _, gone = closed_list_problems(_rows(model, fake_tree, "awgfake"), lst, 1)
    assert "сними строку" in gone and "nacl" in gone
    model.write_text("import nacl.signing\nfrom awgfake.agent.kernel import db\n", encoding="utf-8")
    grown, _ = closed_list_problems(_rows(model, fake_tree, "awgfake"), lst, 1)
    assert "awgfake.agent.kernel.db" in grown


if __name__ == "__main__":
    print("\n".join(sorted(_found())))
