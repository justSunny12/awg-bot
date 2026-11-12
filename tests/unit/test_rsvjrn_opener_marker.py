"""Открытие и досылка резерва считают начала эпох одинаково — и по сегменту-метке без записей
(agent/reserve/journal/store/opener.py: `_starts`, `_line`, `_split`; journal/route.py:
`_keep_need_epoch`, `_store_run`).

Возврат права записи гостю, когда событий новой эпохи ещё нет, кладёт на его диск пустой сегмент-метку:
номер с его начала держит эпоха метки, записи меньших эпох на нём ни история, ни хвост. Досылка видит
метку по имени сегмента; открытие — тоже: история линии, которую собирает открытие, равна той, что отдала
бы досылка (по хранилищу основы, затем журналу гостя), на каждой раскладке малого перебора с меткой и без.

Цена ошибки: открытие кладёт в базу гостя историей событие, которое по правилу досылки уже заменено
эпохой метки, — два пути одной линии собирают её по-разному.
"""
from __future__ import annotations

import itertools
import shutil
import types

import pytest

from awgbot.agent.reserve.journal import route
from awgbot.util.rsvjrn import event, opener
from awgbot.util.rsvjrn.segments import Store
from tests.unit.test_rsvjrn_segments import K, LINE, rec

import awgbot.domain.services.reserve.journal.route  # noqa: F401 — соседи досылки (event) прежнего пути

pytestmark = pytest.mark.unit

_GUEST_DOWN = types.SimpleNamespace(_keep_guest_int=lambda key: 0)    # гость не поднят: начала — только хранилища


def _stores(root, base: list[tuple[int, int]], segs: list[tuple[int, int, int]]) -> tuple[Store, Store]:
    """Хранилище основы (события по эпохам подряд) и журнал гостя (сегменты: эпоха, начало, записей)."""
    keep, guest = Store(root / "keep"), Store(root / "guest", epoch_cut=True)
    for e, grp in itertools.groupby(base, key=lambda x: x[0]):
        keep.append_events([rec(i, e) for _e, i in grp])
    for e, first, n in segs:
        guest.put_epoch(e, first, [rec(i, e) for i in range(first, first + n)])
    return keep, guest


def _resend(keep: Store, guest: Store) -> list[tuple[int, int]]:
    """История линии по правилу досылки: на каждый номер — записи эпохи, которая его держит, из
    хранилища основы, иначе из журнала гостя; пусто — конец."""
    out, n = [], 1
    while True:
        want = route._keep_need_epoch(_GUEST_DOWN, n, keep.epoch_starts(), guest.epoch_starts())
        if want is None:
            return out
        recs = route._store_run(keep, LINE, n, want) or route._store_run(guest, LINE, n, want)
        if not recs:
            return out
        h = event.head(recs[0])
        out.append((h.e, h.n))
        n += 1


def _opened(keep: Store, guest: Store) -> list[tuple[int, int]]:
    """История, которую открытие кладёт в базу гостя (история основы и записи гостя после неё, как в build)."""
    base_ev, _gap = opener._events(keep, K, LINE, 0)
    sp = opener._split(guest, K, LINE, 0, 0, base_ev, None)
    fork = sp.hist[-1].i if sp.hist else 0
    if sp.tail is None:
        guest_ev, _g = opener._events(guest, K, LINE, fork)
    else:
        guest_ev = [x for x in sp.tail_run if x.e >= sp.hist_e and x.i > fork]
    return [(x.e, x.i) for x in sp.hist + guest_ev]


def test_the_marker_layout_holds_the_number_for_its_epoch(tmp_path):
    """Основа — событие эпохи 2 под номером 1; гость — эпоха 1 с номера 1 и метка эпохи 3 с номера 1."""
    keep, guest = _stores(tmp_path, [(2, 1)], [(1, 1, 1), (3, 1, 0)])
    assert guest.events() == [] and guest.epoch_starts() == {1: 1, 3: 1}, "условие: метка отрезала запись"
    assert _resend(keep, guest) == []
    assert _opened(keep, guest) == [], "событие основы, чей номер держит эпоха метки, легло историей"


def test_a_base_event_of_an_epoch_above_the_marker_is_history(tmp_path):
    keep, guest = _stores(tmp_path, [(4, 1), (4, 2)], [(1, 1, 1), (3, 1, 0)])
    assert _resend(keep, guest) == [(4, 1), (4, 2)]
    assert _opened(keep, guest) == [(4, 1), (4, 2)]


def test_a_marker_after_the_history_cuts_only_what_follows_it(tmp_path):
    keep, guest = _stores(tmp_path, [(1, 1), (2, 2), (2, 3)], [(1, 1, 1), (3, 3, 0)])
    assert _resend(keep, guest) == [(1, 1), (2, 2)]
    assert _opened(keep, guest) == _resend(keep, guest)


def _layouts():
    """Основа — номера 1…B подряд, эпохи неубывающие; гость — сегмент эпохи g1 с точки f1 и, при
    возврате права записи, сегмент эпохи выше (с записями или пустая метка) с точки не дальше его записей."""
    for b in range(0, 4):
        for eps in itertools.combinations_with_replacement(range(1, 4), b):
            base = list(zip(eps, range(1, b + 1)))
            for g1 in range(1, 4):
                for f1 in range(0, b + 1):
                    for c1 in (1, 2):
                        yield base, [(g1, f1 + 1, c1)]
                        for g2 in range(g1 + 1, 5):
                            for f2 in range(f1, f1 + c1 + 1):
                                for c2 in (0, 1):
                                    yield base, [(g1, f1 + 1, c1), (g2, f2 + 1, c2)]


def _real(base: list[tuple[int, int]], segs: list[tuple[int, int, int]]) -> bool:
    """Раскладки, куда ведёт протокол: гость берёт эпоху выше виденной основой до его точки; основа после
    точки пишет эпохой не ниже гостевой (выше — только после его записей); возврат права записи — после
    уступки основе и с точки не дальше её последнего события."""
    g1, s1, c1 = segs[0]
    if any(e >= g1 for e, i in base if i < s1):
        return False
    after = [(e, i) for e, i in base if i >= s1]
    if any(e < g1 or (e == g1 and i >= s1 + c1) for e, i in after):
        return False
    if any(a[0] > g1 >= b[0] for a, b in zip(after, after[1:])):
        return False
    if len(segs) > 1:
        g2, s2, _c2 = segs[1]
        hi = [i for e, i in base if e > g1]
        if any(e >= g2 for e, i in base) or not hi or not hi[0] - 1 <= s2 - 1 <= base[-1][1]:
            return False
    return True


def test_on_every_small_layout_the_open_is_the_resend(tmp_path):
    n, with_marker, bad = 0, 0, []
    for base, segs in _layouts():
        if not _real(base, segs):
            continue
        n += 1
        with_marker += any(c == 0 for _e, _f, c in segs)
        root = tmp_path / str(n)
        keep, guest = _stores(root, base, segs)
        want, got = _resend(keep, guest), _opened(keep, guest)
        if got != want:
            bad.append((base, segs, want, got))
        shutil.rmtree(root)
    assert n > 100 and with_marker > 20, (n, with_marker)
    assert bad == [], bad[:5]
