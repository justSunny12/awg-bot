"""Учёт РФ-трафика, сторона агента (`infra/rfacct`): чтение и постановка
таблицы через core, слова отказа, правила дельт, имена счётчиков, гостевой
экземпляр.

Core — в том же процессе над подставным хостом (`core_inproc`), ядро таблицы
учёта — `core_inproc.acct` (`AcctKernel`, tests/corekit.py). Текст таблицы и
разбор ответа nft проверяет tests/unit/test_core_fw_acct.py.

Цена ошибки:
- отказ core при чтении отдан как «таблицы нет» — опрос считает счётчики
  обнулёнными: всё текущее значение идёт в дельту второй раз, а следом он
  пишет состав вслепую;
- «таблицы нет» отдано как ошибка — таблица никогда не создаётся, на панели
  вечное «учёт не идёт»;
- устройство без адреса или адрес с маской ушли в core как есть — договор
  отказывает всей постановке, не считается никто;
- гостевой экземпляр дошёл до core хоста — таблица зоны легла в ядро хоста,
  и его опрос снимает счётчики устройств гостя как ушедшие; гостю отказали
  вовсе — РФ-трафик пользователей основы за время резерва не считается.
"""
from __future__ import annotations

import pytest

from awgbot.common import config
from awgbot.core.fw import model
from awgbot.core.os.host import Done
from awgbot.infra import rfacct
from awgbot.infra.rfacct import AcctState
from awgbot.proto.errors import ApiError, RemoteError
from tests.corekit import ACCT_CHECK, ACCT_LIST, NFT_LOAD, AcctKernel

pytestmark = pytest.mark.unit

SUBS = ["10.8.1.0/24"]
T = "inet awg_bot_acct"


@pytest.fixture()
def k(core_inproc):
    """Ядро таблицы учёта за core этого теста."""
    return core_inproc.acct


def _acct_calls(core_inproc):
    return [c for c in core_inproc.calls if c.startswith("fw.acct")]


# ── чтение ───────────────────────────────────────────────────────────────────

def test_read_gives_the_state_in_the_old_form(k, core_inproc):
    rfacct.sync(None, ["awglink"], SUBS, [(12, "10.8.1.5")])
    k.count("rf_up", 1500)
    k.count("d12_dn", 20000)
    st = rfacct.read()
    assert isinstance(st, AcctState)
    assert st.handle == k.handle and st.rules == 4
    assert st.counters == {"rf_up": 1500, "rf_dn": 0, "rfp_up": 0, "rfp_dn": 0, "d12_up": 0, "d12_dn": 20000}
    assert st.up == {"10.8.1.5": "d12_up"} and st.dn == {"10.8.1.5": "d12_dn"}
    assert _acct_calls(core_inproc) == ["fw.acct_put", "fw.acct_get"]


def test_read_of_a_missing_table_is_none_not_an_error(k):
    """Таблицы нет (первый запуск, flush ruleset) — это не «учёт не идёт»:
    синхронизация её создаст."""
    assert not k.present
    assert rfacct.read() is None


@pytest.mark.parametrize("answer, words", [
    (Done(1, "", "Error: Operation not permitted\n"),
     "таблица учёта: служба хоста отказала (failed, list) — nft: Error: Operation not permitted"),
    (Done(0, "{not json", ""), "таблица учёта: служба хоста отказала (failed, output)"),
    (Done(0, "{}", ""), "таблица учёта: служба хоста отказала (failed, output)"),
    (ApiError("unavailable", {"cmd": "nft"}),
     "таблица учёта: служба хоста отказала (unavailable) — nft не найден, поставь пакет nftables"),
    (ApiError("failed", {"cmd": "nft", "why": "timeout", "tail": ""}),
     "таблица учёта: служба хоста отказала (failed, timeout)"),
])
def test_a_refused_read_is_an_error_and_never_a_missing_table(k, answer, words):
    """«Не узнать» — не «нет»: None здесь означал бы для опроса «счётчики с
    нуля» — всё текущее значение ушло бы в дельту ещё раз."""
    rfacct.sync(None, ["awglink"], SUBS, [(1, "10.8.1.2")])
    k.list_fail = answer
    with pytest.raises(rfacct.AcctError) as e:
        rfacct.read()
    assert str(e.value) == words


