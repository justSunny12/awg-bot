"""_card.py — карточка слота в типах договора из того же состояния, что строит прежняя сборка
экрана (`link/_screen.py`): строки слотов, канал, документ, SMB, свои списки, копия настроек,
адреса в туннеле.

Значения пришли из записей, которые пишет прежний слой, и из снимка шлюза — недоверенных
данных: здесь они приводятся к типам видов без смысловых правок (строка — строкой, число —
числом, чужой тип — «не известно»), а длина строки ограничивается полем вида. Экран
показывает их так же, как показывал словарь прежней сборки.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Mapping, Sequence

from awgbot.agent.slots.model import (BotIdentity, Card, CfgCard, CfgFailed, ChannelCard, JoinCard, KeepCard,
                                      LanIssue, LanSpace, ListsAck, Named, OwnCard, PeerNetsAck, Ping, RekeyCard, Row,
                                      SlotDevice, SmbCard, Twin)
from awgbot.agent.slots.views.model import JoinNew

if TYPE_CHECKING:
    from awgbot.agent.slots.link.ops import Link

_JOIN_STATES = ("waiting", "code", "replace")


def text(value: object, limit: int) -> str:
    """Строка значения прежней записи (пустое и `None` — пусто) не длиннее поля вида."""
    return str(value if value is not None else "")[:limit]


def whole(value: object) -> int | None:
    """Целое значение снимка или записи; иной тип — «не известно» (как у экрана: сравнить не с чем)."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def count(value: object) -> int:
    """Неотрицательное число из записи: пусто и не число — ноль."""
    try:
        return max(0, int(str(value or 0)))
    except ValueError:
        return 0


def bot(me: object) -> BotIdentity | None:
    """Бот шлюза: без короткого имени ссылки нет — как бота нет."""
    if not isinstance(me, Mapping) or not me.get("username"):
        return None
    return BotIdentity(username=text(me["username"], 64), name=text(me.get("name"), 256))


def _rekey(rk: object) -> RekeyCard:
    got = rk if isinstance(rk, Mapping) else {}
    return RekeyCard(state=text(got.get("state"), 16), auto=text(got.get("auto"), 16), fp=text(got.get("fp"), 64))


def _ping(cached: object) -> Ping | None:
    if not isinstance(cached, (tuple, list)) or len(cached) < 2:
        return None
    return Ping(ms=count(cached[0]), at=text(cached[1], 40))


def _join(card: object) -> JoinCard | None:
    if not isinstance(card, Mapping) or card.get("state") not in _JOIN_STATES:
        return None
    return JoinCard(state=card["state"], until=text(card.get("until"), 40))


def joins(cards: Sequence[Any]) -> list[JoinNew]:
    """Новые слоты в сопряжении из записей модуля сопряжения (`new_cards`): запись без живого
    сопряжения туда не попадает, но и чужое состояние здесь — не строка экрана."""
    out = []
    for c in cards:
        if not isinstance(c, Mapping) or c.get("state") not in _JOIN_STATES:
            continue
        out.append(JoinNew(slot=int(c["slot"]), name=text(c.get("name"), 256), join=text(c.get("id"), 16),
                           state=c["state"], until=text(c.get("until"), 40)))
    return out


def _device(dev: Any) -> SlotDevice | None:
    if dev is None:
        return None
    return SlotDevice(id=int(dev.id), name=text(dev.name, 256), rx_month=count(dev.traffic_rx_month),
                      tx_month=count(dev.traffic_tx_month))


def row(link: Link, st: Mapping[str, Any]) -> Row:
    """Строка слота из записи `gateway_states` прежней сборки."""
    return Row(gateway=link.row_slot(st["gateway"], dict(st)), device=_device(st.get("device")),
               active=bool(st.get("active")), unavailable=bool(st.get("unavailable")),
               down_ticks=count(st.get("down_ticks")), up_ticks=count(st.get("up_ticks")),
               down_since=count(st.get("down_since")), display=text(st.get("display"), 256),
               rekey=_rekey(st.get("rekey")), ping=_ping(st.get("ping")), join_card=_join(st.get("join")))


def _names(items: object, limit: int = 64) -> list[str]:
    return [text(x, limit) for x in list(items or [])] if isinstance(items, (list, tuple)) else []


def _cfg(cfg: object) -> CfgCard:
    got: Mapping[str, Any] = cfg if isinstance(cfg, Mapping) else {}
    raw = got.get("failed")
    failed: Mapping[Any, Any] = raw if isinstance(raw, Mapping) else {}
    return CfgCard(gen=count(got.get("gen")), due=_names(got.get("due")),
                   failed=[CfgFailed(section=text(s, 64), why=text(w, 2048)) for s, w in failed.items()],
                   wait=_names(got.get("wait")), declined=_names(got.get("declined")),
                   applied_at=text(got.get("applied_at"), 40), env_err=text(got.get("env_err"), 2048),
                   link_err=text(got.get("link_err"), 2048), uplink_err=text(got.get("uplink_err"), 2048),
                   uplink_fp=text(got.get("uplink_fp"), 64))


