"""Остатки прошлого эпизода и прошлой пары в записях состояния резерва и в памяти процесса.

- снятие пары снимает всё состояние резерва, которое реестр владения числит за резервом
  (отметку слитого поколения пакета, закрытые ключи откаченных вставок хвоста, отметку
  «переподключи VPN» — тоже); что переживает снятие — закрытым перечнем с причиной;
- ничья, сказанная администраторам и кончившаяся переездом, закрывается фактом переезда
  отбоем с исходом «переехали» (кандидат — состоявшийся приём пользователей спорного сервера,
  лидер — его пользователи у резерва); после возврата отбоя нет; несказанная — снимается молча;
- снятие кворума при снятии пары снимает и память процесса: машины кандидата и лидера и их
  отметки ничьей;
- причина «автоматический переезд невозможен» в карточке живёт, пока жива сама причина;
- отметки «шлюз не на связи с резервом» слота, которого больше нет, снимаются вместе со слотом;
- эпизод «вторая сторона ходит через мои шлюзы» узнаётся заново по смене момента начала;
- строка журнала «жду её слова» при принятой эпохе — одна на эпизод принятия, а не одна на процесс.

Уведомления опознаются по именам событий и вариантам (tests/eventkit), не по фразам.

Цена ошибки: реплика возврата новой пары с тем же номером поколения сочтена слитой — правки людей
за эпизод пропадают; закрытые ключи устройств лежат в базе после «Удалить резерв»; через минуту после
возврата обоим администраторам — громкий отбой давно кончившейся ничьей с неверным исходом; ложная
причина запрета автоматического переезда в карточке сутками; молчание о шлюзе нового слота.
"""
from __future__ import annotations

import json
import logging
import types

import pytest

from awgbot.common import config
from awgbot.domain.backup.merge import reserve as merge_mod
from awgbot.domain.services.reserve import merge_ops
from awgbot.domain.services.reserve import state as reserve_state
from awgbot.proto import events as ev
from awgbot.proto import owners
from awgbot.util import timeutil

from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration import _rfpeer_common as rp
from tests.integration._reserve_vote_common import RF, Cand as _VoteCand, box
from tests.integration.test_reserve_gw_links import both
from tests.integration.test_reserve_merge_once import _traffic_edit
from tests.integration.test_reserve_quorum_tie import CLEAR, T_TIE, _Cand, _Lead, _addr, _tie_notes
from tests.integration.test_reserve_return import away, merge_world

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
rf = rp.rf
__all__ = ["away", "both", "box", "merge_world"]


def _reserve_forms() -> tuple[str, ...]:
    reg = owners.load()
    return tuple(k.form for k in reg.state
                 if not k.retired and (k.owner == "agent.reserve" or k.owner.startswith("agent.reserve.")))


# ── снятие пары: всё состояние резерва ─────────────────────────────────────

def test_the_unpair_lists_are_closed_both_ways_against_the_registry():
    """Перечень переживающих снятие пары — только ключи резерва из реестра, у каждого причина;
    снимаемые — всё остальное состояние резерва; формы — точные имена (маску снятие не назовёт)."""
    forms = _reserve_forms()
    assert forms, "подготовка: в реестре нет состояния резерва"
    keeps = reserve_state.UNPAIR_KEEPS
    assert set(keeps) <= set(forms), f"переживают снятие ключи не резерва: {sorted(set(keeps) - set(forms))}"
    assert all(str(why).strip() for why in keeps.values()), "ключ, переживающий снятие пары, — без причины"
    assert all("N" not in f and not f.endswith("*") for f in forms), f"форма с маской: {forms}"
    assert set(reserve_state.unpair_keys()) | set(keeps) == set(forms)
    assert not set(reserve_state.unpair_keys()) & set(keeps)
    assert set(reserve_state.KEYS) <= set(reserve_state.unpair_keys()), "запись резерва вне снимаемых"


def test_unpairing_clears_every_reserve_key_of_the_registry_but_the_listed_ones(mv):
    svc = mv.svc
    forms = _reserve_forms()
    for k in forms:
        svc.db.set_state(k, json.dumps({"left": 1}) if k in reserve_state.KEYS else "7")
    svc.reserve_unpair("user")
    assert not svc.reserve_paired()
    keeps = getattr(reserve_state, "UNPAIR_KEEPS", {})
    left = {k: svc.db.get_state(k) for k in forms if svc.db.get_state(k) and k not in keeps}
    assert not left, f"после снятия пары остались ключи резерва: {sorted(left)}"


