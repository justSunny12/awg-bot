"""`files.export` — файлы хоста с ключами одним непрозрачным архивом для резервной копии:
конфиг интерфейса сервера, обе стороны каждого линка слота, линк пары, файлы части бота.

Цена ошибки: файл, который есть, но не прочитался, молча выпавший из архива, — копия
выглядит полной, а при восстановлении у шлюза нет линка или у бота нет токена; имена не те,
что ждёт восстановление, — копия не восстанавливается; права шире `0600` — ключи и токен
читает любой, кто распакует копию.
"""
from __future__ import annotations

import io
import logging
import os
import tarfile

import pytest

from awgbot.core.files.model import LINKS
from awgbot.core.os.fileops import READ_MAX

from tests5.kit.core import outcome
from tests5.kit.core.system import AWG_DIR, BOT_CONF

KEYLINE = b"[Interface]\nPrivateKey = DUMMY\n"
CORE_CONF = "/etc/awg-bot/core"                 # каталог настроек службы хоста: файл адаптера части бота


def _host(system, *, links=("awglink1",), pair="awgpair", bot=True):
    system.file(f"{AWG_DIR}/awg0.conf", KEYLINE + b"# awg0\n", 0o600)
    for link in links:
        system.file(f"/root/gw-{link}.conf", KEYLINE + f"# gw side {link}\n".encode(), 0o600)
        system.file(f"{AWG_DIR}/{link}.conf", KEYLINE + f"# server side {link}\n".encode(), 0o600)
    if pair:
        system.file(f"{AWG_DIR}/{pair}.conf", KEYLINE + b"# pair\n", 0o600)
    if bot:
        system.file(f"{CORE_CONF}/bot.env", b"BOT_TOKEN=123456:DUMMY_DUMMY_DUMMY_DUMMY_xx\n", 0o600)
        system.file(f"{BOT_CONF}/display.yaml", b"tz: UTC\n", 0o600)


def _members(fd):
    """Содержимое архива: читается с начала дескриптора, без сжатия."""
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        data = b""
        while chunk := os.read(fd, 1 << 16):
            data += chunk
    finally:
        os.close(fd)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
        return [(m.name, m.mode & 0o777, tar.extractfile(m).read() if m.isfile() else None) for m in tar]


def test_the_backup_set_goes_in_the_copy_order_under_the_copy_names_with_private_rights(core_system, core_as):
    _host(core_system)
    fd = core_as("agent").call("files.export", kind="backup", main="awg0", links=("awglink1",), extra="awgpair")
    got = _members(fd)
    assert [(n, m) for n, m, _ in got] == [
        ("awg/awg0.conf", 0o600), ("root/gw-awglink1.conf", 0o600), ("awg/awglink1.conf", 0o600),
        ("awg/awgpair.conf", 0o600), ("bot/bot.env", 0o600), ("bot/display.yaml", 0o600)], got
    assert dict((n, d) for n, _, d in got)["root/gw-awglink1.conf"] == KEYLINE + b"# gw side awglink1\n"


def test_links_keep_their_order_each_gateway_side_before_its_server_side(core_system, core_as):
    _host(core_system, links=("awglink2", "awglink1"))
    fd = core_as("agent").call("files.export", kind="backup", main="awg0", links=("awglink2", "awglink1"),
                               extra=None)
    names = [n for n, _, _ in _members(fd)]
    assert names[:5] == ["awg/awg0.conf", "root/gw-awglink2.conf", "awg/awglink2.conf", "root/gw-awglink1.conf",
                         "awg/awglink1.conf"], names


def test_what_is_not_there_is_not_in_the_archive(core_system, core_as):
    """Линк без выданной стороны, пары нет, бот не ставился — их нет и в выгрузке."""
    _host(core_system, pair=None, bot=False)
    core_system.remove("/root/gw-awglink1.conf")
    fd = core_as("agent").call("files.export", kind="backup", main="awg0", links=("awglink1",), extra="awgpair")
    assert [n for n, _, _ in _members(fd)] == ["awg/awg0.conf", "awg/awglink1.conf"]


def test_without_the_server_config_the_export_is_invalid(core_system, core_as):
    _host(core_system)
    core_system.remove(f"{AWG_DIR}/awg0.conf")
    err = core_as("agent").refused("files.export", kind="backup", main="awg0", links=(), extra=None)
    outcome.assert_refusal(err, "invalid", "unknown")


