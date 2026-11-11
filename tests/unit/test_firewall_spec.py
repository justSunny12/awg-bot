"""Сборка таблицы файервола модулем агента (`agent/firewall/spec`): список входа
с удержанием адресов имён, резолв имён с потолком ожидания и кэшем процесса,
решения сборки по фактам порта `Sources`.

Цена ошибки: имя без DNS после рестарта без удержания — пустые наборы, и фильтр
открывает SSH всем; резолв без потолка — замирают такт сверки и экран; кэш у
экземпляра модуля — новая сборка модуля забывает последний ответ, и моргнувший
DNS в первую же минуту запирает администратора.
"""
from __future__ import annotations

import socket
import threading
from concurrent import futures

import pytest

from awgbot.agent.firewall.spec import allow as spec_allow
from awgbot.agent.firewall.spec import build as spec
from awgbot.agent.firewall.spec import resolve
from awgbot.agent.firewall.spec.sources import Facts

pytestmark = pytest.mark.unit


class Src:
    """Подставной порт: факты и данные базы как заданы; счёт вызовов `held_hosts`."""

    def __init__(self, facts: Facts, admin=(), transit=(), extra=(), held=None) -> None:
        self._facts, self._admin, self._transit, self._extra = facts, admin, transit, extra
        self._held = held or {}
        self.held_calls = 0

    def facts(self) -> Facts:
        return self._facts

    def admin_addrs(self):
        return list(self._admin)

    def transit_links(self):
        return list(self._transit)

    def channel_extra(self):
        return list(self._extra)

    def held_hosts(self):
        self.held_calls += 1
        return self._held


def facts(**kw) -> Facts:
    base = dict(ssh_port=2222, allow=(), enabled=True, open_tcp=(), open_udp=(), tunnel_nets4=("10.8.1.0/24",),
                tunnel_ifs=("awg0",), awg_ports=(51820,), zone_link_ports=(), link_ifs=(), link_peers4=(),
                channel_port=0, wan_ifs=())
    base.update(kw)
    return Facts(**base)


def dns(answers: dict):
    return lambda h: list(answers.get(h, []))


# ── удержание адресов имён ───────────────────────────────────────────────────

def test_a_silent_name_stands_with_its_held_addresses():
    src = Src(facts(allow=("dyn.example.org",)), held={"dyn.example.org": ["203.0.113.9/32"]})
    got = spec.build(src, resolve=dns({}))
    assert got.host.ssh_allow4 == ("203.0.113.9/32",) and not got.host.ssh_open
    assert got.unresolved == ("dyn.example.org",) and got.held == ("dyn.example.org",)
    assert [(n.name, n.nets) for n in got.host.ssh_notes] == [("dyn.example.org", ("203.0.113.9/32",))], \
        "удержанные адреса должны остаться пометкой — иначе следующий рестарт их не найдёт"


def test_held_addresses_are_asked_only_when_a_name_is_silent():
    src = Src(facts(allow=("dyn.example.org", "203.0.113.7")), held={"dyn.example.org": ["198.51.100.4/32"]})
    got = spec.build(src, resolve=dns({"dyn.example.org": ["203.0.113.9"]}))
    assert src.held_calls == 0, "все имена разрешились, а удержанные спрошены"
    assert got.host.ssh_allow4 == ("203.0.113.7/32", "203.0.113.9/32") and got.held == ()
    spec.build(src, resolve=dns({}))
    assert src.held_calls == 1


def test_only_silent_names_of_the_list_are_held():
    """Имя, убранное из списка, через удержание не возвращается; удержанное
    имя IPv6 стоит в своём наборе; имя без прежних адресов — без удержания."""
    held = {"gone.example.org": ["198.51.100.4/32"], "v6.example.org": ["2001:db8::1/128"]}
    src = Src(facts(allow=("v6.example.org", "new.example.org")), held=held)
    got = spec.build(src, resolve=dns({}))
    assert got.host.ssh_allow4 == () and got.host.ssh_allow6 == ("2001:db8::1/128",)
    assert got.unresolved == ("v6.example.org", "new.example.org") and got.held == ("v6.example.org",)


