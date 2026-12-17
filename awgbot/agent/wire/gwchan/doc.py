"""doc.py — документ конфигурации шлюза (слова `cfg` и `cfg_ack`): перечень разделов, их типы, сборка и
разбор тел.

Типы разделов одни и те же у сборщика (сервер, `slots/cfg`), проверки формы (`check.py`, `check_conf.py`),
отпечатка (`prints.py`) и применения (шлюз, `gw.cfg`). Раздел, которого у сервера нет, не едет — своё на шлюзе
не трогается.

Раздел `mail` — ящик сервера либо явное «ящика нет» (`MailNone`, на проводе `{"none": true}`): сервер, не
прочитавший свой ящик, раздела не шлёт вовсе — «не знаю» не становится «нет». Раздел `watch` — настройки
наблюдения шлюза (мониторинг, пороги, аварии на e-mail, пояс показа) значениями сервера: ключи —
имена настроек шлюза, перечень закрыт (`WATCH_KEYS`), все обязательны; пределы значений судит шлюз по своим
объявлениям при записи.
"""
from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass
from typing import Annotated, Final, Literal, Mapping, cast

from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.reasons import Reason, pack_reason, parse_reason
# имена отдаются дальше: читатели документа берут их отсюда (`doc.EnvKey`, `doc.Print`)
from awgbot.agent.wire.gwchan.vocab import EnvKey as EnvKey
from awgbot.agent.wire.gwchan.vocab import Print as Print
from awgbot.agent.wire.ident import Entry
from awgbot.proto.types import Max, Min

SectionName = Literal["server", "env", "link", "mail", "watch", "admin", "bot", "uplink"]
# порядок применения: почта раньше наблюдения (аварии на e-mail без ящика не включаются),
# администратор раньше бота
SECTIONS: Final[tuple[SectionName, ...]] = ("server", "env", "link", "mail", "watch", "admin", "bot", "uplink")
QuestionSection = Literal["uplink", "admin", "keep"]
QUESTION_SECTIONS: Final[tuple[QuestionSection, ...]] = ("uplink", "admin", "keep")   # очередь вопросов на шлюзе
ENV_KEYS: Final[tuple[EnvKey, ...]] = ("CLIENT_SUBNET", "ADMIN_IPS", "LAN_MODE", "LAN_SUBNETS", "RESOLVER",
                                       "PEER_LAN_NETS", "LINK_CHANNEL_PORT")   # все обязательны
MAIL_KEYS: Final = ("login", "password", "imap_host", "imap_port", "smtp_host", "smtp_port")
# настройки наблюдения шлюза — имена ключей настроек шлюза (сервер берёт значения своих: `slots.cfg.desired`)
WATCH_KEYS: Final = ("app.gateway.monitor_minutes", "app.monitoring.alert_streak", "app.gateway.link_alert_loud",
                     "resource_alerts.enabled", "resource_alerts.thresholds_percent.cpu",
                     "resource_alerts.thresholds_percent.ram", "resource_alerts.thresholds_percent.disk",
                     "app.gateway.temp_alert_c", "notifications.email_fallback", "app.timezone")
WATCH_STR_MAX: Final = 64
LINK_CONTRACT: Final = "1"                       # штамп «контракт линка N» — тот же, что у скрипта линка (сверяет тест)
ADAPTERS_MAX: Final = 4
BOT_PROVIDER: Final = "telegram"
CONF_MAX: Final = 16 * 1024

_HEX: Final = re.compile(r"[0-9a-f]{1,64}")

EnvPut = Mapping[EnvKey, str]                    # раздел env: ключ → значение строкой
ConfText = Annotated[str, Max(CONF_MAX)]
WatchValue = bool | int | Annotated[str, Max(WATCH_STR_MAX)]
WatchPut = Mapping[str, WatchValue]              # раздел watch: ключ настройки шлюза → значение