@pytest.mark.parametrize("refusal, words", [
    (RemoteError("unavailable", {"why": "connect"}, via="core"), "таблица учёта: служба хоста отказала (unavailable, connect)"),
    (RemoteError("busy", {"why": "workers"}, via="core"), "таблица учёта: служба хоста занята (workers)"),
    (RemoteError("timeout", {}, via="core"), "таблица учёта: служба хоста отказала (timeout)"),
])
def test_a_core_that_cannot_be_asked_is_an_error_too(monkeypatch, refusal, words):
    """Core не на сокете, занят или не уложился — та же ошибка учёта общими
    словами отказа, а не «таблицы нет»."""
    class _Fw:
        def acct_get(self):
            raise refusal

        def acct_put(self, *a):
            raise refusal
    monkeypatch.setattr(rfacct, "_fw", lambda: _Fw())
    with pytest.raises(rfacct.AcctError) as e:
        rfacct.read()
    assert str(e.value) == words
    with pytest.raises(rfacct.AcctError, match="^состав учёта: служба хоста "):
        rfacct.sync(None, ["awglink"], SUBS, [])


# ── постановка ───────────────────────────────────────────────────────────────

def test_sync_without_links_does_not_call_core(k, core_inproc):
    """Нет ни одного линка — учёта нет: ни таблицы, ни вызова core."""
    assert rfacct.sync(None, [], SUBS, [(1, "10.8.1.2")]) is False
    assert rfacct.sync(None, ["", None], SUBS, [(1, "10.8.1.2")]) is False
    assert _acct_calls(core_inproc) == [] and not k.present


def test_sync_creates_the_table_and_then_is_quiet(k, core_inproc):
    """Первая постановка создаёт таблицу (с проверкой до загрузки); при
    неизменном составе — ни одной записи в ядро."""
    assert rfacct.sync(None, ["awglink"], SUBS, [(1, "10.8.1.2")]) is True
    writes = [c for c in core_inproc.host.commands() if c in (ACCT_CHECK, NFT_LOAD)]
    assert writes == [ACCT_CHECK, NFT_LOAD], "без проверки nft -c"
    assert k.present and len(k.rules) == rfacct.RULES and f"add counter {T} d1_up" in k.loads[0]
    assert rfacct.sync(rfacct.read(), ["awglink"], SUBS, [(1, "10.8.1.2")]) is False
    assert len(k.loads) == 1 and len(k.checks) == 1


def test_the_callers_snapshot_does_not_decide_what_is_written(k):
    """Снимок вызывающего снят до его транзакции и к постановке мог устареть:
    разницу core считает по ядру сам. Пустой или чужой снимок не заставляет
    пересоздавать то, что стоит."""
    rfacct.sync(None, ["awglink"], SUBS, [(1, "10.8.1.2")])
    stale = AcctState(handle=1, counters={"d7_up": 1, "d7_dn": 1}, up={"10.8.1.9": "d7_up"}, rules=0)
    assert rfacct.sync(stale, ["awglink"], SUBS, [(1, "10.8.1.2")]) is False
    assert rfacct.sync(None, ["awglink"], SUBS, [(1, "10.8.1.2")]) is False
    assert len(k.loads) == 1


def test_sync_sends_canonical_subnets_and_addresses(k):
    """Подсеть переезда с битами хоста и адрес устройства с маской — в каноне:
    договор core иной записи не примет, и постановка отказала бы целиком."""
    assert rfacct.sync(None, ["awglink"], ["10.8.1.0/24", "10.9.1.5/24", "10.8.1.0/24", "мусор"],
                       [(3, "10.8.1.9/32"), (4, " 10.8.1.10 ")]) is True
    assert k.sets["clients4"] == ["10.8.1.0/24", "10.9.1.0/24"], "подсеть переезда (нормализованная) не попала в clients4"
    assert k.maps["rf_dev_up"] == {"10.8.1.9": "d3_up", "10.8.1.10": "d4_up"}


def test_a_device_without_a_valid_address_gets_nothing_and_stops_nobody(k):
    """Устройство без адреса — не в ядро: элемент карты «пустота → счётчик»
    nft отверг бы, и учёт встал бы целиком."""
    assert rfacct.sync(None, ["awglink"], SUBS, [(3, ""), (4, "мусор"), (5, "10.8.1.5")]) is True
    assert sorted(n for n in k.counters if rfacct.is_device_counter(n)) == ["d5_up"]


def test_a_gone_device_is_removed_through_core(k):
    rfacct.sync(None, ["awglink"], SUBS, [(1, "10.8.1.2"), (2, "10.8.1.3")])
    k.count("d1_up", 10)
    assert rfacct.sync(None, ["awglink"], SUBS, [(1, "10.8.1.2")]) is True
    assert "d2_up" not in k.counters and k.counters["d1_up"] == 10
    assert "flush chain" not in k.loads[-1]


