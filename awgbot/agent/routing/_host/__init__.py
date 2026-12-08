"""_host — сторона хоста модуля routing: таблица транзита и политика маршрутизации у службы хоста
(`route.*`), развёртывание обвязки заданием: запуск, ожидание итога, «идёт ли».

Служба хоста держит образ таблицы транзита и политики целиком и после каждой правки приводит к нему ядро
одной операцией; правка, не меняющая образ, хост не трогает. Что из образа политики не встало (линк слота
лежит), служба хоста доставляет своим тактом — ответ это называет (`PolicyResult.missed`). Отказ службы
хоста — `kernel.host.HostRefused` как есть. Исполнение — `core.Core` над клиентом службы хоста. Чтение таблицы учёта трафика через шлюзы
(`fw.acct_get`) — только диагностике тракта: таблицу ведёт `traffic`, здесь она не пишется.
"""
from __future__ import annotations

from typing import Protocol, Sequence

from awgbot.core.fw.model import AcctImage
from awgbot.core.route.model import (DomainList, Facts, HostParams, PolicyResult, PolicyState, Probe, ProbeTarget,
                                     Provisioned, Rule, State)


class Deploying(Protocol):
    """Развёртывание обвязки заданием: запуск, ожидание итога, «идёт ли»."""

    def provision_start(self, keepalive: str) -> str:
        """Запустить развёртывание обвязки заданием (`route.provision`); ответ — номер задания. `keepalive` — период
        поддержания связи линка."""
        ...

    def provision_wait(self, job: str) -> Provisioned:
        """Дождаться итога задания (до `route.model.PROVISION_S` с запасом) и прочитать его
        (`route.provision_result`). Номер службе хоста неизвестен — `invalid{why: unknown}` как есть."""
        ...

    def provisioning(self) -> bool:
        """Идёт ли задание развёртывания (`job.running` называет вид `routeprov`)."""
        ...


class Host(Deploying, Protocol):
    # ── таблица транзита ─────────────────────────────────────────────────────
    def dst_ensure(self, name: str) -> bool: ...

    def src_put(self, name: str, addrs: Sequence[str]) -> bool: ...

    def set_del(self, name: str) -> bool: ...

    def rules_put(self, rules: Sequence[Rule], mark: int) -> bool: ...

    def hooks_put(self, subnets: Sequence[str]) -> bool:
        """Рубильник маркировки: трафик этих подсетей заходит в правила; пусто — выключена."""
        ...

    def clamp_add(self, link: str) -> bool: ...

    def domains_put(self, lists: Sequence[DomainList]) -> bool: ...

    def state(self) -> State: ...

    def members(self, names: Sequence[str]) -> dict[str, frozenset[str]]:
        """Состав названных наборов в ядре; набора нет — его нет в ответе."""
        ...

    def sizes(self, names: Sequence[str]) -> dict[str, int]:
        """Сколько адресов в названных наборах (`route.sizes`); набора нет — его нет в ответе. Читает
        элементы наборов — только по случаю (диагностика), не тактом."""
        ...

    # ── политика ─────────────────────────────────────────────────────────────
    def rule_put(self, table: int, mark: int) -> PolicyResult: ...

    def active_put(self, table: int, link: str | None) -> PolicyResult:
        """Маршрут таблицы доступа — в `link`; None — маршрута нет (шлюзов не осталось)."""
        ...

    def slot_put(self, table: int, slot: int, link: str, via: str | None) -> PolicyResult: ...

    def slot_drop(self, table: int, slot: int) -> PolicyResult: ...

    def policy_state(self) -> PolicyState: ...

    # ── зонд и факты ─────────────────────────────────────────────────────────
    def probe(self, targets: Sequence[ProbeTarget], timeout: int, mark: int) -> Probe: ...

    def facts(self, link: str | None, subnets: Sequence[str]) -> Facts: ...

    def acct(self) -> AcctImage | None:
        """Таблица учёта трафика через шлюзы со слов ядра (`fw.acct_get`) — только диагностике: ведёт её `traffic`;
        таблицы нет — `None`."""
        ...

    # ── значения обвязки ─────────────────────────────────────────────────────
    def host_put(self, params: HostParams) -> bool:
        """Значения обвязки хоста целиком (`route.host_put`); `False` — те же."""
        ...


__all__ = ["Deploying", "Host"]
