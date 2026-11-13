"""Выпуск резервной копии скачивается вместе с подписью: архив и `<архив>.sig` — рядом, 0600.

Подпись проверяет `awg-bot restore` ключами установленной поставки до остановки службы
(test_restore_release_sig_shell); здесь — что она доезжает до него: из чата (каталог копий,
`--release`), из терминала (каталог операции) и через `--archive` инструмента выпуска; что
прежняя подпись не остаётся рядом с архивом выпуска без подписи; что отказ запуска убирает
и архив, и подпись. Сверка sha256 с выпуском — как прежде.
"""
from __future__ import annotations

import json
import os

import pytest

import awgbot.common.config as cfg
from awgbot.domain.fleet import restore as fr
from awgbot.domain.releases import github as ghub
from awgbot.agent.updates.github import release as ghrel
from awgbot.common.netbytes import Asset
from tests.unit.test_restore_release import BLOB, HEX, _label, github  # noqa: F401 — фикстура

pytestmark = pytest.mark.unit

SIG = b'{"v":1,"key":"DUMMY"}\n'


def _signed() -> Asset:
    out = Asset(BLOB)
    out.sig = SIG
    return out


def _mode(path) -> int:
    return os.stat(path).st_mode & 0o777


def test_the_release_is_downloaded_with_its_signature_side_by_side(monkeypatch, tmp_path):
    """Настоящее скачивание: архив сверен по sha256, подпись — вторым запросом; оба 0600."""
    asked = []

    def request(url, accept):
        asked.append(url)
        return {"DUMMY-asset": BLOB, "DUMMY-sig": SIG}[url]
    monkeypatch.setattr(ghub, "_request", request)
    rel = ghrel.Release(tag="v4.0.1", version=ghrel.parse_version("4.0.1"), body="", asset_url="DUMMY-asset",
                          sha256=HEX, sig_url="DUMMY-sig")
    path = fr.fetch_release({"release": rel, "version": "4.0.1"}, dest_dir=str(tmp_path), name="r.tgz")
    assert asked == ["DUMMY-asset", "DUMMY-sig"]
    assert open(path, "rb").read() == BLOB and open(path + fr.SIG_SUFFIX, "rb").read() == SIG
    assert _mode(path) == 0o600 and _mode(path + fr.SIG_SUFFIX) == 0o600


def test_a_wrong_archive_is_refused_and_no_signature_lands(monkeypatch, tmp_path):
    monkeypatch.setattr(ghub, "_request", lambda url, accept: b"DUMMY-other" if url == "DUMMY-asset" else SIG)
    rel = ghrel.Release(tag="v4.0.1", version=ghrel.parse_version("4.0.1"), body="", asset_url="DUMMY-asset",
                          sha256=HEX, sig_url="DUMMY-sig")
    with pytest.raises(ghrel.UpdateError):
        fr.fetch_release({"release": rel, "version": "4.0.1"}, dest_dir=str(tmp_path), name="r.tgz")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.usefixtures("github")
def test_a_release_without_a_signature_leaves_no_former_one_beside(tmp_path):
    """Прежняя подпись рядом с новым архивом выглядела бы его подписью — она уходит."""
    stale = tmp_path / ("r.tgz" + fr.SIG_SUFFIX)
    stale.write_bytes(SIG)
    path = fr.fetch_release(fr.plan_release(_label("4.0.1")), dest_dir=str(tmp_path), name="r.tgz")
    assert open(path, "rb").read() == BLOB and not stale.exists()


@pytest.mark.usefixtures("github")
def test_the_chat_fetches_the_signature_into_the_backup_dir(services, monkeypatch, tmp_path):
    monkeypatch.setattr(cfg, "BACKUP_DIR", tmp_path)
    monkeypatch.setattr(ghub, "download_asset", lambda r: _signed())
    plan = {"release": fr.public(fr.plan_release(_label("4.0.1")))}
    path = services.prepare_restore_release(plan)
    assert os.path.dirname(path) == str(tmp_path) and os.path.basename(path) == fr.RELEASE_FILE
    assert open(path + fr.SIG_SUFFIX, "rb").read() == SIG and _mode(path + fr.SIG_SUFFIX) == 0o600


