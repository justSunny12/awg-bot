"""_desired.py — документ конфигурации слота: желаемое по разделам и их отпечатки.

Сервер — источник желаемого: документ каждый раз вычисляется из тех же
источников, из которых собирается файл первого применения. Второй схемы
нет — расходиться ей не с чем.
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Callable

from awgbot.agent.slots.chan._ports import Gw
from awgbot.agent.slots.chan.live import CFG_ENV_ERR, CFG_LINK_ERR, CFG_UPLINK_ERR, key, log
from awgbot.agent.slots import _srvep
from awgbot.common import idwire, srvaddr, wgconf
from awgbot.common.gwchan import gwcfg, id1

if TYPE_CHECKING:
    from awgbot.agent.slots.chan.ops import Chan

Rec = dict[str, Any]

_NAME_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")


def names(c: "Chan", slot_id: int) -> tuple[str, ...]:
    """Перечень разделов документа слота — по форме, которой говорит его шлюз:
    назвал возможность новой формы — её перечень (`admin` и `bot` вместо
    `token`), нет — прежний, и документ прежний байт в байт."""
    return id1.SECTIONS if id1.CAP in c.p.hooks.agent_caps(slot_id) else gwcfg.SECTIONS


def env(c: "Chan", gw: Gw) -> Rec:
    """Раздел env — в именах документа."""
    lan = c.p.slots.lan_env(gw)
    return {"CLIENT_SUBNET": str(c.p.site.subnet_cidr() or ""),
            "ADMIN_IPS": " ".join(c.p.slots.ssh_allow()),
            "LAN_MODE": lan["LAN_MODE"],
            "LAN_SUBNETS": lan["LAN_SUBNETS"],
            "RESOLVER": lan["RESOLVER"],
            "PEER_LAN_NETS": lan["PEER_LAN_NETS"],
            "LINK_CHANNEL_PORT": str(c.p.host.channel_port())}


def link_conf(c: "Chan", gw: Gw, got_env: Rec) -> str:
    """Желаемый конфиг линка шлюзовой стороны: источник `/root/gw-<линк>.conf`
    с теми же поправками, что делает сборка файла (порт Endpoint — из живого
    ListenPort, хост — собственный адрес (network.self_host, иначе
    server_host), AllowedIPs — по правилу документа,
    PersistentKeepalive — из настроек пользователей). Текст канонический, со
    штампом контракта. Не собрался (нет источника, правило AllowedIPs не
    пропускает подсеть соседа) — пусто, причина — в ошибке конфига линка."""
    try:
        conf = wgconf.parse(c.p.host.link_source(gw.link_if))
        conf.comments = []                      # источник начинается с пояснений — в документ они не идут
        wgconf.check_keys(conf, "link")
    except (OSError, wgconf.WgConfError) as e:
        link_error_set(c, gw.id, f"исходный файл не прочитан: {e}")
        return ""
    # собственный адрес сервера (network.self_host), если задан: адрес для
    # пользователей при паре переезжает на резерв, линк шлюза — нет. Шлюз слота дошёл до
    # сервера по другому адресу (сервер сменил адрес, записанный ещё прежний) — адрес шлюза:
    # иначе документ вернул бы его линк на мёртвый адрес
    host = _srvep.host(c, gw.id) or c.p.host.own_host() or conf.get("Peer", "Endpoint").rpartition(":")[0]
    wgconf.set_value(conf, "Peer", "Endpoint", f"{host}:{c.p.host.live_port(gw)}")
    want = wgconf.allowed_ips_want(client_subnet=got_env["CLIENT_SUBNET"], link_cidr=gw.link_cidr,
                                   peer_nets=got_env["PEER_LAN_NETS"].split())
    wgconf.set_value(conf, "Peer", "AllowedIPs", ", ".join(want))
    ka = str(c.p.site.keepalive() or "25-35")
    if not re.fullmatch(r"\d{1,5}(-\d{1,5})?", ka):
        ka = "25-35"
    wgconf.set_value(conf, "Peer", "PersistentKeepalive", ka)
    text = wgconf.render(conf, "link", stamp=gwcfg.LINK_CONTRACT)
    try:
        # то же правило, что проверяет шлюз: желаемого, которое он заведомо
        # отвергнет, сервер не шлёт — показывает отказом в карточке
        gwcfg.check_link(text, got_env, link_cidr=gw.link_cidr)
    except gwcfg.CfgError as e:
        link_error_set(c, gw.id, str(e))
        return ""
    link_error_set(c, gw.id, "")
    return text


def link_error_set(c: "Chan", slot_id: int, text: str) -> None:
    error_set(c, CFG_LINK_ERR, slot_id, text)


def error_set(c: "Chan", name: str, slot_id: int, text: str) -> None:
    k = key(name, slot_id)
    if (c.store.get(k) or "") != text:
        c.store.put(k, text)


def link_error(c: "Chan", slot_id: int) -> str:
    return c.store.get(key(CFG_LINK_ERR, slot_id)) or ""


def uplink(c: "Chan", gw: Gw) -> Rec | None:
    """Раздел uplink (подтверждение в чате агента): конфиг устройства-шлюза
    в форме для шлюза и ключи признания; в окне переезда — двойник, прежний
    ключ отдельно (как в файле первого применения). Нет устройства или
    конфиг не собран — None."""
    if not gw.device_id:
        return None
    dev = c.p.slots.device(gw.device_id)
    if dev is None:
        return None
    twin = c.p.slots.twin(dev.id)
    target = twin or dev
    try:
        conf = c.p.slots.uplink_conf(target)
    except Exception as e:                            # noqa: BLE001 — устройство без конфига: раздела нет
        log.warning("документ конфигурации: слот %s, аплинк не собран: %s", gw.id, e)
        return None
    value = {"conf": conf, "pubkey": target.public_key, "prev_pubkey": dev.public_key if twin else ""}
    # та же проверка, что сделает агент: отказ одного раздела агент
    # считает отказом документа целиком — env, линк, почта встали бы тоже
    k = key(CFG_UPLINK_ERR, gw.id)
    try:
        c.p.host.check_uplink(value)
    except gwcfg.CfgError as e:
        if (c.store.get(k) or "") != str(e):
            c.store.put(k, str(e))
            log.warning("документ конфигурации: слот %s, аплинк не едет: %s", gw.id, e)
        return None
    if c.store.get(k):
        c.store.put(k, "")
    return value


def old_uplink(c: "Chan") -> list[tuple[str, Any, int]]:
    """Финал переезда: слоты, чей шлюз ещё не поднимал аплинк двойника
    (новый конфиг ждёт «Применить» в его чате) — после финала прежний пир
    снимется, и бот шлюза потеряет Telegram. [(имя, бот, слот)]: номер слота —
    чтобы экран решал «шлюз без бота» по слоту, а не по имени (имена слотов
    могут совпасть или смениться между вызовами)."""
    out = []
    for gw in c.p.slots.gateways():
        if not gw.device_id:
            continue
        twin = c.p.slots.twin(gw.device_id)
        if twin is not None and not twin.last_handshake:
            out.append((c.p.slots.display(gw), c.p.slots.bot_identity(gw.id), gw.id))
    return out


def token(c: "Chan", gw: Gw) -> Rec | None:
    """Раздел token — только токен, введённый аварийной кнопкой («🔧 Сервис → 🤖 Токен бота»): токен в env сервера с
    настройки мог устареть (меняли на шлюзе руками), и слать его — значит
    получить вечный отказ «Telegram не принял». Значение не прошло ту же проверку, что
    сделает агент, — раздела нет (отказ одного раздела агент считает
    отказом всего документа)."""
    got = c.p.slots.bot_token(gw.id)
    if not got or not c.p.slots.token_pushed(gw.id, got):
        return None                                   # не вводили кнопкой — env с настройки мог устареть
    try:
        checked: Rec = gwcfg.check_token({"value": got})
        return checked
    except gwcfg.CfgError as e:
        log.warning("документ конфигурации: слот %s, токен не едет: %s", gw.id, e)
        return None


def bot(c: "Chan", gw: Gw) -> Rec | None:
    """Раздел bot новой формы — только решение администратора: «без бота» или
    токен, введённый кнопкой (то же правило, что у раздела token). Решения
    нет — раздела нет: бот шлюза не трогается."""
    if c.p.slots.bot_off(gw.id):
        return {"p": ""}
    got = token(c, gw)
    if got is None:
        return None
    try:
        return id1.check_bot({"p": idwire.PROVIDER, "token": got["value"]})
    except gwcfg.CfgError as e:
        log.warning("документ конфигурации: слот %s, бот не едет: %s", gw.id, e)
        return None


def admin(c: "Chan", gw: Gw) -> list[Rec] | None:
    """Раздел admin новой формы — описатель администратора сервера: его привязки,
    как их называет идентичность, основная первой, не больше предела описателя. Привязок нет —
    пустой описатель (шлюз спросит человека); администратора ещё нет или сборка
    без идентичности — раздела нет."""
    if c.p.identity is None:
        return None
    got = c.p.identity.admin_descriptor()
    if got is None:
        return None
    try:
        return id1.check_admin(list(got)[:idwire.MAX])
    except gwcfg.CfgError as e:
        log.warning("документ конфигурации: слот %s, описатель администратора не едет: %s", gw.id, e)
        return None


def mail(c: "Chan") -> Rec | None:
    acc = c.p.mail.account()
    if acc is None:
        return None
    return {"login": acc.login, "password": acc.password, "imap_host": acc.imap_host,
            "imap_port": acc.imap_port, "smtp_host": acc.smtp_host, "smtp_port": acc.smtp_port}


def server(c: "Chan") -> Rec | None:
    return server_named(c.p.host.hostname)


def server_named(hostname: Callable[[], str]) -> Rec | None:
    """Раздел server по имени хоста; имя не узнать (`OSError`) или оно не годится — None."""
    try:
        name = hostname().strip()
    except OSError:
        name = ""
    m = _NAME_RE.match(name)
    return {"name": m.group(0)} if m else None


def desired(c: "Chan", gw: Gw) -> Rec:
    """Разделы документа слота: None — у сервера раздела нет (своё на шлюзе
    не трогается). Раздел env не прошёл ту же проверку, что делает шлюз, — документа нет
    вовсе (без env агент отверг бы его целиком), причина — в карточке."""
    form = names(c, gw.id)
    got_env = c.p.hooks.env(gw)
    try:
        gwcfg.check_env(got_env)
    except gwcfg.CfgError as e:
        error_set(c, CFG_ENV_ERR, gw.id, str(e))
        return {name: None for name in form}
    error_set(c, CFG_ENV_ERR, gw.id, "")
    link = c.p.hooks.link_conf(gw, got_env)
    # бот шлюза: прежней форме — раздел token, новой — admin и bot
    own = {"admin": admin(c, gw), "bot": bot(c, gw)} if "bot" in form else {"token": token(c, gw)}
    return {"env": got_env, "link": {"conf": link} if link else None, "uplink": uplink(c, gw),
            "mail": c.p.hooks.mail(), **own,
            "server": c.cfg.server(), "reserve": reserve_safe(c, gw),
            "quorum": quorum_safe(c, gw)}


def quorum_safe(c: "Chan", gw: Gw) -> Rec | None:
    """Раздел `quorum` — у сервера с парой и шлюза в составе линии. Зонд шлюза к серверу (`h`)
    стучится туда же, куда его линк: адрес, по которому шлюз слота дошёл до сервера, — и в его
    `Endpoint`; зонд к клону (`r`) смотрит на второй сервер и не трогается."""
    if not c.p.hooks.has("gwcfg_quorum"):
        return None
    try:
        sec = c.p.reserve.quorum(gw)
    except Exception as e:                            # noqa: BLE001
        log.warning("документ конфигурации: слот %s, раздел quorum не собрался: %s", gw.id, e)
        return None
    if not sec:
        return sec
    ip, probes = _srvep.host(c, gw.id), sec.get("probes")
    if not ip or not isinstance(probes, dict) or not probes.get("h"):
        return sec
    return {**sec, "probes": {**probes, "h": srvaddr.with_host(str(probes["h"]), ip)}}


def reserve_safe(c: "Chan", gw: Gw) -> Rec | None:
    """Раздел `reserve` — у сервера с парой и стороной зоны для слота."""
    if not c.p.hooks.has("gwcfg_reserve"):
        return None
    try:
        return c.p.reserve.section(gw)
    except Exception as e:                            # noqa: BLE001
        log.warning("документ конфигурации: слот %s, раздел reserve не собрался: %s", gw.id, e)
        return None


def prints(sections: Rec, form: tuple[str, ...] = gwcfg.SECTIONS) -> Rec:
    """Отпечатки разделов желаемого — пусто у отсутствующего раздела. `form` —
    перечень разделов формы канала."""
    out = {}
    for name in form:
        sec = sections.get(name)
        if sec is None:
            out[name] = ""
        elif name == "env":
            out[name] = gwcfg.env_print(sec)
        elif name == "link":
            out[name] = gwcfg.link_print(sec.get("conf", ""))
        elif name == "uplink":
            out[name] = gwcfg.uplink_print(sec.get("conf", ""), sec.get("pubkey", ""), sec.get("prev_pubkey", ""))
        elif name == "mail":
            out[name] = gwcfg.mail_print(sec)
        elif name == "token":
            out[name] = gwcfg.token_print(sec.get("value", ""))
        elif name == "bot":
            out[name] = id1.bot_print(sec)
        elif name == "admin":
            out[name] = id1.admin_print(sec)
        elif name == "server":
            out[name] = gwcfg.server_print(sec.get("name", ""))
        elif name == "reserve":
            out[name] = gwcfg.reserve_print(sec)
        elif name == "quorum":
            out[name] = gwcfg.quorum_print(sec)
    return out
