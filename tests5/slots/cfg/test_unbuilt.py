"""Раздел, который сервер не собрал (`Cfg.env_err`, `link_err`, `uplink_err` — коды `Unbuilt`), порт канала со сменой
без обрыва (`channel_ports`, реакция на правку настройки) и аплинк окна переезда профилей (`old_uplink`).

Раздел, который шлюз заведомо отверг бы своей же проверкой, не едет: шлюз считает отказ одного раздела отказом
документа целиком. Причина остаётся кодом в состоянии документа — карточка называет её словами, а прочие разделы
уходят без него.

Цена ошибки: сервер шлёт конфиг линка, который шлюз отвергнет, и с ним пропадает весь документ; карточка молчит,
почему конфиг не собран (служба хоста не ответила, или ключ аплинка не тот); смена порта канала рвёт связь со
всеми шлюзами, пока они не получат документ на новом порту; прежний порт остаётся открытым навсегда; переезд
профилей снимает прежний пир раньше, чем шлюз поднял аплинк на новом.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.configs.model import Config
from awgbot.agent.slots import model as m
from awgbot.agent.wire.gwchan.reasons import Reason
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName, Port
from tests5.people.devices._make import NEXT

from .._sides import uplink_text as foreign_uplink
from ._make import Sess, first_doc, settled


# ── почему раздел не собран ──────────────────────────────────────────────────

def test_the_link_side_unread_is_a_host_reason_and_the_document_goes_without_it(w):
    """Шлюзовую сторону линка служба хоста не отдала — `link_err = host`, документ уходит без раздела `link`."""
    w.usable_slot(1)
    s = Sess(w, 1)                                   # ключ канала прочитан на открытии сессии
    w.host_refuse("link.slot_side")
    w.slots.channel_touch(1)
    assert w.slots.cfg(1).link_err == "host"
    d = first_doc(s)
    assert d.link is None and d.env is not None, "документ без собранного линка не ушёл или ушёл с ним"
    w.host_heal("link.slot_side")
    w.slots.channel_touch(1)
    assert w.slots.cfg(1).link_err is None, "служба хоста ответила, а причина осталась"


def test_an_uplink_not_of_the_slot_device_is_a_conf_reason(w):
    """Конфиг устройства не на ключе устройства слота — шлюз его отверг бы: `uplink_err = conf`, раздела нет."""
    w.usable_slot(1)
    w.low.configs.reset("of_gateway").answer_with(
        "of_gateway", lambda device: Config(device=device, conf=foreign_uplink(device), vpn="vpn://DUMMY"))
    w.slots.channel_touch(1)
    assert w.slots.cfg(1).uplink_err == "conf"
    s = Sess(w, 1)
    assert first_doc(s).uplink is None, "аплинк, который шлюз отвергнет, ушёл в документе"


def test_the_server_facts_unread_are_a_host_reason_of_env_and_no_document(w):
    """Подсеть пользователей не прочитана (`peers.ifaces` отказал) — `env_err = host`; без `env` документа нет."""
    w.usable_slot(1)
    w.peers_fail("ifaces")
    w.slots.channel_touch(1)
    assert w.slots.cfg(1).env_err == "host"
    s = Sess(w, 1)
    s.snap(cfg={"gen": 0})
    assert "cfg" not in [msg.kind for msg in s.settle()], "документ без раздела env ушёл шлюзу"


# ── порт канала ──────────────────────────────────────────────────────────────

def _move_port(w, port):
    """Администратор сменил порт канала (`settings.set` или правка файла): ключ сменился, реакция модуля."""
    w.conf("slots").change(m.CHANNEL_PORT.key, port)
    w.built.setting_reacts[m.CHANNEL_PORT.key]()


def test_a_moved_channel_port_keeps_the_former_one_open_and_goes_to_the_gateway(w):
    """Правило 24: сменили порт — слушатели и файервол держат оба, пока шлюзы не перешли; шлюзу на связи новый
    порт уезжает документом сразу."""
    w.usable_slot(1)
    s = Sess(w, 1)
    d = first_doc(s)
    settled(s, d)
    w.tick("slots.deliver")                          # нынешний порт замечен
    start = len(s.got)
    _move_port(w, 9797)
    assert w.slots.channel_ports() == m.ChannelPorts(port=Port(9797), extra=[Port(w.port)])
    got = [msg for msg in s.got[start:] + s.settle() if msg.kind == "cfg"]
    assert got and got[-1].body["env"]["LINK_CHANNEL_PORT"] == "9797", "новый порт не уехал шлюзу на связи"


def test_the_former_channel_port_closes_after_a_week(w):
    w.usable_slot(1)
    w.tick("slots.deliver")
    _move_port(w, 9797)
    w.clock.shift(days=6)
    w.tick("slots.deliver")
    assert w.slots.channel_ports().extra == [Port(w.port)], "прежний порт закрыт раньше недели"
    w.clock.shift(days=1, minutes=1)
    assert w.slots.channel_ports().extra == [], "прежний порт открыт дольше недели"
    w.tick("slots.deliver")
    assert w.slots.channel_ports() == m.ChannelPorts(port=Port(9797), extra=[])


def test_a_port_moved_while_the_agent_stood_is_noticed_by_the_tick(w):
    """Правку файла, сделанную, пока процесс стоял, замечает такт доставки: прежний порт открыт неделю."""
    w.usable_slot(1)
    w.tick("slots.deliver")
    w.conf("slots").change(m.CHANNEL_PORT.key, 9797)  # без реакции: процесс её не застал
    w.tick("slots.deliver")
    assert w.slots.channel_ports() == m.ChannelPorts(port=Port(9797), extra=[Port(w.port)])


# ── аплинк окна переезда ─────────────────────────────────────────────────────

def _window(w):
    """Слот, у устройства которого в окне переезда есть двойник на новом интерфейсе."""
    d = w.admin_device("Pi1")
    w.usable_slot(1, d)
    w.wires.window()
    twin = w.devices.twin_add(d, IfName(NEXT))
    return d, twin


def test_a_slot_whose_gateway_has_not_raised_the_twin_uplink_is_named(w):
    _window(w)
    assert w.slots.old_uplink() == [m.OldUplink(slot=m.SlotId(1))]


def test_a_twin_uplink_with_a_handshake_is_not_named(w):
    from awgbot.agent.peers.model import Live
    from awgbot.proto.types import Bytes, Moment, WgKey
    _d, twin = _window(w)
    pub = next(x.public_key for x in w.devices.wire() if x.device == twin)
    w.low.live[NEXT] = [Live(pub=WgKey(str(pub)), endpoint=None, allowed=(), handshake=Moment(
        (w.clock.now() - timedelta(seconds=30)).isoformat(timespec="seconds")), rx=Bytes(0), tx=Bytes(0))]
    assert w.slots.old_uplink() == [], "шлюз уже на новом аплинке, а слот назван"


def test_an_unread_twin_handshake_does_not_name_the_slot(w):
    """Рукопожатие двойника не узнать — слот не называется: «не узнать» — не «не поднимал»."""
    _window(w)
    w.peers_fail("show")
    assert w.slots.old_uplink() == []


@pytest.mark.parametrize("part", ["link", "uplink"])
def test_a_section_unread_for_a_moment_is_not_a_new_document(w, part):
    """Шлюз окончательно отверг раздел; служба хоста на миг занята — без раздела документ был бы «другим»: шлюз забыл
    бы свой отказ и погнал бы неудавшуюся транзакцию снова, а сервер стёр бы запись отказа."""
    w.usable_slot(1)
    s = Sess(w, 1)
    d = first_doc(s)
    settled(s, d)
    s.ack(d, applied=["env"], failed={"uplink": Reason("uplink_down", n=60)})
    s.settle()
    was = w.slots.cfg(1)
    start = len(s.got)
    if part == "link":
        w.host_refuse("link.slot_side", "busy", why="job")
    else:
        w.low.configs.reset("of_gateway").raises("of_gateway", ApiError("unavailable", {"via": "core"}))
    w.slots.channel_touch(1)
    got = w.slots.cfg(1)
    assert [m.kind for m in s.got[start:] + s.settle() if m.kind == "cfg"] == []
    assert (got.gen, got.failed) == (was.gen, was.failed), "миг молчания службы хоста — новое поколение документа"
