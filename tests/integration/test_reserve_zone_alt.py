"""Линки шлюзов этого сервера к зоне второго, когда второй сменил адрес: подстановка адреса
зоны (`zone.alt` записи слота, session/gwside.py). Второй сервер назвал адрес зоны один раз
(`slots_ok`) и заново не называет; адрес, на котором его держит линк пары, — строка
`Endpoint` конфига линка пары (её пишет правило «запомнить адрес»).

Мир — как у tests/integration/test_reserve_gw_links.py (один сервис играет обе стороны
обмена `slots` → `slots_ok`), снимки шлюзов и конфиг линка пары — подмены.

Цена ошибки: подстановка не ставится — шлюзы без резерва-зоны до смены состава слотов:
при падении сервера не голосуют; ставится при живом линке — рабочий линк к резерву
переезжает на адрес линка пары (исходящий адрес второго сервера может быть другим);
снимается по «линк ожил» — линк возвращается на мёртвый адрес и ложится снова, по кругу.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.session.gwside import zone_alt, zone_alt_set
from awgbot.domain import gwcfg
from awgbot.util import wgconf
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import test_reserve_gw_links as _links

pytestmark = pytest.mark.integration
rsv, both = rc.rsv, _links.both

MOVED = "203.0.113.7"
PAIR_CONF = "[Interface]\nPrivateKey = DUMMY\n\n[Peer]\nPublicKey = DUMMY\nEndpoint = {ep}\n"


@pytest.fixture()
def zone(both, monkeypatch):
    """Стороны зоны получены (`zone.host` — прежний адрес второго сервера); шлюзы на связи с резервом."""
    _links._exchange(both)
    both.snaps = {1: {"rsv": {"seen": "ok"}}, 2: {"rsv": {"seen": "ok"}}}
    both.pair_ep = f"{rc.HOST_A}:47101"
    both.conf_reads = 0

    def conf() -> str:
        both.conf_reads += 1
        return PAIR_CONF.format(ep=both.pair_ep)
    monkeypatch.setattr(both, "gwlink_snapshot", lambda slot: both.snaps.get(slot, {}))
    monkeypatch.setattr(both, "gwlink_session",
                        lambda slot: {"since": "x", "caps": ["cfg1", "rsv1"] if slot != 3 else ["cfg1"]})
    monkeypatch.setattr(both, "_pair_conf_text", conf)
    eventkit.take(both)
    return both


def _alt(s, slot: int) -> str:
    return str(((s.reserve_gw_links()[str(slot)].get("zone") or {}).get("alt") or {}).get("ip") or "")


def _endpoint(s, slot: int) -> str:
    gw = next(g for g in s.db.gateways() if g.id == slot)
    return wgconf.parse(s.gwcfg_reserve(gw)["link"]["conf"]).get("Peer", "Endpoint")


def _port(s, slot: int) -> int:
    return int(s.reserve_gw_links()[str(slot)]["zone"]["port"])


# ── правило ──────────────────────────────────────────────────────────────────

def _links_of(**alts) -> dict:
    return {k: {"priv": "DUMMY", "zone": {"host": "198.51.100.7", "port": 45000, **({"alt": {"ip": v}} if v else {})}}
            for k, v in alts.items()}


def test_the_rule_sets_only_for_a_down_link_and_a_different_address():
    links = _links_of(a="", b="")
    assert zone_alt(links, MOVED, {"a"}, "T") == ["a"]
    assert links["a"]["zone"]["alt"] == {"ip": MOVED, "at": "T"} and "alt" not in links["b"]["zone"]
    assert zone_alt(links, MOVED, {"a"}, "T2") is None, "та же подстановка записана снова"
    assert zone_alt(_links_of(a=""), "198.51.100.7", {"a"}, "T") is None, "адрес совпал с названным — подставлять нечего"
    assert zone_alt(_links_of(a=""), "", {"a"}, "T") is None, "адреса линка пары нет — подставлять нечего"
    assert zone_alt(_links_of(a=""), MOVED, set(), "T") is None, "линк жив — не трогать"


def test_the_rule_keeps_the_substitution_when_the_link_came_alive_and_drops_it_when_addresses_met():
    links = _links_of(a=MOVED)
    assert zone_alt(links, MOVED, set(), "T") is None and zone_alt_set(links)
    assert zone_alt(links, "", set(), "T") is None and zone_alt_set(links), "адрес не прочитан — не повод снимать"
    assert zone_alt(links, "198.51.100.7", set(), "T") == [] and not zone_alt_set(links)


def test_the_rule_follows_a_newer_address_only_while_the_link_is_down():
    links = _links_of(a=MOVED)
    assert zone_alt(links, "203.0.113.99", set(), "T") is None
    assert zone_alt(links, "203.0.113.99", {"a"}, "T") == ["a"] and links["a"]["zone"]["alt"]["ip"] == "203.0.113.99"


# ── такт и раздел документа ──────────────────────────────────────────────────

def test_a_living_link_is_never_moved_and_the_pair_config_is_not_even_read(zone):
    zone.pair_ep = f"{MOVED}:47101"
    zone.reserve_gw_links_tick()
    assert not _alt(zone, 1) and not _alt(zone, 2)
    assert zone.conf_reads == 0, "конфиг линка пары читается каждым тактом без повода"
    assert _endpoint(zone, 1) == f"{rc.HOST_A}:{_port(zone, 1)}"


@pytest.mark.parametrize("seen", [{"seen": "down"}, {"seen": "absent"}])
def test_a_down_link_gets_the_pair_link_address_with_the_same_port(zone, seen):
    zone.pair_ep = f"{MOVED}:47101"
    zone.snaps[2] = {"rsv": seen}
    zone.reserve_gw_links_tick()
    assert _alt(zone, 2) == MOVED and not _alt(zone, 1)
    assert _endpoint(zone, 2) == f"{MOVED}:{_port(zone, 2)}", "порт зоны — прежний, не порт линка пары"
    assert _endpoint(zone, 1) == f"{rc.HOST_A}:{_port(zone, 1)}"
    gw = next(g for g in zone.db.gateways() if g.id == 2)
    sec = zone.gwcfg_reserve(gw)
    gwcfg.check_reserve(gwcfg.parse({"gen": 1, "hash": "ab" * 8, "reserve": sec})["sections"]["reserve"])


def test_the_section_print_changes_with_the_substitution(zone):
    gw = next(g for g in zone.db.gateways() if g.id == 2)
    before = gwcfg.reserve_print(zone.gwcfg_reserve(gw))
    zone.pair_ep = f"{MOVED}:47101"
    zone.snaps[2] = {"rsv": {"seen": "down"}}
    zone.reserve_gw_links_tick()
    assert gwcfg.reserve_print(zone.gwcfg_reserve(gw)) != before, "раздел с новым адресом не уедет шлюзу"


def test_the_link_coming_alive_keeps_the_substitution(zone):
    zone.pair_ep = f"{MOVED}:47101"
    zone.snaps[2] = {"rsv": {"seen": "down"}}
    zone.reserve_gw_links_tick()
    zone.snaps[2] = {"rsv": {"seen": "ok"}}
    zone.reserve_gw_links_tick()
    assert _alt(zone, 2) == MOVED


def test_the_same_address_or_a_name_in_the_pair_config_changes_nothing(zone):
    zone.snaps[2] = {"rsv": {"seen": "down"}}
    zone.pair_ep = "vpn-b.example.net:47101"               # имя вписал администратор — это не адрес ядра
    zone.reserve_gw_links_tick()
    assert not _alt(zone, 2)


def test_an_unreadable_pair_config_changes_nothing(zone, monkeypatch):
    zone.pair_ep = f"{MOVED}:47101"
    zone.snaps[2] = {"rsv": {"seen": "down"}}
    zone.reserve_gw_links_tick()

    def refused() -> str:
        raise OSError("служба хоста не ответила")
    monkeypatch.setattr(zone, "_pair_conf_text", refused)
    zone.reserve_gw_links_tick()
    assert _alt(zone, 2) == MOVED, "не прочитав конфиг, такт снял подстановку"


def test_a_new_zone_side_from_the_peer_drops_the_substitution(zone):
    zone.pair_ep = f"{MOVED}:47101"
    zone.snaps[2] = {"rsv": {"seen": "down"}}
    zone.reserve_gw_links_tick()
    body = zone.reserve_slots_body() or {"slots": [{"slot": int(k), "pub": v["pub"], "psk": v["psk"]}
                                                    for k, v in zone.reserve_gw_links().items()]}
    zone.reserve_slots_ok_in(zone.reserve_slots_in(body["slots"])["slots"])
    assert not _alt(zone, 2) and _endpoint(zone, 2) == f"{rc.HOST_A}:{_port(zone, 2)}"


def test_the_addresses_meeting_drops_the_substitution(zone):
    zone.pair_ep = f"{MOVED}:47101"
    zone.snaps[2] = {"rsv": {"seen": "down"}}
    zone.reserve_gw_links_tick()
    links = zone.reserve_gw_links()
    for rec in links.values():
        rec["zone"]["host"] = MOVED                         # второй сервер назвал этот же адрес стороной зоны
        rec["zone"]["alt"] = rec["zone"].get("alt") or {"ip": MOVED, "at": "T"}
    zone.rsv_put("rsv_gw_links", links)
    zone.snaps[2] = {"rsv": {"seen": "ok"}}
    zone.reserve_gw_links_tick()
    assert not _alt(zone, 1) and not _alt(zone, 2)


def test_without_the_pair_the_record_goes_whole(zone):
    zone.pair_ep = f"{MOVED}:47101"
    zone.snaps[2] = {"rsv": {"seen": "down"}}
    zone.reserve_gw_links_tick()
    zone.rsv_clear_all()
    assert zone.reserve_gw_links() == {}
