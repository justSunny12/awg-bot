"""Сервер, чей публичный адрес сменился, на сервисах: снимок шлюза с полем `srv_ep` → ключ
слота → документ слота с адресом, по которому шлюз дошёл; слово администратору одно на
адрес (общее с наблюдением второго сервера пары); правка собственного адреса в настройках
снимает подстановки и доставляет документы сразу. В конце — сквозной сценарий на двух
базах серверов и агенте шлюза.

Хост сервера — стенд доставки документа (tests/integration/test_gwcfg_delivery.py: файлы
линка во временном каталоге), настройки — настоящие (`settings.set_value`, перечитывание
файла), ядро линков — подставная служба хоста (`core_inproc`).

Цена ошибки: документ с записанным (мёртвым) адресом возвращает линк шлюза, только что
дошедшего по новому, — по кругу до подключения заново; подстановка, которую не снять
правкой `network.self_host`, — два источника адреса; слово о смене адреса на каждый снимок
— администратор перестаёт читать уведомления; повторная доставка того же документа после
его применения — перезапуск линка шлюза без конца.
"""
from __future__ import annotations

import base64
import json
import time

import pytest

from awgbot.agent.gw.reserve import vote
from awgbot.agent.reserve.session.gwaddr import Hints
from awgbot.common import config, settings, wgconf
from awgbot.common.gwchan import id1
from awgbot.domain.services import Services
from awgbot.domain.services.gwchannel.common import chan
from awgbot.infra import quoprobe
from awgbot.infra.db import Database
from awgbot.proto import events as ev
from awgbot.util import nets, pairproto
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import test_gwcfg_delivery as _delivery
from tests.unit import test_gwsnapshot as _snapstand

pytestmark = pytest.mark.integration

host, slot = _delivery.host, _delivery.slot
_gw = _delivery._gw


def _neighbour(services, host) -> None:
    """Второй слот со своим источником конфига линка (адрес — в его /30)."""
    _delivery._neighbour(services, ["192.168.70.0/24"])
    (host.root / "gw-awglink2.conf").write_text(_delivery.LINK.replace("10.99.99.2/30", "10.99.99.6/30"),
                                                encoding="utf-8")


def _endpoint2(services) -> str:
    gw = services.db.gateway(2)
    text = services.gwcfg_link_conf(gw, services.gwcfg_env(gw))
    assert text, services.gwcfg_link_error(2)
    return wgconf.parse(text).get("Peer", "Endpoint")

OLD, NEW, WRONG = "198.51.100.4", "203.0.113.7", "203.0.113.99"
LIVE_PORT = 51821


@pytest.fixture()
def srv(services, slot):
    """Сервер со слотом; собственный адрес записан прежний."""
    settings.set_value("app.network.self_host", OLD)
    services.touched = []
    services.channel_touch = lambda: services.touched.append(1)
    eventkit.take(services)
    return services


def _snap(services, *, slot_id: int = 1, rev: int = 1, **fields) -> None:
    assert services.gwlink_snapshot_in(slot_id, {"agent_version": "4.9.0", "rev": rev, **fields}, rev, True)


def _key(services, slot_id: int = 1) -> dict:
    raw = services.db.get_state(f"gwlink_srv_ep_{slot_id}")
    return json.loads(raw) if raw else {}


def _endpoint(services, slot_id: int = 1) -> str:
    gw = services.db.gateway(slot_id)
    return wgconf.parse(chan(services).cfg.desired(gw)["link"]["conf"]).get("Peer", "Endpoint")


def _told(services) -> list:
    return [e for e in eventkit.take(services) if e.kind == ev.evt_reservePair_own_address_differs]


# ── ключ и документ ──────────────────────────────────────────────────────────

def test_the_document_of_the_slot_follows_the_address_its_gateway_proved(srv, host):
    _neighbour(srv, host)
    assert _endpoint(srv) == f"{OLD}:{LIVE_PORT}"
    uplink = chan(srv).cfg.desired(_gw(srv))["uplink"]
    _snap(srv, srv_ep=NEW)
    assert _key(srv)["ip"] == NEW
    assert _endpoint(srv) == f"{NEW}:{LIVE_PORT}"
    assert chan(srv).cfg.desired(_gw(srv))["uplink"] == uplink, "аплинк ушёл за адресом линка"
    assert _endpoint2(srv).startswith(f"{OLD}:"), "адрес шлюза слота 1 в документе слота 2"
    assert settings.get("app.network.self_host") == OLD, "записанный собственный адрес правится словом шлюза"


