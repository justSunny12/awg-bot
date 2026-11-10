"""Исполнитель таблицы транзита прежнего слоя (`infra/routing/backend.py`).

Функции слоя (`ensure_set`, `replace_members`, `destroy_set`, `list_sets`,
`snapshot_sets`, `rebuild_chain`, `set_count`, `mss_clamp_present`,
`ensure_mss_clamp`, `hook_present`) на хосте правят образ таблицы
`inet awg_bot_route` через core (`ViaCore`), у гостя — ставят ту же таблицу
сами в сетевом пространстве зоны (`InZone`). Проверяется, что оказалось в
таблице ядра, сколько операций ушло и чем кончается отказ.

Цена ошибки: запись в набор назначений — наученное резолвером стёрто, домены
списка идут мимо шлюза, пока резолвер не переспросит каждый; лишняя операция
на повтор — таблица переставляется каждый такт монитора; отказ core, ставший
не тем исключением, — планировщик не пропускает фичу, а падает (или
наоборот, прячет настоящий отказ как «нет инструментов»); гость, дошедший до
core, — наборы и правила резерва ложатся в таблицу самого хоста, а его сверка
снимает маркировку хоста. Гость, не прочитавший таблицу после перезапуска, —
первая же сверка переставляет её и стирает наученное зоны.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.common import config
from awgbot.core.os.host import Done
from awgbot.infra import coreclient, routing
from awgbot.infra.routing import backend, sets
from awgbot.proto.errors import ApiError, RemoteError
from tests.corekit import NFT_LOAD, ROUTE_LIST
from tests.unit._routing_zone import Zone

pytestmark = pytest.mark.unit

LEARNED, OWNED = sets.LEARNED, sets.OWNED
NET = "10.8.1.0/24"
LINK = "awglink"


@pytest.fixture
def core(core_inproc, monkeypatch):
    """Хост: таблица транзита — у core (в том же процессе, над подставным ядром)."""
    monkeypatch.setattr(config, "GUEST", False)
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", LINK)
    return core_inproc


def _loads(core):
    return [e.stdin.decode("ascii") for e in core.host.events if e.kind == "run" and e.argv == NFT_LOAD]


def _layout():
    """Сверка бота: общий набор на всех, свой — у профиля 2 с личным списком."""
    routing.ensure_set("vpn_base", LEARNED)
    routing.replace_members("rt_src", OWNED, ["10.8.1.5", "10.8.1.6"])
    routing.ensure_set("vpn_u2", LEARNED)
    routing.replace_members("rt_src_u2", OWNED, ["10.8.1.5"])
    routing.rebuild_chain([("rt_src", "vpn_base"), ("rt_src_u2", "vpn_u2")])


# ── хост: через core ─────────────────────────────────────────────────────────
def test_ensure_set_of_a_destination_set_creates_it_once_and_keeps_the_learned(core):
    routing.ensure_set("vpn_base", LEARNED)
    assert core.route.sets == {"vpn_base": []}, core.route.sets
    core.route.learn("vpn_base", "198.51.100.7")
    n = len(_loads(core))
    routing.ensure_set("vpn_base", LEARNED)
    assert len(_loads(core)) == n, "повтор переставил таблицу"
    assert core.route.members("vpn_base") == ["198.51.100.7"], "повтор стёр наученное"




def test_ensure_set_of_a_device_set_creates_it_empty_and_keeps_a_standing_one(core):
    """Набор устройств создаётся пустым, если его нет; стоящий — не трогается:
    `ensure_set` не место для записи состава (её делает `replace_members`)."""
    routing.ensure_set("rt_src", OWNED)
    assert core.route.sets == {"rt_src": []}
    routing.replace_members("rt_src", OWNED, ["10.8.1.5"])
    n = len(_loads(core))
    routing.ensure_set("rt_src", OWNED)
    assert core.route.members("rt_src") == ["10.8.1.5"] and len(_loads(core)) == n, core.route.sets


def test_replace_members_writes_the_whole_membership_in_one_operation(core):
    routing.replace_members("rt_src", OWNED, ["10.8.1.6", "10.8.1.5"])
    assert core.route.members("rt_src") == ["10.8.1.5", "10.8.1.6"]
    routing.replace_members("rt_src", OWNED, ["10.8.1.7"])
    assert core.route.members("rt_src") == ["10.8.1.7"]
    assert len(_loads(core)) == 2, "состав пишется не одной операцией"










def test_destroy_set_removes_only_the_named_set(core):
    _layout()
    core.route.learn("vpn_base", "198.51.100.7")
    routing.rebuild_chain([("rt_src", "vpn_base")])
    routing.destroy_set("rt_src_u2")
    routing.destroy_set("vpn_u2")
    assert set(core.route.sets) == {"vpn_base", "rt_src"}, core.route.sets
    assert core.route.members("vpn_base") == ["198.51.100.7"], "снос чужого набора стёр наученное общего"
    n = len(_loads(core))
    routing.destroy_set("vpn_u2")
    assert len(_loads(core)) == n, "снос отсутствующего набора тронул таблицу"


def test_destroy_set_refused_by_core_is_a_log_line_not_an_exception(core, caplog):
    """Набор под правилом core не снимает (`invalid`): сверка не должна падать
    на уборке — строка в журнал, набор на месте."""
    _layout()
    with caplog.at_level(logging.INFO, logger="awgbot.routing"):
        routing.destroy_set("vpn_u2")
    assert "vpn_u2" in core.route.sets
    assert any("vpn_u2" in r.getMessage() and "не снят" in r.getMessage() for r in caplog.records), caplog.text


def test_list_sets_names_what_the_kernel_holds_sorted(core):
    _layout()
    assert routing.list_sets() == ["rt_src", "rt_src_u2", "vpn_base", "vpn_u2"]


def test_list_sets_on_a_refusal_is_empty(core):
    core.host.on(ROUTE_LIST, Done(2, "", "Error: Could not process rule: Operation not permitted"))
    assert routing.list_sets() == []


def test_snapshot_without_only_reads_every_set(core):
    _layout()
    core.route.learn("vpn_base", "198.51.100.7")
    assert routing.snapshot_sets() == {"vpn_base": {"198.51.100.7"}, "rt_src": {"10.8.1.5", "10.8.1.6"},
                                       "vpn_u2": set(), "rt_src_u2": {"10.8.1.5"}}










def test_rebuild_chain_on_a_missing_set_is_a_routing_error_and_nothing_changes(core):
    _layout()
    before = core.route.rules("rt_marking")
    with pytest.raises(routing.RoutingError) as ei:
        routing.rebuild_chain([("rt_src", "vpn_base"), ("rt_src_u9", "vpn_u9")])
    assert not isinstance(ei.value, routing.RoutingUnavailable), "отказ правил спрятан как «нет инструментов»"
    assert core.route.rules("rt_marking") == before


def test_rebuild_chain_without_rules_clears_the_chain_and_keeps_the_sets(core):
    """Выключение функции: правил нет — цепочка пуста, наборы с наученным целы."""
    _layout()
    core.route.learn("vpn_base", "198.51.100.7")
    routing.rebuild_chain(())
    assert core.route.rules("rt_marking") == [] and core.route.members("vpn_base") == ["198.51.100.7"]


def test_set_count_counts_the_kernel_members(core):
    _layout()
    core.route.learn("vpn_base", "198.51.100.7", "198.51.100.8")
    assert routing.set_count("vpn_base") == 2
    assert routing.set_count("vpn_u2") == 0
    assert routing.set_count("vpn_u9") == 0, "набора нет — ноль"
    core.host.on(ROUTE_LIST, Done(2, "", "Error"))
    assert routing.set_count("vpn_base") == 0, "отказ чтения — ноль, а не исключение"


def test_mss_clamp_is_put_once_per_link(core):
    assert routing.mss_clamp_present() is False
    routing.ensure_mss_clamp()
    assert routing.mss_clamp_present() is True and routing.mss_clamp_present(LINK) is True
    assert routing.mss_clamp_present("awglink2") is False
    n = len(_loads(core))
    routing.ensure_mss_clamp(LINK)
    assert len(_loads(core)) == n, "повтор подрезки тронул таблицу"
    routing.ensure_mss_clamp("awglink2")
    assert [r[1] for r in core.route.rules("forward")] == [LINK, "awglink2"]


def test_mss_clamp_without_a_link_asks_nobody(core, monkeypatch):
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "")
    assert routing.mss_clamp_present() is False
    routing.ensure_mss_clamp()
    assert core.calls == [], core.calls


def test_hook_present_only_when_every_client_subnet_has_its_hook(core, monkeypatch):
    """Переход на часть подсетей — «не включено»: переехавшие профили не метятся,
    а рубильник показывал бы включённое состояние."""
    monkeypatch.setattr(config, "routing_client_subnets", lambda: [(NET, "awg0"), ("10.9.1.0/24", "awg1")])
    _layout()
    assert routing.hook_present() is False
    backend.get().hooks_put([NET])
    assert routing.hook_present() is False, "часть подсетей принята за включённую маркировку"
    backend.get().hooks_put([NET, "10.9.1.0/24"])
    assert routing.hook_present() is True


def test_core_unavailable_is_routing_unavailable(core):
    """Нет программы у core (или самого core) — фича неработоспособна: UI её
    прячет, планировщик пропускает. Не ошибка операции."""
    core.host.on(ROUTE_LIST, ApiError("unavailable", {"cmd": "nft"}))
    with pytest.raises(routing.RoutingUnavailable):
        backend.get().seen()
    with pytest.raises(routing.RoutingUnavailable):
        routing.ensure_set("vpn_base", LEARNED)


def test_a_core_that_does_not_answer_is_routing_unavailable(core, monkeypatch):
    monkeypatch.setattr(core, "call", lambda *a, **k: (_ for _ in ()).throw(
        RemoteError("unavailable", {"why": "socket"}, via="core")))
    with pytest.raises(routing.RoutingUnavailable):
        routing.ensure_set("vpn_base", LEARNED)


def test_a_refusal_of_the_kernel_is_a_routing_error_with_the_program_and_its_tail(core):
    core.host.on(NFT_LOAD, Done(1, "", "Error: Could not process rule: No buffer space available"))
    with pytest.raises(routing.RoutingError) as ei:
        routing.ensure_set("vpn_base", LEARNED)
    assert not isinstance(ei.value, routing.RoutingUnavailable)
    text = str(ei.value)
    assert "vpn_base" in text and "nft" in text and "No buffer space" in text, text


def test_an_argument_out_of_contract_is_a_routing_error_before_core(core):
    """Не адрес в составе набора устройств — отказ кодека до провода: тоже
    `RoutingError`, а не `ValueError`, который сверка не ловит."""
    with pytest.raises(routing.RoutingError):
        routing.replace_members("rt_src", OWNED, ["10.8.1.x"])
    assert core.route.sets == {}, core.route.sets


# ── гость: своими руками в зоне ──────────────────────────────────────────────
@pytest.fixture
def zone(monkeypatch, core_inproc):
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", LINK)
    monkeypatch.setattr(coreclient, "route", lambda: pytest.fail("гость взял клиента core"))
    z = Zone(monkeypatch)
    yield z
    assert core_inproc.calls == [], f"гость дошёл до core: {core_inproc.calls}"


def _zone_layout():
    _layout()
    routing.ensure_mss_clamp()
    backend.get().hooks_put([NET])


def test_guest_puts_the_same_table_in_its_zone(zone):
    _zone_layout()
    k = zone.kernel
    assert set(k.sets) == {"vpn_base", "vpn_u2", "rt_src", "rt_src_u2"}, k.sets
    assert k.members("rt_src") == ["10.8.1.5", "10.8.1.6"] and k.members("rt_src_u2") == ["10.8.1.5"]
    assert k.rules("rt_marking") == [("mark", "rt_src", "vpn_base", 1), ("mark", "rt_src_u2", "vpn_u2", 1)]
    assert k.rules("prerouting") == [("hook", NET, "rt_marking")] and k.rules("forward") == [("clamp", LINK)]
    assert routing.list_sets() == ["rt_src", "rt_src_u2", "vpn_base", "vpn_u2"]
    assert routing.hook_present() is True and routing.mss_clamp_present() is True


def test_guest_reads_its_table_from_the_kernel_once(zone):
    """Образ зоны читается из ядра при первой правке и дальше живёт в памяти:
    правки не перечитывают таблицу (её читают только запросы состояния)."""
    routing.ensure_set("vpn_base", LEARNED)
    routing.replace_members("rt_src", OWNED, ["10.8.1.5"])
    routing.rebuild_chain([("rt_src", "vpn_base")])
    backend.get().hooks_put([NET])
    assert zone.reads() == 1, f"образ зоны перечитан правками: {zone.reads()} чтений"


def test_guest_restart_over_a_standing_table_touches_nothing(zone):
    """Перезапуск гостя (образ в памяти потерян), таблица в зоне стоит: та же
    сверка — ни одной операции `nft -f -`; наученное цело."""
    _zone_layout()
    zone.kernel.learn("vpn_base", "198.51.100.7")
    zone.kernel.learn("vpn_u2", "198.51.100.20")
    zone.restart()
    n = len(zone.loads())
    _zone_layout()
    assert zone.loads()[n:] == [], f"перезапуск гостя переставил таблицу:\n{zone.loads()[n:]}"
    assert zone.kernel.members("vpn_base") == ["198.51.100.7"] and zone.kernel.members("vpn_u2") == ["198.51.100.20"]


def test_guest_restart_without_the_table_puts_it_whole(zone):
    """Зона без таблицы (перезапуск машины): первая сверка ставит её целиком."""
    zone.restart()
    _zone_layout()
    assert set(zone.kernel.sets) == {"vpn_base", "vpn_u2", "rt_src", "rt_src_u2"} and zone.kernel.rules("prerouting")


def test_guest_learned_survives_every_edit(zone):
    """Ни одна правка образа не трогает состав наборов назначений: операция
    только создаёт их, если их нет."""
    _zone_layout()
    zone.kernel.learn("vpn_base", "198.51.100.7")
    zone.kernel.learn("vpn_u2", "198.51.100.20")
    routing.replace_members("rt_src", OWNED, ["10.8.1.9"])
    routing.ensure_set("vpn_u7", LEARNED)
    routing.replace_members("rt_src_u7", OWNED, [])
    routing.rebuild_chain([("rt_src", "vpn_base"), ("rt_src_u2", "vpn_u2"), ("rt_src_u7", "vpn_u7")])
    routing.ensure_mss_clamp("awglink2")
    backend.get().hooks_put([])
    routing.rebuild_chain([("rt_src", "vpn_base"), ("rt_src_u2", "vpn_u2")])
    routing.destroy_set("rt_src_u7")
    routing.destroy_set("vpn_u7")
    assert zone.kernel.members("vpn_base") == ["198.51.100.7"], zone.kernel.sets
    assert zone.kernel.members("vpn_u2") == ["198.51.100.20"], zone.kernel.sets


def test_guest_destroy_set_removes_only_the_named_set(zone):
    _zone_layout()
    routing.ensure_set("vpn_u7", LEARNED)
    routing.destroy_set("vpn_u7")
    assert set(zone.kernel.sets) == {"vpn_base", "vpn_u2", "rt_src", "rt_src_u2"}, zone.kernel.sets
    assert "delete set inet awg_bot_route vpn_u7" in zone.loads()[-1]


def test_guest_destroy_set_under_a_rule_is_a_log_line_and_the_kernel_untouched(zone, caplog):
    _zone_layout()
    n = len(zone.loads())
    with caplog.at_level(logging.INFO, logger="awgbot.routing"):
        routing.destroy_set("vpn_u2")
    assert "vpn_u2" in zone.kernel.sets and zone.loads()[n:] == []
    assert any("vpn_u2" in r.getMessage() for r in caplog.records), caplog.text


def test_guest_kernel_refusal_is_a_routing_error_and_the_image_stays(zone):
    """nft зоны отказал — `RoutingError`, образ в памяти прежний: следующая та
    же сверка пробует снова, а не считает, что всё уже стоит."""
    _zone_layout()
    before = backend._zone._image
    zone.host.on(NFT_LOAD, Done(1, "", "Error: Could not process rule: No buffer space available"))
    with pytest.raises(routing.RoutingError) as ei:
        routing.replace_members("rt_src", OWNED, ["10.8.1.9"])
    assert not isinstance(ei.value, routing.RoutingUnavailable)
    assert backend._zone._image == before, "образ принят, хотя ядро его не взяло"
    zone.host.on(NFT_LOAD, zone.kernel.nft_load)
    routing.replace_members("rt_src", OWNED, ["10.8.1.9"])
    assert zone.kernel.members("rt_src") == ["10.8.1.9"], "повтор после отказа не поставил состав"


def test_guest_without_nft_is_routing_unavailable(zone):
    zone.missing.add("nft")
    with pytest.raises(routing.RoutingUnavailable):
        routing.ensure_set("vpn_base", LEARNED)
    with pytest.raises(routing.RoutingUnavailable):
        backend.get().seen()


def test_guest_nft_timeout_is_a_routing_error(zone):
    zone.slow.add("nft")
    with pytest.raises(routing.RoutingError):
        routing.ensure_set("vpn_base", LEARNED)


def test_guest_unreadable_table_is_a_routing_error_before_any_edit(zone):
    zone.host.on(ROUTE_LIST, Done(0, "garbage", ""))
    with pytest.raises(routing.RoutingError):
        routing.ensure_set("vpn_base", LEARNED)
    assert zone.loads() == []


def test_guest_set_name_out_of_shape_is_refused_before_nft(zone):
    for call in (lambda: routing.ensure_set("vpn base", LEARNED),
                 lambda: routing.replace_members("set", OWNED, []),
                 lambda: backend.get().set_del("vpn_u2; flush ruleset")):
        with pytest.raises(routing.RoutingError):
            call()
    assert zone.loads() == [], zone.loads()


def test_guest_rule_on_a_missing_set_is_refused_before_nft(zone):
    _zone_layout()
    n = len(zone.loads())
    with pytest.raises(routing.RoutingError):
        routing.rebuild_chain([("rt_src", "vpn_base"), ("rt_src_u9", "vpn_u9")])
    assert zone.loads()[n:] == []


def test_guest_snapshot_and_counts_read_the_zone_kernel(zone):
    _zone_layout()
    zone.kernel.learn("vpn_base", "198.51.100.7")
    assert routing.snapshot_sets(only=["rt_src"]) == {"vpn_base": set(), "vpn_u2": set(),
                                                      "rt_src": {"10.8.1.5", "10.8.1.6"}, "rt_src_u2": set()}
    assert routing.set_count("vpn_base") == 1


def test_guest_without_the_table_sees_nothing(zone):
    assert backend.get().seen() == backend.Seen(False, {}, 0, (), ())
    assert routing.list_sets() == [] and routing.snapshot_sets() == {} and routing.hook_present() is False


def test_the_executor_follows_the_guest_mode(monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)
    assert backend.get() is backend._zone
    monkeypatch.setattr(config, "GUEST", False)
    assert backend.get() is backend._core


# ── самопроверка: инструменты и ответ исполнителя таблицы ────────────────────
# Факты о хосте (`ip`, резолвер и его сборка) самопроверка берёт одним
# снимком у исполнителя: на хосте — у core (`route.facts`, подставной хост
# `core_inproc`: `ip` — у ядра транзита, резолвер и юниты — `facts`), у гостя —
# сам в зоне.
def _check_tools():
    from awgbot.infra.routing import selfcheck
    selfcheck._check_host_tools(backend.get().facts(LINK, []))


@pytest.fixture
def tools(core):
    return core


def test_self_check_tools_pass_without_the_table(tools):
    """Таблицы транзита ещё нет — это годится: её поставит первая сверка.
    Счесть отсутствие отказом — взаимоблокировка: фича «недоступна», сверка не
    идёт, таблица не появится никогда."""
    _check_tools()


def test_self_check_tools_without_ip_is_unavailable(tools):
    tools.host.on(("ip",), ApiError("unavailable", {"cmd": "ip"}))
    with pytest.raises(routing.RoutingUnavailable, match="ip не установлен"):
        _check_tools()


def test_self_check_tools_with_core_unavailable_is_unavailable(tools, monkeypatch):
    """Core не отвечает — фактов нет: фича неработоспособна, а не «проверка упала»."""
    monkeypatch.setattr(tools, "call", lambda *a, **k: (_ for _ in ()).throw(
        RemoteError("unavailable", {"why": "socket"}, via="core")))
    with pytest.raises(routing.RoutingUnavailable):
        _check_tools()


def test_self_check_tools_with_nft_unavailable_at_core_is_unavailable(tools):
    tools.host.on(ROUTE_LIST, ApiError("unavailable", {"cmd": "nft"}))
    with pytest.raises(routing.RoutingUnavailable):
        _check_tools()


def test_self_check_tools_with_a_kernel_without_nftables_is_unavailable(tools):
    """Виртуализация уровня ОС: программа есть, таблицу ядро не принимает —
    фича неработоспособна, и сказать это надо до того, как кому-то включили
    режим, а не отказом сверки потом."""
    tools.host.on(ROUTE_LIST, Done(2, "", "netlink: Error: cache initialization failed: Protocol not supported"))
    with pytest.raises(routing.RoutingUnavailable, match="nftables недоступна"):
        _check_tools()


# ── гость: имена из базы второй стороны в текст правил не идут ───────────────
# У гостя имя линка подрезки, имена наборов в правилах и подсети рубильника —
# из базы второй стороны пары, а nft он зовёт сам. Строка с кавычкой и «;» —
# свои команды nft в пространстве зоны (сброс её правил).
@pytest.mark.parametrize("link", ['awglink"; flush ruleset; "', "awg link", "", "-awg", "a" * 16])
def test_guest_clamp_with_a_link_out_of_shape_is_refused_before_nft(zone, link):
    with pytest.raises(routing.RoutingError) as ei:
        backend.get().clamp_add(link)
    assert not isinstance(ei.value, routing.RoutingUnavailable)
    assert zone.loads() == [], zone.loads()


@pytest.mark.parametrize("pairs, mark", [
    ([("rt_src", 'vpn_base"; flush ruleset; "')], 1),
    ([('rt_src x', "vpn_base")], 1),
    ([("rt_src", "vpn_base")], 0),
    ([("rt_src", "vpn_base")], 0x80000000),
], ids=["dst-quote", "src-space", "mark-zero", "mark-high"])
def test_guest_rules_out_of_shape_are_a_routing_error_before_nft(zone, pairs, mark):
    """Правило с именем не по форме или с меткой вне предела — `RoutingError`
    (сверка его ловит), а не голый `ValueError`, и до nft не доходит."""
    _zone_layout()
    n = len(zone.loads())
    with pytest.raises(routing.RoutingError):
        backend.get().rules_put(pairs, mark)
    assert zone.loads()[n:] == [], zone.loads()[n:]


@pytest.mark.parametrize("net", ["10.8.1.0/24; flush ruleset", "garbage", "10.8.1.0/33"])
def test_guest_hooks_out_of_shape_are_a_routing_error_before_nft(zone, net):
    with pytest.raises(routing.RoutingError):
        backend.get().hooks_put([net])
    assert zone.loads() == [], zone.loads()


def test_guest_clamp_in_shape_still_goes(zone):
    assert backend.get().clamp_add("awg-link.1") is True
    assert ("clamp", "awg-link.1") in zone.kernel.rules("forward"), zone.kernel.rules("forward")


# ── самопроверка: резолвер умеет наборы nftables ─────────────────────────────
def test_self_check_needs_dnsmasq_on_the_host(tools):
    tools.facts.dnsmasq = None
    with pytest.raises(routing.RoutingUnavailable, match="dnsmasq не установлен"):
        _check_tools()


@pytest.mark.parametrize("version", [
    "Dnsmasq version 2.89\nCompile time options: IPv6 GNU-getopt DBus no-UBus i18n IDN2 DHCP DHCPv6 no-Lua TFTP "
    "conntrack ipset no-nftset auth cryptohash DNSSEC loop-detect inotify dumpfile\n",
    "Dnsmasq version 2.80\nCompile time options: IPv6 GNU-getopt DBus i18n IDN DHCP DHCPv6 no-Lua TFTP conntrack "
    "ipset auth nettlehash DNSSEC loop-detect inotify dumpfile\n",
], ids=["built-without", "too-old"])
def test_self_check_refuses_a_dnsmasq_without_nftset(tools, version):
    """Резолвер, собранный без `nftset` (или до него), конфиг списков с
    `nftset=` отвергнет: наборы назначений останутся пустыми, режим молча не
    заработает, а прежнюю обвязку уборка при включении уже снесла бы. Сказать
    это надо самопроверкой — до того, как режим включили."""
    tools.facts.dnsmasq = version
    with pytest.raises(routing.RoutingUnavailable, match="nftset"):
        _check_tools()


def test_self_check_takes_the_host_facts_in_one_call(tools, monkeypatch):
    """Самопроверку зовут такт и рендер экранов: факты хоста — один вопрос
    исполнителю, сборка резолвера в нём спрошена один раз."""
    from awgbot.infra.routing import selfcheck
    monkeypatch.setattr(config, "ROUTING_ENABLED", True)
    tools.route.subnet_routes.update({s: [{"dst": s, "dev": i}] for s, i in config.routing_client_subnets()})
    from awgbot.infra import nftguard
    monkeypatch.setattr(nftguard, "nat_covers", lambda subnet: True)
    try:
        assert selfcheck.self_check(force=True) == (True, "ок")
    finally:
        selfcheck.invalidate_self_check()
    assert tools.calls.count("route.facts") == 1, tools.calls
    asked = [c for c in tools.host.commands() if c[0] == "dnsmasq"]
    assert asked == [("dnsmasq", "--version")], asked


def test_self_check_without_ip_on_the_host_names_ip(tools, monkeypatch):
    """Полная самопроверка (с подсетями пользователей) на хосте без `ip`:
    человек видит «ip не установлен на хосте» — то, что ставить, — а не
    отказ core, по которому не понять, чего не хватает."""
    from awgbot.infra.routing import selfcheck
    monkeypatch.setattr(config, "ROUTING_ENABLED", True)
    tools.host.on(("ip",), ApiError("unavailable", {"cmd": "ip"}))
    try:
        assert selfcheck.self_check(force=True) == (False, "ip не установлен на хосте")
    finally:
        selfcheck.invalidate_self_check()


def test_guest_self_check_takes_its_facts_in_the_zone(zone, monkeypatch):
    """Гость спрашивает факты в зоне сам: core хоста про зону не знает."""
    from awgbot.infra.routing import selfcheck
    selfcheck._check_host_tools(backend.get().facts(LINK, []))
    zone.missing.add("dnsmasq")
    with pytest.raises(routing.RoutingUnavailable, match="dnsmasq не установлен"):
        selfcheck._check_host_tools(backend.get().facts(LINK, []))
    zone.dnsmasq = "Dnsmasq version 2.89\nCompile time options: IPv6 no-nftset\n"
    zone.missing.discard("dnsmasq")
    with pytest.raises(routing.RoutingUnavailable, match="nftset"):
        selfcheck._check_host_tools(backend.get().facts(LINK, []))


# ── списки доменов резолвера ─────────────────────────────────────────────────
# На хосте конфиг резолвера собирает, проверяет и применяет core; у гостя — сам
# процесс тем же сборщиком в файл зоны. Цена ошибки: гость, дошедший до core,
# переписывает списки резолвера хоста своими; отказ core, ставший не тем
# исключением, — сверка падает, а не докладывает о сбое резолвера.
LISTS = [("vpn_base", ["gosuslugi.ru", "ozon.ru"]), ("vpn_u2", ["ozon.ru", "lk.bank.ru"])]


def _lists_text(lists):
    from awgbot.core.route import lists as core_lists
    from awgbot.core.route.model import DomainList
    return core_lists.render(core_lists.body_of([DomainList(n, tuple(d)) for n, d in lists]))


def test_domain_lists_on_the_host_go_to_core_and_land_in_the_resolver_file(core):
    from awgbot.core.route import lists as core_lists
    assert routing.put_domain_lists(LISTS) is True
    assert core.host.files[core_lists.CONF].data == _lists_text(LISTS).encode()
    assert core.calls.count("route.domains_put") == 1, core.calls
    assert routing.put_domain_lists(LISTS) is False, "те же списки — снова изменение"


def test_a_resolver_refusing_the_lists_is_a_routing_error_with_its_tail(core):
    """Резолвер не принял конфиг — сбой операции (`RoutingError` с программой и
    хвостом её вывода): сверка докладывает его администратору."""
    core.host.on(("dnsmasq", "--test"), Done(1, "", "dnsmasq: bad option at line 3"))
    with pytest.raises(routing.RoutingError) as ei:
        routing.put_domain_lists(LISTS)
    assert not isinstance(ei.value, routing.RoutingUnavailable)
    text = str(ei.value)
    assert "списки доменов" in text and "dnsmasq" in text and "bad option" in text, text


def test_a_failed_resolver_restart_is_a_routing_error(core):
    core.host.on(("systemctl", "restart"), Done(1, "", "Job for dnsmasq.service failed"))
    with pytest.raises(routing.RoutingError) as ei:
        routing.put_domain_lists(LISTS)
    assert not isinstance(ei.value, routing.RoutingUnavailable)
    assert "systemctl" in str(ei.value), ei.value


@pytest.mark.parametrize("prefix, cmd", [(("dnsmasq",), "dnsmasq"), (("systemctl",), "systemctl")])
def test_no_resolver_tools_on_the_host_is_routing_unavailable(core, prefix, cmd):
    core.host.on(prefix, ApiError("unavailable", {"cmd": cmd}))
    with pytest.raises(routing.RoutingUnavailable):
        routing.put_domain_lists(LISTS)


def test_domain_lists_with_a_core_that_does_not_answer_are_routing_unavailable(core, monkeypatch):
    monkeypatch.setattr(core, "call", lambda *a, **k: (_ for _ in ()).throw(
        RemoteError("unavailable", {"why": "socket"}, via="core")))
    with pytest.raises(routing.RoutingUnavailable):
        routing.put_domain_lists(LISTS)


@pytest.mark.parametrize("lists", [[("vpn_base", ["a.ru\nserver=203.0.113.53"])],
                                   [("vpn base", ["a.ru"])],
                                   [("vpn_base", ["a.ru"]), ("vpn_base", ["b.ru"])],
                                   [("vpn_base", ["a" * 254])]],
                         ids=["domain", "name", "twice", "over-contract"])
def test_domain_lists_out_of_shape_are_a_routing_error_and_no_file(core, lists):
    """Не по форме — `RoutingError` (core отверг или кодек не пустил), а не
    `ValueError`, который сверка не ловит; файла резолвера нет."""
    from awgbot.core.route import lists as core_lists
    with pytest.raises(routing.RoutingError) as ei:
        routing.put_domain_lists(lists)
    assert not isinstance(ei.value, routing.RoutingUnavailable)
    assert core_lists.CONF not in core.host.files


@pytest.fixture
def zone_writes(zone, monkeypatch):
    """Гость: запись конфига резолвера зоны — журнал текстов."""
    from awgbot.infra.routing import feeds
    seen = []
    monkeypatch.setattr(feeds, "write_dnsmasq_conf", lambda text, path=None: seen.append((text, path)) or True)
    return seen


def test_guest_domain_lists_are_the_same_text_core_would_write(zone_writes):
    """Гость пишет тем же сборщиком, что core: один и тот же образ списков —
    один и тот же конфиг резолвера на хосте и в зоне. Пишет через запись
    гостя (файл зоны, рестарт его резолвера), путь — из его настроек."""
    assert routing.put_domain_lists(LISTS) is True
    assert zone_writes == [(_lists_text(LISTS), None)], zone_writes


@pytest.mark.parametrize("lists", [[("vpn_base", ["a.ru\nserver=203.0.113.53"])],
                                   [("vpn base", ["a.ru"])],
                                   [("vpn_base", ["a.ru"]), ("vpn_base", ["b.ru"])]],
                         ids=["domain", "name", "twice"])
def test_guest_domain_lists_out_of_shape_are_a_routing_error_before_the_file(zone_writes, lists):
    with pytest.raises(routing.RoutingError) as ei:
        routing.put_domain_lists(lists)
    assert not isinstance(ei.value, routing.RoutingUnavailable)
    assert zone_writes == [], "негодные списки гостя дошли до записи"


def test_guest_domain_lists_pass_the_guest_writer_for_real(zone, monkeypatch, tmp_path):
    """Сборщик core и рубеж записи гостя согласованы: законный конфиг (шапка,
    домен в двух наборах) записью гостя принимается, файл зоны — текст
    сборщика, проверка и рестарт резолвера — по разу; повтор — без рестарта."""
    import types
    from awgbot.infra.routing import feeds
    path = tmp_path / "dnsmasq-rf.conf"
    monkeypatch.setattr(config, "ROUTING_DNSMASQ_CONF", str(path))
    seen = []
    monkeypatch.setattr(feeds.subprocess, "run", lambda args, **kw: seen.append(tuple(args)) or
                        types.SimpleNamespace(returncode=0, stdout=b"", stderr=b""))
    monkeypatch.setattr(feeds.systemd, "restart", lambda unit, timeout=30: seen.append(("restart", unit)) or
                        types.SimpleNamespace(returncode=0, stdout=b"", stderr=b""))
    assert routing.put_domain_lists(LISTS) is True
    assert path.read_text(encoding="utf-8") == _lists_text(LISTS)
    assert [s[0] for s in seen] == ["dnsmasq", "restart"], seen
    assert routing.put_domain_lists(LISTS) is False and len(seen) == 2, seen


# ── «не узнать» против «нет» ─────────────────────────────────────────────────
# Перегрузка core (`busy`), срок вызова или программы — то же «не узнать», что
# и недоступность: зонд РФ-доступа не вправе читать их как молчание шлюза. Иначе
# минута перегрузки core засчитывалась бы в счёт к переключению на резервный
# слот, и человек получал бы переключение, которого шлюз не заслужил.
@pytest.mark.parametrize("refusal", [
    RemoteError("busy", {"why": "pool"}, via="core"),
    RemoteError("timeout", {}, via="core"),
    RemoteError("failed", {"cmd": "nft", "why": "timeout", "tail": ""}, via="core"),
], ids=["busy", "timeout", "program-timeout"])
def test_an_overloaded_or_late_core_is_routing_unavailable_not_an_error(core, monkeypatch, refusal):
    monkeypatch.setattr(core, "call", lambda *a, **k: (_ for _ in ()).throw(refusal))
    with pytest.raises(routing.RoutingUnavailable) as ei:
        routing.ensure_set("vpn_base", LEARNED)
    said = "служба хоста занята (pool)" if refusal.name == "busy" else f"служба хоста отказала ({refusal.name}"
    assert said in str(ei.value), str(ei.value)


def test_a_program_failing_for_another_reason_stays_a_routing_error(core, monkeypatch):
    """`failed` не по сроку — настоящий отказ операции, его прятать как «не
    узнать» нельзя: сверка обязана его показать."""
    monkeypatch.setattr(core, "call", lambda *a, **k: (_ for _ in ()).throw(
        RemoteError("failed", {"cmd": "nft", "code": 1, "tail": "Error: syntax"}, via="core")))
    with pytest.raises(routing.RoutingError) as ei:
        routing.ensure_set("vpn_base", LEARNED)
    assert not isinstance(ei.value, routing.RoutingUnavailable), "отказ ядра спрятан как «не узнать»"


# ── самопроверка: маскарад ───────────────────────────────────────────────────
def _route(iface):
    import types
    return types.SimpleNamespace(present=True, dev=iface, text=f"10.8.1.0/24 dev {iface}")


def test_a_core_refusing_the_nat_question_is_a_failed_check_not_a_missing_masquerade(core, monkeypatch):
    """Core не ответил о маскараде — самопроверка говорит «проверка не
    удалась», а не «на хосте нет MASQUERADE»: ложная причина отправила бы
    администратора чинить файервол, который в порядке."""
    from awgbot.infra import nftguard
    from awgbot.infra.routing import selfcheck

    def refused(subnet):
        raise nftguard.GuardError("состояние файервола: служба хоста не отвечает")

    monkeypatch.setattr(nftguard, "nat_covers", refused)
    with pytest.raises(routing.RoutingError) as ei:
        selfcheck._check_subnet_plumbing(NET, "awg0", _route("awg0"))
    assert not isinstance(ei.value, routing.RoutingUnavailable), "«не узнать» выдано за неработоспособность"
    text = str(ei.value)
    assert text.startswith("проверка не удалась") and "служба хоста не отвечает" in text, text
    assert "MASQUERADE" not in text, text


def test_a_host_without_the_masquerade_is_still_named(core, monkeypatch):
    from awgbot.infra import nftguard
    from awgbot.infra.routing import selfcheck
    monkeypatch.setattr(nftguard, "nat_covers", lambda subnet: False)
    with pytest.raises(routing.RoutingUnavailable, match="нет MASQUERADE для 10.8.1.0/24"):
        selfcheck._check_subnet_plumbing(NET, "awg0", _route("awg0"))


def test_the_guest_does_not_ask_the_host_table_about_the_masquerade(monkeypatch):
    """У гостя маскарад держит зона (её таблица), а не таблица файервола хоста:
    вопрос `nat_covers` у гостя всегда «нет», и самопроверка в зоне падала бы
    «нет MASQUERADE» — сверка транзита и такт живости слотов в зоне не шли бы."""
    from awgbot.infra import nftguard
    from awgbot.infra.routing import selfcheck
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(nftguard, "nat_covers", lambda subnet: pytest.fail("гость спросил маскарад у таблицы хоста"))
    selfcheck._check_subnet_plumbing(NET, "awg0", _route("awg0"))
