"""core/os/gate: замок ресурса модуля core с ожиданием в счёт срока операции.

Команда ждёт замок своего ресурса не дольше доли своего класса времени и
отвечает `busy{why: lock}`, ничего не тронув; такт сверки замок не ждёт вовсе
(`idle`) и пропускает круг; чтение ждёт полсекунды. Проверяется сам замок и
каждый модуль, переведённый на него: команда при занятом замке, такт при
занятом замке, сумма «ожидание + наибольшая работа под замком» против класса
операции.

Цена ошибки: команда, простоявшая за замком весь класс, исполняется уже после
того, как клиент получил `timeout`, — агент не знает исхода (блокировка
устройства то ли встала, то ли нет) и повторяет её поверх; такт, ждущий
команду, держит поток минутами и копит очередь из тактов; такт, вошедший без
замка, возвращает на хост прежний образ поверх только что принятого командой
(разблокированное устройство снова заблокировано); замок, отпущенный чужим
выходом, — две правки одного конфига разом и потерянный пир; таймер срока
пробы файервола, получивший «занято», оставляет пробную таблицу стоять, и
непроверенный вход остаётся в ядре.
"""
from __future__ import annotations

import logging
import threading
import time

import pytest

from awgbot.common import timeouts
from awgbot.core.desired import Desired
from awgbot.core.dns import api as dns_api
from awgbot.core.dns import ops as dns_ops
from awgbot.core.fw import api as fw_api
from awgbot.core.fw import drop as drop_mod
from awgbot.core.fw.host import guard as guard_mod
from awgbot.core.fw.host.render import render as guard_render
from awgbot.core.iface import api as iface_api
from awgbot.core.iface import ops as iface_ops
from awgbot.core.iface.model import Peer
from awgbot.core.iface.ops import Iface
from awgbot.core.os import gate
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Done
from awgbot.core.route import api as route_api
from awgbot.core.route import lanmap as lanmap_mod
from awgbot.core.route import lists as L
from awgbot.core.route import policy as P
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import ops_of, time_ms
from tests.corekit import SCRIPTS, Awg, DnsKernel, FakeHost
from tests.unit.test_core_dns_records import DG, NETS2, RECORDS
from tests.unit.test_core_dns_records import TWO as REC_TWO
from tests.unit.test_core_dns_records import _Box as RecBox
from tests.unit.test_core_fw_drop import _Kernel as DropKernel
from tests.unit.test_core_fw_host import OTHER, SPEC, TRY, _Timer
from tests.unit.test_core_fw_host import _Box as GuardBox
from tests.unit.test_core_iface_ops import CONF as IF_CONF
from tests.unit.test_core_iface_ops import NEW, PSK
from tests.unit.test_core_route_lanmap import PREF, SPACE
from tests.unit.test_core_route_lanmap import TWO as LAN_TWO
from tests.unit.test_core_route_lanmap import _Box as LanBox
from tests.unit.test_core_route_lists import CONF as LISTS_CONF
from tests.unit.test_core_route_lists import TWO as LISTS_TWO
from tests.unit.test_core_route_lists import _Box as ListsBox
from tests.unit.test_core_route_lists import _text as lists_text
from tests.unit.test_core_route_policy import T
from tests.unit.test_core_route_policy import _Box as PolicyBox

pytestmark = pytest.mark.unit

WAIT = 0.2                     # ожидание замка в тестах вместо настоящих десятков секунд
SLACK = 1.0                    # запас на планировщик: отказ не позже ожидания плюс это
READ_CLASS = timeouts.CLASS_MS["read"] / 1000
APPLY_CLASS = timeouts.CLASS_MS["apply"] / 1000
SCRIPT_CLASS = timeouts.CLASS_MS["script"] / 1000


