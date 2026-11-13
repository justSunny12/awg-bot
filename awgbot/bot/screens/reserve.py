"""reserve.py — экраны раздела «🛟 Резерв» и роли администратора второго сервера над модулем резерва
агента.

Тексты и клавиатуры резерва читают данные экрана словарями прежней сборки (`reserve_section_data`,
`reserve_card_data`, `reserve_dns_screen_data`, `reserve_peer_admin_summary` …). Здесь эти словари
собираются из видов договора (`reserve.unpaired`, `card`, `dns`, `peer_admin`, `code_prompt`) — те же
ключи и значения; словарь, которого у сборщика не было, — пустой, поле, которое тексты различают по
присутствию (`probe_down` РФ-доступа, месяц трафика без строк, счёт голосов о своём сервере), — только
когда оно есть. Тексты не меняются.
"""
from __future__ import annotations

from typing import Any, Mapping

from awgbot.agent.reserve.acts.model import InviteMsg
from awgbot.agent.reserve.views.model import (Card, CodePrompt, Direction, DnsLine, DnsScreen, PeerAdmin, QuorumBlock,
                                              QuorumMine, QuorumPeer, Section)
from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.screens.profiles import bot_name
from awgbot.bot.texts.reserve import peeradmin as pt, section as st_t


def _dir(d: Direction) -> tuple[bool, str]:
    return d.ok, d.why


def dns_dict(d: DnsLine | DnsScreen) -> dict[str, Any]:
    out = {"provider": d.provider, "provider_label": d.provider_label, "has_token": d.has_token,
           "check_ok": d.check_ok, "checked_at": d.checked_at, "check_why": d.check_why, "ttl": d.ttl,
           "addrs": list(d.addrs), "ttl_warn": d.ttl_warn}
    if isinstance(d, DnsScreen):
        out.update(name=d.name, current=d.current, own_ip=d.own_ip, points_here=d.points_here)
    return out


def dns_parts(d: DnsScreen) -> tuple[str, Any]:
    """(текст, клавиатура) «🌐 DNS-запись» — как у прежней сборки экрана."""
    return st_t.dns_text(dns_dict(d)), rkb.dns(provider_label=d.provider_label or "вручную", has_name=bool(d.name),
                                               manual=d.provider == "manual")


def section_dict(s: Section) -> dict[str, Any]:
    return {"host": s.host, "host_is_ip": s.host_is_ip, "port": s.port,
            "gateways": [{"name": g.name, "rsv": g.rsv, "version": g.version} for g in s.gateways],
            "dns": dns_dict(s.dns), "ready": s.ready, "invite_live": s.invite_live, "accepting": s.accepting}


def _traffic(month_label: str, out: str, inn: str) -> dict[str, Any]:
    view: dict[str, Any] = {"month_label": month_label}
    if out:
        view["out"] = out
    if inn:
        view["in"] = inn
    return view


def _rfpeer(c: Card) -> dict[str, Any]:
    r = c.rfpeer
    if r is None:
        return {}
    out: dict[str, Any] = {}
    if r.use is not None:
        out["use"] = {"since": r.use.since}
    if r.offer_missing:
        out["offer_missing"] = r.offer_missing
        out["offer_missing_code"] = r.offer_missing_code
    if r.probe_down is not None:
        out["probe_down"] = r.probe_down
    if r.peer_use is not None:
        out["peer_use"] = {"since": r.peer_use.since, "up": r.peer_use.up, "dn": r.peer_use.dn}
    return out


def _mine(m: QuorumMine) -> dict[str, Any]:
    out: dict[str, Any] = {
        "v": m.v, "t": m.t, "leader_here": m.leader_here, "role": m.role, "fenced_since": m.fenced_since,
        "tie_since": m.tie_since, "back": m.back,
        "voters": [{"node": v.node, "name": v.name, "w": v.w, "since": v.since, "age": v.age, "silent": v.silent}
                   for v in m.voters],
        "correlation": [[list(c.names), c.net] for c in m.correlation]}
    if m.y is not None:
        out["y"] = m.y
    return out


