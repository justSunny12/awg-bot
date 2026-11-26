"""cand_table.py — автомат `quorum_cand`: таблица переходов, начальная строка, проекция `CandView`, сборка
`MachineSpec`.

Чистые правила над строкой, событием и снимком перехода (`cand_moves.Snap`); итоги — `cand_moves.py` (состав её
линии, отметка эпохи линии, пары нет), `cand_take.py` (решение «забираю» и его снятие), `cand_points.py` (точки ключа
кворума и запуск открытия), `cand_code.py` (окно аварийного кода) и `cand_tie.py` (ничья и тихое окно кода на её
время). Строки — номера целевой таблицы; буква после номера — то же правило другим событием или его продолжение;
`W…` и `P…` — строки целевой таблицы, чьё событие или место в порядке выбора здесь иные. Одно событие у нескольких
строк — первая подходящая по порядку таблицы; исходное состояние у всех строк любое: состояние строки следует данным.

Машина кандидата (`agent/quorum.Candidate`) живёт в памяти процесса и правилам недоступна: её шаги приходят телом
`tick:quorum_candidate` (`CandTick`) по одному на событие, сверка без шага — раз в такт. Слова `qtake`, `qmem_ok`,
ответ `qstate` шлёт сторона после записи на диск — по номеру сработавшей строки; правило шлёт `qrel`, просьбу лидеру
и просьбу точки (`qneed`). Событие срабатывает одной строкой: правило, уступившее такт строке выше, срабатывает
следующим тактом.

Чем строки отличаются от целевой таблицы:
- `T50` — одно правило по событию движка `unpair` вместо строк удаления пары по тактам; `T02` — та же чистка сверкой
  такта, если события удаления строка не видела;
- `T01` — её состав ложится предложенным и становится действующим по поколению из её `st` (`T01a`), а не сразу;
- `T06` — решение пишется первым подтверждением машины вместе с обязательствами шлюзов; `T06r` — повтор круга
  (номер и новые узлы); `T06t` — подтверждений хватило: просьба лидеру либо сразу стадия точек;
- `T07m` — эпизод «запись вручную» и событие о нём — отдельной строкой до общей причины запрета (`T07`);
- `T08` — решение «на паузе» пишется сразу в стадии кода; `T08r` — пауза кончилась: решение идёт обычным путём;
  `W12p` — большинство «нет» ушло, пока оно ждало;
- `T12` — шаг снятия машины; `T12r` — решения нет в машине (перезапуск процесса, машина создана заново); `T12o` —
  решали при своём «не вижу», а свой взгляд вернулся; `T04` — машины нет вовсе; `T22`, `T23` целевой — `W22`;
- `T16a`…`T16c` — сроки стадии просьбы по отметкам в данных, срока строки нет; `T38b`, `T38q` — отказ лидера по
  причинам;
- `P16`, `P17` — просьба точки и её повтор по отметке в данных; `T17` целевой — `P17c` (точек не набралось — окно
  кода); `T39` — `P39` (в строке только номер точки) и `P40` (запуск открытия событием стороны, когда вход процесса
  уже положен); `T18` — `P18` (запуск не пошёл — по состоянию приёма следующей сверкой);
- `T20` — `W20`, `T21` — `W21`: окно по голосам — сверкой такта машины после правил решения;
- `T30` — отдельно такт (`T30`) и событие соседа (`T31i`): приём по коду не пошёл; `T35` целевой — `W35` (приём
  идёт — окно закрыто) и `W35p` (отметка «код введён» снята состоявшимся приёмом);
- `G01`, `G02` — ответы шлюзов основы на «забираю» событиями гостевого канала;
- `I01`, `I02f`, `I02i`, `T35` — исход приёма событиями соседа и сверкой такта: состоявшийся приём слов `qrel` не
  шлёт, несостоявшийся — шлёт;
- `Q01` — отметка эпохи её линии по слову её лидера.

Ничья кандидата: шаг `Tie` машины — «не мой переход», сроки считают правила по фактам сверки (`CandTick.tie`,
`tie_since`) — после правил решения и окна по голосам. `T24` — объявление и тихое окно кода; `T24a`, `T25g` — отметка
срока отбоя (ничья вернулась — снята; ничьей нет — поставлена); `T25` — отбой «остались»; `T25w` — окно ничьей без
ничьей; `T26` — счёт сказанной ничьей, последней строкой сверки; `T27` — отбой «переехали» сверкой такта
`reserve.quorum`; `T28` целевой нет — не сказанная ничья в строке не лежит.
"""
from __future__ import annotations