class _Holder:
    """Другой поток держит замок — команда посреди работы. Пока блок идёт,
    замок занят; на выходе поток отпускает его сам (своим выходом)."""

    def __init__(self, g: Gate) -> None:
        self._gate = g
        self._got = threading.Event()
        self._go = threading.Event()
        self._thread = threading.Thread(target=self._own, daemon=True)

    def _own(self) -> None:
        with self._gate:
            self._got.set()
            self._go.wait(30)

    def __enter__(self) -> "_Holder":
        self._thread.start()
        assert self._got.wait(5), "поток-команда не взял свободный замок"
        return self

    def __exit__(self, *exc: object) -> None:
        self._go.set()
        self._thread.join(5)
        assert not self._thread.is_alive(), "поток-команда не отпустил замок"


def _busy(call, g: Gate | None = None):
    """Вызов при занятом замке: отказ `busy{why: lock}` и сколько он ждал."""
    t0 = time.monotonic()
    with pytest.raises(ApiError) as ei:
        call()
    spent = time.monotonic() - t0
    assert ei.value.name == "busy" and ei.value.data.get("why") == "lock", ei.value
    return ei.value.data, spent


def _free(g: Gate) -> bool:
    """Свободен ли замок прямо сейчас (с чужого потока: повторный вход не в счёт)."""
    out: list[bool] = []

    def probe() -> None:
        with g.idle() as free:
            out.append(free)
    t = threading.Thread(target=probe)
    t.start()
    t.join(5)
    return out == [True]


# ── сам замок ────────────────────────────────────────────────────────────────
def test_a_held_gate_refuses_busy_after_its_wait_with_the_name_and_seconds():
    """Ожидание по умолчанию — `wait`: не дождались — `busy` с именем ресурса и
    числом секунд (агент пишет его в журнал и повторяет позже); тело блока не
    исполняется."""
    g = Gate("route", 1.3)
    entered = []
    with _Holder(g):
        def call():
            with g:
                entered.append(1)
        data, spent = _busy(call)
    assert data == {"why": "lock", "what": "route", "seconds": 1}, data
    assert 1.3 <= spent < 1.3 + SLACK, f"отказ через {spent:.2f} с при ожидании 1,3 с"
    assert entered == [], "тело исполнилось без замка"
    assert _free(g), "замок остался занятым после отказа"


def test_a_gate_waits_for_a_short_holder_and_goes_in():
    """Команда впереди кончилась раньше срока ожидания — следующая входит, а не
    отказывает."""
    g = Gate("lists", 5.0)
    holder = _Holder(g)
    holder.__enter__()
    threading.Timer(0.2, lambda: holder.__exit__(None, None, None)).start()
    t0 = time.monotonic()
    with g:
        spent = time.monotonic() - t0
    assert 0.1 <= spent < 5.0, spent


def test_within_uses_its_own_wait_not_the_default():
    """Чтение ждёт своё (полсекунды), а не ожидание команды в десятки секунд —
    иначе чтение класса 5 с простояло бы за правкой весь свой класс."""
    g = Gate("fw", 30.0)
    with _Holder(g):
        data, spent = _busy(lambda: g.within(0.3).__enter__())
    assert data == {"why": "lock", "what": "fw", "seconds": 0}, data
    assert 0.3 <= spent < 0.3 + SLACK, spent


def test_within_a_negative_wait_is_a_single_try():
    g = Gate("fw", 30.0)
    with _Holder(g):
        _, spent = _busy(lambda: g.within(-5).__enter__())
    assert spent < 0.5, spent


def test_idle_on_a_free_gate_holds_it_for_the_block():
    """Такт на свободном ресурсе входит с замком: команда, пришедшая посреди
    сверки, ждёт её конца, а не правит под ней."""
    g = Gate("drop", WAIT)
    with g.idle() as free:
        assert free is True
        assert not _free(g), "такт вошёл, а замок свободен — команда правила бы под ним"
    assert _free(g), "такт не отпустил замок"


def test_idle_on_a_held_gate_enters_without_it_at_once_and_leaves_the_owner_alone():
    """Такт при занятом замке не ждёт: входит сразу с `False`. Его выход чужой
    замок не отпускает — иначе следующая команда вошла бы поверх идущей."""
    g = Gate("route", 20.0)
    with _Holder(g):
        t0 = time.monotonic()
        with g.idle() as free:
            spent = time.monotonic() - t0
            assert free is False
        assert spent < 0.2, f"такт ждал замок {spent:.2f} с"
        assert not _free(g), "выход такта отпустил замок команды"
        with g.idle() as again:
            assert again is False, "второй такт вошёл с замком посреди команды"


