"""forms.py — формы полей слов канала: имя формы → проверка и приведение значения.

Одна таблица на оба конца: словарь слов (`kinds.WORDS`) называет форму поля по имени, `kinds.build` и
`kinds.parse` зовут её. Форма только проверяет и приводит (обрезает строку до предела, чистит hex, отбрасывает
лишнее); решений о смысле нет. Формы составных полей — у их файлов: разделы документа — `check.py`,
снимок — `snapshot.py`, копия настроек — `keep.py`, свои списки — `ownlists.py`, службы — `services.py`,
части передачи — `relay.py`, слова кворума — `agent/wire/quorum`, причины — `reasons.py`.
"""
from __future__ import annotations

import base64
import ipaddress
import json
import re
from functools import lru_cache
from typing import Callable, Final, cast

from awgbot.agent.wire.envelope import MAX_LINE, NONCE_BYTES
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.core.dns.model import MAX_PEER
from awgbot.proto.types import SHAPES, Moment

STR_MAX: Final = 512                             # предел строки поля без своего предела
LABEL_MAX: Final = 64
HOST_MAX: Final = 63
LIST_MAX: Final = 64
CONF_MAX: Final = 16 * 1024                      # текст конфига в поле
U42_MAX: Final = 4096                            # тело слова семейства `u42` в записи JSON (закрытая строка)
# где может лежать пространство адресов в туннеле (частная /12; 192.168/16 его не вместит): по ним шлюз
# принимает адреса своей сети из `role.lan_virtual`, сервер проверяет настройку пространства
SPACE_RANGES: Final = ("10.0.0.0/8", "172.16.0.0/12")
PRIVATE_RANGES: Final = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")


class FormError(ValueError):
    """Значение не по форме; `form` — имя формы."""

    def __init__(self, form: str) -> None:
        super().__init__(form)
        self.form = form


# Имена форм словаря. Простые: int, bool, ver (X.Y.Z[.P]), moment (ISO 8601 до секунд со смещением), nonce
# (base64url 16 байт), b64key (base64url 32 байт), hex16, hex16_or_empty, hex64, hex64_or_empty, str16, str32,
# label (≤ LABEL_MAX, печатные), host63, join_id (16 hex), slot (1…64), tag (vX.Y.Z[.P]), tag_or_empty,
# digest_or_empty (sha256 hex или пусто), upd_id (8 hex строчными — номер набора обновлений), rekey_id (12 hex
# строчными — номер смены ключей линка), run (строка — запуск шлюза, от которого правки своих списков: непечатные
# знаки выброшены, длиннее 32 — обрезается), key_fp («xxxx xxxx» hex или пусто), conf_text (≤ CONF_MAX), zblob
# (base64 стандартным алфавитом, не длиннее `envelope.MAX_LINE`; содержимое — zlib от JSON `{domains, nets}` —
# разбирает получатель), sealed (hex
# строчными чётной длины, 1 знак … 32 КБ: ящик `wire/sas.seal`), gw1_token (`GW1:<base64url>.<base64url>`
# не длиннее 4096: токен `sign.sign`), nets_space (список подсетей IPv4 /16…/30 целиком внутри SPACE_RANGES,
# ≤ LIST_MAX, повторы схлопнуты; не список — не по форме; список с негодной записью — пустой список: адреса
# сети слота в туннеле только для показа), sections, section_prints, adapters (`check.check_adapters`).
# Перечни: ask_what, keep_why, rekey_auto, rekey_ack, rekey_keys, join_why, upd_why (`kinds`); upd_state —
# `[a-z_]{1,32}` (перечень даёт отправитель, `kinds.UPD_STATE`; незнакомое проходит — его пропускает набор).
# Составные: snapshot, snapshot_delta, sec_* (разделы документа), section_reasons и reason_<семейство>
# (`reasons.py`), keep_items (объект; ключи не по форме внутри отброшены — `keep.clean`), keep_traffic,
# own_events, own_items (список пар; негодные пары отброшены — `ownlists.clean`), own_upto, own_rejects,
# svc_items, part, quorum. Составная форма над списком или объектом: значение другого типа — не по форме, а
# негодные записи внутри — отброшены. Переходная (закрытая строка `u42` словаря, снимается вместе с ней): u42 —
# объект JSON не длиннее `U42_MAX` знаков в записи, поля как есть (форму полей проверяет исполнитель семейства —
# переходный пакет).
FORM_NAMES: Final = (
    "int", "bool", "ver", "moment", "nonce", "b64key", "hex16", "hex16_or_empty", "hex64", "hex64_or_empty", "str16",
    "str32", "label", "host63", "join_id", "slot", "tag", "tag_or_empty", "digest_or_empty", "upd_id", "rekey_id",
    "run", "key_fp", "conf_text", "zblob", "sealed", "gw1_token", "nets_space", "sections", "section_prints",
    "adapters", "ask_what", "keep_why", "rekey_auto", "rekey_ack", "rekey_keys", "join_why", "upd_why", "upd_state",
    "snapshot", "snapshot_delta", "sec_server", "sec_env", "sec_link", "sec_mail", "sec_admin", "sec_bot",
    "sec_uplink", "sec_reserve", "sec_quorum", "section_reasons", "reason_lists", "reason_own", "reason_svc",
    "reason_rekey", "reason_upd", "reason_rst", "keep_items", "keep_traffic", "own_events", "own_items", "own_upto",
    "own_rejects", "svc_items", "part", "quorum", "u42")
