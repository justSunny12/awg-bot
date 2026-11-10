"""core: учёт РФ-трафика (`core/fw/acct.py`) — таблица счётчиков
`inet awg_bot_acct`: текст таблицы и разницы состава, разбор `nft -j`, чтение
(`fw.acct_get`) и постановка (`fw.acct_put`), формы параметров на проводе.

Хост — подставной (`FakeHost`), ядро таблицы — `AcctKernel` (tests/corekit.py):
текст постановки исполняется построчно одной транзакцией, как у настоящего nft
(счётчик, на который ссылается карта, не удалить; занятый адрес карты не
вставить), так что негодная разница здесь отвергается, а не «проходит».

Цена ошибки:
- текст таблицы поплыл (порядок строк, пробел) — отпечаток статики другой на
  каждом опросе, цепочка переписывается раз в пять минут; вердикт или `delete
  table` в тексте — отрезанный трафик или обнулённые показания;
- отказ nft при чтении принят за «таблицы нет» — агент считает счётчики
  обнулёнными и приписывает всё текущее значение в месяц второй раз;
- текст ушёл в ядро мимо проверки `nft -c` или после её отказа — транзакция
  падает на середине смысла, учёт стоит до ручного вмешательства;
- удаление счётчика раньше элемента карты, двойное снятие одного адреса — nft
  отвергает всю транзакцию, новые устройства не считаются;
- параметр не по форме дошёл до текста — имя линка или адрес становятся
  произвольной строкой скрипта nft, исполняемого от root.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from awgbot.common import timeouts
from awgbot.core.fw import acct as A
from awgbot.core.fw import api as fw_api
from awgbot.core.fw.acct import Acct
from awgbot.core.fw.model import (ACCT_DEVICES, ACCT_DN, ACCT_NAME, ACCT_NAMES, ACCT_RULES, ACCT_SUBNETS, ACCT_UP,
                                  HOST_IFS, AcctDevice, AcctImage)
from awgbot.core.os import gate
from awgbot.core.os.host import Done
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.proto.transport.inproc import InProc
from tests.conftest import SH
from tests.corekit import ACCT_CHECK, ACCT_LIST, NFT_LOAD, AcctKernel, FakeHost, core_over

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
T = A.TABLE                                           # "inet awg_bot_acct"
SUBS = ("10.8.1.0/24",)
PEER4 = "10.99.98.2"


def _rules(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.startswith("add rule ")]


def _lines(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.strip()]


# ── эталон текста: байт в байт с тем, что ставил прежний код агента ──────────

_HEAD = (
    "add table inet awg_bot_acct\n"
    "add set inet awg_bot_acct clients4 { type ipv4_addr; flags interval; }\n"
    "flush set inet awg_bot_acct clients4\n")
_BODY = (
    "add set inet awg_bot_acct private4 { type ipv4_addr; flags interval; }\n"
    "flush set inet awg_bot_acct private4\n"
    "add element inet awg_bot_acct private4 { 10.0.0.0/8, 100.64.0.0/10, 169.254.0.0/16, 172.16.0.0/12, 192.168.0.0/16 }\n"
    "add map inet awg_bot_acct rf_dev_up { type ipv4_addr : counter; }\n"
    "add map inet awg_bot_acct rf_dev_dn { type ipv4_addr : counter; }\n"
    "add counter inet awg_bot_acct rf_up\n"
    "add counter inet awg_bot_acct rf_dn\n"
    "add counter inet awg_bot_acct rfp_up\n"
    "add counter inet awg_bot_acct rfp_dn\n"
    "add chain inet awg_bot_acct forward { type filter hook forward priority filter + 10; policy accept; }\n"
    "flush chain inet awg_bot_acct forward\n")
GOLDEN_PAIR = (
    _HEAD + "add element inet awg_bot_acct clients4 { 10.8.1.0/24, 10.9.1.0/24 }\n" + _BODY
    + 'add rule inet awg_bot_acct forward oifname { "awglink", "awglink2", "awgpair" } ip saddr @clients4 '
      'ip daddr != @private4 counter name "rf_up"\n'
      'add rule inet awg_bot_acct forward oifname { "awglink", "awglink2", "awgpair" } ip saddr @clients4 '
      'ip daddr != @private4 counter name ip saddr map @rf_dev_up\n'
      'add rule inet awg_bot_acct forward iifname { "awglink", "awglink2", "awgpair" } ip daddr @clients4 '
      'ip saddr != @private4 counter name "rf_dn"\n'
      'add rule inet awg_bot_acct forward iifname { "awglink", "awglink2", "awgpair" } ip daddr @clients4 '
      'ip saddr != @private4 counter name ip daddr map @rf_dev_dn\n'
      'add rule inet awg_bot_acct forward iifname "awgpair" oifname { "awglink", "awglink2" } ip saddr 10.99.98.2 '
      'ip daddr != @private4 counter name "rfp_up"\n'
      'add rule inet awg_bot_acct forward iifname { "awglink", "awglink2" } oifname "awgpair" ip daddr 10.99.98.2 '
      'ip saddr != @private4 counter name "rfp_dn"\n')
GOLDEN_ONE = (
    _HEAD + "add element inet awg_bot_acct clients4 { 10.8.1.0/24 }\n" + _BODY
    + 'add rule inet awg_bot_acct forward oifname { "awglink" } ip saddr @clients4 ip daddr != @private4 '
      'counter name "rf_up"\n'
      'add rule inet awg_bot_acct forward oifname { "awglink" } ip saddr @clients4 ip daddr != @private4 '
      'counter name ip saddr map @rf_dev_up\n'
      'add rule inet awg_bot_acct forward iifname { "awglink" } ip daddr @clients4 ip saddr != @private4 '
      'counter name "rf_dn"\n'
      'add rule inet awg_bot_acct forward iifname { "awglink" } ip daddr @clients4 ip saddr != @private4 '
      'counter name ip daddr map @rf_dev_dn\n')
GOLDEN_NO_SUBNETS = _HEAD + _BODY
GOLDEN_DIFF = (
    "delete element inet awg_bot_acct rf_dev_up { 10.8.1.3 }\n"
    "delete element inet awg_bot_acct rf_dev_dn { 10.8.1.3 }\n"
    "delete counter inet awg_bot_acct d2_up\n"
    "delete counter inet awg_bot_acct d2_dn\n"
    "delete counter inet awg_bot_acct d9_up\n"
    "delete element inet awg_bot_acct rf_dev_up { 10.8.1.2 }\n"
    'add element inet awg_bot_acct rf_dev_up { 10.8.1.3 : "d1_up" }\n'
    "delete element inet awg_bot_acct rf_dev_dn { 10.8.1.2 }\n"
    'add element inet awg_bot_acct rf_dev_dn { 10.8.1.3 : "d1_dn" }\n'
    "add counter inet awg_bot_acct d3_up\n"
    "add counter inet awg_bot_acct d3_dn\n"
    'add element inet awg_bot_acct rf_dev_up { 10.8.1.2 : "d3_up" }\n'
    'add element inet awg_bot_acct rf_dev_dn { 10.8.1.2 : "d3_dn" }\n'
    "add counter inet awg_bot_acct d4_up\n"
    "add counter inet awg_bot_acct d4_dn\n"
    'add element inet awg_bot_acct rf_dev_up { 10.8.1.7 : "d4_up" }\n'
    'add element inet awg_bot_acct rf_dev_dn { 10.8.1.7 : "d4_dn" }\n')
GOLDEN_FIRST = (
    "add counter inet awg_bot_acct d12_up\n"
    "add counter inet awg_bot_acct d12_dn\n"
    'add element inet awg_bot_acct rf_dev_up { 10.8.1.5 : "d12_up" }\n'
    'add element inet awg_bot_acct rf_dev_dn { 10.8.1.5 : "d12_dn" }\n')


def test_the_table_text_is_byte_for_byte_what_the_agent_used_to_load():
    """Текст переехал в core без изменения: эталоны сняты с прежнего кода
    агента. Любая правка рендера видна здесь целиком, а не намёком."""
    assert A.render_static(["awglink", "awglink2", "awgpair"], ["10.8.1.0/24", "10.9.1.0/24"], PEER4) == GOLDEN_PAIR
    assert A.render_static(["awglink"], ["10.8.1.0/24"]) == GOLDEN_ONE
    assert A.render_static(["awglink"], []) == GOLDEN_NO_SUBNETS
    live = AcctImage(42, 4, {"rf_up": 1, "rf_dn": 2, "d1_up": 5, "d1_dn": 6, "d2_up": 7, "d2_dn": 8, "d9_up": 1},
                     {"10.8.1.2": "d1_up", "10.8.1.3": "d2_up"}, {"10.8.1.2": "d1_dn", "10.8.1.3": "d2_dn"})
    assert A.render_devices(live, [(1, "10.8.1.3"), (3, "10.8.1.2"), (4, "10.8.1.7")]) == GOLDEN_DIFF
    assert A.render_devices(None, [(12, "10.8.1.5")]) == GOLDEN_FIRST


# ── отрисовка статики ────────────────────────────────────────────────────────

def test_static_render_is_deterministic():
    """Отпечаток отрисовки решает, переписывать ли цепочку: плавающий текст
    перезаписывал бы её на каждом опросе."""
    a = A.render_static(["awglink", "awglink2"], ["10.8.1.0/24", "10.9.1.0/24"])
    b = A.render_static(["awglink", "awglink2"], ["10.8.1.0/24", "10.9.1.0/24"])
    assert a == b


def test_static_render_counts_both_client_subnets_including_migration():
    """Подсеть переезда — тоже пользователи: без неё РФ-трафик двойников в окне
    переезда прошёл бы мимо учёта. Повтор подсети в набор не идёт — nft отверг
    бы пересечение."""
    text = A.render_static(["awglink"], ["10.8.1.0/24", "10.9.1.0/24", "10.8.1.0/24"])
    assert f"add element {T} clients4 {{ 10.8.1.0/24, 10.9.1.0/24 }}" in text


def test_static_render_puts_every_link_into_all_four_rules():
    """Правила — по всем линкам: переключение активного слота не должно
    прерывать счёт."""
    rules = _rules(A.render_static(["awglink", "awglink2"], ["10.8.1.0/24"]))
    assert len(rules) == 4, rules
    for r in rules:
        assert '{ "awglink", "awglink2" }' in r, f"не все линки в правиле: {r}"
    up = [r for r in rules if " oifname " in r]
    dn = [r for r in rules if " iifname " in r]
    assert len(up) == 2 and len(dn) == 2
    assert all("ip saddr @clients4 ip daddr != @private4" in r for r in up)
    assert all("ip daddr @clients4 ip saddr != @private4" in r for r in dn)
    assert any('counter name "rf_up"' in r for r in up) and any("map @rf_dev_up" in r for r in up)
    assert any('counter name "rf_dn"' in r for r in dn) and any("map @rf_dev_dn" in r for r in dn)


def test_static_render_has_no_verdicts_and_never_deletes_the_table():
    """Таблица без вердиктов и с policy accept: ошибка в ней не может ни
    отрезать, ни открыть трафик. `delete table` обнулил бы накопленные
    счётчики на каждой перезаписи."""
    text = A.render_static(["awglink"], ["10.8.1.0/24"])
    assert "delete table" not in text
    assert "policy accept;" in text and "policy drop" not in text
    assert "priority filter + 10;" in text, "учёт после файервола — видит только пропущенное"
    for r in _rules(text):
        assert not re.search(r"\b(accept|drop|reject|return|jump|goto)\b", r), f"вердикт в правиле: {r}"
    assert f"flush chain {T} forward" in text


def test_static_render_without_links_or_subnets_has_no_rules():
    assert _rules(A.render_static([], ["10.8.1.0/24"])) == []
    assert _rules(A.render_static(["awglink"], [])) == []


def test_private_nets_match_the_gateway_setup_script():
    """Сторож: «частные» у учёта — тот же список, что PRIVATE_NETS обвязки
    шлюза. Разойдутся — одна сторона начнёт считать РФ-трафиком доступ к
    локальным подсетям (или наоборот терять его)."""
    script = (ROOT / "install" / "routing-gw-setup.sh").read_text(encoding="utf-8")
    line = next(ln for ln in script.splitlines() if ln.startswith("PRIVATE_NETS="))
    r = subprocess.run([SH, "-c", f'{line}\nprintf "%s" "$PRIVATE_NETS"'],
                       capture_output=True, text=True, check=True)
    assert sorted(r.stdout.split()) == sorted(A.PRIVATE_NETS), \
        "PRIVATE_NETS учёта разошёлся с install/routing-gw-setup.sh"
    text = A.render_static(["awglink"], ["10.8.1.0/24"])
    elem = next(ln for ln in text.splitlines() if ln.startswith(f"add element {T} private4"))
    assert sorted(re.findall(r"[\d.]+/\d+", elem)) == sorted(A.PRIVATE_NETS)


def test_the_expected_rule_count_is_what_the_static_part_writes():
    """Число правил, которого постановка ждёт в цепочке: меньше или больше, чем
    пишет render_static, — и таблица переписывалась бы на каждом опросе, а
    `awg-bot doctor` вечно жёлтый «ждём N»."""
    assert len(_rules(A.render_static(["awglink"], ["10.8.1.0/24"]))) == ACCT_RULES == A.rules_count()
    assert len(_rules(A.render_static(["awglink", "awglink2"], ["10.8.1.0/24"]))) == ACCT_RULES
    assert len(_rules(A.render_static(["awglink", "awgpair"], ["10.8.1.0/24"], PEER4))) == A.rules_count(PEER4) == 6


# ── дифф состава: счётчики и карты ───────────────────────────────────────────

def _state(devs: dict[int, str], bytes_: int = 0, rules: int = 4) -> AcctImage:
    """Ядро, в котором уже есть счётчики и элементы карт этих устройств."""
    counters = {ACCT_UP: bytes_, ACCT_DN: bytes_}
    up: dict[str, str] = {}
    dn: dict[str, str] = {}
    for dev_id, addr in devs.items():
        u, d = A.counter_names(dev_id)
        counters[u] = counters[d] = bytes_
        up[addr], dn[addr] = u, d
    return AcctImage(7, rules, counters, up, dn)


def test_new_device_gets_two_counters_and_an_element_in_each_map():
    lines = _lines(A.render_devices(_state({}), [(12, "10.8.1.5")]))
    assert f"add counter {T} d12_up" in lines and f"add counter {T} d12_dn" in lines
    assert f'add element {T} rf_dev_up {{ 10.8.1.5 : "d12_up" }}' in lines
    assert f'add element {T} rf_dev_dn {{ 10.8.1.5 : "d12_dn" }}' in lines
    assert lines.index(f"add counter {T} d12_up") < lines.index(f'add element {T} rf_dev_up {{ 10.8.1.5 : "d12_up" }}'), \
        "элемент карты раньше счётчика, на который он ссылается"
    assert not any(ln.startswith("delete ") for ln in lines)


def test_gone_device_drops_elements_before_counters():
    """Карта ссылается на счётчик — удалить счётчик раньше элемента nft не даст,
    и транзакция откатится целиком. Итоговая пара rf_up/rf_dn не трогается:
    её удаление обнулило бы итог сервера."""
    lines = _lines(A.render_devices(_state({12: "10.8.1.5"}), []))
    assert lines == [
        f"delete element {T} rf_dev_up {{ 10.8.1.5 }}",
        f"delete element {T} rf_dev_dn {{ 10.8.1.5 }}",
        f"delete counter {T} d12_up",
        f"delete counter {T} d12_dn",
    ]


def test_orphan_counter_without_map_element_is_removed():
    """След ушедшего устройства — только счётчик (элемента нет): его всё равно
    снимаем, иначе объекты копятся в ядре годами."""
    st = _state({})
    st.counters["d9_up"] = 5
    st.counters["d9_dn"] = 5
    assert _lines(A.render_devices(st, [])) == [f"delete counter {T} d9_up", f"delete counter {T} d9_dn"]


def test_address_passed_from_removed_device_to_new_one_is_reinserted_once():
    """Аллокатор отдаёт адрес удалённого устройства новому. Элемент карты
    должен перейти к новому счётчику, а `delete element` на один адрес — ровно
    один: второй nft отвергнет (элемента уже нет), и не применится ничего."""
    lines = _lines(A.render_devices(_state({12: "10.8.1.5"}), [(13, "10.8.1.5")]))
    for m in ("rf_dev_up", "rf_dev_dn"):
        dels = [ln for ln in lines if ln == f"delete element {T} {m} {{ 10.8.1.5 }}"]
        assert len(dels) == 1, f"delete element в {m}: {len(dels)} раз\n" + "\n".join(lines)
    assert f"delete counter {T} d12_up" in lines and f"delete counter {T} d12_dn" in lines
    add_up = f'add element {T} rf_dev_up {{ 10.8.1.5 : "d13_up" }}'
    add_dn = f'add element {T} rf_dev_dn {{ 10.8.1.5 : "d13_dn" }}'
    assert add_up in lines and add_dn in lines
    assert lines.index(f"delete element {T} rf_dev_up {{ 10.8.1.5 }}") < lines.index(add_up)
    assert lines.index(f"delete element {T} rf_dev_up {{ 10.8.1.5 }}") < lines.index(f"delete counter {T} d12_up")
    assert lines.index(f"add counter {T} d13_up") < lines.index(add_up)


def test_address_changed_on_the_same_device_is_reinserted_without_new_counters():
    """Смена адреса у живого устройства: элемент переезжает, счётчик тот же —
    накопленное не теряется."""
    lines = _lines(A.render_devices(_state({12: "10.8.1.5"}), [(12, "10.8.1.7")]))
    assert lines == [
        f"delete element {T} rf_dev_up {{ 10.8.1.5 }}",
        f'add element {T} rf_dev_up {{ 10.8.1.7 : "d12_up" }}',
        f"delete element {T} rf_dev_dn {{ 10.8.1.5 }}",
        f'add element {T} rf_dev_dn {{ 10.8.1.7 : "d12_dn" }}',
    ]


def test_two_devices_swapping_addresses_delete_each_element_once():
    """Обмен адресами двух живых устройств: каждый адрес снимается один раз и
    вставляется с новым именем."""
    lines = _lines(A.render_devices(_state({1: "10.8.1.2", 2: "10.8.1.3"}), [(1, "10.8.1.3"), (2, "10.8.1.2")]))
    dels = [ln for ln in lines if ln.startswith("delete element")]
    assert len(dels) == len(set(dels)) == 4, "\n".join(lines)
    assert f'add element {T} rf_dev_up {{ 10.8.1.3 : "d1_up" }}' in lines
    assert f'add element {T} rf_dev_up {{ 10.8.1.2 : "d2_up" }}' in lines
    assert not any(ln.startswith(("add counter", "delete counter")) for ln in lines)


def test_nothing_changed_gives_an_empty_script():
    assert A.render_devices(_state({12: "10.8.1.5", 13: "10.8.1.6"}), [(12, "10.8.1.5"), (13, "10.8.1.6")]) == ""


def test_no_state_means_everything_is_created():
    """Таблицы нет (первый запуск, flush ruleset) — всё рождается заново."""
    text = A.render_devices(None, [(1, "10.8.1.2")])
    assert f"add counter {T} d1_up" in text and "delete" not in text


# ── разбор nft -j ────────────────────────────────────────────────────────────

SAMPLE = {"nftables": [
    {"metainfo": {"version": "1.0.2", "release_name": "Lester Gooch", "json_schema_version": 1}},
    {"table": {"family": "inet", "name": "awg_bot_acct", "handle": 42}},
    {"set": {"family": "inet", "name": "clients4", "table": "awg_bot_acct", "type": "ipv4_addr",
             "handle": 2, "flags": ["interval"],
             "elem": [{"prefix": {"addr": "10.8.1.0", "len": 24}}]}},
    {"map": {"family": "inet", "name": "rf_dev_up", "table": "awg_bot_acct", "type": "ipv4_addr",
             "handle": 4, "map": "counter", "elem": [["10.8.1.5", "d12_up"], ["10.8.1.6", "d13_up"]]}},
    {"map": {"family": "inet", "name": "rf_dev_dn", "table": "awg_bot_acct", "type": "ipv4_addr",
             "handle": 5, "map": "counter", "elem": [["10.8.1.5", "d12_dn"], ["10.8.1.6", "d13_dn"]]}},
    {"counter": {"family": "inet", "name": "rf_up", "table": "awg_bot_acct", "handle": 6,
                 "packets": 10, "bytes": 1500}},
    {"counter": {"family": "inet", "name": "rf_dn", "table": "awg_bot_acct", "handle": 7,
                 "packets": 20, "bytes": 30000}},
    {"counter": {"family": "inet", "name": "d12_up", "table": "awg_bot_acct", "handle": 8,
                 "packets": 3, "bytes": 900}},
    {"counter": {"family": "inet", "name": "d12_dn", "table": "awg_bot_acct", "handle": 9,
                 "packets": 4, "bytes": 20000}},
    {"counter": {"family": "inet", "name": "d13_up", "table": "awg_bot_acct", "handle": 10,
                 "packets": 0, "bytes": 0}},
    {"counter": {"family": "inet", "name": "d13_dn", "table": "awg_bot_acct", "handle": 11,
                 "packets": 0, "bytes": 0}},
    {"chain": {"family": "inet", "table": "awg_bot_acct", "name": "forward", "handle": 12,
               "type": "filter", "hook": "forward", "prio": 10, "policy": "accept"}},
] + [{"rule": {"family": "inet", "table": "awg_bot_acct", "chain": "forward", "handle": 13 + i,
               "expr": []}} for i in range(4)] + [
    # чужая таблица с одноимёнными объектами — не наша
    {"table": {"family": "inet", "name": "awg_bot_guard", "handle": 3}},
    {"counter": {"family": "inet", "name": "rf_up", "table": "awg_bot_guard", "handle": 1,
                 "packets": 1, "bytes": 999999}},
]}


def test_parse_reads_handle_counters_map_elements_and_rules():
    st = A.parse(SAMPLE)
    assert st is not None
    assert st.handle == 42, "handle — половина поколения; ошибка тут — скачок или потеря"
    assert st.counters == {"rf_up": 1500, "rf_dn": 30000, "d12_up": 900, "d12_dn": 20000,
                           "d13_up": 0, "d13_dn": 0}, "подмешан счётчик чужой таблицы или потерян свой"
    assert st.up == {"10.8.1.5": "d12_up", "10.8.1.6": "d13_up"}
    assert st.dn == {"10.8.1.5": "d12_dn", "10.8.1.6": "d13_dn"}
    assert st.rules == 4


def test_parse_reads_the_newer_element_form_too():
    """nft новее печатает элемент карты объектом `{"elem": {"val": …, "val_obj"…}}`."""
    doc = {"nftables": [{"table": {"family": "inet", "name": "awg_bot_acct", "handle": 1}},
                        {"map": {"name": "rf_dev_up", "table": "awg_bot_acct",
                                 "elem": [{"elem": {"val": "10.8.1.5", "obj": "d12_up"}}]}}]}
    st = A.parse(doc)
    assert st is not None and st.up == {"10.8.1.5": "d12_up"}


def test_parsed_state_needs_no_further_sync():
    """Разобранное ядро с тем же составом — дифф пуст: разбор и отрисовка
    говорят на одном языке имён и адресов."""
    assert A.render_devices(A.parse(SAMPLE), [(12, "10.8.1.5"), (13, "10.8.1.6")]) == ""


def test_parse_without_our_table_is_none():
    doc = {"nftables": [{"metainfo": {"version": "1.0.2"}},
                        {"table": {"family": "inet", "name": "awg_bot_guard", "handle": 3}}]}
    assert A.parse(doc) is None
    assert A.parse({}) is None and A.parse([]) is None


def test_a_foreign_counter_with_an_overlong_name_stays_out_of_the_answer():
    """Счётчик с именем длиннее предела провода завели руками: ответ из-за него
    не должен упасть на кодеке (учёт встал бы целиком) — он просто не наш."""
    long_name = "d" + "9" * ACCT_NAME + "_up"
    doc = {"nftables": [*SAMPLE["nftables"],
                        {"counter": {"name": long_name, "table": "awg_bot_acct", "bytes": 5}}]}
    st = A.parse(doc)
    assert st is not None and long_name not in st.counters and len(st.counters) == 6


# ── модуль над подставным ядром ──────────────────────────────────────────────

class _M:
    """Учёт над подставным хостом и ядром таблицы. `restart()` — новый процесс
    core над тем же ядром: отпечаток статики в памяти пуст."""

    def __init__(self):
        self.host = FakeHost()
        self.kernel = AcctKernel(self.host)
        self.acct = Acct(self.host)

    def restart(self):
        self.acct = Acct(self.host)

    def put(self, links=("awglink",), devs=((1, "10.8.1.2"),), pair=None, subs=SUBS):
        return self.acct.put(tuple(links), tuple(subs), pair, tuple(AcctDevice(i, a) for i, a in devs))

    def writes(self):
        return [c for c in self.host.commands() if c != ACCT_LIST]


@pytest.fixture()
def m():
    return _M()


# ── чтение ───────────────────────────────────────────────────────────────────

def test_get_reads_the_table_from_the_kernel(m):
    m.host.on(ACCT_LIST, Done(0, json.dumps(SAMPLE), ""))
    st = m.acct.get()
    assert st == AcctImage(42, 4, {"rf_up": 1500, "rf_dn": 30000, "d12_up": 900, "d12_dn": 20000, "d13_up": 0,
                                   "d13_dn": 0},
                           {"10.8.1.5": "d12_up", "10.8.1.6": "d13_up"}, {"10.8.1.5": "d12_dn", "10.8.1.6": "d13_dn"})
    assert m.host.commands() == [ACCT_LIST]


@pytest.mark.parametrize("err", ["Error: No such file or directory\nlist table inet awg_bot_acct\n",
                                 "Error: Could not process rule: Table 'awg_bot_acct' does not exist\n"])
def test_get_of_a_missing_table_is_none_not_a_refusal(m, err):
    """Таблицы нет (первый запуск, flush ruleset) — это не «учёт не идёт»:
    постановка её создаст."""
    m.host.on(ACCT_LIST, Done(1, "", err))
    assert m.acct.get() is None


def test_get_refused_by_the_program_is_a_refusal_not_a_missing_table(m):
    """«Не узнать» — не «нет»: по «нет» агент счёл бы счётчики обнулёнными и
    приписал всё текущее значение в месяц ещё раз."""
    m.host.on(ACCT_LIST, Done(1, "", "Error: Operation not permitted\n"))
    with pytest.raises(ApiError) as e:
        m.acct.get()
    assert (e.value.name, e.value.data["cmd"], e.value.data["why"], e.value.data["code"]) == ("failed", "nft", "list", 1)
    assert "Operation not permitted" in e.value.data["tail"]


@pytest.mark.parametrize("out", ["{not json", "[]", "{}", '{"nftables": []}',
                                 '{"nftables": [{"table": {"name": "awg_bot_acct", "handle": "x"}}]}',
                                 '{"nftables": [{"table": {"name": "awg_bot_acct"}}, '
                                 '{"counter": {"table": "awg_bot_acct", "name": "rf_up", "bytes": "много"}}]}'])
def test_get_of_an_answer_out_of_form_is_a_refusal(m, out):
    """Код 0, а ответ не разобрать или таблицы в нём нет — тоже «не узнать»."""
    m.host.on(ACCT_LIST, Done(0, out, ""))
    with pytest.raises(ApiError) as e:
        m.acct.get()
    assert (e.value.name, e.value.data) == ("failed", {"cmd": "nft", "why": "output"})


def test_get_without_nft_and_past_its_term_keeps_the_host_refusal(m):
    for refusal in (ApiError("unavailable", {"cmd": "nft"}), ApiError("failed", {"cmd": "nft", "why": "timeout"})):
        m.host.on(ACCT_LIST, refusal)
        with pytest.raises(ApiError) as e:
            m.acct.get()
        assert e.value is refusal


def test_get_of_a_table_beyond_the_wire_limit_is_a_limit_refusal(m):
    """Ответ, который не уложится в договор, — отказ с причиной, а не падение кодека."""
    items = [{"table": {"name": "awg_bot_acct", "handle": 1}},
             *({"counter": {"table": "awg_bot_acct", "name": f"x{i}", "bytes": 0}} for i in range(ACCT_NAMES + 1))]
    m.host.on(ACCT_LIST, Done(0, json.dumps({"nftables": items}), ""))
    with pytest.raises(ApiError) as e:
        m.acct.get()
    assert (e.value.name, e.value.data) == ("limit", {"why": "counters", "max": ACCT_NAMES})


def test_the_read_fits_its_class_and_the_put_fits_what_the_gate_leaves(m):
    """Срок программы меньше класса операции — отказ успевает уйти ответом;
    постановка — чтение, проверка и загрузка в том, что осталось от ожидания замка."""
    m.put()
    by_cmd = {e.argv: e.timeout for e in m.host.events if e.kind == "run"}
    assert by_cmd[ACCT_LIST] == A.READ_S < time_ms(fw_api.Api.acct_get) / 1000 == timeouts.LOCAL_READ
    assert by_cmd[ACCT_CHECK] == by_cmd[NFT_LOAD] == A.APPLY_S
    assert A.READ_S + 2 * A.APPLY_S < time_ms(fw_api.Api.acct_put) / 1000 - gate.APPLY


# ── постановка ───────────────────────────────────────────────────────────────

def test_put_without_links_does_not_touch_nft(m):
    """Нет ни одного линка — учёта нет: ни таблицы, ни вызовов nft."""
    assert m.put(links=()) is False
    assert m.host.commands() == []


def test_put_creates_the_table_when_absent_and_checks_before_loading(m):
    assert m.put() is True
    assert m.host.commands() == [ACCT_LIST, ACCT_CHECK, NFT_LOAD], "без проверки nft -c"
    script = m.kernel.loads[0]
    assert m.kernel.checks == [script], "проверен не тот текст, что поставлен"
    assert script == GOLDEN_ONE + A.render_devices(None, [(1, "10.8.1.2")])
    assert m.kernel.present and len(m.kernel.rules) == 4
    assert m.kernel.maps == {"rf_dev_up": {"10.8.1.2": "d1_up"}, "rf_dev_dn": {"10.8.1.2": "d1_dn"}}
    assert m.kernel.sets["clients4"] == ["10.8.1.0/24"]


def test_put_of_the_same_composition_writes_nothing(m):
    """При неизменном составе — одно чтение и ни одной записи: иначе каждый
    опрос рвал бы цепочку."""
    m.put()
    n = len(m.writes())
    assert m.put() is False
    assert len(m.writes()) == n, "без изменений nft вызван на запись снова"


def test_after_a_restart_the_static_is_rewritten_once_and_the_readings_survive(m):
    """После старта процесса — одна перезапись цепочки (отпечаток в памяти
    пуст), счётчики существующих устройств не пересоздаются; дальше тишина."""
    m.put()
    m.kernel.count("d1_up", 7000)
    m.kernel.count("rf_up", 9000)
    handle = m.kernel.handle
    m.restart()
    assert m.put() is True
    again = m.kernel.loads[-1]
    assert "flush chain" in again and "add counter inet awg_bot_acct d1_up" not in again, \
        "счётчик существующего устройства пересоздан"
    assert "delete" not in again
    assert (m.kernel.counters["d1_up"], m.kernel.counters["rf_up"], m.kernel.handle) == (7000, 9000, handle)
    n = len(m.writes())
    assert m.put() is False and len(m.writes()) == n


def test_a_link_change_rewrites_the_chain_but_keeps_the_counters(m):
    """Добавили слот — цепочка переписывается с новым линком; счётчики
    устройств не удаляются и не пересоздаются (показания целы)."""
    m.put()
    m.kernel.count("d1_dn", 500)
    assert m.put(links=("awglink", "awglink2")) is True
    script = m.kernel.loads[-1]
    assert f"flush chain {T} forward" in script
    assert all('{ "awglink", "awglink2" }' in r for r in _rules(script)) and len(_rules(script)) == 4
    assert "delete" not in script and "d1_up" not in script and "d1_dn" not in script
    assert m.kernel.counters["d1_dn"] == 500 and len(m.kernel.rules) == 4


def test_the_static_is_rewritten_when_rules_are_missing(m):
    """Цепочку кто-то вычистил (правил не 4) — отпечаток тот же, но статика
    переписывается."""
    m.put()
    m.kernel.rules.clear()
    assert m.put() is True
    assert len(_rules(m.kernel.loads[-1])) == 4 == len(m.kernel.rules)


def test_only_devices_changed_sends_only_the_diff(m):
    m.put()
    assert m.put(devs=((1, "10.8.1.2"), (2, "10.8.1.3"))) is True
    script = m.kernel.loads[-1]
    assert "flush chain" not in script and "add table" not in script
    assert script == A.render_devices(_state({1: "10.8.1.2"}), [(1, "10.8.1.2"), (2, "10.8.1.3")])
    assert set(m.kernel.counters) >= {"d2_up", "d2_dn"}


def test_gone_and_moved_devices_pass_the_kernel_as_one_transaction(m):
    """Ушедшее устройство, переход адреса к новому и смена адреса у живого —
    одной постановкой; подставное ядро отвергло бы удаление счётчика под
    элементом карты и повторное снятие адреса, как настоящее."""
    m.put(devs=((1, "10.8.1.2"), (2, "10.8.1.3"), (3, "10.8.1.4")))
    assert m.put(devs=((2, "10.8.1.9"), (4, "10.8.1.2"))) is True
    assert m.kernel.maps["rf_dev_up"] == {"10.8.1.9": "d2_up", "10.8.1.2": "d4_up"}
    assert m.kernel.maps["rf_dev_dn"] == {"10.8.1.9": "d2_dn", "10.8.1.2": "d4_dn"}
    assert sorted(m.kernel.counters) == ["d2_dn", "d2_up", "d4_dn", "d4_up", "rf_dn", "rf_up", "rfp_dn", "rfp_up"]
    assert m.put(devs=((2, "10.8.1.9"), (4, "10.8.1.2"))) is False


def test_a_check_refusal_loads_nothing_and_the_table_stays(m):
    """`nft -c` отверг — в ядро не идёт ничего, таблица прежняя; отпечаток не
    запоминается, следующая постановка пробует тот же текст снова."""
    m.put()
    before = (list(m.kernel.rules), dict(m.kernel.counters), len(m.kernel.loads))
    m.kernel.check_fail = Done(1, "", "Error: syntax error, unexpected counter\n")
    with pytest.raises(ApiError) as e:
        m.put(links=("awglink", "awglink2"), devs=((1, "10.8.1.2"), (2, "10.8.1.3")))
    assert (e.value.name, e.value.data["cmd"], e.value.data["why"]) == ("failed", "nft", "check")
    assert "syntax error" in e.value.data["tail"]
    assert NFT_LOAD not in m.host.commands()[-2:], "после отказа проверки текст ушёл в ядро"
    assert (list(m.kernel.rules), dict(m.kernel.counters), len(m.kernel.loads)) == before
    m.kernel.check_fail = None
    assert m.put(links=("awglink", "awglink2"), devs=((1, "10.8.1.2"), (2, "10.8.1.3"))) is True
    assert "flush chain" in m.kernel.loads[-1] and "d2_up" in m.kernel.loads[-1]


def test_a_check_refusal_on_a_missing_table_leaves_it_missing(m):
    m.kernel.check_fail = Done(1, "", "Error: boom\n")
    with pytest.raises(ApiError):
        m.put()
    assert not m.kernel.present and m.kernel.loads == [] and m.host.commands() == [ACCT_LIST, ACCT_CHECK]


def test_a_load_failure_is_a_refusal_and_the_next_put_writes_the_static_again(m):
    m.kernel.load_fail = Done(1, "", "Error: Could not process rule: Operation not supported\n")
    with pytest.raises(ApiError) as e:
        m.put()
    assert (e.value.name, e.value.data["why"], e.value.data["code"]) == ("failed", "load", 1)
    m.kernel.load_fail = None
    assert m.put() is True, "после отказа статика не переписана"
    assert "add rule" in m.kernel.loads[-1]


def test_put_does_not_write_blind_when_the_table_cannot_be_read(m):
    """Чтение отказало — состав в ядре неизвестен: писать разницу вслепую
    поверх живой таблицы нельзя."""
    m.put()
    n = len(m.writes())
    m.kernel.list_fail = Done(1, "", "Error: Operation not permitted\n")
    with pytest.raises(ApiError) as e:
        m.put(devs=())
    assert e.value.data["why"] == "list" and len(m.writes()) == n


def test_with_a_pair_the_transit_rules_are_put_and_six_rules_are_quiet(m):
    """Пара появилась — статика с двумя правилами транзита; при шести правилах
    и паре — тишина; четыре (цепочку переписали без пары) — статика заново."""
    m.put()
    assert m.put(links=("awglink", "awgpair"), pair=PEER4) is True
    assert len(m.kernel.rules) == 6 and "rfp_up" in m.kernel.rules[-2] and "rfp_dn" in m.kernel.rules[-1]
    n = len(m.writes())
    assert m.put(links=("awglink", "awgpair"), pair=PEER4) is False
    assert len(m.writes()) == n, "при шести правилах и паре nft зовётся на запись на каждом опросе"
    del m.kernel.rules[4:]
    assert m.put(links=("awglink", "awgpair"), pair=PEER4) is True
    assert len(m.kernel.rules) == 6


# ── договор и провод ─────────────────────────────────────────────────────────

def test_the_operations_are_a_read_and_an_act_of_the_fw_group():
    ops = ops_of(fw_api.Api, "fw")
    assert kind_of(ops["acct_get"]) == "read" and time_ms(ops["acct_get"]) == timeouts.CLASS_MS["read"]
    assert kind_of(ops["acct_put"]) == "act" and time_ms(ops["acct_put"]) == timeouts.CLASS_MS["apply"]


class _Wire:
    def __init__(self):
        self.host = FakeHost()
        self.kernel = AcctKernel(self.host)
        link = InProc(core_over(self.host).dispatcher, client="agent", part="agent", via="core")
        link.hello()
        self.api = remote(fw_api.Api, "fw", link)


@pytest.fixture()
def wire():
    return _Wire()


def test_the_table_goes_over_the_wire_both_ways(wire):
    assert wire.api.acct_get() is None
    assert wire.api.acct_put(("awglink", "awgpair"), SUBS, PEER4, (AcctDevice(1, "10.8.1.2"),)) is True
    wire.kernel.count("d1_up", 123)
    st = wire.api.acct_get()
    assert isinstance(st, AcctImage) and st.rules == 6 and st.handle == wire.kernel.handle
    assert st.counters == {"rf_up": 0, "rf_dn": 0, "rfp_up": 0, "rfp_dn": 0, "d1_up": 123, "d1_dn": 0}
    assert st.up == {"10.8.1.2": "d1_up"} and st.dn == {"10.8.1.2": "d1_dn"}
    assert wire.api.acct_put(("awglink", "awgpair"), SUBS, PEER4, (AcctDevice(1, "10.8.1.2"),)) is False
    assert wire.api.acct_put((), SUBS, None, ()) is False


def test_a_refusal_of_the_program_reaches_the_caller_as_a_refusal(wire):
    wire.kernel.list_fail = Done(1, "", "Error: Operation not permitted\n")
    with pytest.raises(RemoteError) as e:
        wire.api.acct_get()
    assert (e.value.name, e.value.data["why"]) == ("failed", "list")


@pytest.mark.parametrize("links, subnets, pair, devices", [
    (('awglink" drop; #',), SUBS, None, ()),                               # имя линка — не строка скрипта
    (("awglink",) * (HOST_IFS + 1), SUBS, None, ()),
    (("awglink",), ("10.8.1.5/24",), None, ()),                            # сеть с битами хоста
    (("awglink",), ("10.8.1.0/24; flush ruleset",), None, ()),
    (("awglink",), ("10.8.1.0/24",) * (ACCT_SUBNETS + 1), None, ()),
    (("awglink",), SUBS, "10.99.98.2 accept", ()),
    (("awglink",), SUBS, "", ()),
    (("awglink",), SUBS, None, (AcctDevice(0, "10.8.1.2"),)),
    (("awglink",), SUBS, None, (AcctDevice(-5, "10.8.1.2"),)),
    (("awglink",), SUBS, None, (AcctDevice(1, "10.8.1.2/32"),)),
    (("awglink",), SUBS, None, (AcctDevice(1, "мусор"),)),
    (("awglink",), SUBS, None, tuple(AcctDevice(i, "10.8.1.2") for i in range(1, ACCT_DEVICES + 2))),
])
def test_parameters_out_of_form_never_reach_the_host(wire, links, subnets, pair, devices):
    """Формы и пределы параметров держит договор: заглушка отказывает до
    отправки, и до текста скрипта nft значение не доходит."""
    with pytest.raises(ValueError):
        wire.api.acct_put(links, subnets, pair, devices)
    assert wire.host.commands() == []


def test_the_limit_of_devices_itself_fits_the_wire(wire):
    """Наибольший договорной состав проходит провод туда и обратно: предел
    устройств не обещает больше, чем несёт строка ответа."""
    devs = tuple(AcctDevice(i, f"10.{8 + i // 65536}.{i // 256 % 256}.{i % 256}") for i in range(1, ACCT_DEVICES + 1))
    assert wire.api.acct_put(("awglink",), ("10.8.0.0/13",), None, devs) is True
    st = wire.api.acct_get()
    assert st is not None and len(st.up) == len(st.dn) == ACCT_DEVICES and len(st.counters) == 2 * ACCT_DEVICES + 4
