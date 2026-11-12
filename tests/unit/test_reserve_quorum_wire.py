"""Кворум и открытие резерва модулями агента: окна в память процесса — свойства
прежнего класса, имена соседей, которые тела прежде брали импортом внутри функции,
но не вызовом (число, перечень, строка), и имя, нужное модулю при импорте.

Цена ошибки: окно, поставленное методом, а не свойством, — `self._qleader` у
соседней функции отдаёт связанный метод вместо машины, `is None` ложно, и такт
лидера падает на первом же обращении к её полям; `hasattr(self, "_qvoters")`
перестаёт заводить словарь голосующих. Число, оставленное посредником «в момент
обращения», — отказ сложения на первом шаге решения кандидата; перечень — отказ
`in`; строка — причина «кворум отключён» перестаёт совпадать с той, которую
скобки не повторяют. Ключи обфускации, не взятые при импорте модуля, — модуль
зондов не импортируется вовсе.
"""
from __future__ import annotations

import inspect
import types

import pytest

from awgbot.agent.reserve.opening import codewin, opening
from awgbot.agent.reserve.quorum import candidate, fence, inbound, leader, probes, returns, voter
from awgbot.common.quorum import members as qm
from awgbot.domain.services import Services

pytestmark = pytest.mark.unit

WINDOWS = [(candidate, "_qcand", "_rsv_qcand"), (leader, "_qleader", "_rsv_qleader"),
           (voter, "_qvoters", "_rsv_qvoters"), (inbound, "_qgwviews", "_rsv_qgwviews"),
           (returns, "_qback", "_rsv_qback")]


def _bare() -> Services:
    """Объект сервисов без базы: окнам и проверяемым функциям нужна только память процесса."""
    return object.__new__(Services)


@pytest.mark.parametrize("module,name,key", WINDOWS)
def test_a_memory_window_is_a_property_of_the_services_over_the_module_function(module, name, key):
    attr = inspect.getattr_static(Services, name)
    assert isinstance(attr, property), f"{name}: окно в память поставлено не свойством"
    assert attr.fget is getattr(module, name), f"{name}: свойство не над функцией модуля"


@pytest.mark.parametrize("module,name,key", WINDOWS)
def test_a_memory_window_reads_the_process_memory_of_the_services(module, name, key):
    svc = _bare()
    held = {"DUMMY": 1}
    svc.__dict__[key] = held
    assert getattr(svc, name) is held


def test_another_file_reads_the_leader_window_as_a_value():
    """returns.reserve_quorum_q2 берёт машину лидера окном из leader — значением, не методом."""
    svc = _bare()
    assert svc.reserve_quorum_q2() == {}
    svc.__dict__["_rsv_qleader"] = types.SimpleNamespace(q2=True, v=3, yes_count=lambda now: 2)
    assert svc.reserve_quorum_q2() == {"y": 2, "v": 3, "majority": qm.majority(2, 3)}


def test_asking_for_the_voters_window_from_another_file_makes_the_dictionary():
    """inbound и gwguest спрашивают `hasattr(self, "_qvoters")`: ответ «да» и общий словарь в памяти."""
    svc = _bare()
    assert hasattr(svc, "_qvoters")
    assert svc.__dict__["_rsv_qvoters"] == {} and svc._qvoters is svc.__dict__["_rsv_qvoters"]


def test_the_guest_flag_the_bodies_ask_with_a_default_is_on_the_services():
    """Тела спрашивают `getattr(self, "guest", False)`: у сервисов свойство есть — значение по умолчанию не берётся."""
    assert isinstance(inspect.getattr_static(Services, "guest"), property)


def test_the_values_once_imported_inside_functions_are_the_neighbours_objects():
    from awgbot.domain.notices import reserve_quorum as rq
    from awgbot.domain.services.reserve import inbound as legacy_inbound, outbound, state
    assert candidate.PKG_WAIT_S is outbound.PKG_WAIT_S and candidate.EPH_WAIT_S is outbound.EPH_WAIT_S
    assert fence.HOSTING is state.HOSTING
    assert opening.OPEN_WAIT_S is legacy_inbound.OPEN_WAIT_S
    assert codewin.OFF_PLAIN is rq.OFF_PLAIN


def test_the_opening_wait_and_the_plain_off_reason_come_out_as_before():
    from awgbot.domain.notices import reserve_quorum as rq
    from awgbot.domain.services.reserve import inbound as legacy_inbound
    assert _bare()._open_wait_s() == legacy_inbound.OPEN_WAIT_S
    assert codewin.rn_off_why([]) is rq.OFF_PLAIN
    assert codewin.rn_off_why(["DUMMY-unknown"]) is rq.OFF_PLAIN


def test_the_probes_module_takes_the_obfuscation_keys_at_import_and_the_previous_keys_module_after():
    from awgbot.util import wgkeys
    assert probes._ALLOWED_OBF == (*wgkeys.OBF_KEYS, "I1")
    assert probes.wgkeys is wgkeys, "после сборки прежнего пути — прежний модуль ключей, как до переноса"
