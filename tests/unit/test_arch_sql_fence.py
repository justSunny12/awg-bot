"""Unit: забор SQL по реестру владения — таблица с владельцем стоит в запросе только у
владельца и у названных в `reads`, а колонки идентичности — только у тех, кто вправе
читать таблицы идентичности.

Таблицу пишет её владелец по реестру (`awgbot/proto/owners.toml`): у него правила, что
считать изменением, что пишется в историю и что едет журналом пары. Запрос к такой
таблице из переходника, экрана, такта или слоя базы мимо хранилища модуля — второй
писатель, на которого эти правила не действуют (предел профиля без снимка в истории
квоты, отметка без журнала пары); чтение мимо — место, которое не заметит смену
хранения.

Законные места запроса с таблицей реестра:
- хранилища модулей агента (`store.py` и пакет `store/`; кто из них какую таблицу вправе
  трогать — сторож хранилищ `test_arch_store.py` по тому же реестру);
- ядро агента — его собственные таблицы (журнал действий, исходы): ядро — не модуль с
  хранилищем;
- закрытый перечень зон с причиной (`ZONES`): операторы всей базы (слияние копий, план
  восстановления, пакет реплики, сверка расхода), шаги и описания схемы, таблицы бота до
  его хранилища; слой базы (`awgbot/infra/db/`) в зоны не входит — только файлы таблиц
  бота и описание схемы поимённо;
- закрытый перечень исключений `(файл, таблица)` с причиной.

Колонки идентичности (аккаунт Telegram профиля и его имя, коды приглашения и передачи,
администратор второго сервера прежней схемы) в SQL стоят у хранилищ модулей, которым
реестр открывает таблицы идентичности (владелец и `reads`), в описании схемы и шаге
схемы 1, в помощнике тестов `tests/identkit.py` и в закрытом перечне исключений.

Что ловится: строковый литерал `.py` (с неявной склейкой и постоянными частями
f-строки; описания — нет): таблица — по месту в запросе (`tests/sqlscan.py`, и в куске
запроса без слова SQL), колонка — целым словом в литерале со словом SQL. Запрос,
собранный из частей без этих слов, и имя таблицы подстановкой забор не видит. Тесты —
вне забора таблиц (колонки идентичности в них — под забором). Перечни закрыты в обе
стороны: зона или исключение, которым больше нечего прикрывать, — красные.
"""
from __future__ import annotations

import pathlib
import re

import pytest

from awgbot.proto import owners
from tests import sqlscan

pytestmark = pytest.mark.unit

REPO = pathlib.Path(__file__).resolve().parents[2]
SELF = pathlib.Path(__file__).resolve().relative_to(REPO).as_posix()
ROOTS = ("awgbot", "tools")
ID_ROOTS = ("awgbot", "tools", "tests")
KERNEL = "agent.kernel"
IDENTITY = "agent.identity"

_OPERATOR = "оператор всей базы: "
# путь (файл или каталог с «/» на конце) → почему запросы к таблицам реестра здесь законны
ZONES = {
    "awgbot/agent/kernel/steps/": "шаги схемы: переносят строки баз прежних выпусков",
    "awgbot/agent/kernel/tables.py": "описания таблиц ядра, идентичности и моментов журнала: одни для свежей "
                                     "базы и для шага перехода",
    "awgbot/infra/db/schema/ddl.py": "описание схемы прежнего слоя одним скриптом: его исполняют создание "
                                     "свежей базы и шаг схемы на старте службы, порядок операторов дословный",
    "awgbot/agent/backups/merge/": _OPERATOR + "слияние копий — таблицы целиком и правила колонок",
    "awgbot/agent/backups/plan.py": _OPERATOR + "план восстановления читает файл копии и текущую базу",
    "awgbot/agent/reserve/package/merge_ops.py": _OPERATOR + "сверка расхода через резерв по файлам реплики "
                                                             "и снимка",
    "awgbot/agent/reserve/package/bot.py": _OPERATOR + "пакет реплики — копия базы и её очистка целиком",
    "awgbot/infra/db/nav.py": "таблицы бота: навигация чата лежит в общей базе до хранилища бота",
}

