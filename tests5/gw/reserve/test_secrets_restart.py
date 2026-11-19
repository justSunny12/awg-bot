"""Секреты раздела (ключи линка к резерву, PSK, точка ключа кворума) не попадают ни в события, ни в итоги и отказы;
состояние модуля переживает перезапуск сборки на той же базе.

Цена ошибки: точка кворума или PSK в уведомлении — секрет в чате и в письме; раздел, забытый перезапуском, — линк
к резерву снят до следующего документа, а голосующий начинает с чистого листа и теряет обязательства.
"""
from __future__ import annotations

from awgbot.agent.wire.gwchan import prints
from awgbot.agent.wire.pair.guest import GwState
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError
from tests5.kit import refused

from . import _make as M
from ._vote import unseen

SECRETS = (M.PRIV, M.PSK, M.POINT_Y)


def _leaks(*texts: object) -> list[str]:
    blob = " ".join(repr(t) for t in texts)
    return [s for s in SECRETS if s in blob]


def test_events_carry_no_secret(rig):
    rig.put()
    rig.qput()
    rig.probes()
    unseen(rig)
    rsv = rig.guest()
    rsv.say(GwState(state="serving", move=7, reason="dead", e=M.E))
    rsv.say(GwState(state="serving", move=8, reason="dead", e=M.E, why="blocked"))
    rsv.sync()
    rig.auth.answer = (M.RSV_IP,)
    rig.tick()
    rig.gw.reset("uplink_peer").answer("uplink_peer", M.uplink_peer_fact(age=900))
    for _ in range(6):
        rig.tick(15)
    assert rig.events.emitted, "подготовка: события выпущены"
    assert _leaks(rig.events.emitted, rig.events.signalled) == []


def test_put_results_and_refusals_carry_no_secret(rig):
    rig.host.reset("link.gw_rsv_up").answer("link.gw_rsv_up", M.ran(why="conf_rejected", text="DUMMY rejected"))
    put = rig.put()
    rig.host.reset("zone.quo_up").refuse("zone.quo_up", "failed", why="exit", detail="DUMMY")
    try:
        qput = rig.qput()
        out: object = qput
    except (ApiError, HostRefused):                             # отказ — формой клиента
        out = refused(rig.api.quorum_put, M.qsection())
    assert _leaks(put, out) == []


def test_the_sections_survive_a_restart(rig):
    sec, q = M.section(), M.qsection()
    rig.put(sec)
    rig.qput(q)
    rig.restart()
    assert rig.api.prints() == (prints.reserve_print(sec), prints.quorum_print(q))
    link = rig.api.link()
    assert link is not None and (link.name, link.peer_name) == (M.NAME, M.PEER)
    assert rig.api.vote() is not None and rig.api.vote().epoch == M.E
    assert rig.put(sec).changed is False, "после перезапуска тот же раздел — снова «сменился»"


def test_a_pending_link_is_retried_after_a_restart(rig):
    rig.host.reset("link.gw_rsv_up").answer("link.gw_rsv_up", M.ran(why="link_down"))
    rig.put()
    rig.restart()
    rig.host.reset("link.gw_rsv_up").answer("link.gw_rsv_up", M.ran("up"))
    rig.tick(61)
    assert len(rig.host.calls_of("link.gw_rsv_up")) >= 2 and rig.api.link().pending is False