@pytest.mark.parametrize("enter", [
    lambda g: g, lambda g: g.within(1.0), lambda g: g.idle(),
], ids=["default", "within", "idle"])
def test_an_exception_in_the_block_releases_the_gate(enter):
    """Отказ программы под замком (поднимается как `ApiError`) — замок отпущен:
    иначе ресурс занят до перезапуска core и все команды ему — `busy`."""
    g = Gate("iface", WAIT)
    with pytest.raises(ApiError):
        with enter(g):
            raise ApiError("failed", {"cmd": "nft"})
    assert _free(g), "замок остался занятым после исключения"


def test_again_lets_the_same_thread_in_twice_and_still_keeps_others_out():
    """`again`: вложенный вызов того же потока (откат пробы внутри правки)
    замок второй раз не ждёт; чужой поток при этом стоит."""
    g = Gate("fw", WAIT, again=True)
    with g:
        t0 = time.monotonic()
        with g:
            with g.idle() as free:
                assert free is True, "такт того же потока не вошёл в свой же замок"
        assert time.monotonic() - t0 < 0.1
        assert not _free(g), "вложенный выход отпустил замок целиком"
    assert _free(g)


def test_without_again_the_same_thread_does_not_get_in_twice():
    """Без `again` повторный вход того же потока — `busy` по сроку, а не вечное
    ожидание самого себя."""
    g = Gate("route", WAIT)
    with g:
        data, spent = _busy(lambda: g.__enter__())
    assert spent < WAIT + SLACK and data["what"] == "route", (spent, data)
    assert _free(g)


def test_the_waits_of_reads_commands_and_scripts_are_a_share_of_their_classes():
    """Ожидание — треть класса: работе под замком остаются две трети, и чтение
    ждёт меньше секунды из своих пяти."""
    assert 0 < gate.READ < READ_CLASS / 5, gate.READ
    assert gate.APPLY == APPLY_CLASS / 3 and gate.SCRIPT == SCRIPT_CLASS / 3, (gate.APPLY, gate.SCRIPT)


# ── принятое состояние ───────────────────────────────────────────────────────
class _Apply:
    def __init__(self):
        self.calls = 0

    def __call__(self, held):
        self.calls += 1


@pytest.fixture
def store(tmp_path):
    d = Desired(tmp_path / "desired")
    d.open()
    return d


def test_put_on_a_held_resource_is_busy_and_the_image_untouched(store, monkeypatch):
    """Такт держит ресурс (сверяет ядро с принятым) — команда ждёт в счёт срока
    и отвечает `busy`: хост не тронут, образ прежний, повтор безопасен."""
    apply = _Apply()
    store.put("fw.drop", ["10.8.1.7"], 1, apply)
    g = store._lock("fw.drop")
    monkeypatch.setattr(g, "_wait", WAIT)
    with store.hold("fw.drop") as free:
        assert free is True
        out: list = []

        def command():
            try:
                store.put("fw.drop", ["10.8.1.8"], 2, apply)
            except ApiError as e:
                out.append(e)
        t = threading.Thread(target=command)
        t0 = time.monotonic()
        t.start()
        t.join(5)
        spent = time.monotonic() - t0
    (e,) = out
    assert (e.name, e.data) == ("busy", {"why": "lock", "what": "fw.drop", "seconds": 0}), e
    assert spent < WAIT + SLACK, spent
    assert apply.calls == 1, "команда привела хост при занятом ресурсе"
    held = store.get("fw.drop")
    assert (held.gen, held.body) == (1, ["10.8.1.7"]), held


def test_drop_of_a_held_resource_is_busy_and_the_image_stays(store, monkeypatch):
    store.put("iface.awg0", {"a": 1}, 1, _Apply())
    monkeypatch.setattr(store._lock("iface.awg0"), "_wait", WAIT)
    with _Holder(store._lock("iface.awg0")):
        data, _ = _busy(lambda: store.drop("iface.awg0"))
    assert data["what"] == "iface.awg0", data
    assert store.get("iface.awg0") is not None, "образ снят при занятом ресурсе"