@pytest.fixture()
def spy(merge_world, monkeypatch):
    calls: list[dict] = []
    real = merge_mod.merge
    monkeypatch.setattr(merge_mod, "merge", lambda *a, **k: calls.append(k) or real(*a, **k))
    merge_world.calls = calls
    return merge_world


@pytest.mark.jrn_raw("слияние при возврате прежним путём пишет живую базу сырым соединением")
def test_unpair_by_the_peer_mid_return_leaves_no_merged_mark_and_no_tail_keys(spy):
    """Возврат дошёл до слияния реплики (отметка поколения легла той же транзакцией), а пара снята
    раньше конца возврата (снятие по слову второй стороны — без проверки переезда; само слово `gone`
    посреди переезда пару больше не снимает): отметка и закрытые ключи хвоста — прочь вместе с парой."""
    svc = spy.svc
    assert svc.reserve_released_in(rm.snapshot_blob(svc, gen=7)) == [("restart",)]
    assert svc.db.get_state(merge_ops.MERGED_KEY) == "7", "подготовка: отметка слитого поколения не легла"
    svc._out_step("take_tg")
    svc.db.set_state("rsv_tail_keys", json.dumps({"DUMMY-pub": "DUMMY-priv"}))
    svc.reserve_unpair("peer")
    assert not svc.reserve_paired(), "подготовка: пара не снята"
    left = {k: svc.db.get_state(k) for k in (merge_ops.MERGED_KEY, "rsv_tail_keys", "move_notified")
            if svc.db.get_state(k)}
    assert not left, f"после снятия пары остались ключи резерва: {sorted(left)}"


@pytest.mark.jrn_raw("слияние при возврате прежним путём пишет живую базу сырым соединением")
def test_a_new_pairs_return_with_the_same_generation_is_merged(spy):
    """Пара снята посреди возврата после слияния поколения 7, сопряжение заново: возврат эпизода
    новой пары, гость которого стартовал с пакета того же поколения, сливает свою реплику."""
    svc = spy.svc
    svc.reserve_released_in(rm.snapshot_blob(svc, gen=7))
    assert len(spy.calls) == 1, "подготовка: первая реплика не слита"
    svc._out_step("take_tg")
    svc.reserve_unpair("peer")
    assert not svc.reserve_paired(), "подготовка: пара не снята"
    rc.pair_row(svc)
    svc.reserve_keys_init()
    rm.st_in(svc, **{"in": "serving"})
    rm.put_base(svc, gen=7)
    rm.go_away(svc, gen=7)
    svc.reserve_return_start("button")
    svc.reserve_released_in(rm.snapshot_blob(svc, _traffic_edit(spy), gen=7))
    assert len(spy.calls) == 2, \
        f"реплика эпизода новой пары сочтена слитой: шаг {svc.rsv_get('rsv_out').get('step')!r}"


# ── ничья, кончившаяся переездом: кандидат ──────────────────────────────────

def _over(s, took: list | None = None) -> list:
    """Отбои ничьей, выпущенные с прошлого взгляда (очередь забирается вся)."""
    return [e for e in (eventkit.take(s) if took is None else took) if e.kind == ev.evt_reserveQuorum_tie_over]


def test_a_told_candidate_tie_ends_as_moved_when_serving_starts_and_never_after_the_return(box, monkeypatch):
    c = _Cand(box, monkeypatch)
    c.tie()
    c.run(T_TIE + 5)
    told = _tie_notes(c.s)
    assert told, "подготовка: тревога ничьей не пришла"
    c.s.reserve_set_in("taking")
    c.tick()
    assert not _over(c.s), "отбой «переехали» при приёме, который ещё срывается"
    c.s.reserve_set_in("serving")
    c.tick()
    over = _over(c.s)
    assert sorted(_addr(n.role) for n in over) == sorted(told), f"отбой не тем адресатам: {over}"
    assert {n.variant for n in over} == {"moved"}, f"исход отбоя при состоявшемся приёме: {over}"
    assert all(n.urgency == "critical" for n in over)
    assert c.s.reserve_quorum_tie_view("cand") == {}, "карточка при обслуживании показывает кончившуюся ничью"
    c.tick()
    c.run(60)
    assert not _over(c.s), "отбой ничьей повторился, пока пользователи здесь"
    c.b.advance(3 * 86400)
    c.s.reserve_set_in("idle")
    c.untie()
    c.tick()
    c.run(CLEAR + 10)
    over = _over(c.s)
    assert not over, f"после возврата — отбой ничьей прошлого эпизода: {over}"
    cand = c.s.__dict__.get("_rsv_qcand")
    assert cand is not None and not cand.tie_told, "кандидат после возврата держит ничью прошлого эпизода"


