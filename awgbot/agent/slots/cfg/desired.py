"""desired.py — желаемый документ конфигурации слота: разделы, их отпечатки, отпечаток документа.

Сервер — источник желаемого: документ каждый раз вычисляется из тех же источников (строка слота, нижние модули,
настройки), второй схемы нет — расходиться ей не с чем. Раздел, которого у сервера нет, не едет:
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
- `server` — имя сервера; `admin` — описатель администратора;
- `mail` — ящик сервера либо явное «ящика нет»; ящик не прочитан — раздела нет («не знаю» — не «нет»);
- `watch` — настройки наблюдения шлюза: действующие значения настроек сервера (`WATCH_FROM`; период замера — опрос
  сервера, громкость тревоги линка — громкость тревоги простоя), аварии на e-mail — «включены и ящик есть»
  (`notify.mail.fallback_on`: ключ без ящика шлюз не примет и отвергнет раздел целиком) и пояс показа сервера; хоть
  одно не прочитано — раздела нет. Порог «линк жив» шлюза (`app.gateway.handshake_max_age`) — рабочее правило шлюза, не порог тревоги:
  от простоя сервера он не наследуется и не едет;
- `bot` — токен, введённый на сервере и отмеченный (токен из секретов без отметки мог устареть).
"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Final, Mapping, Sequence, TypeVar

from awgbot.agent.access.model import DeviceId
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots._ctx import Ctx, main_subnet
from awgbot.agent.slots.model import CHANNEL_PORT, SlotId, Unbuilt
from awgbot.agent.slots.store import SlotRow
from awgbot.agent.wire import ident
from awgbot.agent.wire.gwchan import check, check_conf, doc, prints, wgconf
from awgbot.agent.wire.gwchan.doc import (BotSec, EnvKey, LinkConf, MailNone, MailSec, SectionName, ServerSec,
                                          UplinkConf, WatchPut)
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.reasons import CfgWhy
from awgbot.agent.wire.ident import Entry
from awgbot.agent.wire.keys import pubkey_of
from awgbot.common.allowedips import ALLOWED_MAX, entry_fits
from awgbot.common.clock import load as zone_of
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.slots")

KEEPALIVE_DEFAULT: Final = "25-35"
_NAME: Final = re.compile(r"[A-Za-z0-9._-]{1,64}")
_KEEPALIVE: Final = re.compile(r"\d{1,5}(-\d{1,5})?")
_ENV_WIDE: Final = frozenset({"peer_net_public", "peer_net_host", "peer_net_overlap", "lan_subnets"})
# раздел `watch`: ключ настройки шлюза → ключ настройки сервера, чьё действующее значение едет. Пояс показа
# (`app.timezone`) — не ключом: пустой ключ сервера значит «пояс хоста сервера», и шлюзу едет имя действующего пояса;
# аварии на e-mail — не ключом: включённые без ящика (ящик сняли, ключ остался) шлюз не примет
WATCH_ZONE: Final = "app.timezone"
WATCH_FALLBACK: Final = "notifications.email_fallback"
WATCH_FROM: Final[Mapping[str, str]] = {
    "app.gateway.monitor_minutes": "app.scheduler.monitor_minutes",
    "app.monitoring.alert_streak": "app.monitoring.alert_streak",
    "app.gateway.link_alert_loud": "app.monitoring.service_failure_alert_loud",
    "resource_alerts.enabled": "resource_alerts.enabled",
    "resource_alerts.thresholds_percent.cpu": "resource_alerts.thresholds_percent.cpu",
    "resource_alerts.thresholds_percent.ram": "resource_alerts.thresholds_percent.ram",
    "resource_alerts.thresholds_percent.disk": "resource_alerts.thresholds_percent.disk",
    "app.gateway.temp_alert_c": "app.gateway.temp_alert_c",
}
T = TypeVar("T")


@dataclass
class Want:
    """Желаемое слота: разделы (нет — нет ключа), отпечатки по `doc.SECTIONS` (пусто — нет), отпечаток документа,
    причины «не собрано» (ключ есть — причину писать; `None` — снять)."""
    sections: dict[SectionName, object] = field(default_factory=dict)
    prints: dict[SectionName, str] = field(default_factory=dict)
    digest: str = ""
    errs: dict[str, Unbuilt | None] = field(default_factory=dict)


# ── источники ────────────────────────────────────────────────────────────────
def admin_ips(ctx: Ctx) -> list[str]:
    """Адреса устройств администратора — без повторов, по возрастанию строкой (не по порядку записи)."""
    return sorted({str(a) for a in ctx.devices.admin_addresses()})


def _client_subnet(ctx: Ctx) -> str:
    return main_subnet(ctx) or ""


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
    """Правило `AllowedIPs` линка — пределы белого списка поставки шлюза (`common.allowedips`): подсеть соседа шире
    или записей больше — конфиг линка не собирается, причина — в карточке."""
    if len(entries) > ALLOWED_MAX:
        return "link_allowed_ips"
    for tok in entries:
        try:
            net = ipaddress.IPv4Network(tok, strict=True)
        except ValueError:
            return "link_allowed_ips"
        if not entry_fits(net):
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


def mail(ctx: Ctx) -> MailSec | MailNone | None:
    """Раздел `mail`: ящик сервера; не настроен — «ящика нет» (шлюз снимет свой); не прочитан — раздела нет:
    «не знаю» не снимает ящик шлюза."""
    try:
        got = ctx.mail.secret()
    except Exception as e:                                # noqa: BLE001 — ящик не прочитан: раздела нет
        if ctx.live.tell_once(f"cfg_mail:{type(e).__name__}"):
            log.warning("slots: ящик сервера не прочитан — почта шлюзам не едет: %s", e)
        return None
    if got is None:
        return doc.NO_MAIL
    return MailSec(login=str(got.login), password=str(got.password), imap_host=str(got.imap_host),
                   imap_port=int(got.imap_port), smtp_host=str(got.smtp_host), smtp_port=int(got.smtp_port))


def watch(ctx: Ctx) -> WatchPut | None:
    """Раздел `watch` — значения сервера по `WATCH_FROM`, аварии на e-mail — `notify.mail.fallback_on()` и пояс показа
    (имя пояса, которого нет в базе поясов, — пусто: шлюз считает в поясе своего хоста). Хоть одно значение не прочитано или раздел не прошёл бы проверку
    шлюза — раздела нет: своё на шлюзе не трогается."""
    try:
        held = {h.key: json.loads(h.value) for h in ctx.settings.values(list(WATCH_FROM.values()))}
        zone = str(ctx.settings.zone().name)
        fallback = bool(ctx.mail.fallback_on())
    except Exception as e:                                # noqa: BLE001 — настройки не прочитаны: раздела нет
        if ctx.live.tell_once(f"cfg_watch:{type(e).__name__}"):
            log.warning("slots: настройки наблюдения шлюзам не едут — не прочитаны: %s", e)
        return None
    raw: dict[str, Json] = {WATCH_ZONE: zone if zone_of(zone) is not None else "", WATCH_FALLBACK: fallback}
    for key, src in WATCH_FROM.items():
        if src not in held:
            if ctx.live.tell_once(f"cfg_watch_missing:{src}"):
                log.warning("slots: настройки наблюдения шлюзам не едут — нет значения %s", src)
            return None
        raw[key] = held[src]
    try:
        return check.check_watch(raw)
    except check.CfgRefused as e:
        if ctx.live.tell_once(f"cfg_watch_refused:{e.code}:{e.key}"):
            log.warning("slots: настройки наблюдения шлюзам не едут: %s %s", e.code, e.key)
        return None


def bot(ctx: Ctx, slot: int) -> BotSec | None:
    """Раздел `bot` — токен, введённый на сервере и отмеченный; нет токена или отметки — раздела нет: бот шлюза
    не трогается."""
    # правило отметки «введён» — у части бота: копия здесь разошлась бы с карточкой молча
    token = ctx.parts.bot.pushed(SlotId(int(slot)))
    if token is None:
        return None
    try:
        return check.check_bot({"p": doc.BOT_PROVIDER, "token": token.strip()})
    except check.CfgRefused as e:
        log.warning("slots: документ слота %s — токен бота не едет: %s", slot, e.code)
        return None


# ── документ целиком ─────────────────────────────────────────────────────────
def section_prints(sections: Mapping[SectionName, object]) -> dict[SectionName, str]:
    """Отпечатки разделов по `doc.SECTIONS`."""
    out: dict[SectionName, str] = {}
    for name in doc.SECTIONS:
        sec = sections.get(name)
        if sec is None:
            out[name] = ""
        elif name == "env":
            assert isinstance(sec, Mapping)
            out[name] = prints.env_print(sec)
        elif name == "watch":
            assert isinstance(sec, Mapping)
            out[name] = prints.watch_print(sec)
        elif isinstance(sec, LinkConf):
            out[name] = prints.link_print(sec.conf)
        elif isinstance(sec, UplinkConf):
            out[name] = prints.uplink_print(sec)
        elif isinstance(sec, (MailSec, MailNone)):
            out[name] = prints.mail_print(sec)
        elif isinstance(sec, BotSec):
            out[name] = prints.bot_print(sec)
        elif isinstance(sec, ServerSec):
            out[name] = prints.server_print(sec.name)
        elif name == "admin":
            assert isinstance(sec, tuple)
            out[name] = prints.admin_print(sec)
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
    secs: dict[SectionName, object | None] = {
        "server": server(ctx), "env": env, "link": link, "mail": mail(ctx), "watch": watch(ctx), "admin": admin(ctx),
        "bot": bot(ctx, row.id), "uplink": up}
    out.sections = {k: v for k, v in secs.items() if v is not None}
    out.prints = section_prints(out.sections)
    out.digest = prints.doc_print(out.prints)
    return out


def body(gen: int, digest: str, sections: Mapping[SectionName, object]) -> dict[str, Json]:
    """Тело слова `cfg`: поколение, отпечаток, разделы, которые у сервера есть."""
    def sec(name: SectionName) -> object:
        return sections.get(name)
    got_mail = sec("mail")
    built = doc.Doc(gen=int(gen), hash=digest, server=_as(ServerSec, sec("server")), env=_env_of(sec("env")),
                    link=_as(LinkConf, sec("link")),
                    mail=got_mail if isinstance(got_mail, (MailSec, MailNone)) else None,
                    watch=_watch_of(sec("watch")), admin=_admin_of(sec("admin")),
                    bot=_as(BotSec, sec("bot")), uplink=_as(UplinkConf, sec("uplink")))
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


def _watch_of(value: object) -> WatchPut | None:
    return value if isinstance(value, Mapping) else None


def _admin_of(value: object) -> tuple[Entry, ...] | None:
    return value if isinstance(value, tuple) else None


__all__ = ["KEEPALIVE_DEFAULT", "WATCH_FALLBACK", "WATCH_FROM", "WATCH_ZONE", "Want", "admin", "admin_ips", "body", "bot",
           "issued", "mail", "section_prints", "server", "uplink_fp", "want", "watch"]