def test_without_any_known_address_the_input_is_open_and_said_so():
    got = spec.build(Src(facts(allow=("dyn.nowhere.example",))), resolve=dns({}))
    assert got.host.ssh_open and got.unresolved == ("dyn.nowhere.example",) and got.held == ()


def test_an_entry_out_of_shape_is_skipped_with_a_journal_line(caplog):
    with caplog.at_level("WARNING", logger="awgbot.nftguard"):
        got = spec.build(Src(facts(allow=("не адрес!", "fe80::1%eth0", "203.0.113.7"))), resolve=dns({}))
    assert got.host.ssh_allow4 == ("203.0.113.7/32",)
    assert len([r for r in caplog.records if r.name == "awgbot.nftguard"]) == 2


def test_overlaps_collapse_and_order_is_stable():
    a = spec_allow.allowed(["198.51.100.0/24", "198.51.100.7", "dyn.example.org", "2001:db8::/48", "2001:db8::5"],
                           dns({"dyn.example.org": ["198.51.100.9"]}), lambda: {})
    assert (a.v4, a.v6) == (["198.51.100.0/24"], ["2001:db8::/48"])


# ── решения сборки ───────────────────────────────────────────────────────────

def test_the_form_follows_the_setting_unless_named():
    assert spec.build(Src(facts(enabled=False))).host.filter is False
    assert spec.build(Src(facts(enabled=False)), filter=True).host.filter is True
    assert spec.build(Src(facts(enabled=True)), filter=False).host.filter is False


def test_a_list_instead_of_the_settings_is_what_a_trial_puts():
    src = Src(facts(allow=("203.0.113.7",)))
    assert spec.build(src, ["198.51.100.1"]).host.ssh_allow4 == ("198.51.100.1/32",)
    assert spec.build(src, []).host.ssh_open, "пустой список пробы — вход открыт, настройки не подставляются"


def test_admin_devices_are_ipv4_sorted_and_unique():
    src = Src(facts(), admin=["10.8.1.5", "10.8.1.10", "10.8.1.5", "2001:db8::5", "мусор"])
    assert spec.build(src).host.tunnel_admin4 == ("10.8.1.5", "10.8.1.10")


@pytest.mark.parametrize("transit, want", [(["awglink", "awglink3"], ("awglink", "awglink3")),
                                           (["awglink3", "awglink", "awglink3"], ("awglink3", "awglink")),
                                           (["awglink", "awglink9"], ()), (["awglink"], ()), ([], ())])
def test_transit_opens_only_between_two_known_links(transit, want):
    got = spec.build(Src(facts(link_ifs=("awglink", "awglink2", "awglink3")), transit=transit)).host
    assert got.peer_link_ifs == want
    assert got.peer_link_block == ("awglink", "awglink2", "awglink3")
    assert got.nat_exclude_ifs == ("awg0", "awglink", "awglink2", "awglink3")


def test_one_link_has_nothing_to_close():
    assert spec.build(Src(facts(link_ifs=("awglink",)))).host.peer_link_block == ()


def test_old_channel_ports_skip_zero_and_the_current_one():
    got = spec.build(Src(facts(link_ifs=("awglink",), channel_port=8787), extra=[8787, 0, 8788])).host
    assert (got.link_channel_port, got.link_channel_extra) == (8787, (8788,))


def test_a_source_refusal_is_the_build_refusal():
    class Silent(Src):
        def facts(self) -> Facts:
            raise RuntimeError("служба хоста не ответила")

    with pytest.raises(RuntimeError):
        spec.build(Silent(facts()))


# ── резолв имён ──────────────────────────────────────────────────────────────

@pytest.fixture()
def fresh_cache():
    saved = dict(resolve.CACHE)
    resolve.CACHE.clear()
    yield resolve.CACHE
    resolve.CACHE.clear()
    resolve.CACHE.update(saved)


def _answer(*ips):
    return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0)) for ip in ips]


def test_the_wait_is_bounded_by_the_outbound_rule():
    assert 0 < resolve.TIMEOUT <= 10


