"""check.py — проверки значений документа по разделам; конфиги WireGuard — через util/wgconf."""
from __future__ import annotations

import ipaddress
import re

from awgbot.util import wgconf
from awgbot.util.nets import is_ipv4
from awgbot.util.wgconf import norm

from .doc import CfgError, ENV_KEYS, ENV_REQUIRED

_MAX_ADMIN_IPS = 64
_MAX_SUBNETS = 64
# `\Z`, а не `$` (тот пропускает перевод строки в конце); `[0-9]`, а не `\d`
_HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}\Z")
_TOKEN_RE = re.compile(r"^[0-9]{5,}:[A-Za-z0-9_-]{20,}\Z")
_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}\Z")
_PRIVATE = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def _net4(tok: str, *, strict: bool = True):
    try:
        net = ipaddress.ip_network(tok, strict=strict)
    except ValueError:
        return None
    return net if net.version == 4 and "/" in tok else None


def _private(net) -> bool:
    return any(net.subnet_of(p) for p in _PRIVATE)


def _port(val, what: str) -> int:
    try:
        port = int(val)
    except (TypeError, ValueError):
        raise CfgError(f"{what}: порт — не число") from None
    if not 1 <= port <= 65535:
        raise CfgError(f"{what}: порт вне 1–65535")
    return port


# ── env ──────────────────────────────────────────────────────────────────────

def check_env(env: dict) -> dict:
    """Проверить раздел env по типу каждого значения; вернуть нормализованный
    словарь всех ключей. Отсутствует обязательный ключ или не прошло одно
    значение — CfgError: половина новых настроек хуже старых целиком."""
    if not isinstance(env, dict):
        raise CfgError("env — не словарь")
    out: dict[str, str] = {}
    for key in ENV_KEYS:
        if key not in env:
            if key in ENV_REQUIRED:
                raise CfgError(f"в env нет {key}")
            continue
        val = norm(env[key])
        toks = val.split()
        if len(toks) > _MAX_SUBNETS:
            raise CfgError(f"{key}: слишком много значений")
        if key == "CLIENT_SUBNET":
            net = _net4(val)
            if net is None or not _private(net) or not 16 <= net.prefixlen <= 28:
                raise CfgError("CLIENT_SUBNET: нужна частная IPv4-подсеть с префиксом /16–/28")
        elif key == "ADMIN_IPS":
            if len(toks) > _MAX_ADMIN_IPS or not all(is_ipv4(t) for t in toks):
                raise CfgError("ADMIN_IPS: только IPv4-адреса, не больше 64")
        elif key == "LAN_MODE":
            if val not in ("0", "1"):
                raise CfgError("LAN_MODE: только 0 или 1")
        elif key == "RESOLVER":
            if val and not is_ipv4(val):
                raise CfgError("RESOLVER: не IPv4-адрес")
        elif key == "LAN_SUBNETS":
            if not all(_net4(t, strict=False) for t in toks):
                raise CfgError("LAN_SUBNETS: не подсети IPv4")
        elif key == "PEER_LAN_NETS":
            nets = []
            for t in toks:
                net = _net4(t)
                if net is None or not _private(net):
                    raise CfgError(f"PEER_LAN_NETS: {t} — не частная IPv4-подсеть")
                # шире /16 юнит ещё принимает (подсети, заведённые до 3.3.0): такую подсеть
                # не пропустит правило AllowedIPs конфига линка — сервер его тогда не
                # собирает и показывает причину, остальные разделы доезжают
                if net.prefixlen > 30:
                    raise CfgError(f"PEER_LAN_NETS: {t} — не подсеть")
                if any(net.overlaps(o) for o in nets):
                    raise CfgError(f"PEER_LAN_NETS: {t} пересекается с другой подсетью")
                nets.append(net)
        elif key == "LINK_CHANNEL_PORT":
            _port(val, "LINK_CHANNEL_PORT")
        out[key] = val
    return out


# ── прочие разделы ───────────────────────────────────────────────────────────

