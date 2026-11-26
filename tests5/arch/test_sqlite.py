"""Сторож «базу открывает только ядро агента» — по всему коду `awgbot/` и `tools/`.

- соединение с рабочей базой, его настройки и транзакции — у ядра агента
  (`awgbot/agent/kernel/`); хранилища модулей агента берут `sqlite3` свободно;
- сам открывает базу только закрытый перечень `OPERATORS` — операторы всей
  базы: работают с файлом целиком (копия, слияние, реплика) или с чужим файлом,
  мимо соединения процесса;
- имена `sqlite3` без открытия базы — закрытый перечень `BORROWERS`.

Оба перечня закрыты в обе стороны: новый файл с `sqlite3` — провал; файл из
перечня, переставший брать `sqlite3` (или оператор, переставший открывать
базу), — тоже провал: строку пора снять, перечень обязан сужаться.

Цена ошибки: второе соединение с рабочей базой живёт без запретов записи,
которые ядро ставит на каждое своё, без его ожидания замка и мимо подписчиков
коммита — правка проходит, а кэши и пакет резерва о ней не знают.
"""
from __future__ import annotations

import pytest

from tests5.kit.arch import ROOT, module_name, sqlite_allowed, sqlite_use

# файл → зачем ему своё соединение
OPERATORS: dict[str, str] = {
    # резервная копия и восстановление: файл базы целиком
    "awgbot/agent/backups/_archive.py": "снимок базы в архив копии (backup API в отдельный файл)",
    "awgbot/agent/backups/plan.py": "чтение базы копии и рабочей базы только на чтение — план восстановления",
    "awgbot/agent/backups/merge/__init__.py": "слияние копии с текущей базой — над файлом результата",
    "awgbot/agent/backups/merge/reserve.py": "слияние: состояние пары из текущей базы в результат",
    "tools/gwjoined.py": "перенастройка шлюза без бота: признак подключения — база агента только на чтение",
    # резерв: база гостя, пакет
    "awgbot/agent/reserve/guest/guest.py": "снимок базы гостя для возврата основе",
    "awgbot/agent/reserve/package/merge_ops.py": "слияние базы гостя с базой основы — над файлами",
}

_CURSOR = "тип курсора транзакции вызывающего (sqlite3.Cursor) — без своего соединения"
# файл → какие имена sqlite3 ему нужны без своего соединения
BORROWERS: dict[str, str] = {
    "awgbot/agent/backups/_wholedb.py": "тип соединения и класс ошибки (Connection, OperationalError)",
    "awgbot/agent/devices/_add.py": "класс ошибки: запись устройства не принята базой (IntegrityError)",
    "awgbot/agent/users/ops.py": "класс ошибки: отказ уникальности (IntegrityError)",
    **{f"awgbot/agent/reserve/{f}.py": _CURSOR for f in (
        "fsm/engine", "fsm/machines", "fsm/table", "journal/api", "pair/_ctx", "pair/admin_table", "pair/drop",
        "pair/facts", "pair/inbound", "pair/keys/api", "pair/needs", "pair/table", "quorum/api",
        "quorum/cand_facts", "quorum/cand_table", "quorum/guest_facts", "quorum/lead_facts", "quorum/lead_table",
        "quorum/qback_facts", "quorum/qback_table", "quorum/quorum", "session/table")},
}


def _files() -> list[str]:
    files = list((ROOT / "awgbot").rglob("*.py")) + list((ROOT / "tools").rglob("*.py"))
    return sorted(p.relative_to(ROOT).as_posix() for p in files if "__pycache__" not in p.parts)


def _scan() -> dict[str, tuple[list[int], list[int]]]:
    out: dict[str, tuple[list[int], list[int]]] = {}
    for f in _files():
        takes, opens = sqlite_use((ROOT / f).read_text(encoding="utf-8"))
        if takes or opens:
            out[f] = (takes, opens)
    return out


def problems(found: dict[str, tuple[list[int], list[int]]], operators: dict[str, str],
             borrowers: dict[str, str]) -> list[str]:
    out = []
    for f, (takes, opens) in sorted(found.items()):
        if sqlite_allowed(module_name(ROOT / f)) or f in operators:
            continue
        if opens:
            out.append(f"{f}:{opens[0]}: открывает базу сам — соединение даёт ядро агента "
                       "(или внеси в OPERATORS с причиной, если это оператор всей базы)")
        elif f not in borrowers:
            out.append(f"{f}:{takes[0]}: берёт sqlite3 — база только через ядро агента и хранилища "
                       "(или внеси в BORROWERS с причиной)")
    return out


