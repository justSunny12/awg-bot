"""Сверка транзита (`_routing_apply`, `_routing_stand_down`) над настоящим
слоем наборов и правил: что оказывается в таблице `inet awg_bot_route`.

Слой наборов, правил и рубильника — настоящий (`infra/routing` через core в
том же процессе, `core_inproc`); подменены только самопроверка, запись
конфига резолвера и прочая обвязка хоста (`fake_routing`).

Раскладка: общий список — в одном наборе `vpn_base`, устройства всех
включённых профилей — в `rt_src`; свои `vpn_u<N>` и `rt_src_u<N>` — только у
профиля с личным списком. Цена ошибки: устройство выключенного профиля в
`rt_src` — его трафик к списку уходит на шлюз без спроса; набор назначений,
переписанный сверкой, — наученное стёрто и списки идут мимо шлюза; набор
профиля без личного списка, оставшийся в таблице, — однажды совпадёт по имени
с новым профилем, и чужие домены достанутся другому человеку; правила,
снятые раньше рубильника, — трафик на мгновение заходит в пустую маркировку.
"""
from __future__ import annotations

import pytest

from awgbot.common import config
from awgbot.infra import routing
from awgbot.infra.routing import marking, policy, selfcheck, sets
from tests.integration._services_routing_common import _device

pytestmark = pytest.mark.integration

# настоящие функции слоя — до подмен fake_routing
_REAL = {(sets, n): getattr(sets, n) for n in ("ensure_set", "replace_members", "destroy_set", "list_sets",
                                                "snapshot_sets")}
_REAL.update({(marking, "rebuild_chain"): marking.rebuild_chain,
              (policy, "set_marking_enabled"): policy.set_marking_enabled})


@pytest.fixture
def layer(services, fake_routing, core_inproc, monkeypatch):
    monkeypatch.setattr(config, "GUEST", False)
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awglink")
    for (part, name), fn in _REAL.items():
        monkeypatch.setattr(part, name, fn)
    monkeypatch.setattr(selfcheck, "available", lambda: True)   # инфраструктура есть и тогда, когда функция выключена
    return core_inproc


def _loads(core):
    return [e.stdin.decode("ascii") for e in core.host.events if e.kind == "run" and e.argv == ("nft", "-f", "-")]


def _three(services, make_active_client):
    """Три профиля: A и B с РФ-доступом, у B — личный список; C без доступа."""
    a = make_active_client(name="A", tg_id=8101)
    b = make_active_client(name="B", tg_id=8102)
    c = make_active_client(name="C", tg_id=8103)
    da = [_device(services, a, "A1"), _device(services, a, "A2")]
    db_ = [_device(services, b, "B1")]
    dc = [_device(services, c, "C1")]
    services.set_routing_allowed(a.id, True)
    services.set_routing_allowed(b.id, True)
    services.routing_add_domains(b.id, "bank.ru")
    return (a, da), (b, db_), (c, dc)


def _addrs(devs):
    return sorted((d.address for d in devs), key=lambda a: tuple(int(x) for x in a.split(".")))


def test_three_profiles_lay_out_into_the_common_and_one_personal_pair(services, make_active_client, layer,
                                                                       fake_routing):
    (a, da), (b, db_), (c, dc) = _three(services, make_active_client)
    k = layer.route
    assert set(k.sets) == {"vpn_base", "rt_src", routing.user_set(b.id), routing.src_set(b.id)}, \
        f"наборы не той раскладки: {sorted(k.sets)}"
    assert k.members("rt_src") == _addrs(da + db_), "в общем наборе устройств не все включённые (или лишние)"
    assert k.members(routing.src_set(b.id)) == _addrs(db_)
    assert routing.src_set(a.id) not in k.sets and routing.user_set(a.id) not in k.sets, \
        "у профиля без личного списка свои наборы"
    assert k.rules("rt_marking") == [("mark", "rt_src", "vpn_base", 1),
                                     ("mark", routing.src_set(b.id), routing.user_set(b.id), 1)]
    lines = [line for line in fake_routing.conf.splitlines() if line.startswith("nftset=")]
    # ссылка на набор в директиве резолвера: семейство и таблица транзита перед именем
    assert lines == [f"nftset=/bank.ru/4#inet#awg_bot_route#{routing.user_set(b.id)}",
                     "nftset=/gosuslugi.ru/4#inet#awg_bot_route#vpn_base"], lines


def test_a_profile_switched_off_leaves_rt_src_and_the_learned_stays(services, make_active_client, layer):
    (a, da), (b, db_), _c = _three(services, make_active_client)
    layer.route.learn("vpn_base", "198.51.100.7")
    services.set_routing_allowed(a.id, False)
    assert layer.route.members("rt_src") == _addrs(db_), "устройства выключенного профиля остались в маркировке"
    assert layer.route.members("vpn_base") == ["198.51.100.7"], "сверка стёрла наученное общего набора"


def test_a_profile_without_its_personal_list_loses_its_sets_devices_first(services, make_active_client, layer):
    (a, da), (b, db_), _c = _three(services, make_active_client)
    layer.route.learn("vpn_base", "198.51.100.7")
    n = len(_loads(layer))
    services.routing_clear_domains(b.id)
    assert routing.user_set(b.id) not in layer.route.sets and routing.src_set(b.id) not in layer.route.sets, \
        sorted(layer.route.sets)
    assert layer.route.rules("rt_marking") == [("mark", "rt_src", "vpn_base", 1)]
    assert layer.route.members("rt_src") == _addrs(da + db_), "профиль без личного списка выпал из общего"
    assert layer.route.members("vpn_base") == ["198.51.100.7"], "общий набор задет уборкой"
    drops = [t for t in _loads(layer)[n:] if "delete set" in t]
    gone = [line.split()[-1] for t in drops for line in t.splitlines() if line.startswith("delete set")]
    assert gone == [routing.src_set(b.id), routing.user_set(b.id)], f"порядок сноса не тот: {gone}"


def test_a_repeated_reconcile_does_not_touch_the_table(services, make_active_client, layer):
    _three(services, make_active_client)
    services.reconcile_routing()
    n, calls = len(_loads(layer)), len(layer.calls)
    services.reconcile_routing()
    services.reconcile_routing()
    assert _loads(layer)[n:] == [], "сверка без перемен переставила таблицу"
    # правила сверка отдаёт целиком каждый раз — core отвечает «образ тот же» и ядро не трогает;
    # прочие правки (наборы, их состав) без перемен не уходят вовсе
    edits = [c for c in layer.calls[calls:] if c not in ("route.state", "route.members", "route.rules_put")]
    assert edits == [], f"сверка без перемен правит образ: {edits}"


def test_stand_down_takes_the_switch_down_before_the_rules(services, make_active_client, layer, fake_routing):
    _three(services, make_active_client)
    routing.backend.get().hooks_put([config.ROUTING_CLIENT_SUBNET])
    layer.route.learn("vpn_base", "198.51.100.7")
    n = len(layer.calls)
    fake_routing.enabled = False                       # администратор выключил функцию
    services.reconcile_routing()
    edits = [c for c in layer.calls[n:] if c not in ("route.state", "route.members")]
    assert edits == ["route.hooks_put", "route.rules_put"], f"рубильник снят не первым: {edits}"
    assert layer.route.rules("prerouting") == [] and layer.route.rules("rt_marking") == []
    assert layer.route.members("vpn_base") == ["198.51.100.7"], "выключение функции стёрло наученное"
