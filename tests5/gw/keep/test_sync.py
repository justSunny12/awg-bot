"""Свой блок серверу (`gw/keep/api.py`): не раньше ответа сервера на `hello` в этой сессии, по
расхождению с подтверждённым (и правкой SSH-доступа мимо чата — шагом после такта монитора), счёт линка — не чаще
`TRAFFIC_EVERY_S` с разбросом, вопроса о копии не ждёт; поля `hello`; состояние копии.

Цена ошибки: свежий агент шлёт умолчания до ответа сервера — затирает на сервере единственную копию настроек
переустановленного шлюза; правка SSH-доступа не уходит в копию; счёт линка шлётся на каждом такте; своё после
блока с сервера ждёт ответа человека, которого никто не спросит.
"""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from awgbot.agent.gw.keep.model import TRAFFIC_EVERY_S
from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import keep

from ._make import MONTH, OWN_FW, OWN_SAVED, SRV_FW, SRV_SAVED, TOUCHED, items

ALLOW_MAX = 256                                 # записей списка входа у службы хоста


def _takes_the_block_of_this_machine(rig) -> bool:
    """Чистоту установки шлюз считает сам: блок этой машины с сервера (`keep_back{same}`) ложится только на чистую."""
    rig.open()
    rig.back(items(SRV_FW), why="same")
    return rig.scene.saved == SRV_SAVED


def test_nothing_goes_before_the_server_answers_the_hello(rig):
    rig.scene.saved = OWN_SAVED
    rig.tick()
    rig.open()
    rig.tick()
    assert rig.scene.blocks() == [], "блок ушёл до ответа сервера на hello"


def test_after_the_answer_the_own_block_goes_in_the_wire_form(rig):
    rig.scene.saved = OWN_SAVED
    rig.session("ok", "")
    rig.tick()
    got = rig.scene.blocks()
    assert got, "после ответа сервера свой блок не ушёл"
    last = got[-1]
    it = keep.clean(last["items"])
    assert dict(it.fw) == OWN_FW, it
    assert last["hash"] == keep.print_(it) and last["v"] == keep.V
    assert set(it.fw) <= set(keep.FW_KEYS)


def test_keep_none_is_an_answer_too_and_the_own_block_goes(rig):
    rig.scene.saved = OWN_SAVED
    rig.session("none")
    rig.tick()
    assert rig.scene.blocks(), "после keep_none свой блок не ушёл"
    assert rig.scene.calls("gwhost.month_merge") == []


def test_keep_none_with_the_month_count_continues_it_and_the_own_block_goes(rig):
    """Замена без переноса настроек: сервер отвечает `keep_none` со счётом месяца прежнего устройства — счёт
    продолжается, своё уходит сразу."""
    rig.scene.saved = OWN_SAVED
    rig.open()
    rig.word("keep_none", {"traffic": {"month": MONTH, "rx": 500, "tx": 600}})
    assert rig.scene.calls("gwhost.month_merge") == [{"month": MONTH, "rx": 500, "tx": 600}]
    assert rig.scene.blocks(), "после keep_none свой блок не ушёл"


def test_a_confirmed_block_does_not_go_again(rig):
    rig.scene.saved = OWN_SAVED
    rig.synced()
    n = len(rig.scene.blocks())
    rig.tick(seconds=60)
    rig.tick(seconds=60)
    assert len(rig.scene.blocks()) == n, "без изменений блок ушёл снова"


def test_the_same_print_on_the_hello_answer_sends_nothing(rig):
    rig.scene.saved = OWN_SAVED
    sent = rig.synced()
    n = len(rig.scene.blocks())
    rig.close()
    rig.session("ok", keep.print_(sent))
    rig.tick()
    assert len(rig.scene.blocks()) == n, "сервер подтвердил тот же блок, а шлюз прислал его снова"