# (файл, таблица) → почему литерал с ней здесь оставлен
EXCEPTIONS: dict[tuple[str, str], str] = {
    ("awgbot/agent/reserve/journal/tail.py", "jrn_meta"):
        "тело переноса хвоста, перенесённое как есть: эпоха журнала в транзакции перебазирования — "
        "модуль-владелец, но не его хранилище",
}

# ── колонки идентичности ─────────────────────────────────────────────────────

COLUMNS = ("tg_id", "tg_name", "tg_name_at", "tg_username", "invite_code", "friend_code", "friend_status",
           "peer_admin_id")
_COL = re.compile(r"\b(" + "|".join(COLUMNS) + r")\b")
_SQL_WORD = re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE|WHERE|FROM|JOIN|VALUES|SET|ORDER\s+BY|ALTER|CREATE|DROP)\b",
                       re.I)

ID_ZONES = {
    "awgbot/infra/db/schema/ddl.py": "описание схемы: колонка состояния передачи в истории эпизодов передачи",
    "awgbot/agent/kernel/steps/s001/": "шаг схемы 1: читает прежние колонки базы 4.2 и переносит их в идентичность",
    "tests/identkit.py": "помощник тестов — слой идентичности для тестов",
    SELF: "сам сторож: образцы находок",
}

_BEFORE_STEP = "правит базу 4.2.0 до шага схемы — случаи сверх наборов, колонки там прежние"

ID_EXCEPTIONS = {
    ("tests/fixtures/db420/build.py", "tg_id"): "строит базы 4.2.0 — вход шага схемы, колонки там прежние",
    ("tests/fixtures/db420/build.py", "invite_code"): "строит базы 4.2.0 — вход шага схемы, колонки там прежние",
    ("tests/fixtures/db420/build.py", "friend_code"): "строит базы 4.2.0 — вход шага схемы, колонки там прежние",
    ("tests/unit/test_db420_fixtures.py", "tg_id"): "сверяет базы 4.2.0 с манифестами — схема их прежняя",
    ("tests/unit/test_db420_fixtures.py", "tg_username"): "сверяет базы 4.2.0 с манифестами — схема их прежняя",
    ("tests/unit/test_db420_fixtures.py", "invite_code"): "сверяет базы 4.2.0 с манифестами — схема их прежняя",
    ("tests/unit/test_db420_fixtures.py", "friend_code"): "сверяет базы 4.2.0 с манифестами — схема их прежняя",
    ("tests/unit/test_db420_fixtures.py", "peer_admin_id"): "сверяет базы 4.2.0 с манифестами — схема их прежняя",
    ("tests/integration/test_migrate_420_identity.py", "tg_id"): _BEFORE_STEP,
    ("tests/integration/test_migrate_420_identity.py", "invite_code"): _BEFORE_STEP,
    ("tests/integration/test_migrate_420_identity.py", "friend_code"): _BEFORE_STEP,
    ("tests/integration/test_migrate_420_identity.py", "friend_status"): _BEFORE_STEP,
    ("tests/integration/test_migrate_420_identity.py", "peer_admin_id"): _BEFORE_STEP,
}


# ── разбор ───────────────────────────────────────────────────────────────────

def fenced(reg: owners.Registry | None = None) -> dict[str, str]:
    """Таблица базы или состояния → её владелец: все записи реестра с владельцем в агенте или в боте."""
    reg = owners.load() if reg is None else reg
    return {r.name: r.owner for r in reg.records if r.kind in ("db", "state") and r.part in ("agent", "bot")}


def module_of(rel: str) -> str:
    """Модуль файла именем реестра: `awgbot/agent/devices/store.py` → `agent.devices.store`."""
    bits = list(pathlib.PurePosixPath(rel).with_suffix("").parts)
    if bits and bits[-1] == "__init__":
        bits.pop()
    return ".".join(bits[1:]) if bits[:1] == ["awgbot"] else ".".join(bits)