def test_hold_on_a_resource_held_by_a_command_is_false_at_once(store):
    """Такт при ресурсе, занятом командой, получает `False` сразу (без 20 с
    ожидания) — и выходит, ничего не тронув."""
    with _Holder(store._lock("fw.drop")):
        t0 = time.monotonic()
        with store.hold("fw.drop") as free:
            spent = time.monotonic() - t0
        assert free is False and spent < 0.2, (free, spent)


def test_the_drop_tick_skips_a_resource_held_by_a_command_and_comes_back(tmp_path):
    """Набор блокировок снесли, а ресурс у команды: такт ядро не читает и не
    ставит (команда сама ставит свой список); следующий круг возвращает."""
    desired = Desired(tmp_path)
    desired.open()
    host = FakeHost()
    kernel = DropKernel(host)
    d = drop_mod.Drop(host, desired)
    d.put(("10.8.1.7",), 1)
    d.check()                                         # первый такт: уборка прежних правил — разовое
    kernel.blocked = None                             # таблицу снесли руками
    n = len(host.events)
    with _Holder(desired._lock(drop_mod.RESOURCE)):
        t0 = time.monotonic()
        d.check()
        assert time.monotonic() - t0 < 0.5, "такт ждал команду"
    assert host.events[n:] == [] and kernel.blocked is None, host.commands()[n:]
    d.check()
    assert kernel.blocked == ["10.8.1.7"], "следующий такт не вернул набор"


def test_a_block_command_fits_its_lock_wait_and_work_in_its_class():
    """Блокировка: чтение прежних правил (первый раз), ожидание ресурса и
    постановка набора — в классе «применение»."""
    assert drop_mod.READ_S + gate.APPLY + drop_mod.APPLY_S <= time_ms(fw_api.Api.drop_put) / 1000


# ── политика маршрутизации ───────────────────────────────────────────────────
@pytest.fixture
def pbox(tmp_path):
    return PolicyBox(tmp_path / "desired").full()


def test_policy_command_on_a_held_lock_is_busy_and_touches_nothing(pbox, monkeypatch):
    monkeypatch.setattr(pbox.ops._lock, "_wait", WAIT)
    before, n = pbox.body(), len(pbox.host.events)
    with _Holder(pbox.ops._lock):
        data, spent = _busy(lambda: pbox.ops.active_put(T, "awggw1"))
    assert data == {"why": "lock", "what": "policy", "seconds": 0} and spent < WAIT + SLACK, (data, spent)
    assert pbox.host.events[n:] == [] and pbox.body() == before, pbox.host.commands()[n:]


def test_policy_state_waits_a_read_share_not_the_command_wait(pbox):
    """Чтение политики при идущей правке отказывает за полсекунды: правка ждёт
    до 20 с, и чтение класса 5 с за ней получило бы голый `timeout`."""
    n = len(pbox.host.events)
    with _Holder(pbox.ops._lock):
        data, spent = _busy(pbox.ops.policy_state)
    assert gate.READ <= spent < gate.READ + SLACK, spent
    assert pbox.host.events[n:] == [], "чтение спросило ядро без замка"
    assert gate.READ + P.READ_S <= time_ms(ops_of(route_api.Api, "route")["policy_state"]) / 1000


def test_policy_tick_skips_a_held_lock_and_the_next_one_returns_the_rules(pbox):
    want = list(pbox.kernel.ip_rules)
    pbox.kernel.ip_rules.clear()                      # правила сняли руками
    n = len(pbox.host.events)
    with _Holder(pbox.ops._lock):
        t0 = time.monotonic()
        pbox.ops.check()
        assert time.monotonic() - t0 < 0.5, "такт ждал правку"
    assert pbox.host.events[n:] == [], pbox.host.commands()[n:]
    pbox.ops.check()
    assert pbox.kernel.ip_rules and len(pbox.kernel.ip_rules) == len(want), pbox.kernel.ip_rules


