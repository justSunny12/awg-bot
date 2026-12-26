"""Сессия сопряжения со шлюзом через слушатель слотов: первое слово, эфемерные ключи и код подтверждения, верный и
неверный код, предел сессий, шлюз другой линии и приветствие не по форме на заявке, подтверждение и итог, срыв
посередине.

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
from .._pipe import wait
from ._make import (JOIN_TTL_S, SESSIONS_MAX, UNDO_NEW_FIRST, UNDO_REPLACE, Session, code_for, expires_moment, fields, first_of,
                    link_steps,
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


def test_a_key_that_gives_no_secret_is_refused_by_a_word(w):
    """Эфемерный ключ малого порядка: шлюз получает отказ словом, а не молча закрытую сбоем сессию."""
    j = w.issue().join
    gw = w.gws[j.slot]
    gw.eph_pub = bytes(32)
    assert first_of(Session(w, gw, j.slot).send(gw.join_hello(j.id)), "join_refused").body["why"] == "bad"
    assert w.slots.join(j.slot).state != "connected"


def test_the_gateway_coming_is_a_step_and_the_code_can_be_asked(w):
    j, *_ = _connected(w)
    assert _variants(w)[-1] == "connected"
    assert w.slots.join(1).state == "connected"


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
    assert UNDO_NEW_FIRST in link_steps(w, link_name(1))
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
    """Номер заявки в приветствии не тот (прежняя команда) — заявки нет: `gone`, как в 4.2.0 (`bad` — приветствие
    своей заявки без годного эфемерного ключа; словарь провода такого слова не пропустит)."""
    w.issue()
    gw = w.gws[1]
    got = Session(w, gw, 1).send(gw.join_hello("f" * 16))
    assert first_of(got, "join_refused").body["why"] == "gone"


@pytest.mark.parametrize("line,need", [("9.0.0", "9.0.0"), ("4.0.0", VERSION)])
def test_a_gateway_of_another_line_gets_need_release_and_the_join_waits(w, line, need):
    """Правило 39: шлюзу формы 5.x другой линии — одно слово `need_release` (выпуск и линия сервера), сессия
    закрыта, заявка до срока. В событии хода `need` — выпуск сервера, а если линия шлюза новее — она сама
    (`Pairing.refused`)."""
    j = w.issue().join
    gw = w.gws[1]
    gw.line, gw.agent = line, line
    s = Session(w, gw, 1)
    got = s.send(gw.join_hello(j.id))
    assert [x.kind for x in got] == ["need_release"]
    assert (got[0].body["need"], got[0].body["line"]) == (VERSION, LINE)
    assert s.conn.closed, "сессия шлюза другой линии осталась открытой"
    assert [x.id for x in w.slots.joins()] == [j.id], "заявка закрыта шлюзом другой линии"
    # заявке канал говорит после того, как закрыл сессию шлюза: событие — ждать, а не читать сразу
    told = wait(lambda: [e for e in w.events("slots").of(PROGRESS) if e.variant == "refused_release"])
    assert len(told) == 1 and (told[0].fields.get("version"), told[0].fields.get("need")) == (line, need)
    assert w.slots.list() == [], "сессия сопряжения перевела слот в «голую карточку»"


def test_a_hello_without_the_form_on_the_join_link_ends_like_any_hello_out_of_form(w, caplog):
    """Приветствие без постоянной части формы 5.x на линке заявки — приветствие не по форме: ни байта ответа,
    сессия закрыта, та же строка журнала, что у прочего не по форме; заявка ждёт, событий хода нет."""
    j = w.issue().join
    gw = w.gws[1]
    body = gw.hello_body(join=j.id)
    body.pop("line")
    body.pop("agent", None)
    s = Session(w, gw, 1)
    assert s.raw(gw.hello_raw(body)) == [], "сервер ответил приветствию не по форме"
    assert s.conn.closed
    got = [r.getMessage() for r in caplog.records if r.name == "awgbot.agent.slots" and "не по форме" in r.getMessage()]
    assert got and got[0].startswith("slots: канал — слот 1: приветствие не по форме"), got
    assert [x.id for x in w.slots.joins()] == [j.id], "заявка закрыта приветствием не по форме"
    assert "refused_release" not in _variants(w), "приветствие не по форме сочтено шлюзом другой линии"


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
    w.tick("slots.terms")
    w.tick("slots.terms")
    assert w.slots.list() == [] and w.slots.joins() == []
    assert made not in {d.id for d in w.devices.all()}, "устройство, заведённое кодом, осталось без слота"
    assert UNDO_NEW_FIRST in link_steps(w, link_name(1))
    failed = w.events("slots").of("evt_gateway_join_failed")
    assert [e.variant for e in failed] == ["stuck"] and failed[0].fields.get("removed") is True


def _finished(w, before_hello=None, **kw):
    """Подтверждение: шлюз согласился на новые ключи (`link_ack ready`), сервер ответил `link_go` и через срок
    переключился (такт по просьбе планировщику), шлюз пришёл обычной сессией новым ключом."""
    j, gw, s, eph = _connected(w, **kw)
    with w.acts():
        w.slots.join_code(1, j.id, code_for(gw, eph, j.id))
    nxt = first_of(s.read(), "link_next")
    got = s.send(gw.word("link_ack", {"id": nxt.body["id"], "state": "ready"}))
    assert first_of(got, "link_go").body["id"] == nxt.body["id"]
    assert w.due() == ["slots.rekey_commit"], "переключение не попрошено у планировщика"
    assert ("link.slot_rekey", "commit") in link_steps(w, link_name(1))
    assert s.conn.closed, "сессия сопряжения на ключах токена пережила переключение"
    live = Session(w, gw, 1)                            # ключ канала — шлюзовая сторона линка после фиксации
    if before_hello is not None:
        before_hello()
    live.send(gw.hello())
    return j, gw, live


def test_the_switch_after_the_code_is_linked_and_lifts_the_quarantine(w):
    j, gw, live = _finished(w)
    assert w.slots.join(1).state == "linked"
    assert _variants(w).count("linked") == 1
    assert w.events("slots").of("evt_gateway_rekey_done") == [], "смена после кода сказана как ручная"


def _transit(w):
    """Слоты 1–3 с VPN-транзитом и своими подсетями."""
    for n in (1, 2, 3):
        w.slot(n, lan=[f"192.168.{n}.0/24"], lan_mode=True)


def _neighbours(w, slot: int) -> list[int]:
    return [p.slot for p in w.slots.peers(slot).peers]


def test_a_slot_under_a_replace_join_is_out_of_the_transit_until_its_keys_are_fixed(w):
    _transit(w)
    _connected(w, kind="replace", slot=1)
    assert w.slots.get(1).replacing is True, "слот под заявкой замены не назван заменой"
    assert 1 not in _neighbours(w, 2), "слот в замене до фиксации ключей — сосед по связи подсетей"


def test_a_bad_slot_row_at_the_fix_does_not_keep_the_join_accepted(w, monkeypatch):
    """Строка слота не по форме при фиксации ключей замены: убрать отложенные конфиги не вышло — это строка журнала,
    а не сорванное открытие сессии (иначе сопряжение висит в `accepted` и откатывается сроком)."""
    from awgbot.agent.slots import _keylink

    def bad(ctx, slot, *a, **k):
        raise _keylink._bad(slot)
    _transit(w)
    _finished(w, before_hello=lambda: monkeypatch.setattr(_keylink, "slot_link", bad), kind="replace", slot=1)
    assert w.slots.join(1).state == "linked"


def test_a_replace_join_that_is_linked_brings_the_slot_back_to_the_transit(w):
    """Ключи зафиксированы (`linked`) — замена кончилась, хотя заявка ещё ждёт итога: слот снова сосед."""
    _transit(w)
    _finished(w, kind="replace", slot=1)
    assert w.slots.join(1).state == "linked"
    assert w.slots.get(1).replacing is False, "слот назван заменой после фиксации ключей"
    assert 1 in _neighbours(w, 2), "слот после фиксации ключей не вернулся в связь подсетей"


def test_the_finished_join_says_done_once(w):
    """Итог — `installed` нового шлюза: ход подключения кончился `done` один раз, заявки больше нет. Отдельного
    «шлюз установлен» у подключения командой нет — итог несёт сообщение подключения (как в 4.2.0)."""
    j, gw, live = _finished(w)
    live.send(gw.word("installed"))
    live.send(gw.word("installed"))
    assert _variants(w).count("done") == 1 and w.slots.joins() == []
    assert w.events("slots").of("evt_gateway_installed") == []
    assert w.slots.get(1).usable is True


def test_installed_without_a_join_is_told_once(w):
    gw = w.slot(1)
    live = Session(w, gw, 1)
    live.send(gw.hello())
    live.send(gw.word("installed"))
    live.send(gw.word("installed"))
    got = w.events("slots").of("evt_gateway_installed")
    assert [fields(e)["slot"] for e in got] == [1], "«шлюз настроен» — не один раз"


def test_join_done_of_its_join_finishes_and_is_answered(w):
    j, gw, live = _finished(w)
    got = live.send(gw.word("join_done", {"id": j.id}))
    assert first_of(got, "join_done_ok").body["id"] == j.id
    assert _variants(w).count("done") == 1 and w.slots.joins() == []


def test_a_linked_join_without_an_end_for_a_day_is_dropped_once(w):
    _finished(w)
    w.clock.shift(hours=24, seconds=60)
    w.tick("slots.terms")
    w.tick("slots.terms")
    failed = w.events("slots").of("evt_gateway_join_failed")
    assert [e.variant for e in failed] == ["stale"] and w.slots.joins() == []
    assert w.slots.get(1).usable is True, "запись без итога сняла и слот"


# ── ход сессий: переподключение и второй адрес ───────────────────────────────

def test_a_second_session_is_reconnected(w):
    j, gw, s, eph = _connected(w)
    again = Session(w, gw, 1)
    first_of(again.send(gw.join_hello(j.id)), "join_eph")
    assert _variants(w)[-1] == "reconnected"


def test_a_second_gateway_address_is_its_own_step(w):
    """Правило 37: второй адрес шлюза (по рукопожатию линка заявки) — отдельное событие `two_hosts`."""
    j = w.issue().join
    gw = w.gws[1]
    w.live(1, endpoint="198.51.100.7:40000")
    first_of(Session(w, gw, 1).send(gw.join_hello(j.id)), "join_eph")
    w.live(1, endpoint="203.0.113.9:40000")
    first_of(Session(w, gw, 1).send(gw.join_hello(j.id)), "join_eph")
    assert _variants(w)[-1] == "two_hosts"
    assert [h.addr for h in w.slots.join(1).hosts] == ["198.51.100.7", "203.0.113.9"]
    assert w.slots.join(1).hosts[-1].host == gw.host, "имя хоста из приветствия потеряно"


# ── слушатель встаёт сразу ───────────────────────────────────────────────────

def test_the_join_link_is_listened_at_once_after_the_command(w):
    """Слушатель уже идёт: шлюз, выполнивший команду сразу, приходит без такта живости и получает `join_eph`;
    отменённая заявка снимает слушатель её адреса тоже сразу."""
    w.listen()
    j = w.issue().join
    gw = w.gws[1]
    s = Session(w, gw, 1)
    first_of(s.send(gw.join_hello(j.id)), "join_eph")
    assert "slots.liveness" not in w.sched("slots").runs
    with w.acts():
        w.slots.join_cancel(1, j.id)
    assert w.pipe.wait_listening(w.srv_side(1), w.port, up=False), "слушатель отменённой заявки остался"


def test_a_break_between_the_fixed_keys_and_the_end_of_the_join_is_finished_by_the_next_hello(w, monkeypatch):
    """Агент упал на конце заявки, когда ключи уже встали: запись смены на месте — следующий `hello` доводит, а не
    срок «ключи не встали», который снял бы подключённый шлюз."""
    part = w.built.api._ctx.parts.join
    real = type(part).linked

    def broken(self, slot):
        raise RuntimeError("DUMMY")

    _, gw, _ = _finished(w, before_hello=lambda: monkeypatch.setattr(type(part), "linked", broken))
    assert w.slots.join(1).state == "accepted"
    monkeypatch.setattr(type(part), "linked", real)
    Session(w, gw, 1).send(gw.hello())
    assert w.slots.join(1).state == "linked", "заявка ждёт срока, который снимет подключённый шлюз"
    w.clock.shift(seconds=JOIN_TTL_S + 60)
    w.tick("slots.terms")
    assert [s.id for s in w.slots.list()] == [1]


def test_a_new_command_after_the_switch_of_the_keys_owes_nothing_to_the_first(w):
    """Сервер уже на постоянных ключах нового шлюза: отмена следующей команды возвращает его, а не убирает слот."""
    j, gw, s, eph = _connected(w)
    with w.acts():
        w.slots.join_code(1, j.id, code_for(gw, eph, j.id))
    nxt = first_of(s.read(), "link_next")
    s.send(gw.word("link_ack", {"id": nxt.body["id"], "state": "ready"}))
    w.due()
    device = w.slots.get(1).device
    again = w.issue("same", 1).join
    with w.acts():
        w.slots.join_cancel(1, again.id)
    assert w.slots.get(1).device == device
    assert link_steps(w, link_name(1))[-1] == UNDO_REPLACE