def module_store(rel: str) -> bool:
    """Хранилище модуля агента: `store.py` или пакет `store/`; ядро — не модуль."""
    bits = pathlib.PurePosixPath(rel).with_suffix("").parts
    return bits[:2] == ("awgbot", "agent") and len(bits) > 3 and bits[2] != "kernel" and "store" in bits[3:]


def _within(module: str, owner: str) -> bool:
    return module == owner or module.startswith(owner + ".")


def _zone_of(rel: str, zones: dict[str, str]) -> str | None:
    return next((z for z in zones if rel == z or (z.endswith("/") and rel.startswith(z))), None)


def hits(code: str, names: frozenset[str] | set[str]) -> list[tuple[int, str]]:
    """(строка, таблица) каждого литерала, где таблица из `names` стоит на месте таблицы."""
    out = []
    for line, text in sqlscan.literals(code):
        written, read = sqlscan.tables(text, need_sql=False)
        out.extend((line, t) for t in sorted((written | read) & set(names)))
    return out


def column_hits(code: str) -> list[tuple[int, str]]:
    """(строка, колонка) каждого литерала со словом SQL и колонкой идентичности целым словом."""
    out = []
    for line, text in sqlscan.literals(code):
        if _SQL_WORD.search(text):
            out.extend((line, c) for c in sorted(set(_COL.findall(text))))
    return out


