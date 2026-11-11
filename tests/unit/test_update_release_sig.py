"""Самообновление из чата и подпись для набора шлюза; причины отказа в журнале.

Служба хоста получает подпись текстом: принятую она кладёт файлом рядом со
своим архивом (`<архив>.sig`, 0600), установщик сохраняет пару в
`$INSTALL_DIR/.release`, и `awg-bot gw-kit` без аргумента везёт шлюзу архив
вместе с подписью. Конец обновления убирает из `/tmp` и архив, и подпись.
Отказ проверки — строкой в журнал службы хоста с кодовым словом причины и
версией из подписи.

Цена ошибки: после самообновления (основной путь) в `.release` архив без
подписи — набор повезёт шлюзу с ключами архив, который его `awg-bot update`
отвергнет; подпись, оставшаяся в `/tmp` после обновления или отказа, —
мусор от root на каждую попытку; отказ без причины в журнале — на хосте не
видно, почему выпуск не встал.

Хост службы — подставной (`FakeHost`), архив и подпись — настоящие (ключ
теста); `release_keep` и конец второй половины — настоящий скрипт.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import subprocess
from pathlib import Path

import pytest
from nacl.signing import SigningKey

from awgbot.core import verify
from awgbot.core.os.programs import AWG_BOT
from awgbot.core.update.ops import Update
from awgbot.proto.errors import ApiError
from tests.botscript import flat
from tests.corekit import FakeHost, File, installer_units, release_tgz
from tests.unit.test_cli_script import _extract_func
from tests.unit.test_gwkit import _run_built, _signed_release
from tests.unit.test_update_prev_data import _Cross, _pair
from tools import gwkit

pytestmark = pytest.mark.unit


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fd(tmp_path: Path, data: bytes) -> int:
    path = tmp_path / f"blob-{os.urandom(4).hex()}"
    path.write_bytes(data)
    return os.open(path, os.O_RDONLY)


def _box(keys_dir: Path):
    host = FakeHost(helpers=(AWG_BOT,))
    host.files[AWG_BOT] = File(b"", 0o755)
    return host, Update(host, keys_dir=keys_dir)


def _keys(folder: Path) -> SigningKey:
    folder.mkdir()
    key = SigningKey.generate()
    (folder / "main.pub").write_text(base64.b64encode(bytes(key.verify_key)).decode() + "\n", encoding="ascii")
    return key


def _sig(key: SigningKey, data: bytes, version: str = "5.0.1") -> str:
    sha = _sha(data)
    return json.dumps({"v": 1, "key": verify.key_id(bytes(key.verify_key)), "version": version, "sha256": sha,
                       "sig": base64.b64encode(key.sign(verify.message(version, sha)).signature).decode()})


# ── служба хоста: подпись рядом с архивом ────────────────────────────────────

def test_without_keys_no_signature_file_is_laid(tmp_path):
    """Переходное состояние (ключей в поставке нет): подпись проверить нечем —
    файлом она не ложится, как и прежде."""
    host, up = _box(tmp_path / "no-keys")
    data = release_tgz()
    up.apply(_fd(tmp_path, data), "{}", "", _sha(data))
    (unit,) = installer_units(host)
    assert [p for p in host.files if p.startswith("/tmp/")] == [unit.args[1]]


def test_a_signature_that_does_not_land_does_not_stop_the_install(tmp_path, caplog):
    """Файл подписи не лёг (место, права) — обновление идёт, пара сохранится без
    подписи, как прежде; причина — в журнале."""
    key = _keys(tmp_path / "keys")
    host, up = _box(tmp_path / "keys")
    real = host.write

    def write(path, data, *, mode=0o600):
        if path.endswith(".sig"):
            raise OSError(28, "No space left on device")
        return real(path, data, mode=mode)
    host.write = write
    data = release_tgz()
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        got = up.apply(_fd(tmp_path, data), _sig(key, data), "", _sha(data))
    assert got.signed and len(installer_units(host)) == 1
    assert [p for p in host.files if p.startswith("/tmp/")] == [installer_units(host)[0].args[1]]
    assert "подпись v5.0.1 рядом с архивом не легла" in caplog.text, caplog.text


@pytest.mark.parametrize("why, make", [
    ("unknown_key", lambda key, data: _sig(SigningKey.generate(), data)),
    ("version_mismatch", lambda key, data: _sig(key, data, version="5.0.2")),
    ("no_sig", lambda key, data: ""),
    ("sig_shape", lambda key, data: "{}"),
])
def test_a_refusal_is_logged_with_its_reason_and_version(tmp_path, caplog, why, make):
    key = _keys(tmp_path / "keys")
    host, up = _box(tmp_path / "keys")
    data = release_tgz("5.0.1")
    sig = make(key, data)
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        with pytest.raises(ApiError) as ei:
            up.apply(_fd(tmp_path, data), sig, "", _sha(data))
    assert ei.value.data["why"] == why
    version = "5.0.2" if why == "version_mismatch" else ("?" if why in ("no_sig", "sig_shape") else "5.0.1")
    (line,) = [r.getMessage() for r in caplog.records if "отклонено" in r.getMessage()]
    assert line == f"обновление отклонено: {why} (v{version} по подписи)", line
    assert "/tmp" not in line and (not sig or sig not in line), "в журнал ушли путь или подпись"
    assert [p for p in host.files if p.startswith("/tmp/")] == [], "после отказа остался архив или подпись"


def test_without_keys_a_wrong_sha_is_logged_too(tmp_path, caplog):
    host, up = _box(tmp_path / "no-keys")
    data = release_tgz()
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        with pytest.raises(ApiError):
            up.apply(_fd(tmp_path, data), "", "", "0" * 64)
    assert "обновление отклонено: sha_mismatch (v? по подписи)" in caplog.text, caplog.text


# ── вся цепочка: служба хоста → .release → набор шлюза ───────────────────────

def _release_keep(root: Path, tgz: Path) -> subprocess.CompletedProcess:
    """Настоящая release_keep над установкой `root`: архив и пометка «подпись принята»
    — как их передаёт первая половина обновления."""
    src = flat()
    prog = "\n".join([
        "set -euo pipefail",
        f'INSTALL_DIR="{root}"; RELEASE_DIR="$INSTALL_DIR/.release"',
        'log() { echo "LOG $*"; }; warn() { echo "WARN $*" >&2; }; is_gateway_role() { return 1; }',
        _extract_func(src, "tree_version"), _extract_func(src, "release_keep"),
        "release_keep",
    ])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                          env={"PATH": "/usr/bin:/bin", "AWG_UPDATE_TGZ": str(tgz), "AWG_UPDATE_SIG": "1"})


def test_a_self_update_from_the_chat_leaves_a_pair_the_gateway_kit_carries(tmp_path, monkeypatch):
    root, cache, release = _signed_release(tmp_path, monkeypatch)
    sig = release.with_name("awg-bot.tgz.sig").read_text(encoding="utf-8")
    host, up = _box(tmp_path / "keys")
    data = release.read_bytes()
    up.apply(_fd(tmp_path, data), sig, "", _sha(data))
    (unit,) = installer_units(host)
    path = unit.args[1]
    assert host.files[path + ".sig"] == File(sig.encode(), 0o600)
    # файлы службы хоста — на диск, как их увидит установщик
    dl = tmp_path / "tmp"
    dl.mkdir()
    tgz = dl / Path(path).name
    tgz.write_bytes(host.files[path].data)
    Path(f"{tgz}.sig").write_bytes(host.files[path + ".sig"].data)
    r = _release_keep(root, tgz)
    assert r.returncode == 0 and "архив выпуска с подписью сохранён для набора шлюза" in r.stdout, r.stdout + r.stderr
    assert (root / ".release" / "awg-bot.tgz.sig").read_text(encoding="utf-8") == sig
    kit = gwkit.build(root, cache)
    assert f"{gwkit.MARK}awg-bot.tgz.sig\n" in kit.decode("utf-8"), "набор шлюза — без подписи"
    r, seen = _run_built(tmp_path, kit, cache)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (seen / "awg-bot.tgz").read_bytes() == data and (seen / "awg-bot.tgz.sig").read_text(encoding="utf-8") == sig


def _cleanup_under(host: _Cross, folder: Path) -> None:
    """Конец обновления убирает только из /tmp: в копии скрипта «/tmp» — каталог теста."""
    text = host.script.read_text(encoding="utf-8")
    text, n = re.subn(r'^(\s*)/tmp/\*\) if \[\[ -f "\$AWG_UPDATE_CLEANUP" \]\]',
                      lambda m: f'{m.group(1)}{folder}/*) if [[ -f "$AWG_UPDATE_CLEANUP" ]]', text, count=1, flags=re.M)
    assert n == 1
    host.script.write_text(text, encoding="utf-8")


def test_the_end_of_the_update_removes_the_archive_and_its_signature(tmp_path):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    dl = tmp_path / "tmpdir-of-core"
    _cleanup_under(host, dl)
    tgz = _pair(dl)
    os.replace(tgz, dl / "awg-bot-update-0011223344556677.tgz")
    os.replace(dl / "awg-bot.tgz.sig", dl / "awg-bot-update-0011223344556677.tgz.sig")
    tgz = dl / "awg-bot-update-0011223344556677.tgz"
    keep = (dl / "awg-bot-update-other.tgz.sig")
    keep.write_bytes(b"DUMMY")                             # чужой файл рядом не трогается
    r = host.run("__post_update", "0", env={"AWG_UPDATE_TGZ": str(tgz), "AWG_UPDATE_SIG": "1",
                                            "AWG_UPDATE_CLEANUP": str(tgz)})
    assert r.returncode == 0, r.stdout + r.stderr
    assert {p.name for p in (host.inst / ".release").iterdir()} == {"awg-bot.tgz", "awg-bot.tgz.sig", "version"}
    assert sorted(p.name for p in dl.iterdir()) == ["awg-bot-update-other.tgz.sig"], "архив или подпись остались"


def test_a_cleanup_folder_takes_no_neighbour_with_it(tmp_path):
    """Установщик просит убрать каталог: файл «<каталог>.sig» рядом — чужой, не трогается."""
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    base = tmp_path / "tmpdir-of-installer"
    base.mkdir()
    _cleanup_under(host, base)
    folder = base / "tmp.DUMMY"
    _pair(folder)
    stranger = base / "tmp.DUMMY.sig"
    stranger.write_bytes(b"DUMMY")
    r = host.run("__post_update", "0", env={"AWG_UPDATE_CLEANUP": str(folder)})
    assert r.returncode == 0, r.stdout + r.stderr
    assert not folder.exists() and stranger.exists()
