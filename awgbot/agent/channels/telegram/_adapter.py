"""_adapter.py — адаптер Telegram установки: включён ли, кто бот, смена токена.

Токен бота установки — один путь и один писатель: `adapter_put`. Файл части бота пишет служба хоста
и перезапускает её (агент не перезапускается); бот на новом токене называет себя у Telegram и,
подключившись к агенту, — агенту (провод агента зовёт `adapter_up` после привета бота → `Ui.identity`):
это и есть сверка токена, другой нет. Назвал себя — новый токен остаётся (`adapter_settle(accepted)`);
сказал, что Telegram токен не принял, — отказ `refused`; сказал, что Telegram не ответил, или не назвал
себя за срок — отказ `unreachable` (токен не проверен); в обоих отказах прежний токен на место (прежнего
не было — адаптер выключен). Срок меряется монотонными часами сборки от передачи токена службе хоста.
Бот установки уже на связи — токен сначала показывается ему (`Ui.getme`): Telegram его не принял —
отказ сразу, файл не тронут. Включение без смены (`adapter_on`) ждёт того же ответа бота, но токен не
меняется, и откатывать нечего: не назвал себя — отказ, файл как есть.

Адаптера может не быть (шлюз «без бота», сервер «настроить позже») — законное состояние, а не отказ.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Callable, Final

from awgbot.agent.channels.telegram._host import Host, Refused
from awgbot.agent.channels.telegram.api import Ui
from awgbot.agent.channels.telegram.model import (NO_ADAPTER, NO_FILE, TOKEN, Adapter, AdapterInfo, BotIdentity,
                                                  TokenCheck)
from awgbot.agent.channels.telegram.store import BOT, Store
from awgbot.agent.kernel.wiring import Plug
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.telegram")

# форма токена бота: номер бота, двоеточие, не меньше 20 знаков (та же, что у службы хоста)
SHAPE: Final = re.compile(r"[0-9]{1,20}:[A-Za-z0-9_-]{20,}")
NAME_WAIT_S: Final = 60                 # сколько ждать, что бот на новом токене назовёт себя


def _token(check: TokenCheck) -> ApiError:
    return ApiError("failed", {"why": TOKEN, "check": check})


def _no_adapter() -> ApiError:
    return ApiError("failed", {"why": NO_ADAPTER})


class Adapters:
    def __init__(self, *, store: Store, host: Host, ui: Plug[Ui], monotonic: Callable[[], float] = time.monotonic,
                 wait_s: float = NAME_WAIT_S) -> None:
        self._store: Final = store
        self._host: Final = host
        self._ui: Final = ui
        self._mono: Final = monotonic
        self._wait_s: Final = wait_s
        self._cond: Final = threading.Condition()
        self._put_lock: Final = threading.Lock()
        self._gen = 0                                  # сколько раз бот называл себя за процесс
        self._named: AdapterInfo | None = None         # что он ответил в последний раз

    # ── кто бот ──────────────────────────────────────────────────────────────

    def adapter(self) -> Adapter:
        got = self._store.get(BOT)
        if not got.get("on"):
            return Adapter(on=False)
        return Adapter(on=True, number=max(0, _int(got.get("number"))), handle=str(got.get("handle") or "")[:64],
                       name=str(got.get("name") or "")[:128])

    def adapter_up(self) -> None:
        try:
            info = self._ui.get().identity()
        except ApiError as e:
            log.info("адаптер Telegram: бот не назвал себя (%s) — прежняя запись", e.name)
            return
        if info.ok and info.bot_id is not None:
            self._store.put(BOT, {"on": True, "number": int(info.bot_id), "handle": info.username[:64],
                                  "name": info.name[:128]})
        else:
            log.info("адаптер Telegram: бот не назвал себя (%s) — прежняя запись", info.why or "unreachable")
        with self._cond:
            self._gen += 1
            self._named = info
            self._cond.notify_all()

    # ── чей токен ────────────────────────────────────────────────────────────

    def probe(self, token: str) -> BotIdentity:
        if SHAPE.fullmatch(token.strip()) is None:
            raise _token("shape")
        try:
            got = self._ui.get().getme(token.strip())
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") == TOKEN:
                raise _token("shape" if e.data.get("check") == "shape" else "refused") from None
            raise _no_adapter() from None
        if got is None:
            raise _no_adapter()
        return got

    # ── включить, сменить, выключить ─────────────────────────────────────────

    def adapter_put(self, token: str) -> Adapter:
        token = token.strip()
        with self._put_lock:
            self._shown(token)
            with self._cond:
                start = self._gen
            deadline = self._mono() + self._wait_s
            try:
                self._host.adapter_put(token)
            except Refused as e:
                if e.code == "invalid":
                    raise _token("shape") from None
                raise e.error from None
            named = self._named_since(start, deadline, _bot_of(token))
            accepted = named is not None and named.ok and bool(named.bot_id)
            self._settle(accepted)
            if not accepted:
                raise _token("refused" if named is not None and named.why == "refused" else "unreachable")
            return self.adapter()

    def adapter_on(self) -> Adapter:
        with self._put_lock:
            with self._cond:
                start = self._gen
            deadline = self._mono() + self._wait_s
            try:
                self._host.adapter_on()
            except Refused as e:
                if e.code == "failed" and e.why == "absent":
                    raise ApiError("failed", {"why": NO_FILE}) from None
                raise e.error from None
            # номер бота лежащего токена агенту не известен: итог — первый ответ после перезапуска
            named = self._named_since(start, deadline, None)
            if named is None or not named.ok or not named.bot_id:
                raise _token("refused" if named is not None and named.why == "refused" else "unreachable")
            log.info("адаптер Telegram: включён по лежащему токену")
            return self.adapter()

    def _shown(self, token: str) -> None:
        """Токен не по форме — отказ; бот на связи и Telegram токен не принял — отказ до записи."""
        if SHAPE.fullmatch(token) is None:
            raise _token("shape")
        try:
            self._ui.get().getme(token)
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") == TOKEN:
                raise _token("shape" if e.data.get("check") == "shape" else "refused") from None
            # бота нет или Telegram не ответил — итог скажет бот на новом токене

    def _named_since(self, start: int, deadline: float, bot: int | None) -> AdapterInfo | None:
        """Ждать, что бот на новом токене ответит, кто он (`adapter_up` после `start`), — до `deadline`
        монотонных часов. Ответ бота — итог (назвал себя или сказал, почему нет); `None` — не ответил
        за срок. Назвался другой бот (номер не тот, что в токене: прежний бот ещё на связи, пока
        служба хоста его перезапускает) — это ответ не о новом токене: ждать дальше. `bot` не назван —
        годится любой ответ."""
        with self._cond:
            while True:
                named = self._named
                if self._gen > start and named is not None:
                    if not named.ok or bot is None or named.bot_id == bot:
                        return named
                    start = self._gen
                left = deadline - self._mono()
                if left <= 0:
                    return None
                self._cond.wait(left)

    def _settle(self, accepted: bool) -> None:
        try:
            how = self._host.adapter_settle(accepted)
        except Refused as e:
            log.error("адаптер Telegram: итог смены токена не принят службой хоста (%s)", e)
            raise e.error from None
        if how == "off":
            self._store.put(BOT, {"on": False})
        log.info("адаптер Telegram: смена токена — %s (%s)", "принята" if accepted else "не принята", how)

    def adapter_off(self) -> bool:
        try:
            was = self._host.adapter_off()
        except Refused as e:
            raise e.error from None
        self._store.put(BOT, {"on": False})
        return was


def _bot_of(token: str) -> int:
    """Номер бота токена — его часть до двоеточия (форма уже проверена)."""
    return _int(token.partition(":")[0])


def _int(value: object) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return 0


__all__ = ["Adapters", "NAME_WAIT_S", "SHAPE"]