@pytest.mark.parametrize("links, pair", [(['awglink" drop; #'], ""), (["awglink"], "10.99.98.2 accept")])
def test_a_value_out_of_form_is_an_error_before_core(k, core_inproc, links, pair):
    with pytest.raises(rfacct.AcctError, match="^состав учёта: .*не по форме"):
        rfacct.sync(None, links, SUBS, [], pair)
    assert _acct_calls(core_inproc) == [] and not k.present


def test_more_devices_than_the_contract_holds_is_an_error_not_a_crash(k, core_inproc):
    devs = [(i, f"10.8.{i // 256}.{i % 256}") for i in range(1, model.ACCT_DEVICES + 2)]
    with pytest.raises(rfacct.AcctError, match="^состав учёта: "):
        rfacct.sync(None, ["awglink"], ["10.8.0.0/16"], devs)
    assert not k.present


def test_a_check_refusal_is_an_error_with_the_words_of_nft_and_loads_nothing(k):
    """`nft -c` отверг — ничего не применяется, опрос получает ошибку для
    строки «учёт не идёт»; следующий такт попробует снова."""
    k.check_fail = Done(1, "", "Error: syntax error,\n  unexpected counter\n")
    with pytest.raises(rfacct.AcctError) as e:
        rfacct.sync(None, ["awglink"], SUBS, [])
    assert str(e.value) == ("состав учёта: служба хоста отказала (failed, check) — "
                            "nft: Error: syntax error, unexpected counter")
    assert k.loads == [] and not k.present
    k.check_fail = None
    assert rfacct.sync(None, ["awglink"], SUBS, []) is True


def test_a_load_failure_is_an_error_and_is_retried(k):
    k.load_fail = Done(1, "", "Error: boom\n")
    with pytest.raises(rfacct.AcctError, match=r"служба хоста отказала \(failed, load\) — nft: Error: boom"):
        rfacct.sync(None, ["awglink"], SUBS, [])
    k.load_fail = None
    assert rfacct.sync(None, ["awglink"], SUBS, []) is True, "после отказа статика не переписана"
    assert len(k.rules) == 4


def test_nft_missing_on_the_host_says_what_to_install(k):
    k.list_fail = ApiError("unavailable", {"cmd": "nft"})
    for call in (rfacct.read, lambda: rfacct.sync(None, ["awglink"], SUBS, [])):
        with pytest.raises(rfacct.AcctError, match="nft не найден, поставь пакет nftables"):
            call()


# ── гостевой экземпляр: таблица зоны своими руками ───────────────────────────

@pytest.fixture()
def zone(monkeypatch, core_inproc):
    """Зона гостя с ядром таблицы учёта. Учёт гостя — код core над запуском
    команд зоны; до core хоста он не доходит."""
    from tests.unit._routing_zone import Zone
    z = Zone(monkeypatch)
    z.acct = AcctKernel(z.host)
    monkeypatch.setattr(rfacct, "_zone", None)            # процесс гостя только что запущен
    return z


def test_the_guest_keeps_its_table_in_the_zone_and_never_calls_core(zone, core_inproc):
    """Гость считает РФ-трафик пользователей основы сам, в ядре зоны: core хоста
    принял бы его за бота хоста, и таблица зоны легла бы в ядро хоста."""
    assert config.GUEST
    assert rfacct.read() is None
    assert rfacct.sync(None, ["awglink1"], SUBS, [(1, "10.8.1.2")]) is True
    zone.acct.count("d1_up", 700)
    st = rfacct.read()
    assert st is not None and st.counters["d1_up"] == 700 and st.rules == 4 and st.up == {"10.8.1.2": "d1_up"}
    assert rfacct.sync(st, ["awglink1"], SUBS, [(1, "10.8.1.2")]) is False
    assert len(zone.acct.loads) == 1
    assert [a for a, _ in zone.runs if a[0] == "nft"][:3] == [ACCT_LIST, ACCT_LIST, ACCT_CHECK]
    assert core_inproc.calls == [], f"гость позвал core хоста: {core_inproc.calls}"
    assert not core_inproc.acct.present and core_inproc.host.commands() == [], "таблица гостя — в ядре хоста"


