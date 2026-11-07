"""Модуль common/smbdns: записи обзора сервисов SMB соседних сетей для dnsmasq
(DNS-SD) — один рендер на резолвер администратора на сервере (его файл пишет
core), получателя на шлюзе и проверки.

Цена ошибки. Рендер, разошедшийся с прежним хотя бы на байт, — файл на всех
серверах «изменился» после обновления: рестарт резолвера администратора без
причины, а на шлюзе — повторная доставка записей соседям. Две записи с одной
меткой хоста или одним именем инстанса (регистр не в счёт — dnsmasq приводит к
нижнему) — один сервер с двумя целями: Finder ведёт то к одному NAS, то к
другому. Строка рендера вне построчного белого списка (`gwservices.LINE_RES`)
— помощник записей на шлюзе отвергает файл целиком, и имена не ложатся
никогда. Форма записи, пропустившая краевой пробел или заглавную метку, —
запись, которую core принял, а получатель выбросил бы: на двух сторонах разные
списки.
"""
from __future__ import annotations

import pytest

from awgbot.common import smbdns
from awgbot.domain import gwservices

pytestmark = pytest.mark.unit

DIGEST = "0123456789abcdef"
NETS = ["10.8.1.0/24", "10.8.1.7/32", "10.8.1.0/24"]


def _r(n="NASPi5", h="naspi5", a="10.240.1.10", p=445) -> dict:
    return {"n": n, "h": h, "a": a, "p": p}


ITEMS = [_r(), _r(n="naspi5", a="10.240.1.11"), _r(n="Time Machine", h="naspi5-2", a="10.241.68.20", p=10445)]

# Текст прежнего рендера (`gwservices.render_dnsmasq` до переноса в общий
# модуль) для ITEMS и NETS — байт в байт
GOLDEN = """\
# OWNER
# hash=0123456789abcdef
local=/awg.internal/
ptr-record=b._dns-sd._udp.0.1.8.10.in-addr.arpa,awg.internal
ptr-record=lb._dns-sd._udp.0.1.8.10.in-addr.arpa,awg.internal
ptr-record=b._dns-sd._udp.7.1.8.10.in-addr.arpa,awg.internal
ptr-record=lb._dns-sd._udp.7.1.8.10.in-addr.arpa,awg.internal
ptr-record=b._dns-sd._udp.awg.internal,awg.internal
ptr-record=lb._dns-sd._udp.awg.internal,awg.internal
ptr-record=_services._dns-sd._udp.awg.internal,_smb._tcp.awg.internal
ptr-record=_smb._tcp.awg.internal,"NASPi5._smb._tcp.awg.internal"
srv-host="NASPi5._smb._tcp.awg.internal",naspi5.awg.internal,445
txt-record="NASPi5._smb._tcp.awg.internal",""
host-record=naspi5.awg.internal,10.240.1.10
ptr-record=_smb._tcp.awg.internal,"naspi5 2._smb._tcp.awg.internal"
srv-host="naspi5 2._smb._tcp.awg.internal",naspi5-2.awg.internal,445
txt-record="naspi5 2._smb._tcp.awg.internal",""
host-record=naspi5-2.awg.internal,10.240.1.11
ptr-record=_smb._tcp.awg.internal,"Time Machine._smb._tcp.awg.internal"
srv-host="Time Machine._smb._tcp.awg.internal",naspi5-2-2.awg.internal,10445
txt-record="Time Machine._smb._tcp.awg.internal",""
host-record=naspi5-2-2.awg.internal,10.241.68.20
"""


def _whitelisted(text: str) -> list[str]:
    """Строки текста вне построчного белого списка помощника на шлюзе."""
    return [ln for ln in text.splitlines() if ln and not any(p.fullmatch(ln) for p in gwservices.LINE_RES)]


# ── рендер ───────────────────────────────────────────────────────────────────
def test_render_is_byte_for_byte_the_former_text():
    """Перенос в общий модуль текст не меняет: тот же файл после обновления —
    резолвер администратора не перезапускается, получатель на шлюзе не
    получает записи заново."""
    text = smbdns.render(ITEMS, smbdns.zones_of(NETS), "# OWNER", DIGEST)
    assert text == GOLDEN, text


def test_the_domain_wrapper_gives_the_same_text_as_the_common_render():
    """`gwservices.render_dnsmasq` (получатель на шлюзе, экраны сервера) —
    тот же рендер: разойдись они, экран показывал бы не тот файл, что встал."""
    items = [{"t": "_smb._tcp", **r} for r in ITEMS]
    assert gwservices.render_dnsmasq(items, NETS, DIGEST, owner="# OWNER") == GOLDEN