def test_the_applied_document_is_not_delivered_again(srv):
    had = srv.gwcfg_doc(_gw(srv))
    stands = {"gen": had["gen"], **had["prints"]}
    _snap(srv, cfg=stands)
    assert srv.gwcfg_due(_gw(srv)) is None, "условие теста: до смены адреса шлюз стоит на желаемом"
    _snap(srv, rev=2, srv_ep=NEW, cfg=stands)
    due = srv.gwcfg_due(_gw(srv))
    assert due is not None and f"{NEW}:{LIVE_PORT}" in due["link"]["conf"], "документ с новым адресом не уходит"
    doc = srv.gwcfg_doc(_gw(srv))
    _snap(srv, rev=3, srv_ep=NEW, cfg={"gen": doc["gen"], **doc["prints"]})
    assert srv.gwcfg_due(_gw(srv)) is None, "круг «документ → применение → снимок» не сошёлся по отпечаткам"


def test_a_snapshot_without_the_field_and_the_own_address_behave_as_agreed(srv):
    _snap(srv, srv_ep=NEW)
    _snap(srv, rev=2)
    assert _key(srv)["ip"] == NEW, "снимок без поля снял подстановку"
    _snap(srv, rev=3, srv_ep=OLD)
    assert not _key(srv) and _endpoint(srv) == f"{OLD}:{LIVE_PORT}"


def test_a_removed_slot_takes_the_key_with_it(srv):
    _snap(srv, srv_ep=NEW)
    srv.gwlink_forget(1)
    assert not _key(srv)


def test_the_own_name_is_compared_by_its_resolution(srv, monkeypatch):
    settings.set_value("app.network.self_host", "alpha.example.org")
    answers = {"alpha.example.org": NEW}
    monkeypatch.setattr(nets, "resolve4", lambda name, timeout=3.0: answers.get(name, ""))
    _snap(srv, srv_ep=NEW)
    assert not _key(srv) and not _told(srv), "имя разрешается в тот же адрес — расхождения нет"
    assert _endpoint(srv) == f"alpha.example.org:{LIVE_PORT}"


def test_an_unresolved_own_name_decides_nothing(srv, monkeypatch):
    settings.set_value("app.network.self_host", "alpha.example.org")
    monkeypatch.setattr(nets, "resolve4", lambda name, timeout=3.0: "")
    _snap(srv, srv_ep=NEW)
    assert not _key(srv) and not _told(srv)


# ── слово администратору ─────────────────────────────────────────────────────

def test_the_gateway_variant_is_said_once_per_address(srv):
    _snap(srv, srv_ep=NEW)
    (told,) = _told(srv)
    assert told.variant == "gateway" and told.role == "admin"
    assert told.fields == {"gateway": {"id": 1, "name": told.fields["gateway"]["name"]}, "seen": NEW, "own": OLD}
    assert told.fields["gateway"]["name"]
    _snap(srv, rev=2, srv_ep=NEW)
    _snap(srv, rev=3, srv_ep=NEW)
    assert not _told(srv), "сказано на каждый снимок"
    _snap(srv, rev=4, srv_ep=WRONG)
    assert [e.fields["seen"] for e in _told(srv)] == [WRONG], "о другом адресе не сказано"


def _st(you: str) -> dict:
    from tests.integration.test_reserve_pair_endpoint import _st as st
    return st(you=you)


@pytest.fixture()
def paired(srv):
    rc.pair_row(srv)
    eventkit.take(srv)
    return srv


def test_the_pair_and_the_gateways_do_not_say_the_same_address_twice(paired):
    paired.reserve_st_in(_st(OLD))
    paired.reserve_st_in(_st(NEW))
    assert [e.variant for e in _told(paired)] == ["pair"]
    _snap(paired, srv_ep=NEW)
    assert not _told(paired), "шлюз повторил слово второго сервера"


def test_the_gateway_first_then_the_pair_is_one_word_too(paired):
    paired.reserve_st_in(_st(OLD))
    _snap(paired, srv_ep=NEW)
    assert [e.variant for e in _told(paired)] == ["gateway"]
    paired.reserve_st_in(_st(NEW))
    paired.reserve_st_in(_st(NEW))
    assert not _told(paired), "второй сервер повторил слово шлюза"


def test_the_pair_matching_again_does_not_reopen_the_gateway_word(paired):
    """Сервер с двумя адресами: второй сервер видит записанный, шлюз ходит по второму — одно слово."""
    paired.reserve_st_in(_st(OLD))
    _snap(paired, srv_ep=NEW)
    _told(paired)
    for rev in (2, 3):
        paired.reserve_st_in(_st(OLD))
        _snap(paired, rev=rev, srv_ep=NEW)
    assert not _told(paired)