@dataclass(frozen=True)
class ServerSec:
    name: Annotated[str, Max(64)]                # [A-Za-z0-9._-]{1,64}


@dataclass(frozen=True)
class LinkConf:
    """Раздел `link`: текст конфига шлюзовой стороны линка (шлюз сверяет форму и берёт его целиком)."""
    conf: ConfText


@dataclass(frozen=True)
class UplinkConf:
    """Раздел `uplink`: конфиг аплинка устройства слота, его открытый ключ и прежний (окно переезда
    профилей; пусто — нет)."""
    conf: ConfText
    pubkey: Annotated[str, Max(44)]
    prev_pubkey: Annotated[str, Max(44)]


@dataclass(frozen=True)
class MailSec:
    """Раздел `mail` — ящик с паролем (секрет: в журнал не идёт)."""
    login: Annotated[str, Max(254)]
    password: Annotated[str, Max(512)]
    imap_host: Annotated[str, Max(253)]
    imap_port: Annotated[int, Min(1), Max(65535)]
    smtp_host: Annotated[str, Max(253)]
    smtp_port: Annotated[int, Min(1), Max(65535)]


@dataclass(frozen=True)
class MailNone:
    """Раздел `mail` «ящика нет»: на сервере ящик не подключён — шлюз снимает свой."""


NO_MAIL: Final = MailNone()


@dataclass(frozen=True)
class BotSec:
    """Раздел `bot`: `p` — поставщик и токен. Разобранный документ несёт поставщика как пришёл (строкой: годен
    только `BOT_PROVIDER`), его судит `check.check_bot` — после неё `p` всегда `BOT_PROVIDER`."""
    p: str
    token: Annotated[str, Max(128)] = ""


@dataclass(frozen=True)
class Doc:
    """Документ целиком: поколение, отпечаток, разделы, которые едут."""
    gen: int
    hash: Print
    server: ServerSec | None = None
    env: EnvPut | None = None
    link: LinkConf | None = None
    mail: MailSec | MailNone | None = None
    watch: WatchPut | None = None
    admin: tuple[Entry, ...] | None = None       # описатель администратора (`wire/ident`)
    bot: BotSec | None = None
    uplink: UplinkConf | None = None


@dataclass(frozen=True)
class Ack:
    """Ответ шлюза `cfg_ack`: применённое, ждущее человека и отклонённое (раздел → отпечаток серверного
    значения), не применившееся (раздел или «*» — документ целиком → причина семейства `cfg`), `retry` —
    временный отказ: сервер повторит; `unreverted` — разделы из `failed`, чьё прежнее значение не вернулось (на
    шлюзе стоит не прежнее: откат не удался)."""
    gen: int
    hash: Print
    applied: tuple[SectionName, ...]
    wait: Mapping[SectionName, Print]
    declined: Mapping[SectionName, Print]
    failed: Mapping[SectionName | Literal["*"], Reason]
    retry: bool = False
    unreverted: tuple[SectionName, ...] = ()


def build(doc: Doc) -> dict[str, Json]:
    """Тело слова `cfg` (разделы `None` не едут)."""
    body: dict[str, Json] = {"gen": int(doc.gen), "hash": str(doc.hash)}
    for name in SECTIONS:
        sec = getattr(doc, name)
        if sec is not None:
            body[name] = _dump(name, sec)
    return body


def parse(body: Mapping[str, Json]) -> Doc:
    """Принятое тело — в документ: только известные разделы и ключи, строки с потолком. Значения проверяет
    `check.check_doc` отдельно."""
    src = body if isinstance(body, Mapping) else {}
    secs: dict[str, object] = {}
    for name in SECTIONS:
        if name not in src:
            continue
        form = section_form(name, src[name])
        if form is not None:
            secs[name] = _typed(name, form)
    gen = src.get("gen")
    return Doc(gen=gen if isinstance(gen, int) and not isinstance(gen, bool) else 0, hash=_hex(src.get("hash"), 16),
               server=cast("ServerSec | None", secs.get("server")), env=cast("EnvPut | None", secs.get("env")),
               link=cast("LinkConf | None", secs.get("link")), mail=cast("MailSec | MailNone | None", secs.get("mail")),
               watch=cast("WatchPut | None", secs.get("watch")),
               admin=cast("tuple[Entry, ...] | None", secs.get("admin")), bot=cast("BotSec | None", secs.get("bot")),
               uplink=cast("UplinkConf | None", secs.get("uplink")))