def test_policy_edit_fits_its_lock_wait_and_budgets_in_its_class(pbox):
    """Правка: ожидание замка, чтение для принятия (`READ_S`) и постановка в
    бюджет `APPLY_S` — в классе «применение»."""
    for name in ("rule_put", "active_put", "slot_put", "slot_drop", "rfpeer_put"):
        ceiling = time_ms(ops_of(route_api.Api, "route")[name]) / 1000
        assert pbox.ops._lock._wait + P.READ_S + P.APPLY_S <= ceiling, name


# ── адреса в туннеле ─────────────────────────────────────────────────────────
@pytest.fixture
def lbox(tmp_path):
    return LanBox(tmp_path / "desired")


def test_lanmap_command_on_a_held_lock_is_busy_and_touches_nothing(lbox, monkeypatch):
    monkeypatch.setattr(lbox.lm._lock, "_wait", WAIT)
    with _Holder(lbox.lm._lock):
        data, spent = _busy(lambda: lbox.lm.put(LAN_TWO, SPACE, PREF))
    assert data["what"] == "lanmap" and spent < WAIT + SLACK, (data, spent)
    assert lbox.host.events == [] and lbox.held() is None, lbox.host.commands()


def test_lanmap_tick_skips_a_held_lock_and_the_next_one_returns_the_table(lbox):
    lbox.lm.put(LAN_TWO, SPACE, PREF)
    lbox.kernel.reboot()
    lbox.fresh()
    with _Holder(lbox.lm._lock):
        t0 = time.monotonic()
        lbox.lm.check()
        assert time.monotonic() - t0 < 0.5, "такт ждал команду"
    assert lbox.host.events == [] and lbox.kernel.text is None, lbox.host.commands()
    lbox.lm.check()
    assert lbox.kernel.text, "следующий такт не вернул таблицу"


def test_lanmap_restore_at_start_waits_for_the_lock_rather_than_skipping(lbox):
    """Старт — не такт: таблицы после перезагрузки нет, и пропусти старт круг,
    адреса в туннеле лежали бы до такта. Он ждёт команду и ставит таблицу."""
    lbox.lm.put(LAN_TWO, SPACE, PREF)
    lbox.kernel.reboot()
    lbox.restart()
    holder = _Holder(lbox.lm._lock)
    holder.__enter__()
    threading.Timer(0.2, lambda: holder.__exit__(None, None, None)).start()
    lbox.lm.restore()
    assert lbox.kernel.text, "старт пропустил занятый замок и не вернул таблицу"


def test_lanmap_put_fits_its_lock_wait_and_work_in_its_class(lbox):
    """Постановка: чтение (`READ_S`) и проверка с загрузкой по `APPLY_S`."""
    ceiling = time_ms(ops_of(route_api.Api, "route")["lanmap_put"]) / 1000
    assert lbox.lm._lock._wait + lanmap_mod.READ_S + 2 * lanmap_mod.APPLY_S <= ceiling


# ── списки доменов ───────────────────────────────────────────────────────────
@pytest.fixture
def sbox(tmp_path):
    return ListsBox(tmp_path)


def test_lists_command_on_a_held_lock_is_busy_and_touches_nothing(sbox, monkeypatch):
    monkeypatch.setattr(sbox.lists._lock, "_wait", WAIT)
    with _Holder(sbox.lists._lock):
        data, spent = _busy(lambda: sbox.lists.put(LISTS_TWO))
    assert data["what"] == "lists" and spent < WAIT + SLACK, (data, spent)
    assert sbox.host.events == [] and sbox.file() is None and sbox.held() is None


def test_lists_tick_skips_a_held_lock_and_the_next_one_returns_the_file(sbox):
    sbox.lists.put(LISTS_TWO)
    sbox.pin()
    del sbox.host.files[LISTS_CONF]
    n = sbox.mark()
    with _Holder(sbox.lists._lock):
        t0 = time.monotonic()
        sbox.lists.check()
        assert time.monotonic() - t0 < 0.5, "такт ждал команду"
    assert sbox.since(n) == [] and sbox.file() is None, sbox.runs(n)
    sbox.lists.check()
    assert sbox.file() == lists_text(*LISTS_TWO).encode(), "следующий такт не вернул файл"


