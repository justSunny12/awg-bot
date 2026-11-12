"""nftguard — единственная точка файервола: рендер таблицы, сбор спецификации,
сверка по тику, другие владельцы правил, CLI-разбор. Снятие старых ворот —
tests/unit/test_core_legacy_gate.py."""
from __future__ import annotations

import json
import subprocess

import pytest

from awgbot.common import config, settings
from awgbot.domain import fwtrial
from awgbot.domain.services import agentports_firewall
from awgbot.infra import nftguard
from tests.corekit import GUARD_FILE


def _reconcile(admin_ips):
    """Сверка таблицы модулем файервола над фактами пакета: 'ok' | 'applied' | 'nat'."""
    return fwtrial.module(None, admin_ips).sync()


@pytest.fixture()
def host_mode(monkeypatch):
    monkeypatch.setattr(config, "SUBNET_PREFIX", "10.9.1")
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "")
    monkeypatch.setattr(config, "MIGRATION_SUBNET_PREFIX", "")
    monkeypatch.setattr(config, "SERVER_PORT", 42755)
    monkeypatch.setattr(config, "SSH_PORT", 2222)
    monkeypatch.setattr(nftguard, "listen_ports", lambda: [42755, 443])
    monkeypatch.setattr(nftguard, "_tunnel_ifs", lambda: ["awg1"])
    monkeypatch.setattr(nftguard, "wan_ifaces", lambda: [])       # внешний интерфейс — в своих тестах
    monkeypatch.setattr(nftguard, "_resolve", lambda h: {"home.example.org": ["203.0.113.9"]}.get(h, []))


def _conf(monkeypatch, **kw):
    vals = {"app.firewall.enabled": True, "app.firewall.ssh_allow": [],
            "app.firewall.open_tcp": [], "app.firewall.open_udp": [],
            "app.network.ssh_port": 2222}
    vals.update(kw)
    monkeypatch.setattr(settings, "get", lambda k, d=None: vals.get(k, d))
    monkeypatch.setattr(settings, "get_int", lambda k, d=0: int(vals.get(k, d)))
    monkeypatch.setattr(settings, "get_bool", lambda k, d=False: bool(vals.get(k, d)))


# ── классификация вайтлиста ──────────────────────────────────────────────────

def test_classify_ip_cidr_and_hostname():
    assert nftguard.classify("203.0.113.7") == ("4", "203.0.113.7/32")
    assert nftguard.classify("198.51.100.0/24") == ("4", "198.51.100.0/24")
    assert nftguard.classify("2001:db8::/48") == ("6", "2001:db8::/48")
    assert nftguard.classify("Home.Example.ORG") == ("host", "home.example.org")
    for bad in ("", "999.1.1.1", "not a host", "10.0.0.0/33"):
        with pytest.raises(ValueError):
            nftguard.classify(bad)


def test_resolve_allow_keeps_last_answer_when_dns_is_down(monkeypatch):
    """Моргнувший резолвер не должен выкинуть админа из вайтлиста."""
    import socket
    nftguard._resolve_cache.clear()
    answers = [[("x", "y", "z", "", ("203.0.113.9", 0))], socket.gaierror("down")]

    def fake_gai(*a, **k):
        r = answers.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(socket, "getaddrinfo", fake_gai)
    assert nftguard.resolve_allow(["dyn.example.org"])[0] == ["203.0.113.9/32"]
    nftguard._resolve_cache["dyn.example.org"] = (0.0, ["203.0.113.9"])   # TTL истёк
    v4, v6, bad = nftguard.resolve_allow(["dyn.example.org"])
    assert v4 == ["203.0.113.9/32"] and bad == []


# ── спецификация и рендер ────────────────────────────────────────────────────

def test_spec_has_admin_devices_and_own_forward(host_mode, monkeypatch):
    _conf(monkeypatch, **{"app.firewall.ssh_allow": ["203.0.113.7", "home.example.org"],
                          "app.firewall.open_tcp": [8443, "bad"]})
    spec = nftguard.build_spec(["10.9.1.5", "10.9.1.2", "10.9.1.5"])
    assert spec.own_forward
    assert spec.tunnel_nets4 == ["10.9.1.0/24"]
    assert spec.tunnel_admin4 == ["10.9.1.2", "10.9.1.5"]
    assert spec.ssh_allow4 == ["203.0.113.7/32", "203.0.113.9/32"]
    assert spec.open_tcp == [8443] and not spec.ssh_open
    assert spec.udp_ports == [42755, 443]


def test_spec_includes_migration_subnet(host_mode, monkeypatch):
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "awg1")
    monkeypatch.setattr(config, "MIGRATION_SUBNET_PREFIX", "10.10.1")
    _conf(monkeypatch)
    assert nftguard.build_spec([]).tunnel_nets4 == ["10.9.1.0/24", "10.10.1.0/24"]


