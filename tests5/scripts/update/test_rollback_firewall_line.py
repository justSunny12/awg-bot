"""Возврат на прежнюю версию называет вернувшуюся таблицу файервола
(install/lib/prevetc.sh, `prev_host_apply`): файл таблицы хоста вернулся из
снимка другим — строка о том, что список адресов SSH-доступа и таблица — как на
момент снимка, адреса, добавленные после обновления, потеряны, а таблицу
применит прежняя версия при запуске. Сам файл возврат не применяет: прежняя
версия сверяет таблицу на старте.

Обвязка — настоящий скрипт целиком (test_rollback_host_files).

Цена ошибки: администратор, добавивший после обновления свой адрес в SSH-доступ,
после отката молча теряет его и узнаёт об этом по закрытому входу.
"""
from __future__ import annotations

import pytest

from tests5.scripts.update.test_rollback_host_files import _Host, _migrated

pytestmark = pytest.mark.unit


def _line(prev: str) -> str:
    return ("список адресов SSH-доступа и таблица файервола вернулись к виду на момент снимка — адреса, "
            f"добавленные после обновления, потеряны; таблицу применит v{prev} при запуске")


def test_a_firewall_table_that_came_back_different_is_named(tmp_path):
    host = _Host(tmp_path).updated()
    prev = host.meta()["PREV"]
    _migrated(host)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert _line(prev) in r.stderr, r.stderr
    assert not [c for c in host.did() if "nftables" in c or c.startswith("nft -f")], "файл применяет прежняя версия"


def test_the_guard_names_it_the_same_way(tmp_path):
    """Возврат сторожем обновления идёт тем же общим путём."""
    host = _Host(tmp_path)
    host.post_update()
    prev = host.meta()["PREV"]
    _migrated(host)
    r = host.guard()
    assert _line(prev) in r.stderr, r.stdout + r.stderr


def test_an_unchanged_table_is_not_mentioned(tmp_path):
    host = _Host(tmp_path).updated()
    host.live()
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "таблица файервола вернулись" not in r.stdout + r.stderr