def test_an_untold_candidate_tie_ends_silently_with_the_move(box, monkeypatch):
    c = _Cand(box, monkeypatch)
    c.tie()
    c.run(T_TIE - 30)
    assert not _tie_notes(c.s), "подготовка: тревога раньше T_tie"
    c.s.reserve_set_in("taking")
    acts = c.tick()
    c.s.reserve_set_in("idle")
    c.untie()
    acts += c.tick() + c.run(CLEAR + 10)
    took = eventkit.take(c.s)
    assert not _over(c.s, took) and not _tie_notes(c.s, took=took) and not eventkit._notes(acts), \
        f"несказанная ничья дала уведомления: {took}"


# ── ничья, кончившаяся переездом: лидер ─────────────────────────────────────

@pytest.fixture()
def ld(mv, monkeypatch):
    w = _Lead(mv.svc, monkeypatch)
    w.start()
    return w


def test_a_told_leader_tie_ends_as_moved_when_the_users_leave_and_never_after_the_return(ld):
    ld.tie()
    ld.run(T_TIE + 5)
    assert _tie_notes(ld.s), "подготовка: тревога ничьей лидера не пришла"
    rm.go_away(ld.s)
    ld.run(30)
    over = _over(ld.s)
    assert [(_addr(n.role), n.variant) for n in over] == [(config.ADMIN_ID, "moved")], \
        f"отбой при уходе пользователей: {over}"
    assert over[0].urgency == "critical"
    assert ld.s.reserve_quorum_tie_view("lead") == {}, "карточка в отъезде показывает кончившуюся ничью"
    ld.s.reserve_set_out("home")
    ld.yes = ["b", "a1", "a2"]
    ld.gw_view(2, "see")
    ld.gw_view(3, "see")
    ld.run(CLEAR + 20)
    over = _over(ld.s)
    assert not over, f"после возврата — отбой ничьей прошлого эпизода: {over}"


def test_an_untold_leader_tie_ends_silently_with_the_move(ld):
    ld.tie()
    ld.run(T_TIE - 30)
    assert not _tie_notes(ld.s), "подготовка: тревога раньше T_tie"
    rm.go_away(ld.s)
    acts = ld.run(30)
    ld.s.reserve_set_out("home")
    ld.yes = ["b", "a1", "a2"]
    ld.gw_view(2, "see")
    ld.gw_view(3, "see")
    acts += ld.run(CLEAR + 20)
    took = eventkit.take(ld.s)
    assert not _over(ld.s, took) and not _tie_notes(ld.s, took=took) and not eventkit._notes(acts), \
        f"несказанная ничья дала уведомления: {took}"


# ── снятие кворума: память процесса ─────────────────────────────────────────

def test_unpairing_drops_the_candidate_and_leader_memory(box, monkeypatch):
    c = _Cand(box, monkeypatch)
    c.tie()
    c.run(T_TIE + 5)
    assert getattr(c.s.__dict__.get("_rsv_qcand"), "tie_told", False), "подготовка: ничья кандидата не сказана"
    c.s.__dict__["_quo_ltie"] = {"since": None, "told": True, "gone": None}   # как у лидера в ничьей
    c.s.__dict__["_quo_exec"] = {"stage": "points"}
    c.s.__dict__["_quo_took"] = {"l": "b", "e": 7, "nodes": ["b1"]}
    c.s.reserve_unpair("user")
    left = sorted(k for k in ("_rsv_qcand", "_quo_ltie", "_quo_exec", "_quo_took") if k in c.s.__dict__)
    assert not left, f"после снятия пары в памяти кворума осталось: {left}"


# ── причина «автоматический переезд невозможен» ─────────────────────────────

def test_the_auto_block_on_the_card_lives_while_its_cause_does(box, monkeypatch):
    c = _VoteCand(box, monkeypatch)
    # «Beta» не видят шлюзы, свой зонд её видит (случай 3), прошлый автоматический переезд был только что
    c.s.rsv_update("rsv_in", since=timeutil.now_iso(), ended_auto=True)
    c.view(1, "uns")
    c.view(2, "uns")
    c.tick()
    c.run(RF + 5)
    why = c.s.reserve_auto_block()
    assert why, "подготовка: интервал между переездами не мешает"
    assert c.s.reserve_card_data()["auto_block"] == why, "пока причина жива, карточка её не показывает"
    c.view(1, "see", since="2026-10-30T11:00:00+03:00")
    c.view(2, "see", since="2026-10-30T11:00:00+03:00")
    c.tick()
    c.b.advance(86400)
    c.run(30)
    assert c.s.reserve_auto_block() == "", "подготовка: что-то ещё мешает переезду"
    assert c.s.reserve_card_data()["auto_block"] == "", "карточка показывает давно ушедшую причину"