def check_mail(mail: dict) -> dict:
    """Почта: логин до 254 знаков, хосты [A-Za-z0-9.-], порты 1–65535."""
    if not isinstance(mail, dict):
        raise CfgError("mail — не словарь")
    login = str(mail.get("login") or "")
    if not 1 <= len(login) <= 254 or "\n" in login:
        raise CfgError("почта: логин пуст или длиннее 254 символов")
    password = str(mail.get("password") or "")
    if not password or "\n" in password or len(password) > 512:
        raise CfgError("почта: пароль пуст")
    for host_key in ("imap_host", "smtp_host"):
        if not _HOST_RE.match(str(mail.get(host_key) or "")):
            raise CfgError(f"почта: {host_key} — недопустимое имя хоста")
    out = {"login": login, "password": password,
           "imap_host": str(mail["imap_host"]), "smtp_host": str(mail["smtp_host"]),
           "imap_port": _port(mail.get("imap_port"), "почта: imap_port"),
           "smtp_port": _port(mail.get("smtp_port"), "почта: smtp_port")}
    return out


def check_token(token: dict) -> dict:
    """Токен бота — как при вводе на ВПС."""
    if not isinstance(token, dict):
        raise CfgError("token — не словарь")
    value = norm(token.get("value"))
    if not _TOKEN_RE.match(value):
        raise CfgError("токен: не похоже на токен бота")
    return {"value": value}


def check_server(server: dict) -> dict:
    if not isinstance(server, dict):
        raise CfgError("server — не словарь")
    name = norm(server.get("name"))
    if not _NAME_RE.match(name):
        raise CfgError("имя сервера: только [A-Za-z0-9._-], до 64 символов")
    return {"name": name}


def check_link(conf_text: str, env: dict, *, link_cidr: str, address: str = "", fixed: dict | None = None,
               iface_nets=()) -> wgconf.Conf:
    """Конфиг линка из документа: белый список ключей, ровно один [Peer],
    только штамп в комментариях, Address — тот же адрес в той же /30, ключи,
    PSK и обфускация — те же, что стоят (другие меняются только переходом),
    AllowedIPs — по строгому правилу из того же документа. env — уже
    проверенный раздел env. Возвращает разобранный конфиг."""
    try:
        conf = wgconf.parse(conf_text)
        wgconf.check_keys(conf, "link")
    except wgconf.WgConfError as e:
        raise CfgError(f"конфиг линка: {e}") from None
    addr = conf.get("Interface", "Address")
    try:
        iface = ipaddress.ip_interface(addr)
    except ValueError:
        raise CfgError("конфиг линка: Address — не адрес") from None
    want_net = _net4(link_cidr)
    if want_net is None or iface.network != want_net or iface.ip in (want_net.network_address, want_net.broadcast_address):
        raise CfgError(f"конфиг линка: Address {addr} не в /30 линка {link_cidr}")
    if address and str(iface) != str(ipaddress.ip_interface(address)):
        raise CfgError("конфиг линка: Address другой — адрес линка каналом не меняется")
    for section, key in (("Interface", "PrivateKey"), ("Peer", "PublicKey"), ("Peer", "PresharedKey"),
                         *(("Interface", k) for k in ("Jc", "Jmin", "Jmax", "S1", "S2", "S3", "S4",
                                                     "H1", "H2", "H3", "H4", "I1", "I2", "I3", "I4", "I5"))):
        # в обе стороны: ключ, которого нет в стоящем конфиге, документ добавить не вправе
        if fixed is not None and norm(conf.get(section, key)) != norm(fixed.get(key, "")):
            raise CfgError("конфиг линка: ключи, PSK и обфускация меняются только переходом ключей")
    if not conf.get("Peer", "Endpoint"):
        raise CfgError("конфиг линка: нет Endpoint")
    host, _, port = conf.get("Peer", "Endpoint").rpartition(":")
    if not host or not _HOST_RE.match(host.strip("[]")):
        raise CfgError("конфиг линка: Endpoint — недопустимый хост")
    _port(port, "конфиг линка: Endpoint")
    ka = norm(conf.get("Peer", "PersistentKeepalive"))
    if ka and not re.fullmatch(r"\d{1,5}(-\d{1,5})?", ka):
        raise CfgError("конфиг линка: PersistentKeepalive — число или диапазон")
    try:
        allowed = wgconf.check_allowed_ips(conf.get("Peer", "AllowedIPs"),
                                           client_subnet=env.get("CLIENT_SUBNET", ""), link_cidr=link_cidr,
                                           peer_nets=norm(env.get("PEER_LAN_NETS")).split(),
                                           resolver=norm(env.get("RESOLVER")),
                                           lan_subnets=norm(env.get("LAN_SUBNETS")).split(), iface_nets=iface_nets)
    except wgconf.WgConfError as e:
        raise CfgError(f"конфиг линка: {e}") from None
    wgconf.set_value(conf, "Peer", "AllowedIPs", ", ".join(allowed))   # на диск — в нормализованном виде
    return conf


