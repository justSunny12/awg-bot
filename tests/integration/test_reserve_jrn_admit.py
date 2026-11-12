"""Приём событий второй стороны пары (util/rsvjrn/admit.py, `sender=` у
`apply.apply`, `rebase.rebase`, `jrn_apply`, `jrn_rebase`): в базу ложится
только то, что отправитель этого направления вправе захватывать.

Вторая сторона знает ключ журнала, но не становится от этого автором данных
моего хоста. Событие — образ строки, применитель кладёт его как есть; без
приёма это запись в любую таблицу и колонку: слоты шлюзов, пара, служебные
ключи состояния, метка журнала.

Цена ошибки: событие `gateways U {"link_cidr": "10.99.99.0/30\\nPreUp = … #"}`
от второй стороны ложится в базу основы, и при следующей смене ключей линка
скрипт линка пишет `PreUp` в конфиг ВПС — `awg-quick` исполняет его от root;
правка без ключа строки ложится на все строки таблицы; переименованный ключ
`server_state` — служебное значение, которое пишет только этот хост.
Обратная сторона: приём, который режет законное, — правки людей на резерве
молча не доезжают до основы.

Мир — живая база теста (схема и триггеры настоящие); отправитель-гость —
`sender=True`, основа — `sender=False`.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from awgbot.util import dbnames
from awgbot.util.rsvjrn import admit, triggers
from awgbot.util.rsvjrn import rebase as rb
from awgbot.util.rsvjrn.apply import Event
from awgbot.util.rsvjrn.classes import STATE_DECISION
from tests import statesql

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
EVIL_CIDR = "10.99.99.0/30\nPreUp = touch /nonexistent-awgtst #.0/30"


class _W:
    """База основы: профиль «Иван» с устройством, слот шлюза 1, ключ решения
    `email_login`; затем основа следует (держатель — вторая сторона)."""

    def __init__(self, services, make_active_client):
        self.svc, self.db = services, services.db
        ivan = make_active_client(name="Иван", tg_id=7100)
        self.cid = ivan.id
        self.did = services.add_device(ivan.id, "Телефон").device_id
        gw_dev = services.add_device(ivan.id, "GW1").device_id
        self.db.gateway_add(gw_dev, "awglink", 443, "10.99.99.0/30", slot_id=1)
        self.db.set_state("email_login", "a@example.org")
        self.n = 0

    def follow(self):
        self.db.jrn_pass(holder="peer", role="follower", why="тест: следование")
        self.n = self.db.jrn_meta()["applied"]
        return self

    def ev(self, t, op, k, c=None, o=None) -> Event:
        self.n += 1
        return Event(self.n, self.db.jrn_meta()["epoch"], t, op, k, c, o, "")

    def one(self, sql, args=()):
        row = self.db._connection().execute(sql, args).fetchone()
        return None if row is None else row[0]


@pytest.fixture()
def w(services, make_active_client):
    return _W(services, make_active_client).follow()


def _lost(res) -> list[tuple[str, str, str]]:
    return [(ev.t, ev.op, why) for ev, why in res.lost]


# ── находка: слот шлюза от второй стороны ────────────────────────────────────
def test_a_gateway_link_cidr_from_the_other_side_never_lands(w):
    """Ровно сценарий: гость шлёт основе правку подсети линка с переводом
    строки. Она не ложится; номер пройден, в журнале событий — пустышка без
    образа; следующее событие применяется как обычно."""
    bad = w.ev("gateways", "U", {"id": 1}, {"link_cidr": EVIL_CIDR}, {"link_cidr": "10.99.99.0/30"})
    good = w.ev("clients", "U", {"id": w.cid}, {"name": "Иван Петров"}, {"name": "Иван"})
    res = w.db.jrn_apply([bad, good], sender=True)
    assert w.db.gateway(1).link_cidr == "10.99.99.0/30", "подсеть линка от второй стороны легла в базу"
    assert _lost(res) == [("gateways", "U", "таблицу это направление не передаёт")], res.lost
    assert w.one("SELECT name FROM clients WHERE id = ?", (w.cid,)) == "Иван Петров", "следующее событие не легло"
    row = w.db._connection().execute("SELECT t, op, k, c, o FROM jrn_events WHERE i = ?", (bad.i,)).fetchone()
    assert tuple(row) == ("", "X", "{}", None, None), f"отвергнутое лежит в журнале с образом: {tuple(row)}"
    assert w.db.jrn_meta()["applied"] == good.i, "номер отвергнутого не пройден — досылка по кругу"
    assert [e.i for e in res.done] == [good.i]


def test_a_repeated_batch_with_a_rejected_event_changes_nothing(w):
    """Повтор той же пачки (досылка) — ничего не меняет и отказов заново не
    копит: номер отвергнутого уже пройден."""
    bad = w.ev("gateways", "U", {"id": 1}, {"link_cidr": EVIL_CIDR})
    w.db.jrn_apply([bad], sender=True)
    again = w.db.jrn_apply([bad], sender=True)
    assert again.lost == [] and again.done == [] and w.db.gateway(1).link_cidr == "10.99.99.0/30"


# ── таблицы ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("t, k, c, why", [
    ("no_such_table", {"id": 1}, {"x": 1}, "таблица не из журнала"),
    ("sqlite_sequence", {"name": "clients"}, {"seq": 1}, "таблица не из журнала"),
    ("reserve_peer", {"id": 1}, {"host": "203.0.113.66"}, "таблицу это направление не передаёт"),
    ("jrn_meta", {"id": 1}, {"role": "holder", "holder": "self"}, "таблицу это направление не передаёт"),
    ("ui_state", {"chat_id": 1}, {"nav_message_id": 5}, "таблицу это направление не передаёт"),
    ("traffic_samples", {"id": 1}, {"rx": 1}, "таблицу это направление не передаёт"),
], ids=["unknown", "sqlite", "reserve_peer", "jrn_meta", "ui_state", "samples"])
@pytest.mark.parametrize("guest", [True, False], ids=["from-guest", "from-base"])
def test_tables_outside_the_registry_and_local_tables_are_refused(w, t, k, c, why, guest):
    ev = w.ev(t, "U", k, c)
    res = w.db.jrn_apply([ev], sender=guest)
    assert _lost(res) == [(t, "U", why)], res.lost
    meta = w.db.jrn_meta()
    assert (meta["role"], meta["holder"]) == ("follower", "peer"), f"метка журнала переписана событием: {meta}"


def test_gateways_go_from_the_base_to_the_guest_but_without_trimmed_columns(w):
    """Слоты шлюзов — данные хоста основы: гостю они идут, но без колонок,
    которые реплика обрезает (подсети за шлюзом, подпись, режим)."""
    ev = w.ev("gateways", "U", {"id": 1}, {"link_port": 8443, "label": "Офис", "lan_subnets": "192.168.1.0/24",
                                          "lan_mode": 1})
    res = w.db.jrn_apply([ev], sender=False)
    assert res.lost == [], res.lost
    gw = w.db.gateway(1)
    assert gw.link_port == 8443, "законная правка слота от основы не легла"
    assert (gw.label, list(gw.lan_subnets), gw.lan_mode) == ("", [], 0), \
        f"обрезанные колонки слота легли: {(gw.label, gw.lan_subnets, gw.lan_mode)}"


# ── server_state ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("key", ["gwcfg_1", "rsv_c9", "routing_active_gateway", "db_line", "gwkeep_1"])
def test_state_keys_outside_the_decisions_are_refused(w, key):
    res = w.db.jrn_apply([w.ev("server_state", "I", {"key": key}, {"value": "DUMMY"})], sender=True)
    assert _lost(res) == [("server_state", "I", "ключ состояния не из решений")], res.lost
    assert statesql.get(w.db._connection(), key) != "DUMMY"


def test_a_decision_key_cannot_be_renamed_through_the_image(w):
    """Правка ключа-решения с `key` в образе: ложится только значение — строка
    не переименовывается в служебный ключ."""
    ev = w.ev("server_state", "U", {"key": "email_login"}, {"key": "gwcfg_1", "value": "c@example.org"},
              {"key": "email_login", "value": "a@example.org"})
    res = w.db.jrn_apply([ev], sender=True)
    assert res.lost == [], res.lost
    assert statesql.get(w.db._connection(), "email_login") == "c@example.org"
    assert statesql.get(w.db._connection(), "gwcfg_1") is None, "ключ-решение переименован"
    assert "gwcfg_1" not in statesql.items(w.db._connection()), "ключ-решение переименован"


# ── колонки и ключ строки ────────────────────────────────────────────────────
def test_foreign_columns_are_dropped_and_own_ones_land(w):
    """Смешанная таблица: от гостя ложится решение (лимит трафика), а счётчики
    и местное из образа убираются."""
    before = w.db._connection().execute("SELECT traffic_rx_month, missing_count FROM device_traffic "
                                        "WHERE device_id = ?", (w.did,)).fetchone()
    ev = w.ev("device_traffic", "U", {"device_id": w.did},
              {"traffic_limit": 5_000_000, "traffic_rx_month": 999_999, "missing_count": 7})
    res = w.db.jrn_apply([ev], sender=True)
    assert res.lost == [], res.lost
    row = w.db._connection().execute("SELECT traffic_limit, traffic_rx_month, missing_count FROM device_traffic "
                                     "WHERE device_id = ?", (w.did,)).fetchone()
    assert row[0] == 5_000_000, "решение из события не легло"
    assert (row[1], row[2]) == tuple(before), f"счётчик или местное из события легли: {tuple(row)}"


@pytest.mark.parametrize("guest, lands", [(True, True), (False, False)], ids=["from-guest", "from-base"])
def test_a_secret_lands_only_from_the_guest(w, guest, lands):
    """Закрытый ключ устройства (секрет) едет только от гостя к основе; от
    основы к гостю — нет, а имя рядом ложится в обоих направлениях."""
    old = w.one("SELECT private_key FROM devices WHERE id = ?", (w.did,))
    ev = w.ev("devices", "U", {"id": w.did}, {"name": "Ноутбук", "private_key": "DUMMY-PRIVATE"})
    assert w.db.jrn_apply([ev], sender=guest).lost == []
    assert w.one("SELECT name FROM devices WHERE id = ?", (w.did,)) == "Ноутбук"
    assert w.one("SELECT private_key FROM devices WHERE id = ?", (w.did,)) == ("DUMMY-PRIVATE" if lands else old)


@pytest.mark.parametrize("op, k, why", [
    ("U", {"name": "Иван"}, "ключ строки не из первичного ключа"),
    ("U", {}, "правка без ключа строки"),
    ("D", {}, "правка без ключа строки"),
    ("U", {"id": None, "tg_id": 7100}, "ключ строки не из первичного ключа"),
], ids=["by-name", "no-key-update", "no-key-delete", "extra-key"])
def test_a_row_key_outside_the_primary_key_or_none_is_refused(w, op, k, why):
    """Без ключа правка легла бы на все строки таблицы, удаление — сняло бы их."""
    n = w.one("SELECT COUNT(*) FROM clients")
    res = w.db.jrn_apply([w.ev("clients", op, k, {"name": "Все"} if op == "U" else None)], sender=True)
    assert _lost(res) == [("clients", op, why)], res.lost
    assert w.one("SELECT COUNT(*) FROM clients") == n and w.one("SELECT COUNT(*) FROM clients WHERE name = 'Все'") == 0


@pytest.mark.parametrize("op", ["I", "U", "D"])
def test_bad_operations_and_images_are_refused(w, op):
    ev = w.ev("clients", op, {"id": w.cid}, "name=x")
    assert _lost(w.db.jrn_apply([ev], sender=True)) == [("clients", op, "образ строки не по форме")]
    ev = w.ev("clients", "X", {"id": w.cid}, {"name": "x"})
    assert _lost(w.db.jrn_apply([ev], sender=True)) == [("clients", "X", "операция не из журнала")]


# ── история ──────────────────────────────────────────────────────────────────
HIST = {"client_id": 999, "tg_id": 1, "name": "Архив", "archived_at": "2026-11-01T00:00:00+00:00"}


def test_history_from_the_guest_lands_as_an_append(w):
    res = w.db.jrn_apply([w.ev("clients_histories", "I", {}, dict(HIST))], sender=True)
    assert res.lost == [], res.lost
    assert w.one("SELECT COUNT(*) FROM clients_histories WHERE client_id = 999") == 1


@pytest.mark.parametrize("guest, op, k, why", [
    (False, "I", {}, "таблицу это направление не передаёт"),
    (True, "U", {}, "история принимается только допиской"),
    (True, "D", {"id": 1}, "история принимается только допиской"),
    (True, "I", {"id": 1}, "история принимается только допиской"),
], ids=["from-base", "update", "delete", "insert-with-key"])
def test_history_is_only_an_append_and_only_from_the_guest(w, guest, op, k, why):
    res = w.db.jrn_apply([w.ev("clients_histories", op, k, dict(HIST))], sender=guest)
    assert _lost(res) == [("clients_histories", op, why)], res.lost
    assert w.one("SELECT COUNT(*) FROM clients_histories WHERE client_id = 999") == 0


def test_counter_operations_pass(w):
    ev = Event(w.n + 1, w.db.jrn_meta()["epoch"], "", "month", {"month": "2026-11"})
    res = w.db.jrn_apply([ev], sender=True)
    assert res.lost == [] and [e.op for e in res.done] == ["month"], res
    assert statesql.get(w.db._connection(), "last_monthly_reset") == "2026-11"


def test_without_sender_own_events_still_go_as_they_are(w):
    """Свои события (без `sender`) приём не проходят — так применяются только
    свои; поведение прежнее."""
    res = w.db.jrn_apply([w.ev("gateways", "U", {"id": 1}, {"link_port": 9443})])
    assert res.lost == [] and w.db.gateway(1).link_port == 9443


# ── перенос хвоста ───────────────────────────────────────────────────────────
def test_rebase_skips_what_the_sender_may_not_write(services, make_active_client):
    """Хвост второй стороны поверх базы держателя: метка журнала и слот шлюза
    из хвоста не ложатся (в `skipped`), правка профиля — ложится."""
    w = _W(services, make_active_client)                     # держатель
    evs = [w.ev("jrn_meta", "U", {"id": 1}, {"role": "follower", "holder": "peer"},
                {"role": "holder", "holder": "self"}),
           w.ev("gateways", "U", {"id": 1}, {"link_cidr": EVIL_CIDR}, {"link_cidr": "10.99.99.0/30"}),
           w.ev("clients", "U", {"id": w.cid}, {"name": "Иван Петров"}, {"name": "Иван"})]
    rpt = w.db.jrn_rebase(evs, sender=True)
    assert (rpt.moved, rpt.skipped) == (1, 2), rpt
    meta = w.db.jrn_meta()
    assert (meta["role"], meta["holder"]) == ("holder", "self"), f"хвост переписал метку журнала: {meta}"
    assert w.db.gateway(1).link_cidr == "10.99.99.0/30"
    assert w.one("SELECT name FROM clients WHERE id = ?", (w.cid,)) == "Иван Петров"


# ── законные потоки не режутся ───────────────────────────────────────────────
_CAP = re.compile(r"SELECT m\.epoch, '([^']+)', '([IUD])', (json_object\((?P<k>[^)]*)\)|'\{\}'), "
                  r"(json_object\((?P<c>[^)]*)\)|NULL|'\{\}'), (json_object\((?P<o>[^)]*)\)|NULL|'\{\}'), strftime")


def _names(args: str | None) -> list[str]:
    return re.findall(r"'([^']*)', (?:NEW|OLD)\.", args or "")


def _captured(conn, guest: bool) -> list[tuple[str, str, list, list, list]]:
    """Что захватывают триггеры этого направления: (таблица, операция,
    колонки ключа, образа, прежнего образа) — разобрано из их текста."""
    out = []
    for stmt in triggers.capture_statements(triggers.schema_of(conn), guest):
        m = _CAP.search(stmt)
        assert m is not None, f"текст триггера захвата не разобран: {stmt[:200]}"
        out.append((m.group(1), m.group(2), _names(m.group("k")), _names(m.group("c")), _names(m.group("o"))))
    return out


@pytest.mark.parametrize("guest", [True, False], ids=["guest-to-base", "base-to-guest"])
def test_everything_the_triggers_capture_is_admitted_without_loss(db, guest):
    """Каждое событие, которое захватывают триггеры отправителя на настоящей
    схеме, приём того же направления пропускает целиком: те же колонки в
    образе и в прежнем образе. Расхождение реестра захвата и приёма — правки,
    которые молча не доезжают."""
    conn = db._connection()
    schema = admit.Schema(conn)
    seen = _captured(conn, guest)
    assert len({t for t, *_ in seen}) >= 10, f"триггеров захвата подозрительно мало: {sorted({t for t, *_ in seen})}"
    for t, op, kcols, ccols, ocols in seen:
        keys = [{"key": k} for k in STATE_DECISION] if t == "server_state" else [{c: 1 for c in kcols}]
        for k in keys:
            shared = {c: allowed[0] for c, allowed in dbnames.ROWS.get(t, {}).items()}   # образ — общей строки
            ev = Event(1, 1, t, op, k, {c: shared.get(c, "v") for c in ccols} if ccols or op != "D" else None,
                       {c: shared.get(c, "v") for c in ocols} if ocols else None)
            if op == "D" and not ccols:
                ev.c = None
            got, why = admit.admit(ev, guest, schema)
            assert got is not None, f"{t} {op} {k}: захвачено, а приём отверг — {why}"
            assert (got.c, got.o) == (ev.c, ev.o), f"{t} {op}: приём срезал колонки {ev.c}/{ev.o} → {got.c}/{got.o}"


# ── сторож: продуктовые вызовы называют отправителя ─────────────────────────
def _calls() -> list[tuple[str, int, str, bool]]:
    out = []
    for root in ("awgbot", "tools"):
        for path in sorted((ROOT / root).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                    continue
                attr, owner = node.func.attr, node.func.value
                name = owner.id if isinstance(owner, ast.Name) else ""
                hit = attr in ("jrn_apply", "jrn_rebase") or \
                    (attr == "apply" and name in ("_apply", "apply", "rsvjrn_apply")) or \
                    (attr == "rebase" and name in ("rebase", "_rebase"))
                if hit:
                    rel = str(path.relative_to(ROOT))
                    out.append((rel, node.lineno, attr, any(kw.arg == "sender" for kw in node.keywords)))
    return out


def test_every_product_call_of_the_appliers_names_the_sender():
    """Вызов применителя или переноса хвоста без `sender` — события второй
    стороны мимо приёма. Новый вызов обязан назвать отправителя."""
    calls = _calls()
    files = {f for f, *_ in calls}
    assert {"awgbot/agent/reserve/journal/follow.py", "awgbot/agent/reserve/journal/tail.py",
            "awgbot/agent/reserve/journal/c9.py", "awgbot/agent/reserve/journal/store/opener.py",
            "awgbot/agent/reserve/journal/store/jrn.py"} <= files, f"поиск вызовов промахнулся: {sorted(files)}"
    missing = [(f, n, a) for f, n, a, has in calls if not has]
    assert missing == [], f"вызовы без отправителя: {missing}"


def test_rebase_without_sender_is_the_own_tail(services, make_active_client):
    """Без `sender` перенос — свой (тест-подстраховка сторожа: приём включается
    только названным отправителем)."""
    w = _W(services, make_active_client)
    rpt = rb.rebase(w.db._connection(), [w.ev("clients", "U", {"id": w.cid}, {"name": "Иван I"}, {"name": "Иван"})])
    assert rpt.moved == 1
