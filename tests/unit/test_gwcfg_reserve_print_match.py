"""Отпечаток раздела reserve у агента шлюза после применения равен отпечатку
сервера: тот же раздел, прошедший проверку (`gwcfg.check_reserve`) и лёгший в
reserve.json (`reserve_apply`), агент считает теми же полями, что и сервер, —
с именем второго сервера (`peer_name`).

Прежде агент имя хранил, но в отпечаток не клал, а сервер клал: отпечатки не
сходились никогда, и карточка шлюза держала «🟡 Конфигурация на шлюзе
расходится с выданной (1 пункт: постоянный линк к резерву и доля ключа
переезда) — … применятся сами» при документе, который шлюз уже применил. Агент
4.2.0 так и считает — сервер принимает его отпечаток без имени за совпадение
(tests/integration/test_gwcfg_reserve_print_v420.py).

Цена ошибки: вечная жёлтая строка в карточке каждого шлюза пары — к ней
привыкают и пропускают настоящее расхождение.
"""
from __future__ import annotations

import pytest

from awgbot.domain import gwcfg

from tests.unit.test_gw_reserve_agent import PRIMARY_IP, RECORD, RESERVE_IP, _conf, gw, host

pytestmark = pytest.mark.unit
__all__ = ["gw", "host"]


def server_section(conf: str, **over) -> dict:
    """Раздел reserve, каким его собирает сервер (reserve/gwside: gwcfg_reserve)."""
    sec = {"self": PRIMARY_IP, "name": "Alpha", "peer_name": "Beta", "slot": 1, "state": "idle", "move": 3,
           "record": RECORD, "peer_host": RESERVE_IP, "chan": 8791, "tg": True, "link": {"conf": conf}}
    sec.update(over)
    return sec


@pytest.mark.parametrize("over", [{}, {"tg": False}, {"state": "away", "move": 4}, {"chan": 0}])
def test_the_agent_print_after_apply_equals_the_server_print(gw, host, over):
    sec = server_section(_conf(), **over)
    gw.reserve_apply(gwcfg.check_reserve(sec))
    assert gw.reserve_print() == gwcfg.reserve_print(sec), "отпечаток раздела у шлюза не сходится с серверным"


def test_a_new_peer_name_changes_the_agent_print_as_it_changes_the_server_one(gw, host):
    conf = _conf()
    gw.reserve_apply(gwcfg.check_reserve(server_section(conf)))
    before = gw.reserve_print()
    sec = server_section(conf, peer_name="Gamma")
    gw.reserve_apply(gwcfg.check_reserve(sec))
    assert gw.reserve_print() != before and gw.reserve_print() == gwcfg.reserve_print(sec)
