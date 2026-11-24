"""kinds.py — словарь слов канала конфигурации сервер ↔ шлюз (форма одна).

Одно слово — одна строка конверта GL1 (`wire/envelope.py`) с телом JSON: вид `t`, номер `seq`, время `ts`
(справочное) и поля вида. Словарь — данные: по нему собирают и разбирают тела оба конца, из него строится
эталон `tests/wire/kinds.json` (сторож «словарь = эталон»). Поля вне словаря приёмник пропускает молча;
необязательное поле при отсутствии значит «не знаю», а не «нет». Обязательное поле не по форме — слово
отброшено целиком строкой журнала (сессия цела), кроме первых слов сторон (`hello`, `role`, `join_eph`,
`need_release`) и слов сопряжения — там разрыв.

Первое слово и линия выпусков. Первое слово каждой стороны формы 5.x несёт постоянную часть, которая не
меняется между линиями: вид первого слова стороны, выпуск и линию совместимости — шлюз `hello` (`agent`, `line`),
сервер `role` или `join_eph` (`server`, `line`), отказ `need_release` (`need`, `line`); нонс стороны — полем
`nonce`, как у всех первых слов конверта (`wire/envelope.py`). Их читает `first` ДО разбора остального тела.
Отказ сопряжения `join_refused` — тоже постоянная часть стороны сервера, но без выпуска и линии: вид и код причины
`why`; его читает шлюз любой линии (заявку закрыли — шлюзу надо это узнать, а не молча закрыть сессию).
Своя линия и свой выпуск — `awgbot/proto/release.py` (`LINE`, `VERSION`); сравнивает транспорт стороны.
- Форма 5.x, линия своя — обычный разбор (`parse`).
- Форма 5.x, линия другая — сторона другой линии: сервер отвечает шлюзу одним словом `need_release` и
  закрывает сессию; шлюз, получивший `need_release` или первое слово сервера другой линии, закрывает сессию сам.
- Подпись сошлась, а постоянной части формы 5.x нет («чужая форма», `first` → `None`) — слово не разбирается и
  не отвечается: сторона закрывает соединение молча (что из него можно узнать, знает только поставщик порта
  чужой формы, если он привязан: `slots.ForeignHello`, `gw.channel.ForeignServer`). Ответ словом своей формы такой
  стороне не шлётся никогда: незнакомое подписанное слово она приняла бы за начало сессии.
Стороны одной линии знают одни и те же слова; возможностей-флагов нет: то, что у стороны бывает или не бывает
по обстановке, — поля её слов (копия настроек шлюза — поля `keep_*` в `hello`; бот шлюза — адаптеры снимка).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final, Literal, Mapping, cast

Json = None | bool | int | str | list["Json"] | dict[str, "Json"]
Body = Mapping[str, Json]                        # тело слова по словарю

Side = Literal["gateway", "server"]              # кто шлёт
Family = Literal["session", "snapshot", "cfg", "lists", "own", "svc", "keep", "rekey", "join", "claim",
                 "upd", "quorum", "restore", "u42"]
Phase = Literal["first", "live", "join"]         # first — первое слово стороны; join — и в сессии сопряжения
Kind = Literal[
    "hello", "role", "need_release", "ask", "snap", "delta", "cfg", "cfg_ack",
    "lists", "lists_part", "lists_ok", "lists_ack", "own_ev", "own_set", "own_ack",
    "svc", "peer_svc", "peer_svc_ack", "keep", "keep_ok", "keep_none", "keep_back",
    "link_next", "link_go", "link_cancel", "link_ack", "link_done",
    "join_eph", "join_ok", "join_wrong", "join_refused", "join_done", "join_done_ok", "installed",
    "claim", "upd", "upd_commit", "upd_revert", "upd_ack",
    "qask", "qtake", "qrel", "qneed", "qpause", "qstate", "qview", "qtake_ok", "qtake_no", "rst_part", "rst_done",
    "u42_state", "u42_wait", "u42_ok", "u42_check", "u42_back"]
# поля `hello`, которые кладут части шлюза (отпечатки применённого, копия настроек, сопряжение); значение — Json.
# Переход `u42` полей в `hello` не кладёт: его состояние — слово `u42_state`, первое слово части после `opened`
HelloPart = Literal["lists_hash", "svc_hash", "own_hash", "keep_hash", "keep_new", "keep_fresh", "join", "eph", "host"]


@dataclass(frozen=True)
class F:
    """Поле слова: форма (имя из `forms.FORM_NAMES`) и обязательность."""
    form: str
    need: bool = True


@dataclass(frozen=True)
class Word:
    side: Side
    family: Family
    fields: Mapping[str, F] = field(default_factory=dict)
    pad: int = 0                                 # кратность добивки строки (0 — без добивки)
    phase: tuple[Phase, ...] = ("live",)


@dataclass(frozen=True)
class Message:
    """Разобранное слово: вид и тело по словарю (поля вне словаря отброшены, формы приведены)."""
    kind: Kind
    body: Mapping[str, Json]


WORDS: Final[Mapping[Kind, Word]] = {
    # ── сессия ───────────────────────────────────────────────────────────────
    "hello": Word("gateway", "session", phase=("first", "join"), fields={
        "proto": F("int"), "agent": F("ver"), "line": F("ver"), "nonce": F("nonce"),
        "lists_hash": F("hex64_or_empty"), "svc_hash": F("hex64_or_empty"), "own_hash": F("hex64_or_empty"),
        # копия настроек: поля есть только вне сопряжения и после первого полного старта шлюза — их нет, и
        # копией настроек в этой сессии не обмениваются
        "keep_hash": F("hex16_or_empty", need=False), "keep_new": F("bool", need=False),
        "keep_fresh": F("bool", need=False),
        # только сессия сопряжения (подписана ключом из закрытого ключа токена)
        "join": F("join_id", need=False), "eph": F("b64key", need=False), "host": F("host63", need=False)}),
    "role": Word("server", "session", phase=("first", "live"), fields={
        "nonce": F("nonce", need=False),         # только первым словом сервера в сессии
        "active": F("bool"), "standby": F("bool"), "name": F("label"), "lan_virtual": F("nets_space"),
        "server": F("ver"), "line": F("ver"), "adapters": F("adapters")}),
    # шлюзу формы 5.x другой линии — единственное слово сервера, после него сессия закрыта: `need` — выпуск
    # этого сервера, `line` — его линия (кому обновляться, решает шлюз сравнением линий); стороне чужой формы
    # не шлётся (`first` → `None`: соединение закрывается молча)
    "need_release": Word("server", "session", phase=("first", "join"), fields={
        "nonce": F("nonce"), "need": F("ver"), "line": F("ver")}),
    "ask": Word("server", "session", fields={"what": F("ask_what")}),
    # ── снимок шлюза ─────────────────────────────────────────────────────────
    "snap": Word("gateway", "snapshot", pad=512, fields={"*": F("snapshot")}),   # поля — snapshot.FIELDS
    "delta": Word("gateway", "snapshot", pad=256, fields={"*": F("snapshot_delta"), "rev": F("int")}),
    # ── документ конфигурации ────────────────────────────────────────────────
    "cfg": Word("server", "cfg", pad=512, fields={
        "gen": F("int"), "hash": F("hex16"), "server": F("sec_server", need=False), "env": F("sec_env", need=False),
        "link": F("sec_link", need=False), "mail": F("sec_mail", need=False),
        "admin": F("sec_admin", need=False), "bot": F("sec_bot", need=False), "uplink": F("sec_uplink", need=False),
        "reserve": F("sec_reserve", need=False), "quorum": F("sec_quorum", need=False)}),
    "cfg_ack": Word("gateway", "cfg", fields={
        "gen": F("int"), "hash": F("hex16"), "applied": F("sections"), "wait": F("section_prints"),
        "declined": F("section_prints"), "failed": F("section_reasons"), "retry": F("bool", need=False)}),
    # ── фиды локальной сети ──────────────────────────────────────────────────
    "lists": Word("server", "lists", fields={"hash": F("hex64"), "z": F("zblob")}),
    "lists_part": Word("server", "lists", fields={"hash": F("hex64"), "i": F("int"), "n": F("int"), "z": F("zblob")}),
    "lists_ok": Word("server", "lists", fields={"hash": F("hex64")}),
    "lists_ack": Word("gateway", "lists", fields={"hash": F("hex64"), "ok": F("bool"),
                                                 "why": F("reason_lists", need=False)}),
    # ── свои списки ──────────────────────────────────────────────────────────
    "own_ev": Word("gateway", "own", fields={"run": F("run"), "ev": F("own_events")}),
    "own_set": Word("server", "own", fields={
        "gen": F("str32"), "ver": F("int"), "hash": F("hex64"), "items": F("own_items"), "upto": F("own_upto"),
        "rej": F("own_rejects")}),
    "own_ack": Word("gateway", "own", fields={"hash": F("hex64"), "ok": F("bool"), "n": F("int"),
                                             "why": F("reason_own", need=False)}),
    # ── службы за шлюзами ────────────────────────────────────────────────────
    "svc": Word("gateway", "svc", fields={"items": F("svc_items")}),
    "peer_svc": Word("server", "svc", fields={"hash": F("hex64_or_empty"), "items": F("svc_items")}),
    "peer_svc_ack": Word("gateway", "svc", fields={"hash": F("hex64_or_empty"), "ok": F("bool"), "n": F("int"),
                                                  "why": F("reason_svc", need=False)}),
    # ── копия настроек шлюза ─────────────────────────────────────────────────
    "keep": Word("gateway", "keep", fields={   # только после ответа сервера на поля `keep_*` привета
        "v": F("int"), "hash": F("hex16"), "at": F("moment"), "items": F("keep_items"),
        "traffic": F("keep_traffic", need=False)}),
    "keep_ok": Word("server", "keep", fields={"hash": F("hex16_or_empty")}),
    "keep_none": Word("server", "keep"),
    "keep_back": Word("server", "keep", fields={
        "hash": F("hex16"), "at": F("moment"), "from": F("moment"), "items": F("keep_items"),
        "traffic": F("keep_traffic", need=False), "why": F("keep_why"), "other": F("bool", need=False)}),
    # ── смена ключей линка ───────────────────────────────────────────────────
    "link_next": Word("server", "rekey", phase=("live", "join"), fields={
        "id": F("rekey_id"), "fp": F("key_fp"), "auto": F("rekey_auto", need=False),
        "conf": F("conf_text", need=False),      # обычная сессия
        "box": F("sealed", need=False)}),        # сессия сопряжения: {"conf": …} под ключом сопряжения
    "link_go": Word("server", "rekey", phase=("live", "join"), fields={"id": F("rekey_id")}),
    "link_cancel": Word("server", "rekey", fields={"id": F("rekey_id")}),
    "link_ack": Word("gateway", "rekey", phase=("live", "join"), fields={
        "id": F("rekey_id"), "state": F("rekey_ack"), "why": F("reason_rekey", need=False)}),
    "link_done": Word("gateway", "rekey", fields={"id": F("rekey_id"), "ok": F("bool"), "keys": F("rekey_keys")}),
    # ── сопряжение (стороны одной линии; шлюзу другой линии — need_release) ─────
    "join_eph": Word("server", "join", phase=("first", "join"), fields={
        "nonce": F("nonce"), "server": F("ver"), "line": F("ver"), "eph": F("b64key"), "slot": F("slot"),
        "slot_name": F("label"), "until": F("moment"), "accepted": F("bool", need=False)}),
    "join_ok": Word("server", "join", phase=("join",), fields={"box": F("sealed")}),   # check.check_join_box
    "join_wrong": Word("server", "join", phase=("join",), fields={"left": F("int")}),
    "join_refused": Word("server", "join", phase=("first", "join"), fields={
        "nonce": F("nonce", need=False), "why": F("join_why")}),
    "join_done": Word("gateway", "join", fields={"id": F("join_id")}),
    "join_done_ok": Word("server", "join", fields={"id": F("join_id")}),
    "installed": Word("gateway", "join"),
    # ── пометка устройства шлюзом ────────────────────────────────────────────
    "claim": Word("gateway", "claim", fields={"token": F("gw1_token")}),
    # ── набор обновлений (правило — updates; здесь форма) ────────────────────
    "upd": Word("server", "upd", fields={
        "id": F("upd_id"), "target": F("tag"), "digest": F("digest_or_empty"), "hold": F("bool"), "tries": F("int"),
        "why": F("upd_why")}),
    "upd_commit": Word("server", "upd", fields={"id": F("upd_id")}),
    "upd_revert": Word("server", "upd", fields={"id": F("upd_id"), "to": F("tag")}),
    "upd_ack": Word("gateway", "upd", fields={
        "id": F("upd_id"), "state": F("upd_state"), "step": F("tag_or_empty"), "version": F("ver"),
        "why": F("reason_upd", need=False)}),
    # ── кворум (форма полей — agent/wire/quorum; здесь вид, сторона, добивка) ─
    "qask": Word("server", "quorum", fields={"*": F("quorum")}),
    "qtake": Word("server", "quorum", fields={"*": F("quorum")}),
    "qrel": Word("server", "quorum", fields={"*": F("quorum")}),
    "qneed": Word("server", "quorum", fields={"*": F("quorum")}),
    "qpause": Word("server", "quorum", fields={"*": F("quorum")}),
    "qstate": Word("server", "quorum", fields={"*": F("quorum")}),
    "qview": Word("gateway", "quorum", pad=256, fields={"*": F("quorum")}),
    # ответ шлюза на `qtake{how: vote}` своего сервера — кандидата своего возврата из отъезда
    "qtake_ok": Word("gateway", "quorum", pad=256, fields={"*": F("quorum")}),
    "qtake_no": Word("gateway", "quorum", pad=256, fields={"*": F("quorum")}),
    # ── резервная копия сервера из чата бота шлюза (правило — backups) ───────
    "rst_part": Word("gateway", "restore", fields={"*": F("part")}),   # поля части — relay.py
    "rst_done": Word("server", "restore", fields={"id": F("str16"), "ok": F("bool"),
                                                 "why": F("reason_rst", need=False)}),
    # ── u42: переход 4.2.x → 5.0.0 — ЗАКРЫТАЯ СТРОКА СЛОВАРЯ (переходный пакет `awgbot/upgrade42/`; снимается
    #    вместе с пакетом следующим выпуском). Канал слова только возит: формы тел — `upgrade42/wire.py`, здесь —
    #    вид, сторона и общий потолок тела (форма `u42`); на сервере тело принимает и отдаёт `Rider` семейства
    #    `u42`, на шлюзе — часть `u42` (`gw.channel.Part`). Поля в `hello` у семейства нет: состояние шлюза
    #    часть `u42` шлёт словом `u42_state` первым из `Part.opened`; сервер отдаёт его исполнителю семейства, как
    #    любое слово сессии. Исполнителя нет — слова семейства пропускаются, как незнакомый вид ──
    "u42_state": Word("gateway", "u42", fields={"*": F("u42")}),
    "u42_wait": Word("server", "u42", fields={"*": F("u42")}),
    "u42_ok": Word("server", "u42", fields={"*": F("u42")}),
    "u42_check": Word("server", "u42", fields={"*": F("u42")}),
    "u42_back": Word("server", "u42", fields={"*": F("u42")}),
}

# перечни значений полей-слов (формы с тем же именем в forms.FORM_NAMES)
ASK_WHAT: Final = ("snap",)
KEEP_WHY: Final = ("same", "device", "restore")  # та же машина / другое устройство в слоте / после восстановления сервера
REKEY_AUTO: Final = ("i1", "join")               # без вопроса человеку: довоз I1; смена после кода сопряжения
REKEY_ACK: Final = ("asked", "ready", "declined")
REKEY_KEYS: Final = ("new", "old")
JOIN_WHY: Final = ("gone", "bad", "sessions", "code", "cancel", "expired")
UPD_WHY: Final = ("fleet", "catchup")
# перечень даёт отправитель (`gw.upd.model.AckState`); набор незнакомое пропускает
UPD_STATE: Final = ("accepted", "done", "refused", "failed", "rolled_back", "reverted", "revert_failed")

# unknown_kind — вид не из словаря; side — вид шлёт другая сторона; missing — нет обязательного поля; form — поле
# не по форме (`field` — какое)
WordWhy = Literal["unknown_kind", "side", "missing", "form"]


class WordError(ValueError):
    def __init__(self, why: WordWhy, field_name: str = "") -> None:
        super().__init__(why)
        self.why: WordWhy = why
        self.field = field_name


@dataclass(frozen=True)
class First:
    """Постоянная часть первого слова стороны формы 5.x: вид, выпуск и линия совместимости стороны; у отказа
    сопряжения `join_refused` выпуска и линии нет (пусто) — есть код причины `why`."""
    kind: Kind
    version: str
    line: str
    why: str = ""


def first(sender: Side, raw: Mapping[str, Json]) -> First | None:
    """Первое слово стороны (после `envelope.unpack`) — только постоянная часть, ДО разбора остального тела:
    шлюз — `hello` (`agent`, `line`), сервер — `role`, `join_eph` (`server`, `line`) и `need_release` (`need`,
    `line`); выпуск и линия — по форме `ver`. Сервер в сессии сопряжения может ответить и `join_refused`: его
    постоянная часть — вид и код причины `why` (`[a-z_]{1,32}`; код вне `JOIN_WHY` — от более новой линии, его
    показывают общими словами), выпуска и линии в нём не требуется — отказ доходит до шлюза любой линии
    (`First(kind="join_refused", version="", line="", why=…)`). `None` — чужая форма: подпись сошлась, а постоянной
    части нет (вид не из первых слов этой стороны, нет выпуска или линии, они не по форме); такое слово дальше не
    разбирается и не отвечается. Сравнивает линии зовущий (транспорт канала стороны, своя линия —
    `proto/release.LINE`)."""
    kind = raw.get("t")
    if sender == "server" and kind == "join_refused":
        why = raw.get("why")
        if not isinstance(why, str) or _WHY.fullmatch(why) is None:
            return None
        return First(kind="join_refused", version="", line="", why=why)
    field_name = _FIRST[sender].get(kind) if isinstance(kind, str) else None
    if field_name is None:
        return None
    version, line = raw.get(field_name), raw.get("line")
    if not isinstance(version, str) or not isinstance(line, str):
        return None
    if _VER.fullmatch(version) is None or _VER.fullmatch(line) is None:
        return None
    return First(kind=cast(Kind, kind), version=version, line=line)


def build(kind: Kind, body: Mapping[str, Json]) -> dict[str, Json]:
    """Тело слова к отправке: поля по словарю, формы проверены. Поле не по форме — `WordError("form", …)`
    (ошибка отправителя)."""
    word = WORDS[kind]
    out: dict[str, Json] = {}
    for name, f in word.fields.items():
        if name == "*":
            rest = {k: v for k, v in body.items() if k not in word.fields}
            out.update(_star(f.form, kind, rest))
            continue
        if name not in body:
            if f.need:
                raise WordError("missing", name)
            continue
        try:
            out[name] = forms.take(f.form, body[name])
        except forms.FormError:
            raise WordError("form", name) from None
    return out


def parse(sender: Side, raw: Mapping[str, Json]) -> Message:
    """Принятое тело (после `envelope.unpack`; у первого слова — после сверки линий по `first`) — в слово: вид
    известен и шлёт его `sender`, обязательные поля на месте и по форме, необязательные не по форме
    отброшены, поля вне словаря отброшены. Отказ — `WordError`."""
    kind = raw.get("t")
    if not isinstance(kind, str) or kind not in WORDS:
        raise WordError("unknown_kind")
    word = WORDS[cast(Kind, kind)]
    if word.side != sender:
        raise WordError("side")
    out: dict[str, Json] = {}
    for name, f in word.fields.items():
        if name == "*":
            rest = {k: v for k, v in raw.items() if k not in word.fields and k not in _ENVELOPE}
            try:
                out.update(_star(f.form, cast(Kind, kind), rest))
            except WordError:
                raise WordError("form", name) from None
            continue
        if name not in raw:
            if f.need:
                raise WordError("missing", name)
            continue
        try:
            out[name] = forms.take(f.form, raw[name])
        except forms.FormError:
            if f.need:
                raise WordError("form", name) from None
    return Message(kind=cast(Kind, kind), body=out)


def kinds(sender: Side) -> tuple[Kind, ...]:
    """Виды, которые шлёт сторона, — для эталона и для счёта незнакомых слов."""
    return tuple(k for k, w in WORDS.items() if w.side == sender)


def family(kind: Kind) -> Family:
    return WORDS[kind].family


def _star(form: str, kind: Kind, rest: Mapping[str, Json]) -> dict[str, Json]:
    """Поле «*» — форма над всем телом, кроме названных полей; вид идёт в тело (его читают слова кворума)."""
    try:
        got = forms.take(form, {**rest, "t": kind})
    except forms.FormError:
        raise WordError("form", "*") from None
    if not isinstance(got, dict):
        raise WordError("form", "*")
    return {k: v for k, v in got.items() if k not in _ENVELOPE}


_ENVELOPE: Final = frozenset({"t", "seq", "ts", "_"})
_VER: Final = re.compile(r"[0-9]{1,4}(\.[0-9]{1,4}){2,3}")
_WHY: Final = re.compile(r"[a-z_]{1,32}")
# первое слово стороны: вид → поле выпуска (линия — поле `line`); `join_refused` — особо (без выпуска и линии)
_FIRST: Final[Mapping[Side, Mapping[str, str]]] = {
    "gateway": {"hello": "agent"},
    "server": {"role": "server", "join_eph": "server", "need_release": "need"}}


from awgbot.agent.wire.gwchan import forms  # noqa: E402 — формы берут перечни значений этого словаря