def test_render_whitelist_mode_drops_ssh_before_auth(host_mode, monkeypatch):
    _conf(monkeypatch, **{"app.firewall.ssh_allow": ["203.0.113.7"]})
    text = nftguard.render(nftguard.build_spec(["10.9.1.5"]))
    lines = [ln.strip() for ln in text.splitlines()]
    assert lines[0] == "#!/usr/sbin/nft -f"
    # атомарная замена: объявить → удалить → создать
    assert "table inet awg_bot_guard" in lines and "delete table inet awg_bot_guard" in lines
    assert "type filter hook input priority filter; policy drop;" in lines
    assert "udp dport { 42755, 443 } accept" in lines
    assert "ip saddr @tunnel_nets4 udp dport 53 accept" in lines
    # SSH: устройства админа из туннеля → accept, остальной туннель → drop,
    # вайтлист → accept, все прочие → drop (до TCP-рукопожатия, не до auth)
    i_adm = lines.index("tcp dport 2222 ip saddr @admin4 accept")
    i_tun = lines.index("tcp dport 2222 ip saddr @tunnel_nets4 drop")
    i_wl = lines.index("tcp dport 2222 ip saddr @ssh_allow4 accept")
    i_drop = lines.index("tcp dport 2222 drop")
    assert i_adm < i_tun < i_wl < i_drop
    assert "tcp dport 2222 accept" not in lines
    assert "elements = { 203.0.113.7/32 }" in lines
    assert "elements = { 10.9.1.5 }" in lines
    assert "type filter hook forward priority filter; policy drop;" in lines
    # пир → пир: устройствам админа можно, остальным пользователям друг до друга нет
    i_padm = lines.index('iifname { "awg1" } oifname { "awg1" } ip saddr @admin4 accept')
    i_pdrop = lines.index('iifname { "awg1" } oifname { "awg1" } drop')
    i_any = lines.index("ip saddr @tunnel_nets4 accept")
    assert i_padm < i_pdrop < i_any
    assert "ip daddr @tunnel_nets4 accept" in lines


def test_render_open_mode_when_whitelist_is_empty(host_mode, monkeypatch):
    _conf(monkeypatch)
    text = nftguard.render(nftguard.build_spec([]))
    assert "tcp dport 2222 accept" in text and "tcp dport 2222 drop\n" not in text
    assert "tcp dport 2222 ip saddr @tunnel_nets4 drop" in text, "туннель без админских устройств закрыт"
    assert "elements" not in text.split("set admin4")[1].split("}")[0]


def test_render_masquerades_clients_but_not_into_tunnels(host_mode, monkeypatch):
    """NAT пользователей живёт в этой же таблице. Исключения — awg-интерфейсы (пир
    к пиру) и линк до шлюза: шлюз маскарадит сам и должен видеть настоящий
    адрес пользователя, иначе исключения из MASQUERADE на нём ни к чему применить."""
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awglink")
    _conf(monkeypatch, **{"app.firewall.ssh_allow": ["203.0.113.7"]})
    spec = nftguard.build_spec(["10.9.1.5"])
    assert spec.nat and spec.nat_exclude_ifs == ["awg1", "awglink"]
    lines = [ln.strip() for ln in nftguard.render(spec).splitlines()]
    assert "type nat hook postrouting priority srcnat; policy accept;" in lines
    assert 'oifname != { "awg1", "awglink" } ip saddr @tunnel_nets4 masquerade' in lines
    assert lines.index("type filter hook input priority filter; policy drop;") < \
        lines.index("type nat hook postrouting priority srcnat; policy accept;")


def test_remove_keeps_nat_on_host(host_mode, monkeypatch, core_inproc):
    """`firewall off` снимает фильтр, но не выход наружу для пользователей."""
    _conf(monkeypatch)
    done = fwtrial.remove(None)
    text = core_inproc.guard.text
    assert text is not None and "masquerade" in text and "hook input" not in text, \
        "в ядре — форма только с NAT"
    assert core_inproc.host.files[GUARD_FILE].data.decode() == text, "та же форма — и в файле загрузки"
    assert any("NAT" in ln for ln in done)


def test_render_is_deterministic_and_has_no_timestamps(host_mode, monkeypatch):
    _conf(monkeypatch)
    a = nftguard.render(nftguard.build_spec(["10.9.1.5", "10.9.1.2"]))
    b = nftguard.render(nftguard.build_spec(["10.9.1.2", "10.9.1.5"]))
    assert a == b


def test_listen_ports_scan_confs(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "SERVER_PORT", 42755)
    (tmp_path / "awg1.conf").write_text("[Interface]\nListenPort = 42755\n", encoding="utf-8")
    (tmp_path / "awggw.conf").write_text("[Interface]\n  ListenPort=443\n", encoding="utf-8")
    (tmp_path / "junk.conf").write_text("[Interface]\nAddress = 1.1.1.1\n", encoding="utf-8")
    assert nftguard.listen_ports() == [42755, 443]


# ── сверка по тику: таблицу ставит core ──────────────────────────────────────
# Ядро и файл загрузки — за подставным хостом core (`core_inproc.guard`).

def test_reconcile_is_cheap_when_nothing_changed(host_mode, monkeypatch, core_inproc):
    """Тик зовёт сверку каждый раз; та же таблица не должна ни перечитываться
    ядром, ни переписываться в файл — core на неё тратит только чтение ядра."""
    _conf(monkeypatch)
    assert _reconcile(["10.9.1.5"]) == "applied"
    n = len(core_inproc.host.events)
    assert _reconcile(["10.9.1.5"]) == "ok"
    assert all(e.kind == "run" and e.argv[:2] == ("nft", "-j") for e in core_inproc.host.events[n:]), \
        "та же таблица — хост не тронут"


