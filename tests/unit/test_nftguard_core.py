"""nftguard → core: перевод спецификации в договор core и ответов core — в
слова фасада.

Цена ошибки: поле, потерянное в переводе, — правило, которого нет в таблице
(канал шлюза закрыт, пересылка хвоста не идёт); отказ core, дошедший до
человека именем кода («invalid, range»), — непонятно, что делать; отказ,
проглоченный фасадом, — «таблица поставлена», когда её нет.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.common import config
from awgbot.core.fw.model import HostNote, HostPut, HostState, Quarantine, Relay, SetLive
from awgbot.infra import coreclient, nftguard
from awgbot.proto.errors import RemoteError

pytestmark = pytest.mark.unit


def _spec(**kw):
    return nftguard.GuardSpec(ssh_port=2222, **kw)


# ── to_host ──────────────────────────────────────────────────────────────────

def test_lists_and_ports_go_over_as_they_are():
    host = nftguard.to_host(_spec(ssh_allow4=["203.0.113.7/32"], ssh_allow6=["2001:db8::/32"],
                                  tunnel_nets4=["10.8.1.0/24"], tunnel_admin4=["10.8.1.2"], tunnel_ifs=["awg0"],
                                  udp_ports=[51820], open_tcp=[443], open_udp=[5353], link_peers4=["10.99.99.2"],
                                  link_ifs=["awglink"], link_channel_port=8787, link_channel_extra=[8788],
                                  wan_ifs=["eth0"], nat_exclude_ifs=["awg0"], peer_link_ifs=["awglink"],
                                  peer_link_block=["awglink", "awglink2"], guest_udp_ports=[51830],
                                  relay_udp_ports=[51830], tg_pool4=["149.154.160.0/20"], tg_out4=["91.108.4.0/22"],
                                  guest_pool4=["169.254.96.0/24"]))
    assert host.ssh_port == 2222 and host.ssh_allow4 == ("203.0.113.7/32",) and host.ssh_allow6 == ("2001:db8::/32",)
    assert host.tunnel_nets4 == ("10.8.1.0/24",) and host.tunnel_admin4 == ("10.8.1.2",) and host.tunnel_ifs == ("awg0",)
    assert (host.udp_ports, host.open_tcp, host.open_udp) == ((51820,), (443,), (5353,))
    assert host.link_peers4 == ("10.99.99.2",) and host.link_ifs == ("awglink",)
    assert host.link_channel_port == 8787 and host.link_channel_extra == (8788,)
    assert host.wan_ifs == ("eth0",) and host.nat_exclude_ifs == ("awg0",)
    assert host.peer_link_ifs == ("awglink",) and host.peer_link_block == ("awglink", "awglink2")
    assert host.guest_udp_ports == (51830,) and host.relay_udp_ports == (51830,)
    assert host.tg_pool4 == ("149.154.160.0/20",) and host.tg_out4 == ("91.108.4.0/22",)
    assert host.guest_pool4 == ("169.254.96.0/24",)


def test_empty_strings_become_none_and_flags_go_over():
    host = nftguard.to_host(_spec(ssh_open=True, own_forward=False, nat=False, filter=False))
    for field in ("admin_dns4", "lan_space4", "pair_if", "pair_peer4", "guest_veth_if", "guest_zone4",
                  "guest_zone_net4", "guest_rf_if", "guest_rf_zone4", "relay_host4", "probe_if", "probe_net4",
                  "probe_resp4", "zone_tg_if", "zone_tg_net4", "rfp_offer4", "rfp_self4"):
        assert getattr(host, field) is None, f"{field}: пустая строка дошла до core"
    assert (host.ssh_open, host.own_forward, host.nat, host.filter) == (True, False, False, False)
    assert (host.pair_port, host.guest_udp_port, host.guest_webhook_port, host.relay_port, host.probe_port) == (0,) * 5


def test_single_values_go_over():
    host = nftguard.to_host(_spec(admin_dns4="10.255.53.53", lan_space4="10.240.0.0/12", pair_if="awgpair",
                                  pair_peer4="169.254.99.2", pair_port=8790, guest_phase="serving",
                                  guest_udp_port=51830, guest_veth_if="awggv-h", guest_zone4="169.254.77.2",
                                  guest_zone_net4="169.254.77.0/30", guest_webhook_port=8443, guest_rf_if="awggr-h",
                                  guest_rf_zone4="169.254.77.6", probe_if="awg0", probe_net4="169.254.88.0/26",
                                  probe_resp4="169.254.88.1", probe_port=8789, zone_tg_if="awggx-h",
                                  zone_tg_net4="169.254.77.8/30", rfp_offer4="169.254.99.2", rfp_self4="169.254.99.1"))
    assert (host.admin_dns4, host.lan_space4) == ("10.255.53.53", "10.240.0.0/12")
    assert (host.pair_if, host.pair_peer4, host.pair_port) == ("awgpair", "169.254.99.2", 8790)
    assert (host.guest_phase, host.guest_udp_port, host.guest_veth_if, host.guest_zone4, host.guest_zone_net4,
            host.guest_webhook_port, host.guest_rf_if, host.guest_rf_zone4) == (
        "serving", 51830, "awggv-h", "169.254.77.2", "169.254.77.0/30", 8443, "awggr-h", "169.254.77.6")
    assert (host.probe_if, host.probe_net4, host.probe_resp4, host.probe_port) == (
        "awg0", "169.254.88.0/26", "169.254.88.1", 8789)
    assert (host.zone_tg_if, host.zone_tg_net4) == ("awggx-h", "169.254.77.8/30")
    assert (host.rfp_offer4, host.rfp_self4) == ("169.254.99.2", "169.254.99.1")


def test_names_quarantine_and_relay_are_unpacked():
    host = nftguard.to_host(_spec(ssh_hosts={"b.example.org": ["198.51.100.3/32"], "a.example.org": ["203.0.113.9/32"]},
                                  quarantine_ifs=["awglink3"], quarantine_pairs=[("awglink3", "10.99.97.1", "10.99.97.2")],
                                  guest_phase="relay", relay_to="198.51.100.77:51830", relay_udp_port=51830))
    assert host.ssh_notes == (HostNote("a.example.org", ("203.0.113.9/32",)),
                              HostNote("b.example.org", ("198.51.100.3/32",))), "имена — по порядку: текст = состояние"
    assert host.quarantine_ifs == ("awglink3",)
    assert host.quarantine_pairs == (Quarantine("awglink3", "10.99.97.1", "10.99.97.2"),)
    assert (host.relay_host4, host.relay_port, host.relay_udp_port) == ("198.51.100.77", 51830, 51830)


@pytest.mark.parametrize("relay", ["198.51.100.77", "198.51.100.77:", ":51830", "198.51.100.77:5x"])
def test_a_relay_that_is_not_address_and_port_is_refused(relay):
    with pytest.raises(nftguard.GuardError, match="не «адрес:порт»"):
        nftguard.to_host(_spec(guest_phase="relay", relay_to=relay))


def test_an_unknown_phase_draws_no_zone_rules():
    """Фаза не из перечня — как без зоны, тем же текстом, что прежде."""
    zone = dict(guest_veth_if="awggv-h", guest_zone4="169.254.77.2", guest_zone_net4="169.254.77.0/30")
    assert nftguard.to_host(_spec(guest_phase="bogus", **zone)).guest_phase == ""
    assert nftguard.render(_spec(guest_phase="bogus", **zone)) == nftguard.render(_spec(guest_phase="", **zone))


def test_a_value_out_of_shape_is_a_guard_error_before_core(core_inproc):
    with pytest.raises(nftguard.GuardError):
        nftguard.render(_spec(tunnel_ifs=['awg"0']))
    with pytest.raises(nftguard.GuardError):
        nftguard.to_host(_spec(udp_ports=["порт"]))
    with pytest.raises(nftguard.GuardError):
        nftguard.apply(_spec(tunnel_ifs=['awg"0']))
    assert core_inproc.guard.text is None and core_inproc.guard.checks == [], "до ядра не дошло"


# ── ответы core ──────────────────────────────────────────────────────────────

class _Fw:
    """core со слов фасада: ответы на операции `fw.host_*`; `refuse` — отказ
    вместо ответа на любую."""

    def __init__(self):
        self.put = HostPut(True, False)
        self.state = HostState(table=True, accepted=True, in_file=True, nat=True, try_left=0)
        self.sets = {"tunnel_nets4": SetLive(True, ("10.8.1.0/24",))}
        self.refuse: RemoteError | None = None
        self.calls: list = []

    def _do(self, name, *args):
        self.calls.append((name, args))
        if self.refuse is not None:
            raise self.refuse

    def host_put(self, spec):
        self._do("host_put", spec)
        return self.put

    def host_try(self, spec, seconds):
        self._do("host_try", spec, seconds)

    def host_try_end(self):
        self._do("host_try_end")
        return True

    def host_state(self):
        self._do("host_state")
        return self.state

    def host_set(self, name):
        self._do("host_set", name)
        return self.sets.get(name, SetLive(False))

    def host_counters(self, name):
        self._do("host_counters", name)
        return ()

    def host_relay(self):
        self._do("host_relay")
        return Relay(True, 7)


@pytest.fixture()
def fw(monkeypatch):
    f = _Fw()
    monkeypatch.setattr(coreclient, "fw", lambda: f)
    return f


def test_apply_says_whether_the_table_changed(fw, caplog):
    assert nftguard.apply(_spec()) is True
    fw.put = HostPut(False, False)
    assert nftguard.apply(_spec()) is False
    fw.put = HostPut(True, True)
    with caplog.at_level(logging.WARNING):
        assert nftguard.apply(_spec()) is True
    assert "проверка входа прервана" in caplog.text, "снятая постановкой проба — без следа в журнале"


def test_accepting_a_trial_ends_it_without_the_interrupted_warning(fw, caplog):
    """Подтверждение пробы ставит принятой ту же таблицу: проба кончается итогом,
    а не обрывом, — «прервана» в журнал (и в терминал `firewall confirm`) не идёт.
    Вне подтверждения та же постановка по-прежнему предупреждает."""
    fw.put = HostPut(True, True)
    with caplog.at_level(logging.WARNING):
        with nftguard.accepting_trial():
            assert nftguard.apply(_spec()) is True
    assert "проверка входа прервана" not in caplog.text, caplog.text
    with caplog.at_level(logging.WARNING):
        nftguard.apply(_spec())
    assert "проверка входа прервана" in caplog.text, "флаг подтверждения пережил свой блок"


class _StateDb:
    """Состояние базы для записи пробы: ключ → строка."""

    def __init__(self):
        self.state: dict = {}

    def get_state(self, key):
        return self.state.get(key)

    def set_state(self, key, value):
        self.state[key] = value


def _trial_world(monkeypatch, fw):
    """Идущая проба поверх настоящего `nftguard.apply`: настройки — в памяти."""
    from awgbot.common import settings
    store = {"app.firewall.enabled": False, "app.firewall.ssh_allow": []}
    monkeypatch.setattr(settings, "get", lambda k, d=None: store.get(k, d))
    monkeypatch.setattr(settings, "set_value", lambda k, v: store.__setitem__(k, v) or [k])
    monkeypatch.setattr(nftguard, "enabled", lambda: bool(store["app.firewall.enabled"]))
    monkeypatch.setattr(nftguard, "build_spec", lambda *a, **kw: _spec())
    monkeypatch.setattr(nftguard, "try_left", lambda: 120)
    monkeypatch.setattr(nftguard, "try_end", lambda: False)
    fw.put = HostPut(True, True)                           # принятая сменилась — проба снята этой постановкой
    return store


def test_confirm_of_a_running_trial_is_quiet_about_the_trial_end(fw, monkeypatch, caplog):
    from awgbot.domain import fwtrial
    db = _StateDb()
    _trial_world(monkeypatch, fw)
    monkeypatch.setattr(nftguard, "try_apply", lambda spec, seconds: None)
    fwtrial.start(db, ["203.0.113.7/32"], 180, ["10.8.1.2"])
    with caplog.at_level(logging.WARNING):
        outcome, _rec = fwtrial.confirm(db, ["10.8.1.2"])
    assert outcome == fwtrial.CONFIRMED
    assert "проверка входа прервана" not in caplog.text, caplog.text


def test_a_table_change_by_someone_else_during_a_trial_still_warns(fw, monkeypatch, caplog):
    """Принятую таблицу сменило другое действие (сверка, порт линка слота) — это обрыв пробы."""
    _trial_world(monkeypatch, fw)
    monkeypatch.setattr(nftguard, "enabled", lambda: True)
    with caplog.at_level(logging.WARNING):
        assert nftguard.reconcile(["10.8.1.2"]) == "applied"
    assert "проверка входа прервана" in caplog.text


def test_reconcile_names_the_outcome(fw, monkeypatch):
    monkeypatch.setattr(nftguard, "build_spec", lambda admin, extra=(), links=(), **kw: _spec(
        filter=nftguard.enabled() if kw.get("filter") is None else kw["filter"]))
    monkeypatch.setattr(nftguard, "enabled", lambda: True)
    assert nftguard.reconcile(["10.8.1.2"]) == "applied"
    fw.put = HostPut(False, False)
    assert nftguard.reconcile(["10.8.1.2"]) == "ok"
    fw.put = HostPut(True, False)
    monkeypatch.setattr(nftguard, "enabled", lambda: False)
    assert nftguard.reconcile(["10.8.1.2"]) == "nat"


def test_remove_says_what_went_wrong_instead_of_failing(fw, monkeypatch):
    monkeypatch.setattr(nftguard, "build_spec", lambda admin, extra=(), links=(), **kw: _spec(filter=False))
    assert nftguard.remove() == ["фильтр снят, выход пользователей в интернет (NAT) оставлен"]
    fw.refuse = RemoteError("unavailable", {}, via="core")
    (line,) = nftguard.remove()
    assert line.startswith("NAT-only форма не применена") and "служба хоста не отвечает" in line


def test_trial_operations_reach_core(fw):
    nftguard.try_apply(_spec(), 180)
    assert fw.calls[-1][0] == "host_try" and fw.calls[-1][1][1] == 180
    assert nftguard.try_end() is True
    fw.state = HostState(table=True, accepted=False, in_file=False, nat=False, try_left=42)
    assert nftguard.try_left() == 42 and nftguard.accepted() is False and nftguard.table_present() is True


def test_reads_are_translated(fw):
    assert nftguard.live_set("tunnel_nets4") == {"10.8.1.0/24"}
    assert nftguard.live_set("admin4") is None, "набора нет — None"
    assert nftguard.live_set_counters("tg_seen4") == {}
    assert nftguard.relay_packets() == 7
    assert nftguard.nat_covers("10.8.1.0/24") and not nftguard.nat_covers("10.9.1.0/24")
    fw.state = HostState(table=True, accepted=True, in_file=True, nat=False, try_left=0)
    assert not nftguard.nat_covers("10.8.1.0/24"), "без маскарада подсеть не выходит наружу"


@pytest.mark.parametrize("name, data, words", [
    ("unavailable", {}, "служба хоста не отвечает"),
    ("busy", {"retry": True, "why": "executor"}, "служба хоста занята"),
    ("invalid", {"why": "no_accepted"}, "принятой таблицы ещё нет"),
    ("invalid", {"why": "range"}, "срок проверки — от 30 до 900 секунд"),
    ("invalid", {"why": "shape"}, "не по форме"),
    ("invalid", {"why": "unknown"}, "такого набора в таблице нет"),
    ("failed", {"cmd": "nft", "code": 1, "tail": "Error: syntax error"},
     "служба хоста отказала (failed) — nft: Error: syntax error"),
])
def test_core_refusals_are_told_in_words(fw, name, data, words):
    fw.refuse = RemoteError(name, data, via="core")
    for call in (lambda: nftguard.apply(_spec()), lambda: nftguard.try_apply(_spec(), 60), nftguard.try_end,
                 nftguard.try_left, nftguard.table_present, nftguard.accepted, lambda: nftguard.live_set("admin4"),
                 lambda: nftguard.live_set_counters("tg_seen4"), nftguard.relay_packets,
                 lambda: nftguard.nat_covers("10.8.1.0/24")):
        # и проверка маскарада: «не узнать» — отказ словами, а не «NAT нет» (самопроверка
        # назвала бы ложную причину)
        with pytest.raises(nftguard.GuardError) as ei:
            call()
        assert words in str(ei.value), str(ei.value)
        assert "core отказал" not in str(ei.value)


def test_the_guest_instance_does_not_go_to_the_host_core(monkeypatch):
    """Гостевой экземпляр живёт в своей зоне: таблица хоста — не его. Команда
    отказывает до клиента core, и отказ — GuardError словами, а не трасса и не
    ожидание сокета, которого в зоне нет; чтение отвечает «ничего нет»."""
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(coreclient, "fw", lambda: pytest.fail("гость взял клиента core"))
    with pytest.raises(nftguard.GuardError, match="гостевой экземпляр файерволом хоста не управляет"):
        nftguard.apply(_spec())
    assert nftguard.try_left() == 0, "у гостя пробы хоста нет"


# Что отвечает гостю каждая функция apply.py, доходящая до core: команды —
# отказ словами, чтения — «ничего нет». Новая функция без строки здесь — красный
# тест ниже: её поведение у гостя никто не закрепил.
_GUEST_ANSWERS = {
    "apply": (lambda: nftguard.apply(_spec()), nftguard.GuardError),
    "try_apply": (lambda: nftguard.try_apply(_spec(), 60), nftguard.GuardError),
    "try_end": (lambda: nftguard.try_end(), nftguard.GuardError),
    "status": (lambda: nftguard.status(["10.8.1.2"]), nftguard.GuardError),
    "reconcile": (lambda: nftguard.reconcile(["10.8.1.2"]), nftguard.GuardError),
    "remove": (lambda: nftguard.remove(), ["NAT-only форма не применена: гостевой экземпляр файерволом хоста не управляет"]),
    "accepted": (lambda: nftguard.accepted(), False),
    "table_present": (lambda: nftguard.table_present(), False),
    "nat_covers": (lambda: nftguard.nat_covers("10.8.1.0/24"), False),
    "try_left": (lambda: nftguard.try_left(), 0),
    "live_set": (lambda: nftguard.live_set("admin4"), None),
    "relay_packets": (lambda: nftguard.relay_packets(), None),
    "live_set_counters": (lambda: nftguard.live_set_counters("tg_seen4"), {}),
    "firewalld_active": (lambda: nftguard.firewalld_active(), False),      # юниты хоста резерва — не гостя
}


def test_in_guest_mode_no_function_of_apply_takes_the_core_client(monkeypatch, core_inproc):
    """Делом: каждая публичная функция nftguard/apply.py, доходящая до core,
    в гостевом режиме вызывается и не берёт клиента core ни разу. Иначе гость
    ставил бы таблицу хоста в ядро хоста от имени бота хоста — или ждал бы
    сокет, которого в его зоне нет."""
    import importlib
    from pathlib import Path

    from tests.unit.test_awg_guest_guard import survey
    mod = importlib.import_module("awgbot.infra.nftguard.apply")
    reach, _bad = survey({"apply": Path(mod.__file__).read_text(encoding="utf-8")})
    public = sorted(n for n in reach if not n.startswith("_"))
    assert public == sorted(_GUEST_ANSWERS), f"ответ гостю не закреплён для: {sorted(set(public) - set(_GUEST_ANSWERS))}"
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(coreclient, "fw", lambda: pytest.fail("гость взял клиента core"))
    monkeypatch.setattr(coreclient, "unit", lambda: pytest.fail("гость взял клиента core"))
    monkeypatch.setattr(nftguard, "build_spec", lambda admin, extra=(), transit_links=(), **kw: _spec(
        filter=kw.get("filter", True)))
    monkeypatch.setattr(nftguard, "enabled", lambda: True)
    for name in public:
        call, want = _GUEST_ANSWERS[name]
        if isinstance(want, type) and issubclass(want, Exception):
            with pytest.raises(want, match="гостевой экземпляр"):
                call()
        else:
            assert call() == want, name
    assert core_inproc.calls == [], core_inproc.calls


def test_status_has_the_trial_term_and_no_timer(monkeypatch, fw):
    monkeypatch.setattr(nftguard, "build_spec", lambda admin, extra=(), transit_links=(), **kw: _spec())
    monkeypatch.setattr(nftguard, "enabled", lambda: True)
    monkeypatch.setattr(nftguard, "read_file", lambda: nftguard.render(_spec()))
    monkeypatch.setattr(nftguard, "ufw_active", lambda: False)
    monkeypatch.setattr(nftguard, "firewalld_active", lambda: False)
    fw.state = HostState(table=True, accepted=True, in_file=True, nat=True, try_left=33)
    st = nftguard.status(["10.8.1.2"])
    assert st["trial"] == 33 and st["file"] is True and st["present"] is True and "rollback" not in st
    fw.state = HostState(table=False, accepted=True, in_file=False, nat=False, try_left=0)
    st = nftguard.status(["10.8.1.2"])
    assert st["present"] is False and st["live_admin"] is None and st["trial"] == 0

