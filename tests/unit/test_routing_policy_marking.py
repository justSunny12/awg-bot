"""Рубильник маркировки транзита: `set_marking_enabled` (infra/routing/policy.py).

Включение ставит только то, без чего метка никуда не ведёт: правило выбора
таблицы (правкой образа политики у core; стоящее не дублируется), и маршрут таблицы, если в ней нет
маршрута ВОВСЕ, — и переходы в правила маркировки на каждую подсеть
пользователей. Стоящий маршрут не трогается: его ведёт переключение слотов.
Выключение — только снятие переходов: правило, маршрут, наборы и правила
маркировки остаются (по ним зонд живости проверяет путь в деградации).

Цена ошибки: включение, переписывающее маршрут линком из настроек, при
активном втором слоте уводит трафик всех профилей на первый шлюз — в лежащий
линк, если первый шлюз лежит, до следующего такта; второй `ip rule add` на
каждое включение — дубли правил копятся; выключение, снимающее правило, —
зонд в деградации идёт не тем путём и вернуться из неё бот может только
вслепую.
"""
from __future__ import annotations

import pytest

from awgbot.common import config
from awgbot.core.os.host import Done
from awgbot.infra import routing
from tests.unit._routing_zone import Zone

pytestmark = pytest.mark.unit

NET, NET2 = "10.8.1.0/24", "10.9.1.0/24"
LINK, LINK2 = "awglink", "awglink2"
TABLE = str(config.ROUTING_TABLE)


class _Host:
    """Хост: таблица транзита и политика маршрутизации — у core (`core_inproc`),
    его ядро — `core.route` (`ip_rules`, `ip_routes`). Сам бот команд `ip` не
    зовёт: запуск программ процесса бота перехвачен (`zone.runs`) — что туда
    попало, ушло мимо core. `rule` — правило фичи уже стоит, `route` — линк
    маршрута таблицы фичи (None — маршрута нет)."""

    def __init__(self, monkeypatch, core, *, rule=False, route=None, hooked=False):
        monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", LINK)
        monkeypatch.setattr(config, "routing_client_subnets", lambda: [(NET, "awg0"), (NET2, "awg1")])
        self.core = core
        self.kernel = core.route
        self.kernel.links.add(LINK2)
        self.zone = Zone(monkeypatch, guest=False)
        if rule:
            self.kernel.ip_rules.append({"priority": 100, "src": "all", "fwmark": "0x1", "fwmask": "0x1",
                                         "table": TABLE})
        if route:
            self.kernel.ip_routes[int(TABLE)] = [{"dst": "default", "dev": route, "flags": []}]
        if hooked:
            routing.backend.get().hooks_put([NET, NET2])

    @property
    def route(self):
        return self.kernel.route_dev(int(TABLE))

    def feature_rules(self):
        return [r for r in self.kernel.rule_lines() if r == ("0x1/0x1", TABLE)]

    def ip(self, *what):
        """Запуски `ip` у core с этими словами после `ip`, по порядку."""
        return [c for c in self.core.host.commands() if c[0] == "ip" and c[1:1 + len(what)] == what]

    def runs(self):
        return len(self.core.host.commands())

    def own_ip(self):
        """Команды `ip`, запущенные самим ботом, мимо core."""
        return [a for a, _ in self.zone.runs if a[0] == "ip"]

    def hooks(self):
        return [r[1] for r in self.core.route.rules("prerouting")]

    def edits(self):
        return [c for c in self.core.calls if c not in ("route.state", "route.policy_state")]


@pytest.fixture
def host(monkeypatch, core_inproc):
    monkeypatch.setattr(config, "GUEST", False)
    return lambda **kw: _Host(monkeypatch, core_inproc, **kw)


def test_switch_on_from_scratch_puts_the_rule_the_route_and_every_hook(host):
    h = host()
    routing.set_marking_enabled(True)
    assert len(h.ip("rule", "add")) == 1 and len(h.feature_rules()) == 1, h.kernel.ip_rules
    assert h.route == LINK and len(h.ip("route", "replace")) == 1
    assert sorted(h.hooks()) == [NET, NET2], "переход не на каждую подсеть пользователей"
    assert h.own_ip() == [], f"бот сам зовёт ip мимо core: {h.own_ip()}"


def test_switch_on_with_the_rule_standing_does_not_add_a_second_one(host):
    h = host(rule=True, route=LINK)
    routing.set_marking_enabled(True)
    assert h.ip("rule", "add") == [], "второе правило поверх стоящего — дубли копятся"
    assert len(h.feature_rules()) == 1
    assert sorted(h.hooks()) == [NET, NET2]


