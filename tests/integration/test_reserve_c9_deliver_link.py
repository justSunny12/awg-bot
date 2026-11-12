"""Каталог журнала гостя на диске резерва при доставке основе (journal/c9deliver.py `_c9d_records`)
смотрится так же, как его читает хранилище в режиме «чужой каталог»: без следования ссылке.

Каталог принадлежит пользователю гостевого экземпляра. Ссылка на месте каталога хранилищем читается
пустой — журнала гостя нет, основе уходит `jc9none`, и отметка С9 снимается фактом; прежде проверка по
имени пути шла за ссылкой, ссылка на не-каталог давала «не читается» навсегда, и отметка ждала до «не
ждать?». Каталог, который есть, а не читается (нет доступа), — по-прежнему не «журнала нет»
(test_reserve_c9_deliver).

Мир — tests/integration/_reserve_jrn_duo.py (фикстуры test_reserve_c9_deliver).

Цена ошибки: отметка С9 у основы висит без конца, обновление ей запрещено; или нечитаемый каталог сходит
за «журнала нет» — правки гостя на диске теряются молча.
"""
from __future__ import annotations

import os
import shutil

import pytest

from awgbot.infra import rsvzone
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import sends
from tests.integration.test_reserve_c9_deliver import _a_st_to_b, _c9_world, _deliver, duo

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]


def _jrn_as_link(tmp_path, *, to_dir: bool) -> None:
    jrn = rsvzone.VAR_DIR / "jrn"
    shutil.rmtree(jrn, ignore_errors=True)
    target = tmp_path / "elsewhere"
    if to_dir:
        target.mkdir()
    else:
        target.write_bytes(b"DUMMY")
    os.symlink(target, jrn)


@pytest.mark.parametrize("to_dir", [False, True], ids=["to-file", "to-dir"])
def test_a_link_in_place_of_the_directory_is_no_journal(duo, tmp_path, to_dir):
    c9 = _c9_world(duo, edits=0)
    _jrn_as_link(tmp_path, to_dir=to_dir)
    _a_st_to_b(duo)
    acts, _ = _deliver(duo)
    assert sends(acts) == [("jc9none", {"line": duo.line, "e": c9["e"], "last": 0})], acts
    assert duo.a.rsv_get("rsv_c9") == {}, "«журнала нет» не сняло отметку"