def _qpeer(p: QuorumPeer) -> dict[str, Any]:
    c = p.cand
    return {"active": p.active, "v": p.v, "my_w": p.my_w, "my_since": p.my_since, "y": p.y, "yv": p.yv,
            "gw_views": [{"node": g.node, "name": g.name, "w": g.w, "since": g.since} for g in p.gw_views],
            "blind_since": p.blind_since, "tie_since": p.tie_since,
            "cand": {} if c is None else {"tie": c.tie, "see": c.see, "no": c.no, "deadline_at": c.deadline_at,
                                          "own": c.own}}


def quorum_dict(q: QuorumBlock | None) -> dict[str, Any]:
    """Блок голосов словарём прежнего сборщика; блока нет — пусто."""
    if q is None:
        return {}
    out: dict[str, Any] = {"on": q.on, "why": list(q.why), "peer_name": q.peer_name, "pending": q.pending}
    if q.mine is not None:
        out["mine"] = _mine(q.mine)
    if q.peer is not None:
        out["peer"] = _qpeer(q.peer)
    return out


def card_dict(c: Card) -> dict[str, Any]:
    """Данные карточки словарём прежней сборки — со строкой DNS-записи и блоком голосов."""
    ps = c.peer_state
    return {
        "peer": {"name": c.peer.name, "host": c.peer.host},
        "peer_state": {"version": ps.version, "ready": ps.ready, "same_base": ps.same_base, "caps": list(ps.caps)},
        "ready": c.ready, "rf_on": c.rf_on, "has_gateway": c.has_gateway, "ret_immediate": c.ret_immediate,
        "healthy_s": c.healthy_s,
        "ret_hold": {} if c.ret_hold is None else {"until": c.ret_hold.until, "today": c.ret_hold.today,
                                                   "minutes": c.ret_hold.minutes},
        "online": c.online, "seen": c.seen, "down_since": c.down_since, "liveness_problem": c.liveness_problem,
        "out": c.out, "out_since": c.out_since, "inn": c.inn, "dir_out": _dir(c.dir_out), "dir_in": _dir(c.dir_in),
        "pkg_sent_at": c.pkg_sent_at,
        "traffic": {} if c.traffic is None else _traffic(c.traffic.month_label, c.traffic.out, c.traffic.inn),
        "pkg_error": c.pkg_error, "move_why": c.move_why, "evict_why": c.evict_why, "in_since": c.in_since,
        "in_relay_until": c.in_relay_until, "out_relay_until": c.out_relay_until, "out_step": c.out_step,
        "dns": dns_dict(c.dns),
        "gw_links": [{"name": g.name, "rsv1": g.rsv1, "seen": g.seen, "online": g.online, "since": g.since}
                     for g in c.gw_links],
        "auto_block": c.auto_block, "code_open": c.code_open, "code_by": c.code_by, "mem_free": c.mem_free,
        "here": c.here, "there": c.there, "force_why": c.force_why, "await_merge": c.await_merge,
        "c9_wait": {} if c.c9_wait is None else {"overdue": c.c9_wait.overdue, "drop_why": c.c9_wait.drop_why},
        "jrn_on": c.jrn_on, "jrn_moved": c.jrn_moved, "rfpeer": _rfpeer(c),
        "jrn_follow": {} if c.jrn_follow is None else {"lag": c.jrn_follow.lag, "at": c.jrn_follow.at},
        "self_admin": c.self_admin,
        "pkg_mem": {} if c.pkg_mem is None else {"size": c.pkg_mem.size, "need": c.pkg_mem.need},
        "in_tg_wait": c.in_tg_wait, "in_keep": {} if c.in_keep is None else {"k": c.in_keep.k, "why": c.in_keep.why},
        "in_ro": {} if c.in_ro is None else {"e": c.in_ro.e, "at": c.in_ro.at}, "in_rearm": c.in_rearm,
        "quorum": quorum_dict(c.quorum),
        "pult": {} if c.pult is None else {"at": c.pult.at, "giving": c.pult.giving},
        "peer_pult": c.peer_pult,
    }


def card_parts(c: Card, d: Mapping[str, Any], bot_username: str) -> tuple[str, Any]:
    """(текст, клавиатура) карточки — как у прежней сборки раздела."""
    return st_t.card_text(dict(d), bot_username), rkb.card(
        ready=c.ready, rf_on=c.rf_on, has_gateway=c.has_gateway, ret_immediate=c.ret_immediate,
        name=c.peer.name or "резерв", can_move=not c.move_why, can_evict=not c.evict_why, can_return=c.can_return,
        self_admin=c.self_admin, can_force=not c.force_why, pult=c.pult is not None, can_rearm=c.in_rearm)


