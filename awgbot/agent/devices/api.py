"""api.py — договор модуля devices.

Порядок с хостом. Добавление: запись (одной транзакцией со строками соседей — `Lifecycle`), затем
пир (`Peering.put`); пир не встал — запись убирается без архива. Удаление: пир, затем запись; пир
не снялся — запись остаётся. В окне переезда всё, что меняет устройство, делается с обеими
записями пары. Замок записи с пиром (выдача адреса, счёт мест, перевод, перевыпуск ключей) — закрытый
замок модуля.

Передача. Владелец выпускает код передачи (код идентичности); предъявивший становится
держателем (достройщик кода `holder` в транзакции `identity.claim` — `devices/serves.py::Handovers`).
Держатель у устройства один, и держать можно устройства только одного владельца. Отказы
достройки: устройства нет — `failed{target_gone}`; предъявил администратор — `failed{admin}`;
устройство его же профиля — `failed{own_device}`; он уже держит устройства другого владельца —
`failed{other_donor}` с данными `Donor` (`profile` — тот владелец).

Модулю выше устройств, которому нужен итог записи сразу, модуль отвечает портами (`Peering`,
`Lifecycle`, `Relocation`, `Reserved`, `Blocking`); тому, чему итог не нужен сразу (наборы маршрутизации,
адреса администратора в фильтре входа, записи SMB, отметка копий), ничего не шлёт — такты верхних
будятся его коммитом (`Job.wake`). Нижним модулям модуль отвечает исполнением их портов
(`devices/serves.py`): `access.Owners` — `Owners`; `identity.Completes` назначения `holder` —
`Handovers`; `users.Dependents` — `profile_leaving`: устройства, которые уходящий профиль держал,
возвращаются владельцам (держатель снимается, как прежде `ON DELETE SET NULL`; эпизод передачи в
историю не пишется, код передачи у таких устройств не живёт; `access.changed()`), при `heir`
держать нечего — переданное уже переехало (`rehome`).
"""
from __future__ import annotations

import builtins  # в классе `Api` имя `list` занято операцией: встроенный тип — `builtins.list`
from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, CHAT, HANDS, USERS, DeviceId, ProfileId, internal, rule
from awgbot.agent.devices.model import (Addresses, Device, Held, Lent, Moved, Name, Named, Owners,
                                        PageLimit, Parties, Removed, Seat, Secret, Target, Wire)
from awgbot.agent.identity.model import Issued
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4, IfName, Page, WgKey, WgPriv


