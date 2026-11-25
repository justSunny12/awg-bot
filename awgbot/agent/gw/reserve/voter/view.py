"""view.py — голос шлюза наружу: строка панели (`vote`) и поле `quo` снимка серверу — только из локального.

Раздел без цифр лидера — шлюз не голосует: `voting` нет, взгляд `new` без момента, в снимке взгляд пуст (записанный
прежде взгляд — не голос). Иначе взгляд — голосующего зонда к своему серверу, а пока голосующего нет (первый такт
после перезапуска) — записанный; эпоха — голосующего либо из раздела. `qf` — отпечаток многочлена своей точки (номер
после копии основы не уникален), `pg` — отпечаток многочлена отданной кандидату точки: основа по нему узнаёт о
возможно известном ключе, даже если резерв промолчал.
"""
from __future__ import annotations

from awgbot.agent.gw.reserve._ctx import Ctx, Parts
from awgbot.agent.gw.reserve.model import Vote
from awgbot.agent.gw.reserve.voter.point import print_of
from awgbot.agent.wire.gwchan.snapshot import QuoSnap
from awgbot.agent.wire.quorum.probe import View
from awgbot.agent.wire.quorum.words import VIEWS
from awgbot.proto.types import Moment


def vote(ctx: Ctx, parts: Parts) -> Vote | None:
    q = ctx.store.quorum()
    me = parts.doc.my_node()
    if q is None or not me or (q.members and me not in q.members):
        return None
    sec = ctx.store.section()
    name = f"awgq{q.l}h"
    w, e = parts.voters.view_of(name)
    voting = parts.doc.timing() is not None
    mark = ctx.store.votes().views.get(name) if voting else None
    view: View = w if w is not None else (mark.w if mark is not None and mark.w in VIEWS else "new")
    since = Moment(mark.since) if mark is not None and mark.since else None
    return Vote(name=(sec.name if sec is not None else "")[:64], voting=voting, view=view if voting else "new",
                since=since, reserve_online=parts.guest.online(), epoch=max(0, e if e is not None else q.e),
                share=bool(q.point.y))


def snapshot(ctx: Ctx, parts: Parts) -> QuoSnap | None:
    q = ctx.store.quorum()
    if q is None:
        return None
    name = f"awgq{q.l}h"
    w, e = parts.voters.view_of(name)
    votes = ctx.store.votes()
    voting = parts.doc.timing() is not None
    mark = votes.views.get(name) if voting else None
    word = "" if not voting else str(w) if w is not None else (mark.w if mark is not None else "")
    given = votes.point_given
    return QuoSnap(w=word if word in VIEWS else "",
                   since=(mark.since if mark is not None else "")[:40], g=int(q.g),
                   e=int(e if e is not None else q.e), q=int(q.point.q_gen), qf=print_of(q.point.qf),
                   pg=print_of(given.qf) if given is not None and given.q else "")


__all__ = ["snapshot", "vote"]
