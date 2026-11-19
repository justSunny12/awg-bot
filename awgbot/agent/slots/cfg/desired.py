"""desired.py — желаемый документ конфигурации слота: разделы, их отпечатки, отпечаток документа.

Сервер — источник желаемого: документ каждый раз вычисляется из тех же источников (строка слота, нижние модули,
настройки, разделы резерва), второй схемы нет — расходиться ей не с чем. Раздел, которого у сервера нет, не едет:
своё на шлюзе не трогается. Раздел, который шлюз заведомо отверг бы той же проверкой провода, не едет тоже, а
причина остаётся кодом в состоянии документа (`Unbuilt`): шлюз считает отказ одного раздела отказом документа
целиком. Раздел `env` не собран — документа нет вовсе.

Источники разделов:
- `env` — подсеть пользователей (основной интерфейс), адреса устройств администратора, VPN-транзит и подсети
  слота, резолвер для шлюза с транзитом и подсети соседей (часть локальных сетей), порт канала;
- `link` — шлюзовая сторона линка со службы хоста; `Endpoint` — адрес, по которому шлюз слота доказанно
  достучался до сервера (подстановка), иначе собственный адрес сервера, и живой порт линка; `AllowedIPs` — по
  правилу документа; keepalive — из настроек конфигов;
- `uplink` — конфиг устройства слота (в окне переезда — двойника, прежний ключ отдельно) уже в форме аплинка;
- `server` — имя сервера; `admin` — описатель администратора; `mail` — ящик (только при ящике);
- `bot` — «без бота» либо токен, введённый кнопкой и отмеченный (токен из секретов без отметки мог устареть);
- `reserve`, `quorum` — тело и отпечаток от резерва (только для пригодного слота).
"""
from __future__ import annotations

import ipaddress
import logging
import re
from dataclasses import dataclass, field
from typing import Final, Mapping, Sequence, TypeVar

from awgbot.agent.access.model import DeviceId
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import CHANNEL_PORT, SlotId, Unbuilt
from awgbot.agent.slots.store import SlotRow
from awgbot.agent.wire import ident
from awgbot.agent.wire.gwchan import check, check_conf, doc, prints, wgconf
from awgbot.agent.wire.gwchan.doc import (BotSec, EnvKey, LinkConf, MailSec, QuorumSection, ReserveSection,
                                          SectionName, ServerSec, UplinkConf)
from awgbot.agent.wire.gwchan.forms import PRIVATE_RANGES
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.reasons import CfgWhy
from awgbot.agent.wire.ident import Entry
from awgbot.agent.wire.keys import pubkey_of
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.slots")

KEEPALIVE_DEFAULT: Final = "25-35"
# правило `AllowedIPs` линка — пределы белого списка поставки шлюза: записей не больше, префикс не короче, только
# частные диапазоны; подсеть соседа шире — конфиг линка не собирается, причина — в карточке
ALLOWED_MAX: Final = 16
ALLOWED_MIN_PREFIX: Final = 16
_NAME: Final = re.compile(r"[A-Za-z0-9._-]{1,64}")
_KEEPALIVE: Final = re.compile(r"\d{1,5}(-\d{1,5})?")
_PRIVATE: Final = tuple(ipaddress.IPv4Network(n) for n in PRIVATE_RANGES)
_ENV_WIDE: Final = frozenset({"peer_net_public", "peer_net_host", "peer_net_overlap", "lan_subnets"})
T = TypeVar("T")


@dataclass
class Want:
    """Желаемое слота: разделы (нет — нет ключа), отпечатки по `doc.SECTIONS` (пусто — нет), отпечаток документа,
    причины «не собрано» (ключ есть — причину писать; `None` — снять) и разделы резерва от порта."""
    sections: dict[SectionName, object] = field(default_factory=dict)
    prints: dict[SectionName, str] = field(default_factory=dict)
    digest: str = ""
    errs: dict[str, Unbuilt | None] = field(default_factory=dict)


# ── источники ────────────────────────────────────────────────────────────────
def admin_ips(ctx: Ctx) -> list[str]:
    """Адреса устройств администратора — по порядку записи строк, без повторов."""
    return sorted({str(a) for a in ctx.devices.admin_addresses()})


def _client_subnet(ctx: Ctx) -> str:
    return next((str(i.subnet) for i in ctx.peers.ifaces() if i.role == "main"), "")