def _lists(lists: object) -> ListsAck | None:
    if not isinstance(lists, Mapping) or not lists:
        return None
    return ListsAck(ok=bool(lists.get("ok")), error=text(lists.get("error"), 2048))


def _peer_nets(pn: object) -> PeerNetsAck | None:
    if not isinstance(pn, Mapping) or not pn:
        return None
    missing = pn.get("missing") or []
    return PeerNetsAck(ok=bool(pn.get("ok")), missing=[text(n, 2048) for n in list(missing)])


def channel(ch: object) -> ChannelCard | None:
    """Канал из строки канала прежней сборки (`session/_card.card`)."""
    if not isinstance(ch, Mapping) or not ch:
        return None
    age = ch.get("age")
    egress = ch.get("egress_gw")
    return ChannelCard(online=bool(ch.get("online")), ever=bool(ch.get("ever")), link_fresh=bool(ch.get("link_fresh")),
                       seen=text(ch.get("seen"), 40), age=count(age) if whole(age) is not None else None,
                       agent=text(ch.get("agent") or "", 2048), awg_gen=whole(ch.get("awg_gen")),
                       awg_gen_mine=whole(ch.get("awg_gen_mine")), has_snap=bool(ch.get("has_snap")),
                       egress_gw=egress if isinstance(egress, bool) else None, outdated=bool(ch.get("outdated")),
                       clock_skew=whole(ch.get("clock_skew")), lists=_lists(ch.get("lists")),
                       error=text(ch.get("error"), 2048), peer_nets=_peer_nets(ch.get("peer_nets")),
                       lan_addr=text(ch.get("lan_addr"), 2048), cfg=_cfg(ch.get("cfg")))


def _smb(svc: object) -> SmbCard | None:
    if not isinstance(svc, Mapping) or not svc:
        return None
    return SmbCard(own=count(svc.get("own")), peer=count(svc.get("peer")), state=text(svc.get("state"), 16),
                   error=text(svc.get("error"), 2048), tunnel=bool(svc.get("tunnel")))


def _own(own: object) -> OwnCard | None:
    if not isinstance(own, Mapping) or not own:
        return None
    return OwnCard(vpn=count(own.get("vpn")), ru=count(own.get("ru")), state=text(own.get("state"), 16),
                   error=text(own.get("error"), 2048))


def _keep(keep: object) -> KeepCard | None:
    if not isinstance(keep, Mapping) or not keep:
        return None
    return KeepCard(state=text(keep.get("state"), 16), at=text(keep.get("at"), 40), asked=text(keep.get("asked"), 16))


def _space(info: object) -> LanSpace:
    got = info if isinstance(info, Mapping) else {}
    issues = [it for it in got.get("issues") or [] if isinstance(it, Mapping)]
    return LanSpace(problem=text(got.get("problem"), 2048), key=text(got.get("key"), 64),
                    error=text(got.get("error"), 2048),
                    issues=[LanIssue(kind=text(it.get("kind"), 16), net=text(it.get("net"), 64),
                                     twin=text(it.get("twin"), 64), other=text(it.get("other"), 64),
                                     other_twin=text(it.get("other_twin"), 64), blocks_link=bool(it.get("blocks_link")))
                            for it in issues])


def _twins(pairs: Sequence[Any]) -> list[Twin]:
    return [Twin(real=text(r, 64), twin=text(t, 64)) for r, t in pairs]


def attn(snap: object) -> int | None:
    """Сколько уведомлений ждёт прочтения на шлюзе без своего канала — по полю принятого снимка;
    поля нет, оно не целое больше нуля — `None`: «не узнать» — не «ноль», строки в карточке нет."""
    got = snap.get("attn") if isinstance(snap, Mapping) else None
    if not isinstance(got, int) or isinstance(got, bool) or got <= 0:
        return None
    return got


def card(link: Link, st: Mapping[str, Any], *, no_bot: bool, unread: int | None) -> Card:
    """Карточка из состояния прежней сборки экрана слота (`screen_state` без замера пинга)."""
    slot = int(st["gateway"].id)
    h = link.p.h
    peer_links = ([Named(slot=int(g.id), name=text(h.gw_name(g), 256)) for g in h.gateway_transit_slots()
                   if int(g.id) != slot] if st.get("peer_nets") else [])
    ext = st.get("ext_ip")
    return Card(slot=slot, rows=[row(link, x) for x in st.get("states") or []],
                ext_ip=text(ext, 64) if ext else None, peer_nets=_names(st.get("peer_nets")), peer_links=peer_links,
                lan_space=_space(st.get("lan_space")), lan_twins=_twins(st.get("lan_twins") or []),
                channel=channel(st.get("channel")), agent_bot=bot(st.get("agent_bot")),
                smb=_smb(st.get("services")), own_lists=_own(st.get("own_lists")),
                i1=text(st.get("i1") or "", 2048), keep=_keep(st.get("keep")), no_bot=no_bot, attn=unread,
                ping_failed=link.ping_failed_recently(slot))
