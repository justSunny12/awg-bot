"""Часть бота пакета переезда (util/rsvpkg/bot.py) на настоящей базе:
реплика без истории и лишних секретов, настройки по таблице пакета, токен бота.

Сторож «чего нет никогда»: база заполняется тем, что живёт на работающем
сервере, — истории, закрытые ключи устройств, фраза и ключ бэкапов, заявки
и ключи сопряжения шлюзов, состояние обновлений, набора и самого резерва,
токены ботов шлюзов, — и всё это обязано не доехать до резерва. Белый
список `server_state` проверяется в обратную сторону: ключ, о котором
пакет ничего не знает (появится в следующих версиях), в реплику не попадает.

Цена ошибки: фраза бэкапов в реплике — резерв (другой человек) читает все
бэкапы основы; закрытые ключи устройств — резерв выдаёт себя за пользователей
основы; токен бота шлюза — резерв управляет шлюзом основы; история — месяцы
персональных данных у постороннего сервера без нужды.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from awgbot.common import config
from awgbot.infra.db import Database
from awgbot.infra.db.schema.selects import HISTORY_TABLES
from awgbot.agent.reserve.package import confparts
from awgbot.util.rsvpkg import bot
from tests import statesql

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]

SECRET_STATE = {
    "backup_passphrase": "DUMMY-phrase",
    "backup_key": "DUMMY-backup-key",
    "backup_event_due": "1",
    "gw_join": '{"id": "DUMMY"}',
    "gw_join_1": '{"priv": "DUMMY"}',
    "gw_keep_base": '{"slot": 1}',
    "gwcfg_ack_1": "{}",
    "gwlink_rekey_1": "{}",
    "update_meta": '{"version": "4.0.0"}',
    "updates_seen": "4.0.0",
    "fleet_target": "4.0.0",
    "rsv_pkg_due": "1",
    "rsv_keys": '{"m": "DUMMY"}',
    "restore_pending": "1",
    "GW_BOT_TOKEN": "123456789:AA-DUMMY",
    "GW_BOT_TOKEN_2": "123456789:BB-DUMMY",
    "host_boot_id": "DUMMY",
    "admin_bootstrap_device": "1",
    "reserve_new_feature_4_1": "что-то из будущей версии",
}
GUEST_STATE = {"email_login": "box@example.org", "email_password": "DUMMY-pass",
               "routing_active_gateway": "1", "private_dns_decision": "keep"}


def _fill_history(con) -> None:
    """По строке в каждую таблицу истории — значениями под типы колонок."""
    for t in HISTORY_TABLES:
        cols = [r for r in con.execute(f"PRAGMA table_info({t})") if not r[5]]   # без PRIMARY KEY
        vals = []
        for _cid, _name, typ, _nn, _dflt, _pk in cols:
            vals.append(1 if "INT" in (typ or "").upper() else "2026-10")
        con.execute(f"INSERT INTO {t} ({', '.join(c[1] for c in cols)}) VALUES ({', '.join('?' * len(cols))})",
                    vals)


@pytest.fixture()
def live(services, db, make_active_client, fake_awg):
    """База работающего сервера: пользователь с устройствами (закрытые ключи),
    слот шлюза, меню в чате, истории, секреты в server_state."""
    admin = make_active_client(name="Админ", tg_id=config.ADMIN_ID, device_limit=0)
    pi = services.add_device(admin.id, "NASPi")
    services.add_device(admin.id, "iPhone")
    client = make_active_client(name="Профиль", tg_id=555001, device_limit=3)
    services.add_device(client.id, "Телефон")
    db.gateway_add(pi.device_id, "awglink", 443, "10.99.99.0/30", slot_id=1)
    db.set_nav_message_id(555001, 4242)
    for k, v in {**SECRET_STATE, **GUEST_STATE}.items():
        db.set_state(k, v)
    # идентичность этого хоста рядом с общей: привязки root и ключа API, сам ключ, код администратора;
    # общая — приглашение ждущего профиля и код передачи устройства
    owner = db._connection().execute("SELECT participant_id FROM clients WHERE id = ?", (admin.id,)).fetchone()[0]
    at = "2026-11-01T00:00:00+03:00"
    db.create_client("Ждёт", 1, at, "2099-01-01T00:00:00+03:00", "INV-DUMMY-wait")
    db.set_device_friend(pi.device_id, friend_code="DUMMY-handover", friend_status="pending")
    with db.transaction():
        con = db._connection()
        con.execute("INSERT INTO participant_roles (participant_id, role) VALUES (?, 'admin')", (owner,))
        con.execute("INSERT INTO identities (participant_id, provider, subject, created_at) VALUES (?, 'cli', 'root', ?)",
                    (owner, at))
        con.execute("INSERT INTO identities (participant_id, provider, subject, created_at) "
                    "VALUES (?, 'apikey', 'k7f2a9c1', ?)", (owner, at))
        con.execute("INSERT INTO api_keys (id, participant_id, sha256, created_at) VALUES ('k7f2a9c1', ?, 'DUMMY', ?)",
                    (owner, at))
        con.execute("INSERT INTO claims (code_sha256, purpose, mode, expires_at, created_by, created_at) "
                    "VALUES ('DUMMY-admin-sha', 'admin', 'add', ?, 'cli:root', ?)", (at, at))
    with sqlite3.connect(db.path) as con:
        _fill_history(con)
    return db


def _db_path(db) -> str:
    return db.path


def _open(raw: bytes, tmp_path) -> sqlite3.Connection:
    p = tmp_path / "replica.db"
    p.write_bytes(raw)
    return sqlite3.connect(p)


def test_the_live_base_really_has_what_must_not_travel(live):
    """Предпосылка сторожа: в исходной базе всё запретное на месте —
    иначе следующий тест зелёный впустую."""
    con = sqlite3.connect(_db_path(live))
    assert con.execute("SELECT COUNT(*) FROM devices WHERE private_key IS NOT NULL AND private_key != ''").fetchone()[0] >= 3
    for t in HISTORY_TABLES:
        assert con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] >= 1, t
    keys = set(statesql.keys(con))
    assert set(SECRET_STATE) <= keys


def test_the_replica_has_no_history_no_device_keys_and_only_whitelisted_state(live, tmp_path):
    raw = bot.replica(_db_path(live))
    bot.assert_clean(raw)
    con = _open(raw, tmp_path)
    for t in HISTORY_TABLES:
        assert con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0, f"история {t} доехала до резерва"
    keys = [r[0] for r in con.execute("SELECT private_key FROM devices")]
    assert keys and all(k is None for k in keys), "закрытые ключи устройств доехали до резерва"
    state = statesql.items(con)
    leaked = sorted(set(state) & set(SECRET_STATE))
    assert not leaked, f"в реплике: {leaked}"
    assert set(state) <= set(bot.GUEST_STATE), f"ключи вне белого списка: {sorted(set(state) - set(bot.GUEST_STATE))}"
    assert state.get("email_login") == "box@example.org", "почта для выхода из паузы не доехала"


def test_what_the_base_bot_needs_travels(live, tmp_path):
    """Профили, устройства с открытыми ключами и адресами, слоты шлюзов и
    меню пользователей — без них гость не обслужит никого."""
    src = sqlite3.connect(_db_path(live))
    con = _open(bot.replica(_db_path(live)), tmp_path)
    for table, cols in (("clients", "id, participant_id, name"), ("devices", "id, public_key, address, preshared_key"),
                        ("gateways", "id, link_if, link_port, link_cidr"),
                        ("participants", "id, name"), ("participant_roles", "participant_id, role"),
                        ("identities WHERE provider = 'telegram'", "id, participant_id, subject, label, handle"),
                        ("claims WHERE purpose IN ('profile', 'holder')", "code_sha256, purpose, target_id")):
        want = src.execute(f"SELECT {cols} FROM {table} ORDER BY 1").fetchall()
        assert want, f"в исходной базе пусто: {table}"
        assert con.execute(f"SELECT {cols} FROM {table} ORDER BY 1").fetchall() == want, f"{table} не доехала"
    assert Database.client_tgs(con) == Database.client_tgs(src), "гость не узнает людей по их Telegram"
    # меню пользователей — в хранилище бота рядом с базой: гостю оно едет частью `ui` пакета
    menus = bot.ui_part(_db_path(live))["ui_state"]
    assert {"chat_id": 555001, "nav_message_id": 4242, "content_msg_ids": None} in menus, "меню пользователей не доехало"


def test_host_identities_api_keys_and_the_admin_code_stay_at_home(live, tmp_path):
    """`cli:root` на втором сервере — его root, а не администратор этого; ключ API основы
    у гостя не действует; код администратора живёт минуты и только на своём сервере."""
    src = sqlite3.connect(_db_path(live))
    assert sorted(r[0] for r in src.execute("SELECT DISTINCT provider FROM identities")) == ["apikey", "cli", "telegram"]
    assert src.execute("SELECT COUNT(*) FROM api_keys").fetchone()[0] == 1
    assert sorted(r[0] for r in src.execute("SELECT purpose FROM claims")) == ["admin", "holder", "profile"]
    con = _open(bot.replica(_db_path(live)), tmp_path)
    assert [r[0] for r in con.execute("SELECT DISTINCT provider FROM identities")] == ["telegram"]
    assert con.execute("SELECT COUNT(*) FROM api_keys").fetchone()[0] == 0, "ключи API основы уехали гостю"
    assert sorted(r[0] for r in con.execute("SELECT purpose FROM claims")) == ["holder", "profile"], \
        "код администратора уехал гостю (или приглашение не доехало)"
    roles = con.execute("SELECT COUNT(*) FROM participant_roles WHERE role = 'admin'").fetchone()[0]
    assert roles == src.execute("SELECT COUNT(*) FROM participant_roles WHERE role = 'admin'").fetchone()[0]


def test_the_replica_does_not_touch_the_live_base(live):
    before = len(statesql.of_file(_db_path(live)))
    bot.replica(_db_path(live))
    con = sqlite3.connect(_db_path(live))
    assert statesql.count(con) == before
    assert con.execute("SELECT COUNT(*) FROM devices WHERE private_key IS NOT NULL").fetchone()[0] >= 3


@pytest.mark.parametrize("dirt", [
    ("backup_passphrase", "DUMMY"),
    ("something_new", "1"),
    "UPDATE devices SET private_key = 'DUMMY'",
    "history",
    "INSERT INTO identities (participant_id, provider, subject, created_at) VALUES (1, 'cli', 'root', '2026-11-01')",
    "INSERT INTO api_keys (id, participant_id, sha256, created_at) VALUES ('k7f2a9c1', 1, 'DUMMY', '2026-11-01')",
    "INSERT INTO claims (code_sha256, purpose, created_by, created_at) VALUES ('DUMMY', 'admin', 'cli:root', '2026-11-01')",
])
def test_the_guard_refuses_a_dirty_replica(live, tmp_path, dirt):
    """Сторож — последний рубеж: если очистка когда-нибудь пропустит лишнее,
    сборка пакета падает, а не уходит резерву."""
    con = _open(bot.replica(_db_path(live)), tmp_path)
    if dirt == "history":
        _fill_history(con)
    elif isinstance(dirt, tuple):
        statesql.insert(con, *dirt)
    else:
        con.execute(dirt)
    con.commit()
    con.close()
    with pytest.raises(bot.BotPartError):
        bot.assert_clean((tmp_path / "replica.db").read_bytes())


def test_the_settings_and_replica_carry_the_bot_token_and_no_admin_number(live, monkeypatch):
    parts, db = bot.build(_db_path(live), str(ROOT / "conf"), token="123456789:AA-DUMMY")
    assert set(parts) == {"conf.agent", "conf.bot", "app_guest"}, parts.keys()
    assert parts["conf.bot"]["bot/bot.env"] == {"BOT_TOKEN": "123456789:AA-DUMMY"}
    assert "ADMIN_ID" not in json.dumps(parts), "номер администратора — участник реплики, не настройка пакета"
    assert "db" not in json.dumps(list(parts)), "реплика внутри JSON части — её место в двоичной части пакета"
    assert db[:16] == b"SQLite format 3\x00"


# ── настройки по белому списку ───────────────────────────────────────────────

def _walk(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk(v, f"{path}[{i}]")
    else:
        yield path, obj


def test_the_repository_conf_travels_without_paths_and_without_host_sections():
    parts = confparts.build(str(ROOT / "conf"), "DUMMY-token")
    conf = confparts.back(parts, "conf.agent")
    names = {f[:-5] for f in conf if f != "app.yaml"}
    assert names <= set(bot.CONF_FILES), f"лишние файлы: {sorted(names - set(bot.CONF_FILES))}"
    assert "updates" not in names and "bot_identity" not in names
    for section in ("awg", "docker", "network", "reserve", "bot_identity", "gateway", "backup", "updates"):
        assert section not in conf["app.yaml"], f"раздел app.{section} доехал до резерва"
    assert {"client_config", "routing"} <= set(conf["app.yaml"]), "тарифы и routing.* — то, ради чего часть есть"
    paths = [(p, v) for p, v in _walk(parts) if isinstance(v, str) and v.startswith("/")]
    assert not paths, f"значения-пути доехали: {paths[:5]}"


def test_paths_and_file_keys_are_dropped_wherever_they_sit(tmp_path):
    (tmp_path / "app.yaml").write_text(
        "routing:\n"
        "  enabled: true\n"
        "  dnsmasq_conf: /etc/dnsmasq.d/awg.conf\n"
        "  lan_space: /var/lib/awg-bot/lists\n"
        "  failover:\n"
        "    conf_dir: relative/but/forbidden\n"
        "    keep: 5\n"
        "  lists_home_urls: [/etc/hosts, 198.51.100.7]\n"
        "client_config:\n"
        "  keepalive_seconds: \"25-35\"\n"
        "network:\n"
        "  server_host: vpn.example.net\n",
        encoding="utf-8")
    (tmp_path / "limits.yaml").write_text("max_devices: 5\nlog: /var/log/x\n", encoding="utf-8")
    (tmp_path / "bot_identity.yaml").write_text("name: секрет\nicon: /etc/x.png\n", encoding="utf-8")
    parts = confparts.build(str(tmp_path), "DUMMY-token")
    conf = confparts.back(parts, "conf.agent")
    assert conf["app.yaml"]["routing"] == {"enabled": True, "failover": {"keep": 5}, "lists_home_urls": ["198.51.100.7"]}
    assert conf["app.yaml"]["client_config"] == {"keepalive_seconds": "25-35"}
    assert "network" not in conf["app.yaml"]
    assert conf["limits.yaml"] == {"max_devices": 5}
    assert confparts.back(parts, "conf.bot")["bot_identity.yaml"] == {"name": "секрет"}, "описание бота — без путей"
    assert confparts.back(parts, "app_guest")["app.yaml"] == {"network": {"server_host": "vpn.example.net"}}


def test_a_broken_or_missing_conf_file_is_skipped_not_fatal(tmp_path):
    (tmp_path / "limits.yaml").write_text("max_devices: [1,\n", encoding="utf-8")
    (tmp_path / "pause.yaml").write_text("- просто список\n", encoding="utf-8")
    parts = confparts.build(str(tmp_path), "DUMMY-token")
    assert parts["conf.agent"] == {} and parts["app_guest"] == {}, parts


# ── кэш списков РФ-доступа ──────────────────────────────────────────────────

def test_the_lists_part_carries_every_routing_cache_without_blank_lines(tmp_path):
    (tmp_path / "routing-tun_domains.lst").write_text("gosuslugi.ru\n\n  nalog.ru  \n", encoding="utf-8")
    (tmp_path / "routing-tun_subnets.lst").write_text("198.51.100.0/24\n", encoding="utf-8")
    (tmp_path / "bot.db").write_bytes(b"DUMMY")
    (tmp_path / "routing-.lst").write_text("x\n", encoding="utf-8")
    (tmp_path / "routing-a.b.lst").write_text("x\n", encoding="utf-8")
    (tmp_path / "other.lst").write_text("x\n", encoding="utf-8")
    assert bot.lists_part(str(tmp_path)) == {"tun_domains": ["gosuslugi.ru", "nalog.ru"],
                                              "tun_subnets": ["198.51.100.0/24"]}, \
        "в часть списков попало не то, что читает маршрутизация"


def test_the_lists_part_of_a_missing_dir_is_empty_and_a_huge_list_is_capped(tmp_path):
    assert bot.lists_part(str(tmp_path / "нет")) == {}
    (tmp_path / "routing-big.lst").write_text("\n".join(f"d{i}.example" for i in range(bot.LISTS_MAX + 5)),
                                              encoding="utf-8")
    assert len(bot.lists_part(str(tmp_path))["big"]) == bot.LISTS_MAX, "пакет без потолка разрастается без меры"


def test_the_replica_trims_exactly_the_host_columns_the_journal_does_not_capture(live, tmp_path):
    """Данные хоста, которые резерву не едут, названы один раз (util/dbnames.HOST_TRIMMED):
    реплика ставит ровно эти значения, а захват журнала эти же колонки не пишет событием —
    колонку, добавленную в один список, нельзя забыть во втором."""
    from awgbot.util import dbnames
    from awgbot.util.rsvjrn import classes
    with sqlite3.connect(_db_path(live)) as src:
        src.execute("UPDATE gateways SET lan_subnets = '192.168.1.0/24', label = 'Дом', lan_mode = 1")
    con = _open(bot.replica(_db_path(live)), tmp_path)
    for table, cols in dbnames.HOST_TRIMMED.items():
        rows = con.execute(f"SELECT {', '.join(cols)} FROM {table}").fetchall()
        assert rows and all(tuple(r) == tuple(cols.values()) for r in rows), (table, rows)
        schema = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
        captured = classes.captured_columns(table, schema)
        assert set(cols) <= set(schema) and not set(cols) & set(captured), (captured, cols)
