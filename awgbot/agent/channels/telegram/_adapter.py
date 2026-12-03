"""_adapter.py — адаптер Telegram установки: включён ли, кто бот, смена токена.

Токен бота установки пишут только `adapter_put` (с ожиданием итога) и `adapter_lay` (без ожидания, ниже).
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

Постановка без ожидания (`adapter_lay`, шлюз: раздел `bot` документа) кладёт токен тем же путём службы хоста, но
ответ — сразу, а итог (`adapter_settle`) называется, когда бот на новом токене скажет о себе (`adapter_up`), сколько
бы ни прошло: поток канала, принёсший документ, не держится, и «Telegram не ответил» не возвращает прежний токен.
Ожидание и «Telegram не принял» лежат ключом `bot_link` (номер бота, не токен) — переживают перезапуск агента; итог
выносит только соединение бота, открытое после постановки: прежний бот в окне перезапуска о новом токене не судит.
«Не принят» помнится до вызова службы хоста (`{wait, refused: true}`): агент, остановленный между её ответом и записью
итога, на следующем вопросе «кто ты» (привет, такт) повторяет `adapter_settle(False)` без вопроса боту. Записи итога
идут в порядке «`bot_identity`, затем `bot_link`»: отметка повтора снимается последней — обрыв между ними повторяет
итог, а не оставляет «включён» при снятом юните. Повтор уже вынесенного итога служба хоста отвечает `idle`, не говоря,
вернулся ли прежний или адаптер выключен: это говорит юнит части бота (включён ли он, `Host.adapter_enabled`); не
узнать — отметка стоит, итог повторит следующий вопрос «кто ты» (строка журнала — раз на череду неудач, с причиной:
systemd не ответил, слово systemd вне перечня, отказ службы хоста). Её отказ `failed{why: restart}` — итог вынесен
(прежний файл уже на месте): ожидание прочь, отметка стоит. `failed{why: stop}` — юнит не остановился, итог службы
хоста не доведён (первый токен: отметки её ожидания на месте): запись адаптера — по юниту, отметка повтора остаётся до
однозначного итога; прочие отказы — ждать следующего вопроса «кто ты».
Вторая постановка до итога, которой служба хоста отказала после того, как файл лёг (`failed{why: enable |
restart}`: в ожидании отложенное на место не возвращается), ждёт итога своего номера; отказ до файла — прежнее
ожидание.

Сверка на старте (`reconcile`, шаг до открытия диспетчера) закрывает остановку между ответом службы хоста и записью.

Последнее слово бота о Telegram (`Adapter.heard`) — ответ на каждый вопрос «кто ты» (`adapter_up`: привет бота, такт
монитора шлюза, на сервере — свой такт периода `monitor`), тем же ключом `bot_link`: коммит будит снимок шлюза
серверу. Бот не ответил — «не узнать» (`None`), а не «Telegram не отвечает»: молчание бота агенту — не слово о
Telegram. Постановка, смена и выключение слово снимают — оно было о прежнем процессе бота. Пока итог положенного
токена ждёт, слово даёт только соединение, открытое после постановки: ответ прежнего соединения и «бота нет»
(заглушка порта — один и тот же объект) — «не узнать». Положенный токен не принят и прежний вернулся — слова нет: о
положенном токене говорит `refused`, о связи — следующий ответ прежнего бота. Бот отключился вне ожидания (или агент
перезапущен) — слово отстаёт до ближайшего вопроса «кто ты».

Каждый вопрос «кто ты» получает номер (поколение) под замком записи; выключение, постановка, смена токена и записанный
ответ поднимают порог. Ответ пишется и становится итогом ожидания (`adapter_put`, `adapter_on`), только если его номер
выше порога: ответ, начатый до выключения, до постановки или раньше уже записанного ответа, — устарел и не пишется
(ни «включён», ни номер прежнего бота, ни слово о Telegram); ожиданию итога годится только ответ на вопрос, заданный
после его начала.

Адаптера может не быть (шлюз «без бота», сервер «настроить позже») — законное состояние, а не отказ.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Final, get_args

from awgbot.agent.channels.telegram._host import Host, Refused
from awgbot.agent.channels.telegram._unit import Sense
from awgbot.agent.channels.telegram.api import Ui
from awgbot.agent.channels.telegram.model import (NO_ADAPTER, NO_FILE, TOKEN, TOKEN_FORM, Adapter, AdapterInfo,
                                                  BotIdentity, Heard, TokenCheck)
from awgbot.agent.channels.telegram.store import BOT, LINK, Store
from awgbot.agent.kernel.wiring import Halt, Plug
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.telegram")

# форма токена бота: номер бота, двоеточие, не меньше 20 знаков (та же, что у службы хоста)
NAME_WAIT_S: Final = 60                 # сколько ждать, что бот на новом токене назовёт себя
_HEARD: Final[dict[str, Heard]] = {h: h for h in get_args(Heard)}      # перечень — один, из типа договора
_WAITS: Final = "адаптер Telegram: итог положенного токена не принят службой хоста (%s) — ждёт"


def _token(check: TokenCheck) -> ApiError:
    return ApiError("failed", {"why": TOKEN, "check": check})


def _no_adapter() -> ApiError:
    return ApiError("failed", {"why": NO_ADAPTER})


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
        # соединение бота, бывшее на месте порта при постановке без ожидания: его ответ — не итог нового токена
        # (память процесса — после перезапуска агента прежнего соединения нет, итог выносит первый привет)
        self._laid_ui: object | None = None
        # номера вопросов «кто ты» и порог записи (см. шапку); замок постановки ответ бота брать не может — его держит
        # ждущий ответа
        self._rec: Final = threading.Lock()
        self._seq = 0
        self._floor = 0
        self._sense: Final = Sense(host)

    # ── кто бот ──────────────────────────────────────────────────────────────

    def adapter(self) -> Adapter:
        got = self._store.get(BOT)
        wait, refused = self._link()
        if not got.get("on"):
            return Adapter(on=False, refused=refused)
        return Adapter(on=True, number=max(0, _int(got.get("number"))), handle=str(got.get("handle") or "")[:64],
                       name=str(got.get("name") or "")[:128], waiting=bool(wait), refused=refused,
                       heard=self._heard())

    def _heard(self) -> Heard | None:
        """Последнее слово бота о Telegram; не разобрано — как нет («не узнать»)."""
        got = self._store.get(LINK).get("heard")
        return _HEARD.get(got) if isinstance(got, str) else None

    def _hear(self, heard: Heard | None) -> None:
        """Записать слово бота о Telegram рядом с итогом постановки (прочие поля ключа как есть); то же — не
        пишется: коммит будил бы снимок шлюза на каждом такте монитора."""
        got = self._store.get(LINK)
        want: dict[str, object] = {k: v for k, v in got.items() if k != "heard"}
        if heard is not None:
            want["heard"] = heard
        if want != got:
            self._store.put(LINK, want)

    def _link(self) -> tuple[int, bool]:
        """Итог положенного токена: номер бота, которого ждём (0 — не ждём), и «Telegram не принял». Не разобрано —
        как нет."""
        got = self._store.get(LINK)
        wait = got.get("wait")
        return (wait if isinstance(wait, int) and not isinstance(wait, bool) and wait > 0 else 0,
                got.get("refused") is True)

    def _raise(self) -> None:
        """Поднять порог записи (замок записи взят): ответы на вопросы, заданные раньше, устарели."""
        self._seq += 1
        self._floor = self._seq

    def adapter_up(self) -> None:
        while True:
            # номер вопроса и «ждёт ли итог» — одним взглядом под замком записи: постановка пишет ожидание под ним же
            with self._rec:
                self._seq += 1
                asked, laid = self._seq, bool(self._link()[0])
            if not laid:
                break
            # итог положенного токена — под замком постановки: вторая постановка не разминётся с итогом первой
            with self._put_lock:
                if self._link()[0]:
                    self._laid_outcome()
                    return
        try:
            info = self._ui.get().identity()
        except ApiError as e:
            log.info("адаптер Telegram: бот не назвал себя (%s) — прежняя запись", e.name)
            self._answered(asked, None)
            return
        self._answered(asked, info)

    def _answered(self, asked: int, info: AdapterInfo | None) -> None:
        """Ответ на вопрос `asked` (`None` — бот не ответил): пишется и становится итогом ожидания, только если после
        вопроса не было ни выключения, ни постановки, ни записанного ответа на более поздний вопрос."""
        with self._rec:
            if asked <= self._floor:
                log.info("адаптер Telegram: ответ бота устарел, пока шёл (выключение, постановка или ответ свежее) — "
                         "не записан")
                return
            self._floor = asked
            self._hear(None if info is None else _heard_of(info))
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

    # ── чей токен ────────────────────────────────────────────────────────────

    def probe(self, token: str) -> BotIdentity:
        if TOKEN_FORM.fullmatch(token.strip()) is None:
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

    def _laid_outcome(self) -> None:
        """Слово бота об итоге положенного токена (замок постановки взят, ожидание есть)."""
        wait, decided = self._link()
        if not decided:
            ui = self._ui.get()
            if self._laid_ui is not None and ui is self._laid_ui:
                log.info("адаптер Telegram: ответ прежнего соединения бота — итог положенного токена ждёт нового")
                # прежнее соединение (или «бота нет» и до, и после постановки) о новом токене не судит: слово,
                # сказанное ботом на новом токене, ушло вместе с его соединением
                self._hear_now(None)
                return
            try:
                info = ui.identity()
            except ApiError as e:
                log.info("адаптер Telegram: бот не назвал себя (%s) — итог положенного токена ждёт", e.name)
                self._hear_now(None)
                return
            self._hear_now(_heard_of(info))
            if info.ok and info.bot_id == wait:
                self._accept_laid(info)
                return
            if info.ok or info.why != "refused":
                log.info("адаптер Telegram: итог положенного токена ждёт (%s)",
                         info.why or ("другой бот" if info.ok else "unreachable"))
                return
            # итог вынесен до вызова службы хоста: остановка между её ответом и записью не теряет его
            with self._rec:
                self._raise()
                self._store.put(LINK, {"wait": wait, "refused": True, "heard": "refused"})
        self._refuse_laid()

    def _hear_now(self, heard: Heard | None) -> None:
        """Слово об итоге положенного токена (замок постановки взят): свежее любого начатого раньше ответа."""
        with self._rec:
            self._raise()
            self._hear(heard)

    def _accept_laid(self, info: AdapterInfo) -> None:
        try:
            self._host.adapter_settle(True)
        except Refused as e:
            self._sense.once("settle", str(e), _WAITS, e)
            return
        with self._rec:
            self._raise()
            # отметка ожидания снимается последней: обрыв между записями повторит итог, а не потеряет его
            self._store.put(BOT, {"on": True, "number": int(info.bot_id or 0), "handle": info.username[:64],
                                  "name": info.name[:128]})
            self._store.put(LINK, {"heard": "ok"})
        self._laid_ui = None
        self._sense.done("settle")
        log.info("адаптер Telegram: положенный токен принят")

    def _refuse_laid(self, enabled: bool | None = None) -> None:
        """Итог «Telegram не принял» — службе хоста. Отказ перезапуска — итог всё равно вынесен (прежний файл уже на
        месте); отказ остановки — итог не доведён: запись адаптера по юниту, отметка остаётся; иной отказ — отметка
        остаётся, итог повторит следующий вопрос «кто ты». `enabled` — состояние юнита, уже прочитанное вызывающим."""
        try:
            how = self._host.adapter_settle(False)
        except Refused as e:
            if e.code != "failed" or e.why not in ("restart", "stop"):
                self._sense.once("settle", str(e), _WAITS, e)
                return
            if e.why == "stop":
                self._sense.once("settle", str(e), "адаптер Telegram: юнит части бота не остановлен (%s) — итог "
                                 "«не принят» повторится", e)
                if (self._sense.enabled() if enabled is None else enabled) is False:
                    self._put_off()
                return
            log.warning("адаптер Telegram: Telegram не принял положенный токен, служба хоста не довела итог (%s)", e)
            how = "restored"
        off = how == "off"
        if how == "idle":
            # итог вынесен раньше, а запись о нём не легла: повтор не говорит, вернулся прежний или адаптер
            # выключен, — это говорит юнит части бота; не узнать — отметка стоит до следующего вопроса «кто ты»
            state = self._sense.enabled() if enabled is None else enabled
            if state is None:
                return
            off = not state
        with self._rec:
            self._raise()
            # прежний бот на месте: кто он — скажет его привет; отметка повтора снимается последней
            self._store.put(BOT, {"on": False} if off else {"on": True, "number": 0})
            # прежний бот вернулся: «не принял» — о положенном токене (`refused`), о связи скажет его ответ
            self._store.put(LINK, {"refused": True} if how == "restored" else {"refused": True, "heard": "refused"})
        self._laid_ui = None
        self._sense.done("settle")
        log.info("адаптер Telegram: Telegram не принял положенный токен — %s",
                 "адаптер выключен" if off else "прежний вернулся")

    def reconcile(self) -> None:
        """Шаг старта: записано «включён» (или «не принят» ждёт подтверждения), а юнит части бота выключен — агент
        остановлен между ответом службы хоста и записью итога. Не узнать — ничего не меняется."""
        wait, decided = self._link()
        if not (self._store.get(BOT).get("on") or (wait and decided)):
            return
        enabled = self._sense.enabled()
        if enabled is not False:
            return
        with self._put_lock:
            if wait and decided:
                self._refuse_laid(enabled)
                return
            self._put_off()
        log.info("адаптер Telegram: юнит части бота выключен — записано «выключен»")

    def ask(self) -> None:
        """Такт сервера: бот замечает смену связи с Telegram сам, агент узнаёт её только вопросом «кто ты»."""
        if self.adapter().on:
            self.adapter_up()

    # ── включить, сменить, выключить ─────────────────────────────────────────

    def adapter_lay(self, token: str) -> Adapter:
        """Положить токен без ожидания слова бота: ожидание пишется до службы хоста — бот на новом токене может
        поздороваться раньше, чем она ответит, и его привет тогда ждёт замка постановки, а не теряется."""
        token = token.strip()
        if TOKEN_FORM.fullmatch(token) is None:
            raise _token("shape")
        number = _bot_of(token)
        with self._put_lock:
            before, was, waited = self.adapter(), self._store.get(LINK), self._link()[0]
            laid_before = self._laid_ui
            self._laid_ui = self._ui.get()
            with self._rec:
                self._raise()
                self._store.put(LINK, {"wait": number, "refused": False})
            try:
                self._host.adapter_put(token)
            except Refused as e:
                # перезапуск не уложился в срок — итог всё равно скажет бот; поверх ждущей итога файл уже лёг и
                # служба хоста отложенное на место не вернула — итог за новым номером, отказ всё равно отказ
                if e.code != "timeout":
                    if bool(waited) and e.code == "failed" and e.why in ("enable", "restart"):
                        log.warning("адаптер Telegram: токен положен, юнит не перезапущен (%s) — итог скажет бот", e)
                        raise e.error from None
                    with self._rec:
                        self._raise()
                        self._store.put(LINK, was if was else {})
                    self._laid_ui = laid_before
                    if e.code == "invalid":
                        raise _token("shape") from None
                    raise e.error from None
            same = before.on and before.number == number
            with self._rec:
                self._raise()
                self._store.put(BOT, {"on": True, "number": number, "handle": before.handle if same else "",
                                      "name": before.name if same else ""})
            log.info("адаптер Telegram: токен положен — итог скажет бот")
            return self.adapter()

    def adapter_put(self, token: str) -> Adapter:
        token = token.strip()
        with self._put_lock:
            self._unlink()                             # смена с ожиданием снимает итог постановки без ожидания
            self._shown(token)
            start = self._asked()
            deadline = self._mono() + self._wait_s
            try:
                self._host.adapter_put(token)
            except Refused as e:
                if e.code == "invalid":
                    raise _token("shape") from None
                if e.code != "timeout":                # перезапуск не уложился в срок: итог всё равно скажет бот
                    raise e.error from None
            named = self._named_since(start, deadline, _bot_of(token))
            accepted = named is not None and named.ok and bool(named.bot_id)
            self._settle(accepted, "смена токена")
            if not accepted:
                raise _token("refused" if named is not None and named.why == "refused" else "unreachable")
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
                raise _token("refused" if named is not None and named.why == "refused" else "unreachable")
            return self.adapter()

    def _asked(self) -> int:
        """Номер последнего заданного вопроса «кто ты»: итог ожидания — ответ на вопрос после него."""
        with self._rec:
            return self._seq

    def _shown(self, token: str) -> None:
        """Токен не по форме — отказ; бот на связи и Telegram токен не принял — отказ до записи."""
        if TOKEN_FORM.fullmatch(token) is None:
            raise _token("shape")
        try:
            self._ui.get().getme(token)
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") == TOKEN:
                raise _token("shape" if e.data.get("check") == "shape" else "refused") from None
            # бота нет или Telegram не ответил — итог скажет бот на новом токене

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
            return was

    def _unlink(self) -> None:
        """Ожидание итога, отметка «не принят» и слово прежнего процесса бота о Telegram — прочь (порог поднят:
        ответ прежнего процесса, начатый раньше, их не вернёт); ключа не было — и не пишется."""
        self._laid_ui = None
        with self._rec:
            self._raise()
            if self._store.get(LINK):
                self._store.put(LINK, {})


def _heard_of(info: AdapterInfo) -> Heard:
    """Слово бота о Telegram по ответу «кто ты»: `ok` ложь без причины — Telegram не ответил (как в `AdapterInfo`)."""
    if info.ok:
        return "ok"
    return "refused" if info.why == "refused" else "unreachable"


def _bot_of(token: str) -> int:
    """Номер бота токена — его часть до двоеточия (форма уже проверена)."""
    return _int(token.partition(":")[0])


def _int(value: object) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return 0


__all__ = ["Adapters", "NAME_WAIT_S"]