import sqlite3
from typing import Final, Protocol, Sequence, get_args

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.reserve.fsm.table import MachineSpec, Row, Transition
from awgbot.agent.reserve.fsm.views import CandEvent, CandState, CandView
from awgbot.agent.reserve.quorum import cand_code as cd
from awgbot.agent.reserve.quorum import cand_moves as m
from awgbot.agent.reserve.quorum import cand_points as pt
from awgbot.agent.reserve.quorum import cand_take as tk
from awgbot.agent.reserve.quorum import cand_tie as ti
from awgbot.agent.reserve.quorum.cand_model import CAND_STATES, CODE_TRIES, CandData, CandFacts, CandTableEvent

KEY: Final = "quorum_cand"
EVENTS: Final[tuple[str, ...]] = tuple(get_args(CandTableEvent)) + tuple(get_args(CandEvent))
TQ: Final = "tick:quorum"
TC: Final = "tick:quorum_candidate"
WP: Final = "word:quorum_pair"
NO: Final = "word:ask_no"


class CandReader(Protocol):
    def facts(self, cur: sqlite3.Cursor) -> CandFacts:
        """Снимок фактов в транзакции перехода."""


def _t(n: str, event: str, guard: m.Guard, do: m.Do, note: m.Note = "") -> Transition[object]:
    return Transition(f"{KEY}.{n}", (), event, guard, do, note)