def test_reconcile_applies_when_text_differs(host_mode, monkeypatch, core_inproc):
    _conf(monkeypatch)
    assert _reconcile(["10.9.1.5"]) == "applied"
    want = nftguard.render(nftguard.build_spec(["10.9.1.5"]))
    assert core_inproc.host.files[GUARD_FILE].data.decode() == want
    assert core_inproc.guard.text == want
    kinds = [(e.kind, e.argv[:2] if e.kind == "run" else e.path) for e in core_inproc.host.events]
    i_check = kinds.index(("run", ("nft", "-c")))
    i_write = kinds.index(("write", GUARD_FILE))
    i_load = kinds.index(("run", ("nft", "-f")))
    assert i_check < i_write < i_load, "синтаксис проверяется до записи, ядру — записанный файл"
    assert _reconcile(["10.9.1.5", "10.9.1.6"]) == "applied", "другой набор устройств — другая таблица"


def test_a_deleted_table_is_restored_by_the_core_tick(host_mode, monkeypatch, core_inproc):
    """Таблицу сняли руками (или ядро потеряло её) — текст желаемой не
    изменился; возвращает таблицу такт core."""
    _conf(monkeypatch)
    _reconcile(["10.9.1.5"])
    core_inproc.guard.reboot()
    core_inproc.core.check()
    assert core_inproc.guard.text == nftguard.render(nftguard.build_spec(["10.9.1.5"])), "такт вернул таблицу"


def test_a_deleted_table_is_restored_by_the_same_reconcile(host_mode, monkeypatch, core_inproc):
    """Та же сверка бота, заставшая ядро без таблицы, ставит её сразу и не говорит «ok»."""
    _conf(monkeypatch)
    _reconcile(["10.9.1.5"])
    core_inproc.guard.reboot()
    assert _reconcile(["10.9.1.5"]) == "applied"
    assert core_inproc.guard.text == nftguard.render(nftguard.build_spec(["10.9.1.5"]))


def test_a_drifted_admin_set_is_resynced_by_the_core_tick(host_mode, monkeypatch, core_inproc):
    _conf(monkeypatch)
    _reconcile(["10.9.1.5"])
    core_inproc.guard.edit("admin4", ["10.9.1.5", "10.9.1.77"])
    assert nftguard.live_set("admin4") == {"10.9.1.5", "10.9.1.77"}
    core_inproc.core.check()
    assert nftguard.live_set("admin4") == {"10.9.1.5"}, "лишнее устройство с полным доступом снято тактом"


def test_reconcile_keeps_nat_when_firewall_is_off_on_host(host_mode, monkeypatch, core_inproc):
    """Выключенный файервол не означает «пользователи без интернета»: на хосте
    таблица остаётся в форме NAT-only. Раньше MASQUERADE давал обвяз
    маршрутизации, и чистый хост оставался без выхода наружу."""
    _conf(monkeypatch, **{"app.firewall.enabled": False})
    assert _reconcile(["10.9.1.5"]) == "nat"
    text = core_inproc.host.files[GUARD_FILE].data.decode()
    assert "type nat hook postrouting priority srcnat" in text
    assert "ip saddr @tunnel_nets4 masquerade" in text
    assert "hook input" not in text and "@admin4" not in text, "фильтра без включения нет"
    assert _reconcile(["10.9.1.5"]) == "ok", "повтор ничего не переписывает"


def test_live_set_parses_prefix_elements(host_mode, monkeypatch, core_inproc):
    """Набор вайтлиста в ядре — подсети и адреса вперемешку; наружу — строки
    «адрес/длина» для подсетей и голые адреса для /32."""
    _conf(monkeypatch, **{"app.firewall.ssh_allow": ["203.0.113.0/24", "198.51.100.7"]})
    _reconcile(["10.9.1.5"])
    assert nftguard.live_set("ssh_allow4") == {"203.0.113.0/24", "198.51.100.7"}
    core_inproc.guard.reboot()
    assert nftguard.live_set("ssh_allow4") is None, "таблицы нет — None, а не пустой набор"


# ── CLI ──────────────────────────────────────────────────────────────────────

def test_cli_parse_entries_normalizes_and_dedupes():
    from tools import firewall as fw
    assert fw._parse_entries("203.0.113.7, 203.0.113.7 198.51.100.0/24 Dyn.Example.org") == \
        ["203.0.113.7/32", "198.51.100.0/24", "dyn.example.org"]
    with pytest.raises(ValueError):
        fw._parse_entries("203.0.113.7 nonsense!")


def test_cli_unknown_command_prints_help(capsys):
    from tools import firewall as fw
    assert fw.main(["bogus"]) == 2
    assert "setup" in capsys.readouterr().out


def test_cli_setup_offers_to_install_nftables_when_missing(monkeypatch, capsys):
    """Чистый хост без nft: мастер предлагает apt, а не падает; отказ — понятный выход."""
    import shutil
    from tools import firewall as fw
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/apt-get" if n == "apt-get" else None)
    monkeypatch.setattr(fw, "_yes", lambda prompt: False)
    assert fw.cmd_setup([]) == 1
    assert "apt install nftables" in capsys.readouterr().out


def test_nat_covers_asks_the_live_table(host_mode, monkeypatch, core_inproc):
    """Доктор маршрутизации спрашивает «выйдет ли трафик наружу», а не «есть ли
    правило iptables»: NAT переехал в таблицу бота."""
    _conf(monkeypatch)
    _reconcile(["10.9.1.5"])
    assert nftguard.nat_covers("10.9.1.0/24")
    assert not nftguard.nat_covers("10.250.0.0/24"), "чужая подсеть не покрыта"
    core_inproc.guard.reboot()
    assert not nftguard.nat_covers("10.9.1.0/24"), "нет таблицы — нет NAT"


