"""Адреса сторон линка пары на сервисах: правило «запомнить адрес второй стороны» медленного
такта, поле `you` слова `st` и сверка своего адреса по нему.

Ядро — подставная служба хоста (`core_inproc`, интерфейсы AWG `Awg`: пир линка пары с
адресом, рукопожатием и счётчиком), скрипт линка пары — модель `PairHost`
(tests/integration/_reserve_common.py), которой здесь добавлен режим `--set-endpoint`.

Цена ошибки: адрес второй стороны не записан — после перезагрузки сервера с новым
адресом линк пары лежит бессрочно (пакет, журнал и переезд кнопкой не идут), лечится
только сопряжением заново; записан мимолётный адрес (пакет, доставленный с чужого
адреса) — линк после перезагрузки стучится не туда; переподъём линка на каждой записи
рвёт канал пары; слово о смене своего адреса, повторённое на каждое `st` или
сказанное серверу с двумя адресами, — администратор перестаёт читать уведомления, а
несказанное — запись DNS при возврате смотрит на старый адрес.
"""
from __future__ import annotations

import re
import time

import pytest

from awgbot.agent.reserve.session import endpoint
from awgbot.common import pairid1, settings
from awgbot.common.compat import COMPAT_FLOOR
from awgbot.domain.services.reserve import compat
from awgbot.domain.services.types import ServiceError
from awgbot.proto import events as ev
from awgbot.util import pairproto
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration._reserve_common import PEER_ADMIN

pytestmark = pytest.mark.integration
rsv = rc.rsv

OWN = "198.51.100.4"           # записанный адрес этого сервера
PEER = "192.0.2.10:47101"      # откуда ядро видит вторую сторону
MOVED = "203.0.113.7:47101"    # она же после смены адреса


def _st(**over) -> dict:
    body = {"ready": True, "name": "Beta", "version": "4.0.0", "caps": list(compat.CAPS), "gen": 0, "ports": [45871],
            "self": rc.HOST_B, "out": "home", "in": "idle", "pkg": {"gen": 0, "fp": ""},
            "admin_id": PEER_ADMIN, "admin_opened": False, "gw": True, "floor": COMPAT_FLOOR}
    body.update(over)
    return body


class Link:
    """Пир линка пары в ядре подставного хоста и запись адреса скриптом (модель)."""

    def __init__(self, services, rsv, core_inproc):
        self.services, self.rsv = services, rsv
        self.awg = core_inproc.awg()
        text = rsv.conf.read_text(encoding="utf-8")
        self.pub = re.search(r"^PublicKey = (\S+)", text.split("[Peer]", 1)[1], re.M).group(1)
        self.awg.kernel["awgpair"] = {self.pub: ["10.99.98.1/32"]}
        self.rx = 1000
        self.writes: list[str] = []
        real = rsv.run

        def run(mode, env=None):
            if mode == "--set-endpoint":
                rsv.runs.append((mode, dict(env or {})))
                if mode in rsv.fail:
                    raise ServiceError(f"скрипт линка пары ({mode}) не отработал: {rsv.fail[mode]}")
                ep = env["PAIR_ENDPOINT"]
                conf = re.sub(r"^Endpoint = .*\n", "", rsv.conf.read_text(encoding="utf-8"), flags=re.M)
                rsv.conf.write_text(conf.replace("PersistentKeepalive", f"Endpoint = {ep}\nPersistentKeepalive"),
                                    encoding="utf-8")
                self.writes.append(ep)
                return {}
            return real(mode, env)
        services._run_pair_script = run

    def seen(self, ep: str, *, age: int = 10, grow: int = 300) -> None:
        """Ядро видит вторую сторону с `ep`, рукопожатие `age` с назад, `rx` вырос на `grow`."""
        self.rx += grow
        self.awg.live[self.pub] = (ep, int(time.time()) - age, self.rx, 99)

    def conf_ep(self) -> str:
        m = re.search(r"^Endpoint = (\S+)", self.rsv.conf.read_text(encoding="utf-8"), re.M)
        return m.group(1) if m else ""

    def tick(self) -> list:
        return self.services.reserve_endpoint_tick()


