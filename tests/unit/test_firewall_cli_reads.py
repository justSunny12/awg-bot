"""Команда `awg-bot firewall …` берёт у агента всё, что печатает, и пишет прочие
порты его операцией; порты прежнего слоя под этим; отказ сборки таблицы по
фактам хоста доходит до команды словами, а не безымянным сбоем.

- прочие порты прежний слой пишет без отметки «своя правка»: таблицу по ним
  переставляет наблюдатель настроек — как когда ключи писала сама команда;
  список входа и «фильтр включён» — с отметкой, как прежде;
- набор устройств администратора — операцией службы хоста, отказ — прежними
  словами чтения набора;
- служба хоста лежит: `setup` отказывает её словами (теми же, что складывает
  прежний слой при сборке таблицы), ничего не ставит и в чат не пишет;
- мастер пишет прочие порты операцией агента, не по форме — не пишет ничего;
- «недавняя» проба у `confirm` — час от её срока.

Цена ошибки: порты, записанные «своей правкой», — таблица без них до следующей
сверки; набор, прочитанный мимо службы хоста, — второй путь к ядру; отказ
«internal» вместо причины — человек при установке не знает, что лежит служба
хоста.
"""
from __future__ import annotations

import contextlib
import time

import pytest

from awgbot.agent.firewall.model import TrialEnd
from awgbot.agent.firewall.ops import Refused
from awgbot.domain.services import agentports_firewall
from awgbot.infra import coreclient, nftguard
from awgbot.proto.errors import ApiError, RemoteError
from tests import fwcliworld as W
from tests.fwstand import Stand
from tools import firewall as fw, firewall_trial

pytestmark = pytest.mark.unit

_REAL_WAN = nftguard.wan_ifaces


@pytest.fixture()
def world(monkeypatch, tmp_path):
    make, close = W.maker(monkeypatch, tmp_path)
    yield make
    close()


# ── порты прежнего слоя ──────────────────────────────────────────────────────

def test_the_other_ports_are_written_without_the_own_change_mark(monkeypatch):
    from awgbot.common import settings
    own = {"on": False}
    seen: list = []

    @contextlib.contextmanager
    def mark():
        own["on"] = True
        try:
            yield
        finally:
            own["on"] = False
    monkeypatch.setattr(settings, "set_value", lambda k, v: seen.append((k, v, own["on"])) or [k])
    agentports_firewall._Settings(mark).put(allow=["203.0.113.7"], enabled=True, open_tcp=[8443, 70000],
                                            open_udp=[])
    assert seen == [("app.firewall.ssh_allow", ["203.0.113.7"], True), ("app.firewall.enabled", True, True),
                    ("app.firewall.open_tcp", [8443, 70000], False), ("app.firewall.open_udp", [], False)]


def test_the_admin_set_is_read_by_the_host_service(monkeypatch):
    from awgbot.core.fw.model import SetLive
    asked: list = []

    class Fw:
        def host_set(self, name):
            asked.append(name)
            return SetLive(present=True, elems=("10.8.1.2",))
    monkeypatch.setattr(coreclient, "fw", lambda: Fw())
    assert agentports_firewall.core().host_set("admin4") == SetLive(present=True, elems=("10.8.1.2",))
    assert asked == ["admin4"]


@pytest.mark.parametrize("err", [RemoteError("unavailable", {}, via="core"),
                                 RemoteError("busy", {"retry": True, "why": "executor"}, via="core"),
                                 RemoteError("failed", {"cmd": "nft", "tail": "Error: x"}, via="core")],
                         ids=lambda e: e.name)
def test_a_refused_admin_set_is_told_as_before(monkeypatch, err):
    """Слова — те же, что у прежнего чтения набора (`live_set`) при том же отказе."""
    class Fw:
        def host_set(self, name):
            raise err
    monkeypatch.setattr(coreclient, "fw", lambda: Fw())
    with pytest.raises(Refused) as got:
        agentports_firewall.core().host_set("admin4")
    r = got.value
    with pytest.raises(nftguard.GuardError) as old:
        nftguard.live_set(nftguard.SET_TUNNEL_ADMIN)
    assert r.op == "host_set"
    assert agentports_firewall.words(r.op, r.code, r.why, r.detail) == str(old.value)
    assert firewall_trial.core_words(r.op, r.code, r.why, r.detail) == str(old.value)


