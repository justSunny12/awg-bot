"""Кворум сказал «нет» о сервере, а DNS-запись у него «вручную»: открытие не идёт
(процессу открытия нечем менять запись), и администратор этого сервера узнаёт об
этом уведомлением — один раз на эпизод, со звуком; отбой эпизода (сервер снова
видят) — молча; новый эпизод — снова уведомление.

Цена ошибки: сервер основы лежит для большинства, его пользователи без VPN, а
администратор резерва ничего не знает — строка есть только в журнале и в
карточке, которую никто не открывает; уведомление на каждом повторе решения
(раз в T_up) — чат забит.
"""
from __future__ import annotations

import pytest

from awgbot.common import config

from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_vote_common import T_UP, Cand, box, gw_sent

pytestmark = pytest.mark.integration
rsv = rc.rsv
__all__ = ["box"]


def _manual(box) -> None:
    pkg = box.s.rsv_get("rsv_pkg_in")
    box.s.rsv_put("rsv_pkg_in", {**pkg, "has_dns": False})
    m_gen = int(box.s.rsv_get("rsv_pkg_in").get("m_gen") or 1)
    box.s.rsv_update("rsv_qkeys", peer={**(box.s.rsv_get("rsv_qkeys").get("peer") or {}), "m_gen": m_gen})


def _majority_no(c: Cand) -> list[tuple]:
    c.own("uns")
    c.view(1, "uns")
    c.view(2, "uns")
    return c.tick() + c.run(T_UP + 5)


def _told(box) -> list:
    """События «решение не исполнено — запись вручную», выпущенные с прошлого вызова (очередь — по шагам)."""
    return [e for e in eventkit.take(box.s) if (e.kind, e.variant) == (ev.evt_reserveQuorum_take_blocked, "manual_dns")]


def test_a_manual_record_blocks_the_take_and_tells_the_admin_once_per_episode(box):
    c = Cand(box)
    _manual(box)
    assert box.s.reserve_open_block() == box.s.reserve_dns_manual_why(), "условие: мешает только запись «вручную»"
    acts = _majority_no(c)
    assert not gw_sent(acts, "qtake") and box.s.reserve_in() == "idle", "открытие пошло при записи «вручную»"
    assert not eventkit.of(rm.notices(acts), ev.evt_reserveQuorum_take_blocked), "и событием, и уведомлением"
    told = _told(box)
    assert len(told) == 1, f"события администратору нет (или не одно): {eventkit.said(box.s)}"
    n = told[0]
    assert (n.role, n.pid, n.urgency) == ("admin", 0, "critical"), n
    since = str((box.s.rsv_get("rsv_view").get("quo_manual") or {}).get("since") or "")
    assert n.fields == {"peer": box.s.reserve_peer_name(), "me": str(config.SERVER_NAME), "since": since,
                        "no": 3, "voters": 3, "linked": True}, n.fields
    c.run(3 * T_UP)
    assert _told(box) == [], "событие на повторе того же решения"
    # сервер снова видят — эпизод закрыт молча
    c.own("see")
    c.view(1, "see")
    c.view(2, "see")
    c.tick()
    c.run(10)
    assert _told(box) == [] and not (box.s.rsv_get("rsv_view").get("quo_manual") or {}).get("told")
    # новый эпизод — снова событие
    _majority_no(c)
    assert len(_told(box)) == 1, "новый эпизод без события"


def test_without_the_pair_link_the_notice_does_not_advise_the_button(box):
    """Кнопке переезда в боте основы нужен линк пары: без связи с основой совет «переведи кнопкой»
    невыполним — карточка резерва в это же время говорит, что ручной переезд недоступен (слова по
    признаку линка — у шаблона события)."""
    box.online = False
    c = Cand(box)
    _manual(box)
    _majority_no(c)
    told = _told(box)
    assert len(told) == 1, "события без линка нет"
    assert told[0].fields["linked"] is False


def test_other_blocks_do_not_speak_of_the_manual_record(box):
    """Решение не прошло по другой причине (готовность выключена) — прежнее поведение: только журнал и карточка."""
    from awgbot.common import settings
    box.online = False
    c = Cand(box)
    settings.set_value("reserve.ready", False)
    acts = _majority_no(c)
    assert _told(box) == [] and not gw_sent(acts, "qtake")
