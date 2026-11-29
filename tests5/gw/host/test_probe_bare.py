"""Обход и самолечение, пока обвязки нет: шлюз в сопряжении — юнита обвязки и её таблицы ещё нет.

Свойства: без юнита обвязки разошедшегося нет и такт ничего не перевыставляет; таблица, пропавшая у стоящего юнита,
лечится по-прежнему; состояние обвязки не прочиталось — судим по таблице, как прежде.

Цена ошибки: агент в сопряжении раз в десять минут перевыставляет несуществующий юнит и пишет в журнал ложный отказ
обвязки; либо пропавшая у поставленной обвязки таблица (и с ней путь к Telegram) больше не лечится.
"""
from __future__ import annotations

from dataclasses import replace

from awgbot.agent.gw.host.model import Stale

from ._make import Scene, host_stand


def _no_table(scene: Scene) -> Scene:
    scene.table = replace(scene.table, present=False, sets=(), chains=(), masq_ifaces=(), router_masq=(),
                          ssh_ports=())
    return scene


def test_without_the_plumbing_unit_nothing_is_stale_and_nothing_is_reasserted(tmp_path):
    scene = _no_table(Scene())
    scene.state = replace(scene.state, installed=False, applied=False)
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert p.stale == Stale()
    assert st.api.heal(p.stale).reasserted == ()
    assert "link.gw_reassert" not in scene.ops()


def test_a_table_lost_under_a_standing_unit_is_still_healed(tmp_path):
    scene = _no_table(Scene())
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert p.stale.tg_missing, "пропавшая таблица у стоящего юнита не названа"
    assert "tg_ranges" in st.api.heal(p.stale).reasserted
    assert scene.ops().count("link.gw_reassert") == 1


def test_an_unread_plumbing_state_still_judges_by_the_table(tmp_path):
    scene = _no_table(Scene())
    scene.fail("link.gw_state", times=5)
    st, _ = host_stand(tmp_path, scene)
    assert st.api.probe().stale.tg_missing, "отказ чтения состояния сочтён «обвязки нет»"
