"""Причины по тому, кто смотрит: владельцу и держателю — видимые им, администратору и вызову без актора — все;
`shown` — «что видит владелец», кто бы ни спрашивал; внутренние чтения — все причины.

Цена ошибки: пользователь или держатель узнаёт с провода о тихой блокировке или о приостановке, поставленной
вместе с ней; администратор теряет причины на своих экранах; модуль агента под актором-пользователем решает по
срезанному списку (говорит «доступ вернулся» при тихой блокировке); «кто смотрит» спрашивается на каждую строку.
"""
from __future__ import annotations

import pytest

from awgbot.agent.blocks import _core as blocks_core
from awgbot.proto.errors import ApiError


def _silent(w, admin_pause=True):
    """Профиль с двумя устройствами, одно передано: тихая блокировка и приостановка (скрытая — `admin_pause`)."""
    p = w.user(700)
    d, e = w.dev(p, "a"), w.dev(p, "b")
    w.hand(d, 700, 800)
    w.blocks.profile_block(p, "admin_silent")
    w.blocks.profile_put(p, "paused", True)
    for x in (d, e):
        w.blocks.device_put(x, "paused", True)
    if admin_pause:
        w.ports["pauses"].admin.add(int(p))
    return p, d, e


def _reads(w, p, d, devices=True):
    out = {"profile": w.blocks.profile(p), "device": w.blocks.device(d)}
    if devices:
        out["devices"] = w.blocks.devices(p)
    return out


@pytest.mark.parametrize("tg, devices", [(700, True), (800, False)])
@pytest.mark.parametrize("admin_pause", [True, False])
def test_the_owner_and_the_holder_get_only_what_they_see(w, tg, devices, admin_pause):
    p, d, _ = _silent(w, admin_pause)
    want = [] if admin_pause else ["paused"]
    with w.as_(tg):
        got = _reads(w, p, d, devices)
    for one in (got["profile"], got["device"]):
        assert one.reasons == want and one.shown == one.reasons, "тихая причина ушла смотрящему"
    if devices:
        assert all(c.reasons == want and c.shown == c.reasons for c in got["devices"])
        assert len(got["devices"]) == (0 if admin_pause else 2)


@pytest.mark.parametrize("actor", [1, None])
def test_the_admin_and_the_own_process_get_every_reason_and_the_owner_view(w, actor):
    w.admin(1)
    p, d, _ = _silent(w)
    with w.as_(actor):
        got = _reads(w, p, d)
        listed = [c for c in w.blocks.profiles() if c.profile == p]
    full = ["admin_silent", "paused"]
    assert (got["profile"].reasons, got["device"].reasons) == (full, full)
    assert [c.reasons for c in got["devices"]] == [full, full] and [c.reasons for c in listed] == [full]
    assert (got["profile"].shown, got["device"].shown) == ([], [])
    assert [c.shown for c in got["devices"]] == [[], []] and [c.shown for c in listed] == [[]]


def test_the_answer_of_a_device_action_is_what_the_actor_sees(w):
    w.admin(1)
    p = w.user(700)
    d = w.dev(p)
    holder_tg = 800
    w.hand(d, 700, holder_tg)
    w.blocks.device_block(d, "admin_silent")
    with w.as_(700):
        w.blocks.device_block(d, "user")
        assert w.blocks.device_unblock(d, ["user"]).reasons == []
    with w.as_(holder_tg):
        assert w.blocks.device_block(d, "user").reasons == ["user"]
    with w.as_(1):
        assert w.blocks.device_unblock(d, ["user"]).reasons == ["admin_silent"]


def test_the_inner_reads_give_every_reason_to_whoever_acts(w):
    p, d, _ = _silent(w)
    with w.as_(700):
        assert w.blocks.profile_reasons(p) == ["admin_silent", "paused"]
        assert w.blocks.device_reasons(d) == ["admin_silent", "paused"]
    with pytest.raises(ApiError) as e:
        w.blocks.profile_reasons(4242)
    assert (e.value.name, e.value.data.get("why")) == ("failed", "no_profile")
    with pytest.raises(ApiError) as e:
        w.blocks.device_reasons(4242)
    assert (e.value.name, e.value.data.get("why")) == ("failed", "no_device")


def test_who_looks_is_asked_once_per_read_and_the_port_no_more_than_before(w, monkeypatch):
    p, _, _ = _silent(w)
    w.dev(p, "c")
    pauses = w.ports["pauses"]
    pauses.calls.clear()
    w.blocks.devices(p)
    before = len(pauses.calls)
    asked: list[int] = []
    real = blocks_core.Core.who
    monkeypatch.setattr(blocks_core.Core, "who", lambda self: asked.append(1) or real(self))
    pauses.calls.clear()
    with w.as_(700):
        w.blocks.devices(p)
    assert len(asked) == 1, "«кто смотрит» спрошен на каждую строку"
    assert len(pauses.calls) <= before
