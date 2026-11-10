"""core/route: таблица транзита — сроки правки под замком и уборка прежней обвязки тактом.

Правка образа идёт одним шагом под замком таблицы и в общий срок `WORK_S`
(чтение таблицы, постановка, возврат наученного в наборы); замок команда ждёт
в счёт своего класса, такт не ждёт вовсе. Прежнюю обвязку (iptables, ipset)
при включении маркировки снимает такт — вне замка таблицы, под своим замком;
выключение снимает только прежние переходы, вне замка таблицы и в свой срок
`UNHOOK_S`.

Проверяется над подставным хостом и ядром транзита (`tests/corekit.py`), а
сроки — подставными часами, которые идут ровно на срок каждой программы
(`_SlowHost`: каждая программа зависла до своего предела — худший случай).

Цена ошибки: правка, вылезшая за класс «применение», исполняется после
`timeout` у агента — сверка транзита не знает, встал ли набор профиля, и
повторяет; уборка внутри команды на хосте с дублями правил идёт минуты, и все
правки транзита стоят за ней; уборка поверх идущей — двойные удаления и
снятые чужие правила; чужое личное в общем наборе при неполном чтении прежних
наборов — трафик всех профилей к доменам одного уходит через шлюз.
"""
from __future__ import annotations

import logging
import threading
import time

import pytest

from awgbot.common import timeouts
from awgbot.core.desired import Desired
from awgbot.core.os import gate
from awgbot.core.os.gate import Gate
from awgbot.core.route import api as route_api
from awgbot.core.route import legacy
from awgbot.core.route import ops as route_ops
from awgbot.core.route.ops import Route
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import ops_of, time_ms
from tests.corekit import MANGLE, NFT_LOAD, FakeHost, RouteKernel, legacy_hook
from tests.unit.test_core_route_ops import (COMMON, FOREIGN_PRE, FOREIGN_SETS, NET, _old, _ready,
                                            _rules, _snapshot)

pytestmark = pytest.mark.unit

WAIT = 0.2
APPLY_CLASS = timeouts.CLASS_MS["apply"] / 1000


class _SlowHost(FakeHost):
    """Подставной хост, у которого каждая программа идёт ровно до своего
    предела: часы `now` сдвигаются на срок запуска (или на `cost[префикс]`,
    если он назван). Так виден худший случай без настоящего ожидания."""

    def __init__(self, start: float, cost: dict | None = None) -> None:
        super().__init__()
        self.now = start
        self.cost = dict(cost or {})

    def clock(self) -> float:
        return self.now

    def run(self, argv, *, timeout, **kw):
        try:
            return super().run(argv, timeout=timeout, **kw)
        finally:
            step = next((c for p, c in sorted(self.cost.items(), key=lambda pc: -len(pc[0]))
                         if tuple(argv[:len(p)]) == p), timeout)
            self.now += step


def _route(host, root, clock=time.time):
    desired = Desired(root / "desired")
    desired.open()
    return Route(host, desired, root, clock=clock)


def _free(g: Gate) -> bool:
    """Свободен ли замок (с чужого потока)."""
    out: list[bool] = []

    def probe():
        with g.idle() as free:
            out.append(free)
    t = threading.Thread(target=probe)
    t.start()
    t.join(5)
    return out == [True]


class _Holder:
    """Другой поток держит замок таблицы — команда посреди правки."""

    def __init__(self, g):
        self._gate, self._got, self._go = g, threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._own, daemon=True)

    def _own(self):
        with self._gate:
            self._got.set()
            self._go.wait(30)

    def __enter__(self):
        self._thread.start()
        assert self._got.wait(5)
        return self

    def __exit__(self, *exc):
        self._go.set()
        self._thread.join(5)


def _loads(host, n=0):
    return [e for e in host.events[n:] if e.kind == "run" and e.argv == NFT_LOAD]


# ── замок таблицы: команда и такт ────────────────────────────────────────────
def test_a_command_on_a_held_table_is_busy_and_touches_nothing(tmp_path, monkeypatch):
    host = FakeHost()
    RouteKernel(host)
    route = _route(host, tmp_path)
    monkeypatch.setattr(route._lock, "_wait", WAIT)
    with _Holder(route._lock):
        t0 = time.monotonic()
        with pytest.raises(ApiError) as ei:
            route.src_put("rt_src_u2", ("10.8.1.5",))
        spent = time.monotonic() - t0
    assert (ei.value.name, ei.value.data) == ("busy", {"why": "lock", "what": "route", "seconds": 0}), ei.value
    assert spent < WAIT + 1.0, spent
    assert host.events == [], host.commands()
    assert route._desired.get(route_ops.RESOURCE) is None, "образ принят без постановки"