def check_uplink(uplink: dict) -> wgconf.Conf:
    """Конфиг аплинка: белый список, Table = off, ключи признания — base64 32 байт."""
    if not isinstance(uplink, dict):
        raise CfgError("uplink — не словарь")
    try:
        conf = wgconf.parse(str(uplink.get("conf") or ""))
        wgconf.check_keys(conf, "uplink")
    except wgconf.WgConfError as e:
        raise CfgError(f"конфиг аплинка: {e}") from None
    if norm(conf.get("Interface", "Table")) != "off":       # ровно как сверяет скрипт обвязки
        raise CfgError("конфиг аплинка: нужен Table = off")
    if not wgconf.is_pubkey(uplink.get("pubkey")):
        raise CfgError("конфиг аплинка: pubkey не похож на ключ")
    if wgconf.pubkey_of(conf.get("Interface", "PrivateKey")) != uplink.get("pubkey"):
        # конфиг другого устройства шлюзом не станет: обвязка признаёт аплинк по ключу
        raise CfgError("конфиг аплинка: ключ устройства не совпадает с pubkey")
    if uplink.get("prev_pubkey") and not wgconf.is_pubkey(uplink.get("prev_pubkey")):
        raise CfgError("конфиг аплинка: prev_pubkey не похож на ключ")
    return conf


def check_doc(parsed: dict, *, link_cidr: str, address: str = "", fixed: dict | None = None,
              iface_nets=()) -> dict:
    """Проверить разобранный документ целиком до первого действия. Возвращает
    {раздел: проверенное значение}; не прошло одно — CfgError, шлюз не тронут.
    Раздел env обязателен; остальные — какие приехали."""
    sections = parsed.get("sections") or {}
    if "env" not in sections:
        raise CfgError("в документе нет раздела env")
    out: dict = {"env": check_env(sections["env"])}
    if "link" in sections:
        out["link"] = check_link(sections["link"].get("conf", ""), out["env"], link_cidr=link_cidr,
                                 address=address, fixed=fixed, iface_nets=iface_nets)
    if "server" in sections:
        out["server"] = check_server(sections["server"])
    if "mail" in sections:
        out["mail"] = check_mail(sections["mail"])
    if "token" in sections:
        out["token"] = check_token(sections["token"])
    if "uplink" in sections:
        out["uplink"] = check_uplink(sections["uplink"])
    if "reserve" in sections:
        out["reserve"] = check_reserve(sections["reserve"])
    if "quorum" in sections:
        out["quorum"] = check_quorum(sections["quorum"])
    return out


_HEX32_RE = re.compile(r"^[0-9a-f]{32}\Z")
_HEX16_RE = re.compile(r"^[0-9a-f]{16}\Z")


def check_reserve(sec: dict) -> dict:
    """Раздел reserve: конфиг линка к резерву (белый список rsvlink, Table = off,
    Endpoint есть), состояние пересылки idle|away с номером переезда, адрес основы;
    точка ключа кворума — в разделе quorum."""
    if not isinstance(sec, dict):
        raise CfgError("reserve — не словарь")
    link = sec.get("link") or {}
    try:
        conf = wgconf.parse(str(link.get("conf") or ""))
        wgconf.check_keys(conf, "rsvlink")
    except wgconf.WgConfError as e:
        raise CfgError(f"конфиг линка к резерву: {e}") from None
    if norm(conf.get("Interface", "Table")) != "off":
        raise CfgError("конфиг линка к резерву: нужен Table = off")
    if not norm(conf.get("Peer", "Endpoint")):
        raise CfgError("конфиг линка к резерву: нет Endpoint")
    if not wgconf.pubkey_of(conf.get("Interface", "PrivateKey")) or not wgconf.is_pubkey(conf.get("Peer", "PublicKey")):
        raise CfgError("конфиг линка к резерву: ключи не разобрались")
    state = norm(sec.get("state")) or "idle"
    if state not in ("idle", "away"):
        raise CfgError(f"состояние резерва {state!r} неизвестно")
    host = norm(sec.get("self"))
    if host and not _HOST_RE.match(host):
        raise CfgError("адрес основы не похож на адрес")
    return {"conf": conf, "conf_text": wgconf.render(conf, "rsvlink"),
            "state": state, "move": int(sec.get("move") or 0), "self": host, "name": str(sec.get("name") or "")[:64],
            "peer_name": str(sec.get("peer_name") or "")[:64],   # имя второго сервера — для панели и уведомлений агента
            "slot": int(sec.get("slot") or 0), "record": norm(sec.get("record"))[:253], "peer_host": norm(sec.get("peer_host"))[:253],
            "chan": int(sec.get("chan") or 0) if 0 <= int(sec.get("chan") or 0) <= 65535 else 0,
            "tg": bool(sec.get("tg"))}                        # выход агента в Telegram через awgrsv при мёртвом аплинке


