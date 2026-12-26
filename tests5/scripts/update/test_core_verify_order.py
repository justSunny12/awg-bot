"""Подпись выпуска (`awgbot/core/verify.py`): архив с верным sha256 и неверной подписью отвергается до разбора tar.

Цена ошибки: tar читает расширенные заголовки в память целиком; архив, принесённый без подписи нашим ключом, но с
названным в подписи sha256, разбирается от root — служба хоста сервера или шлюза съедает память до снятия ядром,
и всё это время держит занятость (задания и подключение шлюза получают отказ).
"""
from __future__ import annotations

import base64
import io
import json

import pytest
from nacl.signing import SigningKey

from awgbot.core import verify
from tools import release_sign

pytestmark = pytest.mark.unit

NOT_A_TAR = b"DUMMY not an archive\n" * 64        # tar его не разберёт: разбор — отказ `archive`


@pytest.fixture
def keys(tmp_path):
    folder = tmp_path / "keys"
    folder.mkdir()
    main = SigningKey.generate()
    (folder / "main.pub").write_text(release_sign.pub_line(main) + "\n")
    return main, verify.trusted(folder)


def _forged(main: SigningKey, data: bytes) -> bytes:
    """Подпись с настоящим именем ключа, sha256 архива и версией — и чужими байтами подписи."""
    return json.dumps({"v": 1, "key": verify.key_id(bytes(main.verify_key)), "version": "5.0.1",
                       "sha256": verify.sha256_of(io.BytesIO(data)),
                       "sig": base64.b64encode(b"\0" * 64).decode()}).encode()


def test_a_bad_signature_over_the_right_sha_is_refused_before_tar_reads_the_archive(keys, monkeypatch):
    main, held = keys
    parsed: list[object] = []
    real = verify.archive_version

    def spy(f):
        parsed.append(f)
        return real(f)
    monkeypatch.setattr(verify, "archive_version", spy)
    with pytest.raises(verify.Refused) as ei:
        verify.verify(io.BytesIO(NOT_A_TAR), _forged(main, NOT_A_TAR), held)
    assert ei.value.why == "bad_signature", f"неподписанный архив разбирался: {ei.value.why}"
    assert parsed == [], "архив без подписи нашим ключом отдан разбору tar"
