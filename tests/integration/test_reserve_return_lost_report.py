"""Возврат, который не дождался правок бота на резерве: строка о потерянном —
администратору основы в итоге возврата (Т-РУ5б, «↩️ Пользователи и бот снова
здесь»), тем же сообщением, что и сводка эпохи обычного возврата, один раз.

Путь — журнальный: released по `last`, применено меньше, срок шага вышел
(`reserve_jrn_back_tick`) → take_tg → эпоха здесь → `taken` → `wiped` резерва
(`_return_done`). Итог возврата собирается из `merge_report`; запись отметки
«переподключи VPN» (решение) не роняет итог, даже если эпоха к `wiped` ещё не
здесь: прежде отказ базы на этой записи терял всё сообщение, и сводка
оставалась только строкой журнала.

Цена ошибки: администратор не узнаёт, что правки людей на резерве за
последние минуты не доехали, и не проверяет их — профили и устройства
расходятся с тем, что люди видели в боте.
"""
from __future__ import annotations

import types

import pytest

from awgbot.domain.notices import reserve_tail as rt
from awgbot.domain.services.reserve.journal import tail as tailmod
from awgbot.domain.services.reserve.outbound import RELEASED_WAIT_S
from awgbot.infra import awg

from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import Duo
from tests.integration.test_reserve_jrn_follow_pair import _return_lagging

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv


@pytest.fixture()
def duo(mv, tmp_path, monkeypatch, fake_awg):
    monkeypatch.setattr(awg, "blocked_ips", lambda: set(fake_awg.blocked), raising=False)
    d = Duo(mv, tmp_path, monkeypatch)
    d.fake = fake_awg
    monkeypatch.setattr(tailmod, "time", types.SimpleNamespace(monotonic=d.clock.monotonic))
    yield d
    d.close()


def _lost_return(duo, monkeypatch) -> tuple[dict, int]:
    """Возврат по сроку без недостающих правок: шаг take_tg, строка о потере — в отчёте."""
    body, _acts = _return_lagging(duo, monkeypatch)
    applied = int(duo.a.db.jrn_meta()["applied"])
    duo.clock.advance(RELEASED_WAIT_S + 1)
    acts = duo.a.reserve_jrn_back_tick(duo.a.rsv_get("rsv_out"))
    assert ("take_tg",) in acts, acts
    return body, applied


def _admin_texts(events) -> list[str]:
    """Слова событий шага, выпущенных администратору (шаблоном, как их покажет интерфейс)."""
    return [rm.shown(e) for e in events if e.role == "admin"]


def test_the_lost_edits_reach_the_admin_in_the_return_report_once(duo, monkeypatch):
    body, applied = _lost_return(duo, monkeypatch)
    duo.a.reserve_epoch_sync()                            # take_tg: эпоха — здесь
    assert duo.a.db.jrn_meta()["role"] == "holder"
    duo.a.reserve_tg_taken_mark()
    eventkit.take(duo.a)
    duo.a.reserve_wiped_in()
    notes = rm.told(duo.a)
    want = rt.jrn_lost("Beta", applied + 1, int(body["last"]))
    texts = _admin_texts(notes)
    home = _admin_texts([e for e in notes if e.kind == ev.evt_reserveSwitch_returned])
    assert len(home) == 1 and want in home[0], f"строки о недошедших правках нет в итоге возврата: {texts}"
    assert sum(want in t for t in texts) == 1, f"строка о потере пришла не одним сообщением: {texts}"
    duo.a.reserve_wiped_in()
    again = rm.told(duo.a)
    assert not [t for t in _admin_texts(again) if want in t], "итог возврата пришёл второй раз"


def test_a_refused_decision_write_at_wiped_does_not_eat_the_return_report(duo, monkeypatch):
    """К `wiped` право записи не здесь (лидер огражён без кворума — решения пишет держатель):
    отметка «переподключи VPN» не снимается, а итог возврата со строкой о потере всё равно
    уходит, и состояние — дома."""
    duo.a.db.set_state("move_notified", "1")              # «переподключи VPN» уже ушло на этот переезд
    body, applied = _lost_return(duo, monkeypatch)
    duo.a.reserve_tg_taken_mark()
    assert duo.a.db.jrn_fence(why="кворум: да 0 из 2") is not None
    assert duo.a.db.jrn_meta()["role"] != "holder", "условие: право записи не здесь"
    eventkit.take(duo.a)
    duo.a.reserve_wiped_in()
    notes = rm.told(duo.a)
    want = rt.jrn_lost("Beta", applied + 1, int(body["last"]))
    assert any(want in t for t in _admin_texts(notes)), f"итог возврата потерян на отказе записи: {notes}"
    assert duo.a.reserve_out() == "home"
    assert duo.a.db.get_state("move_notified") == "1" and duo.a.rsv_get("rsv_out").get("move_notified_due")
    duo.a._tick_home(duo.a.rsv_get("rsv_out"))
    assert duo.a.db.get_state("move_notified") == "1", "сброс без права записи"
    assert duo.a.db.jrn_unfence(why="кворум: да 2 из 2") is not None
    duo.a._tick_home(duo.a.rsv_get("rsv_out"))
    assert not duo.a.db.get_state("move_notified"), "отметка «переподключи VPN» осталась — следующий переезд без него"
    assert not duo.a.rsv_get("rsv_out").get("move_notified_due")
