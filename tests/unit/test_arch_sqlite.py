"""Сторож «базу открывает только ядро агента» — по всему коду.

Новые модули частей стережёт общий сторож границ (`tests/archkit.py`:
`sqlite3` — только ядро агента и хранилища). Здесь — весь код, включая прежний
слой и `tools/`:

- соединение с рабочей базой, его настройки и транзакции — у ядра агента
  (`awgbot/agent/kernel/`); хранилища модулей агента и бота берут `sqlite3`
  свободно, как и у общего сторожа;
- прежний слой `awgbot/infra/db/` до переезда берёт имена `sqlite3` (тип
  соединения, классы ошибок), но базу сам не открывает;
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

from pathlib import Path

import pytest

from tests.archkit import SQLITE_LEGACY_LAYER, _under, module_name, sqlite_allowed, sqlite_use

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]

# файл → зачем ему своё соединение
OPERATORS: dict[str, str] = {
    # резервная копия и восстановление: файл базы целиком
    "awgbot/agent/backups/_archive.py": "снимок базы в архив копии (backup API в отдельный файл; тело переехало как есть)",
    "awgbot/agent/backups/plan.py": "чтение базы копии и рабочей базы только на чтение — план восстановления (тело переехало как есть)",
    "awgbot/agent/backups/merge/__init__.py": "слияние копии с текущей базой — над файлом результата (тело переехало как есть)",
    "awgbot/agent/backups/merge/data.py": "слияние: перенос таблиц между файлами баз (тело переехало как есть)",
    "awgbot/agent/backups/merge/report.py": "слияние: итог по файлу результата (тело переехало как есть)",
    "awgbot/agent/backups/merge/reserve.py": "слияние: состояние пары из текущей базы в результат (тело переехало как есть)",
    "tools/restore_backup.py": "команда терминала: рабочая база только на чтение, сервис остановлен",
    "tools/gwjoined.py": "перенастройка шлюза без бота: признак подключения — база агента только на чтение",
    # резерв: реплика, база гостя, пакет
    "awgbot/agent/reserve/pair/compat.py": "проба схемы в базе в памяти — сверка пары (тело переехало как есть)",
    "awgbot/agent/reserve/guest/guest.py": "снимок базы гостя для возврата основе (тело переехало как есть)",
    "awgbot/agent/reserve/package/merge_ops.py": "слияние базы гостя с базой основы — над файлами (тело переехало как есть)",
    "awgbot/util/rsvjrn/opener.py": "процесс открытия резерва: реплика до старта гостя, без слоя базы",
    "awgbot/util/rsvpkg/bot.py": "пакет переезда: копия базы и её очистка в отдельном файле",
    # старт
    "awgbot/runtime/preflight.py": "самопроверка на старте: база открывается и цела — до слоя базы",
}

# файл → какие имена sqlite3 ему нужны без своего соединения
BORROWERS: dict[str, str] = {
    "awgbot/bot/middleware.py": "класс ошибки: отказ записи журнала резерва",
    "awgbot/domain/migration/start.py": "класс ошибки: отказ уникальности двойника",
    "awgbot/domain/services/agentports_devices.py": "класс ошибки: запись устройства не принята базой",
    # журнал резерва работает на соединении, которое ему дали
    "awgbot/util/rsvjrn/__init__.py": "класс ошибки: «нет такой таблицы или функции»",
    "awgbot/util/rsvjrn/admit.py": "тип соединения",
    "awgbot/util/rsvjrn/apply.py": "тип соединения и классы ошибок применения событий",
    "awgbot/util/rsvjrn/counts.py": "тип соединения",
    "awgbot/util/rsvjrn/rebase.py": "тип соединения, фабрика строк и класс ошибки",
    "awgbot/util/rsvjrn/triggers.py": "тип соединения и класс ошибки постановки триггеров",
}


def _free(module: str) -> bool:
    """Ядро агента и хранилища: `sqlite3` целиком."""
    return sqlite_allowed(module)


def _scan() -> dict[str, tuple[list[int], list[int]]]:
    out: dict[str, tuple[list[int], list[int]]] = {}
    files = list((ROOT / "awgbot").rglob("*.py")) + list((ROOT / "tools").rglob("*.py"))
    for path in sorted(p for p in files if "__pycache__" not in p.parts):
        takes, opens = sqlite_use(path.read_text(encoding="utf-8"))
        if takes or opens:
            out[path.relative_to(ROOT).as_posix()] = (takes, opens)
    return out


def problems(found: dict[str, tuple[list[int], list[int]]], operators: dict[str, str],
             borrowers: dict[str, str]) -> list[str]:
    out = []
    for f, (takes, opens) in sorted(found.items()):
        module = module_name(ROOT / f)
        if _free(module) or f in operators:
            continue
        if opens:
            out.append(f"{f}:{opens[0]}: открывает базу сам — соединение даёт ядро агента "
                       "(или внеси в OPERATORS с причиной, если это оператор всей базы)")
        elif not _under(module, SQLITE_LEGACY_LAYER) and f not in borrowers:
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
            if _free(module_name(ROOT / f)) or (f in borrowers and _under(module_name(ROOT / f), SQLITE_LEGACY_LAYER))]
    return out


def test_only_the_kernel_and_the_listed_operators_open_a_base():
    bad = problems(_scan(), OPERATORS, BORROWERS)
    assert not bad, "sqlite3 вне ядра агента:\n" + "\n".join(bad)


def test_the_lists_only_shrink():
    old = stale(_scan(), OPERATORS, BORROWERS)
    assert not old, "перечень sqlite3 устарел:\n" + "\n".join(old)


def test_every_line_says_why():
    assert all(len(why) >= 10 for why in {**OPERATORS, **BORROWERS}.values())


def test_the_legacy_layer_takes_names_but_does_not_open_a_base():
    """Соединение прежнего слоя — соединение ядра: своего у него больше нет."""
    found = _scan()
    layer = {f: v for f, v in found.items() if _under(module_name(ROOT / f), SQLITE_LEGACY_LAYER)}
    assert layer, "прежний слой sqlite3 не берёт — правило о нём пора снять"
    assert not {f: opens for f, (_t, opens) in layer.items() if opens}
    kernel = found.get("awgbot/agent/kernel/db.py")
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
    """Сторож сторожа — на подставных находках: новый файл, прежний слой с
    своим соединением, заимствователь, открывший базу, и устаревшие строки."""
    ops = {"awgbot/domain/backup/plan.py": "оператор всей базы"}
    bor = {"awgbot/domain/services/devices.py": "класс ошибки"}
    found = {
        "awgbot/domain/backup/plan.py": ([1], [5]),
        "awgbot/domain/services/devices.py": ([1], []),
        "awgbot/agent/kernel/db.py": ([1], [9]),
        "awgbot/agent/zzdev/store.py": ([1], [2]),
        "awgbot/infra/db/core.py": ([1], []),
    }
    assert problems(found, ops, bor) == [] and stale(found, ops, bor) == []
    assert problems({**found, "awgbot/domain/zz.py": ([3], [])}, ops, bor)
    assert problems({**found, "awgbot/agent/zzdev/jobs.py": ([3], [])}, ops, bor)
    assert problems({**found, "awgbot/infra/db/core.py": ([1], [7])}, ops, bor)
    assert problems({**found, "awgbot/domain/services/devices.py": ([1], [7])}, ops, bor)
    assert stale({k: v for k, v in found.items() if "plan" not in k}, ops, bor)
    assert stale({**found, "awgbot/domain/backup/plan.py": ([1], [])}, ops, bor)
    assert stale(found, ops, {**bor, "awgbot/infra/db/core.py": "тип соединения"})
    assert stale(found, {**ops, "awgbot/agent/kernel/db.py": "ядро"}, bor)
    assert stale(found, ops, {**bor, **ops})
