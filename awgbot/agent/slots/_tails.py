"""_tails.py — хвосты слотов: линк и токен бота, оставшиеся на хосте после ухода строки слота.

Уход записи устройства слота (`serves.Lifecycle.device_leaving`) снимает строку и ключи слота в транзакции
устройства, без шагов службы хоста; линк и токен бота ждут такта `slots.links` после коммита. Хвост номера `N` —
номер без строки и без заявки, у которого есть:
- запись журнала снятых с пометкой `tail` (её кладёт уход записи; в ней линк: имя, порт, /30) — линк ещё не
  тронут, у линка обвязки тоже (ключи прежнего устройства);
- конфиг линка `awglink<N>` в каталоге AWG (`peers.heads()`), если это не линк обвязки: линк обвязки после снятия
  слота остаётся на хосте по своей природе (на новых ключах), он хвостом не бывает.
- секрет токена бота `GW_BOT_TOKEN_<N>` — кроме токена, который `join_bot_put` записал под ещё не выданную
  команду: его держит отметка части сопряжения (`JoinPart.bot_held`: номер и момент, не старше срока заявки);
  отметка старше — токен снова хвост.
Пока хвост не убран, номер новому слоту не выдаётся (`can_add`, `join_peek`).

Уборка (`sweep`): линк — как в `remove` (линк обвязки — на новые ключи, прочие — прочь), пометка снимается после
удачного шага; секрет `GW_BOT_TOKEN_<N>` — прочь (хвост из одного токена — только он). Отказ службы хоста — строка
журнала, следующий такт повторит.
"""
from __future__ import annotations

import ipaddress
import logging
from dataclasses import dataclass

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._slot import base_link, link_name
from awgbot.agent.slots.model import BOT_TOKENS, SLOTS_MAX, SlotId
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.slots")


@dataclass(frozen=True)
class Tail:
    slot: int
    link_if: str
    port: int
    cidr: str


def token_name(slot: int) -> str:
    return BOT_TOKENS[int(slot) - 1].key


def _free(ctx: Ctx, n: int) -> bool:
    return ctx.store.rows.get(n) is None and ctx.store.state.join_head(n) is None


def marked(ctx: Ctx) -> dict[int, Tail]:
    """Хвосты по пометкам журнала снятых (у номера — последняя)."""
    out: dict[int, Tail] = {}
    for rec in ctx.store.state.removed():
        tail = rec.get("tail")
        n = rec.get("slot")
        if not isinstance(tail, dict) or not isinstance(n, int) or isinstance(n, bool):
            continue
        port = tail.get("port")
        out[n] = Tail(slot=n, link_if=str(tail.get("link_if") or ""), cidr=str(tail.get("cidr") or ""),
                      port=port if isinstance(port, int) and not isinstance(port, bool) else 0)
    return {n: t for n, t in out.items() if _free(ctx, n)}


def configured(ctx: Ctx) -> dict[int, Tail]:
    """Хвосты по конфигам линков без строки и заявки (не линк обвязки). Каталог не прочитан — `HostRefused`."""
    base = base_link(ctx)
    if base is None:
        return {}
    heads = {str(h.name): h for h in ctx.peers.heads()}
    out: dict[int, Tail] = {}
    for n in range(2, SLOTS_MAX + 1):
        head = heads.get(link_name(base, n))
        if head is None or head.name == base or not _free(ctx, n):
            continue
        cidr = ""
        if head.addrs:
            try:
                cidr = str(ipaddress.ip_interface(str(head.addrs[0])).network.supernet(new_prefix=30))
            except ValueError:
                cidr = ""
        out[n] = Tail(slot=n, link_if=str(head.name), port=int(head.port or 0), cidr=cidr)
    return out


def tokened(ctx: Ctx) -> set[int]:
    """Хвосты по секрету токена бота: номер без строки и заявки, токен не держит отметка сопряжения. Файл секретов
    не прочитан — пусто (строка журнала): «не узнать» — не «хвост»."""
    out: set[int] = set()
    for n in range(1, SLOTS_MAX + 1):
        if not _free(ctx, n):
            continue
        try:
            token = ctx.secrets.get(token_name(n))
        except OSError as e:
            log.warning("slots: хвосты токенов ботов без файла секретов: %s", e)
            return set()
        if token and not ctx.parts.join.bot_held(SlotId(n)):
            out.add(n)
    return out


def numbers(ctx: Ctx) -> set[int]:
    """Номера с хвостом. Каталог AWG не прочитан — только по пометкам журнала и токенам (строка журнала)."""
    out = set(marked(ctx)) | tokened(ctx)
    try:
        out |= set(configured(ctx))
    except HostRefused as e:
        log.warning("slots: хвосты линков без каталога AWG: %s", e)
    return out


def sweep(ctx: Ctx) -> None:
    """Ход такта `slots.links` по хвостам."""
    base = base_link(ctx)
    tails = marked(ctx)
    try:
        tails = {**configured(ctx), **tails}
    except HostRefused as e:
        log.warning("slots: хвосты линков без каталога AWG: %s", e)
    for n, tail in sorted(tails.items()):
        try:
            ctx.parts.link.drop(SlotId(n), tail.link_if, tail.port, tail.cidr, base is not None and tail.link_if == base)
        except (HostRefused, ApiError) as e:
            log.warning("slots: линк хвоста слота %s не убран: %s", n, e)
            continue
        _unmark(ctx, n)
        _drop_token(ctx, n)
    for n in sorted(tokened(ctx) - set(tails)):
        _drop_token(ctx, n)                               # хвост из одного токена: линка нет


def _drop_token(ctx: Ctx, n: int) -> None:
    try:
        ctx.secrets.drop(token_name(n))
    except OSError as e:
        log.warning("slots: токен бота хвоста слота %s не убран: %s", n, e)


def _unmark(ctx: Ctx, n: int) -> None:
    with ctx.store.tx(immediate=True):
        items: list[dict[str, Json]] = []
        for rec in ctx.store.state.removed():
            if rec.get("slot") == n and "tail" in rec:
                rec = {k: v for k, v in rec.items() if k != "tail"}
            items.append(rec)
        ctx.store.state.removed_put(items)


__all__ = ["Tail", "configured", "marked", "numbers", "sweep", "token_name", "tokened"]
