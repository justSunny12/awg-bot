"""lead_table.py — автомат `quorum_lead`: таблица переходов, начальная строка, проекция `LeadView`, сборка
`MachineSpec`.

Чистые правила над строкой, событием и снимком перехода (`lead_moves.Snap`); итоги — `lead_moves.py` (состав, ключи),
`lead_fence.py`, `lead_epoch.py`, `lead_tie.py`. Строки — номера целевой таблицы; буква после номера — то же правило
другим событием или его продолжение. Одно событие у нескольких строк — первая подходящая по порядку таблицы.

Машина лидера (`agent/quorum.Leader`) живёт в памяти процесса и правилам недоступна: её состояние приходит телом
`tick:quorum_leader` (`LeadTick`), а подстраивает её сборка — по строке и журналу после перехода.

Строки целевой таблицы, которые правилом не стали, и почему:
- `T05a`, `T05b`, `T13b`, `T22`, `T27b`, `T33b`, `T52`, `T54` — в итог не идут (шапка `model.py`); `T21` — носитель
  ограждения один, переписывать память нечего; `T90` — петля: пустой ответ движка;
- `T10a`, `T10b`, `T11a`, `T11b`, `T12`, `T15`, `T16`, `T18`, `T19` — целиком память машины лидера: создание и
  пересоздание (линия, отъезд, один голосующий), снятие, ограждение машины по журналу, эпоха гостя по решению;
- `T14a`, `T14b` — пересоздание машины после возврата домой — память; закрытие эпизода ограждения при журнале с
  правом записи — запись `T17`;
- `T24` — ограждение держится, пока кворум выключен только у меня и ненадолго: охрана `T23` не проходит;
- `T30` — старт, которого журнал не принял: охраны `T25`, `T26` требуют держателя-себя, отметки нет;
- `T38` — писатель роли отказал: переход откатывается целиком, отметки принятия нет;
- `T39` — эпоха вне разумного либо идёт передача кнопкой: охрана принятия не проходит (строка журнала — у сборки);
- `T43` — уход из дома по аварийному возврату — то же событие соседа `out:leaving`, что `T44`;
- `T47` — память ничьей после перезапуска: отметка в данных строки и есть эта память.

Отступления от целевой таблицы у вошедших строк:
- `T13` — у правила только запись: отметка «большинство было» прежней эпохи снимается, когда гость держит новую
  эпоху по решению; «право записи без голосов» — память машины;
- `T17` — только закрытие эпизода в данных; `T20` — только отметка `armed`;
- `T23` — и шагом `wanted` такта кворума (`T23w`): машины лидера может не быть, и её такта тогда нет;
- `T27` — уведомление и по сроку строки (`T27d`, событие движка `due`);
- `T31a`, `T31b`, `T37a`…`T37c` — из любого состояния со стоящей парой: ограждение старта при следовании не мешает
  ни принятию, ни возврату эпохи; `T32` — из любого состояния;
- `T35` — причина журнала `start`, ожидание состава — отметка `hold` в данных;
- `T40`, `T41` — шаг `adopted` такта кворума; `T42`…`T45` — события соседей (`views.LeadEvent`);
- `T50a`…`T50c` — одно правило `T50` по событию движка `unpair`;
- `T02`, `T04b` — запись предложения на диск раньше слова `qmem` и `T01`, `T02`, `T04b`, `T37b` — новое `st`
  второй стороне — дело сборки после фиксации перехода; слово `qmem` шлёт `T53` следующим шагом такта.

Сверх целевой таблицы: `T05r` (исход нового поколения ключей — событие о смене кода), `T07r` (многочлен снят —
отметка «ключи подтверждены» прочь), `T08r` (многочлен встал при неподтверждённых ключах — событие о включении),
`T23w`, `T27d`, `T37cw` (уступка гостя словом `qstate`), `T44j` (журнал передан мне мимо слова второй стороны —
отметка принятия прочь), `T46s`, `T46r`, `T46x`, `T48g` (отметка ничьей: начало эпизода, ничья вернулась, несказанная
кончилась, с какого момента её нет), `N01`, `N02` (свой зонд пробы не уходит / снова уходит).
"""
from __future__ import annotations