def test_the_tick_skips_a_held_table_and_the_next_one_returns_it(tmp_path):
    host = FakeHost()
    kernel = RouteKernel(host)
    route = _route(host, tmp_path)
    route.dst_ensure("vpn_u2")
    route.src_put("rt_src_u2", ("10.8.1.5",))
    kernel.reboot()                                               # таблицу снесли
    n = len(host.events)
    with _Holder(route._lock):
        t0 = time.monotonic()
        route.check()
        assert time.monotonic() - t0 < 0.5, "такт ждал команду"
    assert host.events[n:] == [] and not kernel.table, host.commands()[n:]
    route.check()
    assert kernel.table and kernel.members("rt_src_u2") == ["10.8.1.5"], "следующий такт не вернул таблицу"


# ── dst_ensure: один шаг под одним замком ────────────────────────────────────
class _Counting(Gate):
    def __init__(self):
        super().__init__("route")
        self.entered = 0

    def __enter__(self):
        self.entered += 1
        return super().__enter__()


def test_dst_ensure_fills_the_new_set_in_the_same_step_under_one_lock(tmp_path):
    """Новый набор встаёт и наполняется наученным одним шагом: одна постановка
    таблицы и одно наполнение, замок взят один раз и держится до наполнения.
    Прежде между ними замок отпускался — правка другого профиля вклинивалась, и
    набор успевал побыть пустым в чужой постановке."""
    host = FakeHost()
    # два прежних профиля: одноимённому набору достаётся его личное (единственный прежний — весь общему)
    kernel = RouteKernel(host, ipsets={"vpn_u2": [*COMMON, "198.51.100.20"], "vpn_u7": [*COMMON, "198.51.100.70"]})
    route = _route(host, tmp_path)
    counting = _Counting()
    route._lock = counting
    held_at_fill = []
    good = host._answer(NFT_LOAD)

    def load(argv, stdin):
        if stdin.startswith(b"add element"):
            held_at_fill.append(not _free(counting))
        return good(argv, stdin)
    host.on(NFT_LOAD, load)
    assert route.dst_ensure("vpn_u2") is True
    texts = [e.stdin.decode() for e in _loads(host)]
    assert len(texts) == 2 and texts[0].startswith("add table") and texts[1].startswith("add element"), texts
    assert counting.entered == 1, f"замок таблицы взят {counting.entered} раз за одну команду"
    assert held_at_fill == [True], "наполнение шло без замка таблицы"
    assert kernel.members("vpn_u2") == ["198.51.100.20"], kernel.sets


# ── срок правки WORK_S ───────────────────────────────────────────────────────
def test_slow_old_sets_are_read_not_all_and_the_common_set_gets_no_personal(tmp_path, caplog):
    """Каждая программа зависла до своего предела: прежние наборы читаются,
    пока срок команды позволяет, и чтение не доходит до всех. Отметка «прочитаны
    не все» не даёт общему набору чужого: общее по одному прочитанному набору —
    это его личный список целиком."""
    host = _SlowHost(time.time())
    kernel = RouteKernel(host, ipsets={"vpn_u2": [*COMMON, "198.51.100.20"],
                                       "vpn_u7": ["198.51.100.70", *COMMON],
                                       "vpn_u9": ["198.51.100.90", *COMMON]})
    route = _route(host, tmp_path, clock=host.clock)
    t0 = host.now
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        assert route.dst_ensure("vpn_base") is True
    saves = [c for c in host.commands() if c[:2] == ("ipset", "save")]
    assert 0 < len(saves) < 3, f"прочитаны все прежние наборы или ни одного: {saves}"
    assert kernel.members("vpn_base") == [], f"в общий набор ушло личное: {kernel.members('vpn_base')}"
    assert any("прочитаны не все" in r.getMessage() for r in caplog.records), caplog.text
    assert host.now - t0 <= route_ops.WORK_S + 1e-6, f"правка шла {host.now - t0} с при сроке {route_ops.WORK_S}"


def test_with_less_than_a_second_left_the_learned_is_not_put_and_it_says_so(tmp_path, caplog):
    """Постановка таблицы съела срок почти целиком: наполнять наборы некогда —
    постановки нет (иначе она шла бы за пределом класса), строка в журнал; набор
    стоит пустым, его научит резолвер."""
    host = _SlowHost(time.time(), cost={("ipset",): 0.0, NFT_LOAD: route_ops.WORK_S - route_ops.READ_S - 0.5})
    kernel = RouteKernel(host)
    route = _route(host, tmp_path, clock=host.clock)
    _snapshot(_Snap(host, tmp_path), {"vpn_u2": ["198.51.100.7"]})
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        assert route.dst_ensure("vpn_u2") is True
    assert len(_loads(host)) == 1, [e.stdin for e in _loads(host)]
    assert kernel.sets == {"vpn_u2": []}, kernel.sets
    assert route._desired.get(route_ops.RESOURCE).body["dst"] == ["vpn_u2"]
    assert any("срок команды вышел" in r.getMessage() for r in caplog.records), caplog.text


