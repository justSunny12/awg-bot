"""gwguard — сторона шлюза: чтение таблицы awg_gw_guard, локальные добавки,
дрейф списка устройств админа относительно бандла."""
from __future__ import annotations

import errno
import json
import os

import pytest

from awgbot.common import config
from awgbot.core.os.host import Done
from awgbot.core.os.programs import LAN_DOMAIN, LAN_SERVICES
from awgbot.infra import gwguard
from awgbot.proto.errors import ApiError
from tests.corekit import NFT_LOAD

# таблицы шлюза читает core (`fw.gw_*`): ответы ядра — у подставного хоста core
GUARD_LIST = ("nft", "-j", "list", "table", "inet", "awg_gw_guard")
FWD_LIST = ("nft", "-j", "list", "chain", "ip", "filter", "FORWARD")
IPT_FWD = ("iptables", "-w", "2", "-S", "FORWARD")
FW_ENV = "/etc/awg-gw/firewall.env"


def _table(core, doc):
    """Ядро core отвечает на `nft -j list table inet awg_gw_guard` документом
    `doc` (None — таблицы нет, код 1)."""
    core.host.on(GUARD_LIST, Done(1, "", "Error: No such file or directory") if doc is None
                 else Done(0, json.dumps(doc), ""))


def _env_text(core):
    return core.host.files[FW_ENV].data.decode("utf-8")


def test_table_info_parses_sets_and_chains(core_inproc):
    doc = {"nftables": [
        {"metainfo": {}},
        {"set": {"name": "tunnel_nets4", "elem": [{"prefix": {"addr": "10.9.1.0", "len": 24}},
                                                   {"prefix": {"addr": "10.99.99.0", "len": 30}}]}},
        {"set": {"name": "admin4", "elem": ["10.9.1.2", {"elem": {"val": "10.9.1.3"}}]}},
        {"chain": {"name": "input"}}, {"chain": {"name": "forward"}},
    ]}
    _table(core_inproc, doc)
    info = gwguard.table_info()
    assert info["sets"]["tunnel_nets4"] == {"10.9.1.0/24", "10.99.99.0/30"}
    assert info["sets"]["admin4"] == {"10.9.1.2", "10.9.1.3"}
    assert info["chains"] == {"input", "forward"}
    assert info["masq_ifaces"] == set()
    assert info["ssh_ports"] == {}


def test_table_info_reads_the_ssh_ports_held_by_rules(core_inproc):
    """Порт в правиле для сервера по линку и в переходе на ssh_in — то, что
    таблица держит на самом деле; агент сверяет его с портом sshd."""
    doc = {"nftables": [
        {"chain": {"name": "input"}}, {"chain": {"name": "tunnel_in"}}, {"chain": {"name": "ssh_in"}},
        {"rule": {"chain": "input", "expr": [
            {"match": {"op": "==", "left": {"payload": {"protocol": "tcp", "field": "dport"}}, "right": 2222}},
            {"jump": {"target": "ssh_in"}}]}},
        {"rule": {"chain": "tunnel_in", "expr": [
            {"match": {"op": "==", "left": {"payload": {"protocol": "ip", "field": "saddr"}}, "right": "10.99.99.1"}},
            {"match": {"op": "==", "left": {"payload": {"protocol": "tcp", "field": "dport"}}, "right": 2222}},
            {"accept": None}]}},
    ]}
    _table(core_inproc, doc)
    assert gwguard.table_info()["ssh_ports"] == {"input": 2222, "tunnel_in": 2222}


def test_table_info_lists_masqueraded_interfaces(core_inproc):
    doc = {"nftables": [
        {"chain": {"name": "postrouting"}},
        {"rule": {"chain": "postrouting", "expr": [
            {"match": {"op": "==", "left": {"payload": {"protocol": "ip", "field": "saddr"}}, "right": "@tunnel_nets4"}},
            {"match": {"op": "==", "left": {"meta": {"key": "oifname"}}, "right": "end0"}},
            {"masquerade": None}]}},
        {"rule": {"chain": "postrouting", "expr": [
            {"match": {"op": "==", "left": {"meta": {"key": "oifname"}}, "right": "awg0"}},
            {"masquerade": None}]}},
        {"rule": {"chain": "forward", "expr": [
            {"match": {"op": "==", "left": {"meta": {"key": "oifname"}}, "right": "awglink"}},
            {"accept": None}]}},
    ]}
    _table(core_inproc, doc)
    assert gwguard.table_info()["masq_ifaces"] == {"end0", "awg0"}


