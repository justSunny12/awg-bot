"""Переезд, возврат, зона и запись резерва — модулями агента: то, на что опираются стенд,
закрытая сеть тестов и общие фикстуры, держится и после переноса.

Цена ошибки: срок, подменённый стендом на прежнем пути, не дошёл до тела — сценарии пары
идут на боевых сроках и падают по таймауту; копия срока по значению вдруг стала живой
ссылкой — на стенде возврат ждёт иначе, чем на хосте; запись DNS взяла функции пакета
провайдеров при импорте — подмена закрытой сети на пакете до неё не доходит, и тело
ходит в сеть; подмена метода на прежнем классе не видна сервисам — проба Telegram в
прогоне идёт наружу.
"""
from __future__ import annotations

import pytest

from awgbot.domain.services.reserve import inbound, inbound_back, outbound, outbound_return
from awgbot.util import dnsapi as dnsapi_pkg
from tests.lab import pairnode

pytestmark = pytest.mark.unit

# сроки, которые сжимают сценарии стенда, — (прежний путь модуля, имя)
LAB_TARGETS = [
    ("awgbot.domain.services.reserve.inbound", "TAKEN_WAIT_S"),
    ("awgbot.domain.services.reserve.inbound", "DONE_BUTTON_WAIT_S"),
    ("awgbot.domain.services.reserve.outbound", "RECORD_WAIT_S"),
    ("awgbot.domain.services.reserve.outbound", "RELEASED_WAIT_S"),
    ("awgbot.domain.services.reserve.outbound", "RELEASED_WAKE_S"),
    ("awgbot.domain.services.reserve.outbound_return", "FORCE_OFFLINE_S"),
]


@pytest.mark.parametrize("old, name", LAB_TARGETS)
def test_a_lab_constant_on_the_previous_path_reaches_the_body(monkeypatch, old, name):
    import importlib
    legacy = importlib.import_module(old)
    agent = importlib.import_module(old.replace("awgbot.domain.services.reserve", "awgbot.agent.reserve.move"))
    monkeypatch.setattr(legacy, name, getattr(legacy, name))   # откат после теста: стенд пишет без отката
    monkeypatch.setenv("LAB_FAST", "0")
    monkeypatch.setenv("LAB_CONST", f"{old}:{name}=7")
    pairnode.lab_consts()
    assert getattr(agent, name) == 7, "срок стенда не дошёл до глобала, который читает тело"


def test_the_copies_of_the_waits_stay_copies_as_before(monkeypatch):
    """Возврат и их возврат основе берут сроки переезда по значению при импорте: подмена
    срока на модуле переезда до них не доходит — так было и до переноса."""
    before = outbound.RELEASED_WAIT_S, outbound.RECORD_WAIT_S
    monkeypatch.setattr(outbound, "RELEASED_WAIT_S", 7)
    monkeypatch.setattr(outbound, "RECORD_WAIT_S", 7)
    assert (outbound_return.RELEASED_WAIT_S, outbound_return.RECORD_WAIT_S) == before
    assert inbound_back.RELEASED_WAIT_S == before[0]
    assert inbound_back.RESUME_AFTER_S == before[0] + 60


def test_the_record_bodies_call_the_provider_package_at_the_call(monkeypatch):
    """Закрытая сеть и стенд подменяют функции на пакете провайдеров: тело записи берёт
    их у пакета в момент вызова."""
    from awgbot.domain.services.reserve import dns, inbound_recwait
    assert dns.dnsapi is dnsapi_pkg
    monkeypatch.setattr(dnsapi_pkg, "read_authoritative", lambda name, timeout=0.0: ["192.0.2.10"])
    assert inbound_recwait._rec_auth("vpn.example.org", "192.0.2.10") is True
    monkeypatch.setattr(dnsapi_pkg, "read_authoritative", lambda name, timeout=0.0: ["198.51.100.1"])
    assert inbound_recwait._rec_auth("vpn.example.org", "192.0.2.10") is False


def test_a_method_patched_on_the_previous_class_is_seen_by_the_services():
    """Общая фикстура подменяет пробу Telegram на прежнем классе-примеси: сервисы её видят."""
    from awgbot.domain.services import Services
    assert outbound.ReserveOutboundMixin in Services.__mro__
    assert Services._tg_reachable is outbound.ReserveOutboundMixin._tg_reachable
    assert Services._tg_reachable(object()) is True


def test_the_static_helpers_are_called_through_the_previous_class():
    """Голые вызовы помощников прежнего класса в тестах и соседях — без экземпляра."""
    assert inbound.ReserveInboundMixin.__dict__["_word_oid"] is inbound._word_oid
    assert isinstance(inbound_back.ReserveInboundBackMixin.__dict__["_relay_host_ip"], staticmethod)