def issued(ctx: Ctx, row: SlotRow) -> dict[EnvKey, str]:
    """Раздел `env`, как его выдал бы сервер сейчас (не проверенный). Локальные сети слота не прочитаны —
    `ApiError`/исключение части: документа без них не собрать."""
    lan = ctx.parts.lan.lan(SlotId(row.id))
    return {"CLIENT_SUBNET": _client_subnet(ctx), "ADMIN_IPS": " ".join(admin_ips(ctx)),
            "LAN_MODE": "1" if row.lan_mode else "0", "LAN_SUBNETS": " ".join(row.lan_subnets),
            "RESOLVER": str(lan.resolver or "") if row.lan_mode else "",
            "PEER_LAN_NETS": " ".join(str(n) for n in lan.peer_nets),
            "LINK_CHANNEL_PORT": str(int(ctx.conf.get(CHANNEL_PORT)))}


def _env(ctx: Ctx, row: SlotRow) -> tuple[Mapping[EnvKey, str] | None, Unbuilt | None]:
    try:
        raw = issued(ctx, row)
    except Exception as e:                                # noqa: BLE001 — без локальных сетей документа нет
        if ctx.live.tell_once(f"{row.id}:cfg_env:{e}"):
            log.warning("slots: документ слота %s — раздел env не собран: %s", row.id, e)
        return None, "host"
    try:
        return check.check_env({str(k): v for k, v in raw.items()}), None
    except check.CfgRefused as e:
        if ctx.live.tell_once(f"{row.id}:cfg_env_refused:{e.code}"):
            log.warning("slots: документ слота %s — раздел env не прошёл проверку: %s", row.id, e.code)
        return None, "admin" if e.code == "admin_ips" else "wide_net" if e.code in _ENV_WIDE else "conf"


def _allowed(entries: Sequence[str]) -> CfgWhy | None:
    if len(entries) > ALLOWED_MAX:
        return "link_allowed_ips"
    for tok in entries:
        try:
            net = ipaddress.IPv4Network(tok, strict=True)
        except ValueError:
            return "link_allowed_ips"
        if net.prefixlen < ALLOWED_MIN_PREFIX or not any(net.subnet_of(p) for p in _PRIVATE):
            return "link_allowed_ips"
    return None


def _live_port(ctx: Ctx, row: SlotRow) -> int:
    """Порт линка из живого конфига сервера; не прочитан — согласованный порт строки."""
    try:
        head = next((h for h in ctx.peers.heads() if str(h.name) == row.link_if), None)
    except (HostRefused, ApiError):
        head = None
    return int(head.port) if head is not None and head.port else int(row.link_port)


def _keepalive(ctx: Ctx) -> str:
    ka = " ".join(str(ctx.configs.keepalive() or "").split())
    return ka if _KEEPALIVE.fullmatch(ka) else KEEPALIVE_DEFAULT


def _link(ctx: Ctx, row: SlotRow, env: Mapping[EnvKey, str]) -> tuple[LinkConf | None, Unbuilt | None]:
    try:
        side = ctx.host.slot_side(row.link_if)
    except (HostRefused, ApiError) as e:
        if ctx.live.tell_once(f"{row.id}:cfg_side:{e}"):
            log.warning("slots: документ слота %s — шлюзовая сторона линка не прочитана: %s", row.id, e)
        return None, "host"
    try:
        conf = wgconf.parse(wgconf.from_lines(side))
    except wgconf.WgConfError:
        return None, "conf"
    conf.comments = []                                    # пояснения источника в документ не идут
    try:
        srv = ctx.parts.gw.srv_ep(SlotId(row.id))
    except Exception:                                     # noqa: BLE001 — подстановку не узнать: её нет
        srv = None
    host = str(srv or "") or str(ctx.configs.own_host() or "") or conf.get("Peer", "Endpoint").rpartition(":")[0]
    wgconf.set_value(conf, "Peer", "Endpoint", f"{host}:{_live_port(ctx, row)}")
    want = [env["CLIENT_SUBNET"], row.link_cidr, *env["PEER_LAN_NETS"].split()]
    wgconf.set_value(conf, "Peer", "AllowedIPs", ", ".join(want))
    wgconf.set_value(conf, "Peer", "PersistentKeepalive", _keepalive(ctx))
    text = wgconf.render(conf, "link", stamp=doc.LINK_CONTRACT)
    try:
        # то же правило, что проверяет шлюз: желаемого, которое он заведомо отвергнет, сервер не шлёт
        check_conf.check_link(LinkConf(conf=text), env, link_cidr=row.link_cidr, allowed=_allowed)
    except check.CfgRefused as e:
        return None, "wide_net" if e.code == "link_allowed_ips" else "conf"
    return LinkConf(conf=text), None


