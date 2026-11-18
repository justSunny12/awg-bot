"""doc.py — документ конфигурации шлюза (слова `cfg` и `cfg_ack`): перечень разделов, их типы, сборка и
разбор тел.

Типы разделов одни и те же у сборщика (сервер, `slots/cfg`), проверки формы (`check.py`, `check_conf.py`),
отпечатка (`prints.py`) и применения (шлюз, `gw.cfg`). Раздел, которого у сервера нет, не едет — своё на шлюзе
не трогается. Содержание разделов `reserve` и `quorum` — правило резерва; здесь — форма.
"""
from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass
from typing import Annotated, Final, Literal, Mapping, cast

from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.reasons import Reason, pack_reason, parse_reason
from awgbot.agent.wire.ident import Entry
from awgbot.proto.types import Max, Min

SectionName = Literal["server", "env", "link", "mail", "admin", "bot", "uplink", "reserve", "quorum"]
SECTIONS: Final[tuple[SectionName, ...]] = ("server", "env", "link", "mail", "admin", "bot", "uplink", "reserve",
                                            "quorum")    # порядок применения: администратор раньше бота
QuestionSection = Literal["uplink", "admin", "mail", "keep"]
QUESTION_SECTIONS: Final[tuple[QuestionSection, ...]] = ("uplink", "admin", "mail", "keep")   # очередь вопросов на шлюзе
EnvKey = Literal["CLIENT_SUBNET", "ADMIN_IPS", "LAN_MODE", "LAN_SUBNETS", "RESOLVER", "PEER_LAN_NETS",
                 "LINK_CHANNEL_PORT"]
ENV_KEYS: Final[tuple[EnvKey, ...]] = ("CLIENT_SUBNET", "ADMIN_IPS", "LAN_MODE", "LAN_SUBNETS", "RESOLVER",
                                       "PEER_LAN_NETS", "LINK_CHANNEL_PORT")   # все обязательны
MAIL_KEYS: Final = ("login", "password", "imap_host", "imap_port", "smtp_host", "smtp_port")
LINK_CONTRACT: Final = "1"                       # штамп «контракт линка N» — тот же, что у скрипта линка (сверяет тест)
ADAPTERS_MAX: Final = 4
BOT_PROVIDER: Final = "telegram"
CONF_MAX: Final = 16 * 1024
QUORUM_MEMBERS_MAX: Final = 64
_HEX: Final = re.compile(r"[0-9a-f]{1,64}")

Print = Annotated[str, Max(16)]                  # отпечаток раздела: 16 hex; пусто — заглушка (раздела нет, ящик не задан)
EnvPut = Mapping[EnvKey, str]                    # раздел env: ключ → значение строкой
ConfText = Annotated[str, Max(CONF_MAX)]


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
class BotSec:
    """Раздел `bot`: `p` — поставщик («telegram») и токен; `p` пусто — шлюз без бота."""
    p: Literal["telegram", ""]
    token: Annotated[str, Max(128)] = ""


@dataclass(frozen=True)
class ReserveSection:
    """Раздел `reserve` (содержание — правило резерва): адрес и состояние резерва для шлюза, его линк к зоне
    второго сервера."""
    self: Annotated[str, Max(253)]
    state: Annotated[str, Max(16)]
    move: int
    name: Annotated[str, Max(64)]
    slot: int
    record: Annotated[str, Max(253)]
    peer_host: Annotated[str, Max(253)]
    chan: int
    tg: bool
    peer_name: Annotated[str, Max(64)]
    link: LinkConf


@dataclass(frozen=True)
class QuorumPoint:
    x: int
    y: Annotated[str, Max(64)]
    q_gen: int
    qf: Annotated[str, Max(64)]                  # отпечаток многочлена


@dataclass(frozen=True)
class QuorumSection:
    """Раздел `quorum` (содержание — правило резерва): лидер, поколение, состав, порог, порт, эпоха, зонды
    (`h` — к серверу, `r` — к клону), точка шлюза, сроки."""
    l: Annotated[str, Max(1)]
    g: int
    members: tuple[Annotated[str, Max(4)], ...]
    t: int
    port: int
    e: int
    probes: Mapping[Literal["h", "r"], ConfText]
    point: QuorumPoint
    timing: Mapping[Annotated[str, Max(24)], int]


