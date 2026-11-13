"""_screens.py — виды экранов раздела «🛟 Резерв» и экрана администратора второго сервера
(`reserve.unpaired`, `card`, `dns`, `emergency`, `pairing`, `peer_admin`, `code_prompt`).

Экраны прежнего слоя читают состояние пары словарями сборщиков резерва (`reserve_section_data`,
`reserve_card_data`, `reserve_peer_admin_summary` …). Здесь те же словари, взятые теми же
сборщиками на пространстве имён резерва (подмены на экземпляре доходят), переводятся в виды
договора: только поля, которые читают тексты и клавиатуры экранов, значения — как есть. Словарь,
которого у сборщика могло не быть (пусто), — `None`; поле, которое тексты различают по
присутствию (`probe_down` РФ-доступа, счёт голосов о своём сервере), — тоже `None`, когда его нет.

Ничего не пишет: сборщики строки DNS-записи и блока голосов считают без записи — свой адрес,
найденный резолвом, запоминает ближайший резолв с записью, отметку «ключи подтверждены» — такт
кворума.
"""
from __future__ import annotations

from typing import Any, Mapping

from awgbot.agent.reserve.views.model import (AdminRf, C9Line, Card, CardPeer, CodePrompt, Correlation, Direction,
                                              DnsLine, DnsScreen, Emergency, Follow, GuestGw, GuestRo, GwLink, GwVoice,
                                              KeepLine, Pairing, PairWait, PeerAdmin, PeerQuorum, PeerRef, PeerSide,
                                              PkgMem, PultLine, QuorumBlock, QuorumCand, QuorumMine, QuorumPeer,
                                              RetHold, RfPeer, RfPeerUse, RfUse, Section, SectionGateway, TgPool,
                                              Traffic, TrafficIn, Voter)


def _s(v: Any) -> str:
    return str(v or "")


def _d(v: Any) -> Mapping[str, Any]:
    return v if isinstance(v, Mapping) else {}


def _dir(v: Any) -> Direction:
    ok, why = v if isinstance(v, (tuple, list)) and len(v) == 2 else (False, "")
    return Direction(ok=bool(ok), why=_s(why))


def dns_line(d: Mapping[str, Any]) -> DnsLine:
    ok = d.get("check_ok")
    return DnsLine(provider=_s(d.get("provider")), provider_label=_s(d.get("provider_label")),
                   has_token=bool(d.get("has_token")), check_ok=None if ok is None else bool(ok),
                   checked_at=_s(d.get("checked_at")), check_why=_s(d.get("check_why")), ttl=int(d.get("ttl") or 0),
                   addrs=[str(a) for a in d.get("addrs") or []], ttl_warn=int(d.get("ttl_warn") or 0))


def dns_screen(d: Mapping[str, Any]) -> DnsScreen:
    """Экран «🌐 DNS-запись» и строка записи карточки — словарь `reserve_dns_screen_data`."""
    line = dns_line(d)
    return DnsScreen(provider=line.provider, provider_label=line.provider_label, has_token=line.has_token,
                     check_ok=line.check_ok, checked_at=line.checked_at, check_why=line.check_why, ttl=line.ttl,
                     addrs=line.addrs, ttl_warn=line.ttl_warn, name=_s(d.get("name")), current=_s(d.get("current")),
                     own_ip=_s(d.get("own_ip")), points_here=bool(d.get("points_here")))


def dns(ns: Any) -> DnsScreen:
    return dns_screen(_d(ns.reserve_dns_screen_data()))


def _mine(m: Mapping[str, Any]) -> QuorumMine:
    return QuorumMine(v=int(m.get("v") or 0), t=int(m.get("t") or 0), leader_here=bool(m.get("leader_here")),
                      y=int(m.get("y") or 0) if "y" in m else None, role=_s(m.get("role")),
                      fenced_since=_s(m.get("fenced_since")), tie_since=_s(m.get("tie_since")), back=bool(m.get("back")),
                      voters=[Voter(node=_s(v.get("node")), name=_s(v.get("name")), w=_s(v.get("w")),
                                    since=_s(v.get("since")), age=int(v.get("age", -1)), silent=bool(v.get("silent")))
                              for v in m.get("voters") or []],
                      correlation=[Correlation(names=[str(n) for n in names], net=_s(net))
                                   for names, net in m.get("correlation") or []])


def _qpeer(p: Mapping[str, Any]) -> QuorumPeer:
    c = _d(p.get("cand"))
    return QuorumPeer(active=bool(p.get("active")), v=int(p.get("v") or 0), my_w=_s(p.get("my_w")),
                      my_since=_s(p.get("my_since")), y=int(p.get("y") or 0), yv=int(p.get("yv") or 0),
                      gw_views=[GwVoice(node=_s(g.get("node")), name=_s(g.get("name")), w=_s(g.get("w")),
                                        since=_s(g.get("since"))) for g in p.get("gw_views") or []],
                      blind_since=_s(p.get("blind_since")),
                      cand=QuorumCand(tie=bool(c.get("tie")), see=int(c.get("see") or 0), no=int(c.get("no") or 0),
                                      deadline_at=_s(c.get("deadline_at")), own=_s(c.get("own"))) if c else None,
                      tie_since=_s(p.get("tie_since")))