import sqlite3
from typing import Callable, Final, Literal, Protocol, Sequence, get_args

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.reserve.fsm.table import Due, Event, MachineSpec, Next, Row, Transition
from awgbot.agent.reserve.fsm.views import LeadEvent, LeadState, LeadView
from awgbot.agent.reserve.quorum import lead_epoch as ep
from awgbot.agent.reserve.quorum import lead_fence as fe
from awgbot.agent.reserve.quorum import lead_moves as m
from awgbot.agent.reserve.quorum import lead_tie as ti
from awgbot.agent.reserve.quorum.model import LEAD_STATES, LeadData, LeadFacts, LeadTableEvent

KEY: Final = "quorum_lead"
EVENTS: Final[tuple[str, ...]] = tuple(get_args(LeadTableEvent)) + tuple(get_args(LeadEvent))
LIVE: Final = ("leading", "fenced", "tie")
OPEN: Final = ("off", "leading", "tie")  # ограждения кворума нет
TQ: Final = "tick:quorum"
TL: Final = "tick:quorum_leader"
WP: Final = "word:quorum_pair"
WB: Final = "word:quorum_probe"
START: Final = "start:quorum_leader_start"
Guard = Callable[[Row, Event, object], bool]
Do = Callable[[Row, Event, object], Next]
Note = Literal["", "chg", "new", "form", "unreach"]


class LeadReader(Protocol):
    def facts(self, cur: sqlite3.Cursor) -> LeadFacts:
        """Снимок фактов в транзакции перехода."""


def _t(n: str, src: tuple[str, ...], event: str, guard: Guard, do: Do, note: Note = "") -> Transition[object]:
    return Transition(f"{KEY}.{n}", src, event, guard, do, note)


TABLE: Final[Sequence[Transition[object]]] = (
    # состав линии
    _t("T03", LIVE, TQ, m.g_unpaired, m.cleared),
    _t("T01", (), TQ, m.g_first, m.first),
    _t("T02", LIVE, TQ, m.g_changed, m.changed, "chg"),
    _t("T53", LIVE, TQ, m.g_qmem, m.qmem, "chg"),
    _t("T04a", LIVE, WP, m.g_acked, m.acked, "chg"),
    _t("T04b", LIVE, WP, m.g_ahead, m.ahead, "chg"),
    # ключи: ящик кода, многочлен ключа кворума
    _t("T05c", (), TQ, m.g_no_box, m.renew),
    _t("T05r", (), "effect:keys", m.g_renewed, m.code_changed, "new"),
    _t("T06", (), TQ, m.g_confirmed, m.confirmed, "chg"),
    _t("T07", (), TQ, m.g_poly_extra, m.poly_drop),
    _t("T07r", (), "effect:qkeys", m.g_dropped, m.dropped, "new"),
    _t("T08", (), TQ, m.g_poly_wanted, m.poly_sync),
    _t("T08r", (), "effect:qkeys", m.g_synced, m.enabled, "new"),
    # слепота своего зонда
    _t("N01", (), "tick:quorum_probe", m.g_blind, m.blind, "new"),
    _t("N02", (), "tick:quorum_probe", m.g_sees, m.sees, "new"),
    # пары нет
    _t("T50", (), "unpair", m.yes, fe.unpair, "chg"),
    _t("T51a", (), START, fe.g_orphan, fe.orphan, "chg"),
    _t("T51b", (), TQ, fe.g_orphan_tick, fe.orphan, "chg"),
    # принятая эпоха: принятие, возврат словом, следование
    _t("T37a", LIVE, WB, ep.g_probe, ep.adopt, "chg"),
    _t("T37c", ("off",), WB, ep.g_probe, ep.adopt, "chg"),
    _t("T37b", LIVE, WP, ep.g_self_word, ep.adopt, "chg"),
    _t("T37cw", ("off",), WP, ep.g_self_word, ep.adopt, "new"),
    _t("T31a", LIVE, WP, ep.g_back_fenced, ep.back_fenced, "chg"),
    _t("T31b", LIVE, WP, ep.g_back_free, ep.back_free, "chg"),
    _t("T34", (), TQ, ep.g_qstate, ep.qstate, "chg"),
    _t("T40", (), TQ, ep.g_hosting, ep.hosting),
    _t("T41", (), TQ, ep.g_idle, ep.idle),
    _t("T42", (), "back:stuck_home", ep.g_adopted, ep.forget),
    _t("T44", (), "out:leaving", ep.g_adopted, ep.forget, "chg"),
    _t("T44j", (), "jrn:passed", ep.g_passed, ep.forget, "new"),
    _t("T45", (), "guest:takeover_rearm", ep.g_adopted, ep.forget, "chg"),
    # старт
    _t("T25", OPEN, START, fe.g_start, fe.start, "chg"),
    _t("T35", (), "start:quorum_guest_start", fe.g_guest_start, fe.guest_start, "chg"),
    _t("T36", ("fenced",), "word:quorum_guest", fe.g_members, fe.members_in, "chg"),
    # такт машины лидера: порядок строк — порядок выбора
    _t("T49", (), TL, ti.g_moved, ti.moved),
    _t("T32", (), TL, ep.g_wait, ep.wait, "chg"),
    _t("T33", ("fenced",), TL, fe.g_hook, m.same),
    _t("T26", OPEN, TL, fe.g_first_tick, fe.first_tick, "chg"),
    _t("T28", OPEN, TL, fe.g_lost, fe.lost, "chg"),
    _t("T29a", ("fenced",), TL, fe.g_back(True), fe.back, "chg"),
    _t("T29b", ("fenced",), TL, fe.g_back(False), fe.back, "chg"),
    _t("T23", ("fenced",), TL, fe.g_off, fe.off, "chg"),
    _t("T17", ("fenced",), TL, fe.g_stale, fe.stale, "chg"),
    _t("T27", ("fenced",), TL, fe.g_long, fe.tell, "chg"),
    _t("T20", (), TL, fe.g_armed, fe.armed),
    _t("T13", (), TL, fe.g_disarmed, fe.disarmed),
    _t("T46s", LIVE, TL, ti.g_begin, ti.begin, "new"),
    _t("T46", LIVE, TL, ti.g_long, ti.told, "chg"),
    _t("T46r", LIVE, TL, ti.g_again, ti.again, "new"),
    _t("T46x", LIVE, TL, ti.g_unsaid, ti.unsaid, "new"),
    _t("T48g", LIVE, TL, ti.g_gone, ti.gone, "new"),
    _t("T48", LIVE, TL, ti.g_over, ti.over),
    # ограждение вне такта машины
    _t("T23w", ("fenced",), TQ, fe.g_off, fe.off, "new"),
    _t("T27d", ("fenced",), "due", fe.g_due, fe.tell, "new"),
)