TABLE: Final[Sequence[Transition[object]]] = (
    # пары нет; её состав; отметка эпохи её линии
    _t("T50", "unpair", m.yes, m.cleared, "chg"),
    _t("T01", WP, m.g_qmem, m.qmem),
    _t("Q01", WP, m.g_qstate, m.qstate, "new"),
    # такт машины кандидата: порядок строк — порядок выбора (шаг снятия, шаг подтверждения, шаг «забираю», сверка)
    _t("T12", TC, tk.g_rel, tk.rel, "chg"),
    _t("T08r", TC, cd.g_resume, cd.resume, "new"),
    _t("T06", TC, tk.g_decide, tk.decide, "chg"),
    _t("T06r", TC, tk.g_again, tk.again, "new"),
    _t("T08", TC, cd.g_pause, cd.pause),
    _t("T07m", TC, tk.g_manual, tk.manual, "new"),
    _t("T07", TC, tk.g_blocked, tk.blocked),
    _t("T06t", TC, tk.g_take, tk.take, "chg"),
    _t("T12r", TC, tk.g_lost, tk.drop, "new"),
    _t("T12o", TC, tk.g_own_back, tk.own_back),
    _t("W22", TC, cd.g_alone, tk.drop, "new"),
    _t("W12p", TC, cd.g_pause_over, tk.drop, "new"),
    _t("T11", TC, tk.g_manual_over, tk.manual_over),
    _t("W21", TC, cd.g_votes_shut, cd.votes_shut),
    _t("W20", TC, cd.g_votes_open, cd.votes_open),
    # ничья — той же сверкой после окна по голосам; счёт — последним: срок отбоя начинает сверка, увидевшая «ничьей нет»
    _t("T24", TC, ti.g_tell, ti.tell, "chg"),
    _t("T24a", TC, ti.g_back, ti.back, "new"),
    _t("T25g", TC, ti.g_gone, ti.gone, "new"),
    _t("T25", TC, ti.g_over, ti.over, "chg"),
    _t("T25w", TC, ti.g_stale, ti.stale, "new"),
    _t("T26", TC, ti.g_count, ti.counted, "chg"),
    # ответы шлюзов основы и лидера
    _t("G01", "gw:qtake_ok", tk.g_take_ok, tk.take_ok, "new"),
    _t("G02", "gw:qtake_no", tk.g_take_no, tk.take_no, "new"),
    _t("T38b", NO, tk.g_ask_no("busy"), tk.ask_busy, "chg"),
    _t("T38q", NO, tk.g_ask_no("quorum"), tk.ask_quorum, "chg"),
    # точки ключа кворума и запуск открытия; ввод аварийного кода
    _t("P39", "gw:qshare", pt.g_share, pt.share, "chg"),
    _t("P40", "take:input", pt.g_launch, pt.launch, "new"),
    _t("T29", "button:code_in", cd.g_code_in, cd.code_in, "chg"),
    # исход приёма: отметка «код введён» — раньше общего правила
    _t("I01", "in:serving", tk.g_bound, tk.served, "new"),
    _t("T31", "in:failed", cd.g_code_failed, cd.code_failed, "chg"),
    _t("I02f", "in:failed", tk.g_bound, tk.drop, "new"),
    _t("T31i", "in:idle", cd.g_pending, cd.reopen, "new"),
    _t("I02i", "in:idle", tk.g_bound, tk.drop, "new"),
    # сверка такта `reserve.quorum`: порядок строк — порядок выбора
    _t("T02", TQ, m.g_unpaired, m.cleared),
    _t("W35", TQ, cd.g_hosting, cd.hosting),
    _t("W35p", TQ, cd.g_pending_served, cd.pending_served),
    _t("T30", TQ, cd.g_not_started, cd.reopen, "new"),
    _t("T35", TQ, tk.g_hosted, tk.served, "new"),
    _t("T27", TQ, ti.g_moved, ti.moved, "chg"),
    _t("T04", TQ, tk.g_no_machine, tk.drop, "chg"),
    _t("T16a", TQ, tk.g_agreed, tk.agreed, "chg"),
    _t("T16b", TQ, tk.g_agreed_over, tk.to_points, "chg"),
    _t("T16c", TQ, tk.g_ask_due, tk.ask_due, "chg"),
    _t("P16", TQ, pt.g_first, pt.ask, "new"),
    _t("P17c", TQ, pt.g_to_code, pt.to_code),
    _t("P17", TQ, pt.g_again, pt.ask),
    _t("P18", TQ, pt.g_not_started, tk.drop),
    _t("T01a", TQ, m.g_promote, m.promote, "new"),
    _t("T09", TQ, tk.g_block_moved, tk.blocked),
    # запасной сигнал по линку — свой шаг того же такта: порядок строк — порядок выбора
    _t("T34", TQ, cd.g_link_handed, cd.link_handed, "chg"),
    _t("T33s", TQ, cd.g_link_seen, cd.link_seen, "chg"),
    _t("T33l", TQ, cd.g_link_quiet, cd.link_quiet, "chg"),
    _t("T32", TQ, cd.g_link_open, cd.link_open, "chg"),
    _t("T33b", TQ, cd.g_link_back, cd.link_back, "chg"),
)


def view(row: Row) -> CandView:
    d = m.data(row)
    state: CandState = row.state if row.state in CAND_STATES else "off"
    return CandView(state=state, taking=d.taking, tie_since=d.tie.since if d.tie is not None and d.tie.told else None,
                    code_open=d.code.open, code_since=d.code.since, code_by=d.code.by,
                    tries_left=max(0, CODE_TRIES - len(d.code.tries)))


def spec(reader: CandReader, clock: Clock) -> MachineSpec[object]:
    """Автомат `quorum_cand` целиком. Факты — `reader.facts` в транзакции перехода; к ним — момент перехода."""

    def facts(cur: sqlite3.Cursor) -> object:
        return m.Snap(base=reader.facts(cur), now=clock.moment())

    def initial() -> Row:
        return Row(machine=KEY, state="off", step="", episode="", epoch=0, rev=0, entered=clock.moment(), due=None,
                   tries=0, why="", data=CandData())

    return MachineSpec(key=KEY, states=tuple(CAND_STATES), events=EVENTS, table=TABLE, facts=facts, initial=initial,
                       data=CandData)


__all__ = ["CandReader", "EVENTS", "KEY", "TABLE", "spec", "view"]
