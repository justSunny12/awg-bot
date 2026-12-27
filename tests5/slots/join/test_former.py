"""Прежнее устройство слота после замены другим: отличимое имя — с фиксации новых ключей, ссылка на него — в итоге
подключения.

Цена ошибки: в списке администратора два «Шлюз 2», и удаляют действующий; замена откатилась, а слот вернулся
устройству с чужим именем; вопрос «удалить?» задан об устройстве, которое снова шлюз; отказ переименования срывает
подключение шлюза.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots.join import _accept
from awgbot.agent.slots.join._former import NAME_MAX, named
from awgbot.proto.errors import ApiError

from ._make import accepted

PROGRESS = "evt_gateway_join_progress"


def _name(w, device) -> str:
    return str(w.devices.get(device).name)


def _linked(w, slot: int = 1) -> None:
    _accept.linked(w.built.api._ctx, slot)


def _finish(w, slot: int = 1) -> dict[str, object]:
    """Шлюз доложил конец; ответ — поля итога «подключён»."""
    ctx = w.built.api._ctx
    assert _accept.finish(ctx, ctx.parts.join._mem, slot) is True
    last = w.events("slots").of(PROGRESS)[-1]
    assert last.variant == "done"
    return dict(last.fields)


def _replaced(w, name: str = "Pi1"):
    d = w.admin_device(name)
    w.slot(1, d)
    accepted(w, kind="replace", slot=1)
    return d


def test_the_name_changes_only_when_the_new_keys_are_fixed_and_the_end_names_the_device(w):
    d = _replaced(w)
    assert _name(w, d) == "Pi1", "имя сменилось, пока слот ещё может вернуться"
    _linked(w)
    want = named("Pi1", frozenset())
    assert want != "Pi1" and _name(w, d) == want
    assert _finish(w)["prev"] == {"id": int(d), "name": want}


def test_a_replacement_taken_back_leaves_the_name(w):
    d = _replaced(w)
    j = w.issue("same", 1).join
    with w.acts():
        w.slots.join_cancel(j.slot, j.id)
    assert w.slots.get(1).device == d and _name(w, d) == "Pi1"


def test_the_end_that_came_before_the_fixing_marks_the_device_too(w):
    d = _replaced(w)
    assert _finish(w)["prev"] == {"id": int(d), "name": named("Pi1", frozenset())}


def test_after_two_commands_it_is_the_device_that_was_the_gateway(w):
    """Первая замена не доведена, доведена вторая: устройство первого кода снимается само, спрашивать — о прежнем шлюзе."""
    d = _replaced(w)
    accepted(w, kind="replace", slot=1)
    _linked(w)
    assert _finish(w)["prev"]["id"] == int(d)                # type: ignore[index]


@pytest.mark.parametrize("kind", ["new", "same", "gone", "busy"])
def test_there_is_nobody_to_ask_about(w, kind):
    if kind == "new":
        accepted(w)
    elif kind == "same":
        d = w.admin_device("Pi1")
        w.slot(1, d)
        accepted(w, kind="same", slot=1)
    else:
        d = _replaced(w)
        if kind == "gone":
            with w.admin_acts():
                w.devices.remove(d)                          # удалено руками между кодом и концом
        else:
            w.slot(2, d)                                     # уже шлюз другого слота
    _linked(w)
    assert "prev" not in _finish(w)
    if kind in ("same", "busy"):
        assert _name(w, d) == "Pi1", "переименовано устройство, которое стоит шлюзом"


def test_a_refused_rename_does_not_break_the_join(w, monkeypatch):
    d = _replaced(w)

    def refused(*_a: object) -> object:
        raise ApiError("failed", {"why": "no_device"})
    monkeypatch.setattr(type(w.devices), "rename", refused)
    _linked(w)
    assert w.slots.join(1).state == "linked" and _name(w, d) == "Pi1"
    assert _finish(w)["prev"] == {"id": int(d), "name": "Pi1"}


def test_the_name_fits_its_limit_and_differs_from_the_taken_ones(w):
    first = named("Pi1", frozenset())
    second = named("Pi1", frozenset({first}))
    third = named("Pi1", frozenset({first, second}))
    assert len({first, second, third}) == 3 and all(n.startswith("Pi1 (") for n in (first, second, third))
    long = named("я" * NAME_MAX, frozenset())
    assert len(long) == NAME_MAX and long.endswith(first[len("Pi1"):])
    assert named(second, frozenset()) == first, "пометка копится: устройство заменяют не первый раз"


def test_the_name_taken_by_another_device_of_the_admin_is_not_repeated(w):
    d = _replaced(w)
    w.admin_device(named("Pi1", frozenset()))
    _linked(w)
    assert _name(w, d) == named("Pi1", frozenset({named("Pi1", frozenset())}))


def test_a_replacement_without_its_end_for_a_day_leaves_no_device_of_an_unfinished_code(w):
    """Замена состоялась, итога агента нет: «Шлюз N» первой, недоведённой команды не остаётся рядом с действующим."""
    d = _replaced(w)
    first = w.slots.get(1).device
    accepted(w, kind="replace", slot=1)
    second = w.slots.get(1).device
    _linked(w)
    w.clock.shift(hours=24, seconds=60)
    w.tick("slots.terms")
    assert w.events("slots").of("evt_gateway_join_failed")[-1].variant == "stale"
    left = {x.id for x in w.devices.all()}
    assert first not in left and {d, second} <= left