def _uplink(ctx: Ctx, row: SlotRow) -> tuple[UplinkConf | None, bool]:
    """Раздел `uplink` и прошёл ли он проверку шлюза (`False` — не прошёл: причина `conf`). Конфиг не собран
    (нижний отказал) — раздела нет, причина прежняя."""
    pair = ctx.devices.pair(DeviceId(row.device))
    twin = next((d for d in pair if d.twin_of is not None and int(d.twin_of) == row.device), None)
    target = twin if twin is not None else (pair[0] if pair else None)
    if target is None:
        return None, True
    pubs = {int(w.device): str(w.public_key) for w in ctx.devices.wire()}
    try:
        conf = ctx.configs.of_gateway(target.id)
    except Exception as e:                                # noqa: BLE001 — устройство без конфига: раздела нет
        if ctx.live.tell_once(f"{row.id}:cfg_uplink:{e}"):
            log.warning("slots: документ слота %s — аплинк не собран: %s", row.id, e)
        return None, True
    up = UplinkConf(conf=str(conf.conf), pubkey=pubs.get(int(target.id), ""),
                    prev_pubkey=pubs.get(row.device, "") if twin is not None else "")
    try:
        check_conf.check_uplink(up)
    except check.CfgRefused as e:
        if ctx.live.tell_once(f"{row.id}:cfg_uplink_refused:{e.code}"):
            log.warning("slots: документ слота %s — аплинк не едет: %s", row.id, e.code)
        return None, False
    return up, True


def server(ctx: Ctx) -> ServerSec | None:
    """Раздел `server` — имя хоста сервера (шлюз показывает его в строке линка); не узнать или не по форме —
    раздела нет, своё на шлюзе не трогается."""
    m = _NAME.match(ctx.names.hostname())
    return ServerSec(name=m.group(0)) if m else None


def admin(ctx: Ctx) -> tuple[Entry, ...] | None:
    """Описатель администратора: привязки Telegram, основная первой, не больше предела описателя; привязок нет —
    пустой описатель (шлюз спросит человека); администратора нет — раздела нет."""
    who = ctx.identity.admin()
    if who is None:
        return None
    first = [who.chat] if who.chat is not None else []
    out: list[Entry] = []
    for b in [*first, *who.bindings]:
        if b.provider != ident.PROVIDER or any(e["s"] == str(b.subject) for e in out):
            continue
        entry: Entry = {"p": ident.PROVIDER, "s": str(b.subject)}
        handle = str(b.handle or "").lstrip("@")
        if handle:
            entry["h"] = handle
        out.append(entry)
    try:
        descriptor: list[Json] = [dict(e) for e in out[:ident.MAX]]
        return check.check_admin(descriptor)
    except check.CfgRefused as e:
        log.warning("slots: описатель администратора шлюзам не едет: %s", e.code)
        return None


def mail(ctx: Ctx) -> MailSec | None:
    got = ctx.mail.secret()
    if got is None:
        return None
    return MailSec(login=str(got.login), password=str(got.password), imap_host=str(got.imap_host),
                   imap_port=int(got.imap_port), smtp_host=str(got.smtp_host), smtp_port=int(got.smtp_port))


def token_mark(token: str) -> str:
    """Отметка «токен введён кнопкой» (`gw_token_push_N`) — отпечаток самого токена."""
    return prints.section_print("token", token.strip())


def bot(ctx: Ctx, slot: int) -> BotSec | None:
    """Раздел `bot` — только решение администратора: «без бота» либо токен, введённый кнопкой и отмеченный.
    Решения нет — раздела нет: бот шлюза не трогается."""
    try:
        decided = ctx.parts.bot.bot(SlotId(int(slot)))
    except Exception as e:                                # noqa: BLE001 — решения не узнать: раздела нет
        if ctx.live.tell_once(f"{int(slot)}:cfg_bot:{e}"):
            log.warning("slots: документ слота %s — бот шлюза не прочитан: %s", slot, e)
        return None
    if decided.off:
        return BotSec(p="")
    try:
        token = ctx.secrets.get(f"GW_BOT_TOKEN_{int(slot)}") or ""
    except (OSError, KeyError):
        return None
    if not token or ctx.store.state.text("gw_token_push", int(slot)) != token_mark(token):
        return None
    try:
        return check.check_bot({"p": doc.BOT_PROVIDER, "token": token.strip()})
    except check.CfgRefused as e:
        log.warning("slots: документ слота %s — токен бота не едет: %s", slot, e.code)
        return None


def reserve(ctx: Ctx, slot: int) -> dict[str, tuple[object, str]]:
    """Разделы `reserve` и `quorum` от резерва: тело (проверенное той же проверкой, что у шлюза) и отпечаток."""
    try:
        got = ctx.sections.get().of(SlotId(int(slot)))
    except Exception as e:                                # noqa: BLE001 — резерв не ответил: разделов нет
        if ctx.live.tell_once(f"{int(slot)}:cfg_sections:{e}"):
            log.warning("slots: документ слота %s — разделы резерва не собраны: %s", slot, e)
        return {}
    out: dict[str, tuple[object, str]] = {}
    for name, (body, print_) in got.items():
        try:
            sec: ReserveSection | QuorumSection
            if name == "reserve":
                sec = check_conf.check_reserve(dict(body))
            elif name == "quorum":
                sec = check_conf.check_quorum(dict(body))
            else:
                continue
        except check.CfgRefused as e:
            log.warning("slots: документ слота %s — раздел %s от резерва не по форме: %s", slot, name, e.code)
            continue
        out[name] = (sec, str(print_ or ""))
    return out


