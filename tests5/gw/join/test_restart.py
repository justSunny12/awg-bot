"""Перезапуски вокруг сопряжения: отказ сервера переживает перезапуск агента, конец сопряжения открывает новую сессию
с полями копии настроек, повтор той же команды после перезагрузки хоста ставит линк по токену заново.

Цена ошибки: после отказа сервера и перезапуска агента шлюз снова стучится по ключам токена до новой команды;
сессия, в которой кончилось сопряжение, живёт без обмена копией настроек — возврат блока слота ждёт случайного
обрыва канала (часы или дни); после перезагрузки хоста посреди сопряжения линка по токену нет, а повтор той же
команды его не ставит — подключение не доходит до кода.
"""
from __future__ import annotations

from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import HostRefusal

from ._make import JID, JID2, SERVER, ServerSide, linked, paired, restart, server_word, token


def _refused(w) -> None:
    paired(w.st, w.scene, w.p)
    w.p.word("join_refused", server_word("join_refused", {"why": "code"}))
    assert w.scene.holds == [False, True], "подготовка: отказ остановил подключения"


# ── отказ сервера и перезапуск ───────────────────────────────────────────────
def test_a_restart_after_a_refusal_holds_the_channel_at_start(w):
    """Остановка подключений — память процесса канала: шаг старта восстанавливает её до первой попытки."""
    _refused(w)
    w.scene.holds.clear()
    p2 = restart(w.st, w.scene)
    p2.start()
    assert w.scene.holds == [True], "после перезапуска шлюз снова стучится к серверу, отказавшему в сопряжении"


def test_after_the_restart_a_new_command_lets_the_channel_connect_again(w):
    _refused(w)
    p2 = restart(w.st, w.scene)
    p2.start()
    assert p2.api.begin(token(w.st.clock, join_id=JID2)).phase == "pairing"
    assert w.scene.holds[-1] is False, "новая команда не сняла остановку подключений"


def test_a_restart_outside_a_refusal_does_not_hold_the_channel(w):
    linked(w.st, w.scene, w.p)
    holds = list(w.scene.holds)
    p2 = restart(w.st, w.scene)
    p2.start()
    assert w.scene.holds == holds, "шаг старта остановил подключения без отказа сервера"


# ── конец сопряжения и копия настроек ───────────────────────────────────────
def test_the_end_of_the_pairing_in_this_session_reconnects_on_join_done_ok(w):
    """Привет сессии, где кончилось сопряжение, шёл без полей копии: ответ сервера на конец сопряжения — новая сессия
    (с полями копии), после записи «принято» (следующая сессия `join_done` не повторяет)."""
    linked(w.st, w.scene, w.p)
    w.p.part.opened(SERVER)
    assert w.p.api.doc_applied() is True
    before = w.scene.reconnects
    w.p.word("join_done_ok", server_word("join_done_ok", {"id": JID}))
    assert w.scene.reconnects == before + 1, "сессия без полей копии настроек осталась жить"
    w.p.part.opened(SERVER)
    assert len(w.scene.said("join_done")) == 1, "конец сопряжения повторён после переподключения"


def test_the_end_confirmed_in_a_later_session_does_not_reconnect(w):
    """Конец сопряжения подтверждён в более поздней сессии — её привет уже с полями копии: переподключаться незачем."""
    linked(w.st, w.scene, w.p)
    w.p.part.opened(SERVER)
    w.p.api.doc_applied()
    w.p.part.closed()
    w.p.part.opened(SERVER)                                # новая обычная сессия — `join_done` снова
    before = w.scene.reconnects
    w.p.word("join_done_ok", server_word("join_done_ok", {"id": JID}))
    assert w.scene.reconnects == before, "переподключение сессии, чей привет уже нёс поля копии"


def test_the_end_confirmed_after_a_restart_does_not_reconnect(w):
    linked(w.st, w.scene, w.p)
    w.p.part.opened(SERVER)
    w.p.api.doc_applied()
    p2 = restart(w.st, w.scene)
    p2.part.opened(SERVER)
    before = w.scene.reconnects
    p2.word("join_done_ok", server_word("join_done_ok", {"id": JID}))
    assert w.scene.reconnects == before


def test_a_repeated_join_done_ok_reconnects_once(w):
    linked(w.st, w.scene, w.p)
    w.p.part.opened(SERVER)
    w.p.api.doc_applied()
    before = w.scene.reconnects
    w.p.word("join_done_ok", server_word("join_done_ok", {"id": JID}))
    w.p.word("join_done_ok", server_word("join_done_ok", {"id": JID}))
    assert w.scene.reconnects == before + 1


# ── повтор команды после перезагрузки хоста ──────────────────────────────────
def test_the_same_command_without_the_link_on_the_host_puts_the_link_again(w):
    """После перезагрузки хоста линка по токену нет: повтор той же команды ставит его заново — тем же конфигом, с той
    же записью и эфемерным ключом (код на экране тот же), попытка подключения — сразу."""
    tok = token(w.st.clock)
    w.p.api.begin(tok)
    hello = dict(w.p.part.hello())
    w.p.word("join_eph", ServerSide(hello).eph_word(w.st.clock))
    before = w.p.api.progress()
    reconnects = w.scene.reconnects
    w.scene.link_absent = True
    again = w.p.api.begin(tok)
    assert len(w.scene.quarantine) == 2, "повтор той же команды без линка на хосте линк не поставил"
    assert w.scene.quarantine[1] == w.scene.quarantine[0]
    assert again == before and dict(w.p.part.hello()).get("eph") == hello["eph"]
    assert w.scene.reconnects == reconnects + 1


def test_an_unknown_link_is_not_put_again(w):
    """Служба хоста не ответила на обход — «не узнать», а не «линка нет»: живой линк сопряжения не переставляется."""
    tok = token(w.st.clock)
    w.p.api.begin(tok)
    w.scene.probe_error = HostRefused(HostRefusal(op="link.gw_state", code="unavailable", why="connect",
                                                  detail="DUMMY"))  # type: ignore[arg-type]
    w.p.api.begin(tok)
    assert len(w.scene.quarantine) == 1


def test_after_the_code_the_same_command_does_not_touch_the_link(w):
    """Только фаза `pairing`: после верного кода линк ведёт смена ключей."""
    tok = token(w.st.clock)
    w.p.api.begin(tok)
    srv = ServerSide(dict(w.p.part.hello()))
    w.p.word("join_eph", srv.eph_word(w.st.clock))
    w.p.word("join_ok", srv.ok_word())
    w.scene.link_absent = True
    w.p.api.begin(tok)
    assert len(w.scene.quarantine) == 1
