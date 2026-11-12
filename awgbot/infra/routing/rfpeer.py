"""rfpeer.py — РФ-доступ через второй сервер (резерв) на хосте: файл согласия для
обвязки файервола, правило маршрутизации транзитного, `AllowedIPs` линка пары у
просящего, рукопожатие линка пары, штамп линка (индекс устройства и время правки
конфига: его смена — линк пересоздан или переподнят, рантайм утверждается заново).

Файл `reserve/rfpeer.json` в каталоге данных читает обвязка файервола без БД
(`nftguard/collect.py`): иначе `awg-bot firewall apply` из CLI рисовал бы
таблицу без правил транзита. Адреса линка пары — из `awgpair.conf` у службы хоста.
"""
from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path

from awgbot.common import config
from awgbot.core.route import policy as policy_core
from awgbot.util import jsonfile

from . import backend, base, marking

PAIR_IF = policy_core.PAIR_LINK
RULE_PREF = policy_core.RFPEER_PREF  # 150 — awggr-h зоны
HANDSHAKE_MAX_S = 180
log = logging.getLogger("awgbot.routing")


def rfpeer_path() -> Path:
    return Path(config.DATA_DIR) / "reserve" / "rfpeer.json"


def read() -> dict:
    """{"offer": bool, "slot": bool, "at": iso}; нет файла — всё ложь."""
    return jsonfile.read_dict(rfpeer_path())


def write(offer: bool, slot: bool, at: str = "") -> None:
    p = rfpeer_path()
    os.makedirs(str(p.parent), mode=0o700, exist_ok=True)
    jsonfile.write(p, {"offer": bool(offer), "slot": bool(slot), "at": at})


def remove() -> None:
    try:
        os.unlink(str(rfpeer_path()))
    except OSError:
        pass


def pair_conf(strict: bool = False) -> dict:
    """Адреса и ключ линка пары из его конфига (у службы хоста, без ключей связи):
    {"self4", "peer4", "pub"}; нет конфига — пусто. Конфиг не прочитан или служба
    хоста не ответила: `strict` — исключение (`OSError`, `HostFilesRefused`): на
    ответе стоят таблица файервола и `AllowedIPs` пира; иначе — пусто и строка
    журнала: такой вызывающий берёт прежний адрес из состояния пары или
    пропускает ход."""
    from awgbot.infra import hostfiles
    try:
        text = hostfiles.open_text(PAIR_IF)
    except FileNotFoundError:
        return {}
    except (OSError, hostfiles.HostFilesRefused) as e:
        if strict:
            raise
        log.info("линк пары: конфиг не прочитан (%s) — адреса из состояния пары", e)
        return {}
    out: dict = {}
    m = re.search(r"(?m)^\s*Address\s*=\s*([0-9.]+)", text)
    if m:
        out["self4"] = m.group(1)
    m = re.search(r"(?m)^\s*AllowedIPs\s*=\s*([0-9.]+)", text)
    if m:
        out["peer4"] = m.group(1)
    m = re.search(r"(?m)^\s*PublicKey\s*=\s*(\S+)", text)
    if m:
        out["pub"] = m.group(1)
    return out


# ── транзитный: правило маршрутизации с линка пары в таблицу РФ-доступа ─────

def rule_present(peer4: str) -> bool:
    """Стоит ли правило линка пары для этого адреса — со слов ядра (через
    исполнителя: core на хосте). Правило другого адреса — не это правило."""
    return backend.get().policy_seen().rfpeer == str(peer4)


def ensure_rule(peer4: str) -> None:
    """Правило 151: трафик с адреса второй стороны из линка пары — в таблицу РФ-доступа. Идемпотентно."""
    marking._settled("правило линка пары", backend.get().rfpeer_put(config.ROUTING_TABLE, peer4))


def drop_rule(peer4: str) -> None:
    marking._settled("снятие правила линка пары", backend.get().rfpeer_put(config.ROUTING_TABLE, None))


# ── просящий: AllowedIPs линка пары ──────────────────────────────────────────

def allowed_ips(pub: str) -> list[str]:
    """`AllowedIPs` пира линка пары со слов ядра; пира или линка нет — пусто."""
    try:
        peers = backend.get().peers(PAIR_IF)
    except base.RoutingError:
        return []
    for p in peers:
        if p.get("public_key") == pub:
            return [a for a in str(p.get("allowed_ips") or "").split(",") if a and a != "(none)"]
    return []


def allowed_ips_wide(on: bool) -> bool:
    """Расширить (`0.0.0.0/0` сверх /32 второй стороны) или сузить `AllowedIPs` пира линка пары
    в ядре (`awg set` у исполнителя), не в конфиге: там без `Table = off` маршрут по умолчанию
    ушёл бы в линк. True — что-то менялось. Конфиг не прочитан — исключение, а не
    «менять нечего»."""
    conf = pair_conf(strict=True)
    pub, peer4 = conf.get("pub"), conf.get("peer4")
    if not pub or not peer4:
        return False
    want = [f"{peer4}/32", "0.0.0.0/0"] if on else [f"{peer4}/32"]
    have = allowed_ips(pub)
    if set(have) == set(want):
        return False
    backend.get().peer_allowed_live(PAIR_IF, pub, want)
    return True


def ifindex() -> int:
    """Индекс устройства линка пары; 0 — нет. Меняется при пересоздании интерфейса (--adopt,
    рестарт юнита пары): маршруты таблиц, висевшие на устройстве, пропали вместе с ним."""
    try:
        return int(Path(f"/sys/class/net/{PAIR_IF}/ifindex").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0


def link_stamp() -> tuple[int, int]:
    """(индекс устройства, mtime конфига линка): смена любого — линк пересоздан или переподнят
    из конфига, рантайм-состояние (широкие AllowedIPs, маршруты таблиц) надо утвердить заново."""
    try:
        mtime = int(Path(f"{config.AWG_DIR}/{PAIR_IF}.conf").stat().st_mtime_ns)
    except OSError:
        mtime = 0
    return ifindex(), mtime


def handshake_age() -> float | None:
    """Секунд с последнего рукопожатия линка пары; None — линка нет или рукопожатия
    не было. Нет инструмента или исполнителя (`RoutingUnavailable`) — не «молчит»,
    а отказ обвязки: решает вызывающий."""
    try:
        peers = backend.get().peers(PAIR_IF)
    except base.RoutingUnavailable:
        raise
    except base.RoutingError:
        return None
    for p in peers:
        ts = p.get("last_handshake")
        if ts:
            return time.time() - int(ts)
    return None


def pair_alive() -> bool:
    age = handshake_age()
    return age is not None and age <= HANDSHAKE_MAX_S