_TIMING_KEYS = ("probe_seconds", "no_seconds", "yes_window_seconds", "down_seconds", "up_seconds",
                "unfence_seconds", "ask_repeat_seconds", "grace_seconds", "pause_seconds", "tie_clear_seconds",
                "pledge_minutes", "tie_minutes", "rf_block_minutes")    # цифры кворума лидера — голосующим (Timing.to_settings)


def check_quorum(sec: dict) -> dict:
    """Раздел quorum: линия a|b, поколение и порог, состав узлами (a, b, a1…), порт
    ответчика, конфиги зондов (белый список rsvlink без Table, один Peer, /32
    ответчика в блоке util/probenet), точка ключа кворума (2…254, 16 байт hex)."""
    from awgbot.util import probenet
    if not isinstance(sec, dict):
        raise CfgError("quorum — не словарь")
    l = norm(sec.get("l"))
    if l not in ("a", "b"):
        raise CfgError("quorum: линия — a или b")
    members = [str(m) for m in (sec.get("members") or [])]
    if not members or any(not re.fullmatch(r"[ab]([1-9][0-9]?)?", m) for m in members):
        raise CfgError("quorum: состав не того вида")
    probes = {}
    for key, conf_text in (sec.get("probes") or {}).items():
        if key not in ("h", "r"):
            continue
        try:
            conf = wgconf.parse(str(conf_text or ""))
            wgconf.check_keys(conf, "rsvlink")
        except wgconf.WgConfError as e:
            raise CfgError(f"конфиг зонда {key}: {e}") from None
        allowed = norm(conf.get("Peer", "AllowedIPs"))
        addr = norm(conf.get("Interface", "Address"))
        if "," in allowed or not allowed.endswith("/32") or not probenet.is_probe(allowed) or not probenet.is_probe(addr):
            raise CfgError(f"конфиг зонда {key}: адреса не из блока зондов")
        if not norm(conf.get("Peer", "Endpoint")):
            raise CfgError(f"конфиг зонда {key}: нет Endpoint")
        if norm(conf.get("Interface", "Table")):
            raise CfgError(f"конфиг зонда {key}: Table не нужен")
        probes[key] = wgconf.render(conf, "rsvlink")
    if "h" not in probes:
        raise CfgError("quorum: нет конфига зонда к серверу")
    point = sec.get("point") or {}
    x, y, q_gen = int(point.get("x") or 0), str(point.get("y") or ""), int(point.get("q_gen") or 0)
    if y and (not 2 <= x <= 254 or not _HEX32_RE.match(y) or q_gen <= 0):
        raise CfgError("quorum: точка ключа кворума не того вида")
    qf = str(point.get("qf") or "")                       # отпечаток многочлена — необязательный (прежний сервер)
    if qf and not _HEX16_RE.match(qf):
        raise CfgError("quorum: отпечаток многочлена ключа кворума не того вида")
    port = int(sec.get("port") or 0)
    if port and not 1 <= port <= 65535:
        raise CfgError("quorum: порт вне 1–65535")
    timing = {}
    for key, val in (sec.get("timing") or {}).items() if isinstance(sec.get("timing"), dict) else ():
        if key in _TIMING_KEYS:
            try:
                timing[key] = int(val)
            except (TypeError, ValueError):
                raise CfgError(f"quorum: цифра {key} не число") from None
            if timing[key] < 0:
                raise CfgError(f"quorum: цифра {key} отрицательная")
    return {"l": l, "g": int(sec.get("g") or 0), "members": members, "t": int(sec.get("t") or 0), "port": port,
            "e": int(sec.get("e") or 0), "probes": probes,
            "point": {"x": x, "y": y, "q_gen": q_gen, **({"qf": qf} if qf else {})} if y else {},
            "timing": timing}


