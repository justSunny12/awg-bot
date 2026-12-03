"""_tails.py — хвосты слотов: линк и токен бота, оставшиеся на хосте после ухода строки слота.

Уход записи устройства слота (`serves.Lifecycle.device_leaving`) снимает строку и ключи слота в транзакции
устройства, без шагов службы хоста; линк и токен бота ждут такта `slots.links` после коммита. Хвост номера `N` —
номер без строки и без заявки, у которого есть:
- запись журнала снятых с пометкой `tail` (её кладёт уход записи; в ней линк: имя, порт, /30) — линк ещё не
  тронут, у линка обвязки тоже (ключи прежнего устройства);
- конфиг линка `awglink<N>` в каталоге AWG (`peers.heads()`), если это не линк обвязки: линк обвязки после снятия
  слота остаётся на хосте по своей природе (на новых ключах), он хвостом не бывает. Хвост узнаётся по имени
  конфига: строка `Address` или порт не по форме (или их нет) хвоста не отменяют — снятие идёт по имени линка, а
  /30 и порт берутся согласованные для номера (`app.routing.link_cidrs`, `link_ports`), только чтобы шаг прошёл
  проверку формы.
- секрет токена бота слота `GW_BOT_TOKEN_<N>` без строки слота — всегда: токен к заявке лежит вторым именем;
- секрет токена заявки `GW_JOIN_BOT_TOKEN_<N>`, который не держит часть сопряжения (`JoinPart.bot_held`: заявка
  до кода либо отметка ввода не старше срока заявки) и который не ждёт переноса в секрет слота
  (`BotPart.carry_due`: код по нему принят, перенос не удался).
Пока хвост не убран, номер новому слоту не выдаётся (`can_add`, `join_peek`).

Уборка (`sweep`): сначала перенос токенов заявок, чей код принят (`BotPart.carry`; перенесённый — документ слота
сейчас); затем линк — как в `remove` (линк обвязки — на новые ключи, прочие — прочь), пометка снимается после
удачного шага; секреты-хвосты номера — прочь (хвост из одного токена — только он). Отказ службы хоста — строка
журнала, следующий такт повторит. Каталог AWG не прочитан (`peers.heads` отказал) — «не узнать», а не «конфигов
нет»: хвосты по конфигам не считаются и не убираются, по пометкам журнала — как обычно.
"""
from __future__ import annotations

import ipaddress
import logging
from dataclasses import dataclass
from functools import partial

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots import _slot
from awgbot.agent.slots._slot import base_link, link_name
from awgbot.agent.slots.model import BOT_TOKENS, JOIN_BOT_TOKENS, LINK_CIDRS, LINK_PORTS, SLOTS_MAX, SlotId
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


def join_token_name(slot: int) -> str:
    return JOIN_BOT_TOKENS[int(slot) - 1].key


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


def _agreed(ctx: Ctx, n: int) -> tuple[int, str]:
    """Согласованные порт и /30 номера `n` по настройкам; номера в перечне нет — первые из перечня (снятие идёт по
    имени линка, значения нужны только для формы шага)."""
    ports = [int(p) for p in ctx.conf.get(LINK_PORTS)] or [int(p) for p in LINK_PORTS.default]
    cidrs = [str(c) for c in ctx.conf.get(LINK_CIDRS)] or [str(c) for c in LINK_CIDRS.default]
    return ports[n - 1] if n <= len(ports) else ports[0], cidrs[n - 1] if n <= len(cidrs) else cidrs[0]


def configured(ctx: Ctx) -> dict[int, Tail]:
    """Хвосты по конфигам линков без строки и заявки (не линк обвязки). Каталог не прочитан — отказ чтения
    (`ApiError` либо `HostRefused`) как есть."""
    base = base_link(ctx)
    if base is None:
        return {}
    heads = {str(h.name): h for h in ctx.peers.heads()}
    out: dict[int, Tail] = {}
    for n in range(2, SLOTS_MAX + 1):
        head = heads.get(link_name(base, n))
        if head is None or head.name == base or not _free(ctx, n):
            continue
        port, cidr = _agreed(ctx, n)
        if head.addrs:
            try:
                cidr = str(ipaddress.ip_interface(str(head.addrs[0])).network.supernet(new_prefix=30))
            except ValueError:
                pass
        if head.port is not None and 1 <= int(head.port) <= 65535:
            port = int(head.port)
        out[n] = Tail(slot=n, link_if=str(head.name), port=port, cidr=cidr)
    return out


def _token_tails(ctx: Ctx) -> dict[int, list[str]]:
    """Секреты-хвосты по номерам. Файл секретов не прочитан — пусто (строка журнала): «не узнать» — не «хвост»."""
    out: dict[int, list[str]] = {}
    for n in range(1, SLOTS_MAX + 1):
        try:
            own = ctx.store.rows.get(n) is None and ctx.secrets.get(token_name(n))
            join = ctx.secrets.get(join_token_name(n))
        except (OSError, ValueError) as e:
            log.warning("slots: хвосты токенов ботов без файла секретов: %s", e)
            return {}
        names = [token_name(n)] if own else []
        if join and not ctx.parts.join.bot_held(SlotId(n)) and not ctx.parts.bot.carry_due(SlotId(n)):
            names.append(join_token_name(n))
        if names:
            out[n] = names
    return out


def tokened(ctx: Ctx) -> set[int]:
    """Номера с хвостом по секрету токена бота (слота или заявки)."""
    return set(_token_tails(ctx))


def numbers(ctx: Ctx) -> set[int]:
    """Номера с хвостом. Каталог AWG не прочитан — только по пометкам журнала и токенам (строка журнала)."""
    out = set(marked(ctx)) | tokened(ctx)
    try:
        out |= set(configured(ctx))
    except (ApiError, HostRefused) as e:
        log.warning("slots: хвосты линков без каталога AWG: %s", e)
    return out


def sweep(ctx: Ctx) -> None:
    """Ход такта `slots.links` (и шага старта) по хвостам."""
    for n in range(1, SLOTS_MAX + 1):
        if ctx.parts.bot.carry(SlotId(n)):
            # шлюз с принятым кодом ждёт токен: раздел `bot` теперь сверится с отметкой — документ сейчас
            _slot.later("документ после переноса токена", partial(_document, ctx, SlotId(n)))
    base = base_link(ctx)
    tails = marked(ctx)
    try:
        tails = {**configured(ctx), **tails}
    except (ApiError, HostRefused) as e:
        log.warning("slots: хвосты линков без каталога AWG: %s", e)
    for n, tail in sorted(tails.items()):
        try:
            ctx.parts.link.drop(SlotId(n), tail.link_if, tail.port, tail.cidr, base is not None and tail.link_if == base)
        except (HostRefused, ApiError) as e:
            log.warning("slots: линк хвоста слота %s не убран: %s", n, e)
            continue
        _unmark(ctx, n)
        _drop_token(ctx, n, token_name(n))
    for n, names in sorted(_token_tails(ctx).items()):
        for name in names:
            _drop_token(ctx, n, name)                     # хвост из одного токена: линка нет


def _document(ctx: Ctx, slot: SlotId) -> None:
    ctx.parts.cfg.settle(slot)
    ctx.parts.cfg.deliver(slot)


def _drop_token(ctx: Ctx, n: int, name: str) -> None:
    try:
        ctx.secrets.drop(name)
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


__all__ = ["Tail", "configured", "join_token_name", "marked", "numbers", "sweep", "token_name", "tokened"]
