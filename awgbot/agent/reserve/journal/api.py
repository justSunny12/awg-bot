"""api.py — внутренний договор журнала данных уровня подпакета (`journal`, автомат `jrn_meta`): `Journal`, писатель
роли `RoleWriter`, исполнение порта счётчиков `Replica`.

Журнал — оператор всей базы: держатель эпохи пишет решения своим SQL модулей, триггеры соединения захватывают их
событиями (`journal/store`), подпакет отправляет их второй стороне (сначала на диск, потом паре), принимает и
применяет у следующего, ведёт хвост старой эпохи, отметку С9, перенос своего хвоста и счётчики трафика. Кто держатель
и когда эпоха переходит — автомат `jrn_meta` и писатель роли: роль после перехода любого автомата пишется в
транзакции этого перехода (`Engine.journal(write)`), строка автомата `jrn_meta` — строка эпохи (`JournalStore.load` /
`save`).

Правила, которые держит подпакет:
- роль и строка перехода — одной фиксацией (писатель берёт курсор движка); передача бота кнопкой — только когда все
  свои события подтверждены (иначе `RoleHeld`: переход откатывается, шаг передачи остаётся); уход в следование —
  свои неподтверждённые события в хвост `hold` до точки расхождения;
- «сначала на диск, потом паре»: события, пачки счётчиков, снимок и `jack` уходят только после
  `JournalStore.durable()`; сегменты второй стороны дописываются с fsync, `jack` — после него; запись хранилища
  отказала — без `jack`, событие `evt_reserveJournal_keep_write_failed` один раз;
- граница `cut`: бывшая основа делит свой хвост в шаге готовности (`tail_finalize(fork, cut, e)` по
  `st.jrn.keep.guest_fork`/`guest_cut` или `jstale.fork`/`cut`) до отправки и до своего переноса; «не раньше `cut`» и
  «не сравнить» — прочь целиком (переноса «сам поверх своей базы» для них нет), счётчики не делятся; держатель о
  границе не знает; отброшенное — `st.jrn.mine.dropped`, второй сервер говорит `evt_reserveJournal_primary_dropped`
  один раз на эпоху гостя (`dropped = 0` — не говорится);
- открытие не кодом (голоса шлюзов, кнопка, ключ основы) — `cut = None`, правило не действует; хвост основы —
  правилом «позднее решение главнее»;
- после применения событий следования — `blocks.sync()` вызовом вниз; в следовании решения модулей отклоняет
  триггер (`kernel.WriteHeld` → `Writes.held()`), такты решений пропускаются (`Job.acts = "decision"`);
- счётчики: дельты опроса и операции держателя (`month`, `period`, `tmerge`) — в журнал той же транзакцией, что
  запись владельца (порт `traffic.Replica`); обратно — `traffic.deltas_apply`, `month_replay`, `period_replay`,
  `merge`; месячный сброс в следовании откладывается (`tick:monthly`) до возврата эпохи;
- «🗑 Не ждать» (`c9_drop`): отказ `delivering` (часть правок перенесена за `C9_PROGRESS_S`) или `peer_serves`
  (второй сервер на связи и несёт моих).

Не занимается: хранением событий и хвоста (`journal/store`), решением о переезде (`out`, `back`, `in`), сеансом
(`session`: слова уходят `say`), смыслом счётчиков (`traffic`), журналом гостя изнутри (`guest/inside`).

Зовут: движок (`write` — писатель роли), сессия (слова журнала канала пары — `word_in`; часть `st.jrn` — `st_part`),
`guest/host` (слова журнала гостя по локальному каналу — `guest_word_in`), `move` (`word:released_jrn`, `word:wiped`
— событиями; `moved`, `on`), `package` (`word:pkg_ok`, `word:pkg` — событиями), `reserve/serves.py` (`traffic.Replica` —
`replica`; `blocks.Following.blocks` — `holder_blocks`; положение сервера — `role`), `ops` (`c9_drop`; ресурс
`journal` — `follow`, `c9`, `own_tail`), `move/away` (`waiting`), такт `reserve.journal` (`tick`).

Сборка (`build.py` подпакета): `Journal(engine, kernel, store, session, keys, pair, traffic, subscription, blocks,
users, events, clock, mono)` — `engine: fsm.engine.Engine` (автомат `jrn_meta` со своим хранилищем строки —
`store`; писатель роли — `Engine.journal(self.write)`), `kernel` (транзакции, `after_commit`), `store:
journal.store.api.JournalStore`, `session: session.api.Session` (`say`, `alive`, `peer_st`), `keys:
pair.keys.api.Keys` (`k` — записи под `K`, поколение `K` — снимок со сбросом), `pair: pair.store.api.PairStore`
(есть ли пара, имя), `traffic` (`deltas_apply`, `month_replay`, `period_replay`, `merge`, `month_reset(force=True)`,
`recheck`), `subscription` (`recheck`), `blocks` (`sync`), `users` (`admin`, `get` — сводка хвоста), `events`
(очередь событий ядра), `clock: kernel.clock.Clock`, `mono` — монотонные часы. Сборка гостя — то же над базой гостя
(`JournalStore(…, guest=True)`), слова — по локальному каналу (`guest.ctl.api.HostSide.jrn`).
"""
from __future__ import annotations

