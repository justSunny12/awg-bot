"""check.py — проверка формы значений разделов документа и тел сопряжения: обе стороны проверяют одинаково
(сервер — до отправки, чтобы раздел, который шлюз отверг бы, не уехал; шлюз — до первого действия).

Отказ — `CfgRefused(section, code, data)`: раздел, код семейства `cfg` (`reasons.CfgWhy`) и данные к словам
(ключ, значение; без текста для человека). Проверки конфигов (линк, аплинк, смена ключей, документ целиком:
им нужен вывод открытого ключа) — `check_conf.py`.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Final, Mapping

from awgbot.agent.wire.gwchan.doc import (ADAPTERS_MAX, BOT_PROVIDER, ENV_KEYS, NO_MAIL, WATCH_KEYS, BotSec, EnvKey,
                                          EnvPut, MailNone, MailSec, ServerSec, WatchPut, watch_value)
from awgbot.agent.wire.gwchan.forms import PRIVATE_RANGES
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.reasons import CfgWhy
from awgbot.agent.wire.ident import Entry, IdWireError, check_descriptor
from awgbot.proto.types import bot_token

ADMIN_IPS_MAX: Final = 64
SUBNETS_MAX: Final = 64
NAME_RE: Final = r"[A-Za-z0-9._-]{1,64}"
HANDLE_RE: Final = r"[A-Za-z0-9_]{1,32}"
_ABOUT: Final = ("key", "net", "value", "field", "why", "kind")      # поля данных «о чём» по старшинству


class CfgRefused(ValueError):
    """Раздел не принят: `section` — раздел (или «join», «adapters»), `code` — код, `data` — что именно (ключ,
    подсеть) — строками для показа, без слов."""

    def __init__(self, section: str, code: CfgWhy, data: Mapping[str, str] | None = None) -> None:
        super().__init__(f"{section}: {code}")
        self.section = section
        self.code: CfgWhy = code
        self.data: Mapping[str, str] = dict(data or {})

    @property
    def key(self) -> str:
        """О чём код (ключ раздела, подсеть, значение, поле) — первое непустое из данных, не длиннее 64 знаков;
        данных нет — пусто."""
        return next((str(self.data[f])[:64] for f in _ABOUT if self.data.get(f)), "")


def check_env(raw: Json) -> EnvPut:
    """Раздел `env`: все `ENV_KEYS`; значения-списки — через пробел (как в файле обвязки шлюза), не больше
    `SUBNETS_MAX`; подсеть пользователей — частная /16…/28; адреса администратора — IPv4, не больше 64;
    `LAN_MODE` — 0 или 1; резолвер — IPv4 или пусто; подсети — IPv4; подсети соседей — частные, не уже /30, не
    пересекаются; порт канала — 1…65535."""
    if not isinstance(raw, dict):
        raise CfgRefused("env", "not_dict")
    out: dict[EnvKey, str] = {}
    for key in ENV_KEYS:
        if key not in raw:
            raise CfgRefused("env", "missing_key", {"key": key})
        val = norm(raw[key])
        toks = val.split()
        if len(toks) > SUBNETS_MAX:
            raise CfgRefused("env", "too_many", {"key": key})
        if key == "CLIENT_SUBNET":
            net = _net4(val)
            if net is None or not _private(net) or not 16 <= net.prefixlen <= 28:
                raise CfgRefused("env", "client_subnet", {"value": val[:64]})
        elif key == "ADMIN_IPS":
            if len(toks) > ADMIN_IPS_MAX or not all(_is_ipv4(t) for t in toks):
                raise CfgRefused("env", "admin_ips")
        elif key == "LAN_MODE":
            if val not in ("0", "1"):
                raise CfgRefused("env", "lan_mode")
        elif key == "RESOLVER":
            if val and not _is_ipv4(val):
                raise CfgRefused("env", "resolver", {"value": val[:64]})
        elif key == "LAN_SUBNETS":
            if not all(_net4(t, strict=False) for t in toks):
                raise CfgRefused("env", "lan_subnets")
        elif key == "PEER_LAN_NETS":
            nets: list[ipaddress.IPv4Network] = []
            for t in toks:
                net = _net4(t)
                if net is None or not _private(net):
                    raise CfgRefused("env", "peer_net_public", {"net": t[:64]})
                # шире /16 юнит ещё принимает: такую подсеть не пропустит правило AllowedIPs конфига линка — сервер
                # его тогда не собирает и показывает причину, остальные разделы доезжают
                if net.prefixlen > 30:
                    raise CfgRefused("env", "peer_net_host", {"net": t[:64]})
                if any(net.overlaps(o) for o in nets):
                    raise CfgRefused("env", "peer_net_overlap", {"net": t[:64]})
                nets.append(net)
        elif key == "LINK_CHANNEL_PORT":
            port(val, "env", "LINK_CHANNEL_PORT")
        out[key] = val
    return out


def _ctl(text: str) -> bool:
    """Управляющий знак в значении (перевод строки, возврат каретки, нулевой байт и прочие до пробела): такое
    значение ляжет строкой файла настроек и уйдёт в диалог SMTP — отказ."""
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def check_mail(raw: Json) -> MailSec | MailNone:
    """Раздел `mail`: «ящика нет» — ровно `{"none": true}` (лишнее поле — `extra_key`); ящик — логин ≤ 254,
    пароль не пуст, хосты — имена, порты 1…65535."""
    if not isinstance(raw, dict):
        raise CfgRefused("mail", "not_dict")
    if "none" in raw:
        if raw.get("none") is not True or set(raw) != {"none"}:
            raise CfgRefused("mail", "extra_key")
        return NO_MAIL
    login = raw.get("login") if isinstance(raw.get("login"), str) else ""
    assert isinstance(login, str)
    if not 1 <= len(login) <= 254 or _ctl(login):
        raise CfgRefused("mail", "mail_login")
    password = raw.get("password") if isinstance(raw.get("password"), str) else ""
    assert isinstance(password, str)
    if not password or _ctl(password) or len(password) > 512:
        raise CfgRefused("mail", "mail_password")
    hosts: dict[str, str] = {}
    for key in ("imap_host", "smtp_host"):
        val = raw.get(key)
        if not isinstance(val, str) or HOST_RE.fullmatch(val) is None:
            raise CfgRefused("mail", "mail_host", {"key": key})
        hosts[key] = val
    return MailSec(login=login, password=password, imap_host=hosts["imap_host"],
                   imap_port=port(raw.get("imap_port"), "mail", "imap_port"), smtp_host=hosts["smtp_host"],
                   smtp_port=port(raw.get("smtp_port"), "mail", "smtp_port"))


def check_watch(raw: Json) -> WatchPut:
    """Раздел `watch`: ровно `doc.WATCH_KEYS` (нет ключа — `missing_key`, лишний — `extra_key`); значение —
    тумблер, целое или строка ≤ `doc.WATCH_STR_MAX` без управляющих знаков (`watch_value`). Пределы ключа —
    у объявления настройки на шлюзе: их судит запись."""
    if not isinstance(raw, dict):
        raise CfgRefused("watch", "not_dict")
    extra = sorted(str(k) for k in raw if k not in WATCH_KEYS)
    if extra:
        raise CfgRefused("watch", "extra_key", {"key": extra[0]})
    out: dict[str, bool | int | str] = {}
    for key in WATCH_KEYS:
        if key not in raw:
            raise CfgRefused("watch", "missing_key", {"key": key})
        val = watch_value(raw[key])
        if val is None or (isinstance(val, str) and _ctl(val)):
            raise CfgRefused("watch", "watch_value", {"key": key})
        out[key] = val
    return out


def check_bot(raw: Json) -> BotSec:
    """Раздел `bot`: `{"p": "telegram", "token": …}`; другой поставщик (и пустой) — `bot_provider`, лишнее поле —
    `extra_key`."""
    if not isinstance(raw, dict):
        raise CfgRefused("bot", "not_dict")
    provider = raw.get("p")
    if provider != BOT_PROVIDER:
        raise CfgRefused("bot", "bot_provider")
    if set(raw) != {"p", "token"}:
        raise CfgRefused("bot", "extra_key")
    token = raw.get("token")
    if not isinstance(token, str) or not bot_token(token):
        raise CfgRefused("bot", "bot_token")
    return BotSec(p=BOT_PROVIDER, token=token)


def check_admin(raw: Json) -> tuple[Entry, ...]:
    """Раздел `admin` — описатель (`wire/ident.check_descriptor`); не по форме — `admin_descriptor`."""
    try:
        return tuple(check_descriptor(raw))
    except IdWireError as e:
        raise CfgRefused("admin", "admin_descriptor", {"why": e.why}) from None


def check_server(raw: Json) -> ServerSec:
    """Раздел `server`: имя `[A-Za-z0-9._-]{1,64}`."""
    if not isinstance(raw, dict):
        raise CfgRefused("server", "not_dict")
    name = norm(raw.get("name"))
    if _NAME.fullmatch(name) is None:
        raise CfgRefused("server", "server_name")
    return ServerSec(name=name)


def check_adapters(raw: Json) -> tuple[Mapping[str, str], ...]:
    """Перечень адаптеров `{"p", "handle", "name"}` (≤ `doc.ADAPTERS_MAX`; пустой — бота нет): поле `adapters`
    слова `role` и снимка, `server_adapters` ящика `join_ok`. Строгий: лишнее поле — отказ."""
    if not isinstance(raw, list):
        raise CfgRefused("adapters", "section_form", {"field": "adapters"})
    if len(raw) > ADAPTERS_MAX:
        raise CfgRefused("adapters", "too_many")
    out: list[Mapping[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise CfgRefused("adapters", "not_dict")
        if set(item) != {"p", "handle", "name"}:
            raise CfgRefused("adapters", "extra_key")
        handle, name = item.get("handle"), item.get("name")
        if item.get("p") != BOT_PROVIDER:
            raise CfgRefused("adapters", "bot_provider")
        if not isinstance(handle, str) or (handle and _HANDLE.fullmatch(handle) is None):
            raise CfgRefused("adapters", "section_form", {"field": "handle"})
        if not isinstance(name, str) or len(name) > _LABEL_MAX:
            raise CfgRefused("adapters", "section_form", {"field": "name"})
        out.append({"p": BOT_PROVIDER, "handle": handle, "name": name})
    return tuple(out)


def check_join_box(raw: Json) -> Mapping[str, Json]:
    """Ящик `join_ok`: ровно `admin` (описатель), `server_adapters`, `slot` (≥ 1), `name` (≤ 64, печатные).
    Строгий: лишний ключ — отказ (`extra_key`)."""
    if not isinstance(raw, dict):
        raise CfgRefused("join", "not_dict")
    if set(raw) != {"admin", "server_adapters", "slot", "name"}:
        raise CfgRefused("join", "extra_key")
    slot, name = raw.get("slot"), raw.get("name")
    if isinstance(slot, bool) or not isinstance(slot, int) or slot < 1:
        raise CfgRefused("join", "section_form", {"field": "slot"})
    if not isinstance(name, str) or len(name) > _LABEL_MAX or (name and not name.isprintable()):
        raise CfgRefused("join", "section_form", {"field": "name"})
    try:
        admin = check_descriptor(raw.get("admin"))
    except IdWireError as e:
        raise CfgRefused("join", "admin_descriptor", {"why": e.why}) from None
    adapters = check_adapters(raw.get("server_adapters"))
    return {"admin": [dict(e) for e in admin], "server_adapters": [dict(a) for a in adapters], "slot": slot,
            "name": name}


# ── общие проверки значений (их же берёт check_conf) ─────────────────────────
HOST_RE: Final = re.compile(r"^[A-Za-z0-9.-]{1,253}\Z")      # `\Z`, а не `$`: тот пропускает перевод строки
_NAME: Final = re.compile(NAME_RE + r"\Z")
_HANDLE: Final = re.compile(HANDLE_RE + r"\Z")
_LABEL_MAX: Final = 64
_PRIVATE: Final = tuple(ipaddress.IPv4Network(n) for n in PRIVATE_RANGES)


def norm(val: object) -> str:
    """Значение раздела к сравнению: пробелы схлопнуты, `None` — пусто."""
    return " ".join(str(val if val is not None else "").split())


def port(val: object, section: str, key: str) -> int:
    """Порт 1…65535; не так — `CfgRefused(section, "port", {"key": key})`."""
    try:
        p = int(val) if isinstance(val, (int, str)) and not isinstance(val, bool) else 0
    except ValueError:
        p = 0
    if not 1 <= p <= 65535:
        raise CfgRefused(section, "port", {"key": key})
    return p


def _net4(tok: str, *, strict: bool = True) -> ipaddress.IPv4Network | None:
    try:
        net = ipaddress.ip_network(tok, strict=strict)
    except ValueError:
        return None
    return net if isinstance(net, ipaddress.IPv4Network) and "/" in tok else None


def _private(net: ipaddress.IPv4Network) -> bool:
    return any(net.subnet_of(p) for p in _PRIVATE)


def _is_ipv4(text: str) -> bool:
    try:
        ipaddress.IPv4Address(text)
    except ValueError:
        return False
    return True
