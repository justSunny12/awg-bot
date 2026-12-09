"""Таблица состояния владельца — одним телом в шве состояния (`kernel.state.table_of`), а не копией в каждом хранилище.

Цена ошибки: копия, поправленная в одном хранилище и забытая в другом, отдаёт модулю чужую таблицу — каждый его ключ
отвергается как чужой (`ForeignKeyError`), модуль не стартует либо пишет мимо своей таблицы.
"""
from __future__ import annotations

import ast
import importlib

from awgbot.agent.kernel import state
from awgbot.proto import owners
from tests5.kit.arch import ROOT

AGENT = ROOT / "awgbot/agent"
SEAM = AGENT / "kernel/state.py"


def _defined_here() -> list[str]:
    """Файлы агента, где `table_of` определена своим телом."""
    out = []
    for p in sorted(AGENT.rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        # одноимённая функция таблицы обвязки шлюза (`gw/host/probe/reads.py`, аргумент — таблица хоста) — не она
        if any(isinstance(n, ast.FunctionDef) and n.name == "table_of" and [a.arg for a in n.args.args] == ["owner"]
               for n in tree.body):
            out.append(p.relative_to(ROOT).as_posix())
    return out


def _stores() -> list[str]:
    """Модули хранилищ агента, которые называют `table_of` (файл `store.py` или пакет `store/`)."""
    out = []
    for p in sorted(AGENT.rglob("*.py")):
        rel = p.relative_to(ROOT).with_suffix("")
        parts = rel.parts
        if parts[-1] == "store" or parts[-2:] == ("store", "__init__"):
            mod = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
            if "table_of" in p.read_text(encoding="utf-8"):
                out.append(mod)
    return out


def test_the_table_of_an_owner_has_one_body_in_the_state_seam():
    assert _defined_here() == [SEAM.relative_to(ROOT).as_posix()]


def test_every_store_takes_the_one_body():
    stores = _stores()
    assert len(stores) >= 24, f"обход видит {len(stores)} хранилищ — сторож смотрит не туда"
    other = [m for m in stores if getattr(importlib.import_module(m), "table_of", None) is not state.table_of]
    assert other == [], f"хранилище с другим `table_of`: {other}"


def test_each_owner_gets_its_own_table_by_the_registry():
    recs = owners.load().of_kind("state")
    assert len({r.name for r in recs}) > 1, "в реестре одна таблица состояния — проверка ничего не различит"
    got = {r.owner: state.table_of(r.owner) for r in recs}
    assert got == {r.owner: r.name for r in recs}