class Api(Protocol):
    # ── чтение ───────────────────────────────────────────────────────────────
    @read
    @rule(HANDS, owning="device", arg="device")
    def get(self, device: DeviceId) -> Device:
        """Устройство; нет — `failed{no_device}`. Мгновенная."""

    @read
    @rule(USERS, owning="profile", arg="profile")
    def list(self, profile: ProfileId, after: int = 0, limit: PageLimit = 50) -> Page[Device]:
        """Устройства владельца по возрастанию номера; пара переезда — одной записью (видимой)."""

    @read
    @internal
    def of_profile(self, profile: ProfileId) -> builtins.list[Device]:
        """Все устройства владельца в порядке его списка — в слотах шлюзов первыми, дальше по
        времени заведения; пара — одной записью. Модулям агента: обход причин, сроков, снятия."""

    @read
    @rule(ADMINS)
    def all(self) -> builtins.list[Device]:
        """Все записи, обе записи каждой пары (`pair`, `visible`) — наборам адресов и сверкам, а
        администратору — имена устройств к перечням других модулей («📶 Онлайн») одной пачкой."""

    @read
    @rule(HANDS, owning="self", arg="holder")
    def held(self, holder: ProfileId) -> builtins.list[Held]:
        """Устройства, переданные профилю, с их владельцами (имя владельца — `Held.owner`)."""

    @read
    @rule(USERS, owning="profile", arg="profile")
    def lent(self, profile: ProfileId) -> builtins.list[Lent]:
        """Устройства профиля, переданные держателям, с держателями."""

    @read
    @rule(USERS, owning="profile", arg="profile")
    def seats(self, profile: ProfileId) -> Seat:
        """Места профиля: занято, предел, можно ли добавить. Служебному — предела нет."""

    @read
    @rule(ADMINS)
    def unassigned(self) -> builtins.list[Device]:
        """Устройства служебного профиля («без профиля»)."""

    @read
    @rule(ADMINS)
    def unassigned_count(self) -> int:
        """Сколько устройств у служебного профиля (без профиля)."""

    @read
    @internal
    def owners(self, device: DeviceId) -> Owners:
        """Владелец и держатель — модулям агента; устройства нет — оба `None`."""

    @read
    @rule(HANDS, owning="device", arg="device")
    def parties(self, device: DeviceId) -> Parties:
        """Владелец и держатель — чтобы назвать их человеку; нет устройства — `failed{no_device}`."""

    @read
    @rule(ADMINS)
    def move_targets(self, device: DeviceId) -> builtins.list[Target]:
        """Куда устройство можно перевести: профили-владельцы, кроме нынешнего, в порядке списка
        администратора. Профилей-держателей и служебного в перечне нет."""

    @read
    @internal
    def wire(self) -> builtins.list[Wire]:
        """Все записи с открытыми ключами, двойники тоже."""

    @read
    @internal
    def pair(self, device: DeviceId) -> builtins.list[Device]:
        """Запись и её пара переезда — [сама, вторая]; вне окна — одна; нет её — пусто."""

    @read(secret=True)
    @internal
    def secret(self, device: DeviceId) -> Secret:
        """Ключи — сборке конфига; нет устройства — `failed{no_device}`. На провод не идёт."""

    @read
    @internal
    def by_pubkey(self, public_key: WgKey) -> Device | None:
        """Запись по открытому ключу пира; `None` — такой нет."""

    @read
    @internal
    def admin_addresses(self) -> builtins.list[Addr4]:
        """Адреса устройств профиля администратора, не переданных держателю (обе записи пары), —
        фильтру входа и слотам."""

    @read
    @internal
    def names(self, addresses: Addresses) -> builtins.list[Named]:
        """Имена устройств по адресам; записи нет — последнее имя из истории (`archived`)."""

    # ── действия ─────────────────────────────────────────────────────────────
    @act
    @rule(USERS, owning="profile", arg="profile", via=CHAT, target="profile")
    def add(self, profile: ProfileId, name: Name, add_slot: bool = False) -> Device:
        """Завести устройство: свободный адрес, ключи, запись, пир.

        Нет профиля — `failed{no_profile}`; профиль-держатель — `failed{holder}`; переезд ждёт
        перезапуска — `busy{restart}` (пройдёт само; отметку сверяет и транзакция записи на основном — повышение,
        вставшее после первой проверки, записи без двойника на уходящем интерфейсе не оставит); мест нет —
        `failed{no_seat}` (предел читается и места
        считаются под замком модуля); адресов нет — `failed{pool_full}`; адрес или ключ уже у другой записи
        (отказ уникальности под замком выдачи) — `failed{address_busy}`. Запись и
        `Lifecycle.device_born` — одна транзакция под замком выдачи адреса; затем пир; не встал —
        запись и строки соседей убираются второй транзакцией, отказ службы хоста — как есть. В
        окне переезда — парой (`Relocation.twin`); ответ — запись, чей конфиг выдают; двойник не
        родился — строка журнала, его доберёт переезд.

        `add_slot` — место вместе с устройством: только администратору (иначе `denied{role}`) и
        только когда мест нет. Порядок: устройство (запись, пир) → место (`users.limit_raise`:
        предел — занятое вместе с новым, считается после записи устройства — два добавления
        разом не запишут один предел на двоих) → слово о месте → слово об устройстве. Одной
        транзакцией это не сделать: пир транзакцией не откатывается, а слово о месте не должно
        уйти раньше, чем пир встал. Место не записалось — устройство убирается (`discard`), отказ
        — отказ шага; откат не снял пир — запись остаётся, строка журнала, отказ тот же.

        События: завёл администратор не себе — владельцу `evt_device_added.by_admin` (места после
        добавления); место добавлено — перед ним владельцу число мест (`users.limit_raise`).
        Ходит к службе хоста (через `Peering`)."""

    @act
    @rule(HANDS, owning="device", arg="device", via=CHAT, target="device")
    def remove(self, device: DeviceId) -> Removed:
        """Снять устройство: пиры пары, затем одной транзакцией — `Lifecycle.device_leaving` по
        каждой записи пары, код передачи, архив (снимок и эпизод передачи), записи. Какой бы
        записью пары ни вызвали — снимается устройство целиком: что убрать у соседей (блокировку
        адреса в том числе), решается по каждой записи, а не по той, что названа; двойник уходит
        первым половиной пары, первая запись — после разрыва пары, одна (история — одной строкой на
        устройство). Нет его —
        `failed{no_device}`; в слоте — `failed{gateway}`; пир не снялся — отказ службы хоста,
        запись остаётся.

        События: снял держатель — владельцу `evt_device_removed.by_holder` (его места после
        снятия); снял владелец — держателю `by_owner`; снял администратор (и вызов без актора) —
        держателю `by_admin`. Своё устройство администратор снимает как администратор.
        `access.changed()` — если был держатель."""

    @act
    @internal
    def remove_with_profile(self, device: DeviceId) -> Removed | None:
        """То же в сценарии удаления профиля: держателю — `evt_device_removed.profile_deleted`.
        Устройства уже нет — `None` (удалению профиля не помеха)."""

    @act
    @internal
    def discard(self, device: DeviceId) -> bool:
        """Убрать только что заведённое устройство — откат составного действия (`add` с местом,
        `people.device_limited`): тем же путём, что снятие (пиры пары, строки соседей, записи), но
        без архива и без слов — устройства не было. Пир не снялся — запись остаётся, строка
        журнала, `False`: вызывающий выходит со своим отказом шага, а не с отказом отката."""

    @act
    @internal
    def forget(self, device: DeviceId) -> Removed | None:
        """Снять одну запись `device` без пира, без архива и без слов — слияние восстанавливаемой копии: в
        ядре пира нет, пиры даст конфиг результата. Вторая запись пары остаётся, её ссылка двойника
        обнуляется. Строки соседей — `Lifecycle.device_leaving(…, archive=False)` этой записи, коды
        передачи на неё гаснут. Строку слота над записью снимать до вызова: иначе модуль слотов сочтёт
        уход записи снятием слота. Записи нет — `None`."""

    @act
    @rule(USERS, owning="owned", arg="device", via=CHAT, target="device")
    def rename(self, device: DeviceId, name: Name) -> Device:
        """Переименовать (у пары — обе записи)."""

    @act
    @rule(ADMINS, arg="device", via=CHAT, target="device")
    def rekey(self, device: DeviceId) -> Device:
        """Перевыпустить ключи (у каждой записи пары — свои): `failed{no_key}`, `failed{gateway}`;
        хост не принял новый пир — прежний возвращается, отказ службы хоста. Запись на прежнем основном (после
        переезда, до его гашения) — `failed{no_iface}`, ничего не меняется: новый пир на нём не рождается, а
        прежний с него не снимается — устройство работает на нём до гашения и уходит вместе с ним. Под замком
        модуля."""

    @act
    @rule(ADMINS, arg="device", via=CHAT, target="device")
    def move(self, device: DeviceId, profile: ProfileId, add_slot: bool = False) -> Moved:
        """Перевести другому владельцу — целиком под замком модуля. Цель — профиль-держатель —
        `failed{holder}`; в слоте — `failed{gateway}`; цель — нынешний владелец (и когда устройство у
        держателя) — `failed{own_device}`; мест нет — `failed{no_seat}` (с `add_slot` — место
        добавляется). Держатель снимается; живой код передачи гаснет всегда — его выдал прежний
        владелец; было у держателя и он не новый владелец — ключи перевыпускаются до перевода (нет
        закрытого ключа — `failed{no_key}`), перевод не удался — возвращаются прежние. Запись пары на прежнем
        основном (после переезда, до снятия его строки) — `failed{no_iface}`, ничего не меняется (как у
        `rekey`): запись погаснет вместе с интерфейсом, и отдавать её человеку нельзя; сверяется в транзакции
        перевода. Перевод, место и
        `Lifecycle.device_moved(…, "moved")` — одна транзакция; в ней строка сверяется с прочитанной:
        уже у цели — `failed{own_device}`, сменились владелец, держатель или признак шлюза (код
        предъявлен, держатель стал владельцем) — `stale`, ничего не тронуто.

        События: получателю `evt_device_reassigned.to | to_with_slot`, прежнему владельцу `from`,
        прежнему держателю `holder`; получателю-администратору и прежнему владельцу-администратору
        — событием роли `admin`. `access.changed()`."""

    @act
    @rule(USERS, owning="owned", arg="device", via=CHAT, target="device")
    def handover(self, device: DeviceId) -> Issued:
        """Код передачи; прежний гаснет. `failed{held}`, `failed{no_key}`, `failed{gateway}`; закрыто администратором —
        `failed{blocked}`, тихо от владельца — `failed{withheld}`; устройство перевели после
        проверки права (владелец уже другой) — `stale`."""

    @act
    @rule(USERS, owning="owned", arg="device", via=CHAT, target="device")
    def handover_regenerate(self, device: DeviceId) -> Issued:
        """Код передачи заново, пока прежний жив и устройство у владельца; иначе `failed{no_handover}`. Закрыто
        администратором — как у `handover`."""

    # ── для модулей агента ───────────────────────────────────────────────────
    @act
    @internal
    def rehome(self, device: DeviceId, profile: ProfileId) -> None:
        """Устройство и его пара — владельцу `profile`, без держателя (держатель стал
        владельцем; зовёт `people/serves.py::Invites`). Мест не считает: «3 из 2» честно.
        `Lifecycle.device_moved(…, "rehomed")`."""

    @act
    @internal
    def quarantine(self, public_key: WgKey, preshared_key: WgPriv, address: Addr4, iface: IfName) -> DeviceId | None:
        """Пир, которого сервер не заводил (его находит сверка пиров и тем же шагом кладёт в
        модель интерфейса), — запись на служебном профиле («Устройства без пользователя»), без
        закрытого ключа, с пустым именем (`foreign`); `Lifecycle.device_born`. Дальше это обычная
        запись: администратор переводит её в профиль (`move`; ключей у сервера нет — конфиг не
        выдаётся, `keyed = False`) или снимает (`remove` — пир уходит из конфига и ядра). `None` —
        адрес занят записью устройства (решает сверка пиров)."""

    @act
    @internal
    def gateway_put(self, device: DeviceId, on: bool) -> None:
        """Устройство встало в слот шлюза или вышло из него (зовёт модуль слотов в транзакции
        строки слота): признак — и на второй записи пары. Нет устройства — `failed{no_device}`."""

    @act
    @internal
    def admin_device(self, again: bool) -> Device:
        """Первое устройство администратора — одно за жизнь установки (зовёт `people.admin_bootstrap`).
        Отметки `admin_bootstrap_device` нет и у профиля администратора устройств нет — заводится, как
        `add` (запись и `Lifecycle.device_born` одной транзакцией под замком выдачи адреса, затем пир),
        без счёта мест, с пустым именем (слово подставляет показ); отметка — номер устройства, в той же
        транзакции записи; пир не встал — запись и отметка убираются второй транзакцией, отказ службы
        хоста как есть. Отметки нет, а устройства у профиля уже есть, — отметка `0` («выдано, номер не
        известен»), `failed{issued}`. Отметка есть: `again` и запись по отметке есть — она (повтор
        выдачи в терминале); иначе — `failed{issued}`. Профиля администратора нет — `failed{no_profile}`.
        Адрес или ключ уже у другой записи — `failed{address_busy}` (как у `add`). Переезд ждёт
        перезапуска (отметка сверяется в транзакции записи; и когда повышение встало между чтением
        основного и записью) — `busy{restart}`, записи и отметки нет.
        Событий нет: итог видит тот, кто действует."""

    # ── пара переезда: модулю переезда ───────────────────────────────────────
    @act
    @internal
    def twin_add(self, device: DeviceId, iface: IfName) -> DeviceId:
        """Вторая запись и пир устройства на интерфейсе `iface` (он есть среди `Peering.lanes`) с
        адресом из его подсети: свои ключи, те же владелец, держатель, имя, признак слота;
        `Lifecycle.device_born`; живой код передачи остаётся за исходной (переносит
        `identity.code_retarget` модуль переезда). Двойник есть — он. Интерфейса уже нет (окно
        сняли, пока читалась его подсеть) — `failed{why: no_iface, iface}`. Адрес или ключ уже у другой
        записи — `failed{address_busy}` (как у `add`). Пир не встал — запись убирается, отказ службы хоста."""

    @act
    @internal
    def twin_drop(self, device: DeviceId) -> bool:
        """Отмена: запись-двойник и её пир — прочь, исходная остаётся; живой код передачи двойника
        (выдан в окне) переходит к исходной записи. `False` — двойника нет."""

    @act
    @internal
    def twin_keep(self, device: DeviceId) -> bool:
        """Финал: исходная запись и её пир — прочь, двойник становится единственной записью
        (перестаёт быть двойником; интерфейс записи остаётся названным — до повышения окна в основные
        пустое имя указало бы на прежний основной; пустым его делает `iface_promoted`). Живой код передачи остаётся за двойником: выданный в
        окне, а нет его — перешедший с исходной записи. `False` — двойника нет."""


    @act
    @internal
    def iface_promoted(self, old: IfName, new: IfName) -> int:
        """Интерфейс `new` стал основным вместо `old`: записи с пустым именем интерфейса получают `old`, затем
        записи с именем `new` — пустое (пустое имя у записи — всегда основной; явное носит только запись не
        на основном). Зовёт только `peers.iface_promote` в своей транзакции — одним коммитом со сменой ролей.
        Не идемпотентна. Ответ — сколько записей правлено."""


_ALL: Final = frozenset({"get", "list", "of_profile", "all", "held", "lent", "seats", "unassigned", "unassigned_count",
                         "owners", "parties", "move_targets", "wire", "pair", "secret", "by_pubkey", "admin_addresses",
                         "names", "add", "remove", "remove_with_profile", "discard", "forget", "rename", "rekey", "move",
                         "handover", "handover_regenerate", "rehome", "quarantine", "gateway_put",
                         "admin_device", "twin_add", "twin_drop", "twin_keep", "iface_promoted"})
SERVED: Final = {"server": _ALL, "gateway": frozenset()}

__all__ = ["Api", "SERVED"]