def test_lists_put_fits_its_lock_wait_and_the_longest_path_in_its_class(sbox):
    """Самый длинный путь — проверка, рестарт и рестарт при откате."""
    ceiling = time_ms(route_api.Api.domains_put) / 1000
    assert sbox.lists._lock._wait + L.TEST_S + 2 * L.RESTART_S <= ceiling


# ── перехват DNS ─────────────────────────────────────────────────────────────
def _dns():
    host = FakeHost(scripts=(SCRIPTS,))
    kernel = DnsKernel(host, present=False, deployed=True)
    return host, kernel, dns_ops.Dns(host, SCRIPTS)


def test_dns_apply_on_a_held_lock_is_busy_and_runs_no_generator(monkeypatch):
    host, kernel, dns = _dns()
    monkeypatch.setattr(dns._lock, "_wait", WAIT)
    with _Holder(dns._lock):
        data, spent = _busy(dns.intercept_apply)
    assert data["what"] == "dns" and spent < WAIT + SLACK, (data, spent)
    assert host.commands() == [] and kernel.runs == 0


def test_dns_tick_skips_a_held_lock_and_the_next_one_puts_the_table():
    """Генератор у команды — такт не читает ядро и не зовёт второй генератор
    поверх (он ставит ту же таблицу); следующий круг ставит, если её нет."""
    host, kernel, dns = _dns()
    with _Holder(dns._lock):
        t0 = time.monotonic()
        dns.check()
        assert time.monotonic() - t0 < 0.5, "такт ждал генератор"
    assert host.commands() == [] and kernel.runs == 0, host.commands()
    dns.check()
    assert kernel.runs == 1 and kernel.present, "следующий такт не поставил таблицу"


def test_dns_apply_fits_its_lock_wait_and_the_generator_in_its_class():
    ceiling = time_ms(dns_api.Api.intercept_apply) / 1000
    _, _, dns = _dns()
    assert dns._lock._wait + dns_ops.SCRIPT_S <= ceiling, (dns._lock._wait, dns_ops.SCRIPT_S)


# ── записи резолвера администратора ──────────────────────────────────────────
@pytest.fixture
def rbox(tmp_path):
    return RecBox(tmp_path)


def test_records_command_on_a_held_lock_is_busy_and_touches_nothing(rbox, monkeypatch):
    monkeypatch.setattr(rbox.records._lock, "_wait", WAIT)
    with _Holder(rbox.records._lock):
        data, spent = _busy(lambda: rbox.records.put(REC_TWO, NETS2, DG))
    assert data["what"] == "records" and spent < WAIT + SLACK, (data, spent)
    assert rbox.host.events == [] and rbox.file() is None and rbox.held() is None


def test_records_tick_skips_a_held_lock_and_the_next_one_returns_the_file(rbox):
    rbox.records.put(REC_TWO, NETS2, DG)
    del rbox.host.files[RECORDS]
    n = rbox.mark()
    with _Holder(rbox.records._lock):
        t0 = time.monotonic()
        rbox.records.check()
        assert time.monotonic() - t0 < 0.5, "такт ждал команду"
    assert rbox.since(n) == [] and rbox.file() is None, rbox.runs(n)
    rbox.records.check()
    assert rbox.file() is not None, "следующий такт не вернул файл"


def test_records_put_fits_its_lock_wait_and_the_longest_failure_in_its_class(rbox):
    """Самый длинный путь отказа (проверка, рестарт, «не активен», рестарт на
    прежнем, снова «не активен») вместе с ожиданием замка — в классе «скрипт»."""
    rbox.host.on(("systemctl", "is-active"), Done(3, "", ""))
    with pytest.raises(ApiError):
        rbox.records.put(REC_TWO, NETS2, DG)
    spent = sum(e.timeout for e in rbox.host.events if e.kind == "run")
    assert len(rbox.runs()) == 5, rbox.runs()
    ceiling = time_ms(dns_api.Api.records_put) / 1000
    assert rbox.records._lock._wait + spent <= ceiling, (rbox.records._lock._wait, spent, ceiling)