def quorum_block(q: Mapping[str, Any]) -> QuorumBlock | None:
    """Блок голосов карточки — словарь `reserve_quorum_card`; пусто — блока нет."""
    if not q:
        return None
    mine, peer = _d(q.get("mine")), _d(q.get("peer"))
    return QuorumBlock(on=bool(q.get("on")), why=[str(c) for c in q.get("why") or []], peer_name=_s(q.get("peer_name")),
                       pending=bool(q.get("pending")), mine=_mine(mine) if mine else None,
                       peer=_qpeer(peer) if peer else None)


def unpaired(ns: Any) -> Section:
    d = ns.reserve_section_data()
    return Section(host=_s(d.get("host")), host_is_ip=bool(d.get("host_is_ip")), port=int(d.get("port") or 0),
                   gateways=[SectionGateway(name=_s(g.get("name")), rsv=bool(g.get("rsv")), version=_s(g.get("version")))
                             for g in d.get("gateways") or []],
                   dns=dns_line(_d(d.get("dns"))), ready=bool(d.get("ready")), invite_live=bool(d.get("invite_live")),
                   accepting=bool(d.get("accepting")))


def _traffic(v: Any) -> Traffic | None:
    tr = _d(v)
    if not tr:
        return None
    return Traffic(month_label=_s(tr.get("month_label")), out=_s(tr.get("out")), inn=_s(tr.get("in")))


def _rfpeer(v: Any) -> RfPeer | None:
    r = _d(v)
    if not r:
        return None
    use, ep = _d(r.get("use")), _d(r.get("peer_use"))
    return RfPeer(use=RfUse(since=_s(use.get("since"))) if use else None,
                  offer_missing=_s(r.get("offer_missing")), offer_missing_code=_s(r.get("offer_missing_code")),
                  probe_down=_s(r.get("probe_down")) if r.get("probe_down") is not None else None,
                  peer_use=RfPeerUse(since=_s(ep.get("since")), up=int(ep.get("up") or 0), dn=int(ep.get("dn") or 0))
                  if ep else None)


def card(ns: Any) -> Card | None:
    """Карточка пары со строкой DNS-записи и блоком голосов; пары нет — `None` (экран тогда — раздел
    без пары)."""
    if not ns.reserve_paired():
        return None
    d = ns.reserve_card_view()
    peer, ps = _d(d.get("peer")), _d(d.get("peer_state"))
    hold, fol, pult = _d(d.get("ret_hold")), _d(d.get("jrn_follow")), _d(d.get("pult"))
    c9, keep, ro, mem = _d(d.get("c9_wait")), _d(d.get("in_keep")), _d(d.get("in_ro")), _d(d.get("pkg_mem"))
    return Card(
        peer=CardPeer(name=_s(peer.get("name")), host=_s(peer.get("host"))),
        peer_state=PeerSide(version=_s(ps.get("version")), ready=bool(ps.get("ready")),
                            same_base=bool(ps.get("same_base")), caps=[str(c) for c in ps.get("caps") or []]),
        ready=bool(d.get("ready")), rf_on=bool(d.get("rf_on")), has_gateway=bool(d.get("has_gateway")),
        ret_immediate=bool(d.get("ret_immediate")), healthy_s=int(d.get("healthy_s") or 0),
        ret_hold=RetHold(until=_s(hold.get("until")), today=bool(hold.get("today")),
                         minutes=int(hold.get("minutes") or 0)) if hold else None,
        online=bool(d.get("online")), seen=_s(d.get("seen")), down_since=_s(d.get("down_since")),
        liveness_problem=_s(d.get("liveness_problem")), out=_s(d.get("out")), out_since=_s(d.get("out_since")),
        inn=_s(d.get("inn")), dir_out=_dir(d.get("dir_out")), dir_in=_dir(d.get("dir_in")),
        pkg_sent_at=_s(d.get("pkg_sent_at")), traffic=_traffic(d.get("traffic")), pkg_error=_s(d.get("pkg_error")),
        move_why=_s(d.get("move_why")), evict_why=_s(d.get("evict_why")), in_since=_s(d.get("in_since")),
        in_relay_until=_s(d.get("in_relay_until")), out_relay_until=_s(d.get("out_relay_until")),
        out_step=_s(d.get("out_step")),
        gw_links=[GwLink(name=_s(g.get("name")), rsv1=bool(g.get("rsv1")), seen=_s(g.get("seen")),
                         online=bool(g.get("online")), since=_s(g.get("since"))) for g in d.get("gw_links") or []],
        auto_block=_s(d.get("auto_block")), code_open=bool(d.get("code_open")), code_by=_s(d.get("code_by")),
        mem_free=int(d.get("mem_free") or 0), here=int(d.get("here") or 0), there=int(d.get("there") or 0),
        force_why=_s(d.get("force_why")), await_merge=bool(d.get("await_merge")),
        c9_wait=C9Line(overdue=bool(c9.get("overdue")), drop_why=_s(c9.get("drop_why"))) if c9 else None,
        jrn_on=bool(d.get("jrn_on")), jrn_moved=bool(d.get("jrn_moved")), rfpeer=_rfpeer(d.get("rfpeer")),
        jrn_follow=Follow(lag=bool(fol.get("lag")), at=_s(fol.get("at"))) if fol else None,
        self_admin=bool(d.get("self_admin")),
        pkg_mem=PkgMem(size=_s(mem.get("size")), need=_s(mem.get("need"))) if mem else None,
        in_tg_wait=_s(d.get("in_tg_wait")), in_keep=KeepLine(k=_s(keep.get("k")), why=_s(keep.get("why"))) if keep else None,
        in_ro=GuestRo(e=int(ro.get("e") or 0), at=_s(ro.get("at"))) if ro else None, in_rearm=bool(d.get("in_rearm")),
        pult=PultLine(at=_s(pult.get("at")), giving=bool(pult.get("giving"))) if pult else None,
        peer_pult=bool(d.get("peer_pult")), can_return=bool(ns.reserve_can_return()),
        dns=dns(ns), quorum=quorum_block(_d(ns._quorum_card_safe())))