async def screen(agent: Any, bot: Any) -> tuple[str, Any]:
    """(текст, клавиатура) раздела: пара есть — карточка, нет — раздел без пары. `bot` — для имени
    бота в ссылках карточки."""
    found = await agent.reserve.card()
    if found is not None:
        return card_parts(found, card_dict(found), await bot_name(bot))
    s = await agent.reserve.unpaired()
    return st_t.section_text(section_dict(s)), rkb.section(s.ready, invite_live=s.invite_live, accepting=s.accepting)


# ── «🆘 Аварийный код» ───────────────────────────────────────────────────────

async def emergency_parts(agent: Any) -> tuple[str, Any]:
    e = await agent.reserve.emergency()
    return st_t.emergency_text(e.has_code, e.shown_at), rkb.emergency(
        e.has_code, peer_bot_url=f"https://t.me/{e.peer_bot}" if e.peer_bot else "", peer_name=e.peer_name)


# ── роль администратора второго сервера ──────────────────────────────────────

def peer_admin_dict(p: PeerAdmin) -> dict[str, Any]:
    rf: dict[str, Any] = {}
    if p.rfpeer is not None and p.rfpeer.peer_use is not None:
        rf = {"peer_use": {"since": p.rfpeer.peer_use.since}}
    return {
        "peer": {"name": p.peer.name}, "me": p.me, "version": p.version, "direction_in": _dir(p.direction_in),
        "my_ready": p.my_ready, "awg_ok": p.awg_ok, "link_online": p.link_online, "down_since": p.down_since,
        "has_gateway": p.has_gateway, "rfpeer": rf, "rf_via_mine": p.rf_via_mine, "mem_free": p.mem_free,
        "tg_pool": {} if p.tg_pool is None else {"learned": p.tg_pool.learned, "stale": p.tg_pool.stale},
        "gw_views": [{"slot": g.slot, "name": g.name, "voter": g.voter, "down_since": g.down_since, "seen": g.seen}
                     for g in p.gw_views],
        "zone_links": list(p.zone_links), "seen": p.seen,
        "quorum": {} if p.quorum is None else {"y": p.quorum.y, "v": p.quorum.v, "w": p.quorum.w,
                                               "since": p.quorum.since},
        "inn": p.inn, "code_needed": p.code_needed, "code_by": p.code_by, "code_since": p.code_since,
        "in_kind": p.in_kind, "in_since": p.in_since, "pkg_at": p.pkg_at,
        "traffic": {} if p.traffic is None else _traffic(p.traffic.month_label, "", p.traffic.inn),
        "has_client": p.has_client,
    }


async def peer_admin_parts(agent: Any, *, in_card: bool) -> tuple[str, Any]:
    """(текст, клавиатура) экрана роли; `in_card` — у общего администратора обоих серверов экран —
    раздел его «🛟 Резерв» (назад вместо «Скрыть», без «👤 Меню пользователя»)."""
    p = await agent.reserve.peer_admin()
    return pt.screen(peer_admin_dict(p)), rkb.peer_admin(code_needed=p.code_needed, has_client=p.has_client,
                                                         in_card=in_card)


def invite_dict(i: InviteMsg) -> dict[str, Any]:
    """Приглашение словарём записи сопряжения — для текстов живого сообщения."""
    return {"id": i.id, "state": i.state, "expires": i.expires, "endpoints": list(i.endpoints), "sessions": i.sessions,
            "old_peer_version": i.old_peer_version, "old_peer_name": i.old_peer_name, "msg": list(i.msg)}


def code_prompt_dict(c: CodePrompt) -> dict[str, Any]:
    return {"peer": c.peer, "me": c.me, "since": c.since, "code_by": c.code_by, "record": c.record}


__all__ = ["card_dict", "card_parts", "code_prompt_dict", "dns_dict", "dns_parts", "emergency_parts", "invite_dict",
           "peer_admin_dict", "peer_admin_parts", "quorum_dict", "screen", "section_dict"]
