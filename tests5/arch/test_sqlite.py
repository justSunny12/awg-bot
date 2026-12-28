"""Сторож «базу агента открывает только ядро; своя база бота — только её хранилище» — по всему коду
`awgbot/` и `tools/`.

- соединение с рабочей базой, его настройки и транзакции — у ядра агента
  (`awgbot/agent/kernel/`); хранилища модулей агента берут `sqlite3` свободно;
- у программы переноса базу 4.2.0 читает один файл (`awgbot/upgrade42/source/db.py`), новую кладёт один
  (`awgbot/upgrade42/move/db.py`, схема — `target.py`);
- у бота своя база (живое меню, история меню, служебные отметки): её открывает только пакет
  `awgbot/bot/store/`, в базу агента бот ходит API агента;
- сам открывает базу только закрытый перечень `OPERATORS` — операторы всей
  базы: работают с файлом целиком (копия, слияние, реплика) или с чужим файлом,
  мимо соединения процесса;
- имена `sqlite3` без открытия базы вне ядра и хранилищ — тоже нарушение.

Перечень закрыт в обе стороны: новый файл с `sqlite3` — провал; оператор,
переставший открывать базу, — тоже провал: строку пора снять, перечень обязан сужаться.

Цена ошибки: второе соединение с рабочей базой живёт без запретов записи,
которые ядро ставит на каждое своё, без его ожидания замка и мимо подписчиков
коммита — правка проходит, а кэши и такты о ней не знают.
"""
from __future__ import annotations

import functools

import pytest

from tests5.kit.arch import ROOT, module_name, sqlite_allowed, sqlite_use

# файл → зачем ему своё соединение
OPERATORS: dict[str, str] = {}


def _files() -> list[str]:
    files = list((ROOT / "awgbot").rglob("*.py")) + list((ROOT / "tools").rglob("*.py"))
    return sorted(p.relative_to(ROOT).as_posix() for p in files if "__pycache__" not in p.parts)


@functools.cache
def _scan() -> dict[str, tuple[list[int], list[int]]]:
    """Кто берёт `sqlite3` и кто открывает базу — один обход на процесс прогона (спрашивают четыре проверки, ответ
    только читают). Пустой обход — провал здесь."""
    out: dict[str, tuple[list[int], list[int]]] = {}
    files = _files()
    assert files, "обход не видит ни одного файла — сторож смотрит не туда"
    for f in files:
        takes, opens = sqlite_use((ROOT / f).read_text(encoding="utf-8"))
        if takes or opens:
            out[f] = (takes, opens)
    return out


def problems(found: dict[str, tuple[list[int], list[int]]], operators: dict[str, str]) -> list[str]:
    out = []
    for f, (takes, opens) in sorted(found.items()):
        if sqlite_allowed(module_name(ROOT / f)) or f in operators:
            continue
        if opens:
            out.append(f"{f}:{opens[0]}: открывает базу сам — соединение даёт ядро агента "
                       "(или внеси в OPERATORS с причиной, если это оператор всей базы)")
        else:
            out.append(f"{f}:{takes[0]}: берёт sqlite3 — база только через ядро агента и хранилища")
    return out


def stale(found: dict[str, tuple[list[int], list[int]]], operators: dict[str, str]) -> list[str]:
    out = [f"{f}: sqlite3 больше не берёт — сними строку" for f in sorted(operators) if f not in found]
    out += [f"{f}: базу больше не открывает — сними строку"
            for f in sorted(operators) if f in found and not found[f][1]]
    out += [f"{f}: строка не нужна — этому месту sqlite3 положен и так" for f in sorted(operators)
            if sqlite_allowed(module_name(ROOT / f))]
    return out


def test_only_the_kernel_and_the_listed_operators_open_a_base():
    bad = problems(_scan(), OPERATORS)
    assert not bad, "sqlite3 вне ядра агента:\n" + "\n".join(bad)


def test_the_operators_list_only_shrinks():
    old = stale(_scan(), OPERATORS)
    assert not old, "перечень sqlite3 устарел:\n" + "\n".join(old)


def test_every_line_says_why():
    assert all(len(why) >= 10 for why in OPERATORS.values())


def test_the_walk_sees_the_kernel_opening_the_base():
    """Сторож не зелёный по пустоте: обход видит весь код, и ядро агента в нём базу открывает."""
    assert len(_files()) >= 800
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
    """Сторож сторожа — на подставных находках: новый файл, имена sqlite3 без открытия базы,
    открывший базу и устаревшие строки."""
    ops = {"awgbot/agent/zzbak/plan.py": "оператор всей базы"}
    found = {
        "awgbot/agent/zzbak/plan.py": ([1], [5]),
        "awgbot/agent/kernel/db.py": ([1], [9]),
        "awgbot/agent/zzdev/store.py": ([1], [2]),
    }
    assert problems(found, ops) == [] and stale(found, ops) == []
    assert problems({**found, "awgbot/agent/zz.py": ([3], [])}, ops)
    assert problems({**found, "awgbot/agent/zzdev/ops.py": ([1], [])}, ops), "имена sqlite3 без базы — тоже нарушение"
    assert problems({**found, "awgbot/agent/zzdev/ops.py": ([1], [7])}, ops)
    assert stale({k: v for k, v in found.items() if "plan" not in k}, ops)
    assert stale({**found, "awgbot/agent/zzbak/plan.py": ([1], [])}, ops)
    assert stale(found, {**ops, "awgbot/agent/kernel/db.py": "ядро"})


def test_the_migration_program_opens_the_old_base_in_one_file():
    """Программа переноса с 4.2.0 открывает базу одним файлом: прочие её модули `sqlite3` не берут."""
    found = {"awgbot/upgrade42/source/db.py": ([1], [4])}
    assert problems(found, OPERATORS) == []
    for other in ("awgbot/upgrade42/check.py", "awgbot/upgrade42/source/db2.py", "awgbot/upgrade42/rules/db.py"):
        assert problems({**found, other: ([1], [])}, OPERATORS), other
    assert "awgbot/upgrade42/source/db.py" in _scan(), "базу 4.2.0 читает не этот файл — сторож смотрит не туда"


def test_the_bot_opens_only_its_own_base_in_its_store():
    """Своя база бота — только в пакете `bot/store`: прочие файлы бота с `sqlite3` — нарушение."""
    found = {"awgbot/bot/store/db.py": ([1], [4]), "awgbot/bot/store/menus.py": ([1], [])}
    assert problems(found, OPERATORS) == []
    assert problems({**found, "awgbot/bot/show.py": ([1], [])}, OPERATORS)
    assert problems({**found, "awgbot/bot/zzstore.py": ([1], [3])}, OPERATORS), "похожее имя — не хранилище"
    assert problems({**found, "awgbot/agent/zzbot/store.py": ([1], [3])}, OPERATORS) == [], "хранилище агента — как прежде"