def test_table_info_lists_the_router_masquerade_addresses(core_inproc):
    """Маскарад соседей к роутеру — правило с `ip saddr @peer_nets4` и
    `ip daddr <роутер>`: адрес идёт в router_masq; маскарад пользователей (без
    peer_nets4) и прочие правила с daddr — нет."""
    def m(left, right):
        return {"match": {"op": "==", "left": left, "right": right}}
    ip = lambda f: {"payload": {"protocol": "ip", "field": f}}           # noqa: E731
    doc = {"nftables": [
        {"rule": {"chain": "postrouting", "expr": [
            m({"meta": {"key": "iifname"}}, "awglink"), m(ip("saddr"), "@peer_nets4"),
            m(ip("daddr"), "192.168.1.1"), {"masquerade": None}]}},
        {"rule": {"chain": "postrouting", "expr": [
            m(ip("saddr"), "@tunnel_nets4"), m({"meta": {"key": "oifname"}}, "end0"), {"masquerade": None}]}},
        {"rule": {"chain": "forward", "expr": [
            m(ip("saddr"), "@peer_nets4"), m(ip("daddr"), "192.168.1.9"), {"accept": None}]}},
    ]}
    _table(core_inproc, doc)
    info = gwguard.table_info()
    assert info["router_masq"] == {"192.168.1.1"} and info["masq_ifaces"] == {"end0"}, info
    doc["nftables"] = doc["nftables"][1:]
    _table(core_inproc, doc)
    assert gwguard.table_info()["router_masq"] == set(), "правила нет — пусто"


def test_table_info_none_when_absent(core_inproc):
    _table(core_inproc, None)
    assert gwguard.table_info() is None


def test_extra_roundtrip_and_validation(core_inproc):
    assert gwguard.read_extra() == []
    gwguard.write_extra(["10.9.1.7", "192.168.1.0/24"])
    assert gwguard.read_extra() == ["10.9.1.7", "192.168.1.0/24"]
    text = _env_text(core_inproc)
    assert 'ADMIN_IPS_EXTRA="10.9.1.7 192.168.1.0/24"' in text, "формат sh-переменной для юнита"
    import pytest
    with pytest.raises(ValueError):
        gwguard.write_extra(["not-an-ip"])


def test_unit_admin_ips_reads_the_bundle_value(core_inproc, monkeypatch):
    from tests.corekit import File
    from tests.unit._gw_unit_common import UNIT_FILE
    monkeypatch.setattr(config, "GW_UNIT", "awg-link-gw.service")
    core_inproc.host.files[UNIT_FILE] = File(
        b'[Service]\nEnvironment=LINK_IF=awglink\nEnvironment="ADMIN_IPS=10.9.1.2 10.9.1.3"\n', 0o600)
    assert gwguard.unit_admin_ips() == ["10.9.1.2", "10.9.1.3"]


def test_forward_policy_from_foreign_chain(core_inproc):
    doc = {"nftables": [{"chain": {"name": "FORWARD", "policy": "drop"}}]}
    core_inproc.host.on(FWD_LIST, Done(0, json.dumps(doc), ""))
    assert gwguard.iptables_forward_policy() == "drop"
    core_inproc.host.on(FWD_LIST, Done(1, "", "Error: No such file or directory"))
    assert gwguard.iptables_forward_policy() is None


# ── firewall.env целиком: порт, фильтр, адреса снаружи ───────────────────────