def test_ssh_access_changed_past_the_chat_goes_on_the_next_tick(rig):
    rig.scene.saved = OWN_SAVED
    rig.synced()
    rig.scene.saved = TOUCHED
    rig.tick()
    last = rig.scene.blocks()[-1]
    assert keep.clean(last["items"]).fw["ADMIN_IPS_EXTRA"] == "192.0.2.8"


def test_a_closed_session_stops_sending_until_the_next_answer(rig):
    rig.scene.saved = OWN_SAVED
    rig.synced()
    n = len(rig.scene.blocks())
    rig.close()
    rig.scene.saved = TOUCHED
    rig.tick()
    rig.open()
    rig.tick()
    assert len(rig.scene.blocks()) == n, "блок ушёл в сессии, где сервер ещё не ответил"
    rig.ok(keep.print_(items(OWN_FW)))
    rig.tick()
    assert len(rig.scene.blocks()) > n


def test_the_module_has_no_tick_of_its_own(rig):
    """Блок зависит только от SSH-доступа (файл хоста) и счёта линка — оба замечает такт монитора, который и зовёт
    `tick`: своему такту будиться нечем."""
    assert rig.st.built.jobs == (), rig.st.built.jobs


@pytest.mark.parametrize("why", ["device", "same"])
def test_the_own_block_does_not_wait_for_a_question_after_a_server_block(rig, why):
    rig.scene.saved = TOUCHED
    rig.open()
    rig.back(items(SRV_FW), why=why)
    assert rig.scene.blocks(), "после блока с сервера своё не ушло"
    sent = len(rig.scene.blocks())
    rig.scene.saved = OWN_SAVED
    rig.tick()
    assert len(rig.scene.blocks()) == sent + 1, "правка после блока с сервера не ушла тактом"
    assert dict(keep.clean(rig.scene.blocks()[-1]["items"]).fw) == OWN_FW


# ── счёт линка ───────────────────────────────────────────────────────────────

def test_the_link_count_goes_not_more_often_than_the_period_with_its_spread(rig):
    rig.scene.saved = OWN_SAVED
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
    rig.scene.saved = OWN_SAVED
    rig.synced()
    rig.tick(seconds=TRAFFIC_EVERY_S * 2)
    n = len(rig.scene.blocks())
    rig.tick(seconds=TRAFFIC_EVERY_S * 2)
    assert len(rig.scene.blocks()) == n, "счёт не вырос, а блок ушёл"


def test_the_count_of_a_new_month_goes_at_once(rig):
    """Счёт нового месяца начинается с нуля: ждать, пока он перерастёт прежний, нельзя."""
    rig.scene.rx, rig.scene.tx = 9_000, 9_000
    rig.scene.saved = OWN_SAVED
    rig.synced()
    n = len(rig.scene.blocks())
    rig.scene.month, rig.scene.rx, rig.scene.tx = "2026-02", 5, 5
    rig.tick(seconds=60)
    got = rig.scene.blocks()
    assert len(got) == n + 1 and got[-1]["traffic"] == {"month": "2026-02", "rx": 5, "tx": 5}, got[-1:]


# ── поля hello и состояние ───────────────────────────────────────────────────

def test_a_clean_install_says_new_in_the_hello_and_takes_the_block_of_this_machine(rig):
    h = dict(rig.part().hello())
    assert h.get("keep_new") is True and "keep_fresh" not in h, h
    assert _takes_the_block_of_this_machine(rig)


def test_a_touched_install_is_new_but_keeps_its_own(rig):
    rig.scene.saved = TOUCHED
    h = dict(rig.part().hello())
    assert h.get("keep_new") is True and "keep_fresh" not in h, h
    assert not _takes_the_block_of_this_machine(rig)


def test_an_updated_agent_without_the_first_start_mark_is_not_new(tmp_path):
    """Отметки первого запуска нет (агент обновлён, а не поставлен) — установка не «новая»: иначе первый запуск после
    обновления сошёл бы за установку, и сервер молча вернул бы на шлюз свою копию."""
    from ._make import Rig
    r = Rig(tmp_path / "upd", first_start=None)
    h = dict(r.part().hello())
    assert h.get("keep_new") is False and "keep_fresh" not in h, h