# Таблица «имя формы → функция приведения» — тело этого файла и файлов составных форм, в договор не входит;
# договор — имена `FORM_NAMES` и `take`. Сторож: `take` принимает ровно имена `FORM_NAMES` (прочее — `KeyError`),
# и они же — ровно формы, названные в `kinds.WORDS`.


def take(form: str, value: Json) -> Json:
    """Привести значение по имени формы (не по форме — `FormError`); имени нет в `FORM_NAMES` — `KeyError`
    (ошибка словаря, не провода)."""
    fn = _table()[form]
    return fn(value)


def clean_str(value: Json, limit: int = STR_MAX) -> str:
    """Строка из чужого слова: только печатные знаки, не длиннее `limit`; не строка — пусто."""
    if not isinstance(value, str):
        return ""
    return "".join(ch for ch in value if ch.isprintable())[:limit]


def in_space(net: str) -> bool:
    """Подсеть целиком внутри одного из `SPACE_RANGES`."""
    try:
        n = ipaddress.IPv4Network(str(net), strict=False)
    except ValueError:
        return False
    return any(n.subnet_of(ipaddress.IPv4Network(r)) for r in SPACE_RANGES)


# ── тело: таблица «имя формы → приведение» ───────────────────────────────────
Take = Callable[[Json], Json]
_VER: Final = r"[0-9]{1,4}(\.[0-9]{1,4}){2,3}"
_INT_MAX: Final = 2 ** 63 - 1


