"""Сторож гостевого режима для пакета infra/routing: гость к core хоста не ходит.

Гостевой экземпляр (резерв: бот второй стороны в зоне) работает от того же
пользователя, что и бот хоста, и core принял бы его за него. Таблицу транзита
гость ставит сам в сетевом пространстве зоны (`backend.InZone`); к core идёт
только исполнитель хоста (`backend.ViaCore`), и выбирает его `backend.get()`
по `config.GUEST`. Сторож держит обе половины: по исходникам — обращение к
`coreclient` есть только в методах `ViaCore`; делом — каждая открытая
функция пакета, доходящая до таблицы транзита (перечень находится сам по
исходникам), в гостевом режиме вызывается и не берёт клиента core ни разу.

Цена ошибки: наборы и правила резерва ложатся в таблицу транзита самого
хоста, а сверка гостя снимает маркировку хоста (правила и рубильник —
целиком): у всех профилей хоста транзит выключен, а гость считает, что всё
стоит. Клиент core гостю отказывает (`denied`), но слой превращает отказ в
`RoutingError` — гость молча терял бы функцию.
"""
from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from awgbot.common import config
from awgbot.infra import routing
from awgbot.infra.routing import backend, sets
from tests.unit._routing_zone import Zone
from tests.unit.test_awg_guest_guard import HELPERS, _bad_core_imports, _core_names, _guest_stub

pytestmark = pytest.mark.unit

PKG = Path(backend.__file__).parent
# значения по имени параметра — для вызова каждой найденной функции
EXAMPLES = {"name": "rt_src", "kind": sets.OWNED, "members": ["10.8.1.5"], "current": None, "exists": False,
            "only": None, "pairs": [("rt_src", "vpn_base")], "on": True, "iface": "", "active_iface": "",
            "slots": (), "force": True, "lists": [("vpn_base", ["ozon.ru"])], "slot_id": 1, "peer4": "10.9.0.2",
            "target": ["77.88.8.8", "8.8.8.8"], "port": 53, "attempts": 1, "timeout": 1.0, "mark": 0x4,
            "pub": "DUMMY-PEER-PUB=", "count": 1}


def _sources():
    return {p.stem: p.read_text(encoding="utf-8") for p in sorted(PKG.glob("*.py"))}


def _names(node, base):
    return {n.attr for n in ast.walk(node)
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == base}


def test_only_the_host_executor_talks_to_core():
    """`coreclient` — только в `backend.py`, и `coreclient.route()` — только в
    методах `ViaCore`: функция слоя, позвавшая core в обход `backend.get()`,
    дошла бы до него и из гостя."""
    for mod, text in _sources().items():
        tree = ast.parse(text)
        mods, funcs = _core_names(tree)
        uses = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Name) and (n.id in mods or n.id in funcs)]
        # помощник соседнего модуля с клиентом core (`nft._fw()`) — тоже обращение мимо исполнителя
        uses += [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call)
                 and isinstance(n.func, (ast.Attribute, ast.Name))
                 and (n.func.attr if isinstance(n.func, ast.Attribute) else n.func.id) in HELPERS]
        bad_imports = _bad_core_imports(tree)
        assert bad_imports == [], f"infra/routing/{mod}.py берёт клиента core не той формой: {bad_imports}"
        if mod != "backend":
            assert uses == [], f"infra/routing/{mod}.py обращается к core (строки {sorted(uses)}) мимо исполнителя"
            continue
        owners = {}
        for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
            for n in ast.walk(cls):
                if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "coreclient":
                    owners.setdefault(cls.name, []).append(n.lineno)
        calls = [n.lineno for n in ast.walk(tree)
                 if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "coreclient"]
        assert set(owners) == {"ViaCore"}, f"coreclient вне ViaCore: {owners}"
        assert sorted(owners["ViaCore"]) == sorted(calls), "обращение к coreclient вне методов ViaCore"


