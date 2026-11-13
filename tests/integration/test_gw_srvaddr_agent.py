"""Проба адреса сервера AWG на сервисах агента шлюза: слово `addr` гостевого канала, такт
наблюдателя резерва, конфиг зонда кворума и поле снимка `srv_ep`.

Ядро линка слота — подставная служба хоста (`core_inproc`, интерфейсы `Awg`: пир с
адресом и рукопожатием; `awg set … endpoint` ставит адрес в ядро), конфиг линка — файл
стенда снимка (tests/unit/test_gwsnapshot.py), зонды — подмены infra/quoprobe. Правило
пробы по шагам — tests/unit/test_gw_srvaddr.py; здесь — что тела агента зовут его и что
до ядра и до снимка доходит то, что правило решило.

Цена ошибки: слово `addr` не доходит до правила — шлюз остаётся на мёртвом адресе до
подключения заново; адрес не в ядре, а только в памяти — проба ничего не пробует;
`srv_ep` в снимке прежней формы — поле мимо закрытого перечня сервера 4.2.x; `srv_ep` без
свежего рукопожатия — сервер пишет в документ адрес, на котором линка нет.
"""
from __future__ import annotations

import base64
import json
import time

import pytest

from awgbot.agent.gw.reserve import vote
from awgbot.common import config
from awgbot.common import srvaddr
from awgbot.common.gwchan import gwsnapshot, id1
from awgbot.infra import quoprobe
from tests.unit import test_gw_cfg_apply as _apply
from tests.unit import test_gwsnapshot as _snap

pytestmark = pytest.mark.integration

conf_dir, svc = _apply.conf_dir, _apply.svc
pi = _snap.pi

PUB = base64.b64encode(b"\xab" * 32).decode()
OLD, NEW = "198.51.100.4", "203.0.113.7"
PORT = 51821
LINK = (f"# awg-bot: контракт линка 1\n[Interface]\nAddress = 10.99.99.2/30\nPrivateKey = DUMMY\n\n"
        f"[Peer]\nPublicKey = {PUB}\nEndpoint = {OLD}:{PORT}\nAllowedIPs = 10.8.1.0/24\n")
PROBE_H = (f"[Interface]\nAddress = 169.254.88.5/32\nPrivateKey = DUMMY\n\n[Peer]\nAllowedIPs = 169.254.88.1/32\n"
           f"Endpoint = {OLD}:43125\n")
SERVER_CAPS = list(id1.server_caps(id1.gateway_caps()))


class Link:
    """Пир линка слота в ядре подставного хоста."""

    def __init__(self, core_inproc):
        self.awg = core_inproc.awg()
        self.awg.put(config.GW_LINK_IF, LINK)              # конфиг линка — файлом хоста, пир — в ядре
        self.silent()

    def silent(self, ip: str = OLD) -> None:
        self.awg.live[PUB] = (f"{ip}:{PORT}", int(time.time()) - 3600, 10, 10)

    def answers(self) -> None:
        """Сервер ответил рукопожатием на том адресе, куда стучится ядро."""
        ep = self.awg.live[PUB][0]
        self.awg.live[PUB] = (ep, int(time.time()), 500, 500)

    @property
    def endpoint(self) -> str:
        return self.awg.live[PUB][0]


@pytest.fixture()
def gw(svc, pi, core_inproc, tmp_path, monkeypatch):
    """Шлюз с разделом quorum (зонд к серверу AWG) и линком, который молчит час."""
    standing: dict[str, str] = {}
    monkeypatch.setattr(quoprobe, "standing", lambda: sorted(standing))
    monkeypatch.setattr(quoprobe, "up", lambda name, conf, port=0: standing.__setitem__(name, conf) or "up: ok")
    monkeypatch.setattr(quoprobe, "raised", lambda name, conf, port=0: standing.__setitem__(name, conf) or True)
    monkeypatch.setattr(quoprobe, "down", lambda name: standing.pop(name, None) and "down: ok")
    monkeypatch.setattr(quoprobe, "wipe", lambda: standing.clear() or "wipe: ok")
    pi.conf.write_text(LINK, encoding="utf-8")
    svc._guard_info = pi.info()
    svc._RSV_STORE = tmp_path / "reserve.json"
    svc._QUO_STORE = tmp_path / "quorum.json"
    (tmp_path / "reserve.json").write_text(json.dumps({"slot": 1, "name": "Alpha", "state": "idle"}), encoding="utf-8")
    svc.quorum_apply({"l": "a", "g": 4, "members": ["a", "b", "a1"], "t": 2, "port": 8789, "e": 12,
                      "probes": {"h": PROBE_H}, "point": {}})
    svc.link = Link(core_inproc)
    svc.standing = standing
    return svc