import sqlite3
from typing import Protocol, Sequence

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.reserve.fsm.table import JrnRoleAfter
from awgbot.agent.reserve.journal.model import JrnWord
from awgbot.agent.reserve.model import DropRefusal, Waiting
from awgbot.agent.reserve.res.model import C9Wait, Follow, JrnRole
from awgbot.agent.traffic.model import Delta, Ym
from awgbot.agent.wire.pair.st import StJrn
from awgbot.agent.wire.pair.words import Released
from awgbot.proto.types import Addr4


class RoleWriter(Protocol):
    """Писатель роли журнала для движка (`Engine.journal(write)`): зовётся в транзакции перехода после записи строки
    автомата, если переход несёт `Next.role`."""

    def __call__(self, cur: sqlite3.Cursor, role: JrnRoleAfter, why: str) -> None:
        """`role` — роль после перехода, `why` — код `journal.model.RoleCode` (другой — ошибка таблицы, исключение).
        По коду — вызов хранилища тем же курсором: `rule` — `pass_` по правилу роли (эпоха и точка гостя — из `st`
        второй стороны; держатель здесь с прежним держателем-второй стороной и направлением журналом — отметка С9);
        `hand` — `hand_over` (`None` — `RoleHeld`); `adopt` — `adopt(LeadView.adopted)`; `jstale` — `adopt` и шаг
        готовности хвоста с `cut` (аргументы — `JrnData.ask`); `lift` — `lift`; `back` — `pass_(self, epoch=LeadView.granted)`, отложенный
        хвост прочь; `fence_*` / `unfence_*` — `fence` / `unfence` причиной; `guest_*` — роль гостя (эпоха по
        `released`, `takeover` — эпоха + 1, `rearm`, уступка, возврат с `keep_own`). Уже так — ничего. `TailClash`
        хранилища — `RoleHeld` (переход откатывается). Переход эпохи — с барьером
        «на диск» сразу после фиксации перехода (`JournalStore`: правило роли)."""


class Replica(Protocol):
    """Исполнение порта `traffic.Replica`: журнал счётчиков в транзакции записи счётчиков. Курсора у порта нет:
    исполнение открывает вложенную транзакцию ядра (`kernel.tx(owner="reserve")` в потоке вызывающего — та же
    транзакция, фиксирует внешний уровень). Не при применении чужих и без захвата — ничего; у следующего вне
    применения — `kernel.WriteHeld`."""

    def noted(self, rows: Sequence[Delta]) -> None:
        """Дельты опроса — `JournalStore.counts_note`."""

    def month_reset(self, month: Ym) -> None:
        """Сброс месяца — событие `month`; база следует — сброс откладывается (событие `tick:monthly`)."""

    def period_reset(self, profile: ProfileId) -> None:
        """Сброс периода профиля — событие `period`."""

    def merged(self, source: DeviceId, target: DeviceId) -> None:
        """Сложение пары переезда записи — событие `tmerge`."""


