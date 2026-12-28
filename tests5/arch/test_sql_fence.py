"""Забор SQL по реестру владения: таблица с владельцем стоит в запросе только у владельца
и у названных в `reads`, а колонки идентичности — только у тех, кто вправе читать таблицы
идентичности.

Таблицу пишет её владелец по реестру (`awgbot/proto/owners.toml`): у него правила, что
считать изменением, что пишется в историю. Запрос к такой
таблице из экрана, такта или чужого модуля мимо хранилища модуля — второй писатель, на
которого эти правила не действуют (предел профиля без снимка в истории квоты, отметка мимо
правил владельца); чтение мимо — место, которое не заметит смену хранения.

Законные места запроса с таблицей реестра:
- хранилища модулей агента (`store.py` и пакет `store/`; кто из них какую таблицу вправе
  трогать — сторож хранилищ `test_store.py` по тому же реестру);
- ядро агента — его собственные таблицы (журнал действий, исходы): ядро — не модуль с
  хранилищем;
- закрытый перечень зон с причиной (`ZONES`): операторы всей базы (слияние копий, план
  восстановления, сверка расхода);
- закрытый перечень исключений `(файл, таблица)` с причиной.

У бота своя база (`ui.db`, вся — его запись реестра): SQL в коде бота стоит только в его хранилище
`awgbot/bot/store/` — любой запрос, не только к таблицам реестра; таблица реестра агента в хранилище
бота — находка по общему правилу (хранилище бота — не хранилище её владельца).

Колонки идентичности (аккаунт Telegram профиля и его имя, коды приглашения и передачи)
в SQL стоят у хранилищ модулей, которым реестр открывает таблицы идентичности (владелец и
`reads`), и в закрытых перечнях зон и исключений.

Что ловится: строковый литерал `.py` (с неявной склейкой и постоянными частями
f-строки; описания — нет): таблица — по месту в запросе (`tests5/kit/arch/sqlscan.py`, и
в куске запроса без слова SQL), колонка — целым словом в литерале со словом SQL. Запрос,
собранный из частей без этих слов, и имя таблицы подстановкой забор не видит. Тесты — вне
забора таблиц (колонки идентичности в них — под забором). Перечни закрыты в обе стороны:
зона или исключение, которым больше нечего прикрывать, — красные.
"""
from __future__ import annotations

import functools
import pathlib
import re
from collections.abc import Callable, Iterable

import pytest

from awgbot.proto import owners
from tests5.kit.arch import ROOT as REPO
from tests5.kit.arch import data_lines, sqlscan

SELF = pathlib.Path(__file__).resolve().relative_to(REPO).as_posix()
ROOTS = ("awgbot", "tools")
ID_ROOTS = ("awgbot", "tools", "tests5")
KERNEL = "agent.kernel"
IDENTITY = "agent.identity"

_OPERATOR = "оператор всей базы: "
# путь (файл или каталог с «/» на конце) → почему запросы к таблицам реестра здесь законны
ZONES: dict[str, str] = {
    "awgbot/agent/backups/plan.py": _OPERATOR + "план восстановления читает файл копии и текущую базу",
}

HERE = pathlib.Path(__file__).resolve().parent


def _pairs(path: pathlib.Path) -> dict[tuple[str, str], str]:
    """Строки «файл: имя» перечня → {(файл, имя): перечень}; причины — в шапке перечня."""
    return {(f, n): path.name for f, _, n in (ln.partition(": ") for ln in data_lines(path))}


# (файл, таблица) — литерал с таблицей реестра здесь оставлен; причины по видам — в шапке перечня
EXCEPTIONS_LIST = HERE / "sql_fence.txt"
EXCEPTIONS = _pairs(EXCEPTIONS_LIST)
ZONES_MAX = 1                   # потолки перечней забора: только вниз
EXCEPTIONS_MAX = 1

# ── колонки идентичности ─────────────────────────────────────────────────────

COLUMNS = ("tg_id", "tg_name", "tg_name_at", "tg_username", "invite_code", "friend_code",
           "peer_admin_id")