@lru_cache(maxsize=1)
def _table() -> dict[str, Take]:
    """Таблица собирается при первом обращении: формы составных полей живут в файлах, которые сами берут
    словарь (`kinds`), и импорт при загрузке замкнул бы круг."""
    from awgbot.agent.wire.gwchan import check, doc, keep, kinds, ownlists, reasons, snapshot

    def form(name: str, ok: Callable[[Json], bool]) -> Take:
        def take_(v: Json) -> Json:
            if not ok(v):
                raise FormError(name)
            return v
        return take_

    def regex(name: str, pattern: str) -> Take:
        rx = re.compile(pattern)
        return form(name, lambda v: isinstance(v, str) and rx.fullmatch(v) is not None)

    def text(name: str, limit: int) -> Take:
        def take_(v: Json) -> Json:
            if not isinstance(v, str):
                raise FormError(name)
            return clean_str(v, limit)
        return take_

    def enum(name: str, values: tuple[str, ...]) -> Take:
        return form(name, lambda v: isinstance(v, str) and v in values)

    def b64(name: str, size: int) -> Take:
        def ok(v: Json) -> bool:
            if not isinstance(v, str) or _B64U.fullmatch(v) is None:
                return False
            try:
                return len(base64.urlsafe_b64decode(v + "=" * (-len(v) % 4))) == size
            except ValueError:
                return False
        return form(name, ok)

    def section(name: str) -> Take:
        def take_(v: Json) -> Json:
            out = doc.section_form(name, v)
            if out is None:
                raise FormError("sec_" + name)
            return out
        return take_

    def reason(family: reasons.ReasonFamily) -> Take:
        return lambda v: reasons.pack_reason(family, reasons.parse_reason(family, v))

    def adapters(v: Json) -> Json:
        try:
            return [dict(a) for a in check.check_adapters(v)]
        except check.CfgRefused:
            raise FormError("adapters") from None

    def nets_space(v: Json) -> Json:
        # адреса сети слота в туннеле с чужой машины — только для показа: что-то не так — поле пусто целиком
        if not isinstance(v, list):
            raise FormError("nets_space")
        if len(v) > LIST_MAX:
            return []
        out: list[Json] = []
        for item in v:
            if not isinstance(item, str) or len(item) > 18:
                return []
            try:
                net = ipaddress.IPv4Network(item)
            except ValueError:
                return []
            if not 16 <= net.prefixlen <= 30 or not in_space(str(net)):
                return []
            if str(net) not in out:
                out.append(str(net))
        return out

    def sections(v: Json) -> Json:
        if not isinstance(v, list):
            raise FormError("sections")
        return [s for s in doc.SECTIONS if s in v]

    def section_prints(v: Json) -> Json:
        if not isinstance(v, dict):
            raise FormError("section_prints")
        return {s: link_hex(v[s]) for s in doc.SECTIONS if s in v}

    def section_reasons(v: Json) -> Json:
        if not isinstance(v, dict):
            raise FormError("section_reasons")
        return {s: reasons.pack_reason("cfg", reasons.parse_reason("cfg", v[s])) for s in (*doc.SECTIONS, "*")
                if s in v}

    def snap(v: Json) -> Json:
        if not isinstance(v, dict):
            raise FormError("snapshot")
        return snapshot.sanitize({k: x for k, x in v.items() if k not in _ENVELOPE})

    def keep_items(v: Json) -> Json:
        if not isinstance(v, dict):
            raise FormError("keep_items")
        c = keep.clean(v)
        return {"conf": dict(c.conf), "fw": dict(c.fw), "mail": dict(c.mail) if c.mail is not None else None}

    def keep_traffic(v: Json) -> Json:
        t = keep.traffic_clean(v)
        if t is None:
            raise FormError("keep_traffic")
        return {"month": t.month, "rx": t.rx, "tx": t.tx}

    def own_events(v: Json) -> Json:
        if not isinstance(v, list):
            raise FormError("own_events")
        out: list[Json] = []
        for ev in v[:ownlists.MAX_EVENTS]:
            if not isinstance(ev, list) or not 3 <= len(ev) <= 4:
                continue
            n, d, k = ev[0], ev[1], ev[2]
            if isinstance(n, bool) or not isinstance(n, int) or not isinstance(d, str) or not isinstance(k, str):
                continue
            row: list[Json] = [n, d[:ownlists.MAX_DOMAIN_LEN], k[:8]]
            if len(ev) == 4:
                row.append(ev[3] is True)
            out.append(row)
        return out

    def own_items(v: Json) -> Json:
        if not isinstance(v, list):
            raise FormError("own_items")
        return [[d, k] for d, k in sorted(ownlists.clean(v).items())]

    def own_upto(v: Json) -> Json:
        if (not isinstance(v, list) or len(v) != 2 or not isinstance(v[0], str) or isinstance(v[1], bool)
                or not isinstance(v[1], int) or v[1] < 0):
            raise FormError("own_upto")
        return [clean_str(v[0], 32), v[1]]

    def own_rejects(v: Json) -> Json:
        if not isinstance(v, list):
            raise FormError("own_rejects")
        out: list[Json] = []
        for r in v[:ownlists.REJ_KEEP]:
            if isinstance(r, list) and len(r) == 2 and isinstance(r[0], str):
                why = r[1] if isinstance(r[1], str) and r[1] in reasons.REJECT_CODES else "unknown"
                out.append([clean_str(r[0], 64), why])
        return out

    def svc_items(v: Json) -> Json:
        # записи с чужой машины: форму каждой (`core.dns.model.shaped`) и подсети сверяет получатель
        if not isinstance(v, list):
            raise FormError("svc_items")
        return [{k: x[k] for k in ("t", "n", "h", "p", "a") if k in x} for x in v[:4 * MAX_PEER] if isinstance(x, dict)]

    def part(v: Json) -> Json:
        if not isinstance(v, dict):
            raise FormError("part")
        return {k: v[k] for k in ("id", "i", "n", "size", "sha", "name", "z") if k in v}

    def quorum(v: Json) -> Json:
        from awgbot.agent.wire.quorum import words
        if not isinstance(v, dict) or not isinstance(v.get("t"), str):
            raise FormError("quorum")
        try:
            # правило словаря канала: незнакомое поле пропускается молча — и в словах кворума
            word = words.decode(str(v["t"]), {k: x for k, x in v.items() if k not in _ENVELOPE}, lax=True)
            return cast(Json, words.encode(word))
        except (KeyError, words.QuorumWireError):
            raise FormError("quorum") from None

    def u42(v: Json) -> Json:
        if not isinstance(v, dict):
            raise FormError("u42")
        body = {k: x for k, x in v.items() if k not in _ENVELOPE}
        if len(json.dumps(body, ensure_ascii=False, separators=(",", ":"))) > U42_MAX:
            raise FormError("u42")
        return body

    def link_hex(v: Json) -> str:
        return "".join(c for c in (v if isinstance(v, str) else "") if c in "0123456789abcdef")[:16]

    def moment(v: Json) -> bool:
        return SHAPES[Moment](v)

    t: dict[str, Take] = {
        "int": form("int", lambda v: isinstance(v, int) and not isinstance(v, bool) and -_INT_MAX - 1 <= v <= _INT_MAX),
        "bool": form("bool", lambda v: isinstance(v, bool)),
        "ver": regex("ver", _VER),
        "moment": form("moment", moment),
        "nonce": b64("nonce", NONCE_BYTES),
        "b64key": b64("b64key", 32),
        "hex16": regex("hex16", r"[0-9a-f]{16}"),
        "hex16_or_empty": regex("hex16_or_empty", r"([0-9a-f]{16})?"),
        "hex64": regex("hex64", r"[0-9a-f]{64}"),
        "hex64_or_empty": regex("hex64_or_empty", r"([0-9a-f]{64})?"),
        "str16": text("str16", 16),
        "str32": text("str32", 32),
        "label": text("label", LABEL_MAX),
        "host63": regex("host63", r"[A-Za-z0-9.-]{1,%d}" % HOST_MAX),
        "join_id": regex("join_id", r"[0-9a-f]{16}"),
        "slot": form("slot", lambda v: isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 64),
        "tag": regex("tag", "v" + _VER),
        "tag_or_empty": regex("tag_or_empty", "(v" + _VER + ")?"),
        "digest_or_empty": regex("digest_or_empty", r"([0-9a-f]{64})?"),
        "upd_id": regex("upd_id", r"[0-9a-f]{8}"),
        "rekey_id": regex("rekey_id", r"[0-9a-f]{12}"),
        "run": text("run", 32),
        "key_fp": regex("key_fp", r"([0-9a-f]{4} [0-9a-f]{4})?"),
        "conf_text": form("conf_text", lambda v: isinstance(v, str) and len(v) <= CONF_MAX),
        "zblob": form("zblob", lambda v: isinstance(v, str) and len(v) <= MAX_LINE and _B64.fullmatch(v) is not None),
        "sealed": form("sealed", lambda v: isinstance(v, str) and 0 < len(v) <= _SEALED_MAX and len(v) % 2 == 0
                       and _HEXS.fullmatch(v) is not None),
        "gw1_token": form("gw1_token", lambda v: isinstance(v, str) and len(v) <= _GW1_MAX
                          and _GW1.fullmatch(v) is not None),
        "nets_space": nets_space, "sections": sections, "section_prints": section_prints, "adapters": adapters,
        "ask_what": enum("ask_what", kinds.ASK_WHAT), "keep_why": enum("keep_why", kinds.KEEP_WHY),
        "rekey_auto": enum("rekey_auto", kinds.REKEY_AUTO), "rekey_ack": enum("rekey_ack", kinds.REKEY_ACK),
        "rekey_keys": enum("rekey_keys", kinds.REKEY_KEYS), "join_why": enum("join_why", kinds.JOIN_WHY),
        "upd_why": enum("upd_why", kinds.UPD_WHY),
        # перечень состояний даёт отправитель: незнакомое (более новый выпуск линии) проходит, набор его пропускает
        "upd_state": regex("upd_state", r"[a-z_]{1,32}"),
        "snapshot": snap, "snapshot_delta": snap,
        **{f"sec_{name}": section(name) for name in doc.SECTIONS},
        "section_reasons": section_reasons,
        "reason_lists": reason("lists"), "reason_own": reason("own"), "reason_svc": reason("svc"),
        "reason_rekey": reason("rekey"), "reason_upd": reason("upd"), "reason_rst": reason("rst"),
        "keep_items": keep_items, "keep_traffic": keep_traffic, "own_events": own_events, "own_items": own_items,
        "own_upto": own_upto, "own_rejects": own_rejects, "svc_items": svc_items, "part": part, "quorum": quorum,
        "u42": u42,
    }
    if set(t) != set(FORM_NAMES):                      # таблица и перечень имён — одно и то же (ошибка словаря)
        raise RuntimeError(sorted(set(t) ^ set(FORM_NAMES)))
    return t


_B64U: Final = re.compile(r"[A-Za-z0-9_-]+")
_B64: Final = re.compile(r"[A-Za-z0-9+/]*={0,2}")
_HEXS: Final = re.compile(r"[0-9a-f]+")
_GW1: Final = re.compile(r"GW1:[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
_GW1_MAX: Final = 4096
_SEALED_MAX: Final = 32 * 1024
_ENVELOPE: Final = frozenset({"t", "seq", "ts", "_"})
