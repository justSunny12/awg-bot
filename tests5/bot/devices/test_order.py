"""Порядок устройств на трёх экранах администратора — карточка профиля, «📱 Устройства: N» профиля и «📱 Мои
устройства» — на стенде над собранной ролью сервера: устройство, заведённое после перевода часов хоста назад, получает
номер больше прежних, а время заведения — раньше всех; на каждом из трёх экранов оно выше прежних, как в прежней
версии (шлюзы вверху — `test_common`, `test_lists`).

Цена ошибки: после перевода часов карточка профиля и список его устройств показывают одни и те же устройства в разном
порядке и не так, как прежняя версия.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_devices as WD
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.shots import Shot, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.test_devices_lists import wired


async def _clock_back(w: World) -> None:
    """Типичная установка, затем часы хоста — на месяц назад: у Ксюши и у администратора по устройству с номером
    больше прежних и временем заведения раньше них; после — часы на место."""
    await A.people(w)
    now = w.clock.now()
    # часы стенда сторожат шаг назад (`set`), а здесь шаг назад и есть случай: «сейчас» подставляется на два заведения
    w.clock._now = now - timedelta(days=30)
    try:
        for uid, profile in ((WD.KS_TG, A.KS), (w.admin, A.ADM)):
            await P.device(w, uid, profile, "Ранний")
    finally:
        w.clock._now = now


def _opened(block: str) -> list[int]:
    cells = [cell.rsplit(" | ", 1)[1] for line in block.splitlines() if line.startswith("  [")
             for cell in line.strip()[1:-1].split("] [")]
    return [int(c.split(":")[2]) for c in cells if c.startswith("d:open:")]


@pytest.mark.parametrize(("sid", "step"), [
    ("adm.cl", f"c:open:{A.KS}"), ("adm.cl.devices", f"c:devices:{A.KS}"), ("adm.devices", "m:devices")])
async def test_a_device_made_after_the_clock_went_back_stands_above_the_older_ones(sid, step, tmp_path, monkeypatch,
                                                                                   sockdir):
    wired(monkeypatch)
    shot = Shot(sid, "admin", (press(step),), _clock_back, me=ADMIN, ready=(start(""),))
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        opened = _opened(await take(shot, s))
    assert len(opened) >= 3, opened
    assert opened[0] == max(opened) and opened[1:] == sorted(opened[1:]), opened
