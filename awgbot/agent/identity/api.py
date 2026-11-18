"""api.py — договор модуля identity: участники, привязки, роли, коды.

Кто действует, операция узнаёт из вызова (актор кадра): предъявить код «за другого» нельзя.
Код показывают один раз, в базе — хэш. Код с целью живёт до использования или перевыпуска, код
администратора «первый» — сутки (`ADMIN_FIRST_CODE_S`), «добавить» и «заменить» — десять минут
(`ADMIN_CODE_S`). Предъявляют коды только из Telegram.

Администратор бывает в трёх состояниях. (1) Роли `admin` нет ни у кого — терминалу хоста открыто то,
что помечено `unclaimed`. (2) Участник установки: роль `admin` и привязка терминала `cli:root`, привязки
чата нет (`Participant.chat is None`) — администратор есть, но не назначен: терминал проходит ролью
`admin` своей привязки, писать ему некуда (события ему ждут в очереди). Заводится первым из двух —
`admin_ensure` (первое устройство в терминале, `people.admin_bootstrap`) или `claim` кода «первый».
(3) Назначен — у участника с ролью есть привязка чата. Коды «первый» выпускаются и принимаются в (1) и
(2); принятый в (2) привязывает аккаунт к участнику установки — и к его профилю администратора.

Что открывает код, кроме привязки, решает владелец цели: достройщик (`Completes`) зовётся в
транзакции `claim` — его отказ отменяет и привязку, и нового участника, код остаётся живым.

Отказ записи решения, когда решения этой базы пишет второй сервер пары, — общий отказ ядра
(`kernel.errors.WriteHeld` → `failed{why: away, peer}`): модуль его не ловит и кодом не называет.
Роли без порта — исполнения «соседа нет» `identity/serves.py` (`NoCompletes` у шлюза: кодов с целью
там не выпускают; `NoProfiles` — профилей нет; `NoPeer` — пары нет, называть некого).
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import (ADAPTERS, ADMINS, CHAT as VIA_CHAT, EVERYONE, TERMINAL, ParticipantId,
                                       internal, rule)
from awgbot.agent.identity.model import (Adapter, AdminMode, BindingRef, Bindings, Claimed, Code, Handle, Issued, Label,
                                         Participant, Provider, StaleLimit, Subject, TargetId, TargetPurpose)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Moment


class Completes(Protocol):
    """Достройщик назначения кода — порт к владельцу цели; место порта — на каждое назначение
    (`Mapping[TargetPurpose, Bind[Completes]]` конструктора). Исполнение: `profile` —
    `people/serves.py::Invites`, `holder` — `devices/serves.py::Handovers`."""

    def __call__(self, claimed: Claimed) -> None:
        """Довести код до дела в транзакции `claim`. Нельзя — `ApiError` (`failed{has_access}`,
        `failed{target_gone}` и отказы владельца цели): `claim` откатывается целиком."""


class Profiled(Protocol):
    """Есть ли у участника профиль — порт к модулю профилей. Исполнение —
    `users/serves.py::Profiled` (над `users.of_participant`)."""

    def __call__(self, participant: ParticipantId) -> bool: ...


class PeerNamed(Protocol):
    """Какими привязками пара называет администратора второго сервера сейчас — порт к резерву.
    Исполнение — `reserve/serves.py` (последнее слово пары об администраторе; пары нет — пусто)."""

    def __call__(self) -> list[BindingRef]: ...


class Api(Protocol):
    # ── кто это ──────────────────────────────────────────────────────────────
    @read
    @internal
    def of_binding(self, provider: Provider, subject: Subject) -> Participant | None:
        """Участник по привязке; `None` — привязки нет. Мгновенная."""

    @read
    @rule(ADMINS | ADAPTERS)
    def get(self, participant: ParticipantId) -> Participant:
        """Участник по номеру с привязками (отметки «написал» — `seen_at`, `seen_by`); нет —
        `failed{no_participant}`. Адаптеру интерфейса — адреса адресата события; администратору (в
        том числе с терминала: терминалу открыты все чтения). Мгновенная."""

    @read
    @rule(ADMINS | ADAPTERS, unclaimed=True)
    def admin(self) -> Participant | None:
        """Участник с ролью `admin` (назначен ли — видно по `chat`); `None` — роли нет ни у кого.
        Терминалу хоста — и до назначения администратора («администратор уже задан?» установщика);
        адаптеру — адреса администратора. Мгновенная."""

    @read
    @rule(ADMINS | ADAPTERS)
    def peer_admin(self) -> Participant | None:
        """Участник с ролью `peer_admin`; `None` — пары нет или он не назван. Мгновенная."""

    @read
    @rule(ADMINS | ADAPTERS)
    def stale(self, provider: Provider, before: Moment, limit: StaleLimit = 100) -> list[BindingRef]:
        """Привязки поставщика, имя которых сверяли раньше `before` (или никогда), старые первыми —
        суточному такту имён аккаунтов у бота (он один говорит с Telegram). Момент сверки —
        `Binding.seen_at`: его ставят и `label_refresh`, и `seen` (сообщение несёт имя, как его
        называет поставщик сейчас), и принятый код с адаптером; никогда не сверенные (`seen_at`
        пуст) — первыми. Мгновенная."""

    @act
    @rule(ADAPTERS, via=VIA_CHAT)
    def label_refresh(self, provider: Provider, subject: Subject, label: Label, handle: Handle) -> bool:
        """Имя привязки, как его называет поставщик сейчас (суточный такт имён у бота), и отметка
        сверки — `seen_at` (общий момент с отметкой «написал»: привязка выпадает из `stale`);
        адаптера отметки «написал» (`seen_by`) не трогает. `False` — привязки нет. Мгновенная."""

    # ── коды ─────────────────────────────────────────────────────────────────
    @act
    @rule(anyone=True, via=VIA_CHAT)
    def claim(self, code: Code, label: Label = "", handle: Handle = "", adapter: Adapter | None = None) -> Claimed:
        """Предъявить код от имени актора вызова.

        Актор — не `telegram:<id>` — `denied{not_telegram}`. Кода нет — `failed{code_unknown}`;
        срок вышел — код убирается (это коммитится), `failed{code_expired}`. Прочие отказы
        (`target_gone`, `has_access` и отказы достройщика, `admin_exists`, `no_admin`,
        `bound_elsewhere`, `bindings_full`) откатывают предъявление целиком — код остаётся живым
        до своего срока, его можно предъявить снова.

        `adapter` — адаптер, которому человек прислал код (`telegram:<номер бота>`, как у `seen`):
        принятый код ставит предъявившей привязке отметку «написал этому адаптеру» в той же
        транзакции — человек только что написал боту, диалог открыт (новая привязка иначе ждала
        бы отметки до следующего сообщения). Не назван — отметки нет.

        Неверные коды администратора считаются на актора: каждый `failed` коду администратора —
        запись счёта своей транзакцией (отказ записи ядра `WriteHeld` — не `failed` кода и не
        считается); `ADMIN_MISS_MAX` за `ADMIN_MISS_WINDOW_S` — дальше `denied{too_many}` без
        сверки кода, и верному тоже; отказ за пределом записью не становится; принятый код счёт
        актора сбрасывает.

        `profile`, `holder`: участник актора берётся по привязке, нет её — заводится (`fresh`,
        подпись и короткое имя — `label`, `handle`); дальше достройщик (`Completes`) в той же
        транзакции; его отказ отменяет всё, код жив. Нет достройщика — `failed{target_gone}`.

        `admin` — по виду кода: «первый» при назначенном администраторе — `failed{admin_exists}`;
        иначе привязка актора достаётся участнику с ролью `admin` — участнику установки, если он
        есть (`fresh = False`: его профиль администратора и первое устройство, выданное в терминале,
        становятся профилем и устройством этого аккаунта); нет его — заводится так же, как
        `admin_ensure` (роль, привязка терминала `cli:root`, если она ничья), `fresh = True`;
        «добавить» — привязка актора добавляется администратору (предел — `failed{bindings_full}`
        с `Full`); «заменить» — то же, прочие его привязки Telegram снимаются (`dropped`).
        Аккаунт привязан к другому участнику — `failed{bound_elsewhere}` с `Bound`; исключение —
        участник, который здесь только администратор второго сервера (одна роль, профиля нет —
        `Profiled`): привязка и роль `peer_admin` переходят администратору. «Добавить» и «заменить»
        без назначенного — `failed{no_admin}`. После замены привязок слово пары об администраторе
        второго сервера (`PeerNamed`) применяется заново в той же транзакции.

        События (в транзакции): код «добавить» или «заменить», изменивший привязки, —
        `evt_service_admin_access_changed` вариантом `added | replaced`; адресат — администратор
        (участник), поле `account` — привязка предъявившего: по нему интерфейс не пишет ему
        самому (ему — ответ операции). Код «первый» (`change == "first"`) события не выпускает:
        других аккаунтов у администратора ещё нет. Снятым кодом «заменить» аккаунтам
        (`Claimed.dropped`) событие не адресовать — они уже ничьи; им пишет интерфейс по ответу.
        `change == "same"` — событий нет. Доступ изменился — `access.changed(actor)`.
        Класс времени: применение (достройщик `holder` не ходит к хосту — `devices/serves.py`)."""

    @act
    @internal
    def code_issue(self, purpose: TargetPurpose, target: TargetId) -> Issued:
        """Выпустить код цели; живой код той же цели гаснет. Зовёт владелец цели."""

    @act
    @internal
    def code_drop(self, purpose: TargetPurpose, target: TargetId) -> bool:
        """Погасить код цели; `False` — живого не было."""

    @act
    @internal
    def code_retarget(self, purpose: TargetPurpose, source: TargetId, target: TargetId) -> bool:
        """Живой код цели `source` теперь открывает `target` (двойник переезда): ссылка у
        человека прежняя; код у `target` гаснет. `False` — у `source` кода нет."""

    @read
    @internal
    def code_live(self, purpose: TargetPurpose, target: TargetId) -> bool:
        """Есть ли у цели живой код."""

    @act(secret=True)
    @rule(ADMINS, via=TERMINAL, unclaimed=True)
    def admin_code(self, mode: AdminMode) -> Issued:
        """Код администратора; прежний гаснет. «Первый» — на сутки (`ADMIN_FIRST_CODE_S`), при
        назначенном — `failed{admin_exists}`; «добавить», «заменить» — на десять минут
        (`ADMIN_CODE_S`), без назначенного — `failed{no_admin}`. Выпускает только терминал хоста:
        первый — установщик сразу, пока администратора нет (`unclaimed`) или он только участник
        установки (терминал проходит ролью); новый — `awg-bot admin code`. Администратором
        становится тот, кто предъявил код из Telegram (`claim`)."""

    # ── привязки и роли ──────────────────────────────────────────────────────
    @act
    @internal
    def admin_ensure(self) -> Participant:
        """Участник с ролью `admin` есть: есть — он, ничего не меняется; нет — заводится участник
        установки: роль `admin`, привязка терминала `cli:root` (если она ничья), привязок чата нет —
        администратор не назначен, пока код «первый» не привяжет к нему аккаунт (`claim`). Зовёт
        `people.admin_bootstrap` (первое устройство в терминале). Заведён — `access.changed()`."""

    @act
    @internal
    def admin_put(self, bindings: Bindings) -> Participant:
        """Назвать администратора без кода — момент доверия сопряжения шлюза: команду на шлюзе
        запустил root, код ввёл администратор сервера, привязки называет описатель сервера (зовут
        `gw.join`, `gw.cfg` в своём процессе). Участник с ролью `admin` заводится, если его нет, —
        так же, как `admin_ensure` (с привязкой терминала `cli:root`, если она ничья); названные
        привязки становятся его привязками, прочие его привязки Telegram снимаются; `cli:root`
        остаётся. Названная привязка у другого участника — `failed{why: bound_elsewhere,
        participant}`, привязок Telegram больше `TELEGRAM_MAX` — `failed{why: bindings_full}` с
        `Full`; в обоих случаях ничего не меняется. Событий нет; `access.changed()` — на каждый
        принятый вызов. С провода не открыта: на сервере администратора назначает только код
        (`admin_code` → `claim`)."""

    @act
    @internal
    def peer_admin_put(self, bindings: Bindings) -> Participant | None:
        """Кто администратор второго сервера пары — по слову пары; слово меняет только эту роль,
        не права участника здесь. Названная привязка уже есть у участника со своим профилем или с
        ролью `admin` (тот же человек бывает пользователем или администратором этого сервера) —
        роль `peer_admin` получает он, пока пара называет хоть одну его привязку; его привязок
        слово пары не дописывает и не снимает никогда, а прочие названные, которых здесь нет, не
        заводятся. Иначе роль у участника, который здесь только администратор второго сервера:
        его привязки Telegram — ровно названные (недостающие заводятся, не названные снимаются;
        никого нет — заводится участник с этими привязками). Названные привязки у разных
        участников — `failed{why: bound_elsewhere, participant}`, сверх предела привязок —
        `failed{why: bindings_full}`; в обоих случаях ничего не меняется. Называются только
        аккаунты Telegram: терминал — местный (`invalid`). У прежнего носителя роль
        снимается; участник без ролей и без профиля, оставшийся после этого, убирается. Пустой
        перечень — роли нет ни у кого (`None`). После замены привязок администратора этого
        сервера (код «заменить», `admin_put`) то, чем пара называет администратора второго
        сервера сейчас, применяется заново в той же транзакции. `access.changed()`."""

    @act
    @rule(EVERYONE | ADAPTERS, via=VIA_CHAT, fenced=True)
    def seen(self, provider: Provider, subject: Subject, label: Label, handle: Handle, adapter: Adapter) -> bool:
        """Аккаунт написал адаптеру `adapter` (или адаптер доставил ему сообщение): имя привязки —
        как его называет поставщик сейчас, момент и адаптер — отметкой привязки («диалог открыт»
        с этим адаптером). Человек отмечает только свою привязку: `provider:subject` — не актор
        вызова — `denied{owner}`; актор `adapter:<имя>` отмечает любую. `False` — привязки нет.
        Запись — только если что-то изменилось либо отметка старше `SEEN_REFRESH_S` (чтобы каждое
        сообщение не было записью). «Диалог открыт» читатель отметки (бот, резерв, шлюз) решает
        сравнением `Binding.seen_by` с нынешним адаптером канала
        (`channels.telegram.adapter().number`): смена бота отметок не стирает — прежние просто не
        о нём; пустой `seen_by` — «не писал ни одному адаптеру» (перенос 4.2.x ставит отметку бота привязкам,
        которые писали ему до обновления)."""

    @act
    @internal
    def participant_drop(self, participant: ParticipantId) -> bool:
        """Участник больше не нужен владельцу профиля (профиль удалён). С ролью он остаётся
        (`False`); без ролей — убирается вместе с привязками (`True`). Нет такого —
        `False`. `access.changed()`."""


_ALL: Final = frozenset({"of_binding", "get", "admin", "peer_admin", "stale", "label_refresh", "claim", "code_issue",
                         "code_drop", "code_retarget", "code_live", "admin_code", "admin_ensure", "admin_put",
                         "peer_admin_put", "seen", "participant_drop"})
SERVED: Final = {"server": _ALL, "gateway": _ALL, "guest": _ALL}

__all__ = ["Api", "Completes", "PeerNamed", "Profiled", "SERVED"]