# ── правка собственного адреса ───────────────────────────────────────────────

def test_setting_the_own_address_drops_the_substitutions_and_delivers_now(srv, host):
    _neighbour(srv, host)
    _snap(srv, srv_ep=NEW)
    _snap(srv, slot_id=2, srv_ep=WRONG)
    before = srv.gwcfg_doc(_gw(srv))["prints"]["link"]
    srv.touched.clear()
    settings.set_value("app.network.self_host", NEW)
    assert not _key(srv) and not _key(srv, 2), "подстановки пережили правку собственного адреса"
    assert srv.touched, "доставка не позвана сразу"
    assert srv.gwcfg_doc(_gw(srv))["prints"]["link"] == before, "слоту, чей шлюз уже на этом адресе, документ не нужен"
    assert _endpoint2(srv).startswith(f"{NEW}:"), "слот с другим доказанным адресом не на записанном"


def test_the_same_text_is_not_a_change(srv):
    _snap(srv, srv_ep=NEW)
    srv.touched.clear()
    assert settings.set_value("app.network.self_host", OLD) == []
    assert _key(srv)["ip"] == NEW and not srv.touched


def test_the_users_host_matters_only_without_an_own_address(srv, host):
    _snap(srv, srv_ep=NEW)
    del host.conf["app.network.server_host"]                # дальше — настоящий ключ настроек
    settings.set_value("app.network.server_host", "vpn.example.org")
    assert _key(srv)["ip"] == NEW, "правка адреса для пользователей при заданном собственном сняла подстановку"
    settings.set_value("app.network.server_host", OLD)
    settings.set_value("app.network.self_host", "")
    _snap(srv, rev=2, srv_ep=NEW)
    assert _key(srv)["own"] == OLD, "условие теста: собственный адрес — адрес для пользователей"
    settings.set_value("app.network.server_host", NEW)
    assert not _key(srv)


def test_a_hand_edit_of_the_file_is_seen_too(services, slot, tmp_path):
    """Правка файла руками: наблюдатель каталога настроек перечитывает файлы (`settings.reload`)."""
    import shutil
    from tests.conftest import _CONF_COPY, restore_settings
    conf = tmp_path / "conf"
    shutil.copytree(_CONF_COPY, conf)
    settings.init(conf)
    try:
        settings.set_value("app.network.self_host", OLD)
        services.channel_touch = lambda: touched.append(1)
        touched: list[int] = []
        _snap(services, srv_ep=NEW)
        assert _key(services)["ip"] == NEW
        app = conf / "app.yaml"
        text = app.read_text(encoding="utf-8")
        assert f'self_host: {OLD}' in text or f'self_host: "{OLD}"' in text or f"self_host: '{OLD}'" in text, text[:0]
        for q in ("", '"', "'"):
            text = text.replace(f"self_host: {q}{OLD}{q}", f"self_host: {NEW}")
        app.write_text(text, encoding="utf-8")
        assert "app.network.self_host" in settings.reload()
        assert not _key(services) and touched
    finally:
        restore_settings()


# ── сквозной сценарий ────────────────────────────────────────────────────────

PUB = base64.b64encode(b"\xab" * 32).decode()
PEER_PUB = base64.b64encode(b"\xcd" * 32).decode()
GW_LINK = (f"# awg-bot: контракт линка 1\n[Interface]\nAddress = 10.99.99.2/30\nPrivateKey = DUMMY\n\n"
           f"[Peer]\nPublicKey = {PUB}\nEndpoint = {OLD}:{LIVE_PORT}\nAllowedIPs = 10.8.1.0/24\n")