def test_env_keeps_unknown_lines_and_validates_values(core_inproc):
    from tests.corekit import File
    core_inproc.host.files[FW_ENV] = File('# старый файл\nADMIN_IPS_EXTRA="10.9.1.7"\nFOO="bar"\n'.encode(), 0o644)
    gwguard.write_env(SSH_PORT="2222", SSH_FILTER="1",
                      SSH_ALLOW="home2.dyn.example 203.0.113.7/32", SSH_ALLOW_RESOLVED="198.51.100.4")
    env = gwguard.read_env()
    assert env["ADMIN_IPS_EXTRA"] == "10.9.1.7" and env["FOO"] == "bar", "чужое сохраняется"
    assert env["SSH_PORT"] == "2222" and env["SSH_FILTER"] == "1"
    assert env["SSH_ALLOW"] == "home2.dyn.example 203.0.113.7/32"
    text = _env_text(core_inproc)
    assert 'SSH_PORT="2222"' in text and text.startswith("# awg-bot"), "формат sh для юнита"
    assert gwguard.read_extra() == ["10.9.1.7"]
    for bad in ({"SSH_PORT": "70000"}, {"SSH_PORT": "22a"}, {"SSH_ALLOW": "2001:db8::1 ok; rm -rf /"},
                {"SSH_ALLOW_RESOLVED": "home.example.org"}, {"NOPE": "1"},
                # файл исполняется sh: scope id v6 и «имена» с ведущей цифрой не проходят
                {"ADMIN_IPS_EXTRA": "fe80::1%$(id)"}, {"SSH_ALLOW": "12345"}, {"SSH_ALLOW": "1.2.3.4.5"}):
        with pytest.raises(ValueError):
            gwguard.write_env(**bad)
    assert gwguard.read_env()["SSH_PORT"] == "2222", "отказ ничего не пишет"
    gwguard.write_env(SSH_FILTER="0", SSH_PORT="")
    assert gwguard.read_env()["SSH_FILTER"] == "0" and gwguard.read_env()["SSH_PORT"] == ""


def test_set_sync_writes_one_transaction_only_on_drift(core_inproc):
    """Набор приводит core одной транзакцией по тому, что стоит в ядре сейчас
    (`info` агента ему не нужен): совпало — ни одной записи; пересечения
    схлопнуты до записи; набора нет (старая обвязка) — молча False."""
    sets = {"ssh_allow4": ["203.0.113.7", {"prefix": {"addr": "198.51.100.0", "len": 24}}], "server4": []}
    loads = []

    def listing(argv, stdin):
        return Done(0, json.dumps({"nftables": [{"set": {"name": k, "elem": v}} for k, v in sets.items()]}), "")

    def load(argv, stdin):
        loads.append(stdin.decode())
        return Done(0, "", "")
    core_inproc.host.on(GUARD_LIST, listing)
    core_inproc.host.on(NFT_LOAD, load)
    info = {"sets": {"ssh_allow4": {"203.0.113.7", "198.51.100.0/24"}, "server4": set()}, "chains": set()}
    assert gwguard.set_sync("ssh_allow4", {"203.0.113.7/32", "198.51.100.0/24"}, info) is False
    assert not loads, "совпало — ни одной записи в ядро"
    assert gwguard.set_sync("ssh_allow4", {"203.0.113.7", "198.51.100.4"}, info) is True
    assert loads[-1] == ("flush set inet awg_gw_guard ssh_allow4\n"
                         "add element inet awg_gw_guard ssh_allow4 { 198.51.100.4, 203.0.113.7 }\n")
    assert gwguard.set_sync("server4", set(), info) is False
    # пересечения схлопываются до записи: nft отвергает «conflicting intervals»
    assert gwguard.set_sync("ssh_allow4", {"203.0.113.0/24", "203.0.113.7", "203.0.112.0/24"}, info) is True
    assert loads[-1].splitlines()[1].endswith("{ 203.0.112.0/23 }")
    assert gwguard.set_sync("server4", {"198.51.100.10"}, info) is True
    del sets["server4"]
    assert gwguard.set_sync("server4", {"198.51.100.10"}, info) is False, "старая обвязка без набора — молча"
    sets["server4"] = []
    core_inproc.host.on(NFT_LOAD, Done(1, "", "Error: Could not process rule: File exists\n"))
    with pytest.raises(gwguard.GwGuardError, match="File exists"):
        gwguard.set_sync("server4", {"198.51.100.11"}, info)


