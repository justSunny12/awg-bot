"""_issue.py — команда подключения шлюза: номер следующего слота, устройство, линк на ключах токена, токен.

Слот — новый (номер, которого нет ни у строки, ни у другой живой заявки, ни у хвоста) или слот замены; устройство —
не занятое ни строкой слота, ни открытой заявкой другого номера (иначе второй верный код упёрся бы в строку первого).
Линк слота
сразу встаёт на ключи токена шагом службы хоста `link.slot_join(stage)` со штампом сопряжения (по нему файервол
держит карантин); при замене прежние конфиги откладываются рядом до `drop` / `revert`. Устройство слота и строка
слота — только после верного кода (`_accept`). Карантин в файерволе ставится строго (`Filter.refresh`): без него
команда не выдаётся. Новая команда того же слота закрывает прежнюю (`Issued.replaced`).

Токен собирается из шлюзовой стороны линка (`link.slot_side`): закрытый ключ шлюза, открытый ключ сервера,
обфускация; хост сервера — собственный адрес (`configs.own_host`), а если он не задан — адрес из `Endpoint`
шлюзовой стороны. Команда целиком — секрет: не в событиях, не в отказах, не в журнале.
"""
from __future__ import annotations

import base64
import logging
import secrets

from awgbot.agent.access.model import DeviceId
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots import _keylink, _numbers, _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.join import _rec
from awgbot.agent.slots.model import (CHANNEL_PORT, FLEET, INSTALLING, LIMIT, Candidate, DeviceBad, JoinPeek,
                                      SlotId)
from awgbot.agent.wire import token as tw
from awgbot.agent.wire.gwchan import jointoken
from awgbot.agent.wire.gwchan.link import link_hosts
from awgbot.core.link.model import Conf
from awgbot.proto.errors import ApiError, HostRefusal

log = logging.getLogger("awgbot.agent.slots")



def failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


def busy(why: str) -> ApiError:
    """Временное условие (`fleet`, `installing`): повтор через секунды имеет смысл — не `failed`, который диспетчер
    хранит под ключом вызова."""
    return ApiError("busy", {"why": why})


def not_built() -> HostRefused:
    """Токен из шлюзовой стороны не собрался (нет ключа, обфускации или адреса): шлюзовая сторона не прочитана
    как нужно — отказ чтения службы хоста, а не «команды нет»."""
    return HostRefused(HostRefusal(op="link.slot_side", code="failed", why="read"))


# ── кто и куда ───────────────────────────────────────────────────────────────
def check_fleet(ctx: Ctx) -> None:
    """Набор обновлений идёт (или откатывается): устройство слота в это время не меняется — иначе новое
    устройство унаследовало бы шаг хода прежнего, а откат ждал бы ответа, которого не будет."""
    if ctx.releases.get().running():
        raise busy(FLEET)


def check_installing(ctx: Ctx) -> None:
    """Идёт установка, фиксация, откат или восстановление — `busy{installing}`; не узнать — отказ службы хоста как
    есть."""
    if ctx.host.installing():
        raise busy(INSTALLING)


def pending_new(ctx: Ctx) -> list[_rec.Rec]:
    """Заявки новых слотов до строки (после кода строка есть, и запись номер второй раз не занимает)."""
    return [r for r in _rec.all_recs(ctx) if _rec.origin(r).get("kind") == "new" and r.get("state") in _rec.OPEN_OR_CLOSING
            and ctx.store.rows.get(_rec.num(r, "slot")) is None]


def next_spot(ctx: Ctx) -> _numbers.Spot:
    """Место следующего слота мимо строк, живых заявок и хвостов; нет — `failed{limit}`."""
    pending = pending_new(ctx)
    ceiling = _numbers.gateways_max(ctx)
    if _slot.base_link(ctx) is not None and len(ctx.store.rows.all()) + len(pending) >= ceiling:
        raise failed(LIMIT, limit="max", max=ceiling)
    taken = [(_rec.num(r, "slot"), str(r.get("link_if") or ""), _rec.num(r, "port"), str(r.get("cidr") or ""))
             for r in pending]
    got = _numbers.free(ctx, taken)
    if not isinstance(got, _numbers.Spot):
        why: _numbers.Why = got
        raise failed(LIMIT, limit=why, max=ceiling)
    return got


def peek(ctx: Ctx) -> JoinPeek:
    check_fleet(ctx)
    check_installing(ctx)
    slot = next_spot(ctx).slot
    return JoinPeek(slot=SlotId(slot), name=_rec.new_name(slot))


def joined_devices(ctx: Ctx, but: int | None = None) -> set[int]:
    """Устройства, названные открытыми заявками (до кода) — кроме заявки номера `but`: новая команда того же номера
    закрывает прежнюю, и её устройство освобождается."""
    out: set[int] = set()
    for r in _rec.all_recs(ctx):
        dev = r.get("device")
        if r.get("state") in _rec.OPEN and _rec.num(r, "slot") != but and isinstance(dev, int) \
                and not isinstance(dev, bool):
            out.add(dev)
    return out


