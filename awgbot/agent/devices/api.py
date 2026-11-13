"""api.py — договор модуля devices: устройства, их пиры в ядре, передача.

Порядок с ядром. Добавление: запись в базе, затем пир; пир не встал — запись
убирается. Удаление: пир, затем запись; пир не снялся — запись остаётся, иначе
доступ работал бы без записи, по которой его найти. В окне переезда всё, что
меняет устройство, делается и с его двойником.

Передача. Владелец выпускает код передачи (код модуля идентичности);
предъявивший становится держателем — идентичность зовёт достройщика этого
модуля (`claimed`). Держатель у устройства один, и держать можно устройства
только одного владельца.

Предел трафика нового устройства задаёт модуль трафика — в той же пачке
действий клиента. Доступ через шлюзы и причины блокировки нового устройства
ставят их модули, которых этот модуль зовёт сам (порты сборки).
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.blocks.model import Reasons
from awgbot.agent.devices.model import Device, Devices, Moved, Name, Owners, Parties, Removed, Secret, Wires
from awgbot.agent.identity.model import Claimed, Issued
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4, IfName, Page, WgKey


class Api(Protocol):
    # ── чтение ───────────────────────────────────────────────────────────────
    @read
    def get(self, device: DeviceId) -> Device:
        """Устройство по номеру; нет — `failed{why: no_device}`."""

    @read
    def list(self, profile: ProfileId, after: int = 0, limit: int = 50) -> Page[Device]:
        """Устройства владельца по возрастанию номера, начиная за `after`; в
        окне переезда — по одной записи на устройство."""

    @read
    def held(self, holder: ProfileId) -> Devices:
        """Устройства, переданные профилю-держателю."""

    @read
    def count(self, profile: ProfileId) -> int:
        """Сколько мест профиля занято — как их видит человек и как их считает
        предел: пара переезда — одно место; устройство в слоте шлюза — тоже
        место (им бывает только устройство администратора, а он без предела)."""

    @read
    def owners(self, device: DeviceId) -> Owners:
        """Владелец и держатель устройства — для проверки прав; устройства
        нет — оба `None`."""

    @read
    def parties(self, device: DeviceId) -> Parties:
        """Владелец и держатель устройства — чтобы назвать их человеку: имя профиля и
        привязки участника. Устройства нет — `failed{why: no_device}`."""

    @read
    def wire(self) -> Wires:
        """Все устройства, какими их знает ядро, двойники тоже, — для сверки пиров."""

    @read
    def secret(self, device: DeviceId) -> Secret:
        """Ключи устройства — для сборки конфига; нет его — `failed{why: no_device}`."""

    # ── действия ─────────────────────────────────────────────────────────────
    @act
    def add(self, profile: ProfileId, name: Name) -> Device:
        """Завести устройство: ключи, свободный адрес, запись, пир.

        Нет профиля — `failed{why: no_profile}`; мест нет — `failed{why:
        no_seat}` (служебному профилю предела нет); переезд на новый интерфейс
        ждёт перезапуска — `failed{why: restart_pending}`; ядро не приняло пир —
        запись убрана, `failed{why: core}`. Новое устройство получает причины
        блокировки профиля и доступ через шлюзы, если он профилю разрешён. В
        окне переезда заводится парой; ответ — то, конфиг которого выдают."""

    @act
    def remove(self, device: DeviceId, notify: bool = False) -> Removed:
        """Снять устройство: пир (у пары — оба), блокировка в ядре, запись. Нет
        его — `failed{why: no_device}`; в слоте шлюза — `failed{why: gateway}`;
        пир не снялся — `failed{why: core}`, запись остаётся. `notify` — сказать
        держателю, что устройство удалено администратором."""

    @act
    def rename(self, device: DeviceId, name: Name) -> Device:
        """Переименовать (у пары — обе записи): имя живёт только в базе."""

    @act
    def rekey(self, device: DeviceId) -> Device:
        """Перевыпустить ключи: прежний конфиг перестаёт работать, имя и адрес
        те же. Закрытого ключа у сервера нет — `failed{why: no_key}`; в слоте
        шлюза — `failed{why: gateway}`; ядро не приняло новый пир — прежний
        возвращается, `failed{why: core}`."""

    @act
    def move(self, device: DeviceId, profile: ProfileId, add_slot: bool = False, notify: bool = False) -> Moved:
        """Перевести устройство другому владельцу. Мест у получателя нет —
        `failed{why: no_seat}`; с `add_slot` ему добавляется место (предел «без
        предела» не трогается). Держатель снимается всегда; было у держателя,
        и он не новый владелец — ключи перевыпускаются до перевода, перевод не
        удался — возвращаются прежние. В слоте шлюза — `failed{why: gateway}`.
        `notify` — сказать получателю, прежнему владельцу и прежнему держателю."""

    @act
    def handover(self, device: DeviceId) -> Issued:
        """Выпустить код передачи устройства; прежний, если был, гаснет.
        Устройство уже у держателя — `failed{why: held}`; закрытого ключа у
        сервера нет (держателю нечего выдать) — `failed{why: no_key}`; в слоте
        шлюза — `failed{why: gateway}`."""

    @act
    def handover_regenerate(self, device: DeviceId) -> Issued:
        """Выпустить код передачи заново (ссылка потерялась), пока прежний не предъявлен:
        прежний гаснет. Устройства нет — `failed{why: no_device}`; кода нет или устройство уже
        у держателя — `failed{why: no_handover}`. Условия выдачи (не шлюз, есть ключ)
        проверялись, когда код выпускали, и здесь не повторяются."""

    # ── для модулей агента ───────────────────────────────────────────────────
    @act
    def mask_put(self, device: DeviceId, add: Reasons, drop: Reasons) -> Reasons:
        """Изменить маску причин устройства одной записью — только модулю
        блокировок. Ответ — причины после записи; устройства нет — пусто."""

    @act
    def lost(self, device: DeviceId) -> Removed:
        """Пира в ядре больше нет — убрать запись, ядро не трогая (сверка пиров)."""

    @act
    def quarantine(self, public_key: WgKey, preshared_key: WgKey, address: Addr4, iface: IfName) -> DeviceId | None:
        """Пир, которого сервер не заводил, — на служебный профиль, без
        закрытого ключа (сверка пиров). `None` — адрес ещё занят записью,
        которая не убрана: пир попадёт сюда следующей сверкой."""

    @act
    def claimed(self, claimed: Claimed) -> None:
        """Достройщик кода `holder` — в транзакции `identity.claim`: устройство
        `claimed.target` (и его пара) получает держателем профиль участника;
        нет у участника ни своего профиля, ни профиля-держателя — заводится
        держатель. Устройства нет — `failed{why: target_gone}`; участник —
        администратор — `failed{why: admin}`; устройство его же профиля —
        `failed{why: own_device}`; он уже держит устройства другого владельца —
        `failed{why: other_donor, profile}` (чьи). Отказ оставляет код живым."""
