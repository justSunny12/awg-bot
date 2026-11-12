"""Проверка входа — этого сервера: запись идущей пробы и неотданный итог прошлой с резервной
копией на другой сервер не едут.

Цена ошибки: копию сняли во время проверки входа и восстановили на новом сервере — первый же
такт закрывает чужую пробу и говорит администратору итог проверки, которой здесь не было.
"""
from __future__ import annotations

import json
import time

import pytest

from awgbot.agent.backups import _archive
from awgbot.domain.backup.merge import data as mdata
from tests import statesql
from tests.integration._restore_merge_common import make_fresh, make_world

pytestmark = pytest.mark.integration

KEYS = ("fw_trial", "fw_trial_last")


@pytest.fixture()
def world(services, make_active_client, monkeypatch, tmp_path, fake_awg):
    return make_world(services, make_active_client, monkeypatch, tmp_path)


@pytest.fixture()
def fresh(tmp_path, monkeypatch):
    w, db = make_fresh(tmp_path)
    yield w
    db.close()


def test_the_trial_keys_are_always_of_this_server():
    assert set(KEYS) <= set(mdata.STATE_ALWAYS_CURRENT)


def test_a_trial_of_the_copy_host_does_not_land_on_the_new_server(world, fresh, tmp_path):
    now = time.time()
    trial = {"id": 7, "until": now + 600, "at": now, "seconds": 600, "allow": ["198.51.100.7"],
             "enabled": True, "by": {"channel": "terminal", "user": "root"}}
    last = {"id": 6, "until": now - 60, "outcome": "expired", "told": False}
    world.db.set_state("fw_trial", json.dumps(trial))
    world.db.set_state("fw_trial_last", json.dumps(last))
    copy = world.take_copy(tmp_path / "copy")
    (copy / "state" / "bot.db").write_bytes(_archive.db_snapshot_bytes(world.db.path))   # снимок — как у настоящей копии
    fresh.run(copy)
    got = statesql.of_file(str(copy / "state" / "bot.db"))
    assert not any(got.get(key) for key in KEYS), {key: bool(got.get(key)) for key in KEYS}