# ── «шлюз не на связи с резервом» снятого слота ─────────────────────────────

def test_a_removed_slot_takes_its_link_down_mark_with_it(both, monkeypatch):
    old = timeutil.to_iso(timeutil.now().replace(year=2025))
    snaps = {1: {"rsv": {"seen": "ok"}}, 2: {"rsv": {"seen": "down", "since": old}}}
    monkeypatch.setattr(both, "gwlink_snapshot", lambda slot: snaps.get(slot, {}))
    monkeypatch.setattr(both, "gwlink_session", lambda slot: {"since": "x", "caps": ["cfg1", "rsv1"] if slot != 3 else ["cfg1"]})
    eventkit.take(both)
    assert both.reserve_gw_links_tick() == []
    assert [n for n, *_ in eventkit.taken(both)] == [ev.evt_reservePair_gateway_link_down]
    dev = next(g.device_id for g in both.db.gateways() if g.id == 2)
    both.db.gateway_delete(2)
    assert not both.reserve_gw_links_tick() and not eventkit.take(both), "снятый слот дал уведомление"
    assert "2" not in (both.rsv_get("rsv_view").get("gw_down") or {}), "отметка снятого слота осталась"
    both.db.gateway_add(dev, "awglink2", 445, "10.99.99.4/30", slot_id=2)   # слот заново — другой шлюз
    assert both.reserve_gw_links_tick() == []
    got = [n for n, *_ in eventkit.taken(both)]
    assert got == [ev.evt_reservePair_gateway_link_down], f"новый шлюз слота не на связи с резервом — молчание: {got}"


# ── эпизод «вторая сторона ходит через мои шлюзы» ───────────────────────────

def test_a_new_since_of_the_peers_use_closes_the_old_episode_and_opens_a_new_one(rf):
    rp.settle(rf)
    first = "2026-10-30T10:00:00+03:00"
    rp.peer_rfp(rf, offer=False, why="peer", use=first)
    assert eventkit.names(rp.tick(rf)) == [ev.evt_reserveSwitch_rf_peer_in_use]
    second = "2026-10-30T12:00:00+03:00"
    rp.peer_rfp(rf, offer=False, why="peer", use=second)
    got = rp.tick(rf)
    assert eventkit.names(got) == [ev.evt_reserveSwitch_rf_peer_done, ev.evt_reserveSwitch_rf_peer_in_use], \
        f"новый эпизод не узнан: {eventkit.names(got)}"
    assert rf.reserve_rf_peer_episode()["since"] == second
    assert not rp.ticks(rf, 3), "уведомления эпизода повторились"


# ── «жду её слова» — одна строка на эпизод принятия ─────────────────────────

def test_the_adopt_wait_line_is_once_per_adoption_episode(mv, monkeypatch, caplog):
    svc = mv.svc
    monkeypatch.setattr(svc, "_quorum_adopted_idle_fact", lambda adopted: False)
    ld = types.SimpleNamespace(yes_count=lambda now: 3, v=4, fence_now=lambda now: None)

    def waits() -> int:
        return sum(1 for r in caplog.records
                   if r.funcName == "reserve_quorum_fence_apply" and r.levelno == logging.WARNING)

    def adopt() -> None:
        svc.reserve_quorum_adopt(svc.reserve_quorum_epoch() + 1, "b1")
        assert svc.db.jrn_meta()["holder"] == "peer", "подготовка: эпоха не принята"

    caplog.set_level(logging.INFO)
    adopt()
    for _ in range(3):
        assert svc.reserve_quorum_fence_apply("unfence", ld) == []
    assert waits() == 1, "строка ожидания не одна в эпизоде принятия"
    # эпизод кончился другим путём (эпоха вернулась без снятия ограждения), затем — новое принятие
    svc.rsv_update("rsv_qlog", adopted=None)
    svc.db.jrn_pass(holder="self", role="holder", why="тест: эпоха вернулась", fork_i=int(svc.db.jrn_meta()["applied"]))
    adopt()
    svc.reserve_quorum_fence_apply("unfence", ld)
    assert waits() == 2, "строка ожидания следующего эпизода принятия потеряна"
