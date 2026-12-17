"""Смена ключей линка слота без шлюза на связи (`rekey`, `rekey_cancel`, `rekey_state`, `rekey_slots`, такт
`slots.terms`, перезапуск агента): старт, отказы, отзыв, срок без решения.

Цена ошибки: сервер переключает линк на новые ключи, пока шлюз о них не знает, — шлюз теряет связь до приезда
человека; две смены сразу путают ключи двух линков; смена начинается посреди подключения шлюза или обновления и
рвёт его; отказ службы хоста при чтении «идёт ли установка» считается «не идёт»; смена без решения висит вечно и
блокирует следующую; о сроке сказано на каждом такте.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots import model as m
from awgbot.core.model import Ran
from awgbot.core.update.model import UpdateState
from awgbot.proto.errors import ApiError
from tests5.kit import refused

from .._make import link_name, why
from ..join._make import REKEY_TTL_H, fields, link_steps

EXPIRED = "evt_gateway_rekey_expired"


def _rekey(w, n=1):
    with w.acts():
        return w.slots.rekey(n)


# ── старт ────────────────────────────────────────────────────────────────────

def test_the_new_keys_are_staged_beside_the_live_ones(w):
    """Правило 42: живые ключи не тронуты, пока шлюз не согласился — только `stage`, без `commit`."""
    w.slot(1)
    w.trail.clear()
    got = _rekey(w)
    assert link_steps(w, link_name(1)) == [("link.slot_rekey", "stage")], "сервер переключил линк без согласия шлюза"
    assert got.sent is False, "предложение «ушло» шлюзу, которого нет на связи"
    assert got.rekey.busy is True and got.rekey.stage == "staged"
    assert got.rekey.auto == "", "ручная смена названа сменой без вопроса"


def test_the_staged_link_carries_the_prefixes_of_the_neighbours(w):
    """Подсети соседей в шлюзовой стороне линка — их префиксы целиком (как документ шлюзу), а не адреса подсетей."""
    w.slot(1, lan=["192.168.1.0/24"], lan_mode=True)
    w.slot(2, lan=["192.168.2.0/24"], lan_mode=True)
    w.trail.clear()
    _rekey(w)
    staged = [a["link"] for who, name, a in w.trail.calls
              if who == "core" and name == "link.slot_rekey" and a.get("step") == "stage"]
    assert len(staged) == 1
    want = {str(n) for n in w.slots.lan(1).peer_nets}
    assert want and {str(n) for n in staged[0].peer_lan_nets} == want, "линк несёт не префиксы соседей"


def test_the_state_reads_the_change_in_progress(w):
    w.slot(1)
    started = _rekey(w)
    assert w.slots.rekey_state(1) == started.rekey
    assert w.slots.link(1).rekey == started.rekey
    assert w.slots.rekey_state(1).since is not None


def test_a_record_of_a_stage_that_is_gone_is_not_a_change(w):
    """Запись стадии `asked` (сборка, где шлюз спрашивал человека): смена не идёт, шлюзу не предлагается, согласие
    на неё не переключает, новую начать можно — она запись перезаписывает."""
    from ..join._make import Session, first_of
    gw = w.slot(1)
    ctx = w.built.api._ctx
    with ctx.store.tx():
        ctx.store.state.put_json("gwlink_rekey", {"id": "a" * 12, "state": "asked", "fp": "f" * 16,
                                                  "at": w.clock.moment(), "auto": "", "i1": ""}, 1)
    got = w.slots.rekey_state(1)
    assert got.busy is False and got.stage == ""
    s = Session(w, gw, 1)
    assert [m for m in s.send(gw.hello()) if m.kind == "link_next"] == []
    assert [m for m in s.send(gw.word("link_ack", {"id": "a" * 12, "state": "ready"})) if m.kind == "link_go"] == []
    started = _rekey(w)
    assert started.rekey.stage == "staged" and first_of(s.read(), "link_next").body["id"] != "a" * 12


def test_one_change_at_a_time_on_the_server(w):
    """Правило 45: одна смена ключей на сервер — второй слот получает `rekey_active` с номером занятого."""
    w.slot(1)
    w.slot(2)
    _rekey(w, 1)
    for n in (1, 2):
        with w.acts(), pytest.raises(ApiError) as e:
            w.slots.rekey(n)
        assert why(e) == ("failed", m.REKEY_ACTIVE) and e.value.data.get("slot") == 1
    assert w.slots.rekey_state(2).busy is False


def test_no_change_during_a_join(w):
    w.slot(1)
    w.issue("replace", 1)
    w.trail.clear()
    with w.acts(), pytest.raises(ApiError) as e:
        w.slots.rekey(1)
    assert why(e) == ("busy", m.JOINING)
    assert "link.slot_rekey" not in w.trail.names("core")


def test_no_change_during_the_fleet(w):
    w.slot(1)
    w.up.set("releases.running", True)
    with w.acts(), pytest.raises(ApiError) as e:
        w.slots.rekey(1)
    assert why(e) == ("busy", m.FLEET)
    assert "link.slot_rekey" not in w.trail.names("core")


def test_no_change_during_an_install(w):
    w.slot(1)
    w.host_answer("update.state", UpdateState(busy=True))
    with w.acts(), pytest.raises(ApiError) as e:
        w.slots.rekey(1)
    assert why(e) == ("busy", m.INSTALLING)
    assert "link.slot_rekey" not in w.trail.names("core")


def test_an_unknown_install_state_is_not_free(w):
    w.slot(1)
    w.host_refuse("update.state", "unavailable", why="connect")
    with w.acts():
        e = refused(w.slots.rekey, 1)
    assert (e.name, e.data.get("op")) == ("unavailable", "update.state")
    assert "link.slot_rekey" not in w.trail.names("core")
    assert w.slots.rekey_state(1).busy is False


def test_a_refused_stage_starts_nothing(w):
    w.slot(1)
    w.host_answer("link.slot_rekey", lambda **a: Ran(end="refused", why="conf_incomplete", text="DUMMY")
                  if a["step"] == "stage" else Ran(end="ok", how="dropped"))
    with w.acts():
        e = refused(w.slots.rekey, 1)
    assert (e.name, e.data.get("op"), e.data.get("why")) == ("unavailable", "link.slot_rekey", "conf_incomplete")
    assert w.slots.rekey_state(1).busy is False, "смена «идёт» после отказа выпустить ключи"
    w.host_heal("link.slot_rekey")
    assert _rekey(w).rekey.busy is True, "после отказа новая смена не начинается"


def test_rekey_of_a_missing_slot(w):
    with w.acts(), pytest.raises(ApiError) as e:
        w.slots.rekey(3)
    assert why(e) == ("failed", m.NO_SLOT)


# ── перечень ─────────────────────────────────────────────────────────────────

def test_the_list_names_usable_slots_on_a_device(w):
    w.slot(1)
    w.slot(2)
    assert sorted(w.slots.rekey_slots()) == [1, 2]


def test_no_slots_no_list(w):
    assert w.slots.rekey_slots() == []


# ── отзыв ────────────────────────────────────────────────────────────────────

def test_cancel_drops_the_new_keys_and_frees_the_server(w):
    w.slot(1)
    w.slot(2)
    _rekey(w, 1)
    w.trail.clear()
    with w.acts():
        assert w.slots.rekey_cancel(1) is None
    steps = link_steps(w, link_name(1))
    assert steps and steps[0][0] == "link.slot_rekey" and steps[0][1] in ("drop", "revert"), steps
    assert ("link.slot_rekey", "commit") not in steps
    assert w.slots.rekey_state(1).busy is False
    assert _rekey(w, 2).rekey.busy is True, "после отзыва сервер всё ещё занят сменой"


def test_cancel_without_a_change_does_nothing(w):
    w.slot(1)
    w.trail.clear()
    with w.acts():
        w.slots.rekey_cancel(1)
    assert w.trail.names("core") == []


def test_cancel_is_not_told_as_a_gateway_answer(w):
    w.slot(1)
    _rekey(w)
    with w.acts():
        w.slots.rekey_cancel(1)
    kinds = [k for k, _ in w.events("slots").kinds()]
    assert not [k for k in kinds if k.startswith("evt_gateway_rekey_")], "отзыв человеком — событием «шлюз ответил»"


# ── срок ─────────────────────────────────────────────────────────────────────

def test_a_change_without_a_decision_expires_once(w):
    """Смена без решения шлюза дольше суток снимается тактом: новые ключи прочь, событие один раз."""
    w.slot(1)
    _rekey(w)
    w.clock.shift(hours=REKEY_TTL_H - 1)
    w.tick("slots.terms")
    assert w.slots.rekey_state(1).busy is True, "смена снята раньше срока"
    w.trail.clear()
    w.clock.shift(hours=2)
    w.tick("slots.terms")
    w.tick("slots.terms")
    assert w.slots.rekey_state(1).busy is False
    steps = link_steps(w, link_name(1))
    assert ("link.slot_rekey", "commit") not in steps and any(s[0] == "link.slot_rekey" for s in steps)
    got = w.events("slots").of(EXPIRED)
    assert len(got) == 1 and fields(got[0]) == {"slot": 1}, "о сроке смены — не один раз"


# ── перезапуск ───────────────────────────────────────────────────────────────

def test_a_restart_before_the_switch_keeps_the_change_open(w):
    """Шаг старта: незавершённая смена до переключения сервера остаётся вопросом (ключи живые не тронуты)."""
    w.slot(1)
    started = _rekey(w)
    w2 = w.restart()
    assert w2.slots.rekey_state(1).stage == started.rekey.stage and w2.slots.rekey_state(1).busy is True
    assert ("link.slot_rekey", "commit") not in link_steps(w2, link_name(1))
    assert w2.events("slots").of("evt_gateway_rekey_failed") == []
