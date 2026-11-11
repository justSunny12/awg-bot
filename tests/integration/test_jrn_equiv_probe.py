"""Проба сторожа эквивалентности журнала (tests/jrnequiv.py): запись решения сырым
соединением, мимо триггеров журнала. Под режимом AWG_JRN_EQUIV=1 сторож обязан
назвать её расхождением на выходе теста — так tests/unit/test_jrn_equiv_mode.py
убеждается, что сторож жив, а не молча пропускает всё. Сама проба идёт только по
слову AWG_JRN_PROBE=1 (его ставит тот тест); в обычном прогоне и в полном прогоне
режима она пропущена.
"""
from __future__ import annotations

import os
import sqlite3

import pytest

from tests.jrnequiv import PROBE_NAME as NAME

pytestmark = pytest.mark.integration

PROBE_ENV = "AWG_JRN_PROBE"


@pytest.mark.skipif(os.environ.get(PROBE_ENV) != "1", reason="проба сторожа журнала — только по слову AWG_JRN_PROBE=1")
def test_a_raw_write_of_a_decision_is_caught_by_the_equivalence_guard(db, make_active_client):
    """Профиль переименован сырым соединением: события нет — следующий имени не узнал бы."""
    ivan = make_active_client(name="Иван", tg_id=7100)
    raw = sqlite3.connect(db.path)
    try:
        raw.execute("UPDATE clients SET name = ? WHERE id = ?", (NAME, ivan.id))
        raw.commit()
    finally:
        raw.close()
    assert db.get_client(ivan.id).name == NAME, "условие пробы: запись легла в базу"
