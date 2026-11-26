"""api.py — внутренний договор приёма пользователей второго сервера (`take`, автомат `in`): `Take`, сторона хоста
`TakeHost`.

Приём открывается тремя путями: кнопкой основы (`go_req` → процесс открытия ждёт конверт ключа → `open_eph` →
`go{sealed}`), по кворуму («забираю» — точки шлюзов основы и второго сервера; событие `quorum:open` от
`quorum_cand`) и аварийным кодом администратора основы в боте этого сервера (`code_in`). Процесс открытия —
отдельный юнит службы хоста с песочницей (`zone.open_start`), ход он сообщает операцией агента `reserve.open_step`
(класс клиента `open`; событие `open:step`), не достучавшись — идёт дальше; итог тогда — код завершения юнита
(`zone.open_state` тактом).

Правила, которые держит подпакет:
- общие предусловия любого открытия (`block`): зона свободна (`busy`), мои пользователи на этом сервере
  (`not_home`), «Готов быть резервом» (`not_ready`), направление «к себе» готово (`direction` с данными
  `Direction`), пакет на месте и для открытия без ключа основы — ящик кода его поколения (`no_data`), DNS-запись
  основы не «вручную» (`manual_dns`); автоматический переезд сверх них — пауза `FAIL_DAMPER_S` после срыва
  (`damper`) и `reserve.min_interval_minutes` после состоявшегося автоматического (`interval`); по коду — окно кода
  открыто (`code_closed`, иначе отказ `closed` без подсказки);
- открытие по аварийному коду — как в 4.2.0: гостевой экземпляр пишет решения сразу (держатель эпохи основы + 1 с
  правом записи); момент запуска процесса открытия по коду по часам этого хоста — граница `cut` решений основы: её
  несёт строка `in` (`InData.cut`) и кладёт сам процесс в строку эпохи гостя; открытие не кодом — границы нет;
- окно кода закрывается до запуска процесса (`quorum_cand`); три попытки в час; «код не подошёл» (`CODE_WRONG`) —
  попытка в счёт, не код по форме (`garbled`) — не в счёт;
- входы процесса (точки, код с точкой и ящиком, конверт ключа) — только в памяти подпакета под номером открытия:
  ни в строку автомата, ни в очередь действий, ни в журнал; после перезапуска агента входа нет — перезапуск процесса
  при удержании (`relaunch`) срывается кодом `relaunch_lost`;
- после смены записи процессом открытия (`record_set`) зона не снимается: удержание (`holding`) и доделки
  (запись, подача, вебхук) тактом; до смены записи — срыв со снятием зоны и `down{code, sub, rec}` основе;
- зона обслуживает, а строки `in` нет (открытие из терминала, когда агента не было) — событие
  `zone:serving_unowned`: эпизод принимается по фактам (`zone.state`), гость пишет, как при открытии кодом,
  границу берёт из его слова (`GuestJrn.cut`), администратору — событие.

Не занимается: процессом открытия изнутри (`take/proc`), зоной (`zone`: действия `Host(ZoneAct)`), окном кода и
голосами (`quorum_cand`), правом отвечать в Telegram (`right`), DNS-записью (`record`: `in:wait_fact`, `record:fact`),
гостевым экземпляром (`guest/host`, `guest/inside`), ключами второй стороны («ключ основы мне известен мимо её `K`»
— `Call(KeysExposed)` → `pair/keys`).

Зовут: `ops` (`code_enter` → `code_in`; `evict`; `open_step`; `zone_drop`; чтения `move`, `can`, `code`), автомат
`quorum_cand` (событие `quorum:open` со входом в память — `open_input`), сессия (эпизодные слова основы — события
`word:*`), `guest/host` (слова гостя — события `guest:*`), такт `reserve.slow` и движок (`tick`), исполнитель
`Host(OpenAct)` движка (`execute`).

Сборка (`build.py` подпакета): `Take(engine, zone, package, keys, boxes, record, guest, session, host, settings,
health, clock, mono)` — `engine: fsm.engine.Engine` (автомат `in`, проекция `InView`; исполнитель `Host(OpenAct)`),
`zone: zone.api.Zone` (`state`, `lack`, `guest_db`), `package: package.api.Package` (`received`, `in_drop`),
`keys: pair.keys.api.Keys` (ящик кода: точка этого сервера), `boxes: pair.keys.api.Boxes` (`code_ok`),
`record: record.api.Record` (провайдер, срок `apply_s`, «вручную»), `guest: guest.host.api.GuestHost` (`online`),
`session: session.api.Session` (`alive`, `peer_st`), `host: TakeHost`, `settings` (`reserve.min_interval_minutes`,
`reserve.relay_idle_hours`, `reserve.relay_max_days`, порт канала шлюзов), `health` (`memory`), `clock:
kernel.clock.Clock` (граница `cut` — `clock.moment()` в момент запуска), `mono` — монотонные часы (срок входа в
памяти).
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.reserve.acts.model import CodeEntered, OpenStep
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.fsm.views import MoveKind
from awgbot.agent.reserve.model import TakeBlock
from awgbot.agent.reserve.res.model import Direction
from awgbot.agent.reserve.take.model import OpenAct, OpenBy, OpenSecret
from awgbot.core.zone.model import CertHost, OpenInput, OpenLine, OpenState, Size, WebhookCert
from awgbot.proto.types import Actor


class TakeHost(Protocol):
    """Сторона хоста подпакета `take/_host`: процесс открытия у службы хоста (`core.zone`: `open_start`,
    `open_send`, `open_state`, `open_stop`, `webhook_cert`; классы `agent`, `cli`). Отказ — `kernel.host
    .HostRefused` с кодом службы хоста (`busy{why: guest}`, `failed{why: spawn | dir}`, `denied{why: not_waiting |
    not_running}`); `open_state` не ответил — отказ: «не узнать» — не «не работает»."""

    def open_start(self, data: OpenInput, await_k: bool, pkg_bytes: Size, db_bytes: Size, rep_bytes: Size) -> None: ...

    def open_send(self, line: OpenLine) -> None: ...

    def open_state(self) -> OpenState: ...

    def open_stop(self) -> None: ...

    def webhook_cert(self, host: CertHost) -> WebhookCert: ...


class Take(Protocol):
    # ── действия ─────────────────────────────────────────────────────────────
    def code_in(self, actor: Actor, text: str) -> CodeEntered:
        """Аварийный код из чата или терминала. Вправе — администратор этого сервера или администратор второго
        сервера при открытом окне кода; иначе `closed` (без подсказки). Не код по форме — `garbled` (попыткой не
        считается). Попыток в час не осталось — `limit`; зона занята или идёт приём — `busy`; ящика кода поколения
        пакета нет — `no_box`; предусловия (`block("code")`) — `closed` с причиной данными только администратору
        этого сервера. Иначе: вход процесса (код, точка, ящик) — в память под новым номером открытия, окно кода
        закрывается, переход `button:code_in` (граница `cut` — момент запуска), ответ `pending` — итог придёт ходом
        процесса (`wrong` — «код не подошёл», попытка в счёт; `open_failed` — срыв с кодом `OpenFail`; `opened`)."""

    def evict(self) -> None:
        """«↩️ Вернуть всё на …» у резерва: слово `evict` основе (переход `button:evict`). Отказы
        `reserve.model.EvictRefusal`: `not_hosting` (её пользователей здесь нет), `peer_down` (она не на связи),
        `returning` (возврат уже идёт)."""

    def open_input(self, oid: str, by: OpenBy, secret: OpenSecret) -> None:
        """Вход процесса открытия под номером `oid` — в память подпакета (точки кворума с ящиком, код с точкой и
        ящиком, конверт ключа): до действия `OpenStart`/`OpenSend`. Срок памяти — `OPEN_WAIT_S`; перезапуск агента —
        прочь. Номер выдаёт вызывающий (`take.model.new_oid`) — новый на каждый вход. Только память подпакета под
        своим замком: в базу не ходит, событий не шлёт — звать можно из-под замка входов вызывающего, вне
        транзакций. Запуск не состоялся — положивший вход убирает его сам (`open_drop`)."""

    def open_drop(self, oid: str) -> None:
        """Запуск под номером `oid` не состоялся (событие запуска не прошло либо правило его не взяло): вход — прочь
        из памяти подпакета. Номера нет либо открытие под ним уже идёт — ничего. Те же условия вызова, что у
        `open_input`."""

    def open_step(self, oid: str, step: OpenStep) -> None:
        """Операция `reserve.open_step`: событие `open:step{StepIn(via="agent")}` автомату `in`; чужой номер —
        ничего (охраной); повтор безвреден."""

    def zone_drop(self) -> None:
        """Терминал `awg-bot reserve teardown`: зона и хранилище гостя прочь (пользователи второго сервера
        обрываются), автомат `in` — в `idle` с событием администратору. Зоны нет — ничего."""

    # ── такт и исполнитель ───────────────────────────────────────────────────
    def tick(self) -> None:
        """Такт приёма: юнит процесса со слов службы хоста (`zone.open_state`; завершился без итога —
        `open:step{via="unit"}`), затем `tick:in` (сроки, факты зоны, доделки удержания, пересылка хвоста)."""

    def execute(self, op: OpenAct, key: str) -> Event:
        """Исполнитель `Host(op=OpenAct)` (ключ идемпотентности — `key`): вызов стороны хоста; исход —
        `effect:open{OpenRan}`."""

    # ── чтения ───────────────────────────────────────────────────────────────
    def block(self, kind: MoveKind = "dead") -> TakeBlock | None:
        """Почему приём вида `kind` сейчас не начнётся (правило шапки; `damper`, `interval` — только автоматический
        переезд `dead`/`rf`, `code_closed` — только `code`); `None` — начнётся. Ничего не пишет."""

    def block_dir(self) -> Direction | None:
        """Данные к `block = direction`: направление «к себе»; иначе `None`."""


__all__ = ["Take", "TakeHost"]
