"""Сессия сопряжения со шлюзом через слушатель слотов: первое слово, эфемерные ключи и код подтверждения, верный и
неверный код, предел сессий, шлюз другой линии и чужой формы на заявке, подтверждение и итог, срыв посередине.

Второй конец — подставной шлюз над настоящим проводом (`wire/gwchan/kinds`, `wire/sas`); транспорт слушателя —
место стенда S8 (`_make.dial`): пока его нет, тесты этого файла падают на подключении.

Цена ошибки: сервер принимает код, введённый к чужой заявке или с экрана другого шлюза, и отдаёт секреты и новые
ключи не той машине; неверный код не считается или считается бесконечно; шлюз другой линии не узнаёт, что ему
нужен другой выпуск, и стучится вечно; шлюзу 4.2 на линке заявки сервер что-то пишет — тот считает это сессией;
срыв сопряжения после кода оставляет строку слота, устройство-шлюз или линк без хозяина.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots import model as m
from awgbot.agent.wire import sas
from awgbot.proto.errors import ApiError
from awgbot.proto.release import LINE, VERSION

from .._make import link_name, why
from ._make import (JOIN_TTL_S, SESSIONS_MAX, UNDO, Session, code_for, expires_moment, first_of, link_steps,
                    pair_key, wrong_code)

PROGRESS = "evt_gateway_join_progress"


def _variants(w):
    return [e.variant for e in w.events("slots").of(PROGRESS)]


def _connected(w, **kw):
    """Заявка, шлюз пришёл: (заявка, шлюз, сессия, слово `join_eph`)."""
    j = w.issue(**kw).join
    gw = w.gws[j.slot]
    s = Session(w, gw, j.slot)
    eph = first_of(s.send(gw.join_hello(j.id)), "join_eph")
    return j, gw, s, eph


# ── первое слово и код ───────────────────────────────────────────────────────

def test_the_server_answers_the_join_hello_with_its_release_line_and_term(w):
    j, gw, s, eph = _connected(w)
    assert gw.first is not None and (gw.first.kind, gw.first.version, gw.first.line) == ("join_eph", VERSION, LINE)
    assert (eph.body["slot"], eph.body["until"]) == (1, expires_moment())
    assert not eph.body.get("accepted")


def test_the_gateway_coming_is_a_step_and_the_code_can_be_asked(w):
    j, *_ = _connected(w)
    assert _variants(w)[-1] == "connected"
    assert w.slots.join(1).state == "connected" and w.slots.join_wait(1, j.id) == "ask"


def test_both_sides_get_one_code(w):
    """Код сервера считается над теми же эфемерными ключами: введённый с экрана шлюза — принимается."""
    j, gw, s, eph = _connected(w)
    with w.acts():
        got = w.slots.join_code(1, j.id, code_for(gw, eph, j.id))
    assert got.result == "ok" and got.join is not None and got.join.state == "accepted"


def test_a_wrong_code_tells_the_gateway_the_tries_left(w):
    j, gw, s, eph = _connected(w)
    with w.acts():
        got = w.slots.join_code(1, j.id, wrong_code(code_for(gw, eph, j.id)))
    assert (got.result, got.left) == ("wrong", m.JOIN_TRIES - 1)
    assert first_of(s.read(), "join_wrong").body["left"] == m.JOIN_TRIES - 1
    wrong = [e for e in w.events("slots").of(PROGRESS) if e.variant == "wrong_code"]
    assert len(wrong) == 1 and wrong[0].fields["left"] == m.JOIN_TRIES - 1


def test_three_wrong_codes_close_the_join_at_once(w):
    """Правило 34: третья ошибка закрывает заявку сразу, линк — назад; верный код после неё не принят."""
    j, gw, s, eph = _connected(w)
    right = code_for(gw, eph, j.id)
    with w.acts():
        got = [w.slots.join_code(1, j.id, wrong_code(right)) for _ in range(m.JOIN_TRIES)]
    assert [(g.result, g.left) for g in got] == [("wrong", 2), ("wrong", 1), ("refused", 0)]
    assert got[-1].revert is not None and got[-1].revert.ok is True
    assert set(link_steps(w, link_name(1))) & UNDO
    assert first_of(s.read(), "join_refused").body["why"] == "code"
    with w.acts():
        assert w.slots.join_code(1, j.id, right).result == "gone"
    closed = [e for e in w.events("slots").of(PROGRESS) if e.variant == "closed"]
    assert [e.fields["close"] for e in closed] == ["code"]


def test_the_right_code_hands_secrets_under_the_pairing_key(w):
    """Правило 36: секреты и конфиг новых ключей в сессии сопряжения — под ключом сопряжения."""
    j, gw, s, eph = _connected(w)
    with w.acts():
        w.slots.join_code(1, j.id, code_for(gw, eph, j.id))
    got = s.read()
    kp = pair_key(gw, eph, j.id)
    box = sas.unseal(kp, str(first_of(got, "join_ok").body["box"]))
    assert isinstance(box, dict) and box, "ящик `join_ok` пуст или не открылся ключом сопряжения"
    nxt = first_of(got, "link_next")
    assert nxt.body.get("auto") == "join" and "box" in nxt.body and "conf" not in nxt.body, \
        "конфиг новых ключей ушёл в сессию сопряжения открытым текстом"
    assert isinstance(sas.unseal(kp, str(nxt.body["box"])), dict)


def test_the_right_code_makes_the_slot_and_its_gateway_device(w):
    j, gw, s, eph = _connected(w)
    with w.acts():
        w.slots.join_code(1, j.id, code_for(gw, eph, j.id))
    slot = w.slots.get(1)
    assert slot.usable is True, "слот, заведённый сопряжением, — «голая карточка»"
    assert w.devices.get(slot.device).gateway is True, "устройство нового слота не стало шлюзом"
    assert w.slots.by_device(slot.device) == 1
    assert "accepted" in _variants(w)


def test_the_code_belongs_to_its_join_only(w):
    j, gw, s, eph = _connected(w)
    with w.acts():
        got = w.slots.join_code(1, "f" * 16, code_for(gw, eph, j.id))
    assert got.result == "gone" and w.slots.join(1).state == "connected"


def test_after_the_code_cancel_is_refused(w):
    j, gw, s, eph = _connected(w)
    with w.acts():
        w.slots.join_code(1, j.id, code_for(gw, eph, j.id))
    with w.acts(), pytest.raises(ApiError) as e:
        w.slots.join_cancel(1, j.id)
    assert why(e) == ("failed", m.JOINED), "сопряжение отменено после принятого кода"
    assert w.slots.get(1).usable is True


# ── сессии и чужие стороны ───────────────────────────────────────────────────

def test_sessions_per_join_have_a_ceiling(w):
    """Правило 37: не больше предела сессий на заявку — дальше отказ `sessions`."""
    j = w.issue().join
    gw = w.gws[1]
    for _ in range(SESSIONS_MAX):
        s = Session(w, gw, 1)
        first_of(s.send(gw.join_hello(j.id)), "join_eph")
    s = Session(w, gw, 1)
    got = s.send(gw.join_hello(j.id))
    assert first_of(got, "join_refused").body["why"] == "sessions"


def test_a_hello_of_another_join_is_refused(w):
    w.issue()
    gw = w.gws[1]
    got = Session(w, gw, 1).send(gw.join_hello("f" * 16))
    assert first_of(got, "join_refused").body["why"] == "bad"


def test_a_gateway_of_another_line_gets_need_release_and_the_join_waits(w):
    """Правило 39: шлюзу формы 5.x другой линии — одно слово `need_release`, сессия закрыта, заявка до срока."""
    j = w.issue().join
    gw = w.gws[1]
    gw.line, gw.agent = "9.0.0", "9.0.0"
    s = Session(w, gw, 1)
    got = s.send(gw.join_hello(j.id))
    assert [x.kind for x in got] == ["need_release"]
    assert (got[0].body["need"], got[0].body["line"]) == (VERSION, LINE)
    assert s.conn.closed, "сессия шлюза другой линии осталась открытой"
    assert [x.id for x in w.slots.joins()] == [j.id], "заявка закрыта шлюзом другой линии"
    told = [e for e in w.events("slots").of(PROGRESS) if e.variant == "refused_release"]
    assert len(told) == 1 and (told[0].fields.get("version"), told[0].fields.get("need")) == ("9.0.0", VERSION)
    assert w.slots.list() == [], "сессия сопряжения перевела слот в «голую карточку»"


def test_a_foreign_hello_on_the_join_link_is_closed_silently_and_told_once(make):
    """Правило 52: чужая форма — ни байта ответа, заявке — `refused_release` без выпуска раз на заявку;
    поставщику чужой формы такая сессия не отдаётся."""
    w = make(foreign=True)
    w.issue()
    gw = w.gws[1]
    for _ in range(2):
        s = Session(w, gw, 1)
        assert s.raw(gw.hello_42()) == [], "сервер ответил приветствию чужой формы"
        assert s.conn.closed
    told = [e for e in w.events("slots").of(PROGRESS) if e.variant == "refused_release"]
    assert len(told) == 1 and told[0].fields.get("version") is None
    assert w.trail.of("foreign_hello.take") == [], "сессию сопряжения отдали поставщику чужой формы"


def test_after_a_restart_the_live_session_is_gone(w):
    j, gw, s, eph = _connected(w)
    right = code_for(gw, eph, j.id)
    w2 = w.restart()
    with w2.acts():
        assert w2.slots.join_code(1, j.id, right).result == "wait", "код принят без живой сессии сопряжения"


# ── итог и срыв ──────────────────────────────────────────────────────────────

def test_the_accepted_join_that_never_links_is_rolled_back_with_nothing_left(w):
    """Срыв после кода: за час линк не встал на новые ключи — заявка закрыта, строка слота и устройство, заведённое
    кодом, убраны, линк назад; событие срыва — один раз."""
    j, gw, s, eph = _connected(w)
    with w.acts():
        w.slots.join_code(1, j.id, code_for(gw, eph, j.id))
    made = w.slots.get(1).device
    w.trail.clear()
    w.clock.shift(seconds=JOIN_TTL_S + 60)
    w.tick("slots.liveness")
    w.tick("slots.liveness")
    assert w.slots.list() == [] and w.slots.joins() == []
    assert made not in {d.id for d in w.devices.all()}, "устройство, заведённое кодом, осталось без слота"
    assert set(link_steps(w, link_name(1))) & UNDO
    failed = w.events("slots").of("evt_gateway_join_failed")
    assert [e.variant for e in failed] == ["stuck"] and failed[0].fields.get("removed") is True


def test_the_finished_join_says_installed_once(w):
    """Подтверждение и итог: шлюз согласился на новые ключи (`link_ack ready`), пришёл обычной сессией и сказал
    `installed` — событие один раз, ход подключения кончился `done`, заявки больше нет. Догадка порядка: между
    `link_ack` и обычной сессией сервер сам шлёт `link_go` и фиксирует ключи (`link.slot_rekey(commit)`)."""
    j, gw, s, eph = _connected(w)
    with w.acts():
        w.slots.join_code(1, j.id, code_for(gw, eph, j.id))
    nxt = first_of(s.read(), "link_next")
    s.send(gw.word("link_ack", {"id": nxt.body["id"], "state": "ready"}))
    live = Session(w, gw, 1)                            # ключ канала — шлюзовая сторона линка после фиксации
    live.send(gw.hello())
    live.send(gw.word("installed"))
    live.send(gw.word("installed"))
    assert len(w.events("slots").of("evt_gateway_installed")) == 1, "«шлюз установлен» — не один раз"
    assert w.events("slots").of("evt_gateway_installed")[0].fields["slot"] == 1
    assert "done" in _variants(w) and w.slots.joins() == []
    assert w.slots.get(1).usable is True
