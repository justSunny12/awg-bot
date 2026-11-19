"""Отказ службы хоста на шаге: срыв кодом, дальше ничего не трогается; до смены записи — без `record_changed`
(агент снимает зону), после — с ним (агент держит зону и доделывает сам)."""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.agent.kernel.host.errors import HostRefusal, HostRefused
from awgbot.agent.reserve.take.proc.api import ProcRefused

from ._make import code_data, make


def _refused(op: str, code: str = "failed", why: str = "spawn") -> HostRefused:
    return HostRefused(HostRefusal(op=op, code=code, why=why, detail="DUMMY system detail"))  # type: ignore[arg-type]


def test_a_refused_store_mount_stops_before_the_clone_and_the_record(tmp_path: Path) -> None:
    """Цена ошибки: хранилище не смонтировано, а процесс поднимает клон и меняет запись — гость без базы, пользователи
    идут в пустую зону."""
    rig = make(tmp_path)
    rig.host.reset("store_mount").raises("store_mount", _refused("zone.store_mount", why="dir"))
    assert rig.run(code_data()) == 1
    fail = rig.fail()
    assert fail.fail == "store", f"хранилище не смонтировано: {fail!r}"
    assert fail.record_changed is False
    assert "take" not in rig.host_ops() and rig.dns.calls_of("put") == [], f"дальше тронуто: {rig.order()}"


@pytest.mark.parametrize("error", [_refused("zone.take", why="spawn"), ProcRefused("zone_up", "DUMMY script tail")],
                         ids=["host", "script"])
def test_a_refused_clone_is_zone_and_the_record_is_not_touched(tmp_path: Path, error: BaseException) -> None:
    """Цена ошибки: клон не поднялся, а запись сменена — пользователи идут туда, где их некому принять; без кода
    `zone` агент не говорит основе `down{zone}`, и та не знает, что приём сорвался."""
    rig = make(tmp_path)
    rig.host.reset("take").raises("take", error)
    assert rig.run(code_data()) == 1
    fail = rig.fail()
    assert fail.fail == "zone", f"клон не поднялся: {fail!r}"
    assert fail.record_changed is False, "запись не менялась, а сказано «сменена» — зона останется висеть"
    assert rig.dns.calls_of("put") == [], "запись тронута после отказа клона"
    assert all(c["name"] != "tg_take" for c in rig.host.calls_of("guest_put")), "отметка вебхука после отказа клона"


def test_a_refused_webhook_certificate_stops_before_the_clone(tmp_path: Path) -> None:
    """Цена ошибки: сертификата вебхука нет, а клон поднят и запись сменена — пользователи на резерве, бот основы
    молчит (гость не может поставить вебхук)."""
    rig = make(tmp_path)
    rig.host.reset("webhook_cert").raises("webhook_cert", _refused("zone.webhook_cert", why="write"))
    assert rig.run(code_data()) == 1
    fail = rig.fail()
    assert fail.fail == "zone", f"сертификат вебхука не сделан: {fail!r}"
    assert fail.record_changed is False
    assert "take" not in rig.host_ops() and rig.dns.calls_of("put") == [], f"дальше тронуто: {rig.order()}"


def test_a_failure_after_the_record_changed_says_so(tmp_path: Path) -> None:
    """Цена ошибки: отметка вебхука не легла уже после смены записи, а срыв не несёт `record_changed` — агент снимает
    зону, хотя пользователи уже идут на резерв: они теряют VPN."""
    rig = make(tmp_path)
    rig.host.reset("guest_put").raises("guest_put", _refused("zone.guest_put", why="write"))
    assert rig.run(code_data()) == 1
    fail = rig.fail()
    assert fail.record_changed is True, f"срыв после смены записи без record_changed: {fail!r}"
    assert "record_set" in rig.kinds()


def test_the_failure_detail_carries_no_secret(tmp_path: Path) -> None:
    """Цена ошибки: текст системы в шаге срыва несёт токен или ключ (провайдер вернул их в ответе) — секрет уходит в
    базу агента и в журнал."""
    from awgbot.agent.reserve.record.model import DnsApiError
    from ._make import DNS_TOKEN
    rig = make(tmp_path)
    rig.dns.reset("put").raises("put", DnsApiError("refused", f"bad token {DNS_TOKEN}"))
    assert rig.run(code_data()) == 1
    fail = rig.fail()
    assert DNS_TOKEN not in repr(fail), "токен провайдера попал в шаг срыва"
