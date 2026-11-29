"""_crypto.py — ключевая фраза копий и шифрование файла копии.

Только парольная фраза, и только через чат: администратор придумывает её сам и держит вне хоста; бот
принимает её сообщением, удаляет его и никогда не показывает фразу обратно — иначе она легла бы в тот же
канал, куда приезжают копии, и шифрование потеряло бы смысл. Хранится фраза ключом состояния модуля: на
живом хосте её защищают те же права, что и саму базу, а внутри копии она зашифрована сама собой.

Формат файла (самоописываемый — восстановлению не нужно знать режим заранее; тот же разбирает сценарий
восстановления на любом хосте):

    MAGIC(6) + режим(1) + [соль(16) при режиме 'P'] + SecretBox.encrypt(...)

`SecretBox.encrypt` уже несёт nonce(24) + шифротекст + метку (XSalsa20-Poly1305). Режим 'P' — ключ из
фразы (argon2id, соль в файле: та же фраза даёт тот же ключ где угодно); другого режима этот модуль
копией не снимает и присланным не принимает.

Режим 'K' — одноразовый ключ: под ним лежит только копия, которую модуль сам приготовил к
восстановлению (отложенная и подготовленная), а ключ — в её файле плана (0600) рядом. Фраза так не
покидает процесс агента: сценарий восстановления расшифровывает копию ключом плана, а не фразой. В
режиме 'K' присланный файл — «не режим фразы», как любой другой.
"""
from __future__ import annotations

from typing import Final, Literal

from nacl import pwhash, secret, utils

MAGIC: Final = b"AWGBK1"                   # копия awg-bot, формат 1
_PASSPHRASE: Final = b"P"
_ONE_KEY: Final = b"K"
_SALT: Final = pwhash.argon2id.SALTBYTES   # 16
_KEY: Final = secret.SecretBox.KEY_SIZE    # 32
# argon2id «moderate»: сотни миллисекунд и ≈ 256 МБ — разумно для разовых операций (копия раз в месяц,
# восстановление руками), заметно дороже для перебора фразы
_OPS: Final = pwhash.argon2id.OPSLIMIT_MODERATE
_MEM: Final = pwhash.argon2id.MEMLIMIT_MODERATE

Mode = Literal["passphrase", "other"]


class NotCopy(ValueError):
    """Не наш формат: нет подписи."""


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
    """Режим шифрованного файла: фраза или любой другой; подписи нет — `NotCopy`."""
    if not blob.startswith(MAGIC):
        raise NotCopy("нет подписи")
    return "passphrase" if blob[len(MAGIC):len(MAGIC) + 1] == _PASSPHRASE else "other"


def sealed(blob: bytes) -> bool:
    """Файл режима 'K' — приготовленный модулем к восстановлению, а не снятый копией."""
    return blob.startswith(MAGIC + _ONE_KEY)


HEAD: Final = len(MAGIC) + 1               # заголовок: подпись и режим


def new_key() -> bytes:
    """Свежий одноразовый ключ режима 'K'."""
    return bytes(utils.random(_KEY))


def seal(raw: bytes, key: bytes) -> bytes:
    """Зашифровать одноразовым ключом (режим 'K')."""
    return MAGIC + _ONE_KEY + bytes(secret.SecretBox(key).encrypt(raw))


def unseal(blob: bytes, key: bytes) -> bytes:
    """Расшифровать файл режима 'K' его ключом; ключ не тот или файл подделан — исключение NaCl
    (`CryptoError`), не тот режим — `NotCopy`."""
    if not blob.startswith(MAGIC + _ONE_KEY):
        raise NotCopy("не режим одноразового ключа")
    return bytes(secret.SecretBox(key).decrypt(blob[len(MAGIC) + 1:]))


def decrypt(blob: bytes, phrase: str) -> bytes:
    """Расшифровать файл режима 'P' фразой; фраза не подошла или файл подделан — исключение NaCl
    (`CryptoError`), не тот режим — `NotCopy`."""
    if mode(blob) != "passphrase":
        raise NotCopy("не режим фразы")
    off = len(MAGIC) + 1
    salt, body = blob[off:off + _SALT], blob[off + _SALT:]
    return bytes(secret.SecretBox(_key(phrase, salt)).decrypt(body))


__all__ = ["MAGIC", "Mode", "NotCopy", "decrypt", "encrypt", "mode", "new_key", "normalized", "seal", "sealed", "unseal", "HEAD"]