def test_a_resolver_that_does_not_answer_in_time_gives_the_last_answer(fresh_cache, monkeypatch):
    release = threading.Event()
    asked = threading.Event()

    def hanging(*a, **k):
        asked.set()
        release.wait(10)
        raise socket.gaierror("поздно")

    monkeypatch.setattr(socket, "getaddrinfo", hanging)
    try:
        with pytest.raises(futures.TimeoutError):
            resolve.ask("dyn.example.org", timeout=0.2)
        assert asked.is_set(), "запрос до резолвера не дошёл"
        assert resolve.resolve("dyn.example.org", via=lambda h: resolve.ask(h, timeout=0.2)) == [], \
            "ответа не было никогда — пусто"
        fresh_cache["dyn.example.org"] = (0.0, ["203.0.113.9"])        # прошлый ответ, срок вышел
        assert resolve.resolve("dyn.example.org", via=lambda h: resolve.ask(h, timeout=0.2)) == ["203.0.113.9"]
    finally:
        release.set()


def test_an_answer_is_kept_for_its_term_and_asked_again_after(fresh_cache):
    asked: list[str] = []

    def via(host):
        asked.append(host)
        return _answer("203.0.113.9", "203.0.113.9", "fe80::1%eth0")

    assert resolve.resolve("dyn.example.org", via=via) == ["203.0.113.9", "fe80::1"], "без повторов и без зоны"
    assert resolve.resolve("dyn.example.org", via=via) == ["203.0.113.9", "fe80::1"]
    assert asked == ["dyn.example.org"], "годный ответ — из кэша, без запроса"
    until, ips = fresh_cache["dyn.example.org"]
    fresh_cache["dyn.example.org"] = (0.0, ips)
    resolve.resolve("dyn.example.org", via=via)
    assert asked == ["dyn.example.org"] * 2, "срок вышел — запрос снова"


def test_a_silence_is_not_cached_and_the_next_call_asks_again(fresh_cache):
    calls = []

    def silent(host):
        calls.append(host)
        raise socket.gaierror("молчит")

    assert resolve.resolve("dyn.example.org", via=silent) == []
    assert resolve.resolve("dyn.example.org", via=silent) == []
    assert len(calls) == 2 and "dyn.example.org" not in fresh_cache


def test_the_real_ask_goes_through_getaddrinfo(fresh_cache, monkeypatch):
    seen = []
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, **kw: seen.append((host, kw)) or _answer("198.51.100.4"))
    assert resolve.resolve("dyn.example.org") == ["198.51.100.4"]
    assert seen == [("dyn.example.org", {"proto": socket.IPPROTO_TCP})]


def test_the_cache_is_one_per_process(fresh_cache, monkeypatch):
    """Прежний путь и модуль — один кэш: ответ, полученный прежним путём, модуль
    отдаёт без запроса, и наоборот; кэш не у экземпляра сборки."""
    from awgbot.infra import nftguard
    assert nftguard._resolve_cache is resolve.CACHE
    monkeypatch.setattr(nftguard, "_getaddrinfo_timed", lambda h: _answer("203.0.113.9"))
    assert nftguard._resolve("dyn.example.org") == ["203.0.113.9"]

    def never(host):
        raise AssertionError("кэш процесса не виден модулю")

    assert resolve.resolve("dyn.example.org", via=never) == ["203.0.113.9"]
    assert spec.build(Src(facts(allow=("dyn.example.org",)))).host.ssh_allow4 == ("203.0.113.9/32",), \
        "сборка с резолвом по умолчанию — тот же кэш"
    resolve.resolve("other.example.org", via=lambda h: _answer("198.51.100.4"))
    monkeypatch.setattr(nftguard, "_getaddrinfo_timed", never)
    assert nftguard._resolve("other.example.org") == ["198.51.100.4"]


def test_a_name_with_addresses_of_both_families_builds_the_sets():
    """Имя DynDNS с записями A и AAAA: сети разных семейств не сравниваются между собой —
    сортировка пометки имени роняла сборку таблицы на каждом такте."""
    from awgbot.agent.firewall.spec import allow
    got = allow.allowed(["dyn.example.org"], lambda name: ["2001:db8::7", "203.0.113.9", "203.0.113.8"], dict)
    assert got.v4 == ["203.0.113.8/32", "203.0.113.9/32"] and got.v6 == ["2001:db8::7/128"]
    assert got.hosts == {"dyn.example.org": ["203.0.113.8/32", "203.0.113.9/32", "2001:db8::7/128"]}
    assert got.bad == [] and got.held == []