# ── отказ сборки по фактам хоста ─────────────────────────────────────────────

def test_a_spec_refusal_reaches_the_terminal_with_its_words(tmp_path):
    from awgbot.runtime.fwterm import FACTS, TerminalFirewall
    stand = Stand(tmp_path / "fw.db")
    try:
        def no_facts():
            raise nftguard.GuardError("DUMMY-words")
        stand.src.facts = no_facts
        with pytest.raises(nftguard.GuardError):
            stand.fw.state()                             # в своём процессе прежний слой ловит своё исключение
        term = TerminalFirewall(stand.fw)
        for call in (term.state, lambda: term.preview(["203.0.113.7"], True), term.sync,
                     lambda: term.trial_start(["203.0.113.7"], 60), term.disable):
            with pytest.raises(ApiError) as e:
                call()
            assert e.value.name == "unavailable"
            assert (e.value.data["via"], e.value.data["op"], e.value.data["detail"]) == ("core", FACTS, "DUMMY-words")
            got = RemoteError(e.value.name, e.value.data, via="agent")
            assert firewall_trial.words(got) == "DUMMY-words"
    finally:
        stand.close()


def test_with_the_host_service_down_setup_refuses_with_its_words(world, monkeypatch, capsys):
    """Служба хоста лежит: внешние интерфейсы хоста не узнать — `setup` отказывает теми же
    словами, что прежний слой складывает при сборке таблицы; не поставлено ничего."""
    w = world()

    class Route:
        def default_devs(self):
            raise RemoteError("unavailable", {"why": "connect"}, via="core")
    monkeypatch.setattr(coreclient, "route", lambda: Route())
    monkeypatch.setattr(nftguard, "wan_ifaces", _REAL_WAN)
    with pytest.raises(nftguard.GuardError) as said:
        _REAL_WAN()
    rc, out = W.run(w, ["setup", "--allow", "203.0.113.7", "--yes"], capsys)
    assert rc == 1 and out.rstrip("\n").endswith(str(said.value)), out
    assert (w.core.tries, w.core.applied, w.chat.events) == ([], [], [])


# ── мастер и прочие порты ────────────────────────────────────────────────────

def test_the_wizard_writes_the_other_ports_by_the_agents_operation(world, capsys):
    w = world(allow=["203.0.113.7/32"])
    w.answers[:] = ["", "8443, 8080", "53", "n"]
    W.run(w, ["setup"], capsys)
    assert w.wire.seen.count("firewall.open_ports_put") == 1
    assert (w.store["app.firewall.open_tcp"], w.store["app.firewall.open_udp"]) == ([8443, 8080], [53])


def test_ports_not_in_shape_write_nothing(world, capsys):
    w = world(tcp=[8443])
    w.answers[:] = ["203.0.113.7", "8443", "x"]
    rc, _out = W.run(w, ["setup"], capsys)
    assert rc == 1 and "firewall.open_ports_put" not in w.wire.seen
    assert (w.store["app.firewall.open_tcp"], w.store["app.firewall.open_udp"]) == ([8443], [])


# ── «недавняя» проба у confirm ───────────────────────────────────────────────

def _end(until: float) -> TrialEnd:
    from awgbot.agent.firewall._trial import end_of
    return end_of({"id": 1, "outcome": "expired", "until": until, "by": {"channel": "ssh"}})


@pytest.mark.parametrize("ago, recent", [(-120, True), (0, True), (fw.RECENT - 30, True), (fw.RECENT + 30, False),
                                         (10 * fw.RECENT, False)])
def test_a_trial_is_recent_for_an_hour_from_its_term(ago, recent):
    assert fw._recent(_end(time.time() - ago)) is recent


def test_a_record_without_a_term_is_not_recent():
    assert fw._recent(_end(0)) is False
