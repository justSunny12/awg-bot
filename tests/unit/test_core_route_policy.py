"""core: политика маршрутизации транзита (`core/route/policy.py`) — правила
выбора таблиц (`ip rule`) и маршруты по умолчанию таблиц фичи и слотов.

Хост — подставной (`FakeHost`), ядро — `RouteKernel` из tests/corekit.py:
правила и маршруты в той форме, в какой их печатает `ip -j` (метка и маска —
отдельными полями), линки — `kernel.links`. Часы бюджета — подставные.

Цена ошибки:
- своё правило не узнано — каждая правка и такт добавляют копию, правила
  копятся тысячами; узнано чужое — такт снимает правило зоны резерва
  (`iif awggr-h`) или правило с чужой маской, и трафик гостя или соседней
  обвязки уходит мимо своей таблицы;
- правило «0x1 без маски» сочтено нашим — чужой бит в метке (tc, сторонний
  файервол) уводит трафик пользователей мимо таблицы фичи, а бот считает,
  что всё стоит;
- маршрут слота через veth без `via` — ARP на каждый адрес назначения, зонд
  запасного слота мёртв; с `via` у p2p-линка — маршрут не встаёт вовсе;
- линк лежит, и правка из-за этого отвергнута целиком — правило и таблицы
  остальных слотов не встают, а с ними адреса в туннеле их сетей; образ не
  принят — такт не доставит маршрут, когда линк поднимется;
- после перезагрузки (ядро пустое) старт core не ставит образ — РФ-доступ
  у всех пользователей не работает до первой правки из бота;
- таблица убранного слота не очищена — маршрут в линк убранного шлюза
  живёт, пока не перезагрузят хост;
- бюджет не соблюдён — ответ core не успевает уйти, бот считает команду
  потерянной и шлёт её снова поверх идущей.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.core.desired import Desired
from awgbot.core.os.host import Done
from awgbot.core.route import api as route_api
from awgbot.core.route import policy as P
from awgbot.core.route.model import SLOT_MAX, TABLE_MAX, PolicyResult, PolicyState, SlotState
from awgbot.core.route.policy import IP_S, OUT_MAX, PAIR_LINK, RESOURCE, RFPEER_PREF, Image, PolicyOps
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.transport.inproc import InProc
from tests.corekit import FakeHost, RouteKernel, core_over

pytestmark = pytest.mark.unit

T = 100                                   # таблица фичи
MARK = 0x1
PEER, PEER2 = "10.99.98.1", "10.99.98.9"
VETH_VIA = "169.254.77.5"


def _rule(mark: int, table: int, *, priority: int = 32000, legacy: bool = False) -> dict:
    """Правило по метке так, как его печатает `ip -j rule` (метка и маска
    отдельно; `legacy` — прежняя форма «0xM/0xM» одной строкой)."""
    if legacy:
        return {"priority": priority, "src": "all", "fwmark": f"0x{mark:x}/0x{mark:x}", "table": str(table)}
    return {"priority": priority, "src": "all", "fwmark": f"0x{mark:x}", "fwmask": f"0x{mark:x}", "table": str(table)}


ZONE_RULE = {"priority": 150, "src": "all", "iif": "awggr-h", "table": str(T)}      # правило зоны резерва


class _Clock:
    """Часы бюджета: `now` — что отвечают; `jump(after, to)` — после `after`
    обращений время скачком уходит в `to` (бюджет вышел посреди работы)."""

    def __init__(self) -> None:
        self.now = 0.0
        self.calls = 0
        self._jump: tuple[int, float] | None = None

    def jump(self, after: int, to: float) -> None:
        self._jump = (self.calls + after, to)

    def settle(self) -> None:
        """Время больше не скачет (стоит там, куда ушло)."""
        self._jump = None

    def __call__(self) -> float:
        self.calls += 1
        if self._jump is not None and self.calls > self._jump[0]:
            self.now = self._jump[1]
        return self.now


class _Box:
    """Политика над подставным хостом и ядром; образ — в `root`. `again()` —
    новый процесс core над тем же каталогом образов и тем же ядром."""

    def __init__(self, root, host=None, kernel=None, clock=None):
        self.root = root
        self.host = host or FakeHost()
        self.kernel = kernel or RouteKernel(self.host)
        self.desired = Desired(root)
        self.desired.open()
        self.clock = clock or _Clock()
        self.ops = PolicyOps(self.host, self.desired, clock=self.clock)

    def again(self, clock=None):
        return _Box(self.root, self.host, self.kernel, clock)

    def ip(self, *words):
        """Запуски `ip` с этими словами после `ip` (и после `-j`), по порядку."""
        out = []
        for argv in self.host.commands():
            if argv[0] != "ip":
                continue
            rest = argv[2:] if argv[1:2] == ("-j",) else argv[1:]
            if rest[:len(words)] == words:
                out.append(argv)
        return out

    def body(self):
        held = self.desired.get(RESOURCE)
        return None if held is None else held.body

    def full(self):
        """Образ целиком: правило фичи, активный линк, два слота (второй — через
        veth), правило линка пары."""
        self.ops.rule_put(T, MARK)
        self.ops.active_put(T, "awglink")
        self.ops.slot_put(T, 1, "awggw1", None)
        self.kernel.links.add("awggr-n")
        self.ops.slot_put(T, 2, "awggr-n", VETH_VIA)
        self.ops.rfpeer_put(T, PEER)
        return self


@pytest.fixture
def box(tmp_path):
    return _Box(tmp_path / "desired")


def _route(kernel, table):
    return next((r for r in kernel.ip_routes.get(table, []) if r["dst"] == "default"), None)


# ── правки образа: что уходит в ядро ─────────────────────────────────────────

def test_rule_put_puts_one_masked_rule_into_the_feature_table(box):
    res = box.ops.rule_put(T, MARK)
    assert res == PolicyResult(True, ()), res
    assert box.kernel.rule_lines() == [("0x1/0x1", str(T))], box.kernel.ip_rules
    assert box.ip("rule", "add") == [("ip", "rule", "add", "fwmark", "0x1/0x1", "lookup", str(T))], \
        "правило без маски требовало бы точного равенства метки — чужой бит увёл бы трафик мимо таблицы"


def test_the_same_edit_again_does_not_reach_the_kernel(box):
    """Сверка бота зовёт правки каждый такт: правка, не меняющая образ, не
    запускает ни одной команды и ответ — «не изменилось»."""
    box.full()
    n = len(box.host.commands())
    assert box.ops.rule_put(T, MARK) == PolicyResult(False, ())
    assert box.ops.active_put(T, "awglink") == PolicyResult(False, ())
    assert box.ops.slot_put(T, 2, "awggr-n", VETH_VIA) == PolicyResult(False, ())
    assert box.ops.rfpeer_put(T, PEER) == PolicyResult(False, ())
    assert box.host.commands()[n:] == [], f"повтор той же правки тронул ядро: {box.host.commands()[n:]}"


def test_active_put_moves_the_feature_route_with_one_replace_and_keeps_the_rule(box):
    """Переключение шлюза — один `ip route replace`: маркировка и правило не
    снимаются ни на такт, правило не ставится второй раз."""
    box.ops.rule_put(T, MARK)
    box.ops.active_put(T, "awggw1")
    n = len(box.host.commands())
    res = box.ops.active_put(T, "awggw2")
    assert res == PolicyResult(True, ()), res
    assert box.kernel.route_dev(T) == "awggw2"
    assert "gateway" not in _route(box.kernel, T), "маршрут фичи в p2p-линк — без via"
    changes = [c for c in box.host.commands()[n:] if c[1] != "-j"]
    assert changes == [("ip", "route", "replace", "default", "dev", "awggw2", "table", str(T))], changes
    assert box.kernel.rule_lines() == [("0x1/0x1", str(T))]


def test_slot_put_without_via_puts_the_slot_bit_rule_and_a_p2p_route(box):
    box.ops.rule_put(T, MARK)
    res = box.ops.slot_put(T, 1, "awggw1", None)
    assert res == PolicyResult(True, ()), res
    assert ("0x2/0x2", str(T + 1)) in box.kernel.rule_lines(), "бит слота 1 → таблица фичи + 1"
    route = _route(box.kernel, T + 1)
    assert route["dev"] == "awggw1" and "gateway" not in route, route
    assert box.ip("route", "replace")[-1] == ("ip", "route", "replace", "default", "dev", "awggw1",
                                              "table", str(T + 1))


def test_slot_put_through_a_veth_goes_via_the_host_address(box):
    """Запасной слот в зоне — veth, не p2p: маршрут без via требовал бы ARP на
    каждый адрес назначения, и зонд запасного слота был бы мёртв."""
    box.kernel.links.add("awggr-n")
    box.ops.slot_put(T, 9, "awggr-n", VETH_VIA)
    route = _route(box.kernel, T + 9)
    assert (route["dev"], route.get("gateway")) == ("awggr-n", VETH_VIA), route
    assert box.ip("route", "replace")[-1] == ("ip", "route", "replace", "default", "via", VETH_VIA,
                                              "dev", "awggr-n", "table", str(T + 9))
    assert ("0x200/0x200", str(T + 9)) in box.kernel.rule_lines()


def test_slot_put_with_another_link_replaces_the_route_and_does_not_duplicate_the_rule(box):
    box.ops.slot_put(T, 1, "awggw1", None)
    box.ops.slot_put(T, 1, "awggw2", None)
    assert box.kernel.route_dev(T + 1) == "awggw2"
    assert box.kernel.rule_lines().count(("0x2/0x2", str(T + 1))) == 1, box.kernel.rule_lines()
    assert box.body()["slots"] == [[1, "awggw2", None]], box.body()


def test_a_missing_link_is_a_failed_line_and_the_image_is_accepted_and_the_tick_delivers(box):
    """Линка нет — маршрут в него ядро не примет. Это не отказ команды: строка
    в `failed`, правило слота стоит, образ принят; поднялся линк — такт ставит
    маршрут сам, без правки из бота."""
    box.ops.rule_put(T, MARK)
    res = box.ops.slot_put(T, 3, "awggw9", None)
    assert res.changed is True
    assert len(res.failed) == 1 and "awggw9" in res.failed[0], res.failed
    assert box.body()["slots"] == [[3, "awggw9", None]], "образ не принят — такт не доставит маршрут"
    assert ("0x8/0x8", str(T + 3)) in box.kernel.rule_lines(), "правило слота не встало из-за лежащего линка"
    assert box.kernel.route_dev(T + 3) is None
    box.ops.check()
    assert box.kernel.route_dev(T + 3) is None, "маршрут в отсутствующий линк"
    box.kernel.links.add("awggw9")
    box.ops.check()
    assert box.kernel.route_dev(T + 3) == "awggw9", "такт не поставил маршрут, когда линк появился"


def test_a_down_active_link_does_not_keep_the_other_slots_without_tables(box):
    """Линк активного шлюза лежит: маршрут фичи не встаёт, но правило фичи и
    слот на живом линке — встают (на них держатся адреса в туннеле его сетей)."""
    box.kernel.links.discard("awglink")
    box.ops.rule_put(T, MARK)
    res = box.ops.active_put(T, "awglink")
    assert res.changed and res.failed, res
    res = box.ops.slot_put(T, 2, "awggw2", None)
    assert any("awglink" in line for line in res.failed), "строка про лежащий линк потерялась"
    assert box.kernel.route_dev(T + 2) == "awggw2"
    assert ("0x4/0x4", str(T + 2)) in box.kernel.rule_lines()
    assert ("0x1/0x1", str(T)) in box.kernel.rule_lines()


def test_two_edits_in_a_row_keep_everything_the_image_had(box):
    """Образ копится: каждая правка меняет свою часть, остальное — как было.
    Смена метки ставит правило новой метки, слоты и правило линка пары целы."""
    box.full()
    assert box.body() == {"table": T, "mark": MARK, "active": "awglink",
                          "slots": [[1, "awggw1", None], [2, "awggr-n", VETH_VIA]], "rfpeer": PEER}, box.body()
    box.ops.rule_put(T, 0x40000000)
    body = box.body()
    assert body["slots"] == [[1, "awggw1", None], [2, "awggr-n", VETH_VIA]] and body["rfpeer"] == PEER, body
    lines = box.kernel.rule_lines()
    assert ("0x40000000/0x40000000", str(T)) in lines
    assert ("0x2/0x2", str(T + 1)) in lines and ("0x4/0x4", str(T + 2)) in lines and (PAIR_LINK, str(T)) in lines


def test_slots_are_kept_sorted_so_the_order_of_edits_is_not_a_change(tmp_path):
    a, b = _Box(tmp_path / "a"), _Box(tmp_path / "b")
    a.ops.slot_put(T, 2, "awggw2", None)
    a.ops.slot_put(T, 1, "awggw1", None)
    b.ops.slot_put(T, 1, "awggw1", None)
    b.ops.slot_put(T, 2, "awggw2", None)
    assert a.body() == b.body(), (a.body(), b.body())


# ── снятие слота ─────────────────────────────────────────────────────────────

def test_slot_drop_removes_the_rule_and_flushes_the_table_and_leaves_the_rest(box):
    box.full()
    res = box.ops.slot_drop(T, 1)
    assert res == PolicyResult(True, ()), res
    lines = box.kernel.rule_lines()
    assert ("0x2/0x2", str(T + 1)) not in lines, "правило убранного слота осталось"
    assert T + 1 not in box.kernel.ip_routes, "таблица убранного слота не очищена — маршрут в его линк живёт"
    assert box.kernel.route_dev(T + 2) == "awggr-n" and ("0x4/0x4", str(T + 2)) in lines
    assert box.kernel.route_dev(T) == "awglink"
    assert box.body()["slots"] == [[2, "awggr-n", VETH_VIA]]


def test_slot_drop_without_an_image_clears_what_a_former_life_left_and_starts_no_image(box):
    """Образа нет (core новый), а в ядре правило и таблица слота от прежней
    жизни: снятие слота их убирает и образ не заводит — иначе первая правка
    фичи пришла бы в образ «без правила фичи», заведённый снятием."""
    box.kernel.ip_rules.append(_rule(1 << 3, T + 3, priority=31990))
    box.kernel.ip_rules.append(ZONE_RULE)
    box.kernel.ip_routes[T + 3] = [{"dst": "default", "dev": "awggw1", "flags": []}]
    res = box.ops.slot_drop(T, 3)
    assert res == PolicyResult(False, ()), res
    assert box.kernel.ip_rules == [ZONE_RULE], box.kernel.ip_rules
    assert T + 3 not in box.kernel.ip_routes
    assert box.body() is None, "снятие слота завело образ"


def test_slot_drop_without_an_image_and_with_nothing_in_the_kernel_is_quiet(box):
    assert box.ops.slot_drop(T, 5) == PolicyResult(False, ())
    assert box.body() is None and box.kernel.ip_rules == []


def test_slot_drop_of_a_slot_the_image_does_not_hold_still_clears_the_kernel(box):
    """Договор (`route.slot_drop`): «в образе его не было — ядро всё равно
    проверяется». Образ есть, а слота 3 в нём нет (его ставил прежний
    выпуск мимо core): снятие обязано очистить его таблицу — такт таблиц не
    очищает, и маршрут в линк убранного шлюза жил бы до перезагрузки."""
    box.ops.rule_put(T, MARK)
    box.kernel.ip_rules.append(_rule(1 << 3, T + 3, priority=31990))
    box.kernel.ip_routes[T + 3] = [{"dst": "default", "dev": "awggw1", "flags": []}]
    box.ops.slot_drop(T, 3)
    assert ("0x8/0x8", str(T + 3)) not in box.kernel.rule_lines(), box.kernel.ip_rules
    assert T + 3 not in box.kernel.ip_routes, "таблица слота, которого нет в образе, не очищена"


# ── правило линка пары ───────────────────────────────────────────────────────

def test_slot_put_without_via_keeps_the_via_given_before_for_the_same_link(box):
    """Политику слота утверждают два пути: сверка транзита — без шлюза маршрута,
    адреса в туннеле — с ним (запасной слот в зоне за veth). Без этого образ
    качался бы между ними каждую сверку, а маршрут — между «via» и «без via»."""
    box.kernel.links.add("awggr-n")
    box.ops.rule_put(T, MARK)
    assert box.ops.slot_put(T, 2, "awggr-n", VETH_VIA).changed is True
    res = box.ops.slot_put(T, 2, "awggr-n", None)
    assert res == PolicyResult(False, ()), res
    assert box.kernel.ip_routes[T + 2][0].get("gateway") == VETH_VIA
    # другой линк — via тот, что назван (здесь — никакого)
    assert box.ops.slot_put(T, 2, "awggw2", None).changed is True
    assert box.body()["slots"] == [[2, "awggw2", None]], box.body()


def test_rfpeer_put_puts_the_pair_rule_with_its_address_and_priority(box):
    res = box.ops.rfpeer_put(T, PEER)
    assert res == PolicyResult(True, ()), res
    assert box.kernel.ip_rules == [{"src": PEER, "iif": PAIR_LINK, "table": str(T), "priority": RFPEER_PREF}], \
        box.kernel.ip_rules
    assert box.body()["mark"] is None, "правило линка пары завело и правило фичи"


def test_rfpeer_put_with_another_address_takes_the_old_rule_down(box):
    """Сменился адрес второй стороны — правило прежнего адреса снято: иначе
    пакеты с прежнего адреса шли бы в таблицу РФ-доступа без согласия."""
    box.kernel.ip_rules.append(ZONE_RULE)
    box.ops.rfpeer_put(T, PEER)
    box.ops.rfpeer_put(T, PEER2)
    pair = [r for r in box.kernel.ip_rules if r.get("iif") == PAIR_LINK]
    assert [r["src"] for r in pair] == [PEER2], box.kernel.ip_rules
    assert ZONE_RULE in box.kernel.ip_rules, "снято правило зоны резерва (iif awggr-h, приоритет 150)"


def test_rfpeer_put_none_takes_down_every_copy_and_spares_the_zone_rule(box):
    box.ops.rfpeer_put(T, PEER)
    box.kernel.ip_rules.append(dict(box.kernel.ip_rules[0]))      # копия от прежнего выпуска
    box.kernel.ip_rules.append(ZONE_RULE)
    res = box.ops.rfpeer_put(T, None)
    assert res == PolicyResult(True, ()), res
    assert box.kernel.ip_rules == [ZONE_RULE], "снята одна копия — транзит открыт после отзыва согласия"


# ── таблица одна ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("edit", [
    lambda ops: ops.rule_put(T + 1, MARK),
    lambda ops: ops.active_put(T + 1, "awglink"),
    lambda ops: ops.slot_put(T + 1, 1, "awggw1", None),
    lambda ops: ops.slot_drop(T + 1, 1),
    lambda ops: ops.rfpeer_put(T + 1, None),
], ids=["rule", "active", "slot", "slot_drop", "rfpeer"])
def test_another_table_is_invalid_mismatch_and_nothing_changes(box, edit):
    box.full()
    before, n = box.body(), len(box.host.commands())
    with pytest.raises(ApiError) as ei:
        edit(box.ops)
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "table", "why": "mismatch"}), ei.value
    assert box.body() == before and box.host.commands()[n:] == [], "отказ тронул образ или ядро"


# ── своё и чужое ─────────────────────────────────────────────────────────────

MINE_CASES = [
    pytest.param(_rule(MARK, T), True, id="feature-mark-split-fields"),
    pytest.param(_rule(MARK, T, legacy=True), True, id="feature-mark-legacy-string"),
    pytest.param(_rule(1 << 4, T + 4), True, id="slot-4-bit-to-its-table"),
    pytest.param(_rule(1 << 7, T + 7), True, id="slot-out-of-image-is-still-ours-by-form"),
    pytest.param({"priority": 151, "src": PEER2, "iif": PAIR_LINK, "table": str(T)}, True, id="pair-any-address"),
    pytest.param({"priority": 32000, "src": "all", "fwmark": "0x1", "table": str(T)}, False, id="no-mask"),
    pytest.param({"priority": 32000, "src": "all", "fwmark": "0x1", "fwmask": "0xff", "table": str(T)}, False,
                 id="foreign-mask"),
    pytest.param(_rule(MARK, 1001), False, id="lookup-1001-is-not-100"),
    pytest.param(_rule(MARK, T * 10), False, id="lookup-1000-is-not-100"),
    pytest.param(_rule(1 << 4, T), False, id="slot-mark-0x10-is-not-the-feature"),
    pytest.param(_rule(1 << 1, T + 2), False, id="slot-1-bit-into-slot-2-table"),
    pytest.param(_rule(1 << 31, T + 31), False, id="bit-beyond-the-last-slot"),
    pytest.param(ZONE_RULE, False, id="zone-rule-into-the-feature-table"),
    pytest.param({"priority": 151, "src": PEER, "iif": PAIR_LINK, "table": str(T + 1)}, False,
                 id="pair-into-another-table"),
    pytest.param({"priority": 0, "src": "all", "table": "local"}, False, id="local"),
    pytest.param({"priority": 32000, "src": "all", "fwmark": "zz", "fwmask": "zz", "table": str(T)}, False,
                 id="unparsable-mark"),
]


@pytest.mark.parametrize("rule, mine", MINE_CASES)
def test_mine_knows_own_rules_by_form_and_nothing_else(rule, mine):
    image = Image(T, MARK, "awglink", ((1, "awggw1", None),), PEER)
    assert image.mine(rule) is mine, rule


@pytest.mark.parametrize("have, ok", [
    (_rule(MARK, T), True), (_rule(MARK, T, legacy=True), True),
    ({"priority": 1, "src": "all", "fwmark": "0x1", "table": str(T)}, False),
    (_rule(MARK, 1001), False), (_rule(1 << 4, T), False),
], ids=["split", "legacy", "no-mask", "lookup-1001", "slot-mark-0x10"])
def test_the_feature_rule_counts_as_standing_only_with_our_mask_and_table(have, ok):
    """Сторож дефекта 3.x: подстроки «0x1» и «lookup 100» по всему выводу
    находили метку слота (0x10…) и чужую таблицу (1001) — удалённое главное
    правило считалось стоящим, и его никто не возвращал."""
    assert P._matches(P._mark_rule(MARK, T), have) is ok, have


def test_the_tick_takes_down_only_own_stale_rules_and_leaves_foreign_ones(box):
    """Такт: своё лишнее (слот, которого нет в образе; правило линка пары с
    прежним адресом) снято, чужое — даже ведущее в те же таблицы — на месте."""
    box.ops.rule_put(T, MARK)
    box.ops.slot_put(T, 1, "awggw1", None)
    foreign = [ZONE_RULE, _rule(1 << 1, T + 2, priority=200),
               {"priority": 201, "src": "all", "fwmark": "0x1", "table": str(T)},
               {"priority": 202, "src": "all", "fwmark": "0x1", "fwmask": "0xff", "table": str(T)},
               _rule(MARK, 1001, priority=203)]
    stale = [_rule(1 << 3, T + 3, priority=300),
             {"priority": 151, "src": PEER2, "iif": PAIR_LINK, "table": str(T)}]
    box.kernel.ip_rules.extend(foreign + stale)
    box.ops.check()
    for r in foreign:
        assert r in box.kernel.ip_rules, f"такт снял чужое правило {r}"
    for r in stale:
        assert r not in box.kernel.ip_rules, f"своё лишнее осталось {r}"
    assert box.kernel.rule_lines().count(("0x1/0x1", str(T))) == 1
    assert box.kernel.rule_lines().count(("0x2/0x2", str(T + 1))) == 1


def test_a_lookalike_rule_does_not_stop_ours_from_being_put(box):
    """«0x1 без маски» в таблицу фичи уже стоит (чужое) — наше всё равно
    ставится: иначе метка с чужим битом шла бы мимо таблицы."""
    box.kernel.ip_rules.append({"priority": 201, "src": "all", "fwmark": "0x1", "table": str(T)})
    box.ops.rule_put(T, MARK)
    assert ("0x1/0x1", str(T)) in box.kernel.rule_lines(), box.kernel.ip_rules


# ── такт и старт ─────────────────────────────────────────────────────────────

def test_the_tick_puts_back_what_was_taken_off_and_does_not_flush_other_tables(box):
    box.full()
    box.kernel.ip_rules.clear()
    box.kernel.ip_routes.pop(T)
    box.kernel.ip_routes.pop(T + 2)
    box.kernel.ip_routes[T + 5] = [{"dst": "default", "dev": "awggw2", "flags": []}]   # чужая таблица
    box.ops.check()
    assert sorted(box.kernel.rule_lines()) == sorted([("0x1/0x1", str(T)), ("0x2/0x2", str(T + 1)),
                                                      ("0x4/0x4", str(T + 2)), (PAIR_LINK, str(T))])
    assert box.kernel.route_dev(T) == "awglink" and _route(box.kernel, T + 2).get("gateway") == VETH_VIA
    assert box.kernel.route_dev(T + 5) == "awggw2", "такт очистил таблицу, о которой не судит"


def test_the_tick_on_a_whole_kernel_changes_nothing(box):
    box.full()
    n = len(box.ip("rule", "add")) + len(box.ip("rule", "del")) + len(box.ip("route", "replace"))
    box.ops.check()
    box.ops.check()
    assert len(box.ip("rule", "add")) + len(box.ip("rule", "del")) + len(box.ip("route", "replace")) == n, \
        "такт на целом ядре что-то переставил"


def test_without_an_image_the_tick_and_the_start_run_nothing(box):
    box.kernel.ip_rules.append(_rule(1 << 3, T + 3))
    box.ops.check()
    box.ops.restore()
    assert box.host.commands() == [] and box.kernel.ip_rules == [_rule(1 << 3, T + 3)]


def test_the_start_after_a_reboot_puts_the_whole_image_back(box):
    """Правила и маршруты таблиц перезагрузку не переживают: новый процесс core
    над тем же каталогом образов и пустым ядром ставит всё."""
    box.full()
    box.kernel.ip_rules.clear()
    box.kernel.ip_routes.clear()
    again = box.again()
    again.ops.restore()
    assert sorted(box.kernel.rule_lines()) == sorted([("0x1/0x1", str(T)), ("0x2/0x2", str(T + 1)),
                                                      ("0x4/0x4", str(T + 2)), (PAIR_LINK, str(T))])
    assert [box.kernel.route_dev(t) for t in (T, T + 1, T + 2)] == ["awglink", "awggw1", "awggr-n"]
    assert _route(box.kernel, T + 2)["gateway"] == VETH_VIA
    pair = next(r for r in box.kernel.ip_rules if r.get("iif") == PAIR_LINK)
    assert (pair["src"], pair["priority"]) == (PEER, RFPEER_PREF), pair


def test_after_a_restart_the_same_edit_is_no_change_and_a_new_one_keeps_the_rest(box):
    box.full()
    again = box.again()
    n = len(box.host.commands())
    assert again.ops.rule_put(T, MARK) == PolicyResult(False, ())
    assert box.host.commands()[n:] == []
    again.ops.slot_drop(T, 1)
    assert box.body()["rfpeer"] == PEER and box.body()["slots"] == [[2, "awggr-n", VETH_VIA]], box.body()


def test_the_first_image_adopts_what_already_stands_in_the_kernel(box):
    """Первый образ (переход на core, образа на диске нет) — из того, что уже
    стоит в ядре нашей формы: правило фичи, маршрут таблицы, слоты с правилом
    и маршрутом (линк и шлюз маршрута — из ядра), правило линка пары. Первая
    правка стоящее не снимает и не ставит заново: иначе было бы окно без пути
    зонда и адресов в туннеле. Чужое правило в образ не попадает."""
    box.kernel.links.add("awggr-n")
    box.kernel.ip_rules += [_rule(MARK, T), _rule(1 << 1, T + 1, priority=31999), _rule(1 << 2, T + 2, priority=31998),
                            {"priority": RFPEER_PREF, "src": PEER, "iif": PAIR_LINK, "table": str(T)}, ZONE_RULE]
    box.kernel.ip_routes = {T: [{"dst": "default", "dev": "awglink", "flags": []}],
                            T + 1: [{"dst": "default", "dev": "awggw1", "flags": []}],
                            T + 2: [{"dst": "default", "dev": "awggr-n", "gateway": VETH_VIA, "flags": []}]}
    res = box.ops.active_put(T, "awglink")                       # та же политика, что стоит
    assert res == PolicyResult(True, ()), res                    # образ заведён (записан) — это и есть изменение
    assert box.ops.slot_put(T, 1, "awggw1", None) == PolicyResult(False, ())
    assert box.ip("rule", "del") == [] and box.ip("rule", "add") == [] and box.ip("route", "replace") == [], \
        "первая правка тронула стоящее"
    assert box.body() == {"table": T, "mark": MARK, "active": "awglink",
                          "slots": [[1, "awggw1", None], [2, "awggr-n", VETH_VIA]], "rfpeer": PEER}, box.body()
    res = box.ops.rfpeer_put(T, PEER2)                           # правка поверх принятого
    assert res.changed is True
    assert box.body() == {"table": T, "mark": MARK, "active": "awglink",
                          "slots": [[1, "awggw1", None], [2, "awggr-n", VETH_VIA]], "rfpeer": PEER2}, box.body()
    assert ZONE_RULE in box.kernel.ip_rules and [r for r in box.ip("rule", "del") if "awggr-h" in r] == []


@pytest.mark.parametrize("body", [
    "мусор", {"table": "100"}, {"table": 0}, {"table": T, "mark": 0}, {"table": T, "active": "a b"},
    {"table": T, "rfpeer": "fe80::1"}, {"table": T, "slots": [[31, "awggw1", None]]},
    {"table": T, "slots": [[1, "awggw1", "10.0.0.300"]]}, {"table": T, "slots": [[1, "awggw1"]]},
], ids=["string", "table-str", "table-0", "mark-0", "link", "rfpeer-v6", "slot-31", "via-bad", "slot-short"])
def test_a_broken_image_on_disk_counts_as_none_and_the_next_edit_starts_over(box, caplog, body):
    """Образ на диске не по форме — значение из него в команду `ip` не идёт:
    образа нет, старт и такт ничего не ставят, громко в журнал; следующая
    правка заводит образ заново (поколение — дальше записанного)."""
    box.desired.put(RESOURCE, body, 5, lambda held: None)
    again = box.again()
    with caplog.at_level(logging.ERROR, logger="awgbot.core"):
        again.ops.restore()
        again.ops.check()
    assert box.host.commands() == [], box.host.commands()
    assert any("не читается" in r.getMessage() for r in caplog.records), caplog.text
    assert again.ops.policy_state() == PolicyState(False, None, (), None)
    assert again.ops.rule_put(T, MARK) == PolicyResult(True, ())
    held = box.desired.get(RESOURCE)
    assert held.gen == 6 and held.body["mark"] == MARK, held


# ── бюджет времени ───────────────────────────────────────────────────────────

def test_every_ip_command_gets_at_most_its_own_cap(box):
    box.full()
    runs = [e for e in box.host.events if e.kind == "run"]
    assert runs and all(0 < e.timeout <= IP_S for e in runs), [e.timeout for e in runs]


def test_a_spent_budget_leaves_the_rest_as_failed_lines_and_the_image_accepted(box):
    """Бюджет вышел после чтения правил: остальные команды не запускаются,
    каждая — строкой «время постановки вышло»; образ принят, такт доставит."""
    # первая правка сначала принимает образ из ядра (`_adopt`: свой бюджет, чтение правил и маршрута
    # таблицы фичи — три обращения к часам), потом ставит: создание бюджета постановки и чтение
    # правил — в срок, дальше — нет
    box.clock.jump(5, 1e6)
    res = box.ops.rule_put(T, MARK)
    assert res.changed is True
    assert res.failed and all("время постановки вышло" in line for line in res.failed), res.failed
    assert box.ip("rule", "add") == [], "команда запущена после конца бюджета"
    assert box.body()["mark"] == MARK
    box.clock.settle()
    box.ops.check()
    assert ("0x1/0x1", str(T)) in box.kernel.rule_lines(), "такт не доставил то, что не успело встать"


def test_a_spent_budget_on_reading_is_a_timeout_refusal(box):
    box.ops.rule_put(T, MARK)
    box.clock.jump(1, 1e6)                 # бюджет создан — и сразу вышел
    with pytest.raises(ApiError) as ei:
        box.ops.policy_state()
    assert ei.value.name == "timeout", ei.value


def test_the_failed_lines_are_short_and_few_whatever_the_kernel_says(box):
    """Ответ правки уходит по проводу: строк не больше предела договора и
    каждая не длиннее своего предела, сколько бы ни отказало и что бы ядро
    ни напечатало."""
    box.host.on(("ip", "route", "replace"), Done(2, "", "RTNETLINK answers: " + "x" * 5000))
    for s in range(1, SLOT_MAX + 1):
        res = box.ops.slot_put(T, s, "awggw1", None)
    assert len(res.failed) <= SLOT_MAX + 3 and all(len(line) <= P.FAILED_LINE for line in res.failed), \
        (len(res.failed), max(len(x) for x in res.failed))


# ── что отвечает ядро ────────────────────────────────────────────────────────

@pytest.mark.parametrize("answer", [
    Done(0, "не json", ""), Done(0, "[" + " " * OUT_MAX + "]", ""),
    Done(1, "", "RTNETLINK answers: Operation not permitted"),
], ids=["not-json", "too-long", "refused"])
def test_an_unreadable_rule_list_is_failed_and_the_image_is_accepted(box, answer):
    """`ip -j rule show` не разобрать (не JSON, вывод больше предела) или отказ —
    правка не роняет core: строка в `failed`, образ принят, правила не ставятся
    вслепую (не узнать, стоит ли уже — были бы дубли)."""
    box.host.on(("ip", "-j", "rule", "show"), answer)
    res = box.ops.rule_put(T, MARK)
    assert res.changed is True and len(res.failed) == 1 and res.failed[0].startswith("правила"), res
    assert box.ip("rule", "add") == [], "правило поставлено без чтения стоящих"
    assert box.body()["mark"] == MARK


def test_without_ip_at_all_the_edit_is_refused_and_the_image_not_taken(box):
    """`ip` нет вовсе — это не «не встало», а отказ `unavailable`: образ не
    принимается (команду повторят, когда инструмент появится), и такт со
    стартом без образа ничего не делают."""
    box.host.on(("ip", "-j", "rule", "show"), ApiError("unavailable", {"why": "program"}))
    with pytest.raises(ApiError) as ei:
        box.ops.rule_put(T, MARK)
    assert ei.value.name == "unavailable"
    assert box.body() is None


def test_an_unreadable_route_is_a_failed_line_for_its_table_only(box):
    box.ops.rule_put(T, MARK)
    box.host.on(("ip", "-j", "route", "show", "table", str(T + 1)), Done(0, "{оборвано", ""))
    res = box.ops.slot_put(T, 1, "awggw1", None)
    res2 = box.ops.slot_put(T, 2, "awggw2", None)
    assert any(f"таблица {T + 1}" in line for line in res.failed), res.failed
    assert box.kernel.route_dev(T + 2) == "awggw2", "таблица, которую не прочесть, оставила без маршрута соседнюю"
    assert ("0x2/0x2", str(T + 1)) in box.kernel.rule_lines() and res2.changed


def test_a_table_nobody_filled_reads_as_no_route(box):
    """Пустой таблицы для ядра нет: `ip -j route show table N` — код 2 «FIB
    table does not exist». Это «маршрута нет», а не отказ."""
    res = box.ops.slot_put(T, 4, "awggw1", None)
    assert res == PolicyResult(True, ()), res
    assert box.kernel.route_dev(T + 4) == "awggw1"


# ── состояние со слов ядра ───────────────────────────────────────────────────

def test_policy_state_without_an_image_is_empty_and_runs_nothing(box):
    assert box.ops.policy_state() == PolicyState(False, None, (), None)
    assert box.host.commands() == []


def test_policy_state_reads_the_kernel_not_the_image(box):
    box.full()
    assert box.ops.policy_state() == PolicyState(True, "awglink", (SlotState(1, True, "awggw1"),
                                                                    SlotState(2, True, "awggr-n")), PEER)
    box.kernel.ip_rules[:] = [r for r in box.kernel.ip_rules if r.get("table") != str(T)]
    box.kernel.ip_routes.pop(T + 2)
    assert box.ops.policy_state() == PolicyState(False, "awglink", (SlotState(1, True, "awggw1"),
                                                                     SlotState(2, True, None)), None)


def test_policy_state_does_not_take_a_lookalike_for_the_feature_rule(box):
    box.ops.rule_put(T, MARK)
    box.kernel.ip_rules[:] = [{"priority": 201, "src": "all", "fwmark": "0x1", "table": str(T)},
                              _rule(1 << 4, T + 4), _rule(MARK, 1001)]
    assert box.ops.policy_state().rule is False


# ── сквозь провод ────────────────────────────────────────────────────────────

class _Wire:
    def __init__(self, root):
        self.host = FakeHost()
        self.kernel = RouteKernel(self.host)
        self.core = core_over(self.host, str(root))
        self.link = InProc(self.core.dispatcher, client="agent", part="agent", via="core")
        self.link.hello()
        self.api = remote(route_api.Api, "route", self.link)


@pytest.fixture
def wire(tmp_path):
    return _Wire(tmp_path / "desired")


def test_rule_and_slots_over_the_wire_reach_the_kernel(wire):
    assert wire.api.rule_put(T, MARK) == PolicyResult(True, ())
    assert wire.api.slot_put(T, 1, "awggw1", None) == PolicyResult(True, ())
    wire.kernel.links.add("awggr-n")
    assert wire.api.slot_put(T, 2, "awggr-n", VETH_VIA) == PolicyResult(True, ())
    assert wire.api.rfpeer_put(T, PEER).changed is True
    assert sorted(wire.kernel.rule_lines()) == sorted([("0x1/0x1", str(T)), ("0x2/0x2", str(T + 1)),
                                                       ("0x4/0x4", str(T + 2)), (PAIR_LINK, str(T))])
    assert "gateway" not in _route(wire.kernel, T + 1) and _route(wire.kernel, T + 2)["gateway"] == VETH_VIA
    assert wire.api.rfpeer_put(T, None) == PolicyResult(True, ())
    assert (PAIR_LINK, str(T)) not in wire.kernel.rule_lines()
    st = wire.api.policy_state()
    assert (st.rule, st.rfpeer, [(s.slot, s.rule, s.route) for s in st.slots]) == \
        (True, None, [(1, True, "awggw1"), (2, True, "awggr-n")]), st


def test_a_missing_link_over_the_wire_is_an_answer_with_failed_lines(wire):
    res = wire.api.active_put(T, "awggw9")
    assert res.changed is True and res.failed and "awggw9" in res.failed[0], res


def test_the_core_tick_and_start_carry_the_policy(wire):
    wire.api.rule_put(T, MARK)
    wire.api.active_put(T, "awglink")
    wire.kernel.ip_rules.clear()
    wire.kernel.ip_routes.clear()
    wire.core.check()
    assert wire.kernel.rule_lines() == [("0x1/0x1", str(T))] and wire.kernel.route_dev(T) == "awglink"
    wire.kernel.ip_rules.clear()
    wire.kernel.ip_routes.clear()
    wire.core.restore()
    assert wire.kernel.rule_lines() == [("0x1/0x1", str(T))] and wire.kernel.route_dev(T) == "awglink"


@pytest.mark.parametrize("method, params, path", [
    ("route.slot_put", {"table": T, "slot": SLOT_MAX + 1, "link": "awggw1", "via": None}, "slot"),
    ("route.slot_put", {"table": T, "slot": 0, "link": "awggw1", "via": None}, "slot"),
    ("route.slot_drop", {"table": T, "slot": SLOT_MAX + 1}, "slot"),
    ("route.rule_put", {"table": TABLE_MAX - SLOT_MAX + 1, "mark": MARK}, "table"),
    ("route.rule_put", {"table": 0, "mark": MARK}, "table"),
    ("route.slot_put", {"table": T, "slot": 1, "link": "awg gw1", "via": None}, "link"),
    ("route.slot_put", {"table": T, "slot": 1, "link": "awggw1", "via": "169.254.77.5/30"}, "via"),
    ("route.rfpeer_put", {"table": T, "peer4": "fe80::1"}, "peer4"),
    ("route.active_put", {"table": T, "link": 'awg"x'}, "link"),
], ids=["slot-above", "slot-0", "drop-above", "table-above", "table-0", "link-space", "via-net", "peer-v6",
        "link-quote"])
def test_values_out_of_the_contract_are_invalid_before_the_kernel(wire, method, params, path):
    """Номер слота за пределом — таблица за пределом таблиц ядра (и бит метки
    за знаком), значение не по форме — аргумент команды `ip`: отказ кодека до
    модуля, ядро не тронуто."""
    with pytest.raises(RemoteError) as ei:
        wire.link.call(method, params)
    assert ei.value.name == "invalid" and path in str(ei.value.data.get("path")), ei.value
    assert wire.host.commands() == [], wire.host.commands()


def test_the_stub_refuses_a_slot_above_the_limit_without_sending(wire):
    with pytest.raises(ValueError):
        wire.api.slot_put(T, SLOT_MAX + 1, "awggw1", None)
    assert wire.host.commands() == []


def test_failed_lines_fit_the_answer_type():
    """Предел строк ответа покрывает все части образа: правило фичи, маршрут
    фичи, правило линка пары и по строке на каждый слот; лишнее отрезается,
    а не роняет ответ на кодеке."""
    out = P._Out()
    for i in range(SLOT_MAX * 3):
        out.add(f"строка {i} " + "x" * 500)
    assert len(out.lines) == SLOT_MAX + 3 and all(len(x) <= P.FAILED_LINE for x in out.lines), len(out.lines)


# ── гость: та же политика своими руками в зоне ───────────────────────────────

def test_the_guest_puts_the_policy_into_the_zone_kernel_and_never_calls_core(monkeypatch, core_inproc):
    """Гость (резерв: бот второй стороны в зоне) правила и маршруты ставит сам
    в сетевом пространстве зоны: в ядро хоста они не идут, core не зовётся —
    иначе правила гостя легли бы в политику хоста, и его такт снял бы их как
    «своё лишнее» или увёл бы трафик хоста в таблицы гостя."""
    from awgbot.infra import routing
    from tests.unit._routing_zone import Zone
    zone = Zone(monkeypatch)
    routing.ensure_policy("awglink", [(1, "awggw1")])
    table = routing.config.ROUTING_TABLE
    assert sorted(zone.kernel.rule_lines()) == sorted([("0x1/0x1", str(table)), ("0x2/0x2", str(table + 1))]), \
        zone.kernel.ip_rules
    assert zone.kernel.route_dev(table) == "awglink" and zone.kernel.route_dev(table + 1) == "awggw1"
    assert not [c for c in core_inproc.calls if c.startswith("route.")], core_inproc.calls
    assert core_inproc.route.ip_rules == [] and core_inproc.route.ip_routes == {}, "политика гостя — в ядре хоста"


def test_a_guest_restart_and_the_same_policy_again_duplicate_nothing(monkeypatch, core_inproc):
    """Образ гостя — в памяти: перезапуск его теряет, ядро зоны остаётся.
    Первая правка после перезапуска ставит недостающее и не дублирует стоящее."""
    from awgbot.infra import routing
    from tests.unit._routing_zone import Zone
    zone = Zone(monkeypatch)
    routing.ensure_policy("awglink", [(1, "awggw1")])
    before = sorted(zone.kernel.rule_lines())
    zone.restart()
    n = len(zone.runs)
    routing.ensure_policy("awglink", [(1, "awggw1")])
    assert sorted(zone.kernel.rule_lines()) == before, zone.kernel.ip_rules
    changes = [a for a, _ in zone.runs[n:] if a[0] == "ip" and a[1] != "-j"]
    assert changes == [], f"после перезапуска гость переставил стоящее: {changes}"
    zone.restart()
    del zone.kernel.ip_rules[0]
    routing.ensure_policy("awglink", [(1, "awggw1")])
    assert sorted(zone.kernel.rule_lines()) == before, "недостающее после перезапуска не встало"


def test_a_guest_without_ip_is_unavailable(monkeypatch, core_inproc):
    from awgbot.infra import routing
    from tests.unit._routing_zone import Zone
    zone = Zone(monkeypatch)
    zone.missing.add("ip")
    with pytest.raises(routing.RoutingError):
        routing.marking.ensure_rule()