def test_render_of_nothing_is_an_empty_string():
    """Записей нет — пустая строка: файл снимается, а не пишется с одним
    `local=` (который отрезал бы домен обзора от апстрима впустую)."""
    assert smbdns.render([], smbdns.zones_of(NETS), "# OWNER", DIGEST) == ""
    assert smbdns.render([], [], "# OWNER", "") == ""


def test_the_first_two_lines_are_the_owner_and_the_digest():
    text = smbdns.render([_r()], [], "# кто владелец", "beef")
    assert text.splitlines()[:3] == ["# кто владелец", "# hash=beef", "local=/awg.internal/"], text
    assert text.endswith("\n") and not text.endswith("\n\n"), repr(text[-5:])


def test_without_zones_the_browse_domain_is_still_announced_in_itself():
    """Подсетей нет — строк обратных зон нет, а домен обзора в самом себе
    объявлен: клиент, который знает `awg.internal`, находит серверы."""
    text = smbdns.render([_r()], [], "# OWNER", DIGEST)
    assert "in-addr.arpa" not in text, text
    assert "ptr-record=b._dns-sd._udp.awg.internal,awg.internal" in text.splitlines()


def test_host_labels_stay_unique_even_against_a_label_that_came_with_a_suffix():
    """`naspi5`, `naspi5` и пришедшая `naspi5-2`: вторая — `naspi5-2`, третья
    не получает занятую метку второй раз."""
    text = smbdns.render(ITEMS, [], "# OWNER", DIGEST)
    hosts = [ln.split("=", 1)[1].split(",")[0] for ln in text.splitlines() if ln.startswith("host-record=")]
    assert hosts == ["naspi5.awg.internal", "naspi5-2.awg.internal", "naspi5-2-2.awg.internal"], hosts


def test_instance_names_stay_unique_regardless_of_case():
    items = [_r(n="NAS", h="a", a="10.240.1.1"), _r(n="nas", h="b", a="10.240.1.2"),
             _r(n="Nas", h="c", a="10.240.1.3")]
    text = smbdns.render(items, [], "# OWNER", DIGEST)
    srv = [ln.split("=", 1)[1].rsplit(",", 2)[0] for ln in text.splitlines() if ln.startswith("srv-host=")]
    assert srv == ['"NAS._smb._tcp.awg.internal"', '"nas 2._smb._tcp.awg.internal"',
                   '"Nas 3._smb._tcp.awg.internal"'], srv
    assert len({s.lower() for s in srv}) == 3, srv


def test_a_full_list_of_longest_colliding_records_stays_inside_the_whitelist():
    """Предел записей у получателя (`MAX_PEER`) с одним и тем же именем в 63
    знака и одной меткой в 63 знака: суффикс до `-64` / ` 64` укладывается в 63
    знака, все метки и имена разные, каждая строка — из белого списка."""
    name, host = "N" * 63, "h" * 63
    items = [_r(n=name, h=host, a=f"10.240.{i // 200}.{i % 200 + 1}") for i in range(smbdns.MAX_PEER)]
    text = smbdns.render(items, smbdns.zones_of(NETS), "# OWNER", DIGEST)
    assert _whitelisted(text) == [], _whitelisted(text)[:3]
    hosts = [ln.split("=", 1)[1].split(",")[0] for ln in text.splitlines() if ln.startswith("host-record=")]
    names = [ln.split(",", 1)[0] for ln in text.splitlines() if ln.startswith("txt-record=")]
    assert len(set(hosts)) == len(set(n.lower() for n in names)) == smbdns.MAX_PEER, "метки или имена совпали"
    assert max(len(h.split(".")[0]) for h in hosts) <= 63


def test_every_line_rendered_from_shaped_records_passes_the_line_whitelist():
    """Построчный белый список (`gwservices.LINE_RES`) и форма записи
    (`shaped`) — одно и то же правило: файл, собранный из записей по форме,
    проходит его целиком — и у core, и у помощника на шлюзе. Скрипт
    резолвера администратора в этом больше не участвует."""
    items = [_r(n="A", h="a", a="0.0.0.0", p=1), _r(n="Time_Machine-2", h="tm-1", a="255.255.255.255", p=65535),
             _r(n=" ".join(["x"] * 32), h="0", a="192.168.1.10", p=445), _r(n="_-_", h="a-b-c", a="10.0.0.1")]
    assert all(smbdns.shaped(r["n"], r["h"], r["a"], r["p"]) for r in items)
    text = smbdns.render(items, smbdns.zones_of(["192.168.68.0/23", "10.0.0.0/8", "10.8.1.255/32"]), "# x", DIGEST)
    assert _whitelisted(text) == [] and gwservices.lines_ok(text), _whitelisted(text)


