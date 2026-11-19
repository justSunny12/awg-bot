"""`section_put`: раздел `reserve` поднимает, переподнимает и снимает линк к резерву; отказ подъёма раздел не
отвергает — повтор тактом раз в минуту; свои отметки хода новый документ не стирает; смена одних имён серверов —
не «сменилось» (уведомления «применено» о переименовании нет), но отпечаток стоящего — новый.

Цена ошибки: раздел, отвергнутый из-за временного отказа скрипта, — сервер шлёт документ по кругу, а линк к резерву
не поднимается до следующего документа (пользователи при переезде без пересылки); новый документ, стёрший
отметку открытия, — пересылка закрывается посреди переезда и уведомление о нём приходит второй раз.
"""
from __future__ import annotations

from awgbot.agent.wire.pair.guest import GwState

from . import _make as M


def test_the_first_section_raises_the_link_once(rig):
    put = rig.put()
    assert (put.changed, put.note) == (True, "up")
    assert rig.scene.ops("link.gw_rsv_up") == ["link.gw_rsv_up"]
    assert rig.api.link().pending is False


def test_a_new_name_only_is_not_a_change_but_a_new_print(rig):
    rig.put()
    before = rig.api.prints()[0]
    put = rig.put(M.section(name="Alpha2", peer_name="Gamma"))
    assert (put.changed, put.note) == (False, ""), "смена одних имён — не повод «применено» и не переподъём линка"
    assert rig.api.prints()[0] != before


def test_the_same_section_again_changes_nothing(rig):
    rig.put()
    put = rig.put()
    assert (put.changed, put.note) == (False, ""), "тот же раздел — стоящее не менялось"


def test_a_new_link_config_raises_the_link_again(rig):
    rig.put()
    put = rig.put(conf=M.rsv_conf(endpoint="198.51.100.21"))
    assert (put.changed, put.note) == (True, "reup")
    assert len(rig.host.calls_of("link.gw_rsv_up")) == 2


def test_no_section_removes_the_link(rig):
    rig.put()
    put = rig.api.section_put(None)
    assert (put.changed, put.note) == (True, "removed")
    assert [a["step"] for a in rig.host.calls_of("link.gw_rsv_put")][-1] == "remove"
    assert rig.api.link() is None and rig.api.tgvia() is None


def test_no_section_without_a_pair_is_no_change(rig):
    put = rig.api.section_put(None)
    assert put.changed is False


def test_a_link_that_did_not_come_up_keeps_the_section_and_says_it_will_retry(rig):
    rig.host.reset("link.gw_rsv_up").answer("link.gw_rsv_up", M.ran(why="link_down", text="DUMMY no handshake"))
    put = rig.put()
    assert put.changed is True and put.note == "link_failed", "отказ подъёма — итогом, а не отказом раздела"
    assert put.detail == "DUMMY no handshake", "текст системы — полем detail"
    link = rig.api.link()
    assert link is not None and link.pending is True, "раздел стоит, подъём ждёт повтора"
    assert rig.api.prints()[0] != "", "раздел принят: отпечаток стоящего — его"


def test_the_link_is_retried_once_a_minute_by_the_tick(rig):
    """Первый повтор — ближайшим тактом после отказа, дальше — не чаще раза в минуту, пока линк не встанет."""
    rig.host.reset("link.gw_rsv_up").answer("link.gw_rsv_up", M.ran(why="link_down"))
    rig.put()
    rig.tick(5)
    assert len(rig.host.calls_of("link.gw_rsv_up")) == 2, "после отказа — повтор ближайшим тактом"
    rig.tick(30)
    assert len(rig.host.calls_of("link.gw_rsv_up")) == 2, "раньше минуты подъём не повторяется"
    rig.host.reset("link.gw_rsv_up").answer_with("link.gw_rsv_up", rig.scene._up)
    rig.tick(31)
    assert len(rig.host.calls_of("link.gw_rsv_up")) == 3, "через минуту — повтор подъёма"
    assert rig.api.link().pending is False
    rig.tick(61)
    assert len(rig.host.calls_of("link.gw_rsv_up")) == 3, "поднятый линк больше не поднимается"


def test_the_document_keeps_the_open_mark_of_the_move(rig):
    """Свои отметки хода документ не стирает: открытая пересылка и уведомление о переезде переживают новый раздел."""
    rig.auth.answer = (M.RSV_IP,)
    rig.put()
    rsv = rig.guest()
    rsv.say(GwState(state="serving", move=7, reason="dead", e=M.E))
    rsv.sync()
    rig.tick()
    link = rig.api.link()
    assert link.open is True, "подготовка: пересылка открыта"
    since = link.open_since
    told = len(rig.events.of("evt_gateway_users_moved_to_reserve"))
    before = rig.api.prints()[0]
    rig.put(M.section(name="Alpha2"))
    assert rig.api.prints()[0] != before, "подготовка: стоит новый раздел"
    rig.tick(5)
    after = rig.api.link()
    assert after.open is True and after.open_since == since, "новый документ стёр отметку открытия"
    assert len(rig.events.of("evt_gateway_users_moved_to_reserve")) == told, "о том же переезде сказано снова"


def test_a_reserve_word_during_the_link_script_is_not_lost(rig):
    """Порядок «скрипт вне транзакции, затем свежее чтение и запись»: слово резерва, пришедшее, пока скрипт поднимал
    линк, не затирается записью раздела."""
    rig.auth.answer = (M.RSV_IP,)
    rig.put()
    rsv = rig.guest()
    rsv.say(GwState(state="idle", move=0, e=M.E))
    rsv.sync()

    def slow_up(conf, admin_ips):
        rsv.say(GwState(state="serving", move=9, reason="dead", e=M.E))
        rsv.sync()
        return M.ran("up")
    rig.host.reset("link.gw_rsv_up").answer_with("link.gw_rsv_up", slow_up)
    rig.put(M.section(conf=M.rsv_conf(endpoint="198.51.100.21")))
    rig.tick()
    assert rig.api.link().open is True, "слово резерва, пришедшее во время подъёма, потеряно"


def test_the_return_word_of_the_primary_asks_for_a_reresolve_of_the_uplink(rig):
    """Основа вернула пользователей — повод перерезолва аплинка (`gw.host.uplink_follow(name, expect)`)."""
    rig.put(M.section(state="away", move=5))
    rig.tick()
    before = len(rig.gw.calls_of("uplink_follow"))
    rig.put(M.section(state="idle", move=5))
    rig.tick(5)
    follows = rig.gw.calls_of("uplink_follow")[before:]
    named = [a for a in follows if a.get("name")]
    assert len(named) == 1, f"слово возврата — один повод перерезолва с именем: {follows}"
    assert (named[0]["name"], named[0]["expect"]) == (M.RECORD, M.PRIMARY_IP), \
        "возврат — аплинк на адрес своего сервера (`self` раздела) по записи"
