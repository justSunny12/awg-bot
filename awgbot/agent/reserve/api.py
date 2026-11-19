"""api.py — договор модуля reserve: пара серверов AWG.

Два сервера страхуют друг друга: сопряжение и ключи пары, сессия канала пары, журнал данных и право записи, пакет
переезда, переезд и возврат пользователей, приём пользователей второго сервера в гостевую зону, право отвечать в
Telegram при переезде, DNS-запись сервера, кворум стороны сервера, гостевой экземпляр и локальный канал к нему,
РФ-доступ через шлюзы второго сервера.

Чтения отдают факты ресурса и ничего не пишут. Действия раздела «🛟 Резерв» превращаются в события автоматов; отказ —
`failed{why: <код>, …}` с данными, без слов. Сервер и гостевой экземпляр — две сборки одного договора: операции вне
`SERVED[роль]` диспетчер гостевого экземпляра отклоняет до тела. Под ограждением (сервер лишён кворума) исполняются
ровно действия с `fenced=True` — путь, которым администратор выводит пару из аварии.

Соседям модуль отвечает не операциями, а исполнением их портов (`reserve/serves.py`): `kernel.wiring.Writes`,
`access.Fence`, `identity.PeerNamed`, `peers.Following`, `blocks.Following`, `traffic.Replica`, `routing.Spare`,
`firewall.Sections`, `slots.Sections`, `slots.Rider` (семейство `quorum`), `channels.telegram.Pair`, `updates.Hold`,
`updates.Restarts`, `backups.Hold`, `backups.Pair`, `migration.Hold`, `migration.Restarts`.

Классы времени: без пометки — мгновенная (база и память); `time="apply"` — коротко к службе хоста или в сеть;
`time="script"` — долгая (скрипт службы хоста, линк, провайдер DNS).
"""
from __future__ import annotations

from typing import Annotated, Final, Protocol

from awgbot.agent.access.model import ADMINS, CHAT, ON_HOST, STAFF, TERMINAL, internal, rule
from awgbot.agent.reserve.acts.model import (AcceptInfo, CodeEntered, CodeMailed, CodeShown, Delivery,
                                             DnsCheck, Invited, MachineRow, MoveRun, OpenStep, PairCode, PeerAddr,
                                             ReadyPut, Rearmed, Text, TraceRow)
from awgbot.agent.reserve.model import AfterVersion, AwayVerdict, Gate, PeerName, Version
from awgbot.agent.reserve.res.model import (Backing, Can, Code, Guest, Hosted, Invite, Journal, Move, Package, Pair,
                                            Provider, Quorum, Record, Rf, Setup, Summary)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Max, Min