# ── зоны ─────────────────────────────────────────────────────────────────────
def test_zones_of_keep_the_order_and_drop_repeats():
    """Одна зона дважды — две одинаковые пары строк; две подсети в одной зоне
    (`/24` и её адрес с маской) — одна зона."""
    assert smbdns.zones_of(["10.8.1.0/24", "10.8.1.77/24", "10.8.2.5/32", "10.8.1.0/24"]) == [
        "0.1.8.10.in-addr.arpa", "5.2.8.10.in-addr.arpa"]
    assert smbdns.zones_of([]) == []


@pytest.mark.parametrize("net,zone", [("192.168.68.0/24", "0.68.168.192.in-addr.arpa"),
                                      ("192.168.69.0/23", "0.68.168.192.in-addr.arpa"),
                                      ("10.8.1.7/32", "7.1.8.10.in-addr.arpa"),
                                      (" 10.0.0.0/8 ", "0.0.0.10.in-addr.arpa")])
def test_reverse_zone_is_the_network_address_reversed(net, zone):
    assert smbdns.reverse_zone(net) == zone


# ── форма записи ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name,host,addr,port", [
    ("N", "a", "10.0.0.1", 1),
    ("N" * 63, "h" * 63, "10.0.0.1", 65535),
    ("Time Machine", "nas-1", "192.168.1.10", 445),
    ("a_b-c 9", "0", "0.0.0.0", 445),
], ids=["shortest", "longest", "space-inside", "underscore-digit-label"])
def test_shaped_takes_records_on_the_edges(name, host, addr, port):
    assert smbdns.shaped(name, host, addr, port) is True


@pytest.mark.parametrize("name,host,addr,port", [
    ("", "nas", "10.0.0.1", 445),
    ("N" * 64, "nas", "10.0.0.1", 445),
    (" NAS", "nas", "10.0.0.1", 445),
    ("NAS ", "nas", "10.0.0.1", 445),
    ("NA  S", "nas", "10.0.0.1", 445),
    ('NA"S', "nas", "10.0.0.1", 445),
    ("NAS,x", "nas", "10.0.0.1", 445),
    ("NAS\nserver=/x/1.1.1.1", "nas", "10.0.0.1", 445),
    ("Сервер", "nas", "10.0.0.1", 445),
    ("NAS", "", "10.0.0.1", 445),
    ("NAS", "NAS", "10.0.0.1", 445),
    ("NAS", "nas.local", "10.0.0.1", 445),
    ("NAS", "-nas", "10.0.0.1", 445),
    ("NAS", "nas-", "10.0.0.1", 445),
    ("NAS", "h" * 64, "10.0.0.1", 445),
    ("NAS", "nas", "10.0.0", 445),
    ("NAS", "nas", "10.0.0.256", 445),
    ("NAS", "nas", "fe80::1", 445),
    ("NAS", "nas", "10.0.0.1", 0),
    ("NAS", "nas", "10.0.0.1", 65536),
    ("NAS", "nas", "10.0.0.1", True),
    ("NAS", "nas", "10.0.0.1", "445"),
    (None, "nas", "10.0.0.1", 445),
    ("NAS", None, "10.0.0.1", 445),
], ids=["name-empty", "name-64", "name-leading-space", "name-trailing-space", "name-double-space",
        "name-quote", "name-comma", "name-newline", "name-cyrillic", "host-empty", "host-upper", "host-dot",
        "host-leading-dash", "host-trailing-dash", "host-64", "addr-short", "addr-octet", "addr-ipv6",
        "port-0", "port-65536", "port-bool", "port-str", "name-none", "host-none"])
def test_shaped_refuses_anything_else(name, host, addr, port):
    """Каждое поле записи идёт в строку конфига резолвера от root: кавычка,
    запятая, перевод строки — чужое поле или чужая директива; заглавная метка
    или краевой пробел — запись, которую получатель (`gwservices.clean`)
    выбросил бы."""
    assert smbdns.shaped(name, host, addr, port) is False, (name, host, addr, port)


def test_the_form_agrees_with_what_the_receiver_keeps():
    """Запись по форме `shaped` переживает чистку получателя
    (`gwservices.clean`) без изменений, а отвергнутая формой — выбрасывается
    ею: иначе core и шлюз держали бы разные списки одних и тех же серверов."""
    good = [_r(n="N" * 63, h="h" * 63), _r(n="Time Machine", h="tm", a="10.240.1.11", p=10445)]
    bad = [_r(n=" NAS", a="10.240.1.20"), _r(n="NA  S", a="10.240.1.21"), _r(h="NAS", a="10.240.1.22"),
           _r(h="nas.local", a="10.240.1.23"), _r(a="10.240.1.24", p=0)]
    kept = gwservices.clean([{"t": "_smb._tcp", **r} for r in good + bad], ["0.0.0.0/0"])
    assert [{k: r[k] for k in ("n", "h", "a", "p")} for r in kept] == good, kept
    assert [smbdns.shaped(r["n"], r["h"], r["a"], r["p"]) for r in good + bad] == [True] * 2 + [False] * 5
