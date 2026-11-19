"""Самопроверка обвязки тестов копий (`_make.py`): соседи отвечают по договору, выгрузка службы хоста — по
договору `files.export`, выпуск и каталог данных подменяются там, где их берёт модуль.

Цена ошибки: подставной сосед отдаёт то, чего настоящий по договору не отдаст (не тот тип адаптера, установки,
интерфейса), или выгрузка не того вида — и тесты копий зелёные или красные по ошибке обвязки, а не модуля;
копии теста ложатся в каталог данных дерева.
"""
from __future__ import annotations

import io
import tarfile

import pytest

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.peers import api as peers_api
from awgbot.agent.updates import api as updates_api
from awgbot.proto.errors import ApiError
from tests5.kit import fake

from . import _make


def test_neighbour_answers_pass_the_codecs_of_their_contracts(tmp_path):
    """Каждый ответ мира стенда — значение, которое настоящий сосед отдал бы по своему договору."""
    w = _make.World(tmp_path)
    fake(identity_api.Api).answer("admin", w.identity.admin())
    fake(telegram_api.Api).answer("adapter", w.telegram.adapter())
    fake(peers_api.Api).answer("ifaces", w.peers.ifaces())
    fake(updates_api.Api).answer("installed", w.updates.installed())
    fake(updates_api.Api).answer("install", w.updates.install())
    w.mailbox()
    from awgbot.agent.notify.mail import api as mail_api
    fake(mail_api.Api).answer("box", w.mail.box())


def test_the_world_changes_on_the_word_of_the_test(tmp_path):
    w = _make.World(tmp_path)
    assert w.hold.held() is None and w.pair.invite_live() is False and w.pair.print() == ""
    w.held = _make.held("reserve_busy", busy="leaving")
    w.invite_live, w.pair_print, w.install_busy = True, "DUMMYPRINT1", True
    assert w.hold.held().why == "reserve_busy" and w.pair.invite_live() and w.pair.print() == "DUMMYPRINT1"
    assert w.updates.install().busy is True
    w.ui_ok = False
    with pytest.raises(ApiError) as e:
        w.telegram.ui_export("all")
    assert e.value.data["why"] == "no_adapter"


def test_the_export_is_a_tar_of_files_with_mode_0600(tmp_path):
    w = _make.World(tmp_path)
    fd = w.host.of("files", _host_api("files")).export("backup", _make.MAIN, (), None)
    data = _make.read_fd(fd)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        members = tar.getmembers()
    assert [x.name for x in members] == ["awg/awg0.conf", "bot/bot.env", "bot/display.yaml"]
    assert all(x.mode == 0o600 for x in members)
    assert b"DUMMY" in data and w.host.ops() == ["files.export"]


def test_the_ui_export_gives_its_bytes_by_descriptor(tmp_path):
    w = _make.World(tmp_path)
    assert _make.read_fd(w.telegram.ui_export("all")) == _make.UI_BYTES


def test_release_as_patches_the_release_module(monkeypatch):
    import awgbot.proto.release as release
    _make.release_as(monkeypatch, "5.0.7")
    assert release.VERSION == "5.0.7"


def test_the_copies_of_the_stand_lie_in_the_temporary_directory(tmp_path, monkeypatch):
    """Каталог данных и каталог копий — аргументами сборки: копия ложится во временный каталог теста."""
    b = _make.Bk(tmp_path, monkeypatch)
    b.phrase(_make.PHRASE)
    made = b.api.make()
    assert b.dir == tmp_path / "data" / "backups"
    assert all((b.dir / n).is_file() for n in made.names), "копия стенда легла не во временный каталог"


def _host_api(module: str) -> type:
    from tests5.kit.host import core_api
    return core_api(module)


def test_the_key_stretching_of_a_real_copy_is_the_expensive_one(monkeypatch):
    """Цена растяжения фразы в ключ — часть защиты копии: вне тестов она «умеренная», а не наименьшая (стенд
    удешевляет её только на время теста)."""
    from nacl import pwhash

    from awgbot.agent.backups import _crypto
    monkeypatch.undo()
    assert (_crypto._OPS, _crypto._MEM) == (pwhash.argon2id.OPSLIMIT_MODERATE, pwhash.argon2id.MEMLIMIT_MODERATE)