def stale(found: dict[str, tuple[list[int], list[int]]], operators: dict[str, str],
          borrowers: dict[str, str]) -> list[str]:
    out = [f"{f}: sqlite3 больше не берёт — сними строку" for f in sorted({*operators, *borrowers}) if f not in found]
    out += [f"{f}: базу больше не открывает — перенеси в BORROWERS или сними строку"
            for f in sorted(operators) if f in found and not found[f][1]]
    out += [f"{f}: в обоих перечнях" for f in sorted(set(operators) & set(borrowers))]
    out += [f"{f}: строка не нужна — этому месту sqlite3 положен и так" for f in sorted({*operators, *borrowers})
            if sqlite_allowed(module_name(ROOT / f))]
    return out


def test_only_the_kernel_and_the_listed_operators_open_a_base():
    bad = problems(_scan(), OPERATORS, BORROWERS)
    assert not bad, "sqlite3 вне ядра агента:\n" + "\n".join(bad)


def test_the_lists_only_shrink():
    old = stale(_scan(), OPERATORS, BORROWERS)
    assert not old, "перечень sqlite3 устарел:\n" + "\n".join(old)


def test_every_line_says_why():
    assert all(len(why) >= 10 for why in {**OPERATORS, **BORROWERS}.values())


def test_the_walk_sees_the_kernel_opening_the_base():
    """Сторож не зелёный по пустоте: обход видит весь код, и ядро агента в нём базу открывает."""
    assert len(_files()) >= 1000
    kernel = _scan().get("awgbot/agent/kernel/db.py")
    assert kernel and kernel[1], "ядро агента базу не открывает — сторож смотрит не туда"


@pytest.mark.parametrize("code, takes, opens", [
    ("import sqlite3\n", True, False),
    ("import sqlite3\nsqlite3.connect('x')\n", True, True),
    ("import sqlite3 as sq\ncon = sq.connect('x')\n", True, True),
    ("from sqlite3 import connect\n", True, True),
    ("from sqlite3 import connect as c\nc('x')\n", True, True),
    ("from sqlite3 import IntegrityError\n", True, False),
    ("import sqlite3\nsqlite3.Connection('x')\n", True, True),
    ("from sqlite3 import dbapi2 as d\nd.connect('x')\n", True, True),
    ("import _sqlite3\n_sqlite3.connect('x')\n", True, True),
    ("def f():\n    import sqlite3\n    return sqlite3.connect(':memory:')\n", True, True),
    ("import sqlite3\ndef f(con: sqlite3.Connection) -> None:\n    con.execute('x')\n", True, False),
    ("# sqlite3.connect — только слово\nname = 'sqlite3'\nx.connect('y')\n", False, False),
])
def test_the_scan_sees_who_takes_sqlite_and_who_opens_a_base(code, takes, opens):
    t, o = sqlite_use(code)
    assert (bool(t), bool(o)) == (takes, opens), (code, t, o)


def test_the_guards_catch_newcomers_new_openers_and_stale_lines():
    """Сторож сторожа — на подставных находках: новый файл, заимствователь, открывший
    базу, и устаревшие строки."""
    ops = {"awgbot/agent/zzbak/plan.py": "оператор всей базы"}
    bor = {"awgbot/agent/zzdev/ops.py": "класс ошибки"}
    found = {
        "awgbot/agent/zzbak/plan.py": ([1], [5]),
        "awgbot/agent/zzdev/ops.py": ([1], []),
        "awgbot/agent/kernel/db.py": ([1], [9]),
        "awgbot/agent/zzdev/store.py": ([1], [2]),
    }
    assert problems(found, ops, bor) == [] and stale(found, ops, bor) == []
    assert problems({**found, "awgbot/agent/zz.py": ([3], [])}, ops, bor)
    assert problems({**found, "awgbot/agent/zzdev/jobs.py": ([3], [])}, ops, bor)
    assert problems({**found, "awgbot/agent/zzdev/ops.py": ([1], [7])}, ops, bor)
    assert stale({k: v for k, v in found.items() if "plan" not in k}, ops, bor)
    assert stale({**found, "awgbot/agent/zzbak/plan.py": ([1], [])}, ops, bor)
    assert stale(found, {**ops, "awgbot/agent/kernel/db.py": "ядро"}, bor)
    assert stale(found, ops, {**bor, **ops})
