"""api.py — внутренний договор права отвечать в Telegram при переезде (`right`, автомат `right`): `Right`.

Подпакет решает, у кого из двух серверов пары сейчас очередь сообщений бота основы, и исполняет это действиями
`Tg(op=…)` над договором модуля канала (`channels.telegram.api.Api`: `check`, `prepare`, `hand`, `take`, `want_put`);
сам в Telegram не ходит и токена не знает. Порт `channels.telegram.Pair` (его исполняет `reserve/serves.py`) приходит
сюда: слово интерфейса об опросе — событие `tg:poll_said`, «канал забран этим сервером» — `tg:took`, «гостю можно
принимать» — `guest_allow`.

Правила, которые держит подпакет:
- передача (`out:hand{epoch}`): `want = off` и подтверждение пачки одним шагом `hand`; отказ — право остаётся здесь,
  шаг передачи `out` повторяется; передано — `right:handed` автомату `out`; после срока подтверждения — проверка
  `check` по `out:check`: слово Telegram после передачи — вердикт `right:verdict` (`peer` — переезд состоялся,
  `mine` — вебхука нет: срыв, опрос сам не начинается, `want = poll` по `out:abort`);
- взятие (`back:take{epoch, forced, policy}`, свой зависший вебхук, пульт): `take` — адрес приёма снят → слово паре
  (`tg:took`) → опрос; `retry` — счёт попыток поля строки по ключу (эпоха, политика), «не удаётся» — один раз на
  попытке `TAKE_TELL` у политики `return` и через `FORCE_TELL_S` у рычага (`evt_channel_take_stuck`); `refused` (не
  `forced`, вторая сторона законно держит) — `right:refused` автомату `back`;
- зависший вебхук второй стороны дома или в отъезде: запись на мне и (живой резерв моих не несёт `STUCK_IDLE_S`
  или пары нет на связи `STUCK_PAIR_S`) — взятие `forced` политикой `stuck` (проверка раз в `STUCK_PROBE_S` ± 40 %
  сроком строки); после взятия — `right:verdict{mine, by: stuck}` автомату `out` и `right:taken` автомату `back`
  (рычаг ждёт слияния), событие `evt_channel_reserve_hold_removed` (без рычага);
- пульт: в отъезде линк пары молчит, а бот на резерве не принимает сообщения (очередь больше `HOOK_PENDING_MAX` или
  ошибка доставки свежее `HOOK_ERR_S`) подряд `PULT_AFTER_S` — взятие политикой `pult` (только по факту снятого
  адреса — `pult`, `evt_channel_taken`); «📤 Вернуть бота на …» (`pult_give`) — слово `pult_back{at}` второй
  стороне, состояние `pult` до её 409 (`tg:poll_said{away}` — `away`, `evt_channel_handed`);
- резерв: `in:prepare` → `prepare` (пул адресов, подача зоны, файервол) → `right:ready` автомату `in` → гостю
  `tg{go, foreign}` (`GuestSay`) → вебхук поставлен (`guest:tg_taken`); слово гостя о вебхуке (`guest:webhook`) —
  «не здесь» и застой доставки событиями `evt_channel_foreign_owner`, `evt_channel_webhook_stalled` (по смене);
  основа забрала Telegram вне переезда (`word:taken`) или держит пульт (`st.tg_pult`, `evt_channel_at_primary` один
  раз на отметку) — гостю вебхук не ставить (`tg{go: false}`) до конца эпизода или до `pult_back`;
- «Telegram не ответил» — не отказ: у рычага — `delivery_ok(None)` разрешает.

Не занимается: механизмом канала (`channels.telegram`), обходом Telegram через резерв на шлюзе (`gw.reserve`), словами
для человека (бот), записью DNS (`record`), решением о переезде и возврате (`out`, `back`, `in`).

Зовут: `ops` (`pult_give`; диалог рычага — `delivery_ok`; ресурсы `move`, `can` — `pult`, `pult_refusal`), `move`
(`force` — `delivery_ok`), `reserve/serves.py` (порт `channels.telegram.Pair`: `guest_allow`, `poll_said`, `took`;
`serving` — `InView`, `paired` — строка пары), исполнитель `Tg` движка (`execute`), сессия (слова `taken`,
`pult_back`, `st` второй стороны — события таблицы), `guest/host` (`guest:webhook`, `guest:rearm_done`,
`guest:tg_taken`).

Сборка (`build.py` подпакета): `Right(engine, telegram, session, guest, store, record, clock, mono, spread)` —
`engine: fsm.engine.Engine` (автомат `right`, проекция `RightView`; исполнитель `Tg`), `telegram:
channels.telegram.api.Api` (вызовы — внутренние операции модуля; `failed{why: no_adapter}` — исход `failed`, не
исключение), `session: session.api.Session` (`alive`, `peer_st`), `guest: guest.ctl.api.GuestSide` (`tg`,
`tg_retake`; нет связи — `ConnectionError`), `store: pair.store.api.PairStore` (имя второй стороны для `prepare`),
`record: record.api.Record` (`facts().probed`, `own_ip` — «запись на мне»), `clock: kernel.clock.Clock`, `mono` —
монотонные часы, `spread` — разброс сроков проб (± 40 %).
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.channels.telegram.model import PollWhy, PollWord
from awgbot.agent.reserve.acts.model import Delivery
from awgbot.agent.reserve.fsm.table import Event, Tg
from awgbot.agent.reserve.model import PultRefusal
from awgbot.agent.reserve.res.model import Pult


class Right(Protocol):
    # ── действия ─────────────────────────────────────────────────────────────
    def pult_give(self) -> None:
        """«📤 Вернуть бота на …» у основы: переход `button:pult_give` — слово `pult_back{at}` второй стороне,
        отметка «отдаётся». Отказы `PultRefused` кодом `reserve.model.PultRefusal`: `not_mine` (Telegram бота не
        здесь — не `pult`), `peer_down` (вторая сторона не на связи живым словом), `not_hosting` (она моих не несёт),
        `giving` (уже отдаётся, `PULT_GIVE_WAIT_S` не вышел)."""

    def delivery_ok(self, seen: Delivery | None) -> bool:
        """Рычаг «вернуть без второго сервера»: бот на второй стороне не принимает сообщения — очередь больше
        `HOOK_PENDING_MAX` или ошибка доставки свежее `HOOK_ERR_S` (`True` — рычаг можно); адрес приёма не стоит —
        `True`; `seen is None` (сервис доставки не ответил) — `True`: «Telegram не ответил» — не отказ. Ничего не
        пишет."""

    # ── порт `channels.telegram.Pair` ────────────────────────────────────────
    def guest_allow(self) -> None:
        """Гостю второй стороны — `tg{go, foreign}` по локальному каналу (`foreign` — вебхук прошлого запуска не
        здесь); основа держит пульт или забрала Telegram — `go = false`. Нет связи — `OSError` (шаг `prepare`
        отвечает `failed{why: peer}`)."""

    def poll_said(self, word: PollWord, why: PollWhy, url: str) -> None:
        """Слово интерфейса об опросе — событие `tg:poll_said{PollSaid}`; не мой переход — ничего."""

    def took(self) -> None:
        """Канал забран этим сервером (адрес приёма снят, перед пуском опроса) — событие `tg:took`."""

    # ── исполнитель ──────────────────────────────────────────────────────────
    def execute(self, op: Tg, key: str) -> Event:
        """Исполнитель `Tg(op=…)` автомата `right` (ключ идемпотентности — `key`): `hand` → `effect:tg_hand{HandOut}`;
        `take` → `effect:tg_take{TakeOut}` (шаг счёта — политика строки, `tell_at` — `TAKE_TELL` у политики `return`,
        иначе 0; сверить: у `fsm.table.Tg` нет полей `step`, `tell_at`, их берёт исполнитель из строки `right`);
        `check` → `effect:tg_check{CheckOut}`; `prepare` → `effect:tg_prepare{PrepareOut}` (вторая сторона — по
        строке пары; у `Tg` поля нет); `want` → `effect:tg_want{WantOut}`. Отказ модуля канала кодом — тело исхода, не
        исключение; интерфейс не ответил — `unknown` / `retry` / `failed{no_adapter}` по виду."""

    # ── чтения ───────────────────────────────────────────────────────────────
    def pult(self) -> Pult | None:
        """Пульт у основы (ресурс `Move.pult`): с какого момента и отдаётся ли; нет — `None`."""

    def pult_refusal(self) -> PultRefusal | None:
        """Почему «📤 Вернуть бота на …» сейчас нельзя (ресурс `Can.pult_give`); можно — `None`."""

    def tg_checked(self) -> bool:
        """Подтверждено ли право отвечать словом Telegram на шаге подтверждения переезда (`Outbound.tg_checked`)."""


class PultRefused(Exception):
    def __init__(self, why: PultRefusal) -> None:
        super().__init__(why)
        self.why: PultRefusal = why


__all__ = ["PultRefused", "Right"]
