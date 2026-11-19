"""claim.py — слова линка в обычной сессии слота: пометка устройства шлюзом (`claim`).

Шлюз присылает токен `GW1:`, подписанный ключом своего линка (`wire/gwchan/sign`): сервер сверяет подпись ключом
линка ЭТОГО слота (шлюзовая сторона, `link.slot_side`), нонс не повторяется (последние 50 — `gw_claim_nonces`),
ключ аплинка — устройство профиля администратора. Устройство уже стоит в слоте (сам слот или запись его пары) —
«уже отмечено»; слот на другом устройстве — так бывает, когда шлюз подключён заново другим устройством, а аплинк
ещё на прежнем: отметка придёт, когда шлюз примет аплинк из документа. Ответных слов нет; всё, что не сошлось, —
строка журнала (сбой части на слове закрыл бы сессию).
"""
from __future__ import annotations

import logging
from typing import Final, Sequence

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._ports import Out
from awgbot.agent.slots.model import SlotId
from awgbot.agent.wire.gwchan import sign
from awgbot.agent.wire.gwchan.kinds import Message
from awgbot.proto.errors import ApiError
from awgbot.proto.types import WgKey

log = logging.getLogger("awgbot.agent.slots")

NONCES_KEEP: Final = 50
KINDS: Final = frozenset({"claim"})


def _seen(ctx: Ctx, nonce: str) -> bool:
    """Нонс уже принимали; нет — запомнить (последние `NONCES_KEEP`)."""
    st = ctx.store.state
    with ctx.store.tx(immediate=True):
        seen = (st.text("gw_claim_nonces") or "").split()
        if nonce in seen:
            return True
        st.put("gw_claim_nonces", " ".join((seen + [nonce])[-NONCES_KEEP:]))
    return False


def _link_priv(ctx: Ctx, link_if: str) -> str | None:
    conf = ctx.host.slot_side(link_if, "live")
    return next((ln.value for ln in conf.lines if ln.section == "Interface" and ln.key == "PrivateKey"), None)


def claim(ctx: Ctx, slot: SlotId, token: str) -> None:
    row = ctx.store.rows.get(int(slot))
    if row is None:
        return
    try:
        priv = _link_priv(ctx, row.link_if)
    except (HostRefused, ApiError) as e:
        log.info("slots: claim слота %s не принят — ключ линка не прочитан: %s", row.id, e)
        return
    if not priv:
        log.info("slots: claim слота %s не принят — ключа линка нет", row.id)
        return
    try:
        got = sign.verify(priv, token, ctx.clock.now().timestamp())
    except sign.SignError as e:
        log.info("slots: claim слота %s не принят: %s", row.id, e.why)
        return
    if _seen(ctx, got.nonce):
        log.info("slots: claim слота %s не принят — повтор нонса", row.id)
        return
    dev = ctx.devices.by_pubkey(WgKey(got.pub))
    if dev is None:
        log.info("slots: claim слота %s не принят — устройства с ключом аплинка нет", row.id)
        return
    admin = ctx.users.admin()
    if admin is None or dev.profile != admin.id:
        log.info("slots: claim слота %s не принят — устройство не администратора", row.id)
        return
    pair = [int(d.id) for d in ctx.devices.pair(dev.id)] or [int(dev.id)]
    if row.device in pair:
        return                                           # уже отмечено
    mine = ctx.store.rows.of_devices(pair)
    if mine is not None:
        if mine.id != row.id:
            log.warning("slots: claim из сессии слота %s назвал устройство слота %s", row.id, mine.id)
        return
    log.info("slots: слот %s не отмечен — аплинк шлюза на устройстве, которое слоту не назначено; отметка придёт, "
             "когда шлюз примет аплинк из документа", row.id)


class Words:
    """`_ports.Words` линка."""

    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    def kinds(self) -> frozenset[str]:
        return KINDS

    def opened(self, slot: SlotId, hello: Message) -> Sequence[Out]:
        return ()

    def word(self, slot: SlotId, msg: Message) -> Sequence[Out]:
        if msg.kind == "claim":
            token = msg.body.get("token")
            if isinstance(token, str):
                try:
                    claim(self._ctx, slot, token)
                except (ApiError, HostRefused) as e:
                    log.info("slots: claim слота %s не разобран: %s", slot, e)
        return ()

    def closed(self, slot: SlotId) -> None:
        return None


__all__ = ["KINDS", "Words", "claim"]
