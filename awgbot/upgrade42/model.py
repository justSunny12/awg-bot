"""model.py — типы, коды и сроки переходного пакета 4.2.x → 5.0.0.

Коды причин — закрытые перечни ниже: ими говорят журналы (`journal.py`), события (`events.toml` части
`upgrade42`), строки терминала и записи формы 4.2.x (`words42.py`). Русских слов здесь нет. Сроки — константы
договора (настроек у пакета нет: `SETTINGS = ()`); тесты подменяют часы, а не сроки; сжатие сроков для стенда
ВМ договором не задано.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.slots.model import SlotId, Version
from awgbot.proto.types import Max, Min, Moment

# ── имена ────────────────────────────────────────────────────────────────────
RunId = Annotated[str, Min(8), Max(8)]           # номер хода: 8 строчных hex (как `new_id` 4.2.0)
CmdId = Annotated[str, Min(8), Max(8)]           # номер команды `upd` участнику: 8 строчных hex
Tag = Annotated[str, Max(24)]                    # «v5.0.0» / «v4.2.0» — как пишет 4.2.0
Name42 = Annotated[str, Max(64)]                 # имя шлюза так, как его показывал 4.2.0 (`_gw_name`)

Role = Literal["server", "gateway"]
# откуда ход: button — кнопкой 4.2.0 (есть запись хода 4.2.0); terminal — `awg-bot update` на сервере 4.2.x;
# card — кнопка голой карточки (один шлюз); back — ручной возврат `awg-bot rollback` в срок снимка данных
HodWhy = Literal["button", "terminal", "card", "back"]

# ── ход сервера (`journal.Hod.phase`) ───────────────────────────────────────
# server — перенос сделан, части стартуют; server_up — «жив» (агент готов, бот назвал себя после ответа Telegram);
# knock — ждём стука каждого участника; gateways — участники по одному; confirming — u42_ok всем и ждём
# confirmed; done — успех, срок снимков пошёл; failed — первая ошибка участника (событие сказано); checking —
# проверка снимков сервера и шлюзов; returning — u42_back отдан, ждём стука прежней формы; return_server —
# сторож возвращает сервер; abandoned — вернуть всех нельзя (снимок повреждён), сервер и обновлённые — на 5.0.0
Phase = Literal["server", "server_up", "knock", "gateways", "confirming", "done", "failed", "checking",
                "returning", "return_server", "abandoned"]

# ── участник на сервере (`journal.Member`) ──────────────────────────────────
# вперёд: queued — ждёт очереди; sent — `upd` назначен, ждём стука и ответа; accepted — шлюз 4.2.0 принял
# (идёт его первая половина); updating — сессия прежней формы кончилась (шлюз остановил 4.2.0 либо обрыв);
# waiting — шлюз 5.0.0 со снимком, аренда продлевается; confirmed — шлюз подтвердил `u42_ok`; failed — отказ
Fwd = Literal["queued", "sent", "accepted", "updating", "waiting", "confirmed", "failed"]
# возврат (только у обновлённых: waiting, confirmed): asked — `u42_check` отдан; ready / bad / none — ответ;
# offline — не на связи на проверке (вернётся сам); told — `u42_back` отдан; returned — постучался прежней
# формой; unreturned — 15 минут без стука
Back = Literal["", "asked", "ready", "bad", "none", "offline", "told", "returned", "unreturned"]
# не участник с самого начала (голая карточка): не на связи; без `upd1`; сборка не из выпуска; без устройства
BareWhy = Literal["offline", "no_upd1", "not_release", "no_device"]

# ── шлюз 5.0.0 со снимком (`journal.GwJournal.state`) ───────────────────────
# started — вторая половина идёт (G3–G6); waiting — ждёт подтверждения, аренда; confirmed — подтверждён, снимок
# держится до `keep_until`; returning — решено вернуться (сторож исполняет); returned — вернулся (запись
# остаётся в снимке не вечно: возврат её стирает вместе с каталогом)
GwState = Literal["started", "waiting", "confirmed", "returning", "returned"]
# почему шлюз возвращается: lease — аренда вышла без подтверждения; server42 — сервер говорит словом 4.2.x;
# command — `u42_back` сервера
GwBackWhy = Literal["lease", "server42", "command"]

# ── коды причин ──────────────────────────────────────────────────────────────
# отказ начать (сервер: S1, S1a, S2; шлюз: G2) — ничего не изменено, прежний код на месте
PreWhy = Literal[
    "version",          # S1: прежний код не 4.2.x
    "moving_out",       # S1: пользователи и бот этого сервера у второго сервера (или едут)
    "moving_in",        # S1: здесь пользователи и бот второго сервера
    "reserve",          # S1: резерв не удалён
    "joining",          # S1 / G2: идёт подключение шлюза
    "rekey",            # S1 / G2: идёт смена ключей линка
    "fw_trial",         # S1: идёт проверка входа файервола
    "awg_move",         # S1: идёт переезд профилей на другое поколение
    "space",            # S1 / G2: мало места
    "unknown_data",     # S1 / G2: в данных 4.2.x незнакомое (имя — полем, без значения)
    "not_release",      # S1 / G2: архив не сверен с выпуском, номер версии у терминала не набран
    "no_phrase",        # S1: ключевая фраза копий не задана
    "copy",             # S2: сборщик копии 4.2.0 отказал (его строка — текстом системы)
    "invite",           # S1a: приглашение резерва не отменилось (что осталось — `InviteLeft`)
    "uplink",           # G2: идёт транзакция аплинка
    "link_txn",         # G2: идёт транзакция документа (env + link)
    "server42",         # G2: сервер AWG говорит словом 4.2.x
    "server_unknown",   # G2: сервер AWG не ответил на пробу — «не узнать», не начинаем
    "reboot",           # перезагрузка посреди второй половины до снимка
    "internal",         # программа пакета упала (строка — текстом системы)
]
InviteLeft = Literal["record", "link", "unit"]  # что осталось после отмены приглашения 4.2.0
# шаг после снимка данных — возврат по снимку (сервер S3–S9, шлюз G3–G6) и почему хост вернулся сам
StepWhy = Literal[
    "snap",             # снимок не снялся или не прошёл проверку (S3/G3) — возврат кода, как до снимка
    "env",              # шаги 5.0.0: пользователи, окружение, юниты, наборы, модуль ядра (S5/G4)
    "move",             # перенос или его сверка (S6/G5)
    "start",            # части 5.0.0 не поднялись за 120 с (S7/G6)
    "alive",            # «жив» не пришёл за 10 минут (S9)
    "reboot",           # перезагрузка посреди второй половины после снимка
    "agent_dead",       # такт хода старше 15 минут
    "lease",            # шлюз: аренда вышла без подтверждения
    "server42",         # шлюз: сервер говорит словом 4.2.x
    "command",          # шлюз: `u42_back`
    "hod",              # сервер: ход не удался — шлюзы вернулись, теперь сервер
    "back",             # сервер: ручной возврат
    "internal",
]
# неудача участника — причина события `evt_upgrade42_failed` (перевод слов 4.2.0 — `reasons.py`)
MemberWhy = Literal[
    # слова шлюза 4.2.0
    "gw_version", "gw_floor", "gw_github", "gw_not_release", "gw_no_release", "gw_meta", "gw_barrier",
    "gw_digest", "gw_generation", "gw_needs_main", "gw_no_step", "gw_rekey", "gw_busy", "gw_download",
    "gw_not_applied", "gw_silent_agent",
    # вторая половина 5.0.0 на шлюзе (её слова пакет пишет в базу 4.2.0 при возврате — переводятся точно)
    "gw_pre",            # отказ G2 (код — `pre`, `PreWhy`)
    "gw_step",           # отказ после снимка (код — `step`, `StepWhy`)
    # сроки хода
    "no_knock",          # не постучался за 15 минут после старта сервера
    "silent",            # 15 минут без сессии любой формы
    "no_answer",         # стучится, а на `upd` не ответил за 30 минут
    "stuck",             # на связи, а обновление не идёт 60 минут от принятия
    "said",              # шлюз ответил неузнанной строкой (как есть — текстом системы)
]
# возврат не начат или не дошёл
BackWhy = Literal["server_snap", "gw_snap", "gw_none", "server_failed"]
# часть снимка данных (`slepok.sh`, каталоги снимка) — что именно испорчено
SnapPart = Literal["code", "env", "etc", "data", "awg", "gwsides", "gwetc", "gwvar", "units", "sbin", "extra",
                   "inv", "meta"]

# ── сроки (секунды) ──────────────────────────────────────────────────────────
KNOCK_S: Final = 15 * 60             # knock: каждый участник постучался за столько от server_up
SENT_SILENT_S: Final = 15 * 60       # sent: столько без стука — «молчит»
SENT_ANSWER_S: Final = 30 * 60       # sent: стучится, а ответа на `upd` нет — «не ответил»
ACCEPTED_CLOSE_S: Final = 5 * 60     # accepted: сессию прежней формы закрыть, шлюз переоткроет и отчитается
STUCK_S: Final = 60 * 60             # accepted/updating: от первого `accepted` до waiting не дольше
UPDATING_SILENT_S: Final = 15 * 60   # updating: столько без сессии любой формы — «молчит»
LEASE_START_S: Final = 45 * 60       # шлюз: аренда от G7
LEASE_EXTEND_S: Final = 30 * 60      # сервер: `u42_wait{until = сейчас + столько}`
WAIT_EVERY_S: Final = 5 * 60         # сервер: повтор `u42_wait` всем waiting, сдвиг ± 40 %
WAIT_JITTER: Final = 0.4
LEASE_BOOT_FLOOR_S: Final = 10 * 60  # шлюз: после загрузки остаток аренды не меньше (от синхронизации часов)
SELF_CONFIRM_S: Final = 10 * 60      # шлюз: сессия 5.x открыта столько без единого `u42_*` — подтвердить себя
SERVER42_GAP_S: Final = 60           # шлюз: два слова 4.2.x не ближе этого — возврат по виду сервера
CONFIRM_S: Final = 30 * 60           # confirming: ждать `confirmed` всех
ALIVE_S: Final = 10 * 60             # server → server_up: «жив» за столько от S9
BEAT_EVERY_S: Final = 60             # такт хода пишет `beat` не реже
BEAT_STALE_S: Final = 15 * 60        # сторож: `beat` старше — агент умер посреди хода
CHECK_S: Final = 5 * 60              # checking: ответ на `u42_check` и сторожа на проверку снимка сервера
BACK_KNOCK_S: Final = 15 * 60        # returning: стук прежней формы каждого — не дольше
BACK_TOLD_S: Final = 60              # итог перед возвратом сервера — ждём доставки ботом не дольше
INVITE_LISTEN_S: Final = 2 * 60      # S1a: слушать стук принявшего
TABLES_WAIT_S: Final = 2 * 60        # S8: подтверждение таблиц 5.0.0 после готовности агента
START_WAIT_S: Final = 120            # S7/G6: готовность агента
KEEP_S: Final = 7 * 24 * 3600        # срок снимков после подтверждения успеха
PROBE_S: Final = 15                  # G2: ответ сервера на пробу (как `FIRST_LINE_S` 4.2.0)

# ── вид для бота и терминала (`api.state`) ──────────────────────────────────
@dataclass(frozen=True)
class MemberView:
    slot: SlotId
    name: Name42
    fwd: Fwd
    back: Back
    transit: bool                    # через него шёл VPN-транзит на миг переноса (обновляется первым)
    why: MemberWhy | None            # только у failed


@dataclass(frozen=True)
class BareView:
    slot: SlotId
    name: Name42
    why: BareWhy


@dataclass(frozen=True)
class View:
    """Ход переезда глазами бота и терминала. `None` у `api.state` — журнала нет (переезда не было или срок
    снимков вышел и журнал стёрт)."""
    run: RunId
    why: HodWhy
    phase: Phase
    tag: Tag                         # «v5.0.0»
    from_tag: Tag                    # «v4.2.0»
    members: tuple[MemberView, ...]
    bare: tuple[BareView, ...]
    keep_until: Moment | None        # до какого момента можно `awg-bot rollback` (только после done)
    version42: Version               # выпуск 4.2.x сервера до обновления


SETTINGS: Final = ()

__all__ = ["ACCEPTED_CLOSE_S", "ALIVE_S", "BACK_KNOCK_S", "BACK_TOLD_S", "BEAT_EVERY_S", "BEAT_STALE_S", "Back",
           "BackWhy", "BareView", "BareWhy", "CHECK_S", "CONFIRM_S", "CmdId", "Fwd", "GwBackWhy", "GwState",
           "HodWhy", "INVITE_LISTEN_S", "InviteLeft", "KEEP_S", "KNOCK_S", "LEASE_BOOT_FLOOR_S", "LEASE_EXTEND_S",
           "LEASE_START_S", "MemberView", "MemberWhy", "Name42", "PROBE_S", "Phase", "PreWhy", "Role", "RunId",
           "SELF_CONFIRM_S", "SENT_ANSWER_S", "SENT_SILENT_S", "SERVER42_GAP_S", "SETTINGS", "START_WAIT_S",
           "STUCK_S", "SnapPart", "StepWhy", "TABLES_WAIT_S", "Tag", "UPDATING_SILENT_S", "View", "WAIT_EVERY_S",
           "WAIT_JITTER"]
