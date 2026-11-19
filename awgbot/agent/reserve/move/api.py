"""api.py — внутренний договор переезда и возврата моих пользователей (`move`: автоматы `out`, `back`): `Move`, правило
«можно ли трогать хост» `AwayRule`, итоги трафика через второй сервер `Traffic`, счётчики клонов зоны `Clones`.

Переезд — мои пользователи и бот уезжают на второй сервер (кнопкой или по просьбе кандидата кворума); возврат —
обратно (сам «сразу», кнопкой, по просьбе второй стороны или рычагом «вернуть без второго сервера»). Ход — автоматы
`out` и `back` (типы — `move/table_model.py`); слова второй стороны приходят сюда маршрутом сессии и становятся
событиями (`word:*`) обоих автоматов и журнала.

Правила, которые держит подпакет:
- предусловия кнопки и автомата — одна проверка (`refusals`): пары нет, мои не дома, здесь её пользователи, она не на
  связи, направление «к ней» не готово (`direction` с данными), имени записи нет, адрес второго сервера не известен,
  «Готов быть резервом» у неё выключено, ключа пакета нет (`no_seal`), идёт ход (`busy`); разные линии выпуска —
  направление `release`: переезд не начинается;
- после `go` срыв даёт новый `K` и пакет (ключ мог стать известен второй стороне); путь домой после открытия без
  моего `K` (возврат, рычаг, зависший вебхук, остаток вебхука) — новое поколение ключа переезда (`KeysForeign`), по
  коду — и новый код;
- «Telegram не ответил» у рычага — не отказ (`right.delivery_ok(None)`); сессия пары, закрытая словом
  `need_release`, — второй сервер не на связи, срок `too_soon` — от её закрытия; рычаг из терминала идёт через агента
  тем же действием (`force(seen=None, by="cli")`, агент сам спрашивает исполнителя канала; не ответил — рычаг идёт);
- слияние возврата — `backups.merge_return` (решения в это время никто не пишет); та же реплика или то же поколение
  уже слиты — без слияния; срыв слияния — пользователи остаются у второго сервера, `resume` ей, повтор той же ошибки
  — `merge_blocked`; после слияния — перезапуск агента, срыва перезапуска нет;
- пока идёт ход или мои не дома, или здесь её пользователи, — действия над хостом держит `away` (порты `Hold`
  модулей `updates`, `backups`, `migration` и сторож терминала без агента — тем же правилом над сохранёнными
  строками, `AwayRule`);
- итоги трафика через второй сервер: `out` — дельты моих пользователей за время отъезда (по слиянию), `in` — счётчики
  клонов зоны раз в минуту, пока её пользователи здесь; закрытый месяц — в `pair/store.month_put`.

Не занимается: правом отвечать (`right`), DNS-записью (`record`), приёмом её пользователей (`take`), журналом и
хвостом (`journal`), пакетом (`package`), ключами (`pair/keys`), словами для человека.

Зовут: `ops` (`move_start` → `start`; `return_start`; `force`; ресурсы `can`, `move`, `summary` — `refusals`; модулям
и терминалу — `away_guard` → `away`; `package` — `traffic`), сессия (слова `ask`, `open_eph`, `up`, `taken`, `down`,
`released`, `relay`, `wiped`, `evict` — `word_in`), исполнитель `Call(Merge)` движка (`execute`), такт `reserve.slow`
(`slow`: уведомление пользователям после возврата, счётчики клонов), сторож обновления без агента `tools/rsvbusy`
(`AwayRule` над строками `rsv_machine` и `jrn_tail` только чтением).

Сборка (`build.py` подпакета): `Move(engine, kernel, session, package, record, right, keys, journal, quorum, compat,
store, backups, clones, users, devices, events, settings, clock, mono, paths)` — `engine: fsm.engine.Engine`
(автоматы `out`, `back`, проекции `OutView`, `BackView`; исполнитель `Call(Merge)`), `kernel` (транзакции вокруг
перехода), `session: session.api.Session` (`alive`, `peer_st`), `package: package.api.Package` (`sent`, `mark`,
`replica` — сборка реплики при передаче, `Seal.seal_k_to`), `record: record.api.Record` (`peer_ip`, `own_ip`,
`facts`), `right: right.api.Right` (`delivery_ok`), `keys: pair.keys.api.Keys` (`k` — конверт к разовому ключу),
`journal: journal.api.Journal` (`moved`, `on`), `quorum: quorum.api.Quorum` (`back_seen` — диалог рычага), `compat:
pair.compat.api.Compat` (направление «к ней»), `store: pair.store.api.PairStore` (`month_put`, имя второй стороны),
`backups` (`merge_return`, `merged`, `merged_forget`), `clones: Clones`, `users`, `devices` (получатели уведомлений
после возврата: на связи по `traffic`, без заблокированных и администратора), `events` (очередь событий ядра),
`settings` (`reserve.return`, `reserve.healthy_seconds`, `reserve.min_interval_minutes`,
`reserve.notify_online_minutes`), `clock: kernel.clock.Clock`, `mono` — монотонные часы, `paths` — пути реплики и
снимка возврата (каталог данных агента).
"""
from __future__ import annotations

