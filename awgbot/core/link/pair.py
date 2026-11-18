"""pair.py — линк пары серверов (резерв): скрипт `reserve-pair-setup.sh` под службой хоста.

Шаги — приглашение, принятие, ключи после кода, новый адрес второй стороны (без переподъёма
линка), смена ключей, снятие. Ключи второй стороны и PSK идут скрипту окружением (в
аргументах их нет), каждый — по форме ключа WireGuard (кодек договора); файлов скрипту агент
не даёт. Каталог конфигов — константа службы хоста.

Шаги `--stage` и `--rekey-stage` создают ключи и печатают их строками `КЛЮЧ=значение`: агент
везёт их второй стороне. Вывод уходит вычищенным от ключей, поэтому значения идут отдельным
полем ответа — только у удавшегося прогона и только из вывода до чистки; закрытый ключ своей
стороны (`PAIR_VPS_PRIV`) агенту не нужен и в ответ не попадает.
"""
from __future__ import annotations

import logging
import re
from typing import Final, Literal, Mapping

from awgbot.core.link import _script as S
from awgbot.core.link._res import PAIR_NAME, PAIR_SCRIPT
from awgbot.core.link.model import (SCRIPT_S, Endpoint, Obf, PairJoinHow, PairKeys, PairLink, PairPeerHow,
                                    PairRekeyHow, PairRekeyStep, PairRollbackHow, PairSecret, PairStaged, PairState)
from awgbot.core.model import Ran
from awgbot.core.os import scriptout
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Done, Host, read_failed
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import SHAPES, WgKey, WgPriv

log = logging.getLogger("awgbot.core")

READ_S: Final = 4.0
STAMP: Final = "# awg-bot: пара "                    # штамп приглашения в конфиге линка пары
OBF_KEYS: Final = ("jc", "jmin", "jmax", "s1", "s2", "s3", "s4", "h1", "h2", "h3", "h4")
_VALUE_LINE: Final = re.compile(r"^([A-Z][A-Z0-9_]{0,31})=(\S+)$", re.M)
_ANY: Final = range(256)


