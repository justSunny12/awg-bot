"""Память журнала — одного эпизода, итог возврата — одной записью (journal/epoch, follow, keep,
handover):

- что держатель уже прислал (`_follow_seen_top`) и с какого момента отстаю — заново с каждым
  началом следования: события, пропущенные держателем здесь (чужой эпохи, хвост С9), — не
  отставание следующего гостя;
- слово гостя о его журнале у резерва (`_rsv_guest_jrn`) — одного приёма: вне приёма оно прочь,
  а сказанное до начала нового приёма — прошлого гостя;
- сводка эпохи и шаг взятия Telegram при возврате с журналом — одной записью: обрыв процесса
  между ними оставлял шаг возврата без отметок догона, и повтор того же released собирал сводку
  из уже снятого — пустой;
- события, пришедшие в следовании, проходят приём второй стороны и под моей прежней эпохой:
  свои потерянные (пропажа питания после отправки) от подделанных не отличить.

Цена ошибки: Т-Ж6 «журнал отстаёт» и ложная строка «без последних правок гостя» во втором
отъезде; числа прошлого гостя в `st` и в выборе эпохи досылки; итог возврата без числа профилей
и без строк о потерях; слот шлюза с чужим `PreUp` в конфиге сервера.
"""
from __future__ import annotations

import pytest

from awgbot.domain.notices import reserve_tail as rt
from awgbot.util import timeutil
from awgbot.util.rsvjrn import event
from awgbot.util.rsvjrn.apply import Event

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv


def _ago(seconds: float) -> str:
    return timeutil.to_iso(timeutil.shift(timeutil.now(), -seconds))


# ── мерка отставания — заново с каждым следованием ───────────────────────────

def test_the_holders_top_seen_before_the_follow_start_is_not_a_lag(mv):
    svc = mv.svc
    applied = int(svc.db.jrn_meta()["applied"])
    svc.__dict__["_follow_seen_top"] = applied + 40      # события, пропущенные держателем здесь
    svc.__dict__["_follow_lag_since"] = 1.0
    rm.go_away(svc)
    assert svc.db.jrn_meta()["holder"] == "peer", "условие: следование началось"
    assert "_follow_seen_top" not in svc.__dict__ and "_follow_lag_since" not in svc.__dict__
    lag, done, last = svc._follow_lag()
    assert not lag and last <= done, (lag, done, last)


# ── слово гостя о журнале — одного приёма ────────────────────────────────────

def _guest(svc) -> tuple[int, int, int]:
    return svc._keep_guest_int("e"), svc._keep_guest_int("fork"), svc._keep_guest_int("last")


def test_the_guests_word_lives_while_the_hosting_does(mv):
    svc = mv.svc
    svc.reserve_set_in("serving")
    svc.reserve_guest_jrn_seen({"e": 5, "fork": 9, "last": 12})
    assert _guest(svc) == (5, 9, 12)
    svc.reserve_set_in("idle")
    assert _guest(svc) == (0, 0, 0) and "_rsv_guest_jrn" not in svc.__dict__
    svc.reserve_set_in("serving")
    assert _guest(svc) == (0, 0, 0), "слово гостя прошлого приёма действует в новом"


def test_a_word_said_before_the_new_hosting_began_is_the_previous_guests(mv):
    """Новый приём без единого чтения между эпизодами (связи с основой не было): слово, сказанное
    до его начала, — прошлого гостя; новый гость скажет своё."""
    svc = mv.svc
    svc.reserve_set_in("serving")
    svc.reserve_guest_jrn_seen({"e": 5, "fork": 9, "last": 12})
    svc.__dict__["_rsv_guest_jrn"]["at"] = _ago(600)
    svc.reserve_set_in("taking")
    assert _guest(svc) == (0, 0, 0)
    svc.reserve_guest_jrn_seen({"e": 7, "fork": 20, "last": 21})
    assert _guest(svc) == (7, 20, 21)
    svc.reserve_set_in("serving")
    assert _guest(svc) == (7, 20, 21), "слово этого гостя пропало при переходе приёма"


# ── итог возврата с журналом — одной записью ─────────────────────────────────

def test_the_return_report_survives_a_break_between_the_report_and_the_step(mv, monkeypatch):
    """Обрыв посреди взятия эпохи (здесь — отказ учёта месячного сброса) не оставляет сводку
    без шага: повтор того же released собирает её из тех же отметок."""
    svc = mv.svc
    rm.go_away(svc)
    rm.st_in(svc, **{"in": "serving"})
    svc._lv.state = "ok"
    svc.reserve_return_start("button")
    svc.rsv_update("rsv_out", jrn_report={"clients": 2, "lost": []}, jrn_lost_mine=[3, 5])
    meta = svc.db.jrn_meta()
    calls = {"n": 0}
    settle = svc.reserve_monthly_settle

    def broken() -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("обрыв")
        settle()

    monkeypatch.setattr(svc, "reserve_monthly_settle", broken)
    with pytest.raises(RuntimeError):
        svc.reserve_released_jrn_in(int(meta["epoch"]), int(meta["applied"]))
    acts = svc.reserve_released_jrn_in(int(meta["epoch"]), int(meta["applied"]))
    assert ("take_tg",) in acts, acts
    report = svc.rsv_get("rsv_out").get("merge_report") or {}
    assert report.get("clients") == 2, report
    assert rt.jrn_mine_lost(svc.reserve_peer_name(), 3, 5) in (report.get("lost") or []), report


# ── приём второй стороны в следовании ───────────────────────────────────────

def test_a_host_row_event_under_my_former_epoch_in_the_follow_is_refused(mv, make_active_client):
    """В следовании событие слота шлюза под моей прежней эпохой (так приходят и мои события,
    потерянные базой при пропаже питания, из хранилища резерва) проходит приём второй стороны:
    слот шлюза — данные хоста основы, от второй стороны в базу не ложится."""
    svc = mv.svc
    ivan = make_active_client(name="Иван", tg_id=7100)
    gw_dev = svc.add_device(ivan.id, "GW1").device_id
    svc.db.gateway_add(gw_dev, "awglink", 443, "10.99.99.0/30", slot_id=1)
    own_e = int(svc.db.jrn_meta()["epoch"])
    svc.db.jrn_pass(holder="peer", role="follower", why="тест: следование")
    n = int(svc.db.jrn_meta()["applied"]) + 1
    line = svc.db.jrn_line()
    rec = event.seal_event(svc.reserve_k(), line, Event(i=n, e=own_e, t="gateways", op="U", k={"id": 1},
                                                        c={"link_port": 8443}, o={"link_port": 443},
                                                        at="2026-11-13T10:00:00+03:00"))
    svc.reserve_jrn_in("jev", {"line": line, "e": own_e, "from": n, "n": 1, "blob": rec.hex()})
    assert int(svc.db.jrn_meta()["applied"]) == n, "событие не пройдено — досылка по кругу"
    assert svc.db.gateway(1).link_port == 443, "строка слота шлюза от второй стороны легла в базу"