def test_server_host_prefers_the_live_endpoint(monkeypatch, tmp_path):
    monkeypatch.setattr(gwguard, "_endpoint_host", lambda iface: "203.0.113.10")
    assert gwguard.server_host() == "203.0.113.10"
    monkeypatch.setattr(gwguard, "_endpoint_host", lambda iface: "")
    conf = tmp_path / "awglink.conf"
    conf.write_text("[Peer]\nPublicKey = x\nEndpoint = vpn.example.org:51820\n")
    monkeypatch.setattr(config, "GW_LINK_CONF", str(conf))
    assert gwguard.server_host() == "vpn.example.org"
    monkeypatch.setattr(config, "GW_LINK_CONF", str(tmp_path / "none.conf"))
    assert gwguard.server_host() == ""


def test_collapse_and_overlaps():
    assert gwguard.collapse(["203.0.113.0/24", "203.0.113.7", "home.example.org", "198.51.100.4"]) \
        == ["198.51.100.4", "203.0.113.0/24"]
    assert gwguard.overlaps("203.0.113.7", ["198.51.100.0/24", "203.0.113.0/24"]) == "203.0.113.0/24"
    assert gwguard.overlaps("203.0.113.0/24", ["203.0.113.7"]) == "203.0.113.7", "и подсеть поверх адреса"
    assert gwguard.overlaps("203.0.113.7", ["home.example.org"]) == ""


def test_lan_nets_are_the_link_scope_routes_of_the_default_interface(core_inproc):
    """Подсети локального интерфейса (маршруты scope link интерфейса маршрута по
    умолчанию) — то, что скрипт кладёт в lan4; агент сверяет их на тике (DHCP
    роутера мог сменить подсеть) и по ним же не даёт AllowedIPs линка пересечь
    локальную сеть. Чтения хоста идут через core: процессов у агента нет."""
    core_inproc.host.on(("ip", "-j", "route", "show", "default"),
                        Done(0, json.dumps([{"dst": "default", "gateway": "192.168.1.1", "dev": "end0"}]), ""))
    core_inproc.host.on(("ip", "-j", "route", "show", "dev", "end0", "scope", "link"),
                        Done(0, json.dumps([{"dst": "192.168.1.0/24"}, {"dst": "192.168.1.0/24"},
                                            {"dst": "10.42.0.0/16"}]), ""))
    core_inproc.host.on(("ip", "-j", "route", "show", "dev", "wlan0", "scope", "link"), Done(0, "[]", ""))
    assert gwguard.lan_nets() == ["192.168.1.0/24", "10.42.0.0/16"]
    assert gwguard.lan_nets("wlan0") == []


# ── статистика апстримов dnsmasq (servers.bind) ─────────────────────────────

DIG = ("dig",)


def test_upstream_stats_reads_sent_and_failed_per_server(core_inproc):
    """`dig servers.bind CH TXT` у dnsmasq — «отправлено / отказов» по каждому
    апстриму. Запрос идёт в 127.0.0.1 классом CHAOS и наружу не уходит;
    программу запускает core."""
    core_inproc.host.on(DIG, Done(0, '"10.9.1.1#53 1234 5"\n"1.1.1.1#53@awg0 7 7"\n', ""))
    assert gwguard.upstream_stats() == {"10.9.1.1#53": (1234, 5), "1.1.1.1#53@awg0": (7, 7)}
    argv = core_inproc.host.commands()[0]
    assert argv[0] == "dig" and "@127.0.0.1" in argv and argv[-3:] == ("servers.bind", "CH", "TXT"), (
        f"спросили не dnsmasq и не статистику: {argv}")


