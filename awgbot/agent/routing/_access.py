"""_access.py — обвязка, доступ профилям и устройствам.

Российский IP для российских сервисов. Конфиги устройств не меняются:
режим — серверное состояние. Проекция состояния в инфраструктуру ровно
одна — членство адреса устройства в наборе, поэтому переключение стоит одну
запись и обратимо без последствий для выданных ссылок.

Администратор — тот, кого называет идентичность (`Identity.admin()`), а не
равенство номера аккаунта: разрешение у него по умолчанию.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterable, Optional

from awgbot.agent.kernel.events import To
from awgbot.agent.kernel.transit import Notification, ServiceError
from awgbot.agent.routing._ports import ProvisionFailed
from awgbot.agent.routing.live import log
from awgbot.proto import events as ev

if TYPE_CHECKING:
    from awgbot.agent.routing.ops import Routing

_RT_LINK_IF = "awglink"


def routing_provisioned(self: "Routing") -> bool:
    """Обвязка развёрнута? Признак — заданный интерфейс линка в конфиге."""
    return bool(self.p.settings.get("app.routing.gw_interface", self.p.conf().gw_interface))


def routing_provision(self: "Routing") -> str:
    """Развернуть обвязку условной маршрутизации на ВПС и поднять линк.

    Раньше это были три команды в SSH из README: поставить dnsmasq,
    прогнать routing-host-setup.sh, прогнать routing-link-setup.sh, потом
    руками вписать интерфейс в app.yaml. Каждая — с ключами, которые легко
    перепутать, и ни одна не проверяла, что предыдущая отработала.

    Шаги исполняет служба хоста одним заданием (юнит dnsmasq — пакет
    dnsmasq-base даёт только бинарь, а обвязке нужен юнит, — обвязка хоста,
    её закрепление от ребута, линк); здесь — ожидание итога и запись
    настроек после удачи.

    Возвращает хвост вывода для показа админу. Бросает ServiceError, если
    какой-то шаг не отработал: полуразвёрнутая обвязка хуже отсутствующей —
    она выглядит рабочей.
    """
    try:
        tail = self.p.host.provision()
    except ProvisionFailed as e:
        # иное исключение ушло бы мимо обработчика — экран «Разворачиваю…» остался бы без кнопок
        raise ServiceError(str(e))
    self.p.settings.set_value("app.routing.gw_interface", _RT_LINK_IF)
    # Включаем и саму функцию: разворачивать обвязку и оставить тумблер
    # выключенным значило бы спрятать «🛰 Назначить шлюз» — кнопку, на
    # которую отправляет итоговое сообщение. До назначения шлюза включённая
    # функция ничего не меняет: маркировать трафик некуда.
    self.p.settings.set_value("app.routing.enabled", True)
    self.p.routing.invalidate_self_check()
    log.info("условная маршрутизация: обвязка развёрнута, линк %s", _RT_LINK_IF)
    return tail


def routing_status(self: "Routing") -> tuple[bool, str]:
    """(работоспособна ли фича, причина) — для preflight и админ-UI."""
    return self.p.routing.self_check()


def routing_available(self: "Routing") -> bool:
    """Функция работоспособна И включена админом.

    Два слоя намеренно разные по природе: инфраструктурный (self_check —
    есть ли чем маршрутизировать) холодный, а выключатель в настройках
    горячий. Первый отвечает «можно ли», второй — «нужно ли»."""
    return bool(self.p.settings.get_bool("app.routing.enabled", False)
                and self.p.routing.available())


def routing_grantable_clients(self: "Routing") -> list[Any]:
    """Профили, которым можно выдать РФ-доступ, — для экрана настроек.

    Служебный профиль исключён (у него нет владельца), админский тоже:
    разрешение у него по умолчанию, и строка в списке предлагала бы выдать
    то, что и так есть."""
    admin = self.admin_profile()
    return [c for c in self.p.devices.clients() if admin is None or c.id != admin]


def routing_allowed_for(self: "Routing", client: Any) -> bool:
    """Разрешён ли пользователю РФ-доступ.

    Админу — всегда: разрешение выдаёт он сам, и заставлять его сначала
    отмечать галочку себе бессмысленно. Остальным — по флагу, который админ
    ставит в их профиле.
    """
    if client is None:
        return False
    admin = self.admin_profile()
    if admin is not None and client.id == admin:
        return True
    if client.routing_allowed:
        return True
    # держатель чужих устройств: разрешение — у их владельца
    for dev in self.p.devices.held(client.id):
        owner = self.p.devices.client(dev.client_id)
        if owner is not None and (owner.routing_allowed or (admin is not None and owner.id == admin)):
            return True
    return False


def routing_client_visible(self: "Routing", client: Any) -> bool:
    """Показывать ли фичу пользователю вообще. Пока админ не выдал разрешение,
    она невидима: иначе каждый первый пойдёт спрашивать, что это за пункт."""
    return bool(routing_allowed_for(self, client) and self.routing_available())


def routing_device_counts(self: "Routing", client_id: int) -> tuple[int, int]:
    """(включено, всего) — и заголовок кнопки, и состояние профиля разом.
    По устройствам СУБЪЕКТА с разрешённым РФ-доступом: свои непереданные и
    удерживаемые."""
    return self.p.devices.counts(client_id, self.admin_profile())


def routing_devices(self: "Routing", client_id: int) -> list[Any]:
    """Устройства субъекта для экрана переключателей: свои, затем
    удерживаемые чужие."""
    return self.p.devices.subject(client_id, self.admin_profile())


def routing_lent_out(self: "Routing", client_id: int) -> list[Any]:
    """Свои устройства, переданные другим: в разделе видны без
    переключателя — управляет держатель."""
    return self.p.devices.lent_out(client_id)


def routing_profile_on(self: "Routing", client_id: int) -> bool:
    """Режим у профиля включён ⇔ включён хоть на одном устройстве.

    ВЫВОДИМ, а не храним. Отдельная колонка на профиле существовала и была
    убрана: она обязана была совпадать с флагами устройств, а свестись
    обратно при расхождении ей было негде.
    """
    return self.p.devices.counts(client_id, self.admin_profile())[0] > 0


def routing_health_for_client(self: "Routing", client: Any) -> Optional[bool]:
    """Показывать ли пользователю статусную строку и что в ней.

    None — не показывать вовсе: админ функцию этому профилю не разрешил, и
    рассказывать про механизм тому, кому он недоступен, — шум.

    Разрешил — строка есть ВСЕГДА, в том числе когда сам режим у человека
    выключен. Она отвечает на вопрос «а работает ли оно вообще», который
    иначе задаётся заходом в раздел; знать это полезно как раз перед
    включением. Значение берём из кэша монитора, чтобы открытие меню не
    порождало сетевых вызовов.
    """
    if not routing_client_visible(self, client):
        return None
    return self.store.get_state(self._RT_LINK_KEY) != "0"


def set_routing_allowed_many(self: "Routing", client_ids: Iterable[int], allowed: bool) -> list[Notification]:
    """Разрешение админа — верхний слой флага; владельцам и держателям
    переданных устройств — событием (ответ — пустой перечень, прежняя форма).

    Выдача включает режим на ВСЕХ устройствах профиля сразу (и переданных
    тоже): человеку обещано «функция включена для всех твоих устройств», и
    включать их руками после выдачи приходилось админу. Отзыв флаги
    устройств НЕ трогает: он гасит эффект, а не разрушает настройку.
    Профиль, у которого флаг уже такой, не трогается вовсе — ни устройства,
    ни уведомления, ни реконсиляция.

    «Выбрать все»: флаг у всех, одна реконсиляция (и один перезапуск
    dnsmasq) вместо полной реконсиляции на каждый профиль — 15 профилей
    давали 15 рестартов и сброс DNS-кэша всем."""
    announce(self, allow_many(self, client_ids, allowed), allowed)
    return []


def announce(self: "Routing", changed: list[Any], allowed: bool) -> None:
    """Сказать о выдаче или отзыве профилям `changed` (строки до записи, флаг у них сменился):
    владельцу и держателям его переданных устройств — событием, всем — одной записью."""
    with self.store.tx():
        for client in changed:
            to = _audience(self, client)
            if not to:
                continue
            if allowed:
                self.events.emit(ev.evt_regionalRouting_access_granted, "", _fields(client), to=to)
            else:
                self.events.emit(ev.evt_regionalRouting_access_revoked, "", _fields(client), to=to)


def allow_many(self: "Routing", client_ids: Iterable[int], allowed: bool) -> list[Any]:
    """Тело выдачи без слов людям: флаг, устройства владельца (при выдаче), одна
    сверка на всех. Ответ — профили, у которых флаг сменился (строки до записи)."""
    changed_clients = []
    with self.store.tx():
        for cid in client_ids:
            client = self.p.devices.client(cid)
            if client is None or bool(client.routing_allowed) == bool(allowed):
                continue
            self.p.devices.allow(cid, allowed)
            if allowed:
                self.p.devices.owner_devices_on(cid)
            changed_clients.append(client)
    if changed_clients:
        self.reconcile_routing()
    return changed_clients


def _audience(self: "Routing", client: Any) -> list[To]:
    """Кому сказать о выдаче: владельцу и каждому держателю его переданных устройств —
    по разу. У кого нет привязанного аккаунта (или участника), тому и прежде не писали."""
    to: list[To] = []
    if client.tg_id:
        pid = self.p.devices.participant(client.id)
        if pid > 0:
            to.append(To("user", pid))
    seen: set[int] = set()
    for dev in self.p.devices.lent_out(client.id):
        if not dev.holder_tg_id or dev.holder_tg_id in seen:
            continue
        seen.add(dev.holder_tg_id)
        pid = self.p.devices.participant(int(dev.holder_client_id or 0))
        if pid > 0 and To("holder", pid) not in to:
            to.append(To("holder", pid))
    return to


def _fields(client: Any) -> dict[str, Any]:
    """Профиль владельца ссылкой и имя его привязанного аккаунта (пусто — у шаблона профильное):
    то, из чего прежний текст держателю собирал ссылку на человека."""
    out: dict[str, Any] = {"profile": {"id": int(client.id), "name": str(client.name or "")}}
    owner = str(getattr(client, "tg_name", "") or "")
    if owner:
        out["owner_name"] = owner
    return out


def set_routing_device(self: "Routing", device_id: int, on: bool) -> None:
    """Переключатель одного устройства. ПАРНЫЙ: в окне переезда человек
    видит и щёлкает двойника, а его реальный трафик до переимпорта идёт со
    СТАРОГО адреса. Тронь одну строку — и тумблер перестаёт делать что-либо:
    выключение не выключает, включение не включает, оба молча."""
    dev = self.p.devices.device(device_id)
    if dev is None:
        return
    if on and dev.is_gateway:
        return                                  # шлюзу РФ-доступ не нужен никогда (старая клавиатура)
    for peer in self.p.devices.pair(dev):
        self.p.devices.set_on(peer.id, on)
    self.reconcile_routing()


def set_routing_devices(self: "Routing", changes: dict[Any, Any]) -> int:
    """«✅ Применить» в РФ-доступе профиля: {device_id: включить} одной
    реконсиляцией на всех — тумблеры по одному давали бы её на каждое
    устройство. Парность с двойником — как у set_routing_device. Шлюзу
    РФ-доступ не включается. Возвращает число изменённых устройств."""
    n = 0
    with self.store.tx():
        for device_id, on in changes.items():
            dev = self.p.devices.device(int(device_id))
            if dev is None or (on and dev.is_gateway) or bool(dev.routing_on) == bool(on):
                continue
            for peer in self.p.devices.pair(dev):
                self.p.devices.set_on(peer.id, on)
            n += 1
    if n:
        self.reconcile_routing()
    return n
