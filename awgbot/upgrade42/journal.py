"""journal.py — файлы, которыми говорят части переходного пути: формы, писатели, чтение.

Все файлы — JSON одной записью (UTF-8, без отступов), запись — атомарно (рядом `.tmp`, `fsync`, переименование),
права — у записи `FILES`. Чтение строгое: поле вне формы, значение не по форме, незнакомая версия формы `v` —
`JournalError` (читатель решает: такт хода — строка журнала и ничего не делает до исправления; сторож — считает
журнал битым и ведёт себя как при `beat` старше срока). Формы ниже — единственные; `v = 1`.

| файл | писатель | читатель | права |
|---|---|---|---|
| `HOD` `/var/lib/awg-bot/upgrade42/hod.json` (сервер) | перенос (`cli move`, root, первая запись) → такт хода агента (`upgrade42`) | сторож (root), `cli` (root) | пользователь агента, `0600` (root читает и так) |
| `GW` `/var/lib/awg-bot/upgrade42/gw.json` (шлюз) | перенос (`cli move`) и `cli lease-start` (root) → часть канала и такт аренды агента | сторож шлюза | то же |
| `ASK` `/var/lib/awg-bot/upgrade42/ask.json` | `post.sh` (S9), сторож и `awg-bot rollback` (root, часть установщика) | такт хода / аренды агента | root, группа агента, `0640` |
| `POST` `/var/lib/awg-u42/post` | `post.sh` (строки `КЛЮЧ=значение`, не JSON) | `post.sh`, разбор при загрузке | root `0600` |
| `BACKST` `/var/lib/awg-u42/back.state` | `back.sh` (строки `STEP=R<n>`, `WHY=`, `AT=`) | `back.sh` (продолжение), сторож | root `0600` |
| `LEASE_FLOOR` `/var/lib/awg-u42/lease.floor` (шлюз) | сторож шлюза | сторож шлюза | root `0600` |
| `INVITE` `/var/lib/awg-u42/invite.json` (сервер) | `post.sh` по строке `invite42.py` | `cli move` (переносит в `Hod.invite`), сообщение отказа | root `0600` |

Как переживает перезапуск агента и перезагрузку хоста: всё состояние хода — в этих файлах; память процесса —
только сессии прежней формы и очередь взятых соединений. Такт хода на старте процесса читает `HOD` и продолжает с
записанной фазы; сроки — абсолютные моменты в записи (никаких «секунд с запуска процесса»). Сторож — юнит, после
загрузки его поднимает systemd (`awg-u42-boot.service` раньше частей, затем `awg-u42.service`), он читает
`POST`, `BACKST`, `HOD`/`GW` и решает по ним.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from awgbot.agent.slots.model import SlotId, Version
from awgbot.proto.types import Moment
from awgbot.upgrade42.model import (Back, BareWhy, BackWhy, CmdId, Fwd, GwBackWhy, GwState, HodWhy, InviteLeft,
                                    MemberWhy, Name42, Phase, PreWhy, RunId, SnapPart, StepWhy, Tag)

HOD: Final = "/var/lib/awg-bot/upgrade42/hod.json"
GW: Final = "/var/lib/awg-bot/upgrade42/gw.json"
ASK: Final = "/var/lib/awg-bot/upgrade42/ask.json"
U42_DIR: Final = "/var/lib/awg-u42"                  # каталог части установщика: снимок, копия частей, отчёты
SNAPSHOT: Final = "/var/lib/awg-u42/snapshot"        # снимок данных v4.2.x (виден человеку в терминале)
RUN: Final = "/var/lib/awg-u42/run"                  # копия части установщика и `words42.json`, переживает возврат
STAGE: Final = "/var/lib/awg-u42/stage"              # выход переноса до перестановки на места 5.0.0
WAS: Final = "/var/lib/awg-u42/was"                  # 5.0.0, отодвинутая возвратом до R9
POST: Final = "/var/lib/awg-u42/post"
BACKST: Final = "/var/lib/awg-u42/back.state"
LEASE_FLOOR: Final = "/var/lib/awg-u42/lease.floor"
INVITE: Final = "/var/lib/awg-u42/invite.json"
MOVE_REPORT: Final = "/var/lib/awg-u42/move-report.txt"
BACK_REPORT: Final = "/var/lib/awg-u42/back-report.txt"  # остаётся после возврата: README — удалить руками
COPY_DIR: Final = "/var/backups"                     # копия 4.2.x: `awg-bot-4.2-<ГГГГММДД-ЧЧММ UTC>.tgz.enc`
V: Final = 1


class JournalError(ValueError):
    """Файл не по форме: `path` — какой, `field` — первое негодное поле (без значения)."""

    def __init__(self, path: str, field: str) -> None:
        super().__init__(f"{path}: {field}")
        self.path = path
        self.field = field


# ── сервер: журнал хода ──────────────────────────────────────────────────────
@dataclass(frozen=True)
class Run42:
    """Запись хода 4.2.0 (`server_state.fleet_target`), если ход начат кнопкой: номер и живое сообщение —
    только чтобы при возврате закрыть её словами пакета (`rec42.py`). Сообщение не правится пакетом."""
    id: RunId
    has_msg: bool


@dataclass(frozen=True)
class Member:
    """Участник хода (или одиночного обновления — `card`). Порядок в `Hod.members` — порядок хода: шлюз
    VPN-транзита первым, затем по номеру слота. `transit` — `slot == Hod.transit` (пишет перенос вместе с ним)."""
    slot: SlotId
    name: Name42
    cmd: CmdId                        # номер `upd` — один на участника на весь ход
    ver42: Version                    # выпуск 4.2.x шлюза до хода (как брал 4.2.0)
    transit: bool
    fwd: Fwd
    back: Back
    since: Moment                     # вход в нынешнее `fwd` (или `back`)
    knock_at: Moment | None           # последний стук прежней формы
    asked_at: Moment | None           # первый `upd`, сданный в сокет в этом `sent`
    accepted_at: Moment | None        # первый `upd_ack accepted`
    seen5_at: Moment | None           # последнее слово `u42_state` формы 5.x
    lease_until: Moment | None        # что шлюз назвал в `u42_state.until`
    why: MemberWhy | None             # причина `failed`
    pre: PreWhy | None                # уточнение `gw_pre`
    step: StepWhy | None              # уточнение `gw_step`
    os: str                           # сырая строка шлюза (≤ 300, текст системы); пусто — нет
    run: RunId                        # ход, которому принадлежит (у `card` — свой номер)


@dataclass(frozen=True)
class Bare:
    slot: SlotId
    name: Name42
    why: BareWhy


@dataclass(frozen=True)
class Invite:
    """Отменённое на S1a приглашение резерва (по строке `invite42.py`). `told` — второй стороне сказано
    словом кнопки; `expires` — срок приглашения (у второй стороны оно погаснет само); `said` — событие уже
    выпущено (`once` «upgrade42.invite_told»)."""
    role: Literal["inviter", "acceptor"]
    peer: Name42
    told: bool
    expires: Moment | None
    said: bool


@dataclass(frozen=True)
class Failure:
    slot: SlotId | None               # `None` — не шлюз (агент умер, ручной возврат)
    why: MemberWhy | StepWhy
    os: str


@dataclass(frozen=True)
class Hod:
    """Журнал хода сервера. `beat` — такт хода не реже `BEAT_EVERY_S` (сторож: старше `BEAT_STALE_S` при фазе
    вне done/abandoned — агент умер). `keep_until` — пишет фаза done (`done_at + KEEP_S`). `back_run` — номер
    ручного возврата (своё живое сообщение). `told_back` — итог перед возвратом сервера доставлен или не
    доставляем (`after_ack`/`after_fail`). Поля переноса (`transit`, `copy_at`, `unknown`, `ssh_narrowed`, счёты) —
    только для итога; меняет их только перенос. `transit` — через какой слот шёл VPN-транзит на миг переноса
    (`None` — ни через какой): он же первый участник (`Member.transit`), а если этот шлюз не участник (голый) —
    факт остаётся только здесь."""
    v: int
    id: RunId
    why: HodWhy
    tag: Tag
    from_tag: Tag
    version42: Version
    run42: Run42 | None
    phase: Phase
    phase_at: Moment
    beat: Moment
    server_up_at: Moment | None
    members: tuple[Member, ...]
    bare: tuple[Bare, ...]
    transit: SlotId | None            # слот VPN-транзита на миг переноса (`routing_active_gateway` 4.2.x)
    cards: tuple[Member, ...]
    failed: Failure | None
    invite: Invite | None
    copy_at: Moment                   # имя файла копии 4.2.x — по этому моменту (UTC, `ГГГГММДД-ЧЧММ`)
    unknown: int                      # незнакомых ключей настроек, отложенных в `agent/unknown-4.2.yaml`
    ssh_narrowed: bool                # фильтр 4.2.x выключен и прежних ворот не было (S8)
    keep_until: Moment | None
    back_run: RunId | None
    told_back: bool
    erased: bool                      # сторож стёр снимок по сроку; событие сказано — журнал прочь


# ── шлюз: журнал шлюза ───────────────────────────────────────────────────────
@dataclass(frozen=True)
class GwJournal:
    """Шлюз 5.0.0 со снимком. `lease_until` — абсолютный срок (сторож берёт max с `LEASE_FLOOR`);
    `keep_until` — до какого момента держать снимок после подтверждения (`None` у confirmed — стереть сейчас);
    `seen42_at` — первое слово сервера 4.2.x в нынешней серии (второе не ближе `SERVER42_GAP_S` — возврат);
    `u42_at` — последнее слово `u42_*` от сервера (самоподтверждение — `SELF_CONFIRM_S` без него при открытой
    сессии формы 5.x); `check_at` — сервер спросил `u42_check`, ответ сторожа — в `ASK`."""
    v: int
    run: RunId | None                 # `None` — обновлён командой на хосте вне хода
    server: Version                   # выпуск сервера, с которым шлюз ушёл с 4.2.x (по пробе G2)
    ver42: Version
    state: GwState
    state_at: Moment
    lease_until: Moment | None
    keep_until: Moment | None
    why: GwBackWhy | None
    seen42_at: Moment | None
    u42_at: Moment | None
    check_at: Moment | None


# ── ответы сторожа и просьбы терминала (обе роли) ───────────────────────────
@dataclass(frozen=True)
class SnapCheck:
    at: Moment
    ok: bool
    part: SnapPart | None             # что испорчено (только при `ok = False`)


@dataclass(frozen=True)
class BackAsk:
    """`awg-bot rollback` попросил ручной возврат; агент ведёт его ходом `why = back`."""
    at: Moment
    run: RunId


@dataclass(frozen=True)
class BackFailed:
    """Возврат сервера не дошёл: 5.0.0 возвращена (R4⁻¹); событие `server_failed`."""
    at: Moment
    step: Literal["R3", "R4", "R5", "R6", "R7", "R8", "R9"]
    why: BackWhy
    os: str


@dataclass(frozen=True)
class Ask:
    v: int
    alive_from: Moment | None         # S9: с какого момента сторож ждёт «жив» (пишет `post.sh`)
    check: SnapCheck | None           # ответ на фазу checking (сервер) / `check_at` (шлюз)
    integrity: SnapCheck | None       # суточная проверка таймером стирания
    back: BackAsk | None
    back_failed: BackFailed | None
    erased_at: Moment | None          # снимок стёрт по сроку


def read_hod(path: str = HOD) -> Hod | None:
    """`None` — файла нет; не по форме — `JournalError`."""
    ...


def write_hod(hod: Hod, path: str = HOD) -> None:
    """Атомарно, права и владелец — по `FILES` (перенос от root ставит владельцем пользователя агента)."""
    ...


def read_gw(path: str = GW) -> GwJournal | None: ...


def write_gw(gw: GwJournal, path: str = GW) -> None: ...


def read_ask(path: str = ASK) -> Ask | None: ...


def drop(path: str) -> bool:
    """Убрать свой файл; ответ — был ли."""
    ...


__all__ = ["ASK", "Ask", "BACKST", "BACK_REPORT", "BackAsk", "BackFailed", "Bare", "COPY_DIR",
           "Failure", "GW", "GwJournal", "HOD", "Hod", "INVITE", "Invite", "JournalError", "LEASE_FLOOR",
           "MOVE_REPORT", "Member", "POST", "RUN", "Run42", "SNAPSHOT", "STAGE", "SnapCheck", "U42_DIR", "V", "WAS",
           "drop", "read_ask", "read_gw", "read_hod", "write_gw", "write_hod"]