def view(row: Row) -> LeadView:
    d = m.data(row)
    state: LeadState = row.state if row.state in LEAD_STATES else "off"
    return LeadView(state=state, fenced=d.fenced, adopted=d.adopted.e if d.adopted is not None else 0,
                    armed=d.armed is not None, tie_since=d.tie.since if d.tie is not None and d.tie.told else None,
                    granted=d.granted)


def spec(reader: LeadReader, clock: Clock, *, due: Callable[[int], Due] | None = None,
         me: str = "") -> MachineSpec[object]:
    """Автомат `quorum_lead` целиком. Факты — `reader.facts` в транзакции перехода; к ним — момент перехода, имя
    своего сервера (`me`) и сроки ожидания несказанного ограждения (`due` — срок через столько секунд, `Engine.due`;
    не дан — срок строки не ставится, уведомление приходит тактом машины)."""

    def after(seconds: int) -> Due | None:
        return due(seconds) if due is not None else None

    def facts(cur: sqlite3.Cursor) -> object:
        base = reader.facts(cur)
        t = base.timing
        wait = max(t.down_s, t.yes_window_s)
        return m.Snap(base=base, now=clock.moment(), me=me, wait_start=after(wait),
                      wait_quiet=after(max(wait, t.start_quiet_s)), wait_back=after(t.down_s))

    def initial() -> Row:
        return Row(machine=KEY, state="off", step="", episode="", epoch=0, rev=0, entered=clock.moment(), due=None,
                   tries=0, why="", data=LeadData())

    return MachineSpec(key=KEY, states=tuple(LEAD_STATES), events=EVENTS, table=TABLE, facts=facts, initial=initial,
                       data=LeadData)


__all__ = ["EVENTS", "KEY", "LIVE", "LeadReader", "OPEN", "TABLE", "spec", "view"]
