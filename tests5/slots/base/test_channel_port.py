"""Настроенный порт канала конфигурации (`channel_port`) — резерву: гостевой экземпляр слушает его для шлюзов
основы, хоть у этого сервера своих шлюзов нет; подпись — та, что ждёт узкий протокол зоны.

Цена ошибки: сервер без своих развёрнутых слотов отдаёт «порта нет» — гостевой канал зоны не поднимается, шлюзы
основы после переезда остаются без документа и без кворума; правка порта не доходит до гостевого канала; чтение
трогает службу хоста или открытые порты канала (`channel_ports`) меняют поведение.
"""
from __future__ import annotations

from awgbot.agent.reserve.zone import needs as zone_needs
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots import model as m
from awgbot.proto.ops import same_signature


def test_the_operation_has_the_name_and_signature_of_the_zone_protocol():
    got = getattr(slots_api.Api, "channel_port", None)
    assert got is not None, "у slots нет операции channel_port — зона не соберётся без переходника"
    same_signature("slots.channel_port", zone_needs.Channel.channel_port, got)


def test_the_port_is_the_setting_when_the_slots_are_set_up(w):
    assert w.slots.channel_port() == m.CHANNEL_PORT.default
    assert w.slots.channel_port() == w.slots.channel_ports().port, "порт канала расходится с открытым портом"


def test_the_port_is_there_without_own_slots_set_up(make):
    """Своих слотов нет (линк обвязки не развёрнут): открытых портов канала нет, а настроенный порт — есть."""
    w = make(settings={"app.routing.gw_interface": "", m.CHANNEL_PORT.key: 9787})
    assert w.slots.channel_ports().port is None, "порты канала открыты без развёрнутых слотов"
    assert w.slots.channel_port() == 9787, "без своих слотов гостевому каналу не назван порт"


def test_the_port_follows_its_setting(make):
    assert make(settings={m.CHANNEL_PORT.key: 18787}).slots.channel_port() == 18787


def test_reading_the_port_touches_neither_the_host_nor_the_upper_ports(w):
    w.trail.clear()
    w.slots.channel_port()
    assert w.trail.calls == [], f"чтение порта звало соседей: {w.trail.names()}"