def check_link_rekey(conf_text: str, standing_text: str) -> wgconf.Conf:
    """Конфиг линка при смене ключей: белый список, только штамп в
    комментариях; Address — тот же, что стоит; ключ сервера и свой приватный
    — другие. Endpoint, AllowedIPs и keepalive не сверяются: при переключении
    шлюз берёт их из стоящего конфига (merge_link_keys) — документ мог сменить
    их, пока шлюз был не на связи, и это не повод отказывать в ключах.
    Возвращает разобранный конфиг."""
    try:
        conf = wgconf.parse(conf_text)
        wgconf.check_keys(conf, "link")
        standing = wgconf.parse(standing_text)
    except wgconf.WgConfError as e:
        raise CfgError(f"новые ключи линка: {e}") from None
    if norm(conf.get("Interface", "Address")) != norm(standing.get("Interface", "Address")):
        raise CfgError("новые ключи линка: Address другой — меняются только ключи и обфускация")
    if not wgconf.pubkey_of(conf.get("Interface", "PrivateKey")) or not wgconf.is_pubkey(conf.get("Peer", "PublicKey")):
        raise CfgError("новые ключи линка: ключи не разобрались")
    if norm(conf.get("Interface", "PrivateKey")) == norm(standing.get("Interface", "PrivateKey")):
        raise CfgError("новые ключи линка: ключ тот же — менять нечего")
    if norm(conf.get("Peer", "PublicKey")) == norm(standing.get("Peer", "PublicKey")):
        raise CfgError("новые ключи линка: ключ сервера тот же — менять нечего")
    return conf


def join_link_env(conf_text: str) -> dict:
    """Окружение проверки конфига линка у шлюза в сопряжении: юнита обвязки ещё
    нет, и подсеть пользователей и подсети соседей скрипт взял бы по умолчанию.
    Значения — из AllowedIPs самого конфига (его собрал сервер, gw_allowed_ips
    скрипта линка: подсеть пользователей первой, /30 линка, префиксы соседей);
    резолвера в AllowedIPs нет — его довезёт документ (join-3). Конфиг по
    токену (только /30) — {"LINK_CHECK_KIND": "join"}."""
    try:
        conf = wgconf.parse(conf_text)
        link = str(ipaddress.ip_interface(norm(conf.get("Interface", "Address"))).network)
    except (wgconf.WgConfError, ValueError):
        return {}
    entries = [e.strip() for e in str(conf.get("Peer", "AllowedIPs") or "").split(",") if e.strip()]
    others = [e for e in entries if e != link]
    if not others:
        return {"LINK_CHECK_KIND": "join"}
    return {"CLIENT_SUBNET": others[0], "PEER_LAN_NETS": " ".join(others[1:])}


def merge_link_keys(standing_text: str, new: wgconf.Conf, *, peer_from_new: bool = False) -> wgconf.Conf:
    """Конфиг для переключения: стоящий сейчас (Endpoint, AllowedIPs, keepalive
    — как их держит документ на этот момент) с ключами, PSK и обфускацией
    нового. [Interface] — из нового целиком (Address проверка сверила), в
    [Peer] — новые PublicKey и PresharedKey. Между приглашением и «Применить»
    документ мог поменять Endpoint или подсети соседей — переключение их не
    откатывает. peer_from_new — смена ключей после кода сопряжения: стоящий
    конфиг — по токену (AllowedIPs — только /30 линка, документа ещё не было),
    и [Peer] берётся из нового целиком: его собрал сервер со всеми записями."""
    try:
        standing = wgconf.parse(standing_text)
    except wgconf.WgConfError as e:
        raise CfgError(f"текущий конфиг линка: {e}") from None
    out = wgconf.Conf()
    if peer_from_new:
        out.stamp = new.stamp or standing.stamp
        out.sections.append(("Interface", list(new.section("Interface"))))
        out.sections.append(("Peer", list(new.section("Peer"))))
        return out
    out.stamp = new.stamp or standing.stamp
    out.sections.append(("Interface", list(new.section("Interface"))))
    peer = [(k, v) for k, v in standing.section("Peer") if k.lower() not in ("publickey", "presharedkey")]
    peer = [("PublicKey", new.get("Peer", "PublicKey"))] + peer
    if new.get("Peer", "PresharedKey"):
        peer.insert(1, ("PresharedKey", new.get("Peer", "PresharedKey")))
    out.sections.append(("Peer", peer))
    return out