from typing import Literal, Protocol, Sequence

from awgbot.agent.reserve.acts.model import Delivery
from awgbot.agent.reserve.fsm.table import Event, Row
from awgbot.agent.reserve.model import AwayVerdict, PeerName
from awgbot.agent.reserve.move.table_model import CloneCount, Merge, Refusals, TrafficNow
from awgbot.agent.reserve.pair.store.model import Dir
from awgbot.agent.wire.pair.words import Ask, Down, Evict, OpenEph, Released, Relay, Taken, Up, Wiped
from awgbot.proto.types import Bytes


class MoveRefused(Exception):
    """Отказ действия хода кодом (`MoveRefusal`, `ReturnRefusal`, `ForceRefusal`) и данными (`direction`, `minutes`,
    `busy`) — без слов."""

    def __init__(self, why: str, **data: object) -> None:
        super().__init__(why)
        self.why = why
        self.data = data


class AwayRule(Protocol):
    """Правило «можно ли трогать хост» над сохранёнными строками — одно для агента и сторожа терминала без агента
    (`tools/rsvbusy`): строки автоматов (`out`, `back`, `in`; `Row.state`), есть ли свой хвост к отправке
    (`jrn_tail` в `wait` / `hold`), ждёт ли журнал правок бота резерва (отметка С9), имя второго сервера. Порядок:
    `busy` (`leaving` — `out` в ходе, `returning` — `back` в ходе, `taking`, `releasing` — приём) — при любом `why`;
    `why = away` (мои у второго сервера), `hosting` (её у меня); `waiting = tail | journal`. Чистая функция."""

    def __call__(self, rows: Sequence[Row], *, tail: bool, c9: bool, peer: PeerName) -> AwayVerdict: ...


class Clones(Protocol):
    """Счётчики пользователей по клонам гостевой зоны (сверить: чтения у `zone.api.Zone` нет; служба хоста —
    `zone.iface_show` по интерфейсам клонов из `zone.state`). Клонов нет, служба хоста не ответила или хоть один клон
    не прочитан — `None` («не прочитан» нулём не становится)."""

    def count(self) -> CloneCount | None: ...


class Traffic(Protocol):
    """Итоги трафика через второй сервер (ключ `rsv_traffic` подпакета): накопитель на направление и месяц; закрытый
    месяц — строкой `reserve_traffic_monthly` (`pair/store.month_put`), повтор — замена."""

    def out_add(self, rx: Bytes, tx: Bytes) -> None:
        """Мои пользователи через второй сервер за время отъезда (дельты по слиянию) — в итог месяца."""

    def in_tick(self) -> None:
        """Раз в минуту, пока её пользователи здесь (`InView.state` — `serving`, `cloning`…): счётчики клонов —
        приростом в накопитель `in`; не узнать — ничего."""

    def in_close(self) -> None:
        """Возврат её пользователей: последний замер и сброс прошлых значений счётчика (клоны уходят)."""

    def now(self) -> TrafficNow:
        """Итог текущего месяца в обе стороны (ресурс `Package`); накопитель не этого месяца — нули."""

    def month(self, month: str, dir: Dir) -> tuple[Bytes, Bytes] | None:
        """(↑, ↓) направления за месяц — итог хода (событие возврата); нет — `None`."""


