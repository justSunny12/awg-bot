"""Проверка главного правила маркировки РФ-доступа (infra/routing/marking
`_rule_present`, `routing.rule_present()`): «стоит» — только правило ядра с
нашей меткой ПОД НАШЕЙ МАСКОЙ и нашей таблицей. Сверяет core по выводу
`ip -j rule` (поля `fwmark`/`fwmask`/`table`), а не подстроками по тексту.

Цена ошибки: при ≥ 4 слотах метка слота (0x10…) содержит «0x1», а правило
зоны или транзита (таблица 100, 1001…) — «lookup 100»; удалённое главное
правило считалось стоящим, такт его не восстанавливал — трафик пользователей
к российским сервисам шёл мимо шлюза. Правило «0x1» без маски требует
точного равенства метки: чужой бит в fwmark (tc, сторонний файервол) уводит
трафик мимо таблицы — и его тоже нельзя принимать за наше.

Ядро — то, что стоит за core в тестах хоста (`core_inproc.route`): правило
ставится настоящей правкой, потом ядро «правят руками».
"""
from __future__ import annotations

import pytest

from awgbot.common import config
from awgbot.infra import routing
from awgbot.infra.routing import marking, slots

pytestmark = pytest.mark.unit

MARK = f"0x{config.ROUTING_FWMARK:x}"
TABLE = str(config.ROUTING_TABLE)


@pytest.fixture
def kernel(monkeypatch, core_inproc):
    """Правило фичи поставлено через core; дальше ядро — в руках теста."""
    monkeypatch.setattr(config, "GUEST", False)
    marking.ensure_rule()
    assert marking._rule_present() is True
    return core_inproc.route


def _only(kernel, *rules):
    kernel.ip_rules[:] = [{"priority": 0, "src": "all", "table": "local"}, *rules,
                          {"priority": 32766, "src": "all", "table": "main"}]


def test_other_rules_with_lookalike_mark_and_table_are_not_ours(kernel):
    s4 = f"0x{slots.slot_mark(4):x}"
    _only(kernel,
          {"priority": 150, "src": "all", "iif": "awggr-h", "table": TABLE},
          {"priority": 151, "src": "all", "fwmark": "0x10", "table": TABLE + "1"},
          {"priority": 32765, "src": "all", "fwmark": s4, "fwmask": s4, "table": str(slots.slot_table(4))})
    assert marking._rule_present() is False
    assert routing.rule_present() is False


@pytest.mark.parametrize("rule", [
    {"fwmark": MARK, "fwmask": MARK},              # iproute2 6.x: метка и маска отдельно
    {"fwmark": f"{MARK}/{MARK}"},                  # прежняя форма одной строкой
], ids=["split-fields", "legacy-string"])
def test_main_rule_found(kernel, rule):
    _only(kernel, {"priority": 32764, "src": "all", **rule, "table": TABLE})
    assert marking._rule_present() is True


@pytest.mark.parametrize("rule", [
    pytest.param({"fwmark": MARK}, id="no-mask"),
    pytest.param({"fwmark": MARK, "fwmask": "0xff"}, id="foreign-mask"),
    pytest.param({"fwmark": MARK, "fwmask": MARK, "table": TABLE + "0"}, id="lookup-1000"),
    pytest.param({"fwmark": MARK, "fwmask": MARK, "table": TABLE + "1"}, id="lookup-1001"),
    pytest.param({"fwmark": "0x10", "fwmask": "0x10"}, id="slot-mark-0x10"),
])
def test_foreign_mask_or_table_is_not_ours(kernel, rule):
    _only(kernel, {"priority": 32764, "src": "all", "table": TABLE, **rule})
    assert marking._rule_present() is False


def test_a_rule_without_the_mask_is_not_taken_for_ours_and_the_tick_puts_ours_back(kernel, core_inproc):
    """Стоит только «0x1 без маски»: правило фичи не стоит, такт core ставит
    наше рядом, чужое не трогает."""
    foreign = {"priority": 32764, "src": "all", "fwmark": MARK, "table": TABLE}
    _only(kernel, foreign)
    assert marking._rule_present() is False
    core_inproc.core.check()
    assert foreign in kernel.ip_rules, "такт снял чужое правило"
    assert (f"{MARK}/{MARK}", TABLE) in kernel.rule_lines(), kernel.ip_rules
    assert marking._rule_present() is True