_COL = re.compile(r"\b(" + "|".join(COLUMNS) + r")\b")
_SQL_WORD = re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE|WHERE|FROM|JOIN|VALUES|SET|ORDER\s+BY|ALTER|CREATE|DROP)\b",
                       re.I)

ID_ZONES: dict[str, str] = {
    SELF: "сам сторож: образцы находок",
    "tests5/upgrade42/": "тесты переноса с 4.2.0: ожидания считаются запросами к базе 4.2.0",
}

ID_EXCEPTIONS_LIST = HERE / "sql_fence_ids.txt"
ID_EXCEPTIONS = _pairs(ID_EXCEPTIONS_LIST)
ID_EXCEPTIONS_MAX = 5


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


Literals = Iterable[tuple[int, str]]                   # (строка, текст) литералов файла — `sqlscan.literals`


def table_places(literals: Literals, names: frozenset[str] | set[str]) -> list[tuple[int, str]]:
    """(строка, таблица) каждого литерала, где таблица из `names` стоит на месте таблицы."""
    out = []
    for line, text in literals:
        written, read = sqlscan.tables(text, need_sql=False)
        out.extend((line, t) for t in sorted((written | read) & set(names)))
    return out


def column_places(literals: Literals) -> list[tuple[int, str]]:
    """(строка, колонка) каждого литерала со словом SQL и колонкой идентичности целым словом."""
    out = []
    for line, text in literals:
        if _SQL_WORD.search(text):
            out.extend((line, c) for c in sorted(set(_COL.findall(text))))
    return out


def _files(roots: tuple[str, ...]) -> list[pathlib.Path]:
    return [p for root in roots for p in sorted((REPO / root).rglob("*.py")) if "__pycache__" not in p.parts]


@functools.cache
def _read(root: str) -> tuple[tuple[str, tuple[tuple[int, str], ...]], ...]:
    """(файл, его литералы) корня `root` — один обход на процесс прогона: его спрашивают шесть проверок. Пустой обход —
    провал здесь, а не «запросов нет» у каждой из них."""
    files = _files((root,))
    assert files, f"в {root}/ нет ни одного файла — забор смотрит не туда"
    return tuple((p.relative_to(REPO).as_posix(), tuple(sqlscan.literals(p.read_text(encoding="utf-8"))))
                 for p in files)


def _scan(roots: tuple[str, ...], find: Callable[[Literals], list[tuple[int, str]]]) -> dict[tuple[str, str], list[int]]:
    found: dict[tuple[str, str], list[int]] = {}
    for rel, literals in (one for root in roots for one in _read(root)):
        for line, name in find(literals):
            found.setdefault((rel, name), []).append(line)
    return found


def scan_tables(reg: owners.Registry | None = None) -> dict[tuple[str, str], list[int]]:
    names = frozenset(fenced(reg))
    return _scan(ROOTS, lambda literals: table_places(literals, names))


