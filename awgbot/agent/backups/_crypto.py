"""_crypto.py — ключевая фраза копий и шифрование файла копии.

Только парольная фраза, и только через чат: администратор придумывает её сам и держит вне хоста; бот
принимает её сообщением, удаляет его и никогда не показывает фразу обратно — иначе она легла бы в тот же
канал, куда приезжают копии, и шифрование потеряло бы смысл. Хранится фраза ключом состояния модуля: на
живом хосте её защищают те же права, что и саму базу, а внутри копии она зашифрована сама собой.

Формат файла (самоописываемый — восстановлению не нужно знать режим заранее; тот же разбирает сценарий
восстановления на любом хосте):

    MAGIC(6) + режим(1) + [соль(16) при режиме 'P'] + SecretBox.encrypt(...)

`SecretBox.encrypt` уже несёт nonce(24) + шифротекст + метку (XSalsa20-Poly1305). Режим 'P' — ключ из
фразы (argon2id, соль в файле: та же фраза даёт тот же ключ где угодно); 'R' — случайный ключ копий
прежних выпусков: такие копии этот модуль не снимает и не принимает.
"""
from __future__ import annotations

from typing import Final, Literal

from nacl import pwhash, secret, utils

MAGIC: Final = b"AWGBK1"                   # копия awg-bot, формат 1
_PASSPHRASE: Final = b"P"
_RANDOM: Final = b"R"
_SALT: Final = pwhash.argon2id.SALTBYTES   # 16
_KEY: Final = secret.SecretBox.KEY_SIZE    # 32
# argon2id «moderate»: сотни миллисекунд и ≈ 256 МБ — разумно для разовых операций (копия раз в месяц,
# восстановление руками), заметно дороже для перебора фразы
_OPS: Final = pwhash.argon2id.OPSLIMIT_MODERATE
_MEM: Final = pwhash.argon2id.MEMLIMIT_MODERATE

Mode = Literal["passphrase", "random"]


class NotCopy(ValueError):
    """Не наш формат (нет подписи) или неизвестный режим в заголовке."""


def _key(phrase: str, salt: bytes) -> bytes:
    return bytes(pwhash.argon2id.kdf(_KEY, phrase.encode("utf-8"), salt, opslimit=_OPS, memlimit=_MEM))


def normalized(phrase: str) -> str:
    """Фраза без пробелов по краям — такой её хранит модуль и такой ею шифрует."""
    return (phrase or "").strip()


def encrypt(raw: bytes, phrase: str) -> bytes:
    """Зашифровать фразой (режим 'P', свежая соль в файле)."""
    if not phrase:
        raise ValueError("фраза пуста")
    salt = utils.random(_SALT)
    return MAGIC + _PASSPHRASE + salt + bytes(secret.SecretBox(_key(phrase, salt)).encrypt(raw))


def mode(blob: bytes) -> Mode:
    """Режим шифрованного файла; не наш формат — `NotCopy`."""
    if not blob.startswith(MAGIC):
        raise NotCopy("нет подписи")
    got = blob[len(MAGIC):len(MAGIC) + 1]
    if got == _PASSPHRASE:
        return "passphrase"
    if got == _RANDOM:
        return "random"
    raise NotCopy("неизвестный режим")


def decrypt(blob: bytes, phrase: str) -> bytes:
    """Расшифровать файл режима 'P' фразой; фраза не подошла или файл подделан — исключение NaCl
    (`CryptoError`), не тот режим — `NotCopy`."""
    if mode(blob) != "passphrase":
        raise NotCopy("не режим фразы")
    off = len(MAGIC) + 1
    salt, body = blob[off:off + _SALT], blob[off + _SALT:]
    return bytes(secret.SecretBox(_key(phrase, salt)).decrypt(body))


__all__ = ["MAGIC", "Mode", "NotCopy", "decrypt", "encrypt", "mode", "normalized"]