class Journal(Protocol):
    # ── писатель роли и слова ────────────────────────────────────────────────
    def write(self, cur: sqlite3.Cursor, role: JrnRoleAfter, why: str) -> None:
        """Писатель роли (`RoleWriter`)."""

    def word_in(self, word: JrnWord) -> None:
        """Слово журнала второй стороны по каналу пары: `jev` — запись в хранилище второй стороны (диск, fsync,
        `jack`) или применение у следующего (`JournalStore.apply`, затем `blocks.sync()`; догон возврата — событие
        `word:jrn{JrnCaught}` автомату `back`); `jack`, `jcack` — подтверждения; `jneed` — досылка (номера нет —
        снимок со сбросом); `jcnt` — пачка счётчиков; `jstale`, `jtail`, `jtail_ok`, `jc9none` — событие `word:jrn`
        автомату `jrn_meta` (хвост, С9, роль). Слово не своей линии — ничего."""

    def guest_word_in(self, word: JrnWord | Released) -> None:
        """Слово журнала гостя по локальному каналу (сторона бота резерва): `jev`, `jcnt`, `jneed`, `jtail`,
        `jtail_ok` — как у `word_in` для журнала второй стороны; `released` — `released{epoch, last, unmoved}`
        гостя (автомату `in` — `guest:released_jrn`)."""

    def replica(self) -> Replica:
        """Исполнение порта `traffic.Replica`."""

    # ── такт и действие ──────────────────────────────────────────────────────
    def tick(self) -> None:
        """Такт `reserve.journal` (`TICK_S`): отправка своих событий и пачек счётчиков (сначала на диск, потом паре),
        подтверждения, повторы (`RESEND_S`, `TAIL_RESEND_S`), шаги `tick:jrn` (захват по направлению, отставание
        следования, С9, перенос своего хвоста, журнал гостя с диска, снимок со сбросом при новом `K`)."""

    def c9_drop(self) -> bool:
        """«🗑 Не ждать»: переход `button:c9_drop` — отметка С9 прочь, событие `evt_reserveJournal_wait_dropped` и
        сводки. Отметки нет — `False`. Отказы `C9Refused` кодом `reserve.model.DropRefusal`: `delivering`,
        `peer_serves`."""

    # ── чтения ───────────────────────────────────────────────────────────────
    def on(self) -> bool:
        """Пара с журналом данных: захват работает у обеих сторон (своя строка эпохи и `st.jrn.on` второй)."""

    def moved(self) -> bool:
        """Переезд шёл журналом (у второй стороны мой снимок и журнал по него), а не репликой."""

    def role(self, cur: sqlite3.Cursor | None = None) -> JrnRole:
        """Роль этой базы из строки эпохи (`cur` — транзакция вызывающего)."""

    def waiting(self) -> Waiting | None:
        """Чего ждёт пара (`AwayVerdict.waiting`): `tail` — мой хвост к отправке не перенесён держателем; `journal` —
        отметка С9: жду правки бота на резерве; ничего — `None`."""

    def holder_blocks(self) -> tuple[Addr4, ...] | None:
        """Адреса, закрытые у держателя (его слово `blocks`), — исполнение `blocks.Following.blocks`; эта база не
        следует — `None`."""

    def st_part(self) -> StJrn | None:
        """Часть `st.jrn`: захват, своя линия, эпоха, держатель, применённое и подтверждённое, отметки С9 и
        перенесённого журнала гостя, отброшенное после открытия по коду (`dropped` из строки эпохи); что храню из
        журнала второй стороны (`keep`: снимок, последний номер, разрыв, журнал гостя на диске, мой гость — эпоха,
        точка и граница `guest_cut` из `GuestJrn.cut`). Пары с журналом нет — `None`."""

    def follow(self) -> Follow | None:
        """Следование (ресурс `Journal.follow`): отстаёт ли (на лету по моменту последнего применённого события),
        на какой момент актуальны данные, почему отстают (`lag`, `halt`); не следую — `None`."""

    def c9(self) -> C9Wait | None:
        """Ожидание правок бота на резерве (ресурс `Journal.wait`); нет — `None`."""

    def own_tail(self) -> bool:
        """Мой хвост ещё переносится к держателю (ресурс `Journal.own_tail`, отказ `own_tail` возврата)."""


class C9Refused(Exception):
    def __init__(self, why: DropRefusal) -> None:
        super().__init__(why)
        self.why: DropRefusal = why


__all__ = ["C9Refused", "Journal", "Replica", "RoleWriter"]