def scan_columns() -> dict[tuple[str, str], list[int]]:
    return _scan(ID_ROOTS, column_places)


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
    return [f"{f}:{lines[0]}: колонка {col} в SQL — спроси хранилище модуля, которому открыта идентичность, "
            "или внеси в ID_EXCEPTIONS с причиной"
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
    assert len(ZONES) <= ZONES_MAX and len(EXCEPTIONS) <= EXCEPTIONS_MAX, "перечни забора — только вниз"
    assert (len(ZONES), len(EXCEPTIONS)) == (ZONES_MAX, EXCEPTIONS_MAX), "перечень стал короче — опусти потолок"
    assert len(data_lines(EXCEPTIONS_LIST)) == len(EXCEPTIONS), "в перечне повтор строки"


def test_the_walk_sees_the_product_and_its_queries():
    """Сторож не зелёный по пустоте: обход видит сотни файлов и запросы к таблицам реестра в них."""
    assert len(_files(ROOTS)) >= 500 and len(_files(ID_ROOTS)) > len(_files(ROOTS))
    found = scan_tables()
    assert len(found) >= 81 and len({f for f, _t in found}) >= 25, len(found)
    assert len(scan_columns()) >= 5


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
    assert {"clients", "devices", "gateways", "claims", "action_log", "st_mail"} <= set(names)


# ── сторож: SQL бота ─────────────────────────────────────────────────────────

BOT = "awgbot/bot/"
BOT_STORE = "awgbot/bot/store/"


def bot_queries(literals: Literals) -> list[int]:
    """Строки литералов со словом SQL и таблицей на месте таблицы — любой, не только реестра."""
    return [line for line, text in literals if any(sqlscan.tables(text))]


def scan_bot() -> dict[str, list[int]]:
    found: dict[str, list[int]] = {}
    for rel, literals in _read("awgbot"):
        lines = bot_queries(literals) if rel.startswith(BOT) else []
        if lines:
            found[rel] = lines
    return found


def bot_problems(found: dict[str, list[int]]) -> list[str]:
    return [f"{f}:{lines[0]}: SQL в коде бота мимо его хранилища — запрос к своей базе пишется в {BOT_STORE}"
            for f, lines in sorted(found.items()) if f.startswith(BOT) and not f.startswith(BOT_STORE)]


def test_the_bot_writes_sql_only_in_its_store():
    found = scan_bot()
    bad = bot_problems(found)
    assert not bad, "SQL бота вне его хранилища:\n" + "\n".join(bad)
    assert any(f.startswith(BOT_STORE) for f in found), "в хранилище бота запросов не видно — сторож смотрит не туда"


def test_a_planted_bot_query_outside_its_store_fails_the_fence():
    found = {"awgbot/bot/store/nav.py": [3], "awgbot/bot/store/later/x.py": [1]}
    assert bot_problems(found) == []
    assert bot_problems({**found, "awgbot/bot/show.py": [7]}) == [
        "awgbot/bot/show.py:7: SQL в коде бота мимо его хранилища — запрос к своей базе пишется в awgbot/bot/store/"]
    assert bot_problems({**found, "awgbot/bot/zzstore.py": [2]}), "похожее имя — не хранилище"
    assert bot_queries(sqlscan.literals('con.execute("SELECT message_id FROM ui_nav WHERE chat_id = ?", (1,))\n')) == [1]
    assert bot_queries(sqlscan.literals('x = "menu from the list"\n# SELECT * FROM ui_nav\n')) == []
    owner_of = {"clients": "agent.users"}
    assert problems({("awgbot/bot/store/nav.py", "clients"): [1]}, {}, {}, owner_of), \
        "таблица агента в хранилище бота — находка, как прежде"


# ── сторож: колонки идентичности ─────────────────────────────────────────────

def test_identity_columns_stay_with_identity_readers():
    bad = column_problems(scan_columns(), ID_ZONES, ID_EXCEPTIONS, id_readers())
    assert not bad, "колонки идентичности вне её читателей:\n" + "\n".join(bad)


def test_the_identity_zones_and_exceptions_only_shrink():
    old = column_stale(scan_columns(), ID_ZONES, ID_EXCEPTIONS, id_readers())
    assert not old, "перечень колонок идентичности устарел:\n" + "\n".join(old)
    assert len(ID_EXCEPTIONS) == ID_EXCEPTIONS_MAX == len(data_lines(ID_EXCEPTIONS_LIST)), \
        "перечень колонок идентичности — только вниз, потолок равен длине"


def test_identity_readers_come_from_the_registry():
    readers = id_readers()
    assert IDENTITY in readers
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
    assert [t for _l, t in table_places(sqlscan.literals(code), _T)] == want, code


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
    assert [c for _l, c in column_places(sqlscan.literals(code))] == want, code


def test_a_planted_query_outside_a_store_fails_the_fence():
    """Подложенный запрос к таблице реестра вне хранилища роняет забор; тот же в хранилище
    модуля, в зоне и под исключением — нет; таблица ядра в ядре законна, чужая в ядре — нет."""
    owner_of = {"clients": "agent.users", "client_quota": "agent.traffic", "action_log": KERNEL}
    exc = {("awgbot/render/x.py", "clients"): "образец исключения"}
    zones = {"awgbot/agent/backups/merge/": "образец зоны"}
    found = {("awgbot/render/x.py", "clients"): [3], ("awgbot/agent/backups/merge/data.py", "clients"): [5],
             ("awgbot/agent/users/store.py", "clients"): [1], ("awgbot/agent/kernel/actlog.py", "action_log"): [2]}
    assert problems(found, zones, exc, owner_of) == [] and stale(found, zones, exc, owner_of) == []
    planted = ("awgbot/agent/traffic/_quota.py", "client_quota")
    assert problems({**found, planted: [7]}, zones, exc, owner_of) == [
        "awgbot/agent/traffic/_quota.py:7: таблица client_quota (владелец agent.traffic) в SQL мимо хранилища "
        "владельца — спроси его хранилище (или внеси в EXCEPTIONS с причиной)"]
    assert problems({**found, ("awgbot/common/x.py", "client_quota"): [7]}, zones, exc, owner_of)
    assert problems({**found, ("awgbot/render/x.py", "client_quota"): [9]}, zones, exc, owner_of), \
        "исключение — по таблице, не по файлу"
    assert problems({**found, ("awgbot/agent/kernel/store.py", "clients"): [1]}, zones, exc, owner_of), \
        "ядро — не хранилище модуля, чужая таблица в нём — находка"
    assert problems({**found, ("awgbot/agent/users/ops.py", "clients"): [1]}, zones, exc, owner_of), \
        "модуль-владелец, но не его хранилище"
    assert stale({k: v for k, v in found.items() if k[0] != "awgbot/render/x.py"}, zones, exc, owner_of)
    assert stale(found, zones, {**exc, ("awgbot/agent/backups/merge/data.py", "clients"): "в зоне"}, owner_of)
    assert stale(found, zones, {**exc, ("awgbot/agent/users/store.py", "clients"): "хранилище"}, owner_of)
    assert any("зона" in s for s in stale({k: v for k, v in found.items() if "merge" not in k[0]},
                                          zones, exc, owner_of)), "зона без запросов"


def test_a_planted_identity_column_outside_its_readers_fails_the_fence():
    readers = ("agent.devices", IDENTITY)
    exc = {("tests5/people/test_x.py", "tg_id"): "образец исключения"}
    zones = {"tests5/kit/ident.py": "образец зоны"}
    found = {("tests5/people/test_x.py", "tg_id"): [3], ("tests5/kit/ident.py", "tg_id"): [1],
             ("awgbot/agent/devices/store.py", "tg_id"): [4]}
    assert column_problems(found, zones, exc, readers) == [] and column_stale(found, zones, exc, readers) == []
    assert column_problems({**found, ("awgbot/agent/users/_db.py", "tg_id"): [7]}, zones, exc, readers), \
        "не хранилище — колонок идентичности не знает"
    assert column_problems({**found, ("awgbot/agent/traffic/store.py", "tg_id"): [7]}, zones, exc, readers), \
        "хранилище модуля, которому идентичность не открыта"
    assert column_problems({**found, ("awgbot/agent/devices/ops.py", "tg_id"): [7]}, zones, exc, readers), \
        "читатель, но не его хранилище"
    assert column_problems({**found, ("tests5/people/test_x.py", "tg_name"): [9]}, zones, exc, readers), \
        "исключение — по колонке, не по файлу"
    assert column_stale({k: v for k, v in found.items() if k[0] != "tests5/people/test_x.py"}, zones, exc, readers)
    assert column_stale(found, zones, {**exc, ("awgbot/agent/devices/store.py", "tg_id"): "читатель"}, readers)


def test_module_names_match_the_registry():
    assert module_of("awgbot/agent/devices/store.py") == "agent.devices.store"
    assert module_of("awgbot/agent/backups/_host/__init__.py") == "agent.backups._host"
    assert module_store("awgbot/agent/backups/store/apply.py")
    assert not module_store("awgbot/agent/kernel/store.py") and not module_store("awgbot/common/store.py")
