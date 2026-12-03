"""api.py — договор модуля people: сценарии нескольких модулей области людей.

Что пишет только базу — одной транзакцией ядра: отказ любого шага возвращает всё, слова из
очереди событий уходят с откатом, ядро не тронуто (доступ адресов приводится после коммита).
Что заводит пир — не транзакцией: служба хоста ею не откатывается, поэтому порядок «сначала
устройство, потом остальное», а отказ остального убирает устройство компенсацией.

Нижнему модулю модуль отвечает исполнением его порта (`people/serves.py::Invites`):
`identity.Completes` назначения `profile` — достройка приглашения в транзакции `identity.claim`.
Участник держал чужие устройства (профиль-держатель) — он становится владельцем: каждое переданное
ему устройство — `devices.rehome(device, target)` (сколько бы мест ни было; причины по новому
владельцу — `Lifecycle`), затем `users.remove(держатель, why="upgraded", heir=target)` (личный
список адресов — наследнику; участник остаётся), затем `users.activate(target, participant)`. У
участника уже есть обычный профиль — `failed{has_access}`; профиль-цель не ждёт приглашения —
`failed{target_gone}`. События (в транзакции): администратору — `evt_profile_invite_activated`
(`plain`; `guest_upgraded` с прежним владельцем, переехавшими устройствами и числом мест), если
включено `notifications.client_events.activation`; прежнему владельцу переехавших устройств —
`evt_profile_guest_upgraded` (его места после: занято и предел). К хосту не ходит: наборы доступа
через шлюзы сведёт такт `routing`, будимый коммитом.
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, CHAT, ON_HOST, USERS, ProfileId, rule
from awgbot.agent.blocks.model import Blocked, ManualProfile, ManualProfiles
from awgbot.agent.devices.model import Device
from awgbot.agent.devices.model import Name as DeviceName
from awgbot.agent.people.model import Bootstrap, PauseDays, Recipient, Removed
from awgbot.agent.subscription.model import Kind
from awgbot.agent.users.model import DeviceLimit, Name, Profile, ProfileSet
from awgbot.proto.ops import act, read
from awgbot.proto.types import Bytes


class Api(Protocol):
    @act
    @rule(ADMINS, via=CHAT)
    def create(self, name: Name, device_limit: DeviceLimit, kind: Kind | None = None,
               traffic_limit: Bytes = Bytes(0)) -> Profile:
        """Завести профиль, ждущий приглашения, со сроком и пределом — одной транзакцией:
        `users.create` → `traffic.limit_profile_put` (если предел назван; без слов) →
        `subscription.start(profile, kind)` (`None` — без срока). Вида периода нет в настройках —
        `failed{kind}` с `KindData`, профиля нет. Кода приглашения не выпускает — это `users.invite`:
        повтор заведения тем же ключом отдаёт тот же профиль. Никому не говорится. Мгновенная."""

    @act
    @rule(ADMINS, arg="profile", via=CHAT, target="profile")
    def remove(self, profile: ProfileId) -> Removed:
        """Удалить профиль вместе с устройствами. Служебный и профиль администратора —
        `failed{service}`; нет профиля — `failed{no_profile}`.

        Не одна транзакция: устройства снимаются с хоста. Порядок: устройства профиля в порядке
        его списка (`devices.of_profile`) — `devices.remove_with_profile` по одному; отказ
        снятия — устройство в `kept` (номер и имя; `kept` — по возрастанию номера, не порядком
        снятия), остальные снимаются дальше; уже снятое — не помеха.
        Держателям снятых говорит `devices` (`evt_device_removed.profile_deleted`) — и при
        частичном отказе: снятое снято. Осталось хоть одно — профиль остаётся (`done=False`): пир
        без записи работал бы, а найти его было бы не по чему. Иначе `users.remove(profile)`: всё
        связанное с профилем уходит в его транзакции (`Dependents`) — устройства, которые он держал,
        возвращаются владельцам; срок, отсрочка, приостановка, квота, причины блокировки — в
        историю и прочь; разрешение и личный список доступа через шлюзы — прочь; участник без
        ролей убирается, приглашение гаснет. Отказа «у профиля остались данные» нет. Ходит к
        службе хоста."""

    @act
    @rule(ADMINS, arg="profile", via=CHAT, target="profile")
    def block(self, profile: ProfileId, reason: ManualProfile, pause: PauseDays | None = None) -> Blocked:
        """Закрыть профиль вручную, заодно приостановив подписку (`pause`: число дней, `0` — без
        срока, `None` — без приостановки). Одна транзакция: `blocks.profile_block(profile,
        reason)` → `subscription.pause_admin(profile, pause)` (причина `paused` — на профиль и
        устройства; у подписки без срока приостанавливать нечего — причина не ставится).
        Профиль администратора и служебный — `failed{admin_profile}`. Слова — `blocks`:
        `admin_notified` — владельцу и держателям, `admin_silent` — молча; о приостановке
        отдельно не говорится. Адреса в ядре закрываются после коммита."""

    @act
    @rule(ADMINS, arg="profile", via=CHAT, target="profile")
    def unblock(self, profile: ProfileId, reasons: ManualProfiles) -> Blocked:
        """Снять ручные причины с профиля; идущую приостановку администратора — закрыть.

        Снимаются только названные причины, которые на профиле стоят (`blocks.profile_reasons`); ни
        одной — ничего не делается, приостановка не трогается. Иначе одной транзакцией:
        `subscription.resume_admin(profile)` — один раз и до первой причины (держателям — слова
        подписки по её правилу; приостановку уже сняли — не помеха) → `blocks.profile_unblock(
        profile, reasons)` (скрытая причина первой; о видимой — владельцу и держателям, у кого
        причин не осталось). Отказ посередине возвращает и приостановку, и причины; ядро не
        тронуто. Адреса открываются после коммита."""

    @act
    @rule(USERS, owning="profile", arg="profile", via=CHAT, target="profile")
    def device_limited(self, profile: ProfileId, name: DeviceName, limit: Bytes = Bytes(0)) -> Device:
        """Устройство с пределом трафика — одной операцией; кода передачи не выпускает (это
        `devices.handover`: повтор заведения тем же ключом отдаёт то же устройство).

        Порядок (если предел назван): `traffic.limit_device_check(profile, limit)` — предел выше
        предела профиля отказывает `failed{over_profile}` до заведения → `devices.add(profile, name)`
        (его отказы и откаты — в нём: ничего не заведено) → `traffic.limit_device_put(device, limit)`.
        Без предела — только `devices.add`. Отказ последнего шага
        (`failed{over_profile}` — предел профиля понизили) убирает заведённое устройство
        компенсацией — `devices.discard`:
        пир, блокировка адреса, запись и двойник окна переезда, без архива и без слов. Отказ
        операции — отказ шага. Откат не снял пир — запись остаётся (иначе доступ работал бы без
        записи, по которой его найти), строка журнала; отказ операции — тот же отказ шага.
        Ходит к службе хоста."""

    @act
    @rule(ADMINS, via=ON_HOST, unclaimed=True)
    def admin_bootstrap(self) -> Bootstrap:
        """Первое устройство администратора — одно за жизнь установки.

        Кто зовёт. Терминал хоста (установщик: «Telegram сейчас недоступен», «бота не
        настраиваем», пропущенный ввод кода), пока администратор не назначен: до участника
        установки — правилом `unclaimed`, после — ролью `admin` привязки `cli:root`; к участнику
        с ролью уже привязан аккаунт чата — `failed{admin_exists}` (код `identity`): первое
        устройство дальше выдаёт бот. Чат — администратор (бот сразу после принятого кода
        «первый», `Claimed.change == "first"`), если первое устройство ещё не выдавалось.

        Порядок: одной транзакцией `identity.admin_ensure()` (участник установки: роль `admin`,
        привязка `cli:root`; есть участник с ролью — он) и `users.admin_ensure()` (профиль
        администратора) → `devices.admin_device(again=<вызов с терминала>)` (запись, затем пир).
        Пир не встал — отказ службы хоста: участник и профиль остаются, отметки нет — повтор
        заводит устройство заново.

        Второй раз первое устройство не выдаётся: из чата, если оно уже выдано (в терминале или
        до 5.0.0), — `failed{issued}`; из терминала повтор, пока администратор не назначен, —
        то же устройство (установщик выдаёт конфиг другим способом), устройства по отметке нет —
        `failed{issued}`. Код «первый», принятый позже, привязывает аккаунт к участнику
        установки: профиль и устройство становятся его (`identity.claim`).

        Событий нет: итог видит тот, кто действует; конфиг — `configs.of_device`. Ходит к службе
        хоста (через `devices`)."""

    @read
    @rule(ADMINS)
    def recipients(self, profiles: ProfileSet, owners_only: bool = False) -> list[Recipient]:
        """Кому слово по набору профилей (объявление администратора): участники-владельцы и,
        кроме `owners_only`, участники-держатели их устройств — каждый один раз, по возрастанию
        номера, с привязками. Служебный и профиль без участника пропускаются."""


_ALL: Final = frozenset({"create", "remove", "block", "unblock", "device_limited", "admin_bootstrap", "recipients"})
SERVED: Final = {"server": _ALL, "gateway": frozenset()}

__all__ = ["Api", "SERVED"]
