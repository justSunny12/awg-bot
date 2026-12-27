"""_adapter.py — адаптер Telegram установки: включён ли, кто бот, смена токена.

Токен бота сервера пишет `adapter_put` с ожиданием итога.
Файл части бота пишет служба хоста и перезапускает её (агент не перезапускается); бот на новом токене называет
себя у Telegram и,
подключившись к агенту, — агенту (провод агента зовёт `adapter_up` после привета бота → `Ui.identity`):
это и есть сверка токена, другой нет. Назвал себя — новый токен остаётся (`adapter_settle(accepted)`);
сказал, что Telegram токен не принял, — отказ `refused`; сказал, что Telegram не ответил, или не назвал
себя за срок — отказ `unreachable` (токен не проверен); в обоих отказах прежний токен на место (прежнего
не было — адаптер выключен). Срок меряется монотонными часами сборки от передачи токена службе хоста.
Бот установки уже на связи — токен сначала показывается ему (`Ui.getme`): Telegram его не принял —
отказ сразу, файл не тронут. Включение без смены (`adapter_on`) ждёт того же ответа бота, токен не
меняется; итог называется службе хоста так же (`adapter_settle`): не назвал себя — отказ, файл как есть, а
юнит части бота, выключенный до включения, снова выключен (иначе он крутился бы на автозагрузке).
Остановка процесса (`Halt`) будит ожидание ответа бота: итог — как по сроку. Перезапуск части бота не
уложился в срок службы хоста (`timeout`) — итог всё равно за ботом: ожидание и итог — как при ответе.

Итог смены не назван (агент убит посреди ожидания, служба хоста итог не взяла) — его называет первый же ответ бота
(`_left`; что смена ждёт итога, помнит ключ `bot_put`): иначе отложенный прежний файл вернулся бы отказом следующей
смены вместо рабочего.

Сверка на старте (`reconcile`, шаг до открытия диспетчера) закрывает остановку между ответом службы хоста и записью.

Последнее слово бота о Telegram (`Adapter.heard`) — ответ на каждый вопрос «кто ты» (привет, такт канала).
Бот не ответил — связь неизвестна. Смена и выключение сбрасывают слово прежнего процесса.

Каждый вопрос «кто ты» получает номер (поколение) под замком записи; выключение, смена токена и записанный
ответ поднимают порог. Ответ пишется и становится итогом ожидания (`adapter_put`, `adapter_on`), только если его номер
выше порога: ответ, начатый до выключения, до смены токена или раньше уже записанного ответа, — устарел и не пишется
(ни «включён», ни номер прежнего бота, ни слово о Telegram); ожиданию итога годится только ответ на вопрос, заданный
после его начала.

Адаптер бывает выключен (сервер «настроить позже»).
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Final, get_args

from awgbot.agent.channels.telegram._host import Host, Refused
from awgbot.agent.channels.telegram._token import as_int, bot_of, heard_of, shown, token_refused
from awgbot.agent.channels.telegram._unit import Sense
from awgbot.agent.channels.telegram.api import Ui
from awgbot.agent.channels.telegram.model import NO_FILE, Adapter, AdapterInfo, Heard
from awgbot.agent.channels.telegram.store import BOT, LINK, PUT, Store
from awgbot.agent.kernel.wiring import Halt, Plug
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.telegram")

NAME_WAIT_S: Final = 60                 # сколько ждать, что бот на новом токене назовёт себя
_HEARD: Final[dict[str, Heard]] = {h: h for h in get_args(Heard)}      # перечень — один, из типа договора


class Adapters:
    def __init__(self, *, store: Store, host: Host, ui: Plug[Ui], monotonic: Callable[[], float] = time.monotonic,
                 wait_s: float = NAME_WAIT_S, halt: Halt | None = None) -> None:
        self._store: Final = store
        self._host: Final = host
        self._ui: Final = ui
        self._mono: Final = monotonic
        self._wait_s: Final = wait_s
        self._cond: Final = threading.Condition()
        self._put_lock: Final = threading.Lock()
        # последний записанный ответ бота и номер вопроса, на который он ответ (ждущий итога берёт только ответ на
        # вопрос, заданный после начала ожидания)
        self._named: tuple[int, AdapterInfo] | None = None
        self._halt: Final = halt or Halt()
        self._halt.on(self._wake)
        # номера вопросов «кто ты» и порог записи (см. шапку); замок смены токена ответ бота брать не может — его держит
        # ждущий ответа
        self._rec: Final = threading.Lock()
        self._seq = 0
        self._floor = 0
        self._sense: Final = Sense(host)

    # ── кто бот ──────────────────────────────────────────────────────────────

    def adapter(self) -> Adapter:
        got = self._store.get(BOT)
        if not got.get("on"):
            return Adapter(on=False)
        return Adapter(on=True, number=max(0, as_int(got.get("number"))), handle=str(got.get("handle") or "")[:64],
                       name=str(got.get("name") or "")[:128],
                       heard=self._heard())

    def _heard(self) -> Heard | None:
        """Последнее слово бота о Telegram; не разобрано — как нет («не узнать»)."""
        got = self._store.get(LINK).get("heard")
        return _HEARD.get(got) if isinstance(got, str) else None

    def _hear(self, heard: Heard | None) -> None:
        """Записать слово бота о Telegram при изменении."""
        got = self._store.get(LINK)
        want: dict[str, object] = {} if heard is None else {"heard": heard}
        if want != got:
            self._store.put(LINK, want)

    def _raise(self) -> None:
        """Поднять порог записи (замок записи взят): ответы на вопросы, заданные раньше, устарели."""
        self._seq += 1
        self._floor = self._seq

    def adapter_up(self) -> None:
        with self._rec:
            self._seq += 1
            asked = self._seq
        try:
            info = self._ui.get().identity()
        except ApiError as e:
            log.info("адаптер Telegram: бот не назвал себя (%s) — прежняя запись", e.name)
            self._answered(asked, None)
            return
        self._answered(asked, info)
        self._left(info)

    def _left(self, info: AdapterInfo) -> None:
        """Назвать итог смены, которую никто не ждёт. Идёт своя смена или включение — итог за ними. Назвался другой
        бот или Telegram не ответил — токен не проверен: до следующего ответа."""
        if not self._store.get(PUT) or not self._put_lock.acquire(blocking=False):
            return
        try:
            left = self._store.get(PUT)
            named = info.ok and info.bot_id == as_int(left.get("number"))
            if not left or not (named or heard_of(info) == "refused"):
                return
            self._settle(info.ok, "смена токена, прерванная остановкой агента")
        except ApiError:
            pass                                         # строка журнала есть; повторит следующий ответ бота
        finally:
            self._put_lock.release()

    def _answered(self, asked: int, info: AdapterInfo | None) -> None:
        """Ответ на вопрос `asked` (`None` — бот не ответил): пишется и становится итогом ожидания, только если после
        вопроса не было ни выключения, ни постановки, ни записанного ответа на более поздний вопрос."""
        with self._rec:
            if asked <= self._floor:
                log.info("адаптер Telegram: ответ бота устарел, пока шёл (выключение, постановка или ответ свежее) — "
                         "не записан")
                return
            self._floor = asked
            self._hear(None if info is None else heard_of(info))
            if info is None:
                return
            if info.ok and info.bot_id is not None:
                self._store.put(BOT, {"on": True, "number": int(info.bot_id), "handle": info.username[:64],
                                      "name": info.name[:128]})
            else:
                log.info("адаптер Telegram: бот не назвал себя (%s) — прежняя запись", info.why or "unreachable")
            with self._cond:
                self._named = (asked, info)
                self._cond.notify_all()

    def _put_off(self) -> None:
        """Запись «выключен»: под замком записи и с порогом — ответ бота, начатый раньше, её не перекроет."""
        with self._rec:
            self._raise()
            self._store.put(BOT, {"on": False})

    def reconcile(self) -> None:
        """Сверка записи адаптера с юнитом на старте."""
        if self._store.get(BOT).get("on") and self._sense.enabled() is False:
            self._put_off()
            log.info("адаптер Telegram: юнит части бота выключен — записано «выключен»")

    def ask(self) -> None:
        """Такт сервера: бот замечает смену связи с Telegram сам, агент узнаёт её только вопросом «кто ты». Идёт смена
        токена — не спрашивает: ответ прежнего процесса на прежнем токене сошёл бы за итог смены."""
        if self._put_lock.locked():
            return
        if self.adapter().on:
            self.adapter_up()

    # ── включить, сменить, выключить ─────────────────────────────────────────

    def adapter_put(self, token: str) -> Adapter:
        token = token.strip()
        with self._put_lock:
            self._unlink()
            # токен не по форме или Telegram его не принял — отказ до записи; бота нет или Telegram не ответил —
            # итог скажет бот на новом токене
            shown(self._ui, token)
            start = self._asked()
            deadline = self._mono() + self._wait_s
            # до вызова; отказ вызова отметку не снимает: служба хоста, не ждущая итога, на него ничего не делает
            self._store.put(PUT, {"number": bot_of(token)})
            try:
                self._host.adapter_put(token)
            except Refused as e:
                if e.code == "invalid":
                    raise token_refused("shape") from None
                if e.code != "timeout":                # перезапуск не уложился в срок: итог всё равно скажет бот
                    raise e.error from None
            named = self._named_since(start, deadline, bot_of(token))
            accepted = named is not None and named.ok and bool(named.bot_id)
            self._settle(accepted, "смена токена")
            if not accepted:
                raise token_refused("refused" if named is not None and named.why == "refused" else "unreachable")
            return self.adapter()

    def adapter_on(self) -> Adapter:
        with self._put_lock:
            start = self._asked()
            deadline = self._mono() + self._wait_s
            try:
                self._host.adapter_on()
            except Refused as e:
                if e.code == "failed" and e.why == "absent":
                    raise ApiError("failed", {"why": NO_FILE}) from None
                if e.code != "timeout":                # перезапуск не уложился в срок: итог всё равно скажет бот
                    raise e.error from None
            # номер бота лежащего токена агенту не известен: итог — первый ответ после перезапуска
            named = self._named_since(start, deadline, None)
            accepted = named is not None and named.ok and bool(named.bot_id)
            self._settle(accepted, "включение по лежащему токену", lenient=True)
            if not accepted:
                raise token_refused("refused" if named is not None and named.why == "refused" else "unreachable")
            return self.adapter()

    def _asked(self) -> int:
        """Номер последнего заданного вопроса «кто ты»: итог ожидания — ответ на вопрос после него."""
        with self._rec:
            return self._seq

    def _named_since(self, start: int, deadline: float, bot: int | None) -> AdapterInfo | None:
        """Ждать, что бот на новом токене ответит, кто он (записанный ответ на вопрос после `start`), — до
        `deadline` монотонных часов. Ответ бота — итог (назвал себя или сказал, почему нет); `None` — не ответил
        за срок. Назвался другой бот (номер не тот, что в токене: прежний бот ещё на связи, пока
        служба хоста его перезапускает) — это ответ не о новом токене: ждать дальше. `bot` не назван —
        годится любой ответ. Остановка процесса — `None` сразу, если ответа ещё нет: ответ, пришедший вместе с
        ней, — всё равно итог."""
        with self._cond:
            while True:
                got = self._named
                if got is not None and got[0] > start:
                    asked, named = got
                    if not named.ok or bot is None or named.bot_id == bot:
                        return named
                    start = asked
                left = deadline - self._mono()
                if left <= 0 or self._halt.is_set():
                    return None
                self._cond.wait(left)

    def _wake(self) -> None:
        with self._cond:
            self._cond.notify_all()

    def _settle(self, accepted: bool, what: str, *, lenient: bool = False) -> None:
        """Итог — службе хоста. `lenient` — принятому итогу отказ службы хоста не помеха: бот уже назвал себя,
        а отметку «юнит был выключен» снимет следующая команда адаптера."""
        try:
            how = self._host.adapter_settle(accepted)
        except Refused as e:
            if lenient and accepted:
                log.warning("адаптер Telegram: итог (%s) не принят службой хоста (%s)", what, e)
                return
            log.error("адаптер Telegram: итог (%s) не принят службой хоста (%s)", what, e)
            raise e.error from None
        self._store.put(PUT, {})
        if how == "off":
            self._put_off()
        log.info("адаптер Telegram: %s — итог: %s (%s)", what, "принят" if accepted else "не принят", how)

    def adapter_off(self) -> bool:
        with self._put_lock:
            try:
                was = self._host.adapter_off()
            except Refused as e:
                raise e.error from None
            self._put_off()
            self._unlink()
            self._store.put(PUT, {})
            return was

    def _unlink(self) -> None:
        """Сброс слова прежнего процесса и подъём порога записи."""
        with self._rec:
            self._raise()
            if self._store.get(LINK):
                self._store.put(LINK, {})


__all__ = ["Adapters", "NAME_WAIT_S"]
