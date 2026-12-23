"""Общее раздела устройств администратора и ряды кнопок устройств: устройство по номеру двумя способами, таблица
«устройства нет», цель «⬅️ Назад» по владельцу, ряды из ответов агента.

Свойства: `device_of` — `None` только на «устройства нет», прочий отказ наружу; «⬅️ Назад» — служебный владелец (или
владельца нет) ведёт к устройствам без профиля прежде прочих, профиль администратора — к своим устройствам, иначе — к
карточке владельца; ряд — в порядке ответа, имя без имени — словами по умолчанию, значок — по причинам и связи,
держатель — подписью учётки Telegram, без неё — именем профиля; порядок показа — шлюзы вверху, затем порядком
заведения (время — с поясом), заведённые в одну секунду — по номеру.

Цена ошибки: пропавшее устройство роняет экран вместо всплывашки; «Назад» уводит в чужой раздел; одно и то же
устройство на двух экранах подписано по-разному; после перевода часов порядок устройств
расходится с прежней версией.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, get_args

import pytest

from awgbot.agent.blocks.model import ManualDevice
from awgbot.agent.devices.model import NO_DEVICE, Device
from awgbot.bot.devices import read
from awgbot.bot.handlers.admin.devices import common
from awgbot.bot.keyboards import device_row
from awgbot.proto.errors import RemoteError
from awgbot.render import device_label
from awgbot.render.textfmt.atoms import Toast

ADMIN, SERVICE, OWNER = 1, 2, 7
MADE = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize(("owner", "want"), [
    (SERVICE, ("unassigned", 0)), (None, ("unassigned", 0)), (ADMIN, ("devices", 0)), (OWNER, ("cl", OWNER))])
def test_back_leads_where_the_device_is_seen(owner, want):
    assert common.back_of(owner, ADMIN, SERVICE) == want


def test_the_service_owner_goes_before_the_administrator():
    assert common.back_of(ADMIN, ADMIN, ADMIN) == ("unassigned", 0)


def test_the_table_of_a_gone_device_and_the_manual_reasons_are_the_contract_s():
    assert read.GONE == {NO_DEVICE: Toast.no_device}
    assert common.MANUAL == get_args(ManualDevice)


class Link:
    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.asked: list[int] = []

    def of(self, api: type, name: str) -> "Link":
        assert name == "devices"
        return self

    async def get(self, n: int) -> Any:
        self.asked.append(n)
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


async def test_a_device_by_number_is_none_only_when_it_is_gone():
    assert await read.device_of(Link("dev"), 4) == "dev"                                   # type: ignore[arg-type]
    assert await read.device_of(Link(RemoteError("failed", {"why": NO_DEVICE})), 4) is None  # type: ignore[arg-type]
    other = RemoteError("timeout", {})
    with pytest.raises(RemoteError) as got:
        await read.device_of(Link(other), 4)                                              # type: ignore[arg-type]
    assert got.value is other
    with pytest.raises(RemoteError):
        await read.device(Link(RemoteError("failed", {"why": NO_DEVICE})), 4)              # type: ignore[arg-type]


def device(n: int, name: str = "", *, foreign: bool = False, gateway: bool = False, keyed: bool = True,
           created: str = MADE.isoformat()) -> Device:
    return Device(id=n, profile=OWNER, holder=None, name=name, address=f"192.0.2.{n}", iface="awg0",  # type: ignore[arg-type]
                  keyed=keyed, gateway=gateway, foreign=foreign, handover=False, pair=None, twin_of=None, visible=True,
                  created_at=created)


def party(name: str, label: str = "") -> Any:
    bindings = [SimpleNamespace(provider="telegram", label=label)] if label else []
    return SimpleNamespace(name=name, bindings=bindings)


def test_rows_follow_the_answer_and_take_names_icons_and_holders_from_one_place():
    devs = [device(5, "Ноутбук"), device(6, keyed=False), device(7, "Шлюз", gateway=True),
            device(8, "Планшет")]
    usage = [SimpleNamespace(device=5, online=True), SimpleNamespace(device=8, online=False)]
    closures = [SimpleNamespace(device=8, reasons=["admin_silent"])]
    lent = [SimpleNamespace(device=devs[0], holder=party("Аня", "@anya")),
            SimpleNamespace(device=devs[3], holder=party("Боря"))]
    got = device_row.rows(devs, usage, closures, lent)                                      # type: ignore[arg-type]
    icon = device_label.icon
    assert got == [
        device_row.Row(5, device_label.label("Ноутбук", icon(gateway=False, reasons=frozenset(), handover=False,
                                                              online=True), gateway=False, keyless=False,
                                             holder="@anya"), False, MADE),
        device_row.Row(6, device_label.label(device_label.title("", keyed=False, address="192.0.2.6"),
                                             icon(gateway=False, reasons=frozenset(), handover=False, online=False),
                                             gateway=False, keyless=True), False, MADE),
        device_row.Row(7, device_label.label("Шлюз", "", gateway=True, keyless=False), True, MADE),
        device_row.Row(8, device_label.label("Планшет", icon(gateway=False, reasons=frozenset({"admin_silent"}),
                                                              handover=False, online=False), gateway=False,
                                             keyless=False, holder="Боря"), False, MADE)]
    assert [r.device for r in device_row.ordered(got)] == [7, 5, 6, 8]


def test_a_keyless_nameless_peer_moved_to_a_user_profile_keeps_the_unknown_peer_name():
    """Пир из карантина, перенесённый в профиль пользователя: `foreign` снят, ключа нет — подпись та же, что в
    карантине, а не имя первого устройства администратора."""
    [row] = device_row.rows([device(6, keyed=False)], [], [], [])
    unknown = device_label.title("", keyed=False, address="192.0.2.6")
    assert unknown != device_label.title("", keyed=True, address="192.0.2.6")
    assert row.label == device_label.label(unknown, device_label.icon(gateway=False, reasons=frozenset(), handover=False,
                                                                      online=False), gateway=False, keyless=True)


def test_the_order_is_gateways_then_creation_then_number():
    """Номера — по возрастанию, как отдаёт договор; время заведения с номером не согласно (часы переводили назад),
    у двух — одна секунда, у одного — другой пояс."""
    def at(minutes: int, zone: int = 0) -> str:
        return (MADE + timedelta(minutes=minutes)).astimezone(timezone(timedelta(hours=zone))).isoformat()
    devs = [device(1, created=at(30)), device(2, created=at(10, zone=5)), device(3, gateway=True, created=at(50)),
            device(4, created=at(10)), device(5, gateway=True, created=at(40)), device(6, created=at(20, zone=-3))]
    got = device_row.ordered(device_row.rows(devs, [], [], []))
    assert [r.device for r in got] == [5, 3, 2, 4, 6, 1]