# ── документ целиком ─────────────────────────────────────────────────────────
def section_prints(sections: Mapping[SectionName, object], given: Mapping[str, str]) -> dict[SectionName, str]:
    """Отпечатки разделов по `doc.SECTIONS`; разделы резерва — отпечатком от резерва (`given`)."""
    out: dict[SectionName, str] = {}
    for name in doc.SECTIONS:
        sec = sections.get(name)
        if sec is None:
            out[name] = ""
        elif name == "env":
            assert isinstance(sec, Mapping)
            out[name] = prints.env_print(sec)
        elif isinstance(sec, LinkConf):
            out[name] = prints.link_print(sec.conf)
        elif isinstance(sec, UplinkConf):
            out[name] = prints.uplink_print(sec)
        elif isinstance(sec, MailSec):
            out[name] = prints.mail_print(sec)
        elif isinstance(sec, BotSec):
            out[name] = prints.bot_print(sec)
        elif isinstance(sec, ServerSec):
            out[name] = prints.server_print(sec.name)
        elif name == "admin":
            assert isinstance(sec, tuple)
            out[name] = prints.admin_print(sec)
        else:
            out[name] = str(given.get(name, ""))
    return out


def want(ctx: Ctx, row: SlotRow) -> Want:
    """Желаемое слота (только чтения нижних и службы хоста — ничего не пишет)."""
    out = Want()
    env, env_err = _env(ctx, row)
    out.errs["env"] = env_err
    if env is None:
        out.prints = {s: "" for s in doc.SECTIONS}
        out.digest = prints.doc_print(out.prints)
        return out
    link, link_err = _link(ctx, row, env)
    out.errs["link"] = link_err
    up, up_ok = _uplink(ctx, row)
    if up is not None or not up_ok:
        out.errs["uplink"] = None if up_ok else "conf"
    rsv = reserve(ctx, row.id)
    secs: dict[SectionName, object | None] = {
        "server": server(ctx), "env": env, "link": link, "mail": mail(ctx), "admin": admin(ctx),
        "bot": bot(ctx, row.id), "uplink": up, "reserve": rsv.get("reserve", (None, ""))[0],
        "quorum": rsv.get("quorum", (None, ""))[0]}
    out.sections = {k: v for k, v in secs.items() if v is not None}
    out.prints = section_prints(out.sections, {k: p for k, (_s, p) in rsv.items()})
    out.digest = prints.doc_print(out.prints)
    return out


def body(gen: int, digest: str, sections: Mapping[SectionName, object]) -> dict[str, Json]:
    """Тело слова `cfg`: поколение, отпечаток, разделы, которые у сервера есть."""
    def sec(name: SectionName) -> object:
        return sections.get(name)
    built = doc.Doc(gen=int(gen), hash=digest, server=_as(ServerSec, sec("server")), env=_env_of(sec("env")),
                    link=_as(LinkConf, sec("link")), mail=_as(MailSec, sec("mail")), admin=_admin_of(sec("admin")),
                    bot=_as(BotSec, sec("bot")), uplink=_as(UplinkConf, sec("uplink")),
                    reserve=_as(ReserveSection, sec("reserve")), quorum=_as(QuorumSection, sec("quorum")))
    return dict(doc.build(built))


def uplink_fp(up: UplinkConf | None) -> str:
    """Отпечаток пары ключей аплинка для сверки глазами (как в карточке); не разобрать — пусто."""
    if up is None:
        return ""
    try:
        conf = wgconf.parse(up.conf)
        return prints.key_fp(pubkey_of(conf.get("Interface", "PrivateKey")), conf.get("Peer", "PublicKey"))
    except (wgconf.WgConfError, ValueError):
        return ""


def _as(kind: type[T], value: object) -> T | None:
    return value if isinstance(value, kind) else None


def _env_of(value: object) -> Mapping[EnvKey, str] | None:
    return value if isinstance(value, Mapping) else None


def _admin_of(value: object) -> tuple[Entry, ...] | None:
    return value if isinstance(value, tuple) else None


__all__ = ["ALLOWED_MAX", "ALLOWED_MIN_PREFIX", "KEEPALIVE_DEFAULT", "Want", "admin", "admin_ips", "body", "bot",
           "issued", "mail", "reserve", "section_prints", "server", "token_mark", "uplink_fp", "want"]