def ack_build(ack: Ack) -> dict[str, Json]:
    applied = set(ack.applied)
    body: dict[str, Json] = {
        "gen": int(ack.gen), "hash": str(ack.hash), "applied": [s for s in SECTIONS if s in applied],
        "wait": {s: str(p) for s, p in ack.wait.items()}, "declined": {s: str(p) for s, p in ack.declined.items()},
        "failed": {s: pack_reason("cfg", r) for s, r in ack.failed.items()}}
    if ack.retry:
        body["retry"] = True
    unreverted = set(ack.unreverted)
    if unreverted:
        body["unreverted"] = [s for s in SECTIONS if s in unreverted]
    return body


def ack_parse(body: Mapping[str, Json]) -> Ack:
    """Только известные разделы, отпечатки — hex, причины — `reasons.parse_reason("cfg", …)`; в `unreverted` —
    только разделы, которые есть в разобранном `failed` (не применилось и не вернулось — о том, чего нет в отказе,
    признак ничего не говорит)."""
    src = body if isinstance(body, Mapping) else {}
    applied = src.get("applied")
    prints: dict[str, dict[SectionName, Print]] = {"wait": {}, "declined": {}}
    for field in ("wait", "declined"):
        raw = src.get(field)
        if isinstance(raw, dict):
            prints[field] = {s: _hex(raw[s], 16) for s in SECTIONS if s in raw}
    failed: dict[SectionName | Literal["*"], Reason] = {}
    raw_failed = src.get("failed")
    if isinstance(raw_failed, dict):
        for s in (*SECTIONS, "*"):
            if s in raw_failed:
                failed[cast(SectionName, s)] = parse_reason("cfg", raw_failed[s])
    raw_back = src.get("unreverted")
    back = raw_back if isinstance(raw_back, list) else []
    gen = src.get("gen")
    return Ack(gen=gen if isinstance(gen, int) and not isinstance(gen, bool) else 0, hash=_hex(src.get("hash"), 16),
               applied=tuple(s for s in SECTIONS if isinstance(applied, list) and s in applied),
               wait=prints["wait"], declined=prints["declined"], failed=failed, retry=src.get("retry") is True,
               unreverted=tuple(s for s in SECTIONS if s in back and s in failed))


# ── форма разделов: только известные ключи, строки с потолком (значения проверяет check) ──
def section_form(name: str, raw: Json) -> Json:
    """Раздел с провода — к известным ключам и потолкам (форма `sec_<раздел>` словаря); `None` — раздел не по
    форме: не словарь там, где нужен словарь (`admin` — не список). Записи разделов `admin` (список) и `bot`
    (словарь) — как пришли: их разбор строгий, его делает проверка (`check.check_admin`, `check.check_bot`) —
    мусор внутри даёт отказ документа, а не «администратора нет»."""
    if name == "admin":
        return raw if isinstance(raw, list) else None
    if name == "bot":
        return raw if isinstance(raw, dict) else None
    if not isinstance(raw, dict):
        return None
    if name == "server":
        return {"name": norm(raw.get("name"))[:64]}
    if name == "env":
        return {k: norm(raw.get(k)) for k in ENV_KEYS if k in raw}
    if name == "link":
        return {"conf": _s(raw.get("conf"), CONF_MAX)}
    if name == "uplink":
        return {"conf": _s(raw.get("conf"), CONF_MAX), "pubkey": norm(raw.get("pubkey"))[:44],
                "prev_pubkey": norm(raw.get("prev_pubkey"))[:44]}
    if name == "watch":
        return {k: v for k in WATCH_KEYS if k in raw and (v := watch_value(raw[k])) is not None}
    if name == "mail":
        if raw.get("none") is True:
            return {"none": True}
        return {**{k: _s(raw.get(k), lim) for k, lim in (("login", 254), ("password", 512), ("imap_host", 253),
                                                           ("smtp_host", 253))},
                **{k: _int(raw.get(k)) for k in ("imap_port", "smtp_port")}}
    return None