def test_upstream_stats_on_an_empty_answer_is_an_empty_dict(core_inproc):
    core_inproc.host.on(DIG, Done(0, "", ""))
    assert gwguard.upstream_stats() == {}
    core_inproc.host.on(DIG, Done(0, ";; connection timed out; no servers could be reached\n", ""))
    assert gwguard.upstream_stats() == {}, "текст ошибки dig разобран как статистика"


def test_upstream_stats_is_none_when_dig_cannot_answer(core_inproc):
    """dig нет, завис или вернул ошибку — «нечем проверить», а не пустая
    статистика и не исключение посреди тика монитора."""
    core_inproc.host.on(DIG, ApiError("unavailable", {"cmd": "dig"}))
    assert gwguard.upstream_stats() is None
    core_inproc.host.on(DIG, ApiError("failed", {"cmd": "dig", "why": "timeout"}))
    assert gwguard.upstream_stats() is None
    core_inproc.host.on(DIG, Done(9, '"10.9.1.1#53 1 0"\n', ""))
    assert gwguard.upstream_stats() is None


# ── наши ACCEPT в чужом ip filter FORWARD ────────────────────────────────────

def test_forward_accepts_lists_our_interface_rules(core_inproc):
    """Раздел 3a скрипта открывает транзит своим интерфейсам в цепочке, где
    чужой файервол поставил DROP. Правила с условиями — чужие, в счёт не идут."""
    out = ("-P FORWARD DROP\n"
           "-A FORWARD -o awglink -j ACCEPT\n"
           "-A FORWARD -i awglink -j ACCEPT\n"
           "-A FORWARD -i awg0 -j ACCEPT\n"
           "-A FORWARD -j ufw-user-forward\n"
           "-A FORWARD -i br0 ! -o br0 -j ACCEPT\n"
           "-A FORWARD -o eth0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT\n")
    core_inproc.host.on(IPT_FWD, Done(0, out, ""))
    assert gwguard.forward_accepts() == {"o:awglink", "i:awglink", "i:awg0"}
    assert IPT_FWD in core_inproc.host.commands(), core_inproc.host.commands()


def test_forward_accepts_knows_the_tagged_rules_of_3a(core_inproc):
    """С меткой `awg-bot` (п.3a, откат снимает только помеченные) — то же наше
    правило; иная метка — чужое. Иначе на каждом шлюзе за чужим файерволом —
    ложная красная проверка «политика FORWARD»."""
    out = ("-P FORWARD DROP\n"
           "-A FORWARD -o awglink -m comment --comment awg-bot -j ACCEPT\n"
           '-A FORWARD -i awglink -m comment --comment "awg-bot" -j ACCEPT\n'
           "-A FORWARD -i eth0 -m comment --comment docker -j ACCEPT\n")
    core_inproc.host.on(IPT_FWD, Done(0, out, ""))
    assert gwguard.forward_accepts() == {"o:awglink", "i:awglink"}


def test_forward_accepts_without_iptables_is_empty(core_inproc):
    core_inproc.host.on(IPT_FWD, Done(0, "-P FORWARD DROP\n-A FORWARD -i awglink -j ACCEPT\n", ""))
    assert gwguard.forward_accepts() == {"i:awglink"}, "подмена не дошла до core"
    core_inproc.host.on(IPT_FWD, ApiError("unavailable", {"cmd": "iptables"}))
    assert gwguard.forward_accepts() == set()


def test_forward_accepts_that_could_not_be_read_are_unknown_not_empty(core_inproc):
    """Цепочка FORWARD не прочиталась (iptables завис, замок xtables занят) —
    None, а не пустой набор: пустой при чужом DROP — красная проверка «транзит
    перекрыт», которой нет."""
    core_inproc.host.on(IPT_FWD, Done(0, "-P FORWARD DROP\n-A FORWARD -i awglink -j ACCEPT\n", ""))
    assert gwguard.forward_accepts() == {"i:awglink"}, "подмена не дошла до core"
    core_inproc.host.on(IPT_FWD, ApiError("failed", {"cmd": "iptables", "why": "timeout", "tail": ""}))
    assert gwguard.forward_accepts() is None, "срок iptables прочитан как «разрешений нет»"
    core_inproc.host.on(IPT_FWD, Done(4, "", "Another app is currently holding the xtables lock."))
    assert gwguard.forward_accepts() is None, "занятый замок xtables прочитан как «разрешений нет»"


