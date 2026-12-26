"""verify.py — подпись выпуска: проверка без сети и без доверия тому, кто принёс архив.

Выпуск несёт рядом с архивом поставки подпись (`awg-bot.tgz.sig`):

    {"v":1,"key":"a1b2c3d4","version":"5.0.0","sha256":"<hex архива>",
     "sig":"<base64 ed25519 над строкой 'awg-bot-release/1\\n5.0.0\\n<sha256>'>"}

Открытые ключи — в установленной поставке (`core/keys/main.pub`, `spare.pub`:
одна строка base64 от 32 байт): основной подписывает все выпуски, запасной —
только выпуск со сменой утраченного основного. Подпись любым из двух годится;
поле `key` называет, каким (первые 8 hex от sha256 открытого ключа).

Порядок проверки: подпись разобрана по форме → ключ известен → подпись верна
над названными в ней версией и sha256 → sha256 архива, посчитанный здесь, тот
же → версия внутри архива (`awgbot/__version__.py`) та же. Любое расхождение —
отказ `Refused` с кодом причины; частичного доверия нет.

Модуль не импортирует ничего из `awgbot`: его же запускает файлом терминальное
обновление (`python -I <поставка>/awgbot/core/verify.py <архив> <подпись>`) —
из установленной поставки, а не из архива, который проверяется.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import sys
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Final, Literal, Mapping

from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

FORMAT: Final = "awg-bot-release/1"
KEYS_DIR: Final = Path(__file__).resolve().parent / "keys"
ROLES: Final = ("main", "spare")
SIG_MAX: Final = 1024                       # байт файла подписи: пять коротких полей
VERSION_FILE: Final = "awgbot/__version__.py"
VERSION_FILE_MAX: Final = 16 * 1024
MEMBERS_MAX: Final = 20000                  # членов архива до файла версии: поставка — сотни файлов
UNPACKED_MAX: Final = 512 * 1024 * 1024     # байт распакованного до файла версии
_VERSION: Final = re.compile(r"[0-9]{1,4}(?:\.[0-9]{1,6}){2,3}")
_SHA: Final = re.compile(r"[0-9a-f]{64}")
_KEY_ID: Final = re.compile(r"[0-9a-f]{8}")
_VERSION_LINE: Final = re.compile(r'^__version__ = "([^"\n]{1,32})"[ \t]*$', re.M)

# причина отказа → слова для человека (терминальное обновление печатает их как есть)
WORDS: Final[Mapping[str, str]] = {
    "no_keys": "в установленной поставке нет ключей подписи",
    "keys": "файл ключа подписи в установленной поставке повреждён",
    "sig_shape": "файл подписи не по форме",
    "unknown_key": "подпись сделана неизвестным ключом",
    "bad_signature": "подпись неверна",
    "sha_mismatch": "подпись — от другого архива",
    "no_version": "в архиве нет версии поставки",
    "archive": "архив не читается",
    "version_mismatch": "версия в архиве не та, что подписана",
}


RefusedWhy = Literal["no_keys", "keys", "sig_shape", "unknown_key", "bad_signature", "sha_mismatch", "no_version",
                     "archive", "version_mismatch"]                 # ключи `WORDS`


class Refused(Exception):
    """Архив не принят; `why` — код причины из `WORDS`."""

    def __init__(self, why: RefusedWhy) -> None:
        super().__init__(why)
        self.why: Final[RefusedWhy] = why

    def words(self) -> str:
        return WORDS.get(self.why, self.why)


@dataclass(frozen=True)
class Signature:
    key: str
    version: str
    sha256: str
    sig: bytes


@dataclass(frozen=True)
class Verified:
    """Принятый архив: версия, sha256 и роль ключа (`main` | `spare`)."""
    version: str
    sha256: str
    role: str


def key_id(pub: bytes) -> str:
    """Имя ключа в подписи: первые 8 hex от sha256 открытого ключа."""
    return hashlib.sha256(pub).hexdigest()[:8]


def message(version: str, sha256: str) -> bytes:
    """Что подписано: формат, версия и sha256 архива — строками."""
    return f"{FORMAT}\n{version}\n{sha256}".encode("ascii")


def parse(raw: bytes) -> Signature:
    """Файл подписи → поля; не по форме (лишние и недостающие поля, иная версия
    формата, длины) — `Refused("sig_shape")`."""
    if len(raw) > SIG_MAX:
        raise Refused("sig_shape")
    try:
        doc = json.loads(raw.decode("ascii"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise Refused("sig_shape") from None
    if not isinstance(doc, dict) or set(doc) != {"v", "key", "version", "sha256", "sig"}:
        raise Refused("sig_shape")
    key, version, sha, sig = doc["key"], doc["version"], doc["sha256"], doc["sig"]
    if type(doc["v"]) is not int or doc["v"] != 1 or not all(isinstance(x, str) for x in (key, version, sha, sig)):
        raise Refused("sig_shape")
    if _KEY_ID.fullmatch(key) is None or _VERSION.fullmatch(version) is None or _SHA.fullmatch(sha) is None:
        raise Refused("sig_shape")
    try:
        blob = base64.b64decode(sig, validate=True)
    except (binascii.Error, ValueError):
        raise Refused("sig_shape") from None
    if len(blob) != 64:
        raise Refused("sig_shape")
    return Signature(key, version, sha, blob)


def trusted(folder: Path = KEYS_DIR) -> dict[str, tuple[str, VerifyKey]]:
    """Ключи поставки: {имя ключа: (роль, ключ)}. Файла роли нет — роли нет; файл
    есть, а в нём не ключ — `Refused("keys")` (поставка повреждена — молчать
    нельзя); нет ни одного — `Refused("no_keys")`."""
    out: dict[str, tuple[str, VerifyKey]] = {}
    for role in ROLES:
        try:
            text = (folder / f"{role}.pub").read_text(encoding="ascii").strip()
        except FileNotFoundError:
            continue
        except (OSError, UnicodeDecodeError):
            raise Refused("keys") from None
        try:
            pub = base64.b64decode(text, validate=True)
        except (binascii.Error, ValueError):
            raise Refused("keys") from None
        if len(pub) != 32:
            raise Refused("keys")
        out[key_id(pub)] = (role, VerifyKey(pub))
    if not out:
        raise Refused("no_keys")
    return out


def check(sig: Signature, sha256: str, version: str, keys: Mapping[str, tuple[str, VerifyKey]]) -> str:
    """Подпись против посчитанного sha256 архива и версии из него; ответ — роль
    ключа. Сначала сама подпись (над тем, что в ней названо), потом сверка
    названного с фактом: неподписанным полям веры нет."""
    held = keys.get(sig.key)
    if held is None:
        raise Refused("unknown_key")
    role, key = held
    try:
        key.verify(message(sig.version, sig.sha256), sig.sig)
    except BadSignatureError:
        raise Refused("bad_signature") from None
    if sig.sha256 != sha256:
        raise Refused("sha_mismatch")
    if sig.version != version:
        raise Refused("version_mismatch")
    return role


def sha256_of(f: IO[bytes]) -> str:
    """sha256 файла с текущей позиции до конца."""
    h = hashlib.sha256()
    for chunk in iter(lambda: f.read(1 << 20), b""):
        h.update(chunk)
    return h.hexdigest()


def archive_version(f: IO[bytes]) -> str:
    """Версия поставки из `awgbot/__version__.py` внутри архива — чтением потока,
    на диск ничего не распаковывается. Файла нет, он не обычный файл, слишком
    велик или строка версии не по форме — `Refused("no_version")`; архив не
    читается или неправдоподобно велик — `Refused("archive")`."""
    seen = unpacked = 0
    try:
        with tarfile.open(fileobj=f, mode="r|gz") as tar:
            for member in tar:
                seen += 1
                unpacked += max(0, member.size)
                if seen > MEMBERS_MAX or unpacked > UNPACKED_MAX:
                    raise Refused("archive")
                name = member.name[2:] if member.name.startswith("./") else member.name
                if name != VERSION_FILE:
                    continue
                if not member.isreg() or member.size > VERSION_FILE_MAX:
                    raise Refused("no_version")
                got = tar.extractfile(member)
                text = got.read(VERSION_FILE_MAX + 1).decode("utf-8", "replace") if got is not None else ""
                m = _VERSION_LINE.search(text)
                if m is None or _VERSION.fullmatch(m.group(1)) is None:
                    raise Refused("no_version")
                return m.group(1)
    except (tarfile.TarError, OSError, EOFError):
        raise Refused("archive") from None
    raise Refused("no_version")


def verify(archive: IO[bytes], sig_raw: bytes, keys: Mapping[str, tuple[str, VerifyKey]] | None = None) -> Verified:
    """Архив (файл, открытый на чтение с начала; читается дважды — нужен `seek`)
    против подписи и ключей поставки."""
    sig = parse(sig_raw)
    held = trusted() if keys is None else keys
    if sig.key not in held:
        raise Refused("unknown_key")                 # до чтения архива: чужая подпись — ни байта работы
    archive.seek(0)
    sha = sha256_of(archive)
    if sha != sig.sha256:
        raise Refused("sha_mismatch") if _signed(sig, held) else Refused("bad_signature")
    if not _signed(sig, held):
        raise Refused("bad_signature")               # до разбора: неподписанный архив от root не читается tar'ом
    archive.seek(0)
    version = archive_version(archive)
    return Verified(version, sha, check(sig, sha, version, held))


def _signed(sig: Signature, keys: Mapping[str, tuple[str, VerifyKey]]) -> bool:
    try:
        keys[sig.key][1].verify(message(sig.version, sig.sha256), sig.sig)
        return True
    except BadSignatureError:
        return False


def main(argv: list[str]) -> int:
    """`verify.py <архив> <подпись>` — 0 и строка `ok <версия> <sha256> <роль>`;
    отказ — 1 и причина словами в stderr. `verify.py --describe <архив>` — версия
    и sha256 архива без проверки (их показывает человеку обновление без подписи)."""
    try:
        if len(argv) == 2 and argv[0] == "--describe":
            with open(argv[1], "rb") as f:
                sha = sha256_of(f)
                f.seek(0)
                print(f"{archive_version(f)} {sha}")
            return 0
        if len(argv) != 2:
            print("usage: verify.py <архив> <подпись> | --describe <архив>", file=sys.stderr)
            return 2
        with open(argv[1], "rb") as s:
            sig_raw = s.read(SIG_MAX + 1)
        with open(argv[0], "rb") as f:
            got = verify(f, sig_raw)
        print(f"ok {got.version} {got.sha256} {got.role}")
        return 0
    except Refused as e:
        print(f"подпись выпуска не принята: {e.words()}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"подпись выпуска не проверена: {e.strerror or e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