def _typed(name: str, f: Json) -> object:
    """Форма раздела — типом документа."""
    if name == "admin":
        # записи — как пришли (не по форме — отказ проверки, а не «администратора нет»): строго судит check_admin
        return tuple(f) if isinstance(f, list) else (f,)
    if name == "bot":
        src = f if isinstance(f, dict) else {}
        p, token = src.get("p"), src.get("token")
        # поставщик — как пришёл: чужой или пустой отвергнет проверка (`check.check_bot`)
        return BotSec(p=p if isinstance(p, str) else "", token=token if isinstance(token, str) else "")
    assert isinstance(f, dict)
    if name == "server":
        return ServerSec(name=str(f["name"]))
    if name == "env":
        return {cast(EnvKey, k): str(v) for k, v in f.items()}
    if name == "link":
        return LinkConf(conf=str(f["conf"]))
    if name == "uplink":
        return UplinkConf(conf=str(f["conf"]), pubkey=str(f["pubkey"]), prev_pubkey=str(f["prev_pubkey"]))
    if name == "watch":
        return {str(k): v for k, v in f.items() if isinstance(v, (bool, int, str))}
    if f.get("none") is True:
        return NO_MAIL
    return MailSec(login=str(f["login"]), password=str(f["password"]), imap_host=str(f["imap_host"]),
                   imap_port=_int(f["imap_port"]), smtp_host=str(f["smtp_host"]), smtp_port=_int(f["smtp_port"]))


def _dump(name: str, sec: object) -> Json:
    """Раздел документа — телом слова."""
    if name == "env":
        assert isinstance(sec, Mapping)
        return {str(k): str(v) for k, v in sec.items()}
    if name == "watch":
        assert isinstance(sec, Mapping)
        return {str(k): v for k, v in sec.items()}
    if isinstance(sec, MailNone):
        return {"none": True}
    if name == "admin":
        assert isinstance(sec, tuple)
        return [dict(e) for e in sec]
    if isinstance(sec, BotSec):
        return {"p": sec.p, "token": sec.token}
    assert dataclasses.is_dataclass(sec) and not isinstance(sec, type)
    return {f.name: getattr(sec, f.name) for f in dataclasses.fields(sec)}


def watch_value(val: object) -> WatchValue | None:
    """Значение раздела `watch`: тумблер, целое или строка не длиннее `WATCH_STR_MAX`; иное — `None`."""
    if isinstance(val, bool):
        return val
    if isinstance(val, int):
        return val if -10**9 < val < 10**9 else None
    if isinstance(val, str) and len(val) <= WATCH_STR_MAX:
        return val
    return None


def norm(val: object) -> str:
    """Значение к сравнению: пробелы схлопнуты, не строка и не число — пусто (как `wgconf.norm`)."""
    return " ".join(str(val).split()) if isinstance(val, (str, int)) and not isinstance(val, bool) else ""


def _s(val: object, limit: int) -> str:
    return str(val)[:limit] if isinstance(val, (str, int)) and not isinstance(val, bool) else ""


def _hex(val: object, limit: int) -> str:
    s = val if isinstance(val, str) else ""
    return s if _HEX.fullmatch(s) is not None and len(s) <= limit else ""


def _int(val: object) -> int:
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, int):
        return val
    try:
        return int(val) if isinstance(val, str) else 0
    except ValueError:
        return 0