# ── файервол хоста ───────────────────────────────────────────────────────────
@pytest.fixture
def gbox(tmp_path):
    b = GuardBox(tmp_path)
    b.g.put(SPEC)
    return b


def test_firewall_command_on_a_held_lock_is_busy_and_touches_nothing(gbox, monkeypatch):
    monkeypatch.setattr(gbox.g._lock, "_wait", WAIT)
    n = len(gbox.host.events)
    with _Holder(gbox.g._lock):
        data, spent = _busy(lambda: gbox.g.put(OTHER))
    assert data == {"why": "lock", "what": "fw", "seconds": 0} and spent < WAIT + SLACK, (data, spent)
    assert gbox.since(n) == [] and gbox.kernel.text == guard_render(SPEC), gbox.host.commands()[n:]


def test_firewall_state_waits_a_read_share(gbox):
    n = len(gbox.host.events)
    with _Holder(gbox.g._lock):
        _, spent = _busy(gbox.g.state)
    assert gate.READ <= spent < gate.READ + SLACK, spent
    assert gbox.since(n) == []


def test_firewall_tick_skips_a_held_lock_and_the_next_one_returns_the_file(gbox):
    """Файл загрузки сняли, а таблица у команды: такт не трогает ни файла, ни
    ядра (команда ставит свою таблицу — такт вернул бы прежнюю поверх)."""
    del gbox.host.files[guard_mod.RULES_FILE]
    n = len(gbox.host.events)
    with _Holder(gbox.g._lock):
        t0 = time.monotonic()
        gbox.g.check()
        assert time.monotonic() - t0 < 0.5, "такт ждал команду"
    assert gbox.since(n) == [] and gbox.file() is None, gbox.host.commands()[n:]
    gbox.g.check()
    assert gbox.file() == guard_render(SPEC), "следующий такт не вернул файл"


def test_the_trial_timer_waits_for_a_running_command_and_then_ends_the_trial(tmp_path, monkeypatch):
    """Срок пробы вышел, пока идёт команда: таймер не команда — «занято» оставило
    бы пробную таблицу в ядре без срока (такт при занятом замке тоже пропускает
    круг). Он ждёт команду и возвращает принятую сразу после неё."""
    _Timer.made = []
    monkeypatch.setattr(threading, "Timer", _Timer)
    b = GuardBox(tmp_path, timers=True)
    b.g.put(SPEC)
    b.g.try_(TRY, 120)
    timer = _Timer.made[-1]
    errors: list = []

    def fire():
        try:
            timer.fire()
        except Exception as e:                        # noqa: BLE001 — в отчёт теста
            errors.append(e)
    with _Holder(b.g._lock):
        expire = threading.Thread(target=fire, daemon=True)
        expire.start()
        expire.join(0.5)
        assert expire.is_alive(), f"таймер не ждал команду: {errors}"
        assert b.trial_in_kernel(), "проба снята мимо замка команды"
    expire.join(5)
    assert not expire.is_alive() and errors == [], errors
    assert b.kernel.text == guard_render(SPEC) and not b.trial_in_kernel(), "после команды проба осталась в ядре"
    assert b.mark not in b.host.files


def test_the_trial_timer_waits_longer_than_any_command_can_run():
    """Таймер ждёт идущую команду, сколько она может идти (её класс целиком), —
    иначе по сроку пробы он отказал бы, а такт пропустил бы занятый круг."""
    assert guard_mod.EXPIRE_WAIT_S >= APPLY_CLASS, guard_mod.EXPIRE_WAIT_S
    assert guard_mod.STOP_WAIT_S < APPLY_CLASS


