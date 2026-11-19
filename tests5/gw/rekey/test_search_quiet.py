"""Поиск рабочего конфига: что считается «линк мёртв», как часто трогаются база и секретный конфиг линка.

Цена ошибки: интерфейс линка пропал посреди поиска (возврат не поднял его), а поиск считает это «не узнать» — второй
конфиг не пробуется, через сутки запись не снимается, линк лежит без самовосстановления; момент замера в записи
перехода — запись в базу на карте каждые полминуты сутки напролёт; секретный конфиг линка, читаемый каждым тактом, —
ключи по проводу агент ↔ служба хоста тысячи раз в сутки.
"""
from __future__ import annotations

from typing import Any

from awgbot.agent.gw.rekey import model as rekey_model

from ._make import K_NEW, K_OLD, conf, switched, ticks, wg


def _back(w) -> None:
    switched(w.st, w.p)
    w.st.clock.shift(seconds=rekey_model.SWITCH_S + 5)
    w.p.tick()
    assert w.p.api.state().phase == "back"


def _commits(w) -> list[Any]:
    got: list[Any] = []
    w.st.base.kernel.on_commit(got.append)
    return got


# ── интерфейса линка нет — «мёртв» ──────────────────────────────────────────

def test_a_missing_link_interface_counts_as_dead_and_moves_to_the_second_config(w):
    _back(w)
    w.scene.absent = True
    w.st.clock.shift(seconds=rekey_model.SEARCH_STEP_S[0] + 5)
    w.p.tick()                                   # первый замер «мёртв»
    assert len(w.scene.switches) == 2, "один замер переставил линк"
    w.st.clock.shift(seconds=rekey_model.DEAD_STEP_S)
    w.p.tick()                                   # второй — переключение на второй конфиг
    assert len(w.scene.switches) == 3, "интерфейса линка нет, а второй конфиг не пробуется"
    assert w.scene.switched_keys()[-1].priv == K_NEW


def test_a_missing_interface_keeps_the_search_going_after_a_day(w):
    _back(w)
    w.scene.absent = True
    w.st.clock.shift(seconds=rekey_model.SEARCH_S + 60)
    w.p.tick()
    w.st.clock.shift(seconds=rekey_model.DEAD_STEP_S)
    w.p.tick()
    assert w.p.api.state() is not None and w.p.api.state().phase == "back", "поиск на линке без интерфейса снят"


def test_an_unread_peer_is_no_reading_at_all(w):
    """Отказ службы хоста — «не узнать»: ни «мёртв», ни «жив»; поиск линк не трогает и не закрывается."""
    _back(w)
    w.scene.unknown = True
    ticks(w.st, w.p, w.scene, 3 * 3600, step=60)
    assert len(w.scene.switches) == 2
    w.st.clock.shift(seconds=rekey_model.SEARCH_S)
    ticks(w.st, w.p, w.scene, 600, step=60)
    assert w.p.api.state() is not None, "непрочитанный линк принят за живой — поиск снят"


# ── база и секретный конфиг ─────────────────────────────────────────────────

def test_a_day_of_search_on_a_live_link_writes_nothing_to_the_database(w):
    _back(w)
    commits = _commits(w)
    ticks(w.st, w.p, w.scene, rekey_model.SEARCH_S - 600, step=rekey_model.TICK_S)
    assert commits == [], f"поиск без перемен писал в базу: {len(commits)} коммитов"
    assert len(w.scene.switches) == 2


def test_the_first_dead_reading_is_one_write_and_the_next_readings_none(w):
    """Существенное — первый «мёртвый» замер: он пишется; замеры, которые ничего не меняют, — нет."""
    _back(w)
    commits = _commits(w)
    w.scene.alive = False
    w.st.clock.shift(seconds=rekey_model.DEAD_STEP_S)
    w.p.tick()
    assert len(commits) == 1, commits
    w.scene.alive = True
    ticks(w.st, w.p, w.scene, 120, step=rekey_model.TICK_S)
    assert len(commits) == 2, "снятие отметки «мёртв» не записано или записано больше одного раза"
    ticks(w.st, w.p, w.scene, 1800, step=rekey_model.TICK_S)
    assert len(commits) == 2, commits


def test_the_secret_link_conf_is_not_read_more_often_than_the_reading_step(w):
    _back(w)
    before = len(w.scene.gwhost.calls_of("link_conf"))
    seconds = 2 * 3600
    ticks(w.st, w.p, w.scene, seconds, step=rekey_model.TICK_S)
    reads = len(w.scene.gwhost.calls_of("link_conf")) - before
    assert reads <= seconds // rekey_model.DEAD_STEP_S + 1, f"секретный конфиг прочитан {reads} раз за {seconds} с"
    assert reads >= 1, "вытеснение в поиске не сверялось вовсе"


def test_the_secret_link_conf_waiting_for_the_server_is_read_at_the_step_too(w):
    switched(w.st, w.p)
    before = len(w.scene.gwhost.calls_of("link_conf"))
    ticks(w.st, w.p, w.scene, rekey_model.SWITCH_S - 10, step=rekey_model.TICK_S)
    reads = len(w.scene.gwhost.calls_of("link_conf")) - before
    assert reads <= (rekey_model.SWITCH_S - 10) // rekey_model.DEAD_STEP_S + 1, reads


def test_a_displaced_link_is_still_noticed_in_the_search(w):
    """Новое подключение командой поставило свой линк: поиск снимается молча и своих конфигов поверх не кладёт."""
    _back(w)
    w.scene.alive = False
    w.scene.live = conf(wg(0x41), wg(0x42), wg(0x43))
    ticks(w.st, w.p, w.scene, 3600, step=rekey_model.TICK_S)
    assert w.p.api.state() is None, "вытесненный переход не снят"
    assert len(w.scene.switches) == 2 and w.scene.switched_keys()[-1].priv == K_OLD


def test_a_displacement_right_before_the_put_is_caught_by_the_forced_check(w):
    """Сверка «вытеснен» — не чаще шага замера, но перед постановкой своего конфига — всегда: чужой линк встал между
    сверкой шага и постановкой (здесь — во время замера рукопожатия)."""
    _back(w)
    w.scene.alive = False
    w.st.clock.shift(seconds=rekey_model.SEARCH_STEP_S[0] - rekey_model.DEAD_STEP_S)
    w.p.tick()                                   # первый «мёртвый» замер (и сверка)
    peer = w.scene._peer

    def displaced_during_the_reading():
        w.scene.live = conf(wg(0x51), wg(0x52), wg(0x53))
        return peer()
    w.scene.gwhost.reset("link_peer").answer_with("link_peer", displaced_during_the_reading)
    w.st.clock.shift(seconds=rekey_model.DEAD_STEP_S + 1)
    w.p.tick()                                   # второй замер — перед постановкой сверка обязательна
    assert len(w.scene.switches) == 2, "свой конфиг положен поверх чужого линка"
    assert w.p.api.state() is None
