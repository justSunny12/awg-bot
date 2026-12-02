"""`gw.ask`: очередь вопросов, ответ на отпечаток, события «вопрос ждёт» и «вопрос снят», шаг старта.

Цена ошибки: администратор отвечает не на тот вопрос (порядок), принимает значение, которое сервер уже заменил
(отпечаток), второй клиент применяет ответ повторно; после перезапуска агента вопрос приходит в чат второй раз, а
после смены бота шлюза — не приходит вовсе; вопрос о копии настроек висит вместе с вопросом другого вида о том же.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.ask.model import ORDER, Answered
from awgbot.proto.errors import ApiError
from tests5.kit import refused

from ._make import (CLOSED, PENDING, PRINT_A, PRINT_B, STEP, Owner, ask_stand, deliver, events, question, rebuild)


# ── questions ────────────────────────────────────────────────────────────────

def test_without_questions_the_queue_is_empty(tmp_path):
    st, _ = ask_stand(tmp_path)
    assert st.api.questions() == []
    assert events(st) == [], "чтение очереди выпустило событие"


def test_the_queue_follows_the_order_whatever_the_owners_answer(tmp_path):
    """Владельцы стоят в сборке в своём порядке, а очередь — в порядке `ORDER`."""
    keep, cfg, rekey = Owner(("keep_dev", "keep_same")), Owner(("uplink", "admin", "mail")), Owner(("link",))
    st, _ = ask_stand(tmp_path, (keep, cfg, rekey))
    keep.hang(question("keep_same"))
    cfg.hang(question("mail"))
    cfg.hang(question("admin"))
    rekey.hang(question("link"))
    cfg.hang(question("uplink"))
    got = [q.section for q in st.api.questions()]
    assert got == ["link", "uplink", "admin", "mail", "keep_same"], got
    assert got == [s for s in ORDER if s in got]


def test_reading_the_queue_takes_nothing_away(tmp_path):
    """Чтение чистое (было: чтение снимало вопросы по дороге)."""
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    cfg.hang(question("mail"))
    assert [q.section for q in st.api.questions()] == ["mail"]
    assert [q.section for q in st.api.questions()] == ["mail"], "второе чтение очереди не видит вопроса"
    assert events(st) == []
    assert "answer" not in cfg.port.ops(), "чтение очереди ответило за человека"


def test_a_question_dropped_by_its_owner_is_not_in_the_queue(tmp_path):
    """Стоящее поправили руками: владелец больше его не называет — очередь тоже."""
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    cfg.hang(question("mail"))
    del cfg.hanging["mail"]
    assert st.api.questions() == []


def test_the_question_carries_the_server_print_and_its_kind(tmp_path):
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    q = rekey.hang(question("link", PRINT_B))
    assert st.api.questions() == [q]


# ── answer ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("accept", [True, False])
def test_an_answer_goes_to_the_owner_of_the_section_and_its_outcome_comes_back(tmp_path, accept):
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    cfg.hang(question("uplink"))
    got = st.api.answer("uplink", PRINT_A, accept)
    assert got == Answered(section="uplink", accepted=accept)
    assert cfg.port.calls_of("answer") == [{"section": "uplink", "server_print": PRINT_A, "accept": accept}]
    assert rekey.port.calls_of("answer") == [] and keep.port.calls_of("answer") == [], "ответ ушёл чужому владельцу"


def test_the_answer_closes_the_question_once(tmp_path):
    """Владелец, повесив вопрос, говорит о нём (`asked`); ответ снимает его одним событием."""
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    keep.hang(question("keep_dev"))
    st.api.asked("keep_dev")
    st.api.answer("keep_dev", PRINT_A, True)
    assert events(st) == [(PENDING, {"section": "keep_dev"}), (CLOSED, {"section": "keep_dev", "how": "answered"})], events(st)
    assert st.api.questions() == []


def test_the_second_client_gets_stale_and_nothing_is_applied_twice(tmp_path):
    """Чат бота шлюза и терминал ответили на один вопрос: решил первый, второму — `stale`."""
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    cfg.hang(question("admin"))
    st.api.asked("admin")
    assert st.api.answer("admin", PRINT_A, True).accepted is True
    e = refused(st.api.answer, "admin", PRINT_A, False)
    assert (e.name, e.data.get("why")) == ("failed", "stale"), e
    assert [k for k, _ in events(st)] == [PENDING, CLOSED], "второй ответ выпустил ещё одно событие"


def test_an_answer_to_another_server_value_is_stale(tmp_path):
    """Сервер прислал новое значение, а человек отвечал на прежнее — ответ не применяется, вопрос остаётся."""
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    cfg.hang(question("mail", PRINT_B))
    e = refused(st.api.answer, "mail", PRINT_A, True)
    assert (e.name, e.data.get("why")) == ("failed", "stale"), e
    assert [q.section for q in st.api.questions()] == ["mail"]
    assert events(st) == []


def test_an_answer_without_a_question_is_stale(tmp_path):
    st, _ = ask_stand(tmp_path)
    e = refused(st.api.answer, "link", PRINT_A, True)
    assert (e.name, e.data.get("why")) == ("failed", "stale"), e


def test_an_answer_for_a_section_no_owner_leads_is_stale(tmp_path):
    """Раздела нет ни у одного владельца (сборка без него) — ответ ничего не трогает."""
    st, _ = ask_stand(tmp_path, (Owner(("link",)),))
    e = refused(st.api.answer, "mail", PRINT_A, True)
    assert (e.name, e.data.get("why")) == ("failed", "stale"), e


def test_busy_plumbing_keeps_the_question(tmp_path):
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    cfg.hang(question("uplink"))

    def busy(section, server_print, accept):
        raise ApiError("busy", {"why": "applying"})
    cfg.outcome = busy
    e = refused(st.api.answer, "uplink", PRINT_A, True)
    assert (e.name, e.data.get("why")) == ("busy", "applying"), e
    assert [q.section for q in st.api.questions()] == ["uplink"], "занятая обвязка сняла вопрос"
    assert events(st) == []


def test_a_failed_acceptance_comes_back_with_its_code_and_the_system_texts(tmp_path):
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    cfg.hang(question("uplink"))

    def failed(section, server_print, accept):
        raise ApiError("failed", {"why": "uplink_reverted", "detail": "DUMMY no handshake", "back_detail": ""})
    cfg.outcome = failed
    e = refused(st.api.answer, "uplink", PRINT_A, True)
    assert e.name == "failed" and e.data == {"why": "uplink_reverted", "detail": "DUMMY no handshake",
                                             "back_detail": ""}, e.data


def test_an_accepted_mail_that_does_not_log_in_is_still_accepted_with_the_warning(tmp_path):
    """«Принято, но не работает»: значение записано, вход в ящик не вышел — ответ без отказа, с `warn`."""
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    cfg.hang(question("mail"))
    cfg.outcome = lambda section, server_print, accept: Answered(section="mail", accepted=True, warn="mail_check",
                                                                 detail="DUMMY auth failed")
    got = st.api.answer("mail", PRINT_A, True)
    assert got == Answered(section="mail", accepted=True, warn="mail_check", detail="DUMMY auth failed")


# ── asked / closed ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("section", list(ORDER))
def test_a_hanging_question_is_one_pending_event_for_its_section(tmp_path, section):
    st, ows = ask_stand(tmp_path)
    owner = next(o for o in ows if section in o.sections)
    owner.hang(question(section))
    st.api.asked(section)
    assert events(st) == [(PENDING, {"section": section})], events(st)


@pytest.mark.parametrize("how", ["answered", "server", "hand", "superseded", "expired"])
def test_a_closed_question_is_one_closed_event_with_how(tmp_path, how):
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    rekey.hang(question("link"))
    st.api.asked("link")
    del rekey.hanging["link"]
    st.api.closed("link", how)
    assert events(st) == [(PENDING, {"section": "link"}), (CLOSED, {"section": "link", "how": how})], events(st)


@pytest.mark.parametrize("old,new", [("keep_dev", "keep_same"), ("keep_same", "keep_dev")])
def test_a_settings_copy_question_of_another_kind_supersedes_the_previous_one(tmp_path, old, new):
    """Копия настроек другого вида пришла, пока висел вопрос о копии: прежний
    вопрос сворачивается с пометкой «вытеснен», в чате остаётся один вопрос о копии."""
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    keep.hang(question(old))
    st.api.asked(old)
    del keep.hanging[old]
    keep.hang(question(new, PRINT_B))
    st.api.asked(new)
    assert events(st) == [(PENDING, {"section": old}), (CLOSED, {"section": old, "how": "superseded"}),
                          (PENDING, {"section": new})], events(st)


def test_a_question_of_another_owner_supersedes_nothing(tmp_path):
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    keep.hang(question("keep_dev"))
    st.api.asked("keep_dev")
    cfg.hang(question("mail"))
    st.api.asked("mail")
    assert events(st) == [(PENDING, {"section": "keep_dev"}), (PENDING, {"section": "mail"})], events(st)


def test_the_same_settings_copy_question_again_closes_nothing(tmp_path):
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    keep.hang(question("keep_dev"))
    st.api.asked("keep_dev")
    keep.hang(question("keep_dev", PRINT_B))
    st.api.asked("keep_dev")
    assert CLOSED not in [k for k, _ in events(st)], "вопрос закрыл сам себя"


# ── announce и шаг старта ────────────────────────────────────────────────────

def test_the_start_step_is_declared_after_the_socket(tmp_path):
    st, _ = ask_stand(tmp_path)
    steps = {s.name: s for s in st.built.starts}
    assert STEP in steps, sorted(steps)
    assert steps[STEP].after_listen is True, "шаг объявления вопросов идёт до подъёма сокета"


def test_on_start_each_hanging_question_is_announced_once_in_order(tmp_path):
    """Агент поднялся, вопросы висят (их держат владельцы), очередь о них не говорит — по событию на каждый."""
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    keep.hang(question("keep_dev"))
    rekey.hang(question("link"))
    cfg.hang(question("admin"))
    assert st.start(after_listen=True) == (STEP,)
    assert events(st) == [(PENDING, {"section": "link"}), (PENDING, {"section": "admin"}),
                          (PENDING, {"section": "keep_dev"})], events(st)


def test_announce_answers_the_sections_it_spoke_of(tmp_path):
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    cfg.hang(question("mail"))
    keep.hang(question("keep_same"))
    assert st.api.announce() == ["mail", "keep_same"]


def test_a_question_already_told_is_not_repeated_on_an_ordinary_start(tmp_path):
    """Обычный старт (или второй вызов) не шлёт в чат то, что там уже есть."""
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    cfg.hang(question("uplink"))
    st.api.asked("uplink")
    assert st.api.announce() == [], "уже доставленный вопрос объявлен ещё раз"
    assert events(st) == [(PENDING, {"section": "uplink"})], events(st)


def test_announce_twice_tells_once(tmp_path):
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    rekey.hang(question("link"))
    assert st.api.announce() == ["link"]
    assert st.api.announce() == []
    assert events(st) == [(PENDING, {"section": "link"})], events(st)


def test_a_question_delivered_before_a_restart_is_not_repeated_after_it(tmp_path):
    """Что очередь уже говорит, модуль узнаёт из очереди, а не из памяти процесса: после перезапуска агента
    доставленный вопрос второй раз в чат не приходит, а новый — приходит."""
    st, ows = ask_stand(tmp_path)
    rekey, cfg, keep = ows
    cfg.hang(question("uplink"))
    st.api.asked("uplink")
    deliver(st)
    keep.hang(question("keep_dev"))
    st.events.clear()
    again = rebuild(st, ows)
    assert again.api.announce() == ["keep_dev"], "после перезапуска повторён доставленный вопрос или забыт новый"
    assert events(st) == [(PENDING, {"section": "keep_dev"})], events(st)


def test_after_a_bot_switch_the_hanging_questions_are_told_again(tmp_path):
    """Новый бот шлюза вопросов прежнего не показывал: `announce(again=True)` повторяет каждый висящий, который
    прежний бот доставил."""
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    cfg.hang(question("admin"))
    keep.hang(question("keep_dev"))
    st.api.asked("admin")
    st.api.asked("keep_dev")
    deliver(st)
    st.events.clear()
    assert st.api.announce(again=True) == ["admin", "keep_dev"]
    assert events(st) == [(PENDING, {"section": "admin"}), (PENDING, {"section": "keep_dev"})], events(st)


def test_after_a_bot_switch_a_question_not_yet_delivered_is_not_doubled(tmp_path):
    """Прежний бот вопрос не успел показать — строка ждёт в очереди, и её покажет новый бот: второй строки о том же
    очередь не получает."""
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    cfg.hang(question("admin"))
    st.api.asked("admin")
    st.events.clear()
    assert st.api.announce(again=True) == []
    assert events(st) == []


def test_closing_a_question_never_told_says_nothing(tmp_path):
    """«Вопрос снят» — только о вопросе, о котором человеку говорили «ждёт»: иначе в чате и в журнале появилось бы
    снятие того, чего человек не видел."""
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    st.api.closed("mail", "server")
    assert events(st) == []
    cfg.hang(question("mail"))
    st.api.asked("mail")
    st.api.closed("mail", "server")
    st.api.closed("mail", "server")
    assert events(st) == [(PENDING, {"section": "mail"}), (CLOSED, {"section": "mail", "how": "server"})], events(st)


def test_a_closed_question_is_not_told_again(tmp_path):
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    cfg.hang(question("mail"))
    st.api.asked("mail")
    del cfg.hanging["mail"]
    st.api.closed("mail", "server")
    st.events.clear()
    assert st.api.announce(again=True) == []
    assert events(st) == []


def test_a_question_closed_and_asked_again_is_told_again(tmp_path):
    """Вопрос сняли, а сервер прислал новое значение — это новый вопрос, о нём очередь ещё не говорит."""
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    cfg.hang(question("mail"))
    st.api.asked("mail")
    del cfg.hanging["mail"]
    st.api.closed("mail", "server")
    cfg.hang(question("mail", PRINT_B))
    assert st.api.announce() == ["mail"]


def test_without_questions_the_start_says_nothing(tmp_path):
    st, _ = ask_stand(tmp_path)
    st.start(after_listen=True)
    assert events(st) == []


# ── шлюз без бота ────────────────────────────────────────────────────────────

def test_the_module_does_not_depend_on_the_bot(tmp_path):
    """Шлюз без бота: тот же модуль, те же события (куда их деть — правило очереди), та же операция ответа
    с терминала; сборке модуля адаптер Telegram не нужен."""
    import inspect
    from awgbot.agent.gw.ask import build as ask_build
    params = set(inspect.signature(ask_build.build).parameters) - {"base"}
    assert not {p for p in params if "telegram" in p or "bot" in p}, params
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    cfg.hang(question("admin"))
    st.act_as("cli:root")
    assert st.api.answer("admin", PRINT_A, True).accepted is True


def test_events_carry_no_secret_and_no_value(tmp_path):
    """В событии вопроса — только раздел: ни значений, ни отпечатков (секретов в вопросе нет и в событии нет)."""
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    cfg.hang(question("mail"))
    st.api.asked("mail")
    for _, fields in events(st):
        assert set(fields) <= {"section", "how"}, fields
        assert PRINT_A not in map(str, fields.values())
