"""Сборка пакета основы (`Package.build`, `send`): части, печать, поколение, отпечаток содержимого, предел канала,
часть `ui`, конверт DNS, порядок «сначала на диск, потом паре».

Цена ошибки: пакет без ключей или с ключами не того поколения — второй сервер не откроет пользователей при аварии;
пакет, собранный при неизменном содержимом, — строго периодический шифротекст в канале (маячок) и лишняя нагрузка;
при журнале — база едет событиями, а пакет на каждую правку базы дублирует журнал; реплика больше предела канала,
узнанная только на переезде, — переезд срывается в самый нужный момент; бот не ответил на выгрузку меню — пакет
без прежней части `ui` и гость рисует меню заново; отметки журнала в пакете, ушедшие до `durable()`, — после
пропажи питания второй сервер считает учтёнными события, которых на диске основы нет.
"""
from __future__ import annotations

import json
import os
from dataclasses import replace

import pytest

from awgbot.agent.reserve.package import ports
from awgbot.agent.reserve.package.model import MAX_SIZE, PkgBuilt, PkgFailed
from awgbot.agent.wire.pair.pkg import vpn_decode
from awgbot.agent.wire.pair.words import CHUNK_BYTES
from tests5.kit import fake
from tests5.reserve.package import _make as M
from tests5.reserve.package._make import BOT_TOKEN, DNS, DNS_TOKEN, K1, M1, MF1, SECRET_COL, UI1, UI2


def shipped(rig: M.Rig) -> tuple[PkgBuilt, bytes]:
    built = rig.package.build(force=True)
    assert isinstance(built, PkgBuilt), f"пакет не собран: {built!r}"
    assert rig.package.send() is True, "живая сессия, а пакет не ушёл"
    return built, rig.blob(built.gen)


def test_without_keys_no_package_is_built(tmp_path):
    rig = M.make(tmp_path, keys=False)
    assert rig.package.build(force=True) is None, "ключей пары нет, а пакет собран"
    rig.package.send()
    assert rig.pkg_words() == [], "без ключей пакет ушёл второй стороне"


def test_build_alone_sends_nothing(a):
    a.package.build(force=True)
    assert a.pkg_words() == [], "сборка сама отправила пакет"