# ── статус: словарь, которым живут и CLI, и экран ───────────────────────────

def test_status_reports_table_file_and_trial(host_mode, monkeypatch, core_inproc):
    _conf(monkeypatch, **{"app.firewall.ssh_allow": ["203.0.113.7"]})
    monkeypatch.setattr(nftguard, "read_file",
                        lambda: core_inproc.host.files[GUARD_FILE].data.decode() if GUARD_FILE in core_inproc.host.files
                        else "")
    monkeypatch.setattr(nftguard, "ufw_active", lambda: False)
    monkeypatch.setattr(nftguard, "firewalld_active", lambda: False)
    _reconcile(["10.9.1.5"])
    st = nftguard.status(["10.9.1.5"])
    assert st["enabled"] and st["present"] and st["file"] is True
    assert st["live_admin"] == {"10.9.1.5"} and st["trial"] == 0, "проверки входа нет — 0 секунд"
    assert st["spec"].ssh_allow4 == ["203.0.113.7/32"] and st["ufw"] is False
    assert "rollback" not in st, "таймера отката больше нет"
    port = agentports_firewall.core()
    port.host_try(fwtrial.module(None, ["10.9.1.5"]).spec(allow=["198.51.100.1"], filter=True).host, 120)
    assert 0 < nftguard.status(["10.9.1.5"])["trial"] <= 120, "идёт проверка входа — видно, сколько осталось"
    port.host_try_end()
    # файл разошёлся с желаемым — это видно
    core_inproc.host.files[GUARD_FILE].data = "другое".encode()
    assert nftguard.status(["10.9.1.5"])["file"] is False


def test_nat_only_form_needs_no_chains_without_tunnel_nets(host_mode, monkeypatch):
    """Подсетей туннеля нет (конфиг ещё не заполнен) — маскарадить нечего, и
    таблица не должна содержать цепочку, которая пропускает всё подряд."""
    _conf(monkeypatch, **{"app.firewall.enabled": False})
    monkeypatch.setattr(nftguard, "tunnel_nets", lambda: [])
    text = nftguard.render(nftguard.build_spec([]))
    assert "masquerade" not in text and "hook postrouting" not in text
    assert "hook input" not in text


# ── связь подсетей: линк ↔ линк по слотам с VPN-транзитом ───────

_ALL = '{ "awglink", "awglink2", "awglink3" }'


def test_forward_between_links_opens_only_between_transit_links(host_mode, monkeypatch):
    """Транзит линк ↔ линк — только между линками слотов с VPN-транзитом (связь
    подсетей — его часть) и только при двух таких; список приходит от
    вызывающего из БД. Без наборов подсетей: что едет, ограничивает
    AllowedIPs на стороне шлюза. Стоит после invalid drop, до правил туннеля.
    Мёртвый ключ прежнего тумблера на результат не влияет."""
    monkeypatch.setattr(nftguard, "link_ifaces", lambda: ["awglink", "awglink2", "awglink3"])
    _conf(monkeypatch, **{"app.firewall.enabled": True})
    rule = 'iifname { "awglink", "awglink3" } oifname { "awglink", "awglink3" } accept'
    text = nftguard.render(nftguard.build_spec(["10.9.1.5"], transit_links=["awglink", "awglink3"]))
    lines = [ln.strip() for ln in text.splitlines()]
    assert rule in lines
    fwd = lines[lines.index("chain forward {"):]
    assert fwd.index("ct state invalid drop") < fwd.index(rule) < fwd.index("ip saddr @tunnel_nets4 accept")
    for transit in (["awglink"], [], ["awglink", "awglink9"]):
        text = nftguard.render(nftguard.build_spec(["10.9.1.5"], transit_links=transit))
        assert "oifname {" not in text.replace('iifname { "awg1" } oifname { "awg1" }', ""), \
            f"{transit}: меньше двух линков транзита на хосте — не с кем"
    assert "awglink\", \"awglink2\" } oifname" not in nftguard.render(nftguard.build_spec(["10.9.1.5"])), \
        "без списка (CLI без БД) — закрыто"
    _conf(monkeypatch, **{"app.firewall.enabled": True, "app.routing.peer_nets.enabled": True})
    assert rule not in nftguard.render(nftguard.build_spec(["10.9.1.5"])), "прежний тумблер ничего не открывает"


def test_nat_only_form_closes_every_link_pair_but_the_transit_ones(host_mode, monkeypatch):
    """Файервол выключен, политика хоста открыта: только здесь можно закрыть
    транзит линк ↔ линк. Транзитных два и больше — закрыто всё, кроме пар
    между ними (две строки с исключением); один или ни одного — закрыто всё.
    Без списка (CLI без БД) — тоже закрыто всё."""
    monkeypatch.setattr(nftguard, "link_ifaces", lambda: ["awglink", "awglink2", "awglink3"])
    _conf(monkeypatch, **{"app.firewall.enabled": False, "app.routing.peer_nets.enabled": True})
    text = nftguard.render(nftguard.build_spec([], transit_links=["awglink", "awglink2"]))
    lines = [ln.strip() for ln in text.splitlines()]
    assert f'iifname {_ALL} oifname {_ALL} iifname != {{ "awglink", "awglink2" }} drop' in lines
    assert f'iifname {_ALL} oifname {_ALL} oifname != {{ "awglink", "awglink2" }} drop' in lines
    assert "policy accept" in text.split("chain forward", 1)[1], "политика хоста остаётся его"
    for transit in (["awglink"], [], None):
        kw = {} if transit is None else {"transit_links": transit}
        lines = [ln.strip() for ln in nftguard.render(nftguard.build_spec([], **kw)).splitlines()]
        assert f"iifname {_ALL} oifname {_ALL} drop" in lines, transit
        assert not [ln for ln in lines if "!=" in ln and ln.endswith("drop")], transit
    monkeypatch.setattr(nftguard, "link_ifaces", lambda: ["awglink"])
    assert "chain forward" not in nftguard.render(nftguard.build_spec([], transit_links=["awglink"])), \
        "один линк — закрывать нечего"


