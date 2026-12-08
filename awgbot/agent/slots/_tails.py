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

Штамп сопряжения на линке без заявки (`Head.joining`, заявки номера нет) — выдача команды прервана между шагом
службы хоста `stage` и записью заявки (агент упал или остановлен посреди скрипта; ответ на `stage` не пришёл, а
возврат на выдаче не прошёл): обычная сессия запрещена штампом, такт сроков записи не видит. Возврат: есть строка
слота — `slot_join(revert)` (прежние конфиги на место; отложенных нет — шаг ничего не делает, и штамп, оставшийся
в перечитанном каталоге, — строка-предупреждение, а не «возвращён»); строки нет, линк обвязки — `slot_reset`;
прочие линки без строки — уже хвост по конфигу.

Уборка (`sweep`): сначала токены — по номеру под замком переходов, с файлом секретов, перечитанным под ним:
перенос токена заявки, чей код принят (`BotPart.carry` ровно того значения, что сверено; перенесённый — документ
слота сейчас), затем секреты-хвосты номера прочь; затем линк — как в `remove` (линк обвязки — на новые ключи,
прочие — прочь), пометка снимается после удачного шага; хвост ухода записи — с ключом линка в записи журнала,
прочитанным до снятия, и памятью состояния шлюза прочь (`GwPart.removed`), как при `remove`. Секрет слота без строки снимается токенной частью
независимо от того, убран ли линк (он хвост всегда). Файл секретов читается один раз на проход (и ещё раз под
замком — только у номеров, где есть что решать); `numbers` — один раз; каталог AWG — один раз на кандидатов (и
ещё раз под замком — у номера, где есть что решать). Линк хвоста и штамп без заявки решаются и
снимаются по номеру тоже под замком переходов, с «номер свободен» и самим фактом (пометка, конфиг), перечитанными
под ним: выдача команды держит замок от шага `stage` до записи заявки, и её линк без замка выглядел бы хвостом.
Отказ службы хоста — строка
журнала, следующий такт повторит. Каталог AWG не прочитан (`peers.heads` отказал) — «не узнать», а не «конфигов
нет»: хвосты по конфигам не считаются и не убираются, по пометкам журнала — как обычно.
"""
from __future__ import annotations

import ipaddress
import logging
from dataclasses import dataclass
from functools import partial
from typing import Mapping

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.peers.model import Head
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots import _keylink, _slot
from awgbot.agent.slots._slot import base_link, link_name
from awgbot.agent.slots.model import BOT_TOKENS, JOIN_BOT_TOKENS, LINK_CIDRS, LINK_PORTS, SLOTS_MAX, SlotId
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName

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


def _heads(ctx: Ctx) -> dict[str, Head]:
    """Каталог AWG по именам конфигов. Не прочитан — отказ чтения (`ApiError` либо `HostRefused`) как есть."""
    return {str(h.name): h for h in ctx.peers.heads()}


def configured(ctx: Ctx, heads: Mapping[str, Head] | None = None) -> dict[int, Tail]:
    """Хвосты по конфигам линков без строки и заявки (не линк обвязки). `heads` — каталог, уже прочитанный в этом
    ходе; `None` — прочитать. Каталог не прочитан — отказ чтения (`ApiError` либо `HostRefused`) как есть."""
    base = base_link(ctx)
    if base is None:
        return {}
    if heads is None:
        heads = _heads(ctx)
    out: dict[int, Tail] = {}
    for n in range(2, SLOTS_MAX + 1):
        head = heads.get(link_name(base, n))
        if head is None or head.name == base or not _free(ctx, n):
            continue
        out[n] = _tail_of(ctx, n, head)
    return out


def _tail_of(ctx: Ctx, n: int, head: Head) -> Tail:
    """Линк по конфигу: порт и /30 — из конфига, не по форме — согласованные для номера."""
    port, cidr = _agreed(ctx, n)
    if head.addrs:
        try:
            cidr = str(ipaddress.ip_interface(str(head.addrs[0])).network.supernet(new_prefix=30))
        except ValueError:
            pass
    if head.port is not None and 1 <= int(head.port) <= 65535:
        port = int(head.port)
    return Tail(slot=n, link_if=str(head.name), port=port, cidr=cidr)


def _read(ctx: Ctx) -> dict[str, str] | None:
    """Токены одним чтением файла секретов. Не прочитан — `None` (строка журнала): «не узнать» — не «хвост»."""
    try:
        return dict(ctx.secrets.items())
    except (OSError, ValueError) as e:
        log.warning("slots: хвосты токенов ботов без файла секретов: %s", e)
        return None


def _tail_names(ctx: Ctx, n: int, tokens: Mapping[str, str]) -> list[str]:
    names = [token_name(n)] if tokens.get(token_name(n)) and ctx.store.rows.get(n) is None else []
    join = tokens.get(join_token_name(n)) or ""
    if join and not ctx.parts.join.bot_held(SlotId(n)) and not ctx.parts.bot.carry_due(SlotId(n), join):
        names.append(join_token_name(n))
    return names


def _token_tails(ctx: Ctx) -> dict[int, list[str]]:
    """Секреты-хвосты по номерам. Файл секретов не прочитан — пусто."""
    tokens = _read(ctx)
    if tokens is None:
        return {}
    out: dict[int, list[str]] = {}
    for n in range(1, SLOTS_MAX + 1):
        names = _tail_names(ctx, n, tokens)
        if names:
            out[n] = names
    return out


def _tokens(ctx: Ctx, n: int) -> None:
    """Токены номера `n`: перенос, затем хвосты. Под замком переходов и с файлом, перечитанным под ним: верный код,
    ввод токена и перенос пишут секреты и отметки под тем же замком — решение по прочитанному до него могло бы снять
    только что введённый токен или вернуть перенесённый."""
    with ctx.live.lock:
        tokens = _read(ctx)
        if tokens is None:
            return
        join = tokens.get(join_token_name(n)) or ""
        if join and ctx.parts.bot.carry_due(SlotId(n), join) and ctx.parts.bot.carry(SlotId(n), join):
            # шлюз с принятым кодом ждёт токен: раздел `bot` теперь сверится с отметкой — документ сейчас
            _slot.later("документ после переноса токена", partial(_document, ctx, SlotId(n)))
            tokens = {k: v for k, v in tokens.items() if k != join_token_name(n)}
            tokens[token_name(n)] = join
        for name in _tail_names(ctx, n, tokens):
            _drop_token(ctx, n, name)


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
    """Ход такта `slots.links` (и шага старта) по хвостам и штампам сопряжения без заявки."""
    first = _read(ctx)
    # кандидаты — по одному чтению без замка; решает только перечитанное под замком (`_tokens`)
    for n in sorted(n for n in range(1, SLOTS_MAX + 1) if first is not None and (
            first.get(join_token_name(n)) or (first.get(token_name(n)) and ctx.store.rows.get(n) is None))):
        _tokens(ctx, n)
    # кандидаты — по чтению без замка; решает только перечитанное под замком (`_link`, `_unstamp`)
    tails = set(marked(ctx))
    stamps: list[int] = []
    try:
        # каталог — одним чтением на ход: оба списка — лишь кандидаты, решение — по перечитанному под замком
        heads = _heads(ctx) if base_link(ctx) is not None else {}
        tails |= set(configured(ctx, heads))
        stamps = stamped(ctx, heads)
    except (ApiError, HostRefused) as e:
        log.warning("slots: хвосты линков без каталога AWG: %s", e)
    for n in sorted(tails):
        if _link(ctx, n):
            # уход записи устройства этого не делал (без шагов службы хоста в транзакции устройства): память
            # состояния шлюза и записи резолвера администратора — как при снятии
            last = not ctx.store.rows.all()
            _slot.later("записи резолвера администратора", partial(ctx.parts.gw.removed, SlotId(n), last))
    for n in stamps:
        _unstamp(ctx, n)


def link_gw_pub(ctx: Ctx, link_if: str) -> str:
    """Открытый ключ шлюзовой стороны линка со слов ядра (чтение службы хоста); не узнать — пусто."""
    try:
        peers = ctx.peers.show(IfName(link_if))
    except (HostRefused, ApiError):
        return ""
    return str(peers[0].pub) if peers else ""


def _link(ctx: Ctx, n: int) -> bool:
    """Линк хвоста номера `n` — прочь; пометка снимается после удачного шага. Под замком переходов: свободен ли номер
    и есть ли хвост — перечитано под ним. Ответ — снята ли пометка журнала (хвост ухода записи устройства убран).
    Ключ линка в запись журнала — здесь, до снятия линка: уход записи службу хоста не зовёт."""
    base = base_link(ctx)
    with ctx.live.lock:
        tail = marked(ctx).get(n)
        journal = tail is not None
        if tail is None:
            try:
                tail = configured(ctx).get(n)
            except (ApiError, HostRefused) as e:
                log.warning("slots: хвост линка слота %s без каталога AWG: %s", n, e)
                return False
        if tail is None:
            return False                                  # номер занят выдачей или хвоста уже нет
        pub = link_gw_pub(ctx, tail.link_if) if journal else ""
        try:
            ctx.parts.link.drop(SlotId(n), tail.link_if, tail.port, tail.cidr,
                                base is not None and tail.link_if == base)
        except (HostRefused, ApiError) as e:
            log.warning("slots: линк хвоста слота %s не убран: %s", n, e)
            return False
        _unmark(ctx, n, pub)
    return journal


def _stamp(ctx: Ctx, n: int, heads: Mapping[str, Head]) -> Tail | None:
    """Линк номера `n` со штампом сопряжения без заявки, который возвращает этот модуль: строки слота — её линк;
    без строки — только линк обвязки (прочие без строки — хвост по конфигу)."""
    if ctx.store.state.join_head(n) is not None:
        return None
    base = base_link(ctx)
    row = ctx.store.rows.get(n)
    if row is not None:
        head = heads.get(str(row.link_if))
        return Tail(slot=n, link_if=str(row.link_if), port=int(row.link_port), cidr=str(row.link_cidr)) \
            if head is not None and head.joining else None
    if base is None or link_name(base, n) != base:
        return None
    head = heads.get(base)
    return _tail_of(ctx, n, head) if head is not None and head.joining else None


def stamped(ctx: Ctx, heads: Mapping[str, Head] | None = None) -> list[int]:
    """Номера, чей линк несёт штамп сопряжения без заявки. `heads` — каталог, уже прочитанный в этом ходе; `None` —
    прочитать. Каталог не прочитан — отказ чтения как есть."""
    if base_link(ctx) is None:
        return []
    if heads is None:
        heads = _heads(ctx)
    return [n for n in range(1, SLOTS_MAX + 1) if _stamp(ctx, n, heads) is not None]


def _unstamp(ctx: Ctx, n: int) -> None:
    """Штамп без заявки — линк назад. Под замком переходов, с заявкой, строкой и каталогом, перечитанными под ним."""
    with ctx.live.lock:
        try:
            tail = _stamp(ctx, n, _heads(ctx))
            if tail is None:
                return
            link = _keylink.slot_link(ctx, n, tail.link_if, tail.port, tail.cidr)
            if ctx.store.rows.get(n) is not None:
                _keylink.ran_ok("link.slot_join", ctx.host.slot_join(link, "revert"))
                # без отложенных конфигов возврат отвечает «нечего» с удачей, а штамп остаётся: судит каталог
                if _stamp(ctx, n, _heads(ctx)) is not None:
                    log.warning("slots: штамп сопряжения без заявки на линке слота %s не снят: возвращать нечего", n)
                    return
            else:
                _keylink.ran_ok("link.slot_reset", ctx.host.slot_reset(link))
        except (HostRefused, ApiError) as e:
            log.warning("slots: штамп сопряжения без заявки на линке слота %s не снят: %s", n, e)
            return
    log.info("slots: линк слота %s со штампом сопряжения без заявки возвращён", n)


def _document(ctx: Ctx, slot: SlotId) -> None:
    ctx.parts.cfg.settle(slot)
    ctx.parts.cfg.deliver(slot)


def _drop_token(ctx: Ctx, n: int, name: str) -> None:
    try:
        ctx.secrets.drop(name)
    except OSError as e:
        log.warning("slots: токен бота хвоста слота %s не убран: %s", n, e)


def _unmark(ctx: Ctx, n: int, pub: str = "") -> None:
    """Пометка хвоста номера `n` снята; ключ линка, прочитанный до снятия, — в запись, где его нет."""
    with ctx.store.tx(immediate=True):
        items: list[dict[str, Json]] = []
        for rec in ctx.store.state.removed():
            if rec.get("slot") == n and "tail" in rec:
                rec = {k: v for k, v in rec.items() if k != "tail"}
                if pub and not rec.get("link_gw_pub"):
                    rec["link_gw_pub"] = pub
            items.append(rec)
        ctx.store.state.removed_put(items)


__all__ = ["Tail", "configured", "join_token_name", "link_gw_pub", "marked", "numbers", "stamped", "sweep", "token_name", "tokened"]