def test_firewall_put_try_and_state_fit_their_lock_waits_in_their_classes(gbox):
    """Самые длинные пути (первая постановка с закреплением, повтор пробы,
    чтение в окне пробы) вместе с ожиданием замка — в своих классах."""
    fresh = GuardBox(gbox.state / "fresh")
    fresh.g.put(SPEC)
    put = sum(e.timeout for e in fresh.host.events if e.kind == "run")
    assert fresh.g._lock._wait + put <= time_ms(fw_api.Api.host_put) / 1000, put
    gbox.g.try_(TRY, 120)
    n = len(gbox.host.events)
    gbox.g.try_(replace_spec(TRY), 120)
    tried = sum(e.timeout for e in gbox.since(n) if e.kind == "run")
    assert gbox.g._lock._wait + tried <= time_ms(fw_api.Api.host_try) / 1000, tried
    n = len(gbox.host.events)
    gbox.g.state()
    read = sum(e.timeout for e in gbox.since(n) if e.kind == "run")
    assert read > 0 and gate.READ + read <= time_ms(fw_api.Api.host_state) / 1000, read


def replace_spec(spec):
    from dataclasses import replace
    return replace(spec, ssh_allow4=("198.51.100.77/32",))


# ── интерфейсы AWG ───────────────────────────────────────────────────────────
@pytest.fixture
def awg():
    host = FakeHost()
    kit = Awg(host).put("awg0", IF_CONF)
    return host, kit, Iface(host)


def test_iface_peer_change_on_a_held_lock_is_busy_and_the_config_untouched(awg, monkeypatch):
    """Вторая правка того же интерфейса ждёт первую в счёт своего срока; не
    дождалась — `busy`, конфиг и ядро не тронуты (иначе две правки разом теряют
    одного из пиров)."""
    host, kit, iface = awg
    g = iface._lock("awg0")
    monkeypatch.setattr(g, "_wait", WAIT)
    before = host.files[kit.path("awg0")].data
    with _Holder(g):
        data, spent = _busy(lambda: iface.peer_put("awg0", Peer(NEW, PSK, ("10.8.1.9/32",))))
    assert data == {"why": "lock", "what": "iface", "seconds": 0} and spent < WAIT + SLACK, (data, spent)
    assert host.events == [] and host.files[kit.path("awg0")].data == before, host.kinds()


def test_iface_restart_waits_only_its_short_share(awg, monkeypatch):
    """Перезапуск сам занимает класс «скрипт» почти целиком — замок он ждёт
    коротко (`RESTART_WAIT_S`), а не как правка пира."""
    host, _, iface = awg
    monkeypatch.setattr(iface_ops, "RESTART_WAIT_S", WAIT)
    with _Holder(iface._lock("awg0")):
        data, spent = _busy(lambda: iface.restart("awg0"))
    assert spent < WAIT + SLACK and data["what"] == "iface", (data, spent)
    assert [c for c in host.commands() if c[0] == "awg-quick"] == [], "интерфейс опущен при занятом замке"


def test_iface_peer_change_and_restart_fit_their_lock_waits_in_their_classes(awg):
    """Худший путь правки пира (разбор, зависшее ядро, возврат и снова зависшее
    ядро) с ожиданием замка — в «применении»; перезапуск (вниз и вверх) со своим
    ожиданием — в «скрипте»."""
    host, _, iface = awg
    host.on(("awg", "syncconf"), ApiError("failed", {"cmd": "awg", "why": "timeout", "tail": ""}))
    with pytest.raises(ApiError):
        iface.peer_put("awg0", Peer(NEW, PSK, ("10.8.1.9/32",)))
    spent = sum(e.timeout for e in host.events if e.kind == "run")
    ops = ops_of(iface_api.Api, "iface")
    assert iface_ops.LOCK_WAIT_S + spent <= time_ms(ops["peer_put"]) / 1000, spent
    assert iface_ops.RESTART_WAIT_S + 2 * iface_ops.QUICK_S <= time_ms(ops["restart"]) / 1000


def test_core_tick_logs_nothing_when_it_skips_a_held_resource(pbox, caplog):
    """Пропуск занятого круга — норма, не повод для строки в журнал каждую минуту."""
    with _Holder(pbox.ops._lock), caplog.at_level(logging.INFO, logger="awgbot.core"):
        pbox.ops.check()
    assert caplog.records == [], caplog.text