@pytest.mark.parametrize("src", [
    "from awgbot.infra import coreclient as cc\ndef f():\n    return cc.route().seen()\n",
    "from awgbot.infra.coreclient import route\ndef f():\n    return route().seen()\n",
    "from awgbot.infra.gwguard import nft\ndef f():\n    return nft._fw().gw_table()\n",
], ids=["alias", "from-import", "neighbour-helper"])
def test_the_host_executor_rule_sees_every_form(monkeypatch, src):
    """Сторож умеет падать на каждой форме обращения к core мимо исполнителя."""
    import sys
    me = sys.modules[__name__]
    monkeypatch.setattr(me, "_sources", lambda: {"marking": src})
    with pytest.raises(AssertionError):
        test_only_the_host_executor_talks_to_core()


def survey(sources):
    """Функции пакета, доходящие до таблицы транзита: сами берут исполнителя
    (`backend.…`) или зовут функцию пакета, которая его берёт."""
    fns = {node.name: node for mod, text in sources.items() if mod != "backend"
           for node in ast.parse(text).body if isinstance(node, ast.FunctionDef)}
    reach = {name for name, node in fns.items() if _names(node, "backend")}
    while True:
        more = set()
        for name, node in fns.items():
            if name in reach:
                continue
            # вызов или передача функцией (`step(ensure_mss_clamp, …)`) — всё равно дойдёт
            called = {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and n.id in fns}
            for part in ("marking", "policy", "sets", "base", "selfcheck", "slotpolicy", "rfpeer"):
                called |= {a for a in _names(node, part) if a in fns}
            if called & reach:
                more.add(name)
        if not more:
            return sorted(reach)
        reach |= more


def test_survey_finds_the_table_functions_by_itself():
    reach = survey(_sources())
    for name in ("ensure_set", "replace_members", "destroy_set", "list_sets", "snapshot_sets", "rebuild_chain",
                 "set_count", "mss_clamp_present", "ensure_mss_clamp", "set_marking_enabled", "ensure_policy",
                 "_hook_present", "hook_present", "_check_host_tools"):
        assert name in reach, f"{name} не найдена среди доходящих до таблицы транзита: {reach}"


def test_in_guest_mode_no_function_of_the_layer_takes_the_core_client(monkeypatch):
    zone = Zone(monkeypatch)
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awglink")
    # одна точка для любого клиента core: отказ `denied` настоящего `_stub` слой
    # перевёл бы в RoutingError, и тест, ловящий её, его бы не увидел
    asked = _guest_stub(monkeypatch)
    # зонд гостя идёт в его процессе: сокет подменён, наружу не уходит ничего
    from awgbot.core.route import probe as core_probe
    probed = []
    monkeypatch.setattr(core_probe, "tcp_probe", lambda h, p, t, m: probed.append((h, p, m)) and None)
    routing.ensure_set("vpn_base", sets.LEARNED)
    # конфиг резолвера гостя — файл зоны и рестарт его резолвера: здесь только журнал записи
    from awgbot.infra.routing import feeds
    written = []
    monkeypatch.setattr(feeds, "write_dnsmasq_conf", lambda text, path=None: written.append(text) or True)
    public = [n for n in survey(_sources()) if not n.startswith("_") and hasattr(routing, n)]
    assert len(public) >= 10, public
    called = []
    for name in public:
        fn = getattr(routing, name)
        params = inspect.signature(fn).parameters
        missing = [p for p in params if p not in EXAMPLES and params[p].default is inspect.Parameter.empty]
        assert not missing, f"{name}: нет примера значения для {missing} — дополни EXAMPLES"
        try:
            fn(**{p: EXAMPLES[p] for p in params if p in EXAMPLES})
        except routing.RoutingError:
            pass                                   # исход прежних команд зоны здесь не предмет
        called.append(name)
    assert asked == [], f"гость дошёл до core: {asked}"
    assert zone.loads(), "гость ничего не поставил в зоне — проверка ни о чём"
    assert {"ensure_set", "replace_members", "rebuild_chain", "set_marking_enabled", "destroy_set",
            "put_domain_lists"} <= set(called)
    assert len(written) == 1 and "nftset=/ozon.ru/" in written[0], f"списки гостя не дошли до файла зоны: {written}"
    assert "probe_gateway" in called and ("77.88.8.8", 53, 4) in probed, f"зонд гостя не прошёл в его процессе: {probed}"