def test_the_fill_gets_what_is_left_of_the_term_not_its_full_deadline(tmp_path):
    """Наполнению — остаток срока команды (меньше своего обычного предела), и
    правка целиком укладывается в `WORK_S`."""
    host = _SlowHost(time.time())
    kernel = RouteKernel(host)
    route = _route(host, tmp_path, clock=host.clock)
    _snapshot(_Snap(host, tmp_path), {"vpn_u2": ["198.51.100.7"]})
    t0 = host.now
    route.dst_ensure("vpn_u2")
    fill = _loads(host)[-1]
    assert fill.stdin.startswith(b"add element"), fill.stdin
    left = route_ops.WORK_S - (route_ops.READ_S + route_ops.APPLY_S + route_ops.READ_S)
    assert fill.timeout == pytest.approx(left) and fill.timeout < route_ops.APPLY_S, fill.timeout
    assert kernel.members("vpn_u2") == ["198.51.100.7"]
    assert host.now - t0 <= route_ops.WORK_S + 1e-6, host.now - t0


class _Snap:
    """Обёртка для `_snapshot` из соседнего файла: хост и путь снимка."""

    def __init__(self, host, root):
        self.host = host
        self.learned_path = str(root / "route-learned.json")


# ── включение маркировки: уборку ведёт такт ──────────────────────────────────
def test_switching_marking_on_by_command_calls_neither_iptables_nor_ipset(tmp_path):
    """Команда включения ставит таблицу и только: ни чтения, ни снятия прежней
    обвязки — на хосте с дублями правил это минуты, а у команды класс
    «применение»."""
    rt = _ready(_old(tmp_path))
    n = rt.mark()
    assert rt.api.hooks_put((NET,)) is True
    touched = [e.argv for e in rt.since(n) if e.kind == "run" and e.argv[0] in ("iptables", "ipset")]
    assert touched == [], touched
    assert legacy_hook(NET) in rt.kernel.prerouting and "vpn_u2" in rt.kernel.ipsets


def _stuck_sweep(tmp_path):
    """Хост после обновления, маркировка включена командой; исполнитель над
    ним, у которого удаление прежнего правила зависло до `release`."""
    rt = _ready(_old(tmp_path))
    rt.api.hooks_put((NET,))
    route = _route(rt.host, tmp_path)
    inside, release = threading.Event(), threading.Event()
    good = rt.kernel.iptables

    def slow(argv, stdin):
        if argv[5] == "-D":
            inside.set()
            release.wait(10)
        return good(argv, stdin)
    rt.host.on(MANGLE, slow)
    return rt, route, inside, release


def test_a_second_tick_during_a_running_sweep_does_not_start_another(tmp_path):
    rt, route, inside, release = _stuck_sweep(tmp_path)
    first = threading.Thread(target=route.check, daemon=True)
    first.start()
    try:
        assert inside.wait(5), "уборка не началась"
        second = threading.Thread(target=route.check, daemon=True)
        second.start()
        second.join(3)
        assert not second.is_alive(), "второй такт ждёт идущую уборку"
        reads = [c for c in rt.host.commands() if c[5:7] == ("-S", "PREROUTING")]
        assert len(reads) == 1, f"вторая уборка поверх идущей: {reads}"
    finally:
        release.set()
        first.join(10)
    assert rt.kernel.prerouting == FOREIGN_PRE and rt.kernel.rt_chain is None, rt.kernel.prerouting
    assert set(rt.kernel.ipsets) == set(FOREIGN_SETS), rt.kernel.ipsets


def test_a_transit_command_passes_while_a_long_sweep_is_running(tmp_path):
    """Уборка застряла на удалении правила — правка профиля проходит, не
    дожидаясь её, и встаёт в ядро."""
    rt, route, inside, release = _stuck_sweep(tmp_path)
    tick = threading.Thread(target=route.check, daemon=True)
    tick.start()
    try:
        assert inside.wait(5), "уборка не началась"
        done = []
        cmd = threading.Thread(target=lambda: done.append(route.src_put("rt_src_u2", ("10.8.1.6",))), daemon=True)
        cmd.start()
        cmd.join(3)
        assert not cmd.is_alive(), "правка транзита ждёт уборку прежней обвязки"
        assert done == [True] and rt.kernel.members("rt_src_u2") == ["10.8.1.6"], (done, rt.kernel.sets)
    finally:
        release.set()
        tick.join(10)