def test_the_built_package_names_its_generation_prints_sizes_and_chunks(a):
    built, blob = shipped(a)
    assert built.gen >= 1 and built.mf == MF1, "пакет не назвал поколение или отпечаток `M`"
    assert built.size == len(blob), "размер пакета не равен размеру шифротекста"
    assert built.chunks == -(-built.size // CHUNK_BYTES), "частей канала не столько, сколько нужно шифротексту"
    words = a.pkg_words(built.gen)
    assert len(words) == built.chunks
    assert {(w.fp, w.mf, w.n, w.db_size) for w in words} == {(built.fp, MF1, built.chunks, built.db_size)}, \
        "части пакета назвали разное"
    numbers = sorted(w.i for w in words)
    assert numbers in (list(range(built.chunks)), list(range(1, built.chunks + 1))), "части пронумерованы с пропуском"
    assert M.seal().header(blob) == (built.gen, 1, built.fp, False), "заголовок не совпал с собранным"


def test_each_build_raises_the_generation_and_the_generation_survives_a_restart(a):
    one = a.package.build(force=True)
    two = a.package.build(force=True)
    assert two.gen > one.gen, "поколение пакета не выросло со сборкой"
    a.rebuild()
    three = a.package.build(force=True)
    assert three.gen > two.gen, "после перезапуска поколение пакета пошло заново — второй сервер отвергнет новое"


def test_without_force_an_unchanged_content_gives_nothing_and_a_base_change_gives_a_package(a):
    a.package.build(force=True)
    assert a.package.build() is None, "содержимое не менялось, а пакет собран"
    a.write("INSERT INTO toy_dec(name) VALUES ('Alpha')")
    assert isinstance(a.package.build(), PkgBuilt), "база сменилась, а пакет без журнала не собран"


def test_with_the_journal_a_base_change_alone_gives_nothing_but_an_outside_change_does(aj):
    aj.package.build(force=True)
    aj.write("INSERT INTO toy_dec(name) VALUES ('Alpha')")
    assert aj.package.build() is None, "при журнале пакет собран из-за правки базы, которую везёт журнал"
    aj.images = [M.image(peers=2)]
    assert isinstance(aj.package.build(), PkgBuilt), "сменилась часть вне базы, а пакет не собран"


def test_the_package_carries_k_under_m_and_the_parts(a):
    built, blob = shipped(a)
    s = M.seal()
    assert s.open_k(blob, M1) == K1, "`K` в пакете не под `M`"
    parts = s.open_parts(blob, K1)
    for name in ("vpn", "conf.agent", "conf.bot", "app_guest", "lists"):
        assert name in parts, f"в пакете нет части {name}"
    vpn = vpn_decode(parts["vpn"])
    assert [i.name for i in vpn.ifaces] == ["awg0"] and len(vpn.ifaces[0].peers) == 1
    assert list(vpn.admin) == M.ADMIN_ADDRS, "адреса устройств администратора не доехали до зоны"
    keys = {o.key for o in vpn.ifaces[0].obf}
    assert "Jc" in keys and "I1" not in keys, "I1–I5 едут в пакете, хотя их ставит зона клона"
    assert len(s.open_blob(blob, K1)) == built.db_size, "размер базы в пакете не равен размеру реплики"


def test_secrets_of_the_host_do_not_travel_in_the_replica(a, tmp_path):
    a.write("INSERT INTO toy_sec(name, private_key) VALUES ('phone', ?)", (SECRET_COL,))
    _built, blob = shipped(a)
    db = M.seal().open_blob(blob, K1)
    assert SECRET_COL.encode() not in db, "закрытый ключ устройства уехал в реплике"
    conn = M.replica_db(tmp_path, db)
    assert conn.execute("SELECT name, private_key FROM toy_sec").fetchall() == [("phone", "")]


def test_the_dns_setting_rides_under_m_and_never_in_the_clear(a):
    a.dns = DNS
    _built, blob = shipped(a)
    s = M.seal()
    assert s.header(blob)[3] is True and s.open_dns(blob, M1) == DNS, "настройка DNS-записи не доехала под `M`"
    assert DNS_TOKEN.encode() not in blob, "токен провайдера лежит в пакете открытым"


def test_without_a_dns_setting_there_is_no_envelope(a):
    _built, blob = shipped(a)
    assert M.seal().header(blob)[3] is False


def test_the_ui_part_is_the_bot_export_of_menus(a):
    _built, blob = shipped(a)
    assert M.ui_of(blob, K1) == UI1, "часть `ui` не та, что выгрузил бот"
    assert [c["scope"] for c in a.telegram.calls_of("ui_export")] == ["menus"]


def test_a_silent_bot_leaves_the_previous_ui_part_and_without_one_there_is_none(a):
    a.ui = None
    _b, blob = shipped(a)
    assert M.ui_of(blob, K1) is None, "бот не ответил ни разу, а часть `ui` в пакете есть"
    a.ui = UI2
    _b, blob = shipped(a)
    assert M.ui_of(blob, K1) == UI2
    a.ui = None
    _b, blob = shipped(a)
    assert M.ui_of(blob, K1) == UI2, "бот не ответил — прежняя часть `ui` пропала"


def test_a_refused_image_of_the_interfaces_is_a_parts_failure_and_nothing_leaves(a):
    """«Не узнать» образ интерфейсов — отказ сборки, а не пакет без пользователей."""
    a.peers.reset("package_image").refuse("package_image", "unavailable", {"via": "core", "op": "iface.image",
                                                                          "code": "failed", "why": "DUMMY"})
    with pytest.raises(PkgFailed) as e:
        a.package.build(force=True)
    assert e.value.fault == "parts", f"отказ чтения образа назван {e.value.fault}"
    a.package.send()
    assert a.pkg_words() == [], "после отказа сборки что-то ушло второй стороне"
    trouble = a.package.trouble()
    assert trouble is not None and trouble.fault == "parts", "экран не знает, почему пакет не уходит"


def test_a_replica_over_the_channel_limit_is_known_at_build_time(a):
    a.write("INSERT INTO toy_dec(name, data) VALUES ('big', ?)", (os.urandom(MAX_SIZE + CHUNK_BYTES),))
    with pytest.raises(PkgFailed) as e:
        a.package.build(force=True)
    assert e.value.fault == "size", "реплика больше предела канала не названа `size` при подготовке"
    a.package.send()
    assert a.pkg_words() == [], "пакет больше предела ушёл в канал"
    assert a.package.trouble().fault == "size"
    for s in M.secret_texts():
        assert s not in f"{e.value!r} {e.value.detail}"


def test_with_the_journal_the_marks_of_the_snapshot_ride_the_package(aj):
    aj.write("INSERT INTO toy_dec(name) VALUES ('Alpha')")
    built, _blob = shipped(aj)
    meta = aj.journal.meta()
    assert built.jrn is not None, "пакет с журналом без отметок снимка"
    assert (built.jrn.line, built.jrn.e, built.jrn.i) == (aj.journal.line(), meta.epoch, aj.journal.last_i()), \
        "отметки снимка не те, что в журнале той же копии"
    assert {w.jrn for w in aj.pkg_words(built.gen)} == {built.jrn}, "части пакета несут другие отметки журнала"


def test_without_the_journal_there_are_no_marks(a):
    built, _blob = shipped(a)
    assert built.jrn is None and {w.jrn for w in a.pkg_words()} == {None}


def test_with_the_journal_it_is_on_disk_before_anything_read_leaves(aj):
    """«Сначала на диск, потом паре»: `durable()` — до выгрузки `ui` и до первой части в сессию."""
    aj.write("INSERT INTO toy_dec(name) VALUES ('Alpha')")
    shipped(aj)
    order = aj.order
    assert "journal.durable" in order, "отметки журнала ушли без барьера «на диск»"
    first = order.index("journal.durable")
    assert first < order.index("session.say:pkg"), "часть пакета ушла раньше, чем журнал лёг на диск"
    assert first < order.index("telegram.ui_export:menus"), "часть `ui` собрана раньше `durable()`"


# ── поля зоны, списки, токен бота ────────────────────────────────────────────

def test_the_zone_resolvers_are_the_users_one_the_twins_one_and_the_admin_one(a):
    a.moving = "198.51.100.129"
    a.upstreams = ["203.0.113.53", "203.0.113.54"]
    _built, blob = shipped(a)
    vpn = vpn_decode(M.seal().open_parts(blob, K1)["vpn"])
    assert list(vpn.dns) == ["198.51.100.1", "198.51.100.129", str(M.RESOLVER.addr)], \
        "DNS зоны — не адрес интерфейса, резолвер двойников и резолвер администратора"
    assert list(vpn.upstreams) == a.upstreams, "вышестоящие DNS резолвера не доехали до зоны"


def test_without_twins_and_without_an_admin_resolver_the_zone_has_only_the_users_one(a):
    a.resolver.reset("admin").answer("admin", replace(M.RESOLVER, installed=False))
    _built, blob = shipped(a)
    assert list(vpn_decode(M.seal().open_parts(blob, K1)["vpn"]).dns) == ["198.51.100.1"]


def test_the_lists_cache_rides_the_package(a):
    a.lists = {"ru": ["198.51.100.0/24", "203.0.113.0/24"], "user": ["example.org"]}
    _built, blob = shipped(a)
    assert M.seal().open_parts(blob, K1)["lists"] == a.lists


def test_the_bot_token_rides_only_under_k_and_without_a_bot_there_is_none(a):
    _built, blob = shipped(a)
    assert BOT_TOKEN in json.dumps(M.seal().open_parts(blob, K1)["conf.bot"]), "токен бота не доехал до гостя"
    assert BOT_TOKEN.encode() not in blob, "токен бота лежит в пакете открытым"
    a.bot_token = None
    _built, blob = shipped(a)
    assert BOT_TOKEN not in json.dumps(M.seal().open_parts(blob, K1)["conf.bot"]), "бота нет, а токен в пакете"


@pytest.mark.parametrize("who, op", [("routing", "lists_export"), ("resolver", "upstreams"),
                                     ("token", "bot_token"), ("devices", "admin_addresses")])
def test_a_neighbour_that_cannot_tell_its_part_fails_the_build_with_parts(a, who, op):
    getattr(a, who).reset(op).refuse(op, "unavailable", {"via": "core", "op": "DUMMY", "code": "failed",
                                                         "why": "DUMMY"})
    with pytest.raises(PkgFailed) as e:
        a.package.build(force=True)
    assert e.value.fault == "parts", f"отказ соседа `{who}.{op}` назван {e.value.fault}"
    a.package.send()
    assert a.pkg_words() == [], "пакет без части ушёл второй стороне"


# ── части настроек по белому списку ──────────────────────────────────────────

SETTINGS = {
    "agent/subscription.yaml": {"subscription.price": 100, "subscription.cert": "/etc/DUMMY.pem"},
    "agent/network.yaml": {"app.network.server_host": "vpn.example.org", "app.network.subnet_prefix": "198.51.100",
                           "app.network.conf_dir": "/etc/DUMMY", "app.client_config.dns1": "198.51.100.1"},
    "agent/reserve.yaml": {"reserve.quorum": {"probe_seconds": 20, "port": 7777}, "reserve.pkg_minutes": 30},
}


def with_settings(rig: M.Rig, broken: dict[str, str]) -> dict[str, object]:
    rig.settings = fake(ports.ConfFiles)
    rig.settings.answer("files", SETTINGS)
    rig.settings.answer("broken", broken)
    rig.rebuild()
    _built, blob = shipped(rig)
    return dict(M.seal().open_parts(blob, K1))


def test_settings_ride_by_the_whitelist_without_paths_and_host_sections(a):
    parts = with_settings(a, {})
    agent = parts["conf.agent"]
    assert agent["agent/subscription.yaml"] == {"price": 100}, "файл бизнес-правил не доехал или доехал с путём"
    assert agent["agent/network.yaml"] == {"client_config": {"dns1": "198.51.100.1"}}, \
        "в настройках гостя раздел хоста или путь"
    guest = parts["app_guest"]
    assert guest["agent/network.yaml"] == {"network": {"server_host": "vpn.example.org",
                                                       "subnet_prefix": "198.51.100"}}, \
        "ключи хоста, без которых гость не соберёт конфиги, не доехали (или с путём)"
    quorum = guest["agent/reserve.yaml"]["quorum"]
    assert (quorum["probe_seconds"], quorum["port"]) == (20, 7777), "цифры кворума основы не доехали до гостя"


def test_a_broken_host_settings_file_sends_no_host_keys_at_all(a):
    """Файл с ключами хоста не разобрался — гость берёт умолчания, а не половину ключей основы."""
    parts = with_settings(a, {"agent/network.yaml": "DUMMY"})
    assert parts["app_guest"] == {}, "файл ключей хоста не разобрался, а ключи хоста и цифры кворума в пакете"
    assert "agent/network.yaml" not in parts["conf.agent"]