class Move(Protocol):
    # ── действия ─────────────────────────────────────────────────────────────
    def start(self) -> str:
        """«🔀 Переезд на …»: предусловия (`refusals().move`) — отказ `MoveRefused` до перехода; иначе переход
        `button:move_start` (новый эпизод, свежий пакет вне очереди — `Call(PkgBuild)`). Ответ — эпизод (ключ
        `live = move:<id>` событий хода)."""

    def return_start(self) -> None:
        """«↩️ Вернуть пользователей» у основы (и терминал): отказ `MoveRefused` кодом `ReturnRefusal` (`not_away`,
        `peer_down`, `own_tail` — мой хвост ещё переносится к держателю); иначе `button:return_start{button}`."""

    def force(self, seen: Delivery | None, *, by: Literal["chat", "cli"] = "chat") -> None:
        """Рычаг «вернуть без второго сервера»: отказ `MoveRefused` кодом `ForceRefusal` (`not_away`; `peer_up` — на
        связи; закрыта словом `need_release` — не на связи; `too_soon{minutes}` — не на связи меньше
        `FORCE_OFFLINE_S`, от закрытия сессии при `need_release`; `down_unknown` — с какого момента не на связи, не
        известно; `guest_answers` — бот на втором сервере принимает сообщения: `right.delivery_ok(seen)` ложь). `seen
        is None` — сервис доставки не ответил: не отказ (из терминала `by = cli` агент спрашивает исполнителя канала
        сам). Иначе — `button:force_home{ForceIn}`: запись на себя, взятие канала политикой `force`, слияние — когда
        второй сервер вернётся. События `evt_reserveSwitch_forced_home`, `forced_without_merge`."""

    def refusals(self) -> Refusals:
        """Одно чтение для `can`, диалогов и кнопок: отказы переезда, возврата кнопкой и рычага с данными. Ничего не
        пишет; действие проверяет заново."""

    def away(self) -> AwayVerdict:
        """Мешает ли пара действию над хостом — `AwayRule` над строками автоматов в одной транзакции чтения; пары
        нет — всё пусто."""

    # ── слова и такты ────────────────────────────────────────────────────────
    def word_in(self, word: Ask | OpenEph | Up | Taken | Down | Released | Relay | Wiped | Evict) -> None:
        """Слово второй стороны — событием автоматам: `ask` → `out`; `open_eph` → конверт `K` к разовому ключу (не
        годится — `sealed = None`) и `out`; `up`, `taken` → `out`; `down` → `out` и `record` (`down{rec}` вне
        переезда); `released` — части реплики склеиваются у подпакета (отпечаток, пустая ли), целиком — `back`
        (`word:released`), журналом — `back` и `jrn_meta` (`word:released_jrn`); `relay`, `wiped`, `evict` → `back`
        (`wiped` — и `jrn_meta`). Эпизодное слово чужого эпизода — «не мой переход» (охраной); `ack` — после фиксации
        перехода (сессия)."""

    def slow(self) -> None:
        """Такт `reserve.slow`: уведомление пользователям после возврата (один раз на возврат, не раньше
        `RETURN_NOTIFY_DELAY_S`, только идущим через второй сервер и на связи; отметка `move_notified`), счётчики
        клонов (`Traffic.in_tick`)."""

    def execute(self, op: Merge, key: str) -> Event:
        """Исполнитель `Call(op=Merge)` автомата `back` (ключ идемпотентности — `key`: повтор того же ключа отдаёт
        прежний исход, не сливает дважды): `backups.merge_return(cur, base, rep, no_delete, episode=op.gen)`; исход —
        `merge:done{MergeDone}` / `merge:failed{MergeFailed}`; после — `blocks.sync()`, итог трафика `out`."""

    # ── чтения ───────────────────────────────────────────────────────────────
    def traffic(self) -> Traffic: ...

    def replica_ready(self) -> bool:
        """Реплика второй стороны собрана из частей и ждёт слияния (диагностика, чтения)."""


__all__ = ["AwayRule", "Clones", "Move", "MoveRefused", "Traffic"]