# ── выключение: переходы без замка таблицы и в свой срок ─────────────────────
def test_switch_off_unhooks_without_holding_the_table(tmp_path):
    """Снятие прежних переходов при выключении идёт вне замка таблицы: оно с
    таблицей не связано, и правки транзита за ним не стоят."""
    rt = _ready(_old(tmp_path))
    route = _route(rt.host, tmp_path)
    seen = []
    good = rt.kernel.iptables

    def watch(argv, stdin):
        if argv[5] == "-D":
            seen.append(_free(route._lock))
        return good(argv, stdin)
    rt.host.on(MANGLE, watch)
    route.hooks_put(())
    assert seen and all(seen), f"переходы снимались под замком таблицы: {seen}"
    assert rt.kernel.prerouting == FOREIGN_PRE, rt.kernel.prerouting


def test_a_slow_unhook_stops_at_its_term_says_so_and_the_next_switch_off_finishes(tmp_path, caplog):
    """Каждый запуск iptables висит до предела: снятие переходов останавливается
    в свой срок `UNHOOK_S` (строка в журнал, команда отвечает как обычно), и
    следующее выключение добирает недоснятое."""
    host = _SlowHost(time.time())
    kernel = RouteKernel(host, prerouting=[*([legacy_hook(NET)] * 6), *FOREIGN_PRE])
    route = _route(host, tmp_path, clock=host.clock)
    n, t0 = len(host.events), host.now
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        assert route.hooks_put(()) is False
    spent = sum(e.timeout for e in host.events[n:] if e.argv[0] == "iptables")
    assert spent <= route_ops.UNHOOK_S + 1e-6 and host.now - t0 <= route_ops.UNHOOK_S + 1e-6, spent
    left = kernel.prerouting.count(legacy_hook(NET))
    assert 0 < left < 6, f"снято всё или ничего: осталось {left}"
    warn = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warn) == 1 and "переходы" in warn[0] and "timeout" in warn[0], warn
    for _ in range(6):
        route.hooks_put(())
    assert kernel.prerouting == FOREIGN_PRE, kernel.prerouting


def test_legacy_unhook_without_a_term_is_not_limited():
    """Без срока (`left` не назван) снятие идёт до конца, как прежде."""
    host = FakeHost()
    kernel = RouteKernel(host, prerouting=[*([legacy_hook(NET)] * 6), *FOREIGN_PRE])
    legacy.unhook(host, 4.0)
    assert kernel.prerouting == FOREIGN_PRE, kernel.prerouting


# ── сумма сроков ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name", ["dst_ensure", "src_put", "set_del", "rules_put", "clamp_add"])
def test_a_table_edit_fits_its_lock_wait_and_its_term_in_its_class(tmp_path, name):
    """Ожидание замка таблицы и срок правки под ним — в классе операции."""
    route = _route(FakeHost(), tmp_path)
    ceiling = time_ms(ops_of(route_api.Api, "route")[name]) / 1000
    assert route._lock._wait + route_ops.WORK_S <= ceiling, (route._lock._wait, route_ops.WORK_S, ceiling)


def test_the_worst_switch_off_fits_its_lock_wait_and_work_in_its_class(tmp_path):
    """Выключение в худшем случае: таблицу снесли (наборы назначений встают
    заново с наученным), прежние наборы и переходы ещё стоят, каждая программа
    висит до предела, а замок таблицы перед этим ждали весь срок ожидания.
    Ответ обязан уйти до потолка класса — иначе агент получает `timeout`, не
    зная, выключена ли маркировка (а выключают её как раз при лежащем шлюзе)."""
    rt = _ready(_old(tmp_path))
    rt.api.hooks_put((NET,))
    rt.api.rules_put(_rules(2), 1)
    rt.kernel.reboot()                                            # таблицу сняли руками
    rt.kernel.prerouting[:0] = [legacy_hook(NET)] * 6
    host = _SlowHost(time.time())
    kernel = RouteKernel(host, ipsets=dict(rt.kernel.ipsets), prerouting=list(rt.kernel.prerouting),
                         mangle_forward=list(rt.kernel.mangle_forward), rt_chain=rt.kernel.rt_chain)
    host.files.update(rt.host.files)
    _snapshot(_Snap(host, tmp_path), {"vpn_u2": ["198.51.100.7"]})
    route = _route(host, tmp_path, clock=host.clock)
    t0 = host.now
    route.hooks_put(())
    work = host.now - t0
    assert kernel.table, "выключение не поставило таблицу — тест ни о чём"
    ceiling = time_ms(ops_of(route_api.Api, "route")["hooks_put"]) / 1000
    assert route._lock._wait + work <= ceiling, \
        f"ожидание замка {route._lock._wait} с + работа {work:.0f} с — больше класса {ceiling} с"


def test_the_route_lock_waits_a_command_share():
    assert gate.APPLY + route_ops.WORK_S <= APPLY_CLASS
    assert 0 < route_ops.UNHOOK_S < APPLY_CLASS
