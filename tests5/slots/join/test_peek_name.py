"""План подключения (`join_peek`) называет имя нового устройства шлюза — то самое, что запишет заявка
(`join_issue` без своего устройства) и с которым устройство заведёт верный код: «Шлюз» у первого слота, «Шлюз N» у
прочих.

Цена ошибки: экран подтверждения обещает «Новое устройство „Шлюз 2“», а у администратора появляется устройство с
другим именем — или подтверждение повторяет правило имени в боте и расходится с агентом при первой его правке.
"""
from __future__ import annotations

from awgbot.agent.slots.join._rec import NEW_NAME

from ._make import Session, code_for, first_of, three_slots


def _peek_issue_code(w) -> tuple[str, str, str, str]:
    """Имя из плана, имя заявки, имя строки слота и имя устройства после верного кода — для одного нового слота."""
    peek = w.slots.join_peek()
    j = w.issue().join
    assert j.slot == peek.slot, "заявка встала не на номер плана"
    gw = w.gws[j.slot]
    s = Session(w, gw, j.slot)
    eph = first_of(s.send(gw.join_hello(j.id)), "join_eph")
    with w.acts():
        w.slots.join_code(j.slot, j.id, code_for(gw, eph, j.id))
    slot = w.slots.get(j.slot)
    return peek.name, j.name, slot.name, w.devices.get(slot.device).name


def test_the_plan_names_the_device_the_code_makes_for_the_first_and_the_second_slot(w):
    assert _peek_issue_code(w) == (NEW_NAME,) * 4
    assert _peek_issue_code(w) == (f"{NEW_NAME} 2",) * 4


def test_the_plan_names_the_number_it_gives_not_the_count_of_slots(make):
    """Номер плана — первый свободный, имя идёт за ним, а не за числом слотов."""
    w = make(settings=three_slots())
    w.slot(2)
    peek = w.slots.join_peek()
    assert (peek.slot, peek.name) == (1, NEW_NAME)
    w.slot(1)
    peek = w.slots.join_peek()
    assert (peek.slot, peek.name) == (3, f"{NEW_NAME} 3")