@pytest.mark.parametrize("path", ["/root/gw-awglink1.conf", f"{AWG_DIR}/awgpair.conf", f"{CORE_CONF}/bot.env",
                                  f"{AWG_DIR}/awg0.conf", f"{BOT_CONF}/display.yaml"])
def test_a_file_that_is_there_and_does_not_read_fails_the_whole_export_naming_it(core_system, core_as, path):
    _host(core_system)
    core_system.unreadable(path)
    err = core_as("agent").refused("files.export", kind="backup", main="awg0", links=("awglink1",), extra="awgpair")
    outcome.assert_refusal(err, "failed", "read")
    assert core_system.logical(str(err.data.get("path"))) == path, err
    assert err.data.get("detail"), "слово errno — в detail"
    assert "DUMMY" not in str(err.data), "содержимое файла с ключами ушло в отказ"


def test_more_links_than_the_limit_are_refused_by_the_wire(core_as):
    links = [f"awglink{i}" for i in range(LINKS + 1)]
    with pytest.raises(Exception) as e:
        core_as("agent").raw("files.export", {"kind": "backup", "main": "awg0", "links": links, "extra": None})
    assert getattr(e.value, "name", None) == "invalid", e.value


@pytest.mark.parametrize("main", ["../etc/shadow", "awg0/../x", "-awg0"])
def test_a_name_off_the_interface_shape_never_becomes_a_path(core_as, main):
    with pytest.raises(Exception) as e:
        core_as("agent").raw("files.export", {"kind": "backup", "main": main, "links": [], "extra": None})
    assert getattr(e.value, "name", None) == "invalid", e.value


# ── файлы части бота: токен — у службы хоста, негодное в каталоге бота — мимо ──
def _unfit(system, kind, path, tmp_path):
    system.remove(path)
    if kind == "link":
        secret = tmp_path / "agent-secrets.env"
        secret.write_bytes(b"GW_BOT_TOKEN_1=DUMMY\n")
        system.link(path, str(secret))
    elif kind == "fifo":
        os.mkfifo(system.path(path))
    elif kind == "directory":
        system.dir(path)
    else:
        system.file(path, b"x" * (READ_MAX + 1), 0o600)


@pytest.mark.parametrize("kind", ["link", "fifo", "directory", "oversize"])
def test_an_unfit_file_in_the_bot_directory_is_skipped_with_a_log_line_and_the_rest_is_exported(
        core_system, core_as, caplog, tmp_path, kind):
    """Ссылку, канал или раздутый файл в своём каталоге ставит пользователь части бота: выгрузка
    без этого файла идёт, иначе одна ссылка останавливает все резервные копии сервера."""
    _host(core_system)
    _unfit(core_system, kind, f"{BOT_CONF}/display.yaml", tmp_path)
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        fd = core_as("agent").call("files.export", kind="backup", main="awg0", links=("awglink1",), extra="awgpair")
    got = _members(fd)
    assert [n for n, _, _ in got] == ["awg/awg0.conf", "root/gw-awglink1.conf", "awg/awglink1.conf",
                                      "awg/awgpair.conf", "bot/bot.env"], got
    assert all(b"GW_BOT_TOKEN" not in (d or b"") for _, _, d in got), "в выгрузку ушла цель ссылки"
    assert [r for r in caplog.records if f"{BOT_CONF}/display.yaml" in r.getMessage()], caplog.text


def test_the_adapter_token_comes_from_the_host_service_settings_not_from_the_bot_directory(core_system, core_as):
    """Файл окружения юнита части бота лежит у службы хоста; одноимённый файл в каталоге бота —
    не токен адаптера."""
    _host(core_system)
    core_system.file(f"{BOT_CONF}/bot.env", b"BOT_TOKEN=999999:DUMMY_PLANTED_BY_THE_BOT_xx\n", 0o600)
    fd = core_as("agent").call("files.export", kind="backup", main="awg0", links=(), extra=None)
    env = dict((n, d) for n, _, d in _members(fd))["bot/bot.env"]
    assert env == b"BOT_TOKEN=123456:DUMMY_DUMMY_DUMMY_DUMMY_xx\n", env