class Api(Protocol):
    # ── пара и хост: модулям и терминалу ─────────────────────────────────────
    @read
    @rule(ADMINS)
    def away_guard(self) -> AwayVerdict:
        """Мешает ли пара действию над хостом: пользователи не на своём сервере (`why`), пара чего-то ждёт
        (`waiting`), идёт ход (`busy`). Тот же ответ, что порты `Hold` модулей (кнопка «⬆️ Обновить» — `updates.Hold`;
        коды `away`, `reserve_hosting`, `reserve_busy`, `reserve_waiting`); терминалу — сторож
        `awg-bot update`, `restore`, `rollback` внутри 5.x (агент не отвечает — `tools/rsvbusy` тем же разбором
        сохранённых строк). Мгновенная."""

    @read
    @rule(ADMINS)
    def after_version(self, version: Version, line: Version) -> AfterVersion | None:
        """Что перестанет работать в паре после перехода на выпуск `version` линии `line`; `None` — ничего, второй
        сервер ещё не назвал выпуск или пары нет. Боту — экран обновлений, терминалу — предупреждение `awg-bot
        update`/`rollback`. Мгновенная."""

    # ── вход в бот ───────────────────────────────────────────────────────────
    @read
    @rule(anyone=True, via=CHAT)
    def gate(self) -> Gate:
        """Как бот встречает человека: сервер без кворума, пульт у основы. Смена ответа — сигнал
        `sig_reserve_gate_changed`. Мгновенная."""

    @read
    @rule(ADMINS, via=CHAT)
    def summary(self) -> Summary:
        """Строка резерва главной администратора и гостевой экземпляр о себе. Мгновенная."""

    @read
    @rule(ADMINS, via=CHAT)
    def can(self) -> Can:
        """Что можно начать кнопкой сейчас (запреты кодами) и данные диалогов подтверждения. Мгновенная."""

    # ── ресурсы раздела «🛟 Резерв» ──────────────────────────────────────────
    @read
    @rule(ADMINS, via=CHAT)
    def setup(self) -> Setup:
        """Сервер без пары. Мгновенная."""

    @read
    @rule(ADMINS, via=CHAT)
    def pair(self) -> Pair | None:
        """Пара и связь; `None` — пары нет. Мгновенная."""

    @read
    @rule(ADMINS, via=CHAT)
    def move(self) -> Move | None:
        """Переезд, возврат, приём. Цель записи при переезде — по последнему резолву адреса второго сервера.
        Мгновенная."""

    @read
    @rule(ADMINS, via=CHAT)
    def journal(self) -> Journal | None:
        """Журнал данных и право записи; отставание следования — на лету по моменту последнего применённого события.
        Мгновенная."""

    @read
    @rule(ADMINS, via=CHAT)
    def quorum(self) -> Quorum | None:
        """Голосование: счёт «да» и «нет», возраст проб, слепота своего зонда — на лету из памяти машин и сохранённых
        полей. Мгновенная."""

    @read(time="apply")
    @rule(ADMINS, via=CHAT)
    def record(self) -> Record:
        """DNS-запись: свой адрес — резолвом системным резолвером (память процесса), адрес записи — по последней пробе
        авторитетного сервера; ничего не сохраняет. Без пары тоже отвечает. Резолв — таймаут 3 с."""

    @read
    @rule(ADMINS, via=CHAT)
    def guest(self) -> Guest | None:
        """Гостевой экземпляр на этом сервере глазами бота резерва; `None` — приёма нет. Мгновенная."""

    @read
    @rule(ADMINS, via=CHAT)
    def package(self) -> Package | None:
        """Данные для переезда и итог трафика через резерв. Мгновенная."""

    @read
    @rule(ADMINS, via=CHAT)
    def rf(self) -> Rf | None:
        """РФ-доступ через шлюзы второго сервера, в обе стороны. Мгновенная."""

    @read
    @rule(STAFF, via=CHAT)
    def code(self) -> Code:
        """Аварийный код и приём кода. Мгновенная."""

    @read
    @rule(ADMINS, via=CHAT)
    def invite(self) -> Invite | None:
        """Идущее приглашение или подключение; `None` — нет. Мгновенная."""

    @read
    @rule(STAFF, via=CHAT)
    def backing(self) -> Backing | None:
        """Как этот сервер страхует сервер второго администратора — без пользователей этого сервера. Мгновенная."""

    @read
    @rule(ADMINS, via=CHAT)
    def hosted(self) -> Hosted:
        """Гостевой экземпляр о себе; резерв ещё ничего не прислал — поля пусты. Мгновенная."""

    # ── тумблеры и рычаг ─────────────────────────────────────────────────────
    @act
    @rule(ADMINS, via=CHAT, fenced=True)
    def ready_put(self, on: bool) -> ReadyPut:
        """«Готов быть резервом»: запись настройки; включение ставит недостающие пакеты гостевой зоны заданием службы
        хоста; слово `st` второму серверу. Файл настроек не пишется — `failed{why: unwritable, detail}`. Срыв
        установки пакетов — событие `evt_reservePair_zone_tools_failed`."""

    @act
    @rule(ADMINS, via=CHAT, fenced=True)
    def rf_mine_put(self, on: bool, now: bool = False) -> None:
        """«Шлюзы для резерва»: запись; `now` — выключение при идущем эпизоде: пересчитать сразу — запасной слот,
        разделы файервола (`firewall.sync`), слово `st`."""

    @act
    @rule(ADMINS, via=CHAT, fenced=True)
    def return_put(self, immediate: bool) -> None:
        """Рычаг возврата пользователей с резерва: сразу или по кнопке."""

    # ── аварийный код ────────────────────────────────────────────────────────
    @act(secret=True)
    @rule(ADMINS, via=CHAT, fenced=True)
    def code_show(self) -> CodeShown:
        """Аварийный код для показа; момент показа пишет это же действие (сообщение с кодом живёт у бота 10 минут —
        отметка `secret:code`). Кода нет — `failed{why: no_code}`."""

    @act(secret=True)
    @rule(ADMINS, via=CHAT, fenced=True)
    def code_renew(self) -> CodeShown:
        """«🔄 Сменить код»: новое поколение ключа переезда и новый код; доли — шлюзам и второму серверу действиями.
        Пары нет — `failed{why: no_pair}`; идёт ход — `failed{why: busy, busy}`."""

    @act(secret=True)
    @rule(ADMINS, via=CHAT, fenced=True)
    def code_mail(self) -> CodeMailed:
        """Код письмом на подключённый ящик. Кода нет — `failed{why: no_code}`; письмо не ушло —
        `failed{why: mail, fault, detail}`."""

    @act(time="script")
    @rule(STAFF, via=ON_HOST, fenced=True)
    def code_enter(self, text: Text) -> CodeEntered:
        """Аварийный код из чата или терминала (`awg-bot reserve open`) — в процесс открытия (ключ собирает только он).
        Вправе: администратор этого сервера или администратор второго сервера в открытом окне кода; иначе `closed`
        (без подсказки). Не код по форме — `garbled`, попыткой не считается. Окно закрывается до запуска. Гостевой
        экземпляр пишет решения сразу (держатель эпохи основы + 1); момент запуска процесса открытия по
        коду — граница: решения основы позже него при восстановлении связи отбрасываются.
        События: `evt_reserveQuorum_code_wrong`, `evt_reserveQuorum_code_open_failed`, далее — события приёма."""

    # ── DNS-запись ───────────────────────────────────────────────────────────
    @act
    @rule(ADMINS, via=CHAT, fenced=True)
    def dns_provider_put(self, provider: Provider) -> None:
        """Провайдер DNS-записи; токен прежнего забывается. На шаге записи — `failed{why: busy, busy}`."""

    @act
    @rule(ADMINS, via=CHAT, fenced=True)
    def dns_token_put(self, token: Text) -> None:
        """Токен провайдера записи (DynDNS2 — строка с логином и паролем). Не по форме — `failed{why: token_form}`;
        на шаге записи — `failed{why: busy}`."""

    @act(time="script")
    @rule(ADMINS, via=CHAT, fenced=True)
    def dns_check(self) -> DnsCheck:
        """«🧪 Проверить»: запись у провайдера (токен и права) и у авторитетного сервера; исход сохраняется. На шаге
        записи — `failed{why: busy}`."""

    @act(time="script")
    @rule(ADMINS, via=CHAT, fenced=True)
    def record_back(self) -> None:
        """«↩️ Вернуть запись» (кнопка события об аномалии записи): запись — на свой адрес. Отказы `failed{why}`:
        `fenced`, `following`, `own_addr`, `proved` (адрес записи доказан для этого сервера второй стороной или
        шлюзами), `provider{fault, detail}`."""

    # ── сопряжение ───────────────────────────────────────────────────────────
    @act(time="script", secret=True)
    @rule(ADMINS, via=CHAT, fenced=True)
    def invite_issue(self) -> Invited:
        """«📤 Пригласить»: линк пары на ключах приглашения, запись, строка приглашения; прежнее приглашение
        снимается. Пара есть — `failed{why: paired}`; собственный адрес сервера не задан — `failed{why: no_host}`;
        готовность быть резервом не включена — `failed{why: not_ready}` (оба — как прежде, в этом порядке после
        проверки пары); Telegram на этом сервере не настроен (адаптера нет или у
        администратора нет привязки Telegram — резерву нужен бот на обоих серверах) — `failed{why: no_telegram}`;
        линк не встал — `failed{why: link, step, code}`."""

    @act
    @rule(ADMINS, via=CHAT, fenced=True)
    def pair_code(self, text: Text) -> PairCode:
        """Код сопряжения из чата пригласившего: сверка и шаг канала пары по итогу. События `evt_reservePair_paired`,
        `evt_reservePair_same_base`."""

    @act(time="script")
    @rule(ADMINS, via=CHAT, fenced=True)
    def invite_cancel(self, id: Annotated[str, Max(16)] = "") -> Invite:
        """«⬅️ Отменить»: приглашение — сопряжение закрыто, линк снят; подключение к чужому — линк прочь. `id` — номер
        под его сообщением: идёт другое — `failed{why: foreign}`; нет — `failed{why: gone}`."""

    @read
    @rule(ADMINS, via=CHAT)
    def accept_check(self, token: Text) -> AcceptInfo:
        """Строка приглашения разобрана и проверена (и Telegram этого сервера: `no_telegram`). Отказ —
        `failed{why: AcceptRefusal, …}`. Мгновенная."""

    @act(time="script")
    @rule(ADMINS, via=CHAT, fenced=True)
    def accept_go(self, token: Text, rf_via_mine: bool) -> Invite:
        """«🛟 Подключиться»: линк на ключах приглашения, запись принявшего. Отказы — как у `accept_check` и
        `failed{why: link, step, code}`."""

    @act(time="script")
    @rule(ADMINS, via=CHAT, fenced=True)
    def unpair(self) -> PeerName:
        """«🗑 Удалить резерв»: слово второму серверу, пара снимается у себя, канал и зона прочь; строки всех автоматов
        и состояние пары снимает их владелец в одной фиксации. Настройки DNS-записи (провайдер, токен — ключ
        `rsv_dns`) остаются. Отказ — `failed{why: UnpairRefusal}`. Событие — `evt_reservePair_unpaired`."""

    # ── ход: переезд, возврат, пульт, ожидание правок ────────────────────────
    @act
    @rule(ADMINS, via=CHAT, fenced=True)
    def move_start(self) -> MoveRun:
        """«🔀 Переезд на …». Отказ — `failed{why: MoveRefusal, …}`. Ход — событиями
        `evt_reserveSwitch_move_progress` (`live = move:<id>`), итог — `evt_reserveSwitch_moved` /
        `evt_reserveSwitch_move_failed`."""

    @act
    @rule(ADMINS, via=ON_HOST, fenced=True)
    def return_start(self) -> None:
        """«↩️ Вернуть пользователей» у основы. Отказ — `failed{why: ReturnRefusal}`. Ход и итог — событиями с ключом
        `live = move:<id>`."""

    @act
    @rule(ADMINS, via=ON_HOST, fenced=True)
    def force(self, seen: Delivery | None) -> None:
        """Рычаг «вернуть без второго сервера»; `seen` — что сервис доставки сообщений говорит о получателе (`None` —
        не ответил: не отказ; из терминала — агент спрашивает у исполнителя канала сам). Сессия пары, закрытая словом
        `need_release`, — второй сервер не на связи. Отказ —
        `failed{why: ForceRefusal, minutes?}`. События — `evt_reserveSwitch_forced_home`, `forced_without_merge`.
        Терминал — `awg-bot reserve home --force`."""

    @act
    @rule(ADMINS, via=CHAT, fenced=True)
    def evict(self) -> None:
        """«↩️ Вернуть всё на …» у резерва: попросить основу забрать своих пользователей и бота. Отказ —
        `failed{why: EvictRefusal}`."""

    @act
    @rule(ADMINS, via=CHAT, fenced=True)
    def pult_give(self) -> None:
        """«📤 Вернуть бота на …» у основы: бот — снова второму серверу. Отказ — `failed{why: PultRefusal}`."""

    @act
    @rule(ADMINS, via=CHAT, fenced=True)
    def c9_drop(self) -> bool:
        """«🗑 Не ждать»: снять ожидание правок бота на резерве; `False` — его уже нет. Отказ —
        `failed{why: DropRefusal}`. Событие `evt_reserveJournal_wait_dropped`."""

    @act(time="script")
    @rule(ADMINS, via=CHAT, fenced=True)
    def rearm(self) -> Rearmed:
        """«✍️ Вернуть запись гостю» (гость уступил эпоху основе, а она снова пропала): слово гостевому экземпляру и
        его ответ в одном вызове (до 10 с). Отказ — `failed{why: RearmRefusal}`."""

    # ── гостевой экземпляр ───────────────────────────────────────────────────
    @act
    @rule(ADMINS, via=CHAT, fenced=True)
    def guest_back(self) -> None:
        """Гостевой экземпляр — боту резерва: «верни пользователей на основу». Канала нет —
        `failed{why: no_link}`."""

    # ── процесс открытия ─────────────────────────────────────────────────────
    @act
    @internal
    def open_step(self, oid: Annotated[str, Max(16)], step: OpenStep) -> None:
        """Ход процесса открытия — событием автомату приёма (вместо файла хода в каталоге службы хоста). Зовёт только
        процесс открытия (класс клиента `open` слушателя агента, запись реестра `[op."reserve.open_step"]`); шаг
        чужого открытия — ничего; повтор безвреден. Агент не ответил — процесс повторяет до срока и идёт дальше:
        итог тогда — код завершения юнита (`zone.open_state`), «сменена ли запись» — пробой записи. Мгновенная."""

    # ── терминал ─────────────────────────────────────────────────────────────
    @read(time="apply")
    @rule(ADMINS, via=TERMINAL)
    def peer_addr(self) -> PeerAddr:
        """`awg-bot reserve peer-addr`: адрес второго сервера на линке пары — конфиг, ядро, рукопожатие."""

    @act(time="script")
    @rule(ADMINS, via=TERMINAL, fenced=True)
    def peer_addr_put(self, endpoint: Annotated[str, Max(64)]) -> PeerAddr:
        """`awg-bot reserve peer-addr <адрес[:порт]>`: записать адрес второго сервера руками (адреса обоих сменились
        разом). Не по форме — `invalid`; пары нет — `failed{why: no_pair}`. Событие
        `evt_reservePair_peer_address_changed`."""

    @act(time="script")
    @rule(ADMINS, via=TERMINAL, fenced=True)
    def zone_drop(self) -> None:
        """`awg-bot reserve teardown`: аварийно снять гостевую зону и хранилище гостя (пользователи второго сервера у
        меня обрываются); автомат приёма уходит в `idle` с событием администратору. Зоны нет — ничего."""

    @read
    @rule(ADMINS, via=TERMINAL)
    def machines(self) -> tuple[MachineRow, ...]:
        """`awg-bot reserve state`: автоматы одной таблицей. Мгновенная."""

    @read
    @rule(ADMINS, via=TERMINAL)
    def trace(self, last: Annotated[int, Min(1), Max(2000)] = 50) -> tuple[TraceRow, ...]:
        """`awg-bot reserve trace`: последние переходы. Мгновенная."""


_GUEST: Final = frozenset({"gate", "summary", "hosted", "guest_back"})
_ALL: Final = frozenset({
    "away_guard", "after_version", "gate", "summary", "can", "setup", "pair", "move", "journal", "quorum", "record",
    "guest", "package", "rf", "code", "invite", "backing", "hosted", "ready_put", "rf_mine_put", "return_put",
    "code_show", "code_renew", "code_mail", "code_enter", "dns_provider_put", "dns_token_put", "dns_check",
    "record_back", "invite_issue", "pair_code", "invite_cancel", "accept_check", "accept_go", "unpair", "move_start",
    "return_start", "force", "evict", "pult_give", "c9_drop", "rearm", "guest_back", "open_step",
    "peer_addr", "peer_addr_put", "zone_drop", "machines", "trace"})
SERVED: Final = {"server": _ALL - {"hosted", "guest_back"}, "gateway": frozenset(), "guest": _GUEST}

__all__ = ["Api", "SERVED"]
