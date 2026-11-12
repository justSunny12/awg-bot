"""
floor.py — часть пакета reserve (см. __init__): вторая сторона пары без новой
формы канала (`id1`, common/pairid1).

Такая сторона — сервер прежнего выпуска, который ещё не обновили. Реплика и
журнал новой схемы базы его коду не читаются, поэтому ей не идут пакет,
журнал целиком, голосование и переезд кнопкой (перечень — `pairid1`), а её
такие слова здесь не действуют. Её пакет принимается без записи на диск и
подтверждается `pkg_ok`: на отказ она пересобирала бы пакет раз в несколько
минут и копила бы у себя базы слияния, которые снимает только `pkg_ok`. В `st`
её пакет называется теми же поколением и отпечатком, что она прислала, — иначе
она слала бы его снова на каждое `st`. Отметка такого пакета — отдельным
полем `bare` записи `rsv_pkg_in`: поколения пакета на верхнем уровне записи
нет, и все читатели «пакет на месте» (готовность направления, предусловия
открытия, ящики кода) видят «пакета нет».

Слово `st` ей уходит урезанным (`st_below_floor`): о себе этот сервер говорит
так, чтобы её собственная матрица сочла переезд в обе стороны невозможным, —
она узнаёт всё о второй стороне из `st`, а запреты слов здесь ей не видны.
"""
from __future__ import annotations

import logging
from typing import Any

from awgbot.common import pairid1
from awgbot.agent.reserve.pair import compat
from awgbot.agent.reserve.pair.state import _LOCK, HOSTING

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
timeutil: Any = None                                # awgbot.util.timeutil
ReservePairFloorMixin: Any = None                   # прежний класс-примесь: собирает прежний путь

NO_DATA = "данных для переезда нет"                 # те же слова, что у предусловий открытия (opening)

# Поля `st` о ходе переезда у сервера, который никого не несёт и никуда не уехал: такой стороне
# они идут этими значениями, пока эпизода нет — прошлые отметки эпизода (вид приёма, кто начал,
# рычаг возврата) ей ни к чему: её матрица всё равно говорит «не готово».
_IDLE: dict = {"out": "home", "in": "idle", "healthy": False, "can_return": False, "in_kind": "", "in_by": ""}
_IDLE_DROPPED = frozenset({"in_tg", "in_keep"})     # бот основы у меня и сорвавшийся приём — только в эпизоде


def st_below_floor(body: dict) -> dict:
    """Слово `st` второй стороне без `id1` из полного: возможности — только не требующие новой
    схемы базы (`pairid1.prior_caps`) и сама `id1`, готовность выключена, полей новой схемы и
    описателя администратора нет (`pairid1.BELOW_FLOOR_ST_DROPPED`), номер администратора — как в
    полном (без него прежний выпуск рвёт сессию). Её пакет (`pkg`) — как в полном: иначе она слала
    бы его на каждое `st`. Ход переезда — как у сервера без эпизода; эпизод, начатый до обновления и
    идущий (`out` не `home` или `in` не `idle`), — как есть: он обязан закончиться.

    `id1` в урезанном — чтобы признак «вторая сторона без новой формы» не замыкался сам на себя:
    сторона новой формы, получившая урезанное слово (её возможности здесь оказались прежними),
    по нему не сочтёт этот сервер прежним выпуском и ответит полным; прежний выпуск незнакомую
    возможность пропускает."""
    out = {k: v for k, v in body.items() if k not in pairid1.BELOW_FLOOR_ST_DROPPED}
    caps = list(body.get("caps") or [])
    out["caps"] = pairid1.prior_caps(caps) + ([pairid1.CAP] if pairid1.CAP in caps else [])
    out["ready"] = False
    if str(body.get("out") or "home") == "home" and str(body.get("in") or "idle") == "idle":
        out = {k: v for k, v in out.items() if k not in _IDLE_DROPPED}
        out.update(_IDLE)
    return out


def reserve_peer_below_floor(self) -> bool:
    """Вторая сторона назвала возможности без `id1` (по её последнему `hello`/`st`)."""
    return compat.peer_below_floor(self.reserve_peer_state())


def reserve_hello_caps_in(self, caps: list) -> None:
    """Возможности второй стороны из первого её слова обычной сессии, подписанного моим нонсом:
    у слушателя — из `hello`, когда за ним пришло такое слово (до него `hello` может быть
    повтором изнутри линка, а первое `st` слушателя собирается по возможностям `hello`
    параметром); у клиента — из её первого `st`, до того как сессия объявлена открытой. Прошлые
    возможности — из прошлой сессии: вторая сторона могла с тех пор обновиться или вернуться на
    прежний выпуск. Пустой перечень — не повод стирать известные: решит её `st`."""
    if not self.reserve_paired():
        return
    got = [str(c)[:16] for c in (caps or [])][:16]
    if not got:
        return
    with _LOCK:
        if list(self.reserve_peer_state().get("caps") or []) != got:
            self.rsv_update("rsv_peer_state", caps=got)


def reserve_pkg_in_bare(self, gen: int, fp: str) -> tuple[str, str]:
    """Целый пакет второй стороны без `id1`: на диск не ложится (открыть его здесь всё равно
    нельзя), отметка — поколение и отпечаток полем `bare`; ответ — `pkg_ok`. Зона занята её же
    гостем — отказ, как у пакета новой формы: отметку поколения, с которого гость стартовал,
    менять нельзя. Прежний пакет этой стороны (новой формы, до её возврата на прежний выпуск) и её
    хранилище событий снимаются, как при обычном снятии пакета: открыть их больше нельзя, а
    лежали бы до следующего полного пакета или снятия пары."""
    if self.reserve_in() in HOSTING:
        return "pkg_bad", "зона занята"
    self.reserve_pkg_in_drop()
    self.rsv_put("rsv_pkg_in", {"bare": {"gen": int(gen), "fp": str(fp), "at": timeutil.now_iso()}})
    log.info("резерв: пакет %s от «%s» подтверждён без записи — второй сервер без новой формы канала (id1)",
             gen, self.reserve_peer_name())
    return "pkg_ok", ""


def reserve_pkg_in_named(self) -> dict:
    """Какой пакет второй стороны называет моё `st`: записанный или принятый без записи."""
    pkg_in = self.rsv_get("rsv_pkg_in")
    bare = pkg_in.get("bare") if isinstance(pkg_in.get("bare"), dict) else None
    src = bare if bare is not None else pkg_in
    return {"gen": int(src.get("gen") or 0), "fp": str(src.get("fp") or "")}


def reserve_below_floor_refusal(self) -> str:
    """Причина отказа второй стороне без `id1` на начало переезда к себе (`go_req`, `go`,
    `released` вне возврата) — словами матрицы, если направление не готово; иначе —
    «данных нет»: её пакет здесь не записан."""
    ok, why = self.reserve_directions()["in"]
    return why if not ok and why else NO_DATA