def test_the_tunnel_addresses_of_gateway_networks_are_for_admin_devices_only(host_mode, monkeypatch):
    """Второй рубеж на ВПС: в пространство адресов в туннеле (исходное
    назначение — к forward оно уже переведено) прочим пользователям хода нет,
    устройствам админа — есть; правило стоит до общего «пользователи — наружу».
    Только с фильтром: в NAT-only решает шлюз."""
    _conf(monkeypatch, **{"app.firewall.enabled": True})
    rule = "ip saddr @tunnel_nets4 ip saddr != @admin4 ct original ip daddr 10.240.0.0/12 drop"
    lines = [ln.strip() for ln in nftguard.render(nftguard.build_spec(["10.9.1.5"])).splitlines()]
    assert rule in lines
    assert lines.index(rule) < lines.index("ip saddr @tunnel_nets4 accept")
    monkeypatch.setattr(config, "ROUTING_LAN_SPACE", "10.32.0.0/12")
    assert "ct original ip daddr 10.32.0.0/12 drop" in nftguard.render(nftguard.build_spec(["10.9.1.5"]))
    monkeypatch.setattr(config, "ROUTING_LAN_SPACE", "")
    _conf(monkeypatch, **{"app.firewall.enabled": False})
    assert "ct original" not in nftguard.render(nftguard.build_spec(["10.9.1.5"])), "NAT-only — без фильтра"


# ── канал ВПС ↔ шлюз: одна строка и один набор ───────

def _links(monkeypatch, tmp_path, **confs):
    """Каталог конфигов awg: имя интерфейса → текст конфига линка."""
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "")
    for name, text in confs.items():
        (tmp_path / f"{name}.conf").write_text(text, encoding="utf-8")


def test_link_peer_addresses_are_computed_from_the_link_configs(monkeypatch, tmp_path):
    """Адрес шлюза в /30 считается из конфига линка, а не спрашивается у ядра:
    таблицу собирает и CLI, и делает это до подъёма интерфейсов. Ошибись здесь —
    канал либо закрыт для своего шлюза, либо открыт лишнему адресу."""
    _links(monkeypatch, tmp_path,
           awglink="[Interface]\nTable = off\nAddress = 10.99.99.1/30\n",
           awglink2="[Interface]\nTable = off\nAddress = 10.99.99.5/30\n",
           awg1="[Interface]\nAddress = 10.9.1.1/24\n")          # интерфейс AWG сервера — не линк
    assert nftguard.link_peer_addrs() == ["10.99.99.2", "10.99.99.6"]


@pytest.mark.parametrize("conf", [
    "[Interface]\nTable = off\nAddress = 10.99.99.1/24\n",        # не /30 — не линк слота
    "[Interface]\nTable = off\nPrivateKey = X==\n",               # без адреса
    "[Interface]\nTable = off\nAddress = 10.99.99.999/30\n",      # мусор вместо адреса
])
def test_a_link_config_without_a_usable_30_gives_no_peer(monkeypatch, tmp_path, conf):
    """Непонятный конфиг не должен породить выдуманный адрес: пустой набор
    закрывает канал, выдуманный адрес открывает порт кому попало."""
    _links(monkeypatch, tmp_path, awglink=conf)
    assert nftguard.link_peer_addrs() == []


def test_the_channel_rule_lets_in_the_gateway_and_nobody_else(host_mode, monkeypatch, tmp_path):
    """Единственное новое правило файервола: вход с адреса шлюза в его же /30 на
    порт канала. Подсеть пользователей в другом наборе — канал не для пользователей, и
    открывать его туннелю целиком значило бы отдать снимок любому устройству."""
    _links(monkeypatch, tmp_path, awglink="[Interface]\nTable = off\nAddress = 10.99.99.1/30\n")
    _conf(monkeypatch, **{"app.firewall.enabled": True, "app.routing.link_channel_port": 8787})
    spec = nftguard.build_spec(["10.9.1.5"])
    assert spec.link_peers4 == ["10.99.99.2"] and spec.link_channel_port == 8787
    lines = [ln.strip() for ln in nftguard.render(spec).splitlines()]
    rule = 'iifname { "awglink" } ip saddr @link_peers4 tcp dport 8787 accept'
    assert rule in lines, "вход канала — только из интерфейса линка: адрес /30 снаружи подделать можно"
    assert "elements = { 10.99.99.2 }" in lines
    inp = lines[lines.index("chain input {"):]
    inp = inp[:inp.index("}")]
    assert rule in inp, "правило вне входной цепочки"
    assert "type filter hook input priority filter; policy drop;" in inp, (
        "цепочка с policy drop — всё, что не разрешено строкой выше, не войдёт")
    peers_set = lines[lines.index("set link_peers4 {"):]
    assert "10.9.1.0/24" not in peers_set[:peers_set.index("}")], "подсеть пользователей в наборе канала"