@dataclass(frozen=True)
class Doc:
    """Документ целиком: поколение, отпечаток, разделы, которые едут."""
    gen: int
    hash: Print
    server: ServerSec | None = None
    env: EnvPut | None = None
    link: LinkConf | None = None
    mail: MailSec | None = None
    admin: tuple[Entry, ...] | None = None       # описатель администратора (`wire/ident`)
    bot: BotSec | None = None
    uplink: UplinkConf | None = None
    reserve: ReserveSection | None = None
    quorum: QuorumSection | None = None


@dataclass(frozen=True)
class Ack:
    """Ответ шлюза `cfg_ack`: применённое, ждущее человека и отклонённое (раздел → отпечаток серверного
    значения), не применившееся (раздел или «*» — документ целиком → причина семейства `cfg`), `retry` —
    временный отказ: сервер повторит."""
    gen: int
    hash: Print
    applied: tuple[SectionName, ...]
    wait: Mapping[SectionName, Print]
    declined: Mapping[SectionName, Print]
    failed: Mapping[SectionName | Literal["*"], Reason]
    retry: bool = False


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
               link=cast("LinkConf | None", secs.get("link")), mail=cast("MailSec | None", secs.get("mail")),
               admin=cast("tuple[Entry, ...] | None", secs.get("admin")), bot=cast("BotSec | None", secs.get("bot")),
               uplink=cast("UplinkConf | None", secs.get("uplink")),
               reserve=cast("ReserveSection | None", secs.get("reserve")),
               quorum=cast("QuorumSection | None", secs.get("quorum")))


def ack_build(ack: Ack) -> dict[str, Json]:
    applied = set(ack.applied)
    body: dict[str, Json] = {
        "gen": int(ack.gen), "hash": str(ack.hash), "applied": [s for s in SECTIONS if s in applied],
        "wait": {s: str(p) for s, p in ack.wait.items()}, "declined": {s: str(p) for s, p in ack.declined.items()},
        "failed": {s: pack_reason("cfg", r) for s, r in ack.failed.items()}}
    if ack.retry:
        body["retry"] = True
    return body


def ack_parse(body: Mapping[str, Json]) -> Ack:
    """Только известные разделы, отпечатки — hex, причины — `reasons.parse_reason("cfg", …)`."""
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
    gen = src.get("gen")
    return Ack(gen=gen if isinstance(gen, int) and not isinstance(gen, bool) else 0, hash=_hex(src.get("hash"), 16),
               applied=tuple(s for s in SECTIONS if isinstance(applied, list) and s in applied),
               wait=prints["wait"], declined=prints["declined"], failed=failed, retry=src.get("retry") is True)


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
    if name == "mail":
        return {**{k: _s(raw.get(k), lim) for k, lim in (("login", 254), ("password", 512), ("imap_host", 253),
                                                           ("smtp_host", 253))},
                **{k: _int(raw.get(k)) for k in ("imap_port", "smtp_port")}}
    if name == "reserve":
        link = raw.get("link")
        return {"self": norm(raw.get("self"))[:253], "state": norm(raw.get("state"))[:16], "move": _int(raw.get("move")),
                "name": _s(raw.get("name"), 64), "slot": _int(raw.get("slot")), "record": norm(raw.get("record"))[:253],
                "peer_host": norm(raw.get("peer_host"))[:253], "chan": _int(raw.get("chan")), "tg": raw.get("tg") is True,
                "peer_name": _s(raw.get("peer_name"), 64),
                "link": {"conf": _s(link.get("conf") if isinstance(link, dict) else "", CONF_MAX)}}
    if name == "quorum":
        probes = raw.get("probes") if isinstance(raw.get("probes"), dict) else {}
        point = raw.get("point") if isinstance(raw.get("point"), dict) else {}
        timing = raw.get("timing") if isinstance(raw.get("timing"), dict) else {}
        members = raw.get("members") if isinstance(raw.get("members"), list) else []
        assert isinstance(probes, dict) and isinstance(point, dict) and isinstance(timing, dict)
        assert isinstance(members, list)
        # состав не обрезается: усечённый ансамбль дал бы другой порог — лишние узлы отвергает `check_quorum`
        nodes: list[Json] = []
        nodes.extend(norm(m)[:4] for m in members if isinstance(m, str))
        return {"l": norm(raw.get("l"))[:1], "g": _int(raw.get("g")), "members": nodes,
                "t": _int(raw.get("t")), "port": _int(raw.get("port")), "e": _int(raw.get("e")),
                "probes": {k: _s(probes.get(k), CONF_MAX) for k in ("h", "r") if probes.get(k)},
                "point": {"x": _int(point.get("x")), "y": _hex(point.get("y"), 64), "q_gen": _int(point.get("q_gen")),
                          "qf": _s(point.get("qf"), 64)},
                "timing": {norm(k)[:24]: _int(v) for k, v in timing.items() if isinstance(k, str)}}
    return None


