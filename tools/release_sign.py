#!/usr/bin/env python3
"""
release_sign.py — подпись выпуска (awg-bot.tgz.sig) и ключи подписи.

Инструмент выпуска (docs/RELEASING.md), в поставку не идёт. Подпись — третий
артефакт рядом с архивом: ed25519 над строкой «формат, версия, sha256 архива»
(`awgbot/core/verify.py` — та же строка и та же проверка, что у установленной
поставки). Закрытый ключ (семя, 32 байта в base64) файлом не ложится никогда:

    python -m tools.release_sign sign dist/awg-bot.tgz          # → dist/awg-bot.tgz.sig
    python -m tools.release_sign sign --spare dist/awg-bot.tgz  # запасным (смена утраченного основного)
    python -m tools.release_sign pub                            # открытая часть ключа из связки: строка для main.pub
    python -m tools.release_sign keygen                         # новая пара: семя и строка открытого ключа на экран

Откуда семя: переменная окружения `AWG_RELEASE_SEED` (base64) — для запасного
ключа и проверок; иначе связка ключей macOS, запись `awg-bot-release-signing`
(`security add-generic-password -s awg-bot-release-signing -a awg-bot -w '<семя>'`).
`AWG_RELEASE_NO_KEYCHAIN=1` закрывает связку ключей: без `AWG_RELEASE_SEED` — отказ
(так идут тесты и сборки стенда — настоящий ключ выпусков им не положен).
`keygen` ничего не сохраняет: семя основного кладёт в связку владелец, семя
запасного хранится вне сборочной машины.

`sign` подписывает только тем ключом, чья открытая часть лежит в поставке
(`awgbot/core/keys/main.pub`; с `--spare` — `spare.pub`): подпись ключом,
которого установленные поставки не знают, никто не примет. После подписи
результат проверяется тем же модулем, что проверяет установленная поставка.
Код 0 — успех; 1 — отказ (причина в stderr); 2 — неверные аргументы.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import json
import os
import subprocess
import sys
from pathlib import Path

from nacl.signing import SigningKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from awgbot.core import verify  # noqa: E402

KEYCHAIN_SERVICE = "awg-bot-release-signing"
SEED_ENV = "AWG_RELEASE_SEED"
NO_KEYCHAIN_ENV = "AWG_RELEASE_NO_KEYCHAIN"     # 1 — связку ключей не читать (тесты, стенд)


class SignError(Exception):
    pass


def _seed() -> bytes:
    text = os.environ.get(SEED_ENV, "").strip()
    if not text:
        if os.environ.get(NO_KEYCHAIN_ENV, "") == "1":
            # прогон тестов и сборки стенда: настоящий ключ выпусков им не положен — ни молча, ни по ошибке
            raise SignError(f"связка ключей закрыта ({NO_KEYCHAIN_ENV}=1), а {SEED_ENV} не задана")
        try:
            got = subprocess.run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-w"],
                                 capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as e:
            raise SignError(f"связка ключей не ответила: {e}") from None
        if got.returncode != 0:
            raise SignError(f"в связке ключей нет записи {KEYCHAIN_SERVICE} (и {SEED_ENV} не задана)")
        text = got.stdout.strip()
    try:
        seed = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise SignError("семя ключа — не base64") from None
    if len(seed) != 32:
        raise SignError("семя ключа — не 32 байта")
    return seed


def pub_line(key: SigningKey) -> str:
    return base64.b64encode(bytes(key.verify_key)).decode("ascii")


def sign(archive: Path, role: str, keys_dir: Path = verify.KEYS_DIR) -> bytes:
    """Подпись архива ключом роли `role`; текст файла подписи."""
    key = SigningKey(_seed())
    pub = bytes(key.verify_key)
    held = verify.trusted(keys_dir)
    known = held.get(verify.key_id(pub))
    if known is None or known[0] != role:
        want = "spare.pub" if role == "spare" else "main.pub"
        raise SignError(f"открытая часть этого ключа — не {keys_dir.name}/{want} поставки: такую подпись никто не примет")
    with open(archive, "rb") as f:
        sha = verify.sha256_of(f)
        f.seek(0)
        version = verify.archive_version(f)
    sig = key.sign(verify.message(version, sha)).signature
    raw = json.dumps({"v": 1, "key": verify.key_id(pub), "version": version, "sha256": sha,
                      "sig": base64.b64encode(sig).decode("ascii")}, separators=(",", ":")).encode("ascii") + b"\n"
    with open(archive, "rb") as f:
        got = verify.verify(f, raw, held)                # та же проверка, что у установленной поставки
    if got.role != role:
        raise SignError("подпись прошла проверку не той ролью ключа")
    return raw


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="release_sign", description="подпись выпуска и ключи подписи")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sign")
    s.add_argument("archive")
    s.add_argument("--spare", action="store_true")
    s.add_argument("--out", default="")
    sub.add_parser("pub")
    sub.add_parser("keygen")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "keygen":
            key = SigningKey.generate()
            print(f"семя (закрытая часть, хранить в тайне): {base64.b64encode(bytes(key)).decode('ascii')}")
            print(f"открытый ключ (строка файла .pub):      {pub_line(key)}")
            print(f"имя ключа в подписи:                    {verify.key_id(bytes(key.verify_key))}")
            return 0
        if args.cmd == "pub":
            key = SigningKey(_seed())
            print(pub_line(key))
            return 0
        archive = Path(args.archive)
        raw = sign(archive, "spare" if args.spare else "main")
        out = Path(args.out) if args.out else archive.with_name(archive.name + ".sig")
        out.write_bytes(raw)
        print(f"{out}: подпись {json.loads(raw)['key']} ({'запасной' if args.spare else 'основной'} ключ)")
        return 0
    except (SignError, verify.Refused) as e:
        text = e.words() if isinstance(e, verify.Refused) else str(e)
        print(f"release_sign: {text}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"release_sign: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