def device_bad(ctx: Ctx, device: int, slot: int | None) -> DeviceBad | None:
    """Чем своё устройство не годится слоту `slot` (`None` — новому); годится — `None`."""
    admin = ctx.users.admin()
    if admin is None:
        return "foreign"
    try:
        dev = ctx.devices.get(DeviceId(int(device)))
    except ApiError:
        return "foreign"
    if int(dev.profile) != int(admin.id):
        return "foreign"                                  # шлюзом может быть только устройство администратора
    if not dev.keyed:
        return "no_key"                                   # устройство заводил не бот — конфига шлюзу не выдать
    if dev.twin_of is not None:
        return "twin"                                     # двойник окна переезда — не отдельное устройство
    if dev.holder is not None or dev.handover:
        return "busy"                                     # передано или передаётся другу: шлюз забрал бы его молча
    ids = [int(d.id) for d in ctx.devices.pair(dev.id)] or [int(dev.id)]
    other = ctx.store.rows.of_devices(ids)
    if other is not None and other.id != slot:
        return "busy"
    if joined_devices(ctx, slot).intersection(ids):
        return "busy"                                     # его уже назвала открытая заявка другого номера
    return None


def candidates(ctx: Ctx, slot: int | None = None) -> list[Candidate]:
    """Кандидаты в устройство слота `slot` (`None` — любого): устройство открытой заявки того же номера годится,
    как в `device_bad`, — новая команда номера закрывает прежнюю, и повторная выдача идёт выбором из того же списка."""
    admin = ctx.users.admin()
    if admin is None:
        return []
    joined = joined_devices(ctx, slot)
    return [Candidate(id=d.id, name=str(d.name)[:64], address=d.address) for d in ctx.devices.of_profile(admin.id)
            if d.keyed and not d.gateway and d.twin_of is None and d.holder is None and not d.handover
            and int(d.id) not in joined]


def name_of(ctx: Ctx, slot: int, row_device: int | None, device: int | None) -> str:
    if row_device is not None:
        got = _slot.device_name(ctx, row_device)
        if got:
            return got
    if device is not None:
        got = _slot.device_name(ctx, device)
        if got:
            return got
    return _rec.new_name(slot)


# ── токен и команда ──────────────────────────────────────────────────────────
def _obf(conf: Conf) -> tw.Obf:
    def n(key: str) -> int:
        return int(_keylink.value(conf, "Interface", key))

    def pair(key: str) -> tuple[int, int]:
        lo, _, hi = _keylink.value(conf, "Interface", key).partition("-")
        return int(lo), int(hi or lo)

    return tw.Obf(jc=n("Jc"), jmin=n("Jmin"), jmax=n("Jmax"), s=(n("S1"), n("S2"), n("S3"), n("S4")),
                  h=(pair("H1"), pair("H2"), pair("H3"), pair("H4")))


def token(ctx: Ctx, rec: _rec.Rec) -> str:
    """Токен заявки из шлюзовой стороны линка на ключах токена — тот же при каждой сборке. Не прочитана —
    `HostRefused` как есть; не собрался — отказ чтения (`not_built`)."""
    conf = _keylink.side(ctx, str(rec.get("link_if") or ""))
    host = str(ctx.configs.own_host() or "").strip()
    if not host:
        host = _keylink.value(conf, "Peer", "Endpoint").rpartition(":")[0].strip("[]")
    try:
        expires = int(ctx.clock.parse(str(rec.get("expires") or "")).timestamp())
        tok = jointoken.JoinToken(
            slot=_rec.num(rec, "slot"), version=str(rec.get("version") or ""), join_id=str(rec.get("id") or ""),
            expires=expires, host=host, link_port=_rec.num(rec, "port"), channel_port=int(ctx.conf.get(CHANNEL_PORT)),
            gw_addr=link_hosts(str(rec.get("cidr") or ""))[1],
            vps_pub=base64.b64decode(_keylink.value(conf, "Peer", "PublicKey"), validate=True),
            gw_priv=base64.b64decode(_keylink.value(conf, "Interface", "PrivateKey"), validate=True), obf=_obf(conf))
        return jointoken.encode(tok)
    except (ValueError, TypeError, IndexError, tw.TokenError):
        raise not_built() from None


def command(token_text: str, repo: str) -> str:
    """Команда подключения: установщик из репозитория выпусков (`JoinRelease.repo` — настройка модуля обновлений,
    как `updates.repo` в 4.2.0) с токеном заявки."""
    return (f"curl -fsSL https://raw.githubusercontent.com/{repo}/main/install/awg-bot-install.sh "
            f"| sudo bash -s -- --join {token_text}")


def new_id() -> str:
    """Номер заявки сопряжения: 8 случайных байт, hex."""
    return secrets.token_hex(8)


__all__ = ["busy", "candidates", "check_fleet", "check_installing", "command", "device_bad", "failed",
           "joined_devices", "name_of", "new_id", "next_spot", "not_built", "peek", "pending_new", "token"]
