"""
Снятие слота при живой сессии его шлюза: ключи канала забыты раньше, чем линк
слота уходит на новые ключи или снимается, а сессия прежнего шлюза ещё жива.
Снимок, пришедший от неё после снятия, не записывается заново: иначе в базе
лежал бы снимок прежнего устройства без сессии, и новое подключение в тот же
номер до своего первого снимка показывало бы в карточке чужие отпечатки и время.
"""
from __future__ import annotations

import asyncio

import pytest

from tests.integration import test_gwlink_channel as _ch

pytestmark = pytest.mark.integration

link = _ch.link
SNAP_KEYS = ("gwlink_snap_1", "gwlink_snap_rev_1", "gwlink_snap_at_1", "gwlink_snap_ts_1")


async def _live_session(services, link):
    gw = await _ch._connect(link)
    await gw.send("hello", {"proto": 1, "agent": "3.1.0"})
    await gw.send("snap", {**_ch.SNAP, "rev": 1})
    await _ch._until(lambda: services.gwlink_snapshot(1))
    return gw, services.db.gateway(1), link._sessions[1]


@pytest.mark.parametrize("kind", ["snap", "delta"])
async def test_a_snapshot_from_the_live_session_of_a_removed_slot_is_not_stored(services, link, monkeypatch,
                                                                                 kind):
    gw, row, sess = await _live_session(services, link)
    monkeypatch.setattr(services, "_run_link_script", lambda mode, env=None: None)
    await asyncio.to_thread(services.agent.mark.remove_slot, 1)
    assert services.gwlink_snapshot(1) == {}
    msg = {"t": kind, **_ch.SNAP, "rev": 1} if kind == "snap" else {"t": kind, "rev": 2, "egress_ok": False}
    await link._handle(row, sess, msg)
    for key in SNAP_KEYS:
        assert not services.db.get_state(key), f"ключ {key} записан снова после снятия слота"
    await gw.close()


async def test_a_snapshot_of_a_slot_that_is_still_there_lands_as_before(services, link):
    gw, row, sess = await _live_session(services, link)
    await link._handle(row, sess, {"t": "snap", **_ch.SNAP, "rev": 1, "egress_ok": False})
    assert services.gwlink_snapshot(1)["egress_ok"] is False
    await gw.close()