@pytest.mark.usefixtures("github")
def test_the_terminal_tool_lays_the_signature_beside_its_out(monkeypatch, tmp_path, capsys):
    from tools import restore_release as tool
    monkeypatch.setattr(ghub, "download_asset", lambda r: _signed())
    meta = tmp_path / "backup-meta.json"
    meta.write_text(json.dumps(_label("4.0.1")), encoding="utf-8")
    out = tmp_path / "op" / "release.tgz"
    out.parent.mkdir()
    assert tool.main(["--meta", str(meta), "--out", str(out)]) == 0
    assert out.read_bytes() == BLOB and (tmp_path / "op" / ("release.tgz" + fr.SIG_SUFFIX)).read_bytes() == SIG
    capsys.readouterr()


@pytest.mark.usefixtures("github")
def test_the_tool_carries_the_bots_signature_along_with_the_archive(tmp_path, capsys):
    """`--archive` (выпуск скачал бот): подпись рядом с ним едет рядом с копией в --out, 0600;
    у архива бота подписи нет — прежней рядом с --out тоже не остаётся."""
    from tools import restore_release as tool
    meta = tmp_path / "backup-meta.json"
    meta.write_text(json.dumps(_label("4.0.1")), encoding="utf-8")
    given = tmp_path / fr.RELEASE_FILE
    given.write_bytes(BLOB)
    (tmp_path / (fr.RELEASE_FILE + fr.SIG_SUFFIX)).write_bytes(SIG)
    out = tmp_path / "op" / "release.tgz"
    out.parent.mkdir()
    sig_out = tmp_path / "op" / ("release.tgz" + fr.SIG_SUFFIX)
    assert tool.main(["--meta", str(meta), "--out", str(out), "--archive", str(given)]) == 0
    assert capsys.readouterr().out == "4.0.1\n"
    assert out.read_bytes() == BLOB and sig_out.read_bytes() == SIG and _mode(sig_out) == 0o600
    (tmp_path / (fr.RELEASE_FILE + fr.SIG_SUFFIX)).unlink()
    assert tool.main(["--meta", str(meta), "--out", str(out), "--archive", str(given)]) == 0
    assert out.read_bytes() == BLOB and not sig_out.exists(), "подпись прежнего выпуска осталась рядом"
    capsys.readouterr()


async def test_a_failed_launch_removes_the_release_and_its_signature(services, monkeypatch, tmp_path):
    from awgbot.bot.handlers import restore as rs
    from awgbot.domain.selfupdate import marks
    from tests.conftest import FakeBot, FakeCallback, FakeMessage, FakeState
    monkeypatch.setattr(marks, "install_busy", lambda: False)
    rel = tmp_path / fr.RELEASE_FILE
    rel.write_bytes(b"DUMMY")
    sig = tmp_path / (fr.RELEASE_FILE + fr.SIG_SUFFIX)
    sig.write_bytes(SIG)
    services.prepare_restore_release = lambda plan: str(rel)
    services.prepare_restore = lambda blob, plan=None: "/tmp/DUMMY"

    def launch(path, release=""):
        raise OSError("DUMMY")
    services.launch_restore = launch
    state = FakeState()
    services.restore_stash("aaaaaaaaaaaa", b"DUMMY", {}, "")
    await state.update_data(restore_fp="aaaaaaaaaaaa")
    bot = FakeBot()
    msg = FakeMessage(chat_id=cfg.ADMIN_ID, user_id=cfg.ADMIN_ID, bot=bot)
    cb = FakeCallback(message=msg, user_id=cfg.ADMIN_ID, bot=bot)
    with pytest.raises(OSError):
        await rs.run_restore(cb, services, state, "aaaaaaaaaaaa")
    assert not rel.exists() and not sig.exists()
