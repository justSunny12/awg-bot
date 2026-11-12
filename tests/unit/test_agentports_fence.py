"""Unit: переходники прежнего слоя к модулям агента — порты `agentports_*.py` и
сборка `agentwire.py` в `awgbot/domain/services` — не ходят в базу сами.

Переходник переводит вызов прежнего слоя в операцию модуля и обратно; база —
за модулями (их хранилища) и за слоем базы (`awgbot/infra/db`, методами
фасада). Импорт `sqlite3`, слоя базы, хранилища модуля или закрытого модуля
агента в переходнике — путь мимо правил владельца: запись без истории и без
журнала пары, чтение, которое не увидит смену хранения.

Что ловится: любой импорт файла (верхний, внутри функции, `import_module`
строкой) — `sqlite3`, `awgbot.infra.db…`, хранилище модуля агента (`store.py`,
пакет `store/`) и закрытое `awgbot.agent.<модуль>._…`. Нынешние нарушения —
закрытым перечнем-потолком с причиной у каждой строки: строка, которой больше
нечего прикрывать, — красная, новой строки без причины быть не должно.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from tests.archkit import PKG, ROOT, imports

pytestmark = pytest.mark.unit

SERVICES = PKG / "domain" / "services"

# (файл, импортируемый модуль) → почему он здесь пока остаётся
CEILING = {
    ("awgbot/domain/services/agentports_traffic.py", "awgbot.infra.db.traffic"):
        "порт журнала пары хранилища трафика (DbJournal) живёт у слоя базы, пока журнал пары не переехал",
    ("awgbot/domain/services/agentports_firewall.py", "awgbot.agent.firewall._trial"):
        "отметка фазы пробы (CONFIRMING) — постановка, снявшая пробу, не пишет «прервана»; в договоре её нет",
    ("awgbot/domain/services/agentports_firewall.py", "awgbot.agent.firewall.store"):
        "порт службы хоста читает запись пробы хранилищем модуля файервола до сборки агента",
    ("awgbot/domain/services/agentports_devices.py", "sqlite3"):
        "ловит IntegrityError занятого адреса от create_device слоя базы; своего SQL нет",
}


def adapter_files(services: Path = SERVICES) -> list[Path]:
    return sorted([*services.glob("agentports_*.py"), services / "agentwire.py"])


def forbidden(target: str) -> bool:
    """Импорт, которого переходнику нельзя."""
    if target == "sqlite3" or target.startswith("sqlite3."):
        return True
    if target == "awgbot.infra.db" or target.startswith("awgbot.infra.db."):
        return True
    bits = target.split(".")
    if bits[:2] != ["awgbot", "agent"] or len(bits) < 4 or bits[2] == "kernel":
        return False
    return "store" in bits[3:] or any(b.startswith("_") and not b.startswith("__") for b in bits[3:])


def found(files: list[Path], root: Path = ROOT) -> dict[tuple[str, str], int]:
    """(файл, модуль) → первая строка запретного импорта."""
    out: dict[tuple[str, str], int] = {}
    for path in files:
        rel = path.relative_to(root).as_posix()
        for imp in imports(path, root=root):
            if forbidden(imp.target):
                out.setdefault((rel, imp.target), imp.line)
    return out


def problems(hits: dict[tuple[str, str], int], ceiling: dict) -> list[str]:
    return [f"{f}:{line}: {t} — переходнику нельзя: спроси модуль его договором или слой базы методом"
            for (f, t), line in sorted(hits.items()) if (f, t) not in ceiling]


def stale(hits: dict[tuple[str, str], int], ceiling: dict) -> list[str]:
    return [f"{f}: {t} больше не импортируется — сними строку потолка" for (f, t) in sorted(ceiling)
            if (f, t) not in hits]


# ── сторож ───────────────────────────────────────────────────────────────────

def test_adapters_import_no_sqlite_no_database_layer_no_module_store():
    bad = problems(found(adapter_files()), CEILING)
    assert not bad, "переходник ходит в базу мимо модуля:\n" + "\n".join(bad)


def test_the_ceiling_only_shrinks():
    old = stale(found(adapter_files()), CEILING)
    assert not old, "потолок устарел:\n" + "\n".join(old)


def test_every_ceiling_line_says_why_and_names_an_adapter():
    names = {p.relative_to(ROOT).as_posix() for p in adapter_files()}
    assert all(len(why) >= 10 for why in CEILING.values())
    assert {f for f, _t in CEILING} <= names
    assert "awgbot/domain/services/agentwire.py" in names and len(names) > 1


# ── сторож сторожа ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("target, bad", [
    ("sqlite3", True),
    ("awgbot.infra.db", True),
    ("awgbot.infra.db.traffic", True),
    ("awgbot.agent.traffic.store", True),
    ("awgbot.agent.reserve.pair.store", True),
    ("awgbot.agent.firewall._trial", True),
    ("awgbot.agent.traffic.ops", False),
    ("awgbot.agent.traffic.model", False),
    ("awgbot.agent.traffic", False),
    ("awgbot.agent.kernel.clock", False),
    ("awgbot.agent.server", False),
    ("awgbot.infra.dbx", False),
    ("awgbot.infra.awg", False),
    ("awgbot.agent.blocks.__init__", False),
])
def test_the_rule_names_database_paths_only(target, bad):
    assert forbidden(target) is bad, target


def test_the_scan_sees_lazy_and_string_imports(tmp_path):
    pkg = tmp_path / "awgbot" / "domain" / "services"
    pkg.mkdir(parents=True)
    probe = pkg / "agentports_zz.py"
    probe.write_text("import logging\n"
                     "def f():\n    import sqlite3\n    return sqlite3\n"
                     "def g():\n    from awgbot.infra.db import traffic\n    return traffic\n"
                     "def h():\n    import importlib\n    return importlib.import_module('awgbot.agent.traffic.store')\n",
                     encoding="utf-8")
    hits = found([probe], root=tmp_path)
    assert sorted(t for _f, t in hits) == ["awgbot.agent.traffic.store", "awgbot.infra.db.traffic", "sqlite3"]
    assert problems(hits, {}) and stale({}, {("awgbot/domain/services/agentports_zz.py", "sqlite3"): "образец"})