@pytest.fixture()
def link(services, rsv, core_inproc):
    """Пригласивший после сопряжения (первая сессия на новых ключах была); в его конфиге
    адреса второй стороны нет."""
    rc.pair_as_inviter(services, rsv)
    services.rsv_update("rsv_peer_state", confirmed=True)
    eventkit.take(services)
    lk = Link(services, rsv, core_inproc)
    assert lk.conf_ep() == "", "условие теста: у пригласившего адреса второй стороны нет"
    return lk


def _told(services, kind: str) -> list:
    return [e for e in eventkit.take(services) if e.kind == kind]


def _modes(rsv) -> list[str]:
    return [m for m in rsv.modes if m != "--set-endpoint"]


# ── правило «запомнить адрес» ────────────────────────────────────────────────

def test_the_same_fresh_address_twice_with_rx_growing_is_written_once_without_a_word(services, link):
    before = _modes(link.rsv)
    link.seen(PEER)
    assert link.tick() == [] and link.writes == [], "записано с первого взгляда"
    link.seen(PEER)
    link.tick()
    assert link.writes == [PEER] and link.conf_ep() == PEER
    assert _modes(link.rsv) == before, "правило позвало другой режим скрипта (переподъём линка)"
    assert not _told(services, ev.evt_reservePair_peer_address_changed), "первая запись — без слова"
    link.seen(PEER)
    link.tick()
    link.seen(PEER)
    link.tick()
    assert link.writes == [PEER], "адрес, который уже в конфиге, переписан снова"
    assert not services.reserve_peer_state().get("seen_ep")


def test_one_sighting_is_not_enough(link):
    link.seen(PEER)
    link.tick()
    link.seen(MOVED)
    link.tick()
    link.seen(PEER)
    link.tick()
    assert link.writes == [], "адрес, виденный не два такта подряд, записан"


def test_no_growth_of_rx_writes_nothing(link):
    link.seen(PEER)
    link.tick()
    link.seen(PEER, grow=0)
    link.tick()
    assert link.writes == [], "пир молчит, а адрес записан"
    link.seen(PEER)
    link.tick()
    assert link.writes == [PEER], "после роста rx второй взгляд подряд — запись"


@pytest.mark.parametrize("age", [endpoint.HANDSHAKE_FRESH_S + 30, 10_000])
def test_a_stale_handshake_writes_nothing(link, age):
    link.seen(PEER, age=age)
    link.tick()
    link.seen(PEER, age=age)
    link.tick()
    assert link.writes == []
    assert not link.services.reserve_peer_state().get("seen_ep"), "несвежий адрес запомнен"


def test_nothing_during_an_invitation(services, link):
    link.seen(PEER)
    link.tick()
    from datetime import timedelta
    from awgbot.util import timeutil
    services.rsv_update("rsv_invite", id="0123456789abcdef", state="waiting",
                        expires=(timeutil.now() + timedelta(hours=1)).isoformat())
    assert services.reserve_invite_live(), "условие теста: приглашение идёт"
    link.seen(PEER)
    link.tick()
    assert link.writes == []


def test_nothing_before_the_first_session_on_the_new_keys(services, link):
    services.rsv_update("rsv_peer_state", confirmed=False)
    link.seen(PEER)
    link.tick()
    link.seen(PEER)
    link.tick()
    assert link.writes == []


def test_a_new_port_of_the_same_address_is_written_without_a_word(services, link):
    link.seen(PEER)
    link.tick()
    link.seen(PEER)
    link.tick()
    new_port = PEER.replace(":47101", ":51820")
    link.seen(new_port)
    link.tick()
    link.seen(new_port)
    link.tick()
    assert link.writes == [PEER, new_port]
    assert not _told(services, ev.evt_reservePair_peer_address_changed)


def test_a_new_address_is_written_and_said_once(services, link):
    link.seen(PEER)
    link.tick()
    link.seen(PEER)
    link.tick()
    eventkit.take(services)
    link.seen(MOVED)
    link.tick()
    link.seen(MOVED)
    link.tick()
    assert link.writes == [PEER, MOVED]
    told = _told(services, ev.evt_reservePair_peer_address_changed)
    assert len(told) == 1 and told[0].fields == {"peer": "Beta", "addr": MOVED.split(":")[0]}, told
    assert told[0].role == "admin"
    link.seen(MOVED)
    link.tick()
    assert not _told(services, ev.evt_reservePair_peer_address_changed), "сказано второй раз"