def test_the_hello_after_the_end_of_the_pairing_carries_the_copy_field(rig):
    """В сопряжении привет идёт без поля копии; сессия после его конца (фаза `done`) — ровно с `keep_new`: этой
    сессии сервер возвращает блок слота переустановленного шлюза. Отпечатка своего блока в привете нет — сверяет
    шлюз по ответу сервера."""
    rig.scene.phase = "linked"
    assert "keep_new" not in rig.part().hello()
    rig.scene.phase = "done"
    assert dict(rig.part().hello()) == {"keep_new": True}


def test_the_base_of_a_clean_install_is_a_start_step_after_the_first_start_mark(rig):
    from awgbot.agent.roles import GATEWAY_ORDER
    assert rig.st.start() == ("gw.keep.base",)
    order = list(GATEWAY_ORDER)
    assert order.index("gw.join") < order.index("gw.keep"), "мерило пишется раньше отметки первого запуска"


def test_an_edit_seen_by_a_tick_before_the_first_session_does_not_pass_for_a_clean_install(rig):
    """Мерило чистоты пишется при старте, сразу за отметкой первого запуска: правка, замеченная тактом до первой
    сессии, уже не «как поставлено»."""
    rig.scene.saved = TOUCHED
    rig.tick()
    h = dict(rig.part().hello())
    assert h.get("keep_new") is True, h
    assert not _takes_the_block_of_this_machine(rig)


def test_after_the_first_confirmed_block_the_install_is_not_new(rig):
    rig.scene.saved = OWN_SAVED
    sent = rig.synced()
    assert sent and dict(rig.part().hello()) == {"keep_new": False}


def test_the_state_follows_sending_and_confirmation(rig):
    s = rig.api.state()
    assert (s.synced, s.acked, s.sent_at, s.fw_pending) == (False, False, None, False), s
    rig.scene.saved = OWN_SAVED
    rig.session("ok", "")
    rig.tick()
    mid = rig.api.state()
    assert mid.sent_at == rig.clock.moment() and mid.acked is False, mid
    rig.ok(str(rig.scene.blocks()[-1]["hash"]))
    done = rig.api.state()
    assert done.synced is True and done.acked is True, done


def test_a_confirmation_of_another_print_is_not_an_ack(rig):
    rig.scene.saved = OWN_SAVED
    rig.session("ok", "")
    rig.tick()
    rig.ok("fedcba9876543210")
    assert rig.api.state().acked is False


def test_a_restart_keeps_the_sync_state(rig):
    rig.scene.saved = OWN_SAVED
    rig.synced()
    rig.restart()
    s = rig.api.state()
    assert s.synced is True and s.acked is True, s
    assert dict(rig.part().hello()).get("keep_new") is False


def test_the_own_block_carries_the_saved_ssh_access_but_not_the_port(rig):
    rig.scene.saved = OWN_SAVED
    rig.session("ok", "")
    rig.tick()
    fw = keep.clean(rig.scene.blocks()[-1]["items"]).fw
    assert fw and set(fw) <= set(keep.FW_KEYS) and "SSH_PORT" not in fw, fw


def test_the_longest_inbound_list_goes_to_the_copy_whole(rig):
    """Фильтр уехал бы в копию, а его список — нет: возврат настроек включил бы фильтр с пустым списком."""
    names = tuple(f"{i:03}." + ".".join(["a" * 60] * 4) + ".org" for i in range(ALLOW_MAX))
    rig.scene.saved = replace(OWN_SAVED, allow=names)
    rig.session("ok", "")
    rig.tick()
    word = rig.scene.blocks()[-1]
    fw = keep.clean(word["items"]).fw
    assert fw[keep.FW_KEYS[2]].split() == list(names) and max(map(len, names)) <= 253
    assert len(json.dumps(word)) * 4 / 3 < envelope.MAX_LINE, "слово копии не укладывается в строку канала"