_HANG = ApiError("failed", {"cmd": "awg-lan", "why": "timeout", "tail": ""})     # помощник снят хостом core по сроку
_NO_SCRIPT = "отсутствует скрипт — «🚑 Восстановить»; не поможет — обнови агента шлюза: скрипты приезжают с ним"


@pytest.fixture()
def lan_helpers(core_inproc, monkeypatch, tmp_path):
    """Помощники локальной сети у core (их запускает он); у агента — отметка,
    что скрипт своих списков на диске есть."""
    here = tmp_path / "awg-lan-domain.sh"
    here.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(gwguard, "LAN_DOMAIN_SCRIPT", str(here))
    monkeypatch.setattr(gwguard.lan, "JOB_POLL_S", 0)
    return core_inproc.lan


@pytest.mark.parametrize("there,msg", [(False, _NO_SCRIPT), (True, "скрипт не ответил за 150 с")])
def test_run_lan_services_turns_a_missing_or_hanging_script_into_a_reason(core_inproc, lan_helpers, there, msg):
    """Скрипта записей нет (обвязка до 3.1.0) или он завис — агент не падает, а
    отдаёт серверу понятную причину: она станет строкой карточки слота. В
    таймауте — тот срок, что реально ждали (его держит core), а не число из
    вызова."""
    if there:
        lan_helpers.put()
        core_inproc.host.on((LAN_SERVICES,), _HANG)
    assert gwguard.run_lan_services("", timeout=90) == (False, msg)
    assert [e.timeout for e in lan_helpers.runs] == ([float(gwguard.LAN_SCRIPT_TIMEOUT)] if there else [])


@pytest.mark.parametrize("there,msg", [(False, _NO_SCRIPT), (True, "скрипт не ответил за 150 с")])
def test_run_lan_domain_turns_a_missing_or_hanging_script_into_a_reason(core_inproc, lan_helpers, there, msg):
    """Кнопка «В туннель» на шлюзе без скрипта или с зависшим скриптом: человек
    видит, что делать, а не «[Errno 2]» или сырой отказ срока."""
    if there:
        lan_helpers.put()
        core_inproc.host.on((LAN_DOMAIN,), _HANG)
    assert gwguard.run_lan_domain("add", ["example.com"], timeout=150) == (False, msg)


@pytest.mark.parametrize("err,text", [
    (errno.ENOSPC, "нет места на диске"),
    (errno.EROFS, "диск только для чтения"),
    (errno.EACCES, "нет прав на запись"),
    (errno.EPERM, "нет прав на запись"),
    (errno.ENOENT, "директория не найдена"),
    (errno.ENOTDIR, "директория не найдена"),
    (errno.EIO, "ошибка ввода-вывода диска"),
    (errno.EDQUOT, "исчерпана дисковая квота"),
    (errno.EEXIST, "директория не найдена"),          # на месте каталога — файл
    (errno.EMFILE, "ошибка записи (EMFILE)"),
    (None, "ошибка записи"),
    (99999, "ошибка записи"),
])
def test_os_error_text_names_the_cause_without_errno_noise(err, text):
    """Отказ записи файла на шлюзе уходит в карточку слота на ВПС: там нужна
    причина словами («нет места на диске»), а не «[Errno 28] No space left on
    device: '/var/lib/…'» с путём шлюза. Незнакомый код — имя кода, без кода —
    просто «ошибка записи», без висящих скобок."""
    e = (OSError(err, os.strerror(err), "/var/lib/awg-gw/own-lists.new") if err is not None
         else OSError("что-то"))
    got = gwguard.os_error_text(e)
    assert got == text, f"errno={err}: {got!r}"
    assert "/var/lib" not in got and "Errno" not in got, f"сырой текст исключения в причине: {got!r}"


