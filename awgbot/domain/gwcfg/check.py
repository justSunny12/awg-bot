"""check.py — проверки значений документа по разделам, которые не уходят в common.

Проверки, которым хватает стандартной библиотеки (env, почта, токен, имя
сервера, конфиг линка, окружение проверки в сопряжении, ключи для
переключения), переехали в `awgbot/common/gwchan/gwcfg/check.py`; здесь те же
объекты под прежними именами. Остаются здесь проверки, которые выводят
открытый ключ из закрытого (`wgconf.pubkey_of` — сторонняя криптобиблиотека,
в common её нет) или сверяют адреса с блоком зондов кворума (util/probenet), и
проверка документа целиком, которая их зовёт."""
from __future__ import annotations

import re

from awgbot.common.gwchan.gwcfg.check import (check_env, check_link, check_mail, check_server, check_token,
                                              join_link_env, merge_link_keys)
from awgbot.common.gwchan.gwcfg.check import (_HOST_RE, _MAX_ADMIN_IPS, _MAX_SUBNETS,  # noqa: F401
                                              _NAME_RE, _PRIVATE, _TOKEN_RE, _net4, _port, _private)
from awgbot.common.gwchan import id1
from awgbot.util import wgconf
from awgbot.util.wgconf import norm

from .doc import CfgError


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
    if "admin" in sections:
        out["admin"] = id1.check_admin(sections["admin"])
    if "bot" in sections:
        out["bot"] = id1.check_bot(sections["bot"])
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


__all__ = ["check_doc", "check_env", "check_link", "check_link_rekey", "check_mail", "check_quorum",
           "check_reserve", "check_server", "check_token", "check_uplink", "join_link_env", "merge_link_keys"]
