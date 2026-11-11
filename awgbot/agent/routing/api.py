"""api.py — договор модуля routing: доступ через шлюзы на сервере.

Три слоя: администратор включает доступ целиком и разрешает его профилям;
владелец или держатель включает его на устройствах; профиль ведёт свой список
адресов сверх общих списков. Трафик несёт один слот; автомат перекладывает его
на живой слот по замерам, человек — операцией `switch`.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.routing.model import Counts, DeviceSwitch, Domain, Domains, DomainsAdded, RoutingState, Tell
from awgbot.agent.slots.model import SlotId
from awgbot.proto.ops import act, read


class Api(Protocol):
    # ── состояние и переключение ──────────────────────────────────────────
    @read
    def state(self) -> RoutingState:
        """Включён ли доступ, работает ли, какой слот несёт трафик. Без
        обращений к хосту: живость слотов — из замеров такта."""

    @act(time="script")
    def provision(self) -> str:
        """Развернуть обвязку доступа через шлюзы на сервере и поднять линк.
        Ответ — последняя строка скрипта. Отказ — `failed{why: script}`."""

    @act(time="script")
    def switch(self, slot: SlotId) -> None:
        """Переложить трафик на слот рукой. Интервал автомата не трогается: он
        защищает от автомата, не от человека. Слот уже несёт трафик — ничего
        не меняется. Идёт автоматическое переключение — `failed{why: busy}`."""

    # ── разрешение и устройства ───────────────────────────────────────────
    @act
    def profiles_put(self, profiles: list[ProfileId], allowed: bool) -> list[Tell]:
        """Разрешение администратора профилям. Выдача включает доступ на всех
        устройствах профиля сразу, переданных тоже; отзыв гасит действие, не
        трогая переключателей устройств. Ответ — кому сказать."""

    @read
    def counts(self, profile: ProfileId) -> Counts:
        """Сколько устройств субъекта с включённым доступом и сколько всего."""

    @act
    def device_put(self, device: DeviceId, on: bool) -> None:
        """Переключатель одного устройства; в окне переезда — вместе с
        двойником. Владельцу не разрешено — `failed{why: not_allowed}`;
        устройство в слоте шлюза — `failed{why: gateway}`."""

    @act
    def devices_put(self, changes: list[DeviceSwitch]) -> int:
        """Несколько переключателей одной сверкой наборов. Ответ — сколько
        устройств изменилось. Каждое устройство проверяется, как в `device_put`."""

    @read
    def health(self, profile: ProfileId) -> bool | None:
        """Что показать владельцу профиля: `None` — ничего (доступ ему не
        разрешён); `True` — работает; `False` — сейчас не работает."""

    # ── личный список адресов ─────────────────────────────────────────────
    @read
    def domains(self, profile: ProfileId) -> Domains:
        """Личный список профиля, в порядке добавления."""

    @act
    def domains_add(self, profile: ProfileId, entries: list[str]) -> DomainsAdded:
        """Добавить адреса пачкой, по записи на адрес — как ввёл человек.
        Годные записываются, остальные возвращаются с причиной."""

    @act
    def domain_remove(self, profile: ProfileId, domain: Domain) -> bool:
        """`False` — такого адреса в списке не было."""

    @act
    def domains_clear(self, profile: ProfileId) -> int:
        """Очистить список. Ответ — сколько адресов убрано."""

    # ── такты агента ──────────────────────────────────────────────────────
    @act(time="script")
    def lists_refresh(self) -> None:
        """Обновить общие списки адресов из источников."""