def test_the_guest_tells_a_refusal_from_a_missing_table_too(zone):
    rfacct.sync(None, ["awglink1"], SUBS, [(1, "10.8.1.2")])
    zone.acct.list_fail = Done(1, "", "Error: Operation not permitted\n")
    with pytest.raises(rfacct.AcctError) as e:
        rfacct.read()
    assert str(e.value) == "таблица учёта: отказ в зоне (failed, list) — nft: Error: Operation not permitted"
    with pytest.raises(rfacct.AcctError, match="^состав учёта: отказ в зоне"):
        rfacct.sync(None, ["awglink1"], SUBS, [])


def test_a_guest_without_nft_or_with_a_hanging_one_gets_an_error(zone):
    zone.missing.add("nft")
    with pytest.raises(rfacct.AcctError, match="отказ в зоне .*nft не найден, поставь пакет nftables"):
        rfacct.read()
    zone.missing.clear()
    zone.slow.add("nft")
    with pytest.raises(rfacct.AcctError, match=r"^таблица учёта: отказ в зоне \(timeout\)"):
        rfacct.read()


def test_the_guest_checks_the_forms_itself(zone):
    """У гостя договора core на пути нет — формы проверяет сам фасад: имя линка
    из реплики не становится строкой скрипта nft."""
    with pytest.raises(rfacct.AcctError, match="не по форме"):
        rfacct.sync(None, ['awglink1" drop; #'], SUBS, [(1, "10.8.1.2")])
    assert not [a for a, _ in zone.runs if a[0] == "nft"]


# ── дельты ────────────────────────────────────────────────────────────

def test_delta_without_stored_generation_is_zero():
    """Первый запуск или старая БД из бэкапа: накопленное в ядре — не этого
    месяца, в дельту не идёт."""
    assert rfacct.delta("", "boot:42", None, 5000) == 0
    assert rfacct.delta("", "boot:42", 100, 5000) == 0


def test_delta_on_new_generation_is_the_whole_current_value():
    """Перезагрузка или flush ruleset: счётчики с нуля — всё текущее значение
    и есть прирост; разность с прежней базой дала бы скачок или минус."""
    assert rfacct.delta("boot:42", "boot2:42", 9000, 300) == 300
    assert rfacct.delta("boot:42", "boot:43", 100, 5000) == 5000, \
        "после пересоздания таблицы вычтена чужая база"


def test_delta_without_base_is_the_whole_current_value():
    """Новое устройство: счётчик родился нулём при синхронизации — всё, что
    на нём есть, накоплено после."""
    assert rfacct.delta("boot:42", "boot:42", None, 700) == 700


def test_delta_on_counter_drop_is_the_current_value():
    assert rfacct.delta("boot:42", "boot:42", 9000, 200) == 200


def test_delta_on_growth_is_the_difference():
    assert rfacct.delta("boot:42", "boot:42", 1000, 1500) == 500
    assert rfacct.delta("boot:42", "boot:42", 1500, 1500) == 0


# ── имена и числа, общие с core ──────────────────────────────────────────────

def test_the_agent_and_core_agree_on_names_and_rule_counts():
    """Имена счётчиков и число правил агент читает из ответа core: разойдутся —
    опрос не найдёт счётчик устройства (вечный ноль), а doctor будет вечно
    жёлтым «ждём N»."""
    from awgbot.core.fw import acct
    assert (rfacct.COUNTER_UP, rfacct.COUNTER_DN) == ("rf_up", "rf_dn")
    assert (rfacct.COUNTER_RFP_UP, rfacct.COUNTER_RFP_DN) == ("rfp_up", "rfp_dn")
    for dev_id in (1, 12, 4096):
        assert rfacct.counter_names(dev_id) == acct.counter_names(dev_id)
    for peer in ("", "10.99.98.2"):
        assert rfacct.rules_count(peer) == acct.rules_count(peer)
    assert rfacct.RULES == rfacct.rules_count() == 4


@pytest.mark.parametrize("name,want", [
    ("d12_up", True), ("d1_up", True),
    ("d12_dn", False), (rfacct.COUNTER_UP, False), (rfacct.COUNTER_DN, False), ("x12_up", False),
])
def test_a_device_counter_is_told_apart_by_name(name, want):
    """Счётчик устройства — пара d<ID>_up/d<ID>_dn, считаем по _up: итоговые
    rf_up/rf_dn устройствами не считаются (doctor не пишет «+2 устройства»)."""
    from awgbot.core.fw import acct
    assert rfacct.is_device_counter(name) is acct.is_device_counter(name) is want
    if want:
        assert name == rfacct.counter_names(int(name[1:-3]))[0]