def _probe_h(gw) -> str:
    return gw.quorum_probe_ifaces()["awgqah"]["conf"]


def test_the_hello_names_the_capability(gw):
    assert gw.reserve_guest_hello_body()["caps"] == list(vote.GW_CAPS) and srvaddr.CAP in vote.GW_CAPS


def test_the_word_puts_the_address_into_the_kernel_and_the_probe(gw):
    assert gw.reserve_guest_in("addr", {"ip": NEW}) == []
    assert gw.link.endpoint == f"{NEW}:{PORT}", "адрес не дошёл до ядра линка (порт — прежний)"
    assert _probe_h(gw) == srvaddr.with_host(PROBE_H, NEW)
    gw.quorum_probes_apply()
    assert gw.standing["awgqah"] == srvaddr.with_host(PROBE_H, NEW), "зонд поднят не на подсказанном адресе"
    assert json.loads(gw._QUO_STORE.read_text(encoding="utf-8"))["probes"]["h"] == PROBE_H, "раздел документа переписан"
    assert pi_conf(gw) == LINK, "конфиг линка переписан подсказкой"


def pi_conf(gw) -> str:
    with open(config.GW_LINK_CONF, encoding="utf-8") as f:
        return f.read()


def test_a_hint_while_the_link_is_alive_changes_nothing(gw):
    gw.link.answers()
    gw.reserve_guest_in("addr", {"ip": NEW})
    assert gw.link.endpoint == f"{OLD}:{PORT}" and _probe_h(gw) == PROBE_H


def test_a_handshake_keeps_the_address_and_asks_for_a_snapshot(gw):
    gw.reserve_guest_in("addr", {"ip": NEW})
    assert ("push",) not in gw.reserve_watch_tick(), "снимок до рукопожатия"
    gw.link.answers()
    assert ("push",) in gw.reserve_watch_tick()
    assert gw.link.endpoint == f"{NEW}:{PORT}" and gw.srvaddr.seen() == NEW


def test_the_tick_runs_without_the_reserve_section_too(gw):
    """Раздел reserve сняли посреди пробы: её итог всё равно наступает."""
    gw.reserve_guest_in("addr", {"ip": NEW})
    gw._RSV_STORE.unlink()
    gw.link.answers()
    assert gw.reserve_watch_tick() == [("push",)]


@pytest.mark.parametrize("body", [{"ip": "127.0.0.1"}, {"ip": ""}, {}])
def test_a_word_out_of_form_is_dropped(gw, body):
    gw.reserve_guest_in("addr", body)
    assert gw.link.endpoint == f"{OLD}:{PORT}"


# ── поле снимка ──────────────────────────────────────────────────────────────

def test_the_new_form_snapshot_names_the_address_only_with_a_fresh_handshake(gw, monkeypatch):
    _snap._no_network(monkeypatch)
    gw.set_link_role(True, caps=SERVER_CAPS)
    assert "srv_ep" not in gw.gw_snapshot(), "линк молчит час, а адрес назван"
    gw.link.answers()
    snap = gw.gw_snapshot()
    assert snap["srv_ep"] == OLD and set(snap) <= set(gwsnapshot.FIELDS_ID1)
    assert gwsnapshot.sanitize(snap)["srv_ep"] == OLD
    gw.link.silent()
    later = gw.gw_snapshot()
    assert gwsnapshot.delta(snap, later) == {"srv_ep": None}, "линк замолчал — дельта снимает поле"


def test_the_prior_form_snapshot_has_no_such_field(gw, monkeypatch):
    _snap._no_network(monkeypatch)
    gw.link.answers()
    snap = gw.gw_snapshot()
    assert "srv_ep" not in snap and set(snap) <= set(gwsnapshot.FIELDS)


def test_an_unreadable_kernel_gives_no_field(gw, monkeypatch):
    gw.set_link_role(True, caps=SERVER_CAPS)
    gw.link.answers()
    del gw.link.awg.kernel[config.GW_LINK_IF]
    assert "srv_ep" not in gw.gw_snapshot()
