"""Свой блок серверу (`gw.md` §12, §22 Г-6; `gw/keep/api.py`): не раньше ответа сервера на `hello` в этой сессии, по
расхождению с подтверждённым (и правкой мимо чата), счёт линка — не чаще `TRAFFIC_EVERY_S` с разбросом, не пока
висит вопрос; такт `gw.keep.sync` будится коммитами нижних; поля `hello`; состояние копии.

Цена ошибки: свежий агент шлёт умолчания до ответа сервера — затирает на сервере единственную копию настроек
переустановленного шлюза; правка порога уходит в копию только с тактом монитора (до трёх минут) или не уходит
вовсе; счёт линка шлётся на каждом такте; блок уходит, пока человек решает, взять ли копию с сервера.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.keep.model import TRAFFIC_EVERY_S
from awgbot.agent.wire.gwchan import keep

from ._make import JOB, OWN_CONF, SRV_CONF, WAKERS, items


def test_nothing_goes_before_the_server_answers_the_hello(rig):
    rig.scene.conf = dict(OWN_CONF)
    rig.tick()
    rig.open()
    rig.tick()
    assert rig.scene.blocks() == [], "блок ушёл до ответа сервера на hello"


def test_after_the_answer_the_own_block_goes_in_the_wire_form(rig):
    rig.scene.conf = dict(OWN_CONF)
    rig.session("ok", "")
    rig.tick()
    got = rig.scene.blocks()
    assert got, "после ответа сервера свой блок не ушёл"
    last = got[-1]
    it = keep.clean(last["items"])
    assert dict(it.conf) == OWN_CONF and it.mail is None, it
    assert last["hash"] == keep.print_(it) and last["v"] == keep.V
    assert set(it.fw) <= set(keep.FW_KEYS)


def test_keep_none_is_an_answer_too_and_the_own_block_goes(rig):
    rig.scene.conf = dict(OWN_CONF)
    rig.session("none")
    rig.tick()
    assert rig.scene.blocks(), "после keep_none свой блок не ушёл"


def test_a_confirmed_block_does_not_go_again(rig):
    rig.scene.conf = dict(OWN_CONF)
    rig.synced()
    n = len(rig.scene.blocks())
    rig.tick(seconds=60)
    rig.tick(seconds=60)
    assert len(rig.scene.blocks()) == n, "без изменений блок ушёл снова"


def test_the_same_print_on_the_hello_answer_sends_nothing(rig):
    rig.scene.conf = dict(OWN_CONF)
    sent = rig.synced()
    n = len(rig.scene.blocks())
    rig.close()
    rig.session("ok", keep.print_(sent))
    rig.tick()
    assert len(rig.scene.blocks()) == n, "сервер подтвердил тот же блок, а шлюз прислал его снова"


def test_a_setting_changed_past_the_chat_goes_on_the_next_tick(rig):
    rig.scene.conf = dict(OWN_CONF)
    rig.synced()
    rig.scene.conf["app.gateway.temp_alert_c"] = 85
    rig.tick()
    last = rig.scene.blocks()[-1]
    assert keep.clean(last["items"]).conf["app.gateway.temp_alert_c"] == 85


def test_a_closed_session_stops_sending_until_the_next_answer(rig):
    rig.scene.conf = dict(OWN_CONF)
    rig.synced()
    n = len(rig.scene.blocks())
    rig.close()
    rig.scene.conf["app.gateway.temp_alert_c"] = 85
    rig.tick()
    rig.open()
    rig.tick()
    assert len(rig.scene.blocks()) == n, "блок ушёл в сессии, где сервер ещё не ответил"
    rig.ok(keep.print_(items(OWN_CONF)))
    rig.tick()
    assert len(rig.scene.blocks()) > n


def test_the_sync_tick_does_what_tick_does(rig):
    rig.scene.conf = dict(OWN_CONF)
    rig.session("ok", "")
    rig.st.tick(JOB)
    assert rig.scene.blocks(), "такт gw.keep.sync не прислал блок"


@pytest.mark.parametrize("owner", WAKERS)
def test_a_commit_of_a_lower_owner_wakes_the_sync_tick(rig, owner):
    """Правка настройки владельца, ящика, SSH-доступа или памятки уходит серверу без ожидания такта монитора."""
    rig.st.commit_of(owner)
    assert JOB in rig.st.sched.woken(), f"коммит {owner} не будит {JOB}"


def test_a_commit_of_the_plumbing_does_not_wake_the_sync_tick(rig):
    """Счёт линка и перевыставление для SSH-доступа из копии идут по такту монитора (он и так зовёт `tick` после своей
    транзакции): побудка коммитом `gw.host` собирала бы блок дважды за такт — два обращения к службе хоста."""
    rig.st.commit_of("gw.host")
    assert JOB not in rig.st.sched.woken(), f"коммит gw.host будит {JOB}"


def test_nothing_goes_while_a_question_about_the_copy_hangs(rig):
    rig.scene.conf = dict(OWN_CONF)
    rig.open()
    rig.back(items(SRV_CONF), why="device")
    rig.scene.conf["app.gateway.temp_alert_c"] = 85
    rig.tick()
    assert rig.scene.blocks() == [], "блок ушёл, пока висит вопрос о копии"


# ── счёт линка ───────────────────────────────────────────────────────────────

def test_the_link_count_goes_not_more_often_than_the_period_with_its_spread(rig):
    rig.scene.conf = dict(OWN_CONF)
    rig.synced()
    n = len(rig.scene.blocks())
    rig.scene.rx += 50_000
    rig.tick(seconds=int(TRAFFIC_EVERY_S * 0.5))
    assert len(rig.scene.blocks()) == n, "счёт линка ушёл раньше срока"
    rig.tick(seconds=int(TRAFFIC_EVERY_S * 1.0))
    got = rig.scene.blocks()
    assert len(got) == n + 1, "счёт линка не ушёл после срока"
    assert got[-1]["traffic"]["rx"] == rig.scene.rx and got[-1]["traffic"]["month"] == rig.scene.month


def test_an_unchanged_link_count_does_not_go_after_the_period(rig):
    rig.scene.conf = dict(OWN_CONF)
    rig.synced()
    rig.tick(seconds=TRAFFIC_EVERY_S * 2)
    n = len(rig.scene.blocks())
    rig.tick(seconds=TRAFFIC_EVERY_S * 2)
    assert len(rig.scene.blocks()) == n, "счёт не вырос, а блок ушёл"


def test_the_count_of_a_new_month_goes_at_once(rig):
    """Счёт нового месяца начинается с нуля: ждать, пока он перерастёт прежний, нельзя."""
    rig.scene.rx, rig.scene.tx = 9_000, 9_000
    rig.scene.conf = dict(OWN_CONF)
    rig.synced()
    n = len(rig.scene.blocks())
    rig.scene.month, rig.scene.rx, rig.scene.tx = "2026-02", 5, 5
    rig.tick(seconds=60)
    got = rig.scene.blocks()
    assert len(got) == n + 1 and got[-1]["traffic"] == {"month": "2026-02", "rx": 5, "tx": 5}, got[-1:]


# ── поля hello и состояние ───────────────────────────────────────────────────

def test_a_clean_install_says_new_and_fresh_in_the_hello(rig):
    h = dict(rig.part().hello())
    assert h.get("keep_new") is True and h.get("keep_fresh") is True, h


def test_a_touched_install_is_new_but_not_fresh(rig):
    rig.scene.conf = {"app.gateway.temp_alert_c": 60}
    h = dict(rig.part().hello())
    assert h.get("keep_new") is True and h.get("keep_fresh") is False, h


def test_an_updated_agent_without_the_first_start_mark_is_not_new(tmp_path):
    """Отметки первого запуска нет (агент обновлён, а не поставлен) — установка не «новая»: иначе первый запуск после
    обновления сошёл бы за установку, и сервер молча вернул бы на шлюз свою копию."""
    from ._make import Rig
    r = Rig(tmp_path / "upd", first_start=None)
    h = dict(r.part().hello())
    assert h.get("keep_new") is False and h.get("keep_fresh") is False, h


def test_the_hello_after_the_end_of_the_pairing_carries_the_copy_fields(rig):
    """В сопряжении привет идёт без полей копии; сессия после его конца (фаза `done`) — с ними: этой сессии сервер
    возвращает блок слота переустановленного шлюза."""
    rig.scene.phase = "linked"
    assert not {"keep_hash", "keep_new", "keep_fresh"} & set(rig.part().hello())
    rig.scene.phase = "done"
    h = dict(rig.part().hello())
    assert {"keep_hash", "keep_new", "keep_fresh"} <= set(h), h
    assert h.get("keep_new") is True and h.get("keep_fresh") is True, h


def test_the_base_of_a_clean_install_is_a_start_step_after_the_first_start_mark(rig):
    from awgbot.agent.roles import GATEWAY_ORDER
    assert rig.st.start() == ("gw.keep.base",)
    order = list(GATEWAY_ORDER)
    assert order.index("gw.join") < order.index("gw.keep"), "мерило пишется раньше отметки первого запуска"


def test_an_edit_woken_before_the_first_session_does_not_pass_for_a_clean_install(rig):
    """Мерило чистоты пишется при старте, сразу за отметкой первого запуска: правка, разбудившая такт до первой
    сессии, уже не «как поставлено»."""
    rig.scene.conf = {"app.gateway.temp_alert_c": 61}
    rig.st.tick(JOB)
    h = dict(rig.part().hello())
    assert h.get("keep_new") is True and h.get("keep_fresh") is False, h


def test_after_the_first_confirmed_block_the_install_is_not_new(rig):
    rig.scene.conf = dict(OWN_CONF)
    sent = rig.synced()
    h = dict(rig.part().hello())
    assert h.get("keep_new") is False and h.get("keep_hash") == keep.print_(sent), h


def test_the_state_follows_sending_and_confirmation(rig):
    s = rig.api.state()
    assert (s.synced, s.acked, s.sent_at, s.fw_pending) == (False, False, None, False), s
    rig.scene.conf = dict(OWN_CONF)
    rig.session("ok", "")
    rig.tick()
    mid = rig.api.state()
    assert mid.sent_at == rig.clock.moment() and mid.acked is False, mid
    rig.ok(str(rig.scene.blocks()[-1]["hash"]))
    done = rig.api.state()
    assert done.synced is True and done.acked is True, done


def test_a_confirmation_of_another_print_is_not_an_ack(rig):
    rig.scene.conf = dict(OWN_CONF)
    rig.session("ok", "")
    rig.tick()
    rig.ok("fedcba9876543210")
    assert rig.api.state().acked is False


def test_a_restart_keeps_the_sync_state(rig):
    rig.scene.conf = dict(OWN_CONF)
    rig.synced()
    rig.restart()
    s = rig.api.state()
    assert s.synced is True and s.acked is True, s
    assert dict(rig.part().hello()).get("keep_new") is False


def test_mail_without_a_memo_never_goes_alone_and_with_the_memo_goes_whole(rig):
    """Свой ящик едет в копию вместе с памяткой «оставить своё» — пароль в блоке есть только у сервера своего
    шлюза."""
    from ._make import MAIL_PRINT, draft
    rig.scene.box = draft()
    rig.scene.memo["mail"] = MAIL_PRINT
    rig.session("ok", "")
    rig.tick()
    mail = keep.clean(rig.scene.blocks()[-1]["items"]).mail
    assert mail is not None and mail.get("keep") == MAIL_PRINT and mail.get("login") == "box@example.org", mail


def test_the_own_block_carries_the_saved_ssh_access_but_not_the_port(rig):
    from ._make import OWN_SAVED
    rig.scene.saved = OWN_SAVED
    rig.session("ok", "")
    rig.tick()
    fw = keep.clean(rig.scene.blocks()[-1]["items"]).fw
    assert fw and set(fw) <= set(keep.FW_KEYS) and "SSH_PORT" not in fw, fw
