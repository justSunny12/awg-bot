"""keys.py — ключ пакета процессом открытия: конвертом от основы к разовому ключу, данным `K`, из точек кворума или из
аварийного кода (`M` → `K` под ним и конверт DNS-записи).

`M` живёт только в этой функции: им снимается `K` и конверт настройки записи, дальше он не нужен. Отказы — `Fail`
кодом; что ключ основы уже стал известен (`m_known`), отмечает вызывающему объект хода. Точки, собранные с лишними,
но не сошедшиеся с найденным многочленом, — строкой stderr с номерами (ключ собран без них): у администратора
шлюза с битой точкой иначе не было бы следа.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Literal, Protocol

from nacl.public import PrivateKey

from awgbot.agent.reserve.acts.model import OpenStep
from awgbot.agent.reserve.package.api import Seal
from awgbot.agent.reserve.package.model import PkgFailed
from awgbot.agent.reserve.pair.keys.api import Boxes
from awgbot.agent.reserve.pair.keys.model import GATEWAY_X0, K_LEN, RESERVE_X, KeysError
from awgbot.agent.reserve.record.model import DnsConf
from awgbot.agent.reserve.take.model import CodeSecret, SharesSecret
from awgbot.agent.reserve.take.proc.api import Intake, Steps
from awgbot.agent.reserve.take.proc.fail import Fail
from awgbot.agent.reserve.take.proc.model import K_WAIT_S, OpenData

Path = Literal["shares", "code", "await_k", "k", "none", "many"]
By = Literal["m", "k_sealed", "k_given"]


class Mark(Protocol):
    """Отметка хода: ключ основы `M` собран (дальше отказ — не «до ключа основы»)."""

    def m_known(self) -> None: ...


@dataclass(frozen=True)
class Got:
    k: bytes
    by: By
    dns: DnsConf | None                    # настройка записи: из входа, на аварийном пути без неё — конверт под `M`


def path_of(data: OpenData) -> Path:
    """Чем открывать: ровно одно из точек, кода, ожидания конверта, данного `K`."""
    flags: tuple[tuple[Path, bool], ...] = (("shares", data.shares is not None), ("code", data.code is not None),
                                            ("await_k", data.await_k), ("k", bool(data.k)))
    have = [p for p, on in flags if on]
    if not have:
        return "none"
    return have[0] if len(have) == 1 else "many"


def take(data: OpenData, blob: bytes, gen: int, mark: Mark, *, intake: Intake, steps: Steps, boxes: Boxes,
         seal: Seal) -> Got:
    path = path_of(data)
    if path == "await_k":
        return Got(k=_sealed(data, gen, intake=intake, steps=steps, seal=seal), by="k_sealed", dns=data.dns)
    if path == "k":
        try:
            k = bytes.fromhex(data.k)
        except ValueError:
            raise Fail("key_form") from None
        if len(k) != K_LEN:
            raise Fail("key_form")
        return Got(k=k, by="k_given", dns=data.dns)
    if path == "shares" and data.shares is not None:
        m = _by_shares(data.shares, boxes)
    elif path == "code" and data.code is not None:
        m = _by_code(data.code, boxes)
    elif path == "none":
        raise Fail("no_secret")
    else:
        raise Fail("input")
    mark.m_known()
    try:
        k = seal.open_k(blob, m)
    except PkgFailed:
        raise Fail("wrong_key") from None
    dns = data.dns
    if dns is None:
        try:
            dns = seal.open_dns(blob, m)
        except PkgFailed as e:
            raise Fail("pkg_form", e.fault) from None
    del m
    return Got(k=k, by="m", dns=dns)


def _sealed(data: OpenData, gen: int, *, intake: Intake, steps: Steps, seal: Seal) -> bytes:
    """Переезд кнопкой: разовая пара X25519 в памяти, открытая часть — агенту шагом `eph`, конверт `K` — второй
    строкой не дольше `K_WAIT_S`, привязанный к поколению пакета и номеру открытия."""
    eph = PrivateKey.generate()
    try:
        steps.step(OpenStep(kind="eph", pkg_gen=gen, eph=bytes(eph.public_key).hex()))
        line = intake.line(K_WAIT_S)
        if not line or not line.strip():
            raise Fail("key_timeout")
        try:
            sealed = bytes.fromhex(line.strip())
        except ValueError:
            raise Fail("key_form") from None
        if not sealed:
            raise Fail("key_form")
        try:
            return seal.open_sealed_k(bytes(eph), sealed, gen, data.oid)
        except PkgFailed:
            raise Fail("wrong_key") from None
    finally:
        del eph


def _by_shares(secret: SharesSecret, boxes: Boxes) -> bytes:
    points: list[tuple[int, bytes]] = []
    for x, y in secret.points:
        if not isinstance(x, int) or isinstance(x, bool) or not 1 <= x <= 255:
            raise Fail("share_form")
        try:
            points.append((x, bytes.fromhex(y)))
        except ValueError:
            raise Fail("share_form") from None
    if len(points) < 2 or len({x for x, _ in points}) != len(points):
        raise Fail("shares_few")
    try:
        box = bytes.fromhex(secret.box)
    except ValueError:
        raise Fail("shares_mismatch") from None
    try:
        m = boxes.by_shares(tuple(points), box, secret.t)
    except KeysError as e:
        raise Fail("shares_few" if e.fault == "form" else "shares_mismatch") from None
    try:
        odd = boxes.odd_shares(tuple(points), box, secret.t)
    except KeysError:
        odd = ()                                          # ключ собран — сверка лишних точек ему не помеха
    for x in odd:
        who = "второго сервера" if x == RESERVE_X else f"шлюза {x - GATEWAY_X0}"
        print(f"точка {who} не сходится с многочленом ключа кворума — ключ собран без неё", file=sys.stderr,
              flush=True)
    return m


def _by_code(secret: CodeSecret, boxes: Boxes) -> bytes:
    try:
        point = bytes.fromhex(secret.point)
    except ValueError:
        raise Fail("share_form") from None
    try:
        box = bytes.fromhex(secret.box)
    except ValueError:
        raise Fail("code_wrong") from None
    try:
        return boxes.by_code(secret.code, point, box)
    except KeysError:
        raise Fail("code_wrong") from None


__all__ = ["By", "Got", "Mark", "Path", "path_of", "take"]