def test_a_restart_between_two_ticks_keeps_the_count_while_the_record_is_fresh(services, link):
    link.seen(PEER)
    link.tick()
    for k in [k for k in services.__dict__ if k.startswith("_rsv")]:
        services.__dict__.pop(k)                         # память процесса — с нуля, как после перезапуска
    link.seen(PEER)
    link.tick()
    assert link.writes == [PEER], "после перезапуска понадобился третий взгляд"


def test_an_old_record_from_before_a_restart_starts_the_count_again(services, link):
    link.seen(PEER)
    link.tick()
    seen = dict(services.reserve_peer_state()["seen_ep"])
    seen["at"] = float(seen["at"]) - endpoint.SEEN_FRESH_S - 1
    services.rsv_update("rsv_peer_state", seen_ep=seen)
    link.seen(PEER)
    link.tick()
    assert link.writes == [], "запись старше двух тактов сошла за «подряд»"
    link.seen(PEER)
    link.tick()
    assert link.writes == [PEER]


def test_a_refused_write_is_retried_on_the_next_tick(services, link):
    link.rsv.fail["--set-endpoint"] = "ОШИБКА: идёт смена ключей"
    link.seen(PEER)
    link.tick()
    link.seen(PEER)
    assert link.tick() == [] and link.conf_ep() == ""
    del link.rsv.fail["--set-endpoint"]
    link.seen(PEER)
    link.tick()
    assert link.writes == [PEER]


def test_a_name_in_the_config_is_left_as_it_is(services, link):
    text = link.rsv.conf.read_text(encoding="utf-8")
    link.rsv.conf.write_text(text.replace("PersistentKeepalive", "Endpoint = vpn-b.example.net:47101\n"
                                                                 "PersistentKeepalive"), encoding="utf-8")
    for _ in range(3):
        link.seen(PEER)
        link.tick()
    assert link.writes == [] and link.conf_ep() == "vpn-b.example.net:47101"


def test_an_unread_link_is_not_a_missing_address(services, link, core_inproc):
    from awgbot.core.os.host import Done
    link.seen(PEER)
    link.tick()
    services.__dict__["_rsv_you"] = "192.0.2.10"
    core_inproc.host.on(("awg", "show"), Done(1, "", "Unable to access interface: No such device"))
    link.tick()
    assert services.reserve_peer_state().get("seen_ep"), "не прочитано — а запомненное стёрто"
    assert services.reserve_you_st() == "192.0.2.10", "не прочитано — а «где я её вижу» стёрто"


# ── поле you ─────────────────────────────────────────────────────────────────

def test_my_st_says_where_i_see_the_other_side(services, link):
    assert "you" not in services.reserve_st_body(), "до первого взгляда сказано то, чего не знаю"
    link.seen(PEER)
    link.tick()
    body = services.reserve_st_body()
    assert body["you"] == PEER.split(":")[0]
    pairproto.check(pairproto.PAIR_PROTO, "st", body, pairproto.INVITER)
    link.seen(PEER, age=endpoint.HANDSHAKE_FRESH_S + 30)
    link.tick()
    assert "you" not in services.reserve_st_body(), "не вижу её — а адрес в st остался"


def test_a_changed_you_makes_the_st_go_again(services, link):
    link.seen(PEER)
    link.tick()
    assert services.reserve_st_if_changed() is not None
    assert services.reserve_st_if_changed() is None
    link.seen(MOVED)
    link.tick()
    body = services.reserve_st_if_changed()
    assert body is not None and body["you"] == MOVED.split(":")[0]


def test_the_trimmed_st_does_not_carry_you(services, link):
    link.seen(PEER)
    link.tick()
    body = services.reserve_st_body(peer_caps=pairid1.prior_caps(list(compat.caps())))
    assert pairid1.CAP not in pairid1.prior_caps(list(compat.caps())), "условие теста: вторая сторона без id1"
    assert "you" not in body


# ── сверка своего адреса ─────────────────────────────────────────────────────

@pytest.fixture()
def own(services, link):
    settings.set_value("app.network.self_host", OWN)
    return services