def test_the_whole_way_from_the_changed_address_to_the_document(srv, tmp_path, core_inproc, monkeypatch):
    """«Alpha» сменила адрес → «Beta» видит его по линку пары и подсказывает шлюзу → шлюз пробует,
    рукопожатие → снимок с `srv_ep` → документ слота «Alpha» несёт новый адрес → правка
    `network.self_host` снимает подстановку, текст документа тот же."""
    awg = core_inproc.awg()
    now = int(time.time())
    # «Beta»: вторые сервисы на своей базе, в паре; «Alpha» видна по линку пары уже с нового адреса
    bdb = Database(str(tmp_path / "beta.db"))
    bdb.init_schema()
    beta = Services(bdb)
    rc.pair_row(beta)
    beta.rsv_gwaddr = Hints(jitter=lambda s: s)
    monkeypatch.setattr(beta, "reserve_zone_link_rx", lambda slot_id: 100)
    awg.kernel["awgpair"] = {PEER_PUB: ["10.99.98.1/32"]}
    awg.live[PEER_PUB] = (f"{NEW}:47101", now - 5, 1000, 99)
    # шлюз «Alpha»: линк молчит час на прежнем адресе
    gdb = Database(str(tmp_path / "gw.db"))
    gdb.init_schema()
    from awgbot.domain.gateway import GatewayServices
    gate = GatewayServices(gdb)
    pi = _snapstand._Pi(tmp_path, monkeypatch)
    pi.conf.write_text(GW_LINK, encoding="utf-8")
    gate._guard_info = pi.info()
    gate._RSV_STORE, gate._QUO_STORE = tmp_path / "reserve.json", tmp_path / "quorum.json"
    monkeypatch.setattr(quoprobe, "standing", lambda: [])
    # сервер и шлюз — над одним подставным хостом: линку шлюза — своё имя интерфейса, иначе его
    # конфиг заслонил бы живой конфиг линка сервера (порт `Endpoint` документа)
    monkeypatch.setattr(config, "GW_LINK_IF", "awggw")
    awg.put(config.GW_LINK_IF, GW_LINK)
    awg.live[PUB] = (f"{OLD}:{LIVE_PORT}", now - 3600, 10, 10)
    gate.set_link_role(True, caps=list(id1.server_caps(id1.gateway_caps())))
    try:
        # резерв подсказывает: первое слово новой сессии шлюза, назвавшего addr1
        beta.reserve_gwguest_tick()
        acts = beta.reserve_guest_opened(1, {"slot": 1, "caps": list(vote.GW_CAPS), "nonce": ""})
        (word,) = [a for a in acts if a[0] == "gw" and a[2] == "addr"]
        body = pairproto.check(pairproto.GUEST_PROTO, "addr", word[3], pairproto.RESERVE)
        # шлюз пробует: адрес в ядре линка; рукопожатия ещё нет — серверу ничего не названо
        gate.reserve_guest_in("addr", body)
        assert awg.live[PUB][0] == f"{NEW}:{LIVE_PORT}"
        assert ("push",) not in gate.reserve_watch_tick(), "адрес сочтён подтверждённым без рукопожатия"
        assert "srv_ep" not in gate.gw_snapshot()
        # «Alpha» отвечает на новом адресе
        awg.live[PUB] = (f"{NEW}:{LIVE_PORT}", int(time.time()), 500, 500)
        assert ("push",) in gate.reserve_watch_tick()
        snap = gate.gw_snapshot()
        assert snap["srv_ep"] == NEW
        # «Alpha»: снимок по каналу → ключ → документ слота и слово администратору
        assert srv.gwlink_snapshot_in(1, {**snap, "rev": 1}, 1, True)
        assert _endpoint(srv) == f"{NEW}:{LIVE_PORT}"
        assert [e.variant for e in _told(srv)] == ["gateway"]
        link = chan(srv).cfg.desired(_gw(srv))["link"]["conf"]
        # администратор исправил записанный адрес: подстановка снята, текст линка тот же
        settings.set_value("app.network.self_host", NEW)
        assert not _key(srv) and chan(srv).cfg.desired(_gw(srv))["link"]["conf"] == link
    finally:
        bdb.close()
        gdb.close()


def test_the_capability_gates_the_word_in_the_whole_way(srv, tmp_path, core_inproc, monkeypatch):
    """Шлюз прежней версии (без `addr1`): слова ему нет, снимок без поля, документ прежний."""
    awg = core_inproc.awg()
    bdb = Database(str(tmp_path / "beta.db"))
    bdb.init_schema()
    beta = Services(bdb)
    try:
        rc.pair_row(beta)
        beta.rsv_gwaddr = Hints(jitter=lambda s: s)
        monkeypatch.setattr(beta, "reserve_zone_link_rx", lambda slot_id: 100)
        awg.kernel["awgpair"] = {PEER_PUB: ["10.99.98.1/32"]}
        awg.live[PEER_PUB] = (f"{NEW}:47101", int(time.time()) - 5, 1000, 99)
        beta.reserve_gwguest_tick()
        acts = beta.reserve_guest_opened(1, {"slot": 1, "caps": ["rsv1", "quo1", "rsvtg1"], "nonce": ""})
        acts += beta.reserve_gwguest_tick()
        assert not [a for a in acts if a[0] == "gw" and a[2] == "addr"]
        _snap(srv)
        assert not _key(srv) and _endpoint(srv) == f"{OLD}:{LIVE_PORT}" and not _told(srv)
    finally:
        bdb.close()

