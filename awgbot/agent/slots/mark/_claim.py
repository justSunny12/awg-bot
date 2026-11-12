"""_claim.py — пометка устройства шлюзом по claim канала и кандидаты в шлюзы."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from awgbot.agent.kernel.transit import ServiceError

if TYPE_CHECKING:
    from awgbot.agent.slots.mark.ops import Mark

NONCES_KEY = "gw_claim_nonces"


class SlotHeldByAnother(ServiceError):
    """Слот, чьим ключом линка подписан claim, назначен другому устройству, чем аплинк
    шлюза. Для канала это обычно сам слот после повторного подключения «новым
    устройством»: аплинк шлюза ещё на прежнем, отметка придёт, когда шлюз примет
    аплинк из документа. Текст — прежний отказ ручной пересылки."""

    def __init__(self, text: str, slot_id: int) -> None:
        super().__init__(text)
        self.slot_id = slot_id


def nonce_seen(m: Mark, nonce: str) -> bool:
    seen = (m.store.get(NONCES_KEY) or "").split()
    if nonce in seen:
        return True
    m.store.put(NONCES_KEY, " ".join((seen + [nonce])[-50:]))
    return False


def claim(m: Mark, token: str) -> dict[str, Any]:
    """Токен `claim`, присланный агентом по каналу. Подпись — ключом
    линка одного из слотов (перебираем все: по ключу и находится слот),
    устройство — по ключу аплинка. Возвращает {'status': 'marked'|'already',
    'device', 'gateway'}: конфигурацию слоту везёт документ по каналу.
    Слот занят другим устройством — ServiceError: менять машину — через
    карточку шлюза."""
    rows = m.p.rows
    slots = rows.gateways()
    data = None
    slot = None
    last_err: Exception | None = None
    for gw in slots or [None]:
        try:
            data = m.p.host.sign_verify(m.p.h.link_privkey(gw), token)
            slot = gw
            break
        except (ValueError, ServiceError) as e:
            last_err = e
    if data is None:
        raise ValueError(str(last_err) if last_err else "ключ линка не прочитан")
    if m.nonce_seen(data["nonce"]):
        raise ServiceError("это сообщение уже принимали — пусть шлюз выдаст новое")
    dev = rows.get_device_by_pubkey(data["pub"])
    if dev is None:
        raise ServiceError("устройства с таким ключом нет: аплинк шлюза должен быть "
                           "устройством администратора, выпущенным этим ботом")
    admin = m.p.nb.admin_client()
    if admin is None or dev.client_id != admin.id:
        raise ServiceError("шлюзом может быть только устройство профиля администратора")
    mine = rows.gateway_by_device(dev.id)
    if mine is not None:
        return {"status": "already", "device": dev, "gateway": mine}
    if slot is not None and slot.device_id != dev.id:
        raise SlotHeldByAnother(f"на этом линке уже назначен шлюз {m.p.h.gw_display(slot)}. "
                                "Заменить устройство можно в карточке шлюза: «✏️ Изменить» → «🔁 Заменить»",
                                int(slot.id))
    if slot is None:
        # слотов нет вовсе (линк поднят обвязкой, шлюз ещё не назначали):
        # заводим первый слот на этом устройстве, ключи линка уже общие
        n, iface, port, cidr = m.p.h.gateway_next_slot()
        slot = rows.gateway_add(dev.id, iface, port, cidr, slot_id=n)
    return {"status": "marked", "device": rows.get_device(dev.id), "gateway": slot}


def candidates(m: Mark) -> list[Any]:
    """Устройства админа, выпущенные ботом и не занятые слотами."""
    admin = m.p.nb.admin_client()
    if admin is None:
        return []
    return [d for d in m.p.rows.list_devices(admin.id) if d.private_key and not d.is_gateway]
