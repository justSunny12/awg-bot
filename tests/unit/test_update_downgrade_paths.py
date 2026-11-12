"""Какие пути обновления принимают выпуск НИЖЕ установленного — опись, а не правило.

Подпись выпуска связывает версию и sha256, но понижение не запрещает: что можно
поставить прежним подписанным выпуском (не ниже версии совместимости и схемы
базы), решает путь. Здесь — как каждый путь ведёт себя сейчас; менять поведение
этот файл не просит — меняется оно решением, тогда и тест.

- выбор цели (кнопка «⬆️ Обновить» в чате и такт проверки обновлений берут цель
  из одного выбора) — только новее установленного;
- служба хоста (`update.apply`) — версию архива с установленной не сравнивает;
- команда сервера шлюзу (`upd`) — цель не сравнивается: следование за сервером
  вниз — так задумано;
- `awg-bot update <архив>` из терминала — ниже установленного внутри линии
  совместимости проходит до остановки службы.
"""
from __future__ import annotations

import hashlib
import json
import os

import pytest

from awgbot.agent.updates.github.pick import pick_target
from awgbot.core.os.programs import AWG_BOT
from awgbot.core.update import model as M
from awgbot.core.update.ops import Update
from tests.corekit import FakeHost, File, installer_units, release_tgz
from tests.unit import test_update_signature as sig
from tests.unit.test_core_update import _Keys
from tests.updatesselfstand import rel

pytestmark = pytest.mark.unit


def test_the_target_of_the_chat_and_of_the_tick_is_only_newer():
    releases = [rel("v4.2.0"), rel("v5.0.0"), rel("v5.0.1")]
    assert pick_target((5, 0, 1), releases, "main") is None
    assert pick_target((5, 0, 0), releases, "main").tag == "v5.0.1"


def test_the_host_service_takes_a_signed_archive_below_the_installed_one(tmp_path):
    keys = _Keys(tmp_path / "keys")
    host = FakeHost(helpers=(AWG_BOT,))
    host.files[AWG_BOT] = File(b"", 0o755)
    up = Update(host, keys_dir=keys.folder)
    data = release_tgz("4.2.0")
    path = tmp_path / "blob"
    path.write_bytes(data)
    fd = os.open(path, os.O_RDONLY)
    sha = hashlib.sha256(data).hexdigest()
    got = up.apply(fd, keys.sig(data, version="4.2.0"), "", sha)
    assert got == M.Accepted("4.2.0", sha, True) and installer_units(host), "служба хоста отказала понижению"


def test_the_command_of_the_server_to_a_gateway_takes_a_lower_target():
    from awgbot.domain.gateway.upd import GatewayUpdMixin
    from tests.gwdocstand import MemDb
    obj = type("_U", (GatewayUpdMixin,), {"db": MemDb()})()
    assert obj.upd_in({"id": "a1b2c3d4", "target": "1.0.0"}) == "new"
    assert json.loads(obj.db.state["gw_upd"])["target"] == "v1.0.0"


def test_the_terminal_takes_a_signed_archive_below_the_installed_one_inside_the_line(tmp_path, monkeypatch):
    stage = sig.Stage(tmp_path)                            # установлена 5.0.0, версия совместимости 3.4.0
    (tmp_path / "tmpdir").mkdir()
    sig._release(stage.tgz, "4.9.0")
    stage.sign(monkeypatch)
    r = stage.run()
    stage.went_on(r)