def test_os_error_text_reads_the_code_of_real_subclasses(tmp_path):
    """Настоящие исключения open() — подклассы OSError с errno: разбор по коду,
    а не по классу. Файл внутри файла — ENOTDIR, как при сломанном каталоге
    состояния."""
    blocker = tmp_path / "blocker"; blocker.write_text("x", encoding="utf-8")
    try:
        open(blocker / "f", "w")
    except OSError as e:
        assert gwguard.os_error_text(e) == "директория не найдена", e
    else:
        pytest.fail("файл внутри файла открылся на запись")


def test_both_list_scripts_wait_longer_than_the_lock(lan_helpers):
    """Скрипты своих списков и записей SMB ждут lists.lock до 60 с: срок их
    прогона длиннее на рабочий шаг — иначе вместо «обновление ещё идёт» человек
    получал бы таймаут, а снятие между записью файлов и рестартом оставляло бы
    dnsmasq без рестарта. Проверяем срок, с которым помощник запускает core."""
    lan_helpers.put()
    assert gwguard.run_lan_domain("del", ["example.com"])[0] and gwguard.run_lan_services("")[0]
    seen = [e.timeout for e in lan_helpers.runs]
    assert seen == [gwguard.LAN_SCRIPT_TIMEOUT] * 2 and gwguard.LAN_SCRIPT_TIMEOUT >= 60 + 90, seen


def test_avahi_browse_available_follows_the_program_at_core(core_inproc):
    """Есть ли `avahi-browse` — со слов core (`dns.mdns_ready`): программы у
    агента нет ни одной."""
    core_inproc.host.on(("avahi-browse", "--version"), ApiError("unavailable", {"cmd": "avahi-browse"}))
    assert gwguard.avahi_browse_available() is False
    core_inproc.host.on(("avahi-browse", "--version"), Done(0, "avahi-browse 0.8\n", ""))
    assert gwguard.avahi_browse_available() is True


def test_the_peer_services_file_is_where_the_helper_writes_it():
    """Агент сверяет стоящий файл по этому пути, помощник пишет его в свой
    conf-dir: разойдись имена — агент на каждой доставке считал бы файл новым
    и перезапускал dnsmasq соседней сети."""
    from pathlib import Path
    script = (Path(__file__).resolve().parents[2] / "install" / "routing-gw-setup.sh").read_text(encoding="utf-8")
    assert gwguard.PEER_SERVICES_CONF == f"{gwguard.DNSMASQ_D}/awg-gw-peer-services.conf"
    assert 'CONF="$D/awg-gw-peer-services.conf"' in script
    assert 'PEER_SVC_CONF="$DNSMASQ_D/awg-gw-peer-services.conf"' in script


def test_unit_lines_are_read_fresh_after_every_rewrite(core_inproc):
    """Кэша текста юнита у агента больше нет — строки отдаёт core каждым
    вопросом: юнит, переписанный тем же размером в тот же миг (генератор,
    канал), читается новым, а снесённый — пустым, а не прежним текстом из
    памяти (прежний кэш по mtime и размеру на Linux путал две такие записи)."""
    from tests.corekit import File
    from tests.unit._gw_unit_common import UNIT_FILE
    files = core_inproc.host.files
    files[UNIT_FILE] = File(b"[Service]\nEnvironment=LAN_MODE=1\n", 0o600)
    assert gwguard.unit_env("LAN_MODE") == "1"
    files[UNIT_FILE] = File(b"[Service]\nEnvironment=LAN_MODE=0\n", 0o600)
    assert gwguard.unit_env("LAN_MODE") == "0", "прочитан прежний текст юнита"
    del files[UNIT_FILE]
    assert gwguard.unit_env("LAN_MODE") == "" and gwguard.client_subnet() == ""