def test_switch_on_keeps_a_route_into_the_other_slot_link(host):
    """Сторож дефекта: активен второй слот, маршрут таблицы — в его линк.
    Включение маркировки маршрут не переписывает линком из настроек (первым
    шлюзом): трафик остаётся на том шлюзе, который выбрал автомат слотов."""
    h = host(rule=True, route=LINK2)
    routing.set_marking_enabled(True)
    assert h.route == LINK2, "включение увело трафик с активного слота на линк из настроек"
    assert h.ip("route", "replace") == [], h.ip("route", "replace")
    assert sorted(h.hooks()) == [NET, NET2]


def test_switch_on_keeps_a_route_the_slot_switch_put_through_core(host):
    """То же, когда маршрут поставило переключение слотов через core (образ
    помнит активный линк): включение его не переписывает, и такт core тоже."""
    h = host()
    routing.switch_active(LINK2)
    routing.set_marking_enabled(True)
    h.core.core.check()
    assert h.route == LINK2
    assert len(h.ip("route", "replace")) == 1, h.ip("route", "replace")


def test_switch_on_when_the_hooks_stand_runs_nothing(host):
    """Рубильник уже включён — ни одной команды: включение зовут каждый такт."""
    h = host(rule=True, route=LINK2, hooked=True)
    n_runs, n_edits = h.runs(), len(h.edits())
    routing.set_marking_enabled(True)
    assert [c for c in h.core.host.commands()[n_runs:] if c[0] == "ip"] == [], h.core.host.commands()[n_runs:]
    assert h.edits()[n_edits:] == [], f"повтор включения правил образ: {h.edits()[n_edits:]}"
    assert h.route == LINK2


def test_switch_on_with_only_part_of_the_hooks_completes_them(host):
    """Переход стоит на одну подсеть из двух (переезд профилей начался после
    включения) — «не включено»: переходы ставятся на обе."""
    h = host(rule=True, route=LINK)
    routing.backend.get().hooks_put([NET])
    routing.set_marking_enabled(True)
    assert sorted(h.hooks()) == [NET, NET2]


def test_switching_on_twice_adds_the_rule_once(host):
    h = host()
    routing.set_marking_enabled(True)
    routing.set_marking_enabled(False)
    routing.set_marking_enabled(True)
    assert len(h.feature_rules()) == 1 and len(h.ip("rule", "add")) == 1, h.kernel.ip_rules
    assert sorted(h.hooks()) == [NET, NET2]


def test_without_a_link_in_the_settings_nothing_runs(host, monkeypatch):
    """Функция выключена в конфиге (ключ линка пуст) — ни включение, ни
    выключение ничего не трогают: это аварийный рубильник."""
    h = host()
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "")
    n = h.runs()
    routing.set_marking_enabled(True)
    routing.set_marking_enabled(False)
    assert h.core.host.commands()[n:] == [] and h.edits() == [], (h.core.host.commands()[n:], h.edits())


def test_switch_off_takes_down_only_the_hooks(host):
    """Деградация: переходы сняты — и только они; правило выбора таблицы и
    маршрут стоят (по ним зонд проверяет путь), наборы и правила маркировки целы."""
    h = host(rule=True, route=LINK2, hooked=True)
    routing.ensure_set("vpn_base", routing.sets.LEARNED)
    routing.replace_members("rt_src", routing.sets.OWNED, ["10.8.1.5"])
    routing.rebuild_chain([("rt_src", "vpn_base")])
    h.core.route.learn("vpn_base", "198.51.100.7")
    n = h.runs()
    routing.set_marking_enabled(False)
    assert h.hooks() == [], "переходы остались — маркировка не снята"
    assert [c for c in h.core.host.commands()[n:] if c[0] == "ip"] == [], "выключение тронуло ip rule или маршрут"
    assert h.route == LINK2 and len(h.feature_rules()) == 1
    assert h.core.route.rules("rt_marking") == [("mark", "rt_src", "vpn_base", 1)]
    assert h.core.route.members("vpn_base") == ["198.51.100.7"]
    assert routing.hook_present() is False


def test_switch_off_twice_changes_nothing_the_second_time(host):
    h = host(rule=True, route=LINK, hooked=True)
    routing.set_marking_enabled(False)
    n = len(h.zone.loads()) + len([e for e in h.core.host.events if e.argv == ("nft", "-f", "-")])
    routing.set_marking_enabled(False)
    assert len(h.zone.loads()) + len([e for e in h.core.host.events if e.argv == ("nft", "-f", "-")]) == n, \
        "повторное выключение переставило таблицу"


def test_a_refused_rule_add_leaves_the_marking_off(host):
    """`ip rule add` отказал — переходы не ставятся: метка без правила выбора
    таблицы никуда не ведёт, а рубильник показывал бы включённое состояние."""
    h = host(route=LINK)
    h.core.host.on(("ip", "rule", "add"), Done(2, "", "RTNETLINK answers: Operation not permitted"))
    with pytest.raises(routing.RoutingError, match="Operation not permitted"):
        routing.set_marking_enabled(True)
    assert h.hooks() == [] and routing.hook_present() is False