def test_a_mismatch_that_appeared_is_said_once(own):
    own.reserve_st_in(_st(you=OWN))
    assert not _told(own, ev.evt_reservePair_own_address_differs)
    own.reserve_st_in(_st(you="203.0.113.7"))
    told = _told(own, ev.evt_reservePair_own_address_differs)
    assert len(told) == 1 and told[0].fields == {"peer": "Beta", "seen": "203.0.113.7", "own": OWN}, told
    assert told[0].role == "admin"
    own.reserve_st_in(_st(you="203.0.113.7"))
    own.reserve_st_in(_st(you="203.0.113.8"))
    assert not _told(own, ev.evt_reservePair_own_address_differs), "сказано на каждое st"
    assert settings.get("app.network.self_host") == OWN, "собственный адрес правится словом второй стороны"


def test_a_mismatch_from_the_start_is_never_said(own):
    """Сервер с двумя адресами: исходящий линка пары — не тот, что у пользователей."""
    for you in ("203.0.113.7", "203.0.113.7", "203.0.113.9"):
        own.reserve_st_in(_st(you=you))
    assert not _told(own, ev.evt_reservePair_own_address_differs)


def test_back_to_matching_and_off_again_is_said_again(own):
    own.reserve_st_in(_st(you=OWN))
    own.reserve_st_in(_st(you="203.0.113.7"))
    assert len(_told(own, ev.evt_reservePair_own_address_differs)) == 1
    own.reserve_st_in(_st(you=OWN))
    assert not _told(own, ev.evt_reservePair_own_address_differs)
    own.reserve_st_in(_st(you="203.0.113.7"))
    assert len(_told(own, ev.evt_reservePair_own_address_differs)) == 1, "новое расхождение не сказано"


def test_fixing_the_own_address_ends_the_mismatch(own):
    own.reserve_st_in(_st(you=OWN))
    own.reserve_st_in(_st(you="203.0.113.7"))
    eventkit.take(own)
    settings.set_value("app.network.self_host", "203.0.113.7")
    own.reserve_st_in(_st(you="203.0.113.7"))
    assert own.rsv_get("rsv_view")["self_seen"]["ok"] is True
    assert not _told(own, ev.evt_reservePair_own_address_differs)


@pytest.mark.parametrize("you", [None, "", "vpn-a.example.org", "198.51.100.4:47101", 7, "2001:db8::1"])
def test_a_missing_or_strange_you_changes_nothing(own, you):
    own.reserve_st_in(_st(you=OWN))
    mark = own.rsv_get("rsv_view")["self_seen"]
    own.reserve_st_in(_st() if you is None else _st(you=you))
    assert own.rsv_get("rsv_view")["self_seen"] == mark
    assert not _told(own, ev.evt_reservePair_own_address_differs)


def test_the_own_name_is_compared_by_its_last_resolution_without_resolving_or_writing(own, monkeypatch):
    from awgbot.util import dnsapi
    monkeypatch.setattr(dnsapi, "read_system", lambda *_a, **_k: pytest.fail("сверка пошла в резолвер"))
    monkeypatch.setattr(dnsapi, "read_authoritative", lambda *_a, **_k: pytest.fail("сверка пошла в резолвер"))
    settings.set_value("app.network.self_host", "alpha.example.org")
    own.rsv_update("rsv_dns", own_last=OWN, own_last_host="alpha.example.org")
    dns_before = own.rsv_get("rsv_dns")
    own.reserve_st_in(_st(you=OWN))
    own.reserve_st_in(_st(you="203.0.113.7"))
    told = _told(own, ev.evt_reservePair_own_address_differs)
    assert len(told) == 1 and told[0].fields["own"] == OWN
    assert own.rsv_get("rsv_dns") == dns_before, "сверка записала состояние записи"


def test_an_unknown_own_address_compares_nothing(own):
    """Имя адреса для пользователей без своего адреса: при переезде оно указывает на резерв."""
    settings.set_value("app.network.self_host", "")
    settings.set_value("app.network.server_host", "vpn-a.example.org")
    own.rsv_update("rsv_dns", own_last=OWN, own_last_host="vpn-a.example.org")
    own.reserve_st_in(_st(you=OWN))
    own.reserve_st_in(_st(you="203.0.113.7"))
    assert not own.rsv_get("rsv_view").get("self_seen")
    assert not _told(own, ev.evt_reservePair_own_address_differs)


def test_the_mark_survives_a_restart(own):
    own.reserve_st_in(_st(you=OWN))
    for k in [k for k in own.__dict__ if k.startswith("_rsv")]:
        own.__dict__.pop(k)
    own.reserve_st_in(_st(you="203.0.113.7"))
    assert len(_told(own, ev.evt_reservePair_own_address_differs)) == 1
