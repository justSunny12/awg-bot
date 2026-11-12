"""Журнал гостя на его диске открывают от root без доверия к каталогу (journal/guestj.py:
guest_jrn_store; util/rsvjrn/opener.py — сборка базы гостя; move/inbound_back.py — снятие на `back`;
journal/keep.py — взгляд резерва на журнал гостя).

Каталог журнала гостя принадлежит пользователю гостевого экземпляра. Бот резерва и процесс открытия
читают и снимают его в режиме «чужой каталог» (util/rsvjrn/segments.py, foreign.py), сам гость — как
прежде: ссылка на месте каталога читается пустой, а снятие не трогает её цель.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: гость подкладывает ссылку вместо каталога журнала — снятие на возврате удаляет файлы в
чужом каталоге, сборка базы и бот резерва читают то, что гость им подсунул.
"""
from __future__ import annotations

import os

import pytest

from awgbot.infra import rsvzone
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_open_layouts import duo
from tests.integration.test_reserve_guest_open_tail import _served

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]


def _swap_for_link(duo):
    """Гость подменил каталог журнала ссылкой на другой каталог с тем же журналом."""
    jrn = rsvzone.VAR_DIR / "jrn"
    elsewhere = duo.tmp / "elsewhere"
    os.rename(jrn, elsewhere)
    os.symlink(elsewhere, jrn)
    return elsewhere


def test_the_reserve_reads_the_guest_journal_as_a_foreign_directory_and_the_guest_as_its_own(duo):
    _served(duo, "Гостевая")
    assert duo.b.guest_jrn_store().foreign is True
    with duo.as_guest():
        assert duo.g.guest_jrn_store().foreign is False, "гость в свой журнал больше не пишет"


def test_a_back_without_a_zone_spares_the_target_of_a_linked_journal_directory(duo):
    _served(duo, "Гостевая")
    duo.gdb.close()
    duo.gdb, duo.g = None, None
    elsewhere = _swap_for_link(duo)
    before = sorted(os.listdir(elsewhere))
    assert [n for n in before if n.endswith(".seg")], "условие: журнал гостя в цели ссылки"
    duo.b.rsv_update("rsv_in", state="idle")
    duo.b.reserve_back_in()
    assert sorted(os.listdir(elsewhere)) == before, "снятие через ссылку удалило файлы цели"


def test_the_reserve_view_and_the_open_read_a_linked_directory_as_empty(duo):
    _served(duo, "Гостевая", "Гостевая2")
    duo.gdb.close()
    duo.gdb, duo.g = None, None
    duo.b.rsv_update("rsv_in", state="idle")
    assert duo.b.reserve_keep_view().get("gj_e"), "условие: журнал гостя виден резерву"
    _swap_for_link(duo)
    duo.b.__dict__.pop("_keep_gj_cache", None)
    assert "gj_e" not in duo.b.reserve_keep_view()
    res = duo.open_guest(button=False)
    assert (res.guest_events, res.guest_tail, res.guest_gap_n) == (0, 0, 0), res