def emergency(ns: Any) -> Emergency:
    keys, peer = _d(ns.reserve_keys()), _d(ns.reserve_peer())
    return Emergency(paired=bool(ns.reserve_paired()), has_code=bool(keys.get("m")),
                     shown_at=_s(keys.get("code_shown_at")), peer_name=_s(ns.reserve_peer_name()),
                     peer_bot=_s(peer.get("bot_username")).lstrip("@"))


def _wait(word: str) -> PairWait:
    return "ask" if word == "ask" else "wait" if word == "wait" else "gone"


def pairing(ns: Any) -> Pairing:
    """Номер идущего приглашения и ответ «можно ли вводить код» — те же два чтения, что у кнопок
    приглашения (номер — кнопке со старого сообщения, ответ — «✏️ Ввести код»)."""
    return Pairing(id=_s(_d(ns.reserve_invite()).get("id")), wait=_wait(_s(ns.reserve_pair_wait())))


def peer_admin(ns: Any) -> PeerAdmin:
    d = ns.reserve_peer_admin_summary()
    rf, tp, q, tr = _d(d.get("rfpeer")), _d(d.get("tg_pool")), _d(d.get("quorum")), _d(d.get("traffic"))
    ep = _d(rf.get("peer_use"))
    return PeerAdmin(
        peer=PeerRef(name=_s(_d(d.get("peer")).get("name"))), me=_s(d.get("me")), version=_s(d.get("version")),
        direction_in=_dir(d.get("direction_in")), my_ready=bool(d.get("my_ready")), awg_ok=bool(d.get("awg_ok")),
        link_online=bool(d.get("link_online")), down_since=_s(d.get("down_since")),
        has_gateway=bool(d.get("has_gateway")),
        rfpeer=AdminRf(peer_use=RfUse(since=_s(ep.get("since"))) if ep else None) if rf else None,
        rf_via_mine=bool(d.get("rf_via_mine")), mem_free=int(d.get("mem_free") or 0),
        tg_pool=TgPool(learned=int(tp.get("learned") or 0), stale=bool(tp.get("stale"))) if tp else None,
        gw_views=[GuestGw(slot=int(g.get("slot") or 0), name=_s(g.get("name")), voter=bool(g.get("voter")),
                          down_since=_s(g.get("down_since")), seen=_s(g.get("seen"))) for g in d.get("gw_views") or []],
        zone_links=[int(s) for s in d.get("zone_links") or []], seen=_s(d.get("seen")),
        quorum=PeerQuorum(y=int(q.get("y") or 0), v=int(q.get("v") or 0), w=_s(q.get("w")), since=_s(q.get("since")))
        if q else None,
        inn=_s(d.get("inn")), code_needed=bool(d.get("code_needed")), code_by=_s(d.get("code_by")),
        code_since=_s(d.get("code_since")), in_kind=_s(d.get("in_kind")), in_since=_s(d.get("in_since")),
        pkg_at=_s(d.get("pkg_at")),
        traffic=TrafficIn(month_label=_s(tr.get("month_label")), inn=_s(tr.get("in"))) if tr else None,
        has_client=bool(d.get("has_client")))


def code_prompt(ns: Any) -> CodePrompt:
    d = ns.reserve_code_prompt_data()
    return CodePrompt(open=bool(_d(ns.reserve_code_window()).get("open")), peer=_s(d.get("peer")), me=_s(d.get("me")),
                      since=_s(d.get("since")), code_by=_s(d.get("code_by")), record=_s(d.get("record")))