def test_the_channel_port_follows_the_setting(host_mode, monkeypatch, tmp_path):
    """Порт слушателя и порт в правиле — один ключ настроек. Разойдись они, и
    канал молча не поднялся бы: шлюз стучится туда, где его дропают."""
    _links(monkeypatch, tmp_path, awglink="[Interface]\nTable = off\nAddress = 10.99.99.1/30\n")
    _conf(monkeypatch, **{"app.firewall.enabled": True, "app.routing.link_channel_port": 9099})
    assert 'iifname { "awglink" } ip saddr @link_peers4 tcp dport 9099 accept' in nftguard.render(
        nftguard.build_spec(["10.9.1.5"]))


def test_without_links_there_is_no_channel_rule_at_all(host_mode, monkeypatch, tmp_path):
    """Сервер без шлюзов канала не держит: лишняя открытая строка в таблице —
    поверхность, которой не за что платить."""
    _links(monkeypatch, tmp_path)
    _conf(monkeypatch, **{"app.firewall.enabled": True})
    spec = nftguard.build_spec(["10.9.1.5"])
    assert spec.link_peers4 == [] and spec.link_channel_port == 0
    assert "link_peers4 tcp dport" not in nftguard.render(spec)


def test_without_link_interfaces_the_channel_rule_is_not_widened(host_mode, monkeypatch, tmp_path):
    """Адреса шлюзов и порт известны, а имён интерфейсов линков нет (таблицу
    собрали, когда конфиг линка не прочитался по имени). Правило без iifname
    пустило бы на порт канала пакет с подделанным адресом /30 с любого
    интерфейса, включая публичный, — лучше не открыть канал вовсе."""
    import dataclasses
    _links(monkeypatch, tmp_path, awglink="[Interface]\nTable = off\nAddress = 10.99.99.1/30\n")
    _conf(monkeypatch, **{"app.firewall.enabled": True, "app.routing.link_channel_port": 8787})
    spec = nftguard.build_spec(["10.9.1.5"])
    assert spec.link_peers4 == ["10.99.99.2"] and spec.link_ifs, "сценарий собран не так"
    bare = dataclasses.replace(spec, link_ifs=[])
    text = nftguard.render(bare)
    assert "tcp dport 8787" not in text, "правило канала без интерфейсов линков открыто с любого интерфейса"
    assert "@link_peers4 tcp dport" not in text


def _ufw(monkeypatch, tmp_path, text):
    path = tmp_path / "ufw.conf"
    if text is not None:
        path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(nftguard, "UFW_CONF", str(path))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail(f"запущена программа: {a}"))


@pytest.mark.parametrize("text, active", [
    ("# /etc/ufw/ufw.conf\nENABLED=yes\nLOGLEVEL=low\n", True),
    ("ENABLED=no\n", False),
    ('ENABLED="yes"\n', True),
    ("  ENABLED = YES\n", True),
    ("ENABLED=no\nENABLED=yes\n", True),          # файл читает sh: действует последнее
    ("ENABLED=yes\nENABLED=no\n", False),
    ("#ENABLED=yes\nLOGLEVEL=low\n", False),
    ("", False),
])
def test_ufw_is_read_from_its_setting_without_a_program(monkeypatch, tmp_path, text, active):
    """Второй владелец правил узнаётся по настройке ufw (её пишут `ufw enable`
    и `ufw disable`), а не запуском `ufw status`."""
    _ufw(monkeypatch, tmp_path, text)
    assert nftguard.ufw_active() is active


def test_ufw_that_is_not_installed_is_not_active(monkeypatch, tmp_path):
    _ufw(monkeypatch, tmp_path, None)
    assert nftguard.ufw_active() is False


def test_ufw_setting_that_cannot_be_read_is_not_active_as_before(monkeypatch, tmp_path):
    """Не узнать (на месте файла каталог, как и при закрытых правах) — как
    прежде при отказе программы: «не активен», предупреждения нет."""
    monkeypatch.setattr(nftguard, "UFW_CONF", str(tmp_path))
    assert nftguard.ufw_active() is False


# ── firewalld: состояние юнита у службы хоста ───────────────────────────────

FIREWALLD = ("systemctl", "show", "firewalld.service")


@pytest.mark.parametrize("state, active", [("active", True), ("reloading", True), ("inactive", False),
                                           ("failed", False), ("activating", False)])
def test_firewalld_is_asked_from_the_host_service(core_inproc, monkeypatch, state, active):
    from awgbot.core.os.host import Done
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail(f"запущена программа: {a}"))
    core_inproc.host.on(FIREWALLD, Done(0, f"ActiveState={state}\nUnitFileState=enabled\nResult=success\n", ""))
    assert nftguard.firewalld_active() is active
    assert core_inproc.calls == ["unit.state"], core_inproc.calls


@pytest.mark.parametrize("name, data", [("unavailable", {"why": "absent"}), ("timeout", {"op": "unit.state"}),
                                        ("busy", {"why": "pool"}), ("invalid", {"path": "name", "why": "unknown"})])
def test_firewalld_not_known_is_not_active_as_before(monkeypatch, name, data):
    """Служба хоста не ответила — не узнать; как прежде при молчащем systemctl,
    это «не активен»: только предупреждение, которого без факта нет."""
    from awgbot.infra import coreclient
    from awgbot.proto.errors import RemoteError

    class Refusing:
        def call(self, *a, **k):
            raise RemoteError(name, data, via="core")
    coreclient.use(Refusing())
    try:
        assert nftguard.firewalld_active() is False
    finally:
        coreclient.use(None)


