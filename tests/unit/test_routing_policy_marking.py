"""Рубильник маркировки транзита: `set_marking_enabled` (infra/routing/policy.py).

Включение ставит только то, без чего метка никуда не ведёт: правило выбора
таблицы (`ip rule`), если его нет, и маршрут таблицы, если в ней нет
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
    """Хост: таблица транзита — у core (`core_inproc`), `ip rule` и маршруты
    таблицы фичи — состоянием здесь, команды `ip` — через настоящий `_host`."""

    def __init__(self, monkeypatch, core, *, rule=False, route=None, hooked=False):
        monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", LINK)
        monkeypatch.setattr(config, "routing_client_subnets", lambda: [(NET, "awg0"), (NET2, "awg1")])
        self.core = core
        self.zone = Zone(monkeypatch, guest=False)
        self.rules = ["0:\tfrom all lookup local", "32766:\tfrom all lookup main", "32767:\tfrom all lookup default"]
        if rule:
            self.rules.insert(1, f"100:\tfrom all fwmark 0x1/0x1 lookup {TABLE}")
        self.route = route                                   # маршрут по умолчанию таблицы фичи (линк) или None
        host = self.zone.host
        host.on(("ip", "rule", "show"), lambda a, s: Done(0, "".join(r + "\n" for r in self.rules), ""))
        host.on(("ip", "rule", "add"), self._rule_add)
        host.on(("ip", "route", "show", "default", "table", TABLE), self._route_show)
        host.on(("ip", "route", "replace", "default", "dev"), self._route_replace)
        if hooked:
            routing.backend.get().hooks_put([NET, NET2])

    def _rule_add(self, argv, stdin):
        assert argv[3:] == ("fwmark", "0x1/0x1", "lookup", TABLE), argv
        self.rules.insert(1, f"100:\tfrom all fwmark 0x1/0x1 lookup {TABLE}")
        return Done(0, "", "")

    def _route_show(self, argv, stdin):
        return Done(0, f"default dev {self.route} scope link \n" if self.route else "", "")

    def _route_replace(self, argv, stdin):
        assert argv[6:] == ("table", TABLE), argv
        self.route = argv[5]
        return Done(0, "", "")

    def ip(self, *what):
        """Запуски `ip` с этими словами после `ip`, по порядку."""
        return [args for args, _ in self.zone.runs if args[0] == "ip" and args[1:1 + len(what)] == what]

    def hooks(self):
        return [r[1] for r in self.core.route.rules("prerouting")]

    def edits(self):
        return [c for c in self.core.calls if c != "route.state"]


@pytest.fixture
def host(monkeypatch, core_inproc):
    monkeypatch.setattr(config, "GUEST", False)
    return lambda **kw: _Host(monkeypatch, core_inproc, **kw)


def test_switch_on_from_scratch_puts_the_rule_the_route_and_every_hook(host):
    h = host()
    routing.set_marking_enabled(True)
    assert len(h.ip("rule", "add")) == 1, h.zone.runs
    assert h.route == LINK and len(h.ip("route", "replace")) == 1
    assert sorted(h.hooks()) == [NET, NET2], "переход не на каждую подсеть пользователей"


def test_switch_on_with_the_rule_standing_does_not_add_a_second_one(host):
    h = host(rule=True, route=LINK)
    routing.set_marking_enabled(True)
    assert h.ip("rule", "add") == [], "второе правило поверх стоящего — дубли копятся"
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


def test_switch_on_when_the_hooks_stand_runs_nothing(host):
    """Рубильник уже включён — ни одной команды: включение зовут каждый такт."""
    h = host(rule=True, route=LINK2, hooked=True)
    n_runs, n_edits = len(h.zone.runs), len(h.edits())
    routing.set_marking_enabled(True)
    assert [a for a, _ in h.zone.runs[n_runs:] if a[0] == "ip"] == [], h.zone.runs[n_runs:]
    assert h.edits()[n_edits:] == [], f"повтор включения правил образ: {h.edits()[n_edits:]}"
    assert h.route == LINK2


def test_switch_on_with_only_part_of_the_hooks_completes_them(host):
    """Переход стоит на одну подсеть из двух (переезд профилей начался после
    включения) — «не включено»: переходы ставятся на обе."""
    h = host(rule=True, route=LINK)
    routing.backend.get().hooks_put([NET])
    routing.set_marking_enabled(True)
    assert sorted(h.hooks()) == [NET, NET2]


def test_without_a_link_in_the_settings_nothing_runs(host, monkeypatch):
    """Функция выключена в конфиге (ключ линка пуст) — ни включение, ни
    выключение ничего не трогают: это аварийный рубильник."""
    h = host()
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "")
    n = len(h.zone.runs)
    routing.set_marking_enabled(True)
    routing.set_marking_enabled(False)
    assert h.zone.runs[n:] == [] and h.edits() == [], (h.zone.runs[n:], h.edits())


def test_switch_off_takes_down_only_the_hooks(host):
    """Деградация: переходы сняты — и только они; правило выбора таблицы и
    маршрут стоят (по ним зонд проверяет путь), наборы и правила маркировки целы."""
    h = host(rule=True, route=LINK2, hooked=True)
    routing.ensure_set("vpn_base", routing.sets.LEARNED)
    routing.replace_members("rt_src", routing.sets.OWNED, ["10.8.1.5"])
    routing.rebuild_chain([("rt_src", "vpn_base")])
    h.core.route.learn("vpn_base", "198.51.100.7")
    n = len(h.zone.runs)
    routing.set_marking_enabled(False)
    assert h.hooks() == [], "переходы остались — маркировка не снята"
    assert [a for a, _ in h.zone.runs[n:] if a[0] == "ip"] == [], "выключение тронуло ip rule или маршрут"
    assert h.route == LINK2 and any("fwmark" in r for r in h.rules)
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
    h.zone.host.on(("ip", "rule", "add"), Done(2, "", "RTNETLINK answers: Operation not permitted"))
    with pytest.raises(routing.RoutingError):
        routing.set_marking_enabled(True)
    assert h.hooks() == [] and routing.hook_present() is False
