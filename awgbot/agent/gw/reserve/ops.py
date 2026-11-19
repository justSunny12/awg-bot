"""ops.py — исполнитель договора gw.reserve: один объект из закрытых частей с общей записью состояния.

Части (`_ctx.Parts`) создаются здесь по одной строке: раздел `reserve` и подъём линка (`link.section`), пересылка и
слово резерва (`link.forward`), наблюдатель резерва (`watch`), клиент гостевого канала (`guest.client`), голосующий и
раздел `quorum` (`voter.part`, `voter.doc`), сокеты зондов (`voter.socks`), обход Telegram (`tgvia`), подсказка адреса
(`srvaddr`), факт записи DNS (`record`). Методов вне `Api` у исполнителя нет; закрытые `_…` — для `serves.py` и тактов.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.gw.mon.model import Check
from awgbot.agent.gw.reserve._ctx import Ctx, Parts, log
from awgbot.agent.gw.reserve.guest.client import Guest
from awgbot.agent.gw.reserve.link.forward import Forward
from awgbot.agent.gw.reserve.link.section import SectionPart
from awgbot.agent.gw.reserve.model import Put, RsvLink, TgVia, Vote
from awgbot.agent.gw.reserve.record import Authority, Record
from awgbot.agent.gw.reserve.srvaddr import SrvAddr
from awgbot.agent.gw.reserve.tgvia import TgVia as TgViaPart
from awgbot.agent.gw.reserve.voter import view
from awgbot.agent.gw.reserve.voter.doc import Doc, Target
from awgbot.agent.gw.reserve.voter.part import Voters
from awgbot.agent.gw.reserve.voter.socks import Socks
from awgbot.agent.gw.reserve.watch import Watch
from awgbot.agent.wire.gwchan.doc import Print, QuorumSection, ReserveSection
from awgbot.agent.wire.gwchan.kinds import Body
from awgbot.agent.wire.gwchan.prints import quorum_print
from awgbot.agent.wire.gwchan.snapshot import QuoSnap, RsvSnap
from awgbot.agent.wire.quorum import words


def assemble(ctx: Ctx, dns: Authority) -> Parts:
    parts = Parts()
    parts.record = Record(dns, monotonic=ctx.mono, jitter=ctx.jitter)
    parts.watch = Watch(ctx, parts)
    parts.section = SectionPart(ctx, parts)
    parts.forward = Forward(ctx, parts)
    parts.guest = Guest(ctx, parts)
    parts.voters = Voters(ctx, parts)
    parts.doc = Doc(ctx, parts)
    parts.socks = Socks(ctx, parts.voters.reply_in)
    parts.tgvia = TgViaPart(ctx, parts)
    parts.srvaddr = SrvAddr(ctx, parts)
    return parts


class Reserve:
    def __init__(self, ctx: Ctx, parts: Parts) -> None:
        self._c: Final = ctx
        self._p: Final = parts

    # ── чтения ───────────────────────────────────────────────────────────────
    def link(self) -> RsvLink | None:
        return self._p.watch.link()

    def vote(self) -> Vote | None:
        return view.vote(self._c, self._p)

    def tgvia(self) -> TgVia | None:
        return self._p.tgvia.view()

    def prints(self) -> tuple[Print, Print]:
        q = self._c.store.quorum()
        return self._p.section.print(), quorum_print(q.doc() if q is not None else None)

    def snapshot(self) -> tuple[RsvSnap | None, QuoSnap | None]:
        return self._p.watch.snapshot(), view.snapshot(self._c, self._p)

    # ── действия ─────────────────────────────────────────────────────────────
    def section_put(self, section: ReserveSection | None) -> Put:
        return self._p.section.put(section)

    def quorum_put(self, section: QuorumSection | None) -> Put:
        return self._p.doc.put(section)

    def observe(self) -> tuple[Check, ...]:
        return self._p.watch.check()

    # ── для части канала и тактов ────────────────────────────────────────────
    def _word(self, kind: str, body: Body, target: Target) -> None:
        """Слово кандидата от своего сервера (канал конфигурации): читается терпимо — сторона более нового выпуска
        той же линии не должна терять голос."""
        try:
            word = words.decode(kind, body, lax=True)
        except (KeyError, words.QuorumWireError) as e:
            log.info("quorum: слово своего сервера «%s» не разобрано: %s", kind, e)
            return
        self._p.voters.word_in(word, target)


__all__ = ["Reserve", "assemble"]