def test_firewalld_with_a_silent_systemd_is_not_active(core_inproc):
    from awgbot.proto.errors import ApiError
    core_inproc.host.on(FIREWALLD, ApiError("failed", {"cmd": "systemctl", "why": "timeout"}))
    assert nftguard.firewalld_active() is False


def test_the_guest_asks_nobody_about_firewalld(monkeypatch):
    from awgbot.infra import coreclient
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(coreclient, "caller", lambda: pytest.fail("гость пошёл к службе хоста"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail(f"запущена программа: {a}"))
    assert nftguard.firewalld_active() is False


# ── резолвер админа («SMB в туннеле») ───────────────────────────────────────

def _admin_dns(monkeypatch, tmp_path, installed: bool):
    from awgbot.infra import admindns
    conf = tmp_path / "admin-dns.conf"
    if installed:
        conf.write_text("listen-address=10.255.53.53\nserver=10.9.1.1\n", encoding="utf-8")
    monkeypatch.setattr(admindns, "CONF_PATH", conf)


def test_the_admin_resolver_answers_only_admin_devices(host_mode, monkeypatch, tmp_path):
    """Имена SMB локальных сетей шлюзов — только устройствам админа: :53 адреса
    резолвера админа открыт набору admin4, прочим — drop. И раньше общего
    «:53 из туннеля»: правило ниже него не действовало бы — первый accept
    пустил бы любого пользователя."""
    _admin_dns(monkeypatch, tmp_path, installed=True)
    _conf(monkeypatch)
    spec = nftguard.build_spec(["10.9.1.5"])
    assert spec.admin_dns4 == "10.255.53.53"
    lines = [ln.strip() for ln in nftguard.render(spec).splitlines()]
    i_udp = lines.index("ip daddr 10.255.53.53 udp dport 53 ip saddr @admin4 accept")
    i_tcp = lines.index("ip daddr 10.255.53.53 tcp dport 53 ip saddr @admin4 accept")
    i_drop = lines.index("ip daddr 10.255.53.53 drop")
    i_all = lines.index("ip saddr @tunnel_nets4 udp dport 53 accept")
    assert i_udp < i_drop and i_tcp < i_drop, "drop раньше разрешения — админ без имён"
    assert i_drop < i_all, "общее «:53 из туннеля» раньше правила резолвера админа — имена видят все"
    # forward: адрес только локальный — пропади он с хоста, запрос админа не
    # уходит маршрутом по умолчанию к провайдеру
    fwd = lines[lines.index("type filter hook forward priority filter; policy drop;"):]
    assert fwd.index("ip daddr 10.255.53.53 drop") == fwd.index("ct state invalid drop") + 1, \
        "в forward адрес резолвера админа не закрыт первым правилом после ct state"


def test_the_admin_resolver_rule_follows_the_address_setting(host_mode, monkeypatch, tmp_path):
    _admin_dns(monkeypatch, tmp_path, installed=True)
    _conf(monkeypatch, **{"app.client_config.admin_dns": "10.255.9.9"})
    text = nftguard.render(nftguard.build_spec(["10.9.1.5"]))
    assert "ip daddr 10.255.9.9 drop" in text and "10.255.53.53" not in text


def test_without_the_admin_resolver_there_is_no_rule(host_mode, monkeypatch, tmp_path):
    _admin_dns(monkeypatch, tmp_path, installed=False)
    _conf(monkeypatch)
    spec = nftguard.build_spec(["10.9.1.5"])
    assert spec.admin_dns4 == ""
    assert "10.255.53.53" not in nftguard.render(spec)


# ── частные адреса не уходят к провайдеру ────────────────────────────────────

_WAN_RULE = ('iifname { "awg1", "awglink" } oifname { "eth0" } ip daddr { 10.0.0.0/8, 172.16.0.0/12, '
             '192.168.0.0/16 } drop')


def test_private_destinations_never_leave_through_the_wan(host_mode, monkeypatch):
    """Адрес в туннеле в окно без таблицы awg_lan_map (ребут до старта бота,
    адреса выключены) и старая закладка на настоящий адрес сети шлюза ушли бы
    маршрутом по умолчанию к провайдеру. Правило — для всех, раньше любых
    accept по подсетям туннеля; и в форме с фильтром, и в NAT-only."""
    monkeypatch.setattr(nftguard, "wan_ifaces", lambda: ["eth0"])
    monkeypatch.setattr(nftguard, "link_ifaces", lambda: ["awglink"])
    _conf(monkeypatch, **{"app.firewall.enabled": True})
    lines = [ln.strip() for ln in nftguard.render(nftguard.build_spec(["10.9.1.5"])).splitlines()]
    fwd = lines[lines.index("chain forward {"):]
    assert fwd.index("ct state invalid drop") < fwd.index(_WAN_RULE) < fwd.index("ip saddr @tunnel_nets4 accept")
    _conf(monkeypatch, **{"app.firewall.enabled": False})
    text = nftguard.render(nftguard.build_spec([]))
    assert _WAN_RULE in [ln.strip() for ln in text.splitlines()]
    assert "policy accept" in text.split("chain forward", 1)[1], "NAT-only: политика хоста остаётся его"
    monkeypatch.setattr(nftguard, "wan_ifaces", lambda: [])
    assert "ip daddr { 10.0.0.0/8" not in nftguard.render(nftguard.build_spec([])), "внешний не найден — правила нет"


DEFAULT_ROUTES = ("ip", "-j", "route", "show", "default")


def test_the_wan_is_the_default_route_device_but_never_a_tunnel(core_inproc, monkeypatch):
    """Внешний — устройство маршрута по умолчанию основной таблицы (все
    маршруты, а не первый; со слов службы хоста); awg и линки внешними не
    бывают; мусор в имени — мимо. Своих программ бот не запускает."""
    from awgbot.core.os.host import Done
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail(f"запущена программа: {a}"))
    monkeypatch.setattr(nftguard, "_nat_exclude_ifs", lambda: ["awg1", "awglink"])
    out = json.dumps([{"dst": "default", "gateway": "203.0.113.1", "dev": "eth0"},
                      {"dst": "default", "dev": "awglink"}, {"dst": "default", "dev": "bad name;"},
                      {"dst": "default", "dev": "eth0"}, {"dst": "default", "dev": "wwan0", "metric": 700}])
    core_inproc.host.on(DEFAULT_ROUTES, Done(0, out, ""))
    assert nftguard.wan_ifaces() == ["eth0", "wwan0"]
    assert core_inproc.calls == ["route.default_devs"], core_inproc.calls
    core_inproc.host.on(DEFAULT_ROUTES, Done(0, "[]", ""))
    assert nftguard.wan_ifaces() == [], "маршрутов нет (сеть не поднята) — внешних нет, это ответ"