def test_uplink_interface_comes_from_the_script_status_before_autodetect(core_inproc, monkeypatch):
    """Аплинк решил скрипт обвязки при применении: вопросы автодетекта на
    каждый тик — лишние. Мусор в файле статуса — автодетект как раньше."""
    monkeypatch.setattr(config, "GW_UPLINK_IF", "")
    monkeypatch.setattr(gwguard, "script_status", lambda: {"UPLINK_IF": "awg0"})
    assert gwguard.uplink_interface() == "awg0"
    assert core_inproc.calls == [], f"автодетект пошёл: {core_inproc.calls}"
    monkeypatch.setattr(gwguard, "script_status", lambda: {"UPLINK_IF": "x y; rm"})
    core_inproc.host.on(("awg", "show", "interfaces"), Done(0, "awglink awg1\n", ""))
    assert gwguard.uplink_interface() == "awg1"


DEFAULT = ("ip", "-j", "route", "show", "default")


def _default(core, routes):
    core.host.on(DEFAULT, Done(0, json.dumps(routes), ""))


def test_default_route_dev_reads_ip_json(core_inproc):
    _default(core_inproc, [{"dst": "default", "dev": "br0", "gateway": "192.168.1.1"}])
    assert gwguard.default_route_dev() == "br0"
    _default(core_inproc, [])
    assert gwguard.default_route_dev() == ""


@pytest.mark.parametrize("routes, want", [
    ([{"dst": "default", "gateway": "192.168.1.1", "dev": "eth0"}], "192.168.1.1"),
    ([{"dst": "default", "gateway": "10.0.0.254", "dev": "br0"},
      {"dst": "default", "gateway": "10.0.0.1", "dev": "wlan0", "metric": 600}], "10.0.0.254"),
    ([{"dst": "default", "nexthops": [{"gateway": "172.16.0.1", "dev": "eth0"}]}], "172.16.0.1"),
    ([{"dst": "default", "dev": "ppp0", "scope": "link"}], ""),
    ([{"dst": "default", "via": {"family": "inet6", "host": "fe80::1"}, "dev": "eth0"}], ""),
    ([{"dst": "default", "gateway": "192.168.1.256", "dev": "eth0"}], ""),
    ([], ""),
], ids=["via", "first-of-two", "nexthop", "no-via", "via-inet6", "bad", "none"])
def test_default_route_via_is_the_router_like_the_script_takes_it(core_inproc, routes, want):
    """Адрес роутера агент берёт так же, как скрипт обвязки (ROUTER4): первый
    via маршрута по умолчанию, только IPv4 — иначе сверка с правилом всегда
    расходилась бы и тик дёргал обвязку зря."""
    _default(core_inproc, routes)
    assert gwguard.default_route_via() == want


def test_default_route_is_one_parse_for_device_and_gateway(core_inproc):
    """Интерфейс и шлюз маршрута по умолчанию — одним вопросом (тик берёт
    оба); маршрута нет вовсе — present False, это не «нет шлюза»."""
    _default(core_inproc, [{"dst": "default", "gateway": "192.168.1.1", "dev": "br0"}])
    assert gwguard.default_route() == {"present": True, "dev": "br0", "via": "192.168.1.1"}
    assert core_inproc.host.commands() == [DEFAULT], core_inproc.host.commands()
    _default(core_inproc, [{"dst": "default", "dev": "ppp0"}])
    assert gwguard.default_route() == {"present": True, "dev": "ppp0", "via": ""}
    _default(core_inproc, [])
    assert gwguard.default_route() == {"present": False, "dev": "", "via": ""}


def test_is_timeout_recognises_only_the_timeout_refusal():
    """Срок узнаётся по коду итога, а не по его словам: слова о сроке без кода — не срок,
    код с любыми словами — срок."""
    words = f"юнит обвязки {gwguard.TIMEOUT_MARK} 90 с"
    assert gwguard.is_timeout(gwguard.Ran(False, words, why=gwguard.TIMEOUT))
    assert gwguard.is_timeout(gwguard.Ran(False, "любые слова", why=gwguard.TIMEOUT))
    assert not gwguard.is_timeout(gwguard.Ran(False, "systemctl не запустился: нет", why=gwguard.REFUSED))
    assert not gwguard.is_timeout(gwguard.Ran(False, words, why=gwguard.REFUSED))
    assert not gwguard.is_timeout((False, words)) and not gwguard.is_timeout(words) and not gwguard.is_timeout("")