class Pair:
    def __init__(self, host: Host, *, scripts: str | None, conf_dir: str, scale: float = 1.0) -> None:
        """`scripts` — каталог скриптов поставки (с косой чертой на конце); нет —
        `unavailable`. `conf_dir` — каталог конфигов AWG: скрипту — `CONF_DIR`. `scale` —
        множитель ожидания замка прогона."""
        self._host: Final = host
        self._scripts: Final = scripts
        self._conf_dir: Final = conf_dir.rstrip("/")
        self._gate: Final = Gate("link.pair", S.LOCK_WAIT_S * scale)   # два прогона скрипта линка пары разом не идут

    # ── шаги ────────────────────────────────────────────────────────────────
    def stage(self, link: PairLink) -> PairStaged:
        done = self._run(link, "--stage", {}, invite=True)
        return self._staged(done, "stage", "ok")

    def join(self, link: PairLink, priv: WgPriv, peer_pub: WgKey, endpoint: Endpoint, obf: Obf) -> Ran[PairJoinHow]:
        env = {"PAIR_PRIV": str(priv), "PAIR_PEER_PUB": str(peer_pub),
               "PAIR_ENDPOINT": S.endpoint("endpoint", str(endpoint)), **_obf(obf)}
        hows: Mapping[str, PairJoinHow] = {"ok": "joined"}
        return S.outcome(self._run(link, "--join", env, invite=True), "join", hows, where=PAIR_SCRIPT)

    def peer_put(self, link: PairLink, priv: WgPriv, peer_pub: WgKey, psk: WgPriv | None, obf: Obf) -> Ran[PairPeerHow]:
        env = {"PAIR_PRIV": str(priv), "PAIR_PEER_PUB": str(peer_pub), **_obf(obf)}
        if psk is not None:
            env["PAIR_PSK"] = str(psk)
        hows: Mapping[str, PairPeerHow] = {"set": "set"}
        return S.outcome(self._run(link, "--set-peer", env), "peer", hows, where=PAIR_SCRIPT)

    def endpoint_put(self, link: PairLink, endpoint: Endpoint) -> Ran[PairPeerHow]:
        env = {"PAIR_ENDPOINT": S.endpoint("endpoint", str(endpoint))}
        hows: Mapping[str, PairPeerHow] = {"set": "set"}
        return S.outcome(self._run(link, "--set-endpoint", env), "endpoint", hows, where=PAIR_SCRIPT)

    def rekey_stage(self, link: PairLink) -> PairStaged:
        return self._staged(self._run(link, "--rekey-stage", {}), "rekey", "staged")

    def rekey(self, link: PairLink, step: PairRekeyStep) -> Ran[PairRekeyHow]:
        if step not in ("commit", "drop"):
            raise invalid("step", "enum")
        hows: tuple[PairRekeyHow, ...] = ("committed", "dropped")
        return S.outcome(self._run(link, f"--rekey-{step}", {}), "rekey", hows, where=PAIR_SCRIPT)

    def rollback(self, link: PairLink) -> Ran[PairRollbackHow]:
        hows: Mapping[str, PairRollbackHow] = {"ok": "done"}
        return S.outcome(self._run(link, "--rollback", {}), "rollback", hows, where=PAIR_SCRIPT)

    def _run(self, link: PairLink, mode: str, extra: dict[str, str], *, invite: bool = False) -> Done | None:
        env = {"PAIR_IF": str(link.iface), "PAIR_CIDR": S.link_net("link.net", str(link.net)),
               "PAIR_PORT": str(int(link.port)), "CONF_DIR": self._conf_dir}
        if link.pair_id is not None:
            env["PAIR_ID"] = S.ident("link.pair_id", link.pair_id)
        elif invite:
            raise invalid("link.pair_id", "required")
        env.update(extra)
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})
        with self._gate:
            return S.run(self._host, self._scripts, PAIR_SCRIPT, [mode], env, timeout=SCRIPT_S)

    def _staged(self, done: Done | None, label: str, word: str) -> PairStaged:
        hows: Mapping[str, Literal["staged"]] = {word: "staged"}
        ran: Ran[Literal["staged"]] = S.outcome(done, label, hows, where=PAIR_SCRIPT)
        if ran.end != "ok" or done is None:
            return PairStaged(ran, None)
        keys = _keys(done.out)
        if keys is None:
            log.warning("%s: ключи второй стороны в выводе не названы", PAIR_SCRIPT)
            return PairStaged(scriptout.refused("unknown", text=done.out), None)
        return PairStaged(ran, keys)

    # ── чтения ──────────────────────────────────────────────────────────────
    def state(self, iface: str) -> PairState:
        _pair_name(iface)
        text = self._conf(iface)
        up = self._host.run(["awg", "show", iface, "listen-port"], timeout=READ_S, ok=_ANY).code == 0
        if text is None:
            return PairState(False, up, None, None, self._host.exists(self._path(iface) + ".next"))
        stamp = next((ln[len(STAMP):].strip() for ln in text.splitlines() if ln.startswith(STAMP)), "")
        endpoint = _value(text, "Endpoint")
        return PairState(True, up, stamp if re.fullmatch(r"[0-9a-f]{16}", stamp) else None,
                         endpoint if endpoint and 3 <= len(endpoint) <= 259 else None,
                         self._host.exists(self._path(iface) + ".next"))

    def keys(self, iface: str) -> PairSecret:
        _pair_name(iface)
        text = self._conf(iface)
        if text is None:
            raise invalid("iface", "unknown")
        priv = _value(text, "PrivateKey")
        psk = _value(text, "PresharedKey")
        if priv is None or not SHAPES[WgPriv](priv) or (psk is not None and not SHAPES[WgPriv](psk)):
            raise read_failed(self._path(iface), OSError(22, "shape"))
        return PairSecret(WgPriv(psk) if psk else None, WgPriv(priv))

    def _path(self, iface: str) -> str:
        return f"{self._conf_dir}/{iface}.conf"

    def _conf(self, iface: str) -> str | None:
        path = self._path(iface)
        try:
            return self._host.read(path).decode("utf-8", "replace")
        except (FileNotFoundError, IsADirectoryError):
            return None
        except OSError as e:
            raise read_failed(path, e) from None



def _obf(obf: Obf) -> dict[str, str]:
    return {key.upper(): S.obf(f"obf.{key}", str(getattr(obf, key))) for key in OBF_KEYS}


def _keys(out: str) -> PairKeys | None:
    """Ключи второй стороны из вывода до чистки: по ключу — форма; повтор — последнее значение."""
    found: dict[str, str] = {}
    for m in _VALUE_LINE.finditer(out):
        found[m.group(1)] = m.group(2)
    self_pub, peer_pub, peer_priv = found.get("PAIR_VPS_PUB"), found.get("PAIR_PEER_PUB"), found.get("PAIR_PEER_PRIV")
    psk = found.get("PAIR_PSK")
    if not (self_pub and peer_pub and peer_priv and SHAPES[WgKey](self_pub) and SHAPES[WgKey](peer_pub)
            and SHAPES[WgPriv](peer_priv) and (psk is None or SHAPES[WgPriv](psk))):
        return None
    try:
        obf = Obf(**{key: S.obf(key, found.get(key.upper(), "")) for key in OBF_KEYS})
    except ApiError:
        return None
    return PairKeys(WgKey(self_pub), WgKey(peer_pub), WgPriv(peer_priv), WgPriv(psk) if psk else None, obf)


def _value(text: str, key: str) -> str | None:
    m = re.search(rf"^[ \t]*{key}[ \t]*=[ \t]*(\S+)", text, re.M)
    return m.group(1) if m else None


def _pair_name(iface: str) -> None:
    if PAIR_NAME.fullmatch(iface) is None:
        raise invalid("iface", "link")


__all__ = ["STAMP", "Pair"]