def _typed(name: str, f: Json) -> object:
    """Форма раздела — типом документа."""
    if name == "admin":
        # записи — как пришли (не по форме — отказ проверки, а не «администратора нет»): строго судит check_admin
        return tuple(f) if isinstance(f, list) else (f,)
    if name == "bot":
        src = f if isinstance(f, dict) else {}
        p, token = src.get("p"), src.get("token")
        return BotSec(p=cast(Literal["telegram", ""], p if isinstance(p, str) else ""),
                      token=token if isinstance(token, str) else "")
    assert isinstance(f, dict)
    if name == "server":
        return ServerSec(name=str(f["name"]))
    if name == "env":
        return {cast(EnvKey, k): str(v) for k, v in f.items()}
    if name == "link":
        return LinkConf(conf=str(f["conf"]))
    if name == "uplink":
        return UplinkConf(conf=str(f["conf"]), pubkey=str(f["pubkey"]), prev_pubkey=str(f["prev_pubkey"]))
    if name == "mail":
        return MailSec(login=str(f["login"]), password=str(f["password"]), imap_host=str(f["imap_host"]),
                       imap_port=_int(f["imap_port"]), smtp_host=str(f["smtp_host"]), smtp_port=_int(f["smtp_port"]))
    if name == "reserve":
        link = f["link"]
        return ReserveSection(self=str(f["self"]), state=str(f["state"]), move=_int(f["move"]), name=str(f["name"]),
                              slot=_int(f["slot"]), record=str(f["record"]), peer_host=str(f["peer_host"]),
                              chan=_int(f["chan"]), tg=f["tg"] is True, peer_name=str(f["peer_name"]),
                              link=LinkConf(conf=str(link.get("conf") if isinstance(link, dict) else "")))
    probes, point, timing, members = f["probes"], f["point"], f["timing"], f["members"]
    assert isinstance(probes, dict) and isinstance(point, dict) and isinstance(timing, dict)
    assert isinstance(members, list)
    return QuorumSection(l=str(f["l"]), g=_int(f["g"]), members=tuple(str(m) for m in members), t=_int(f["t"]),
                         port=_int(f["port"]), e=_int(f["e"]),
                         probes={cast(Literal["h", "r"], k): str(v) for k, v in probes.items()},
                         point=QuorumPoint(x=_int(point.get("x")), y=str(point.get("y") or ""),
                                           q_gen=_int(point.get("q_gen")), qf=str(point.get("qf") or "")),
                         timing={str(k): _int(v) for k, v in timing.items()})


def _dump(name: str, sec: object) -> Json:
    """Раздел документа — телом слова."""
    if name == "env":
        assert isinstance(sec, Mapping)
        return {str(k): str(v) for k, v in sec.items()}
    if name == "admin":
        assert isinstance(sec, tuple)
        return [dict(e) for e in sec]
    if isinstance(sec, BotSec):
        return {"p": sec.p} if not sec.p else {"p": sec.p, "token": sec.token}
    if isinstance(sec, QuorumSection):
        return {"l": sec.l, "g": sec.g, "members": list(sec.members), "t": sec.t, "port": sec.port, "e": sec.e,
                "probes": {str(k): v for k, v in sec.probes.items()},
                "point": {"x": sec.point.x, "y": sec.point.y, "q_gen": sec.point.q_gen, "qf": sec.point.qf},
                "timing": {str(k): int(v) for k, v in sec.timing.items()}}
    if isinstance(sec, ReserveSection):
        return {"self": sec.self, "state": sec.state, "move": sec.move, "name": sec.name, "slot": sec.slot,
                "record": sec.record, "peer_host": sec.peer_host, "chan": sec.chan, "tg": sec.tg,
                "peer_name": sec.peer_name, "link": {"conf": sec.link.conf}}
    assert dataclasses.is_dataclass(sec) and not isinstance(sec, type)
    return {f.name: getattr(sec, f.name) for f in dataclasses.fields(sec)}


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
