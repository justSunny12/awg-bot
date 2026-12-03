"""Страницы записей владельца (`list`, `of_profile`) — запросами, число которых от числа записей не зависит:
вторые записи пар переезда читаются одним запросом на ответ; карточка каждой записи — та же, что у `get()`.

Цена ошибки: список устройств профиля открывается с экрана на каждое нажатие — в окне переезда при сотне
устройств это сотня точечных чтений второй записи пары сверх одного запроса страницы; вторая запись, не
найденная среди прочитанного, показала бы пару как одиночку (и не ту половину видимой), а висячая ссылка,
прочитанная как пара, — двойника без первой записи.
"""
from __future__ import annotations

import pytest

from awgbot.agent.devices.store import Store

from ..sqlcount import traced
from ._make import NEXT


def _paired(w, p, n: int, start: int) -> list[int]:
    """`n` устройств профиля `p`, заведённых в окне переезда: у каждого — пара."""
    return [w.dev(p, f"D{i}") for i in range(start, start + n)]


def _cost(q, read) -> int:
    q.reset()
    read()
    return q.selects()


@pytest.mark.parametrize("show_new", [False, True])
def test_pages_of_paired_records_cost_the_same_on_3_and_30(w, monkeypatch, show_new):
    p = w.user(700)
    w.wires.window()
    w.window.open(show_new=show_new)
    _paired(w, p, 3, 0)
    assert all(d.pair is not None for d in w.devices.of_profile(p))
    q = traced(monkeypatch)
    reads = {"list": lambda: w.devices.list(p), "of_profile": lambda: w.devices.of_profile(p)}
    few = {k: _cost(q, r) for k, r in reads.items()}
    _paired(w, p, 27, 3)
    many = {k: _cost(q, r) for k, r in reads.items()}
    assert len(w.devices.of_profile(p)) == 30 and len(w.devices.list(p).items) == 30
    assert many == few, "число запросов растёт с числом записей"


def _halves(w, device: int) -> tuple[int, int]:
    """(первая запись пары, двойник) устройства."""
    twin = next(x for x in w.devices.pair(device) if x.twin_of is not None)
    return int(twin.twin_of), twin.id


@pytest.mark.parametrize("show_new", [False, True])
def test_pages_say_what_the_card_says(w, show_new):
    p, other = w.user(700), w.user(701, name="Bob")
    plain = w.dev(p, "plain")
    w.wires.window()
    w.window.open(show_new=show_new)
    paired_first, paired_twin = _halves(w, w.dev(p, "paired"))
    lone_first, lone = _halves(w, w.dev(p, "lone"))
    split_first, split_twin = _halves(w, w.dev(p, "split"))
    store = Store(w.kernel)
    with store.tx(immediate=True):
        store.delete(lone_first)                         # первой записи пары уже нет — ссылка висит
        store.put(split_first, {"client_id": other})     # вторая половина пары — у другого профиля
    seen = {}
    for prof in (p, other):
        page, whole = list(w.devices.list(prof).items), w.devices.of_profile(prof)
        assert sorted(d.id for d in page) == sorted(d.id for d in whole)
        assert [d.id for d in page] == sorted(d.id for d in page), "порядок страницы не тот"
        for d in page + whole:
            assert d == w.devices.get(d.id), "страница расходится с карточкой устройства"
            seen[d.id] = d
    assert seen[plain].pair is None
    assert seen[lone].pair is None and seen[lone].twin_of is None, "висячая ссылка пары прочитана как пара"
    shown, hidden = (paired_twin, paired_first) if show_new else (paired_first, paired_twin)
    assert seen[shown].pair == hidden and hidden not in seen
    shown, hidden = (split_twin, split_first) if show_new else (split_first, split_twin)
    assert seen[shown].pair == hidden, "чужая половина пары не найдена"
    assert seen[shown].profile == (p if show_new else other)


def test_a_paged_twin_names_its_lane(w):
    p = w.user(700)
    w.wires.window()
    w.window.open(show_new=True)
    d = w.dev(p)
    (card,) = w.devices.of_profile(p)
    assert card.id == d and card.iface == NEXT and card.twin_of is not None