def _scan(roots: tuple[str, ...], find) -> dict[tuple[str, str], list[int]]:
    found: dict[tuple[str, str], list[int]] = {}
    for root in roots:
        for path in sorted((REPO / root).rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            rel = path.relative_to(REPO).as_posix()
            for line, name in find(path.read_text(encoding="utf-8")):
                found.setdefault((rel, name), []).append(line)
    return found


def scan_tables(reg: owners.Registry | None = None) -> dict[tuple[str, str], list[int]]:
    names = frozenset(fenced(reg))
    return _scan(ROOTS, lambda code: hits(code, names))


def scan_columns() -> dict[tuple[str, str], list[int]]:
    return _scan(ID_ROOTS, column_hits)


def _allowed(rel: str, table: str, owner_of: dict[str, str]) -> bool:
    """Место законно по правилу, без перечней: хранилище модуля (его сверяет сторож хранилищ),
    своё ядро у таблиц ядра."""
    if module_store(rel):
        return True
    return owner_of.get(table) == KERNEL and _within(module_of(rel), KERNEL)


def problems(found: dict[tuple[str, str], list[int]], zones: dict[str, str], exceptions: dict,
             owner_of: dict[str, str]) -> list[str]:
    return [f"{f}:{lines[0]}: таблица {t} (владелец {owner_of.get(t, '?')}) в SQL мимо хранилища владельца — "
            "спроси его хранилище (или внеси в EXCEPTIONS с причиной)"
            for (f, t), lines in sorted(found.items())
            if not _allowed(f, t, owner_of) and _zone_of(f, zones) is None and (f, t) not in exceptions]


def stale(found: dict[tuple[str, str], list[int]], zones: dict[str, str], exceptions: dict,
          owner_of: dict[str, str]) -> list[str]:
    out = [f"{f}: таблица {t} в SQL больше не встречается — сними строку"
           for (f, t) in sorted(exceptions) if (f, t) not in found]
    out += [f"{f}: в зоне {_zone_of(f, zones)} — исключение не нужно" for (f, _t) in sorted(exceptions)
            if _zone_of(f, zones)]
    out += [f"{f}: место законно и так — исключение не нужно" for (f, t) in sorted(exceptions)
            if _allowed(f, t, owner_of)]
    used = {_zone_of(f, zones) for (f, t) in found if not _allowed(f, t, owner_of)}
    out += [f"зона {z}: запросов к таблицам реестра там больше нет — сними её" for z in zones if z not in used]
    return out


def id_readers(reg: owners.Registry | None = None) -> tuple[str, ...]:
    """Модули, которым реестр открывает таблицы идентичности: владелец и названные в `reads`."""
    reg = owners.load() if reg is None else reg
    out = {IDENTITY}
    for r in reg.records:
        if r.kind == "db" and r.owner == IDENTITY:
            out.update(r.reads)
    return tuple(sorted(out))


def _column_ok(rel: str, readers: tuple[str, ...]) -> bool:
    return module_store(rel) and any(_within(module_of(rel), m) for m in readers)


def column_problems(found: dict[tuple[str, str], list[int]], zones: dict[str, str], exceptions: dict,
                    readers: tuple[str, ...]) -> list[str]:
    return [f"{f}:{lines[0]}: колонка {col} в SQL — спроси хранилище модуля, которому открыта идентичность "
            "(в тесте — `tests/identkit.py`), или внеси в ID_EXCEPTIONS с причиной"
            for (f, col), lines in sorted(found.items())
            if not _column_ok(f, readers) and _zone_of(f, zones) is None and (f, col) not in exceptions]


def column_stale(found: dict[tuple[str, str], list[int]], zones: dict[str, str], exceptions: dict,
                 readers: tuple[str, ...]) -> list[str]:
    out = [f"{f}: колонка {col} в SQL больше не встречается — сними строку"
           for (f, col) in sorted(exceptions) if (f, col) not in found]
    out += [f"{f}: в зоне {_zone_of(f, zones)} — исключение не нужно" for (f, _c) in sorted(exceptions)
            if _zone_of(f, zones)]
    out += [f"{f}: хранилище читателя идентичности — исключение не нужно" for (f, _c) in sorted(exceptions)
            if _column_ok(f, readers)]
    used = {_zone_of(f, zones) for (f, _c) in found}
    out += [f"зона {z}: колонок идентичности там больше нет — сними её" for z in zones if z not in used]
    return out


# ── сторож: таблицы ──────────────────────────────────────────────────────────

def test_registry_tables_stay_in_owner_stores_and_named_places():
    owner_of = fenced()
    bad = problems(scan_tables(), ZONES, EXCEPTIONS, owner_of)
    assert not bad, "таблицы реестра в SQL мимо хранилища владельца:\n" + "\n".join(bad)


def test_the_zones_and_exceptions_only_shrink():
    owner_of = fenced()
    old = stale(scan_tables(), ZONES, EXCEPTIONS, owner_of)
    assert not old, "перечень зон или исключений устарел:\n" + "\n".join(old)
    assert len(ZONES) <= 8 and len(EXCEPTIONS) <= 1, "перечни забора — только вниз"


def test_the_database_layer_is_not_a_zone():
    """Слой базы — переходник к хранилищам: зоной в нём может быть только файл таблиц бота
    или описание схемы, поимённо, а не каталог целиком."""
    layer = [z for z in ZONES if z.startswith("awgbot/infra/db/")]
    assert layer == ["awgbot/infra/db/schema/ddl.py", "awgbot/infra/db/nav.py"], layer


def test_every_line_says_why_and_every_zone_exists():
    assert all(len(why) >= 10 for why in {**ZONES, **EXCEPTIONS, **ID_ZONES, **ID_EXCEPTIONS}.values())
    missing = [z for z in (*ZONES, *ID_ZONES) if not (REPO / z).exists()]
    assert not missing, f"зоны нет в дереве — сторож смотрит не туда: {missing}"


def test_the_fence_covers_every_owned_table():
    """Под забором — каждая таблица базы и состояния с владельцем в агенте или боте: таблица,
    выпавшая из перечня, молча вышла бы из-под забора."""
    reg = owners.load()
    names = fenced(reg)
    assert {r.name for r in reg.records if r.kind in ("db", "state")} == set(names)
    assert {"clients", "devices", "gateways", "claims", "jrn_meta", "action_log", "ui_state", "st_mail"} <= set(names)


# ── сторож: колонки идентичности ─────────────────────────────────────────────

def test_identity_columns_stay_with_identity_readers():
    bad = column_problems(scan_columns(), ID_ZONES, ID_EXCEPTIONS, id_readers())
    assert not bad, "колонки идентичности вне её читателей:\n" + "\n".join(bad)


def test_the_identity_zones_and_exceptions_only_shrink():
    old = column_stale(scan_columns(), ID_ZONES, ID_EXCEPTIONS, id_readers())
    assert not old, "перечень колонок идентичности устарел:\n" + "\n".join(old)


def test_identity_readers_come_from_the_registry():
    readers = id_readers()
    assert IDENTITY in readers and "agent.users" in readers and "agent.devices" in readers
    assert all(r.startswith(("agent.", "bot")) for r in readers)


# ── сторож сторожа ───────────────────────────────────────────────────────────

_T = frozenset({"client_quota", "clients", "st_mail", "client_pause", "devices"})


@pytest.mark.parametrize("code, want", [
    ('con.execute("SELECT traffic_limit FROM client_quota WHERE client_id = ?", (1,))\n', ["client_quota"]),
    ('q = ("SELECT id "\n     "FROM clients WHERE id = ?")\n', ["clients"]),
    ('q = f"UPDATE client_pause SET pause_mode = ? WHERE client_id = {cid}"\n', ["client_pause"]),
    ('q = "insert or ignore into client_pause (client_id) values (?)"\n', ["client_pause"]),
    ('q = "DELETE FROM st_mail WHERE key = ?"\n', ["st_mail"]),
    ('q = "SELECT d.id FROM devices d JOIN clients c ON c.id = d.client_id"\n', ["clients", "devices"]),
    ('q = "ALTER TABLE client_quota ADD COLUMN x"\n', ["client_quota"]),
    ('q = " c JOIN client_quota q ON q.client_id = c.id"\n', ["client_quota"]),
    ('q = "SELECT * FROM main.devices"\n', ["devices"]),
    ('q = "SELECT id FROM clients_v WHERE id = ?"\n', []),
    ('q = "SELECT client_quota FROM other"\n', []),
    ('q = f"UPDATE {table} SET a = ?"\n', []),
    ('q = "AFTER UPDATE OF clients ON other"\n', []),
    ('row = {"client_quota": 5}\n', []),
    ('# SELECT * FROM clients — слово в комментарии\nx = 1\n', []),
    ('def f():\n    """Читает: SELECT * FROM client_quota."""\n', []),
    ('msg = "clients from the pool"\n', []),
])
def test_the_scan_sees_table_places_and_not_mentions(code, want):
    assert [t for _l, t in hits(code, _T)] == want, code


@pytest.mark.parametrize("code, want", [
    ('con.execute("SELECT id FROM clients WHERE tg_id = ?", (1,))\n', ["tg_id"]),
    ('q = ("SELECT id FROM clients "\n     "WHERE invite_code = ?")\n', ["invite_code"]),
    ('q = f"UPDATE clients SET tg_username = ? WHERE id = {cid}"\n', ["tg_username"]),
    ('q = "select friend_code from device_friend"\n', ["friend_code"]),
    ('q = "ALTER TABLE clients DROP COLUMN tg_name"\n', ["tg_name"]),
    ('q = "SELECT tg_name_at, peer_admin_id FROM x"\n', ["peer_admin_id", "tg_name_at"]),
    ('if client.tg_id == admin:\n    pass\n', []),
    ('x = getattr(c, "tg_id", 0)\n', []),
    ('row = {"tg_id": 5}\n', []),
    ('# SELECT tg_id FROM clients — слово в комментарии\nx = 1\n', []),
    ('def f():\n    """Ищет профиль: SELECT по tg_id."""\n', []),
    ('msg = "tg_id профиля сменился"\n', []),
    ('q = "SELECT friend_tg_id, holder_tg_id FROM v"\n', []),
])
def test_the_scan_sees_identity_columns_in_sql_and_not_model_fields(code, want):
    assert [c for _l, c in column_hits(code)] == want, code


def test_a_planted_query_outside_a_store_fails_the_fence():
    """Подложенный запрос к таблице реестра вне хранилища роняет забор; тот же в хранилище
    модуля, в зоне и под исключением — нет; таблица ядра в ядре законна, чужая в ядре — нет."""
    owner_of = {"clients": "agent.users", "client_quota": "agent.traffic", "action_log": KERNEL}
    exc = {("awgbot/bot/x.py", "clients"): "образец исключения"}
    zones = {"awgbot/agent/backups/merge/": "образец зоны"}
    found = {("awgbot/bot/x.py", "clients"): [3], ("awgbot/agent/backups/merge/data.py", "clients"): [5],
             ("awgbot/agent/users/store.py", "clients"): [1], ("awgbot/agent/kernel/actlog.py", "action_log"): [2]}
    assert problems(found, zones, exc, owner_of) == [] and stale(found, zones, exc, owner_of) == []
    planted = ("awgbot/infra/db/clients.py", "client_quota")
    assert problems({**found, planted: [7]}, zones, exc, owner_of) == [
        "awgbot/infra/db/clients.py:7: таблица client_quota (владелец agent.traffic) в SQL мимо хранилища "
        "владельца — спроси его хранилище (или внеси в EXCEPTIONS с причиной)"]
    assert problems({**found, ("awgbot/domain/services/agentports_x.py", "client_quota"): [7]}, zones, exc, owner_of)
    assert problems({**found, ("awgbot/bot/x.py", "client_quota"): [9]}, zones, exc, owner_of), \
        "исключение — по таблице, не по файлу"
    assert problems({**found, ("awgbot/agent/kernel/store.py", "clients"): [1]}, zones, exc, owner_of), \
        "ядро — не хранилище модуля, чужая таблица в нём — находка"
    assert problems({**found, ("awgbot/agent/users/ops.py", "clients"): [1]}, zones, exc, owner_of), \
        "модуль-владелец, но не его хранилище"
    assert stale({k: v for k, v in found.items() if k[0] != "awgbot/bot/x.py"}, zones, exc, owner_of)
    assert stale(found, zones, {**exc, ("awgbot/agent/backups/merge/data.py", "clients"): "в зоне"}, owner_of)
    assert stale(found, zones, {**exc, ("awgbot/agent/users/store.py", "clients"): "хранилище"}, owner_of)
    assert any("зона" in s for s in stale({k: v for k, v in found.items() if "merge" not in k[0]},
                                          zones, exc, owner_of)), "зона без запросов"


def test_a_planted_identity_column_outside_its_readers_fails_the_fence():
    readers = ("agent.devices", IDENTITY)
    exc = {("tests/unit/test_x.py", "tg_id"): "образец исключения"}
    zones = {"tests/identkit.py": "образец зоны"}
    found = {("tests/unit/test_x.py", "tg_id"): [3], ("tests/identkit.py", "tg_id"): [1],
             ("awgbot/agent/devices/store.py", "tg_id"): [4]}
    assert column_problems(found, zones, exc, readers) == [] and column_stale(found, zones, exc, readers) == []
    assert column_problems({**found, ("awgbot/infra/db/clients.py", "tg_id"): [7]}, zones, exc, readers), \
        "слой базы колонок идентичности больше не знает"
    assert column_problems({**found, ("awgbot/agent/traffic/store.py", "tg_id"): [7]}, zones, exc, readers), \
        "хранилище модуля, которому идентичность не открыта"
    assert column_problems({**found, ("awgbot/agent/devices/ops.py", "tg_id"): [7]}, zones, exc, readers), \
        "читатель, но не его хранилище"
    assert column_problems({**found, ("tests/unit/test_x.py", "tg_name"): [9]}, zones, exc, readers), \
        "исключение — по колонке, не по файлу"
    assert column_stale({k: v for k, v in found.items() if k[0] != "tests/unit/test_x.py"}, zones, exc, readers)
    assert column_stale(found, zones, {**exc, ("awgbot/agent/devices/store.py", "tg_id"): "читатель"}, readers)


def test_module_names_match_the_registry():
    assert module_of("awgbot/agent/devices/store.py") == "agent.devices.store"
    assert module_of("awgbot/agent/reserve/journal/store/__init__.py") == "agent.reserve.journal.store"
    assert module_store("awgbot/agent/reserve/journal/store/jrn.py")
    assert not module_store("awgbot/agent/kernel/store.py") and not module_store("awgbot/infra/db/store.py")