@pytest.mark.parametrize("answer", ["not json", 1, "absent"], ids=["garbage", "ip-failed", "no-ip"])
def test_routes_the_host_service_could_not_read_give_no_wan_as_before(core_inproc, answer):
    """Служба хоста на месте, а программа маршруты не отдала — как прежде при
    отказе своего `ip`: внешних нет, правила «частное — не в WAN» нет."""
    from awgbot.core.os.host import Done
    from awgbot.proto.errors import ApiError
    core_inproc.host.on(DEFAULT_ROUTES, {"not json": Done(0, "not json", ""), 1: Done(1, "", "netlink"),
                                         "absent": ApiError("unavailable", {"cmd": "ip"})}[answer])
    assert nftguard.wan_ifaces() == []


class _Refusing:
    def __init__(self, name, data):
        self.name, self.data = name, data

    def call(self, *a, **k):
        from awgbot.proto.errors import RemoteError
        raise RemoteError(self.name, self.data, via="core")


@pytest.mark.parametrize("name, data", [("unavailable", {"why": "absent"}), ("timeout", {"op": "route.default_devs"}),
                                        ("busy", {"why": "pool"})])
def test_a_silent_host_service_refuses_the_build_instead_of_dropping_the_wan_rule(host_mode, monkeypatch, name, data):
    """Служба хоста не ответила о маршрутах — сборка таблицы отказывает. Молча
    собранная без внешних интерфейсов таблица отличалась бы от принятой, и
    вернись служба хоста к моменту постановки, она заменила бы принятую:
    правило «частное — не в WAN» и выход зоны резерва наружу исчезли бы до
    следующей сверки."""
    from awgbot.infra import coreclient
    from awgbot.infra.nftguard import collect
    monkeypatch.setattr(nftguard, "wan_ifaces", collect.wan_ifaces)      # настоящая, а не подмена host_mode
    _conf(monkeypatch)
    coreclient.use(_Refusing(name, data))
    try:
        with pytest.raises(nftguard.GuardError) as ei:
            nftguard.build_spec(["10.9.1.5"])
        assert "служба хоста" in str(ei.value) and "core" not in str(ei.value)
        with pytest.raises(nftguard.GuardError):
            _reconcile(["10.9.1.5"])
        assert fwtrial.remove(None)[0].startswith("NAT-only форма не применена"), "снятие фильтра обязано ответить строкой"
    finally:
        coreclient.use(None)


def test_the_guest_asks_nobody_about_routes(monkeypatch):
    from awgbot.infra import coreclient
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(coreclient, "caller", lambda: pytest.fail("гость пошёл к службе хоста"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail(f"запущена программа: {a}"))
    assert nftguard.wan_ifaces() == []


def test_the_private_rule_touches_only_traffic_from_the_tunnel_and_links(host_mode, monkeypatch):
    """Проходящий трафик хоста не из туннеля (VM, резолвер VPC
    провайдера) правило не задевает — особенно в NAT-only, где политику держит
    хост: источник — только awg-интерфейсы пользователей и линки; их нет — правила
    нет вовсе."""
    monkeypatch.setattr(nftguard, "wan_ifaces", lambda: ["eth0"])
    monkeypatch.setattr(nftguard, "link_ifaces", lambda: [])
    for enabled in (True, False):
        _conf(monkeypatch, **{"app.firewall.enabled": enabled})
        rules = [ln.strip() for ln in nftguard.render(nftguard.build_spec([])).splitlines()
                 if "ip daddr { 10.0.0.0/8" in ln]
        assert rules == ['iifname { "awg1" } oifname { "eth0" } ip daddr { 10.0.0.0/8, 172.16.0.0/12, '
                         '192.168.0.0/16 } drop'], (enabled, rules)
    monkeypatch.setattr(nftguard, "_tunnel_ifs", lambda: [])
    _conf(monkeypatch, **{"app.firewall.enabled": False})
    assert "ip daddr { 10.0.0.0/8" not in nftguard.render(nftguard.build_spec([]))

