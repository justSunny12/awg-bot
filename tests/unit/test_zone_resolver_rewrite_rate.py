"""Списки резолвера гостевой зоны, которые резолвер раз за разом не применяет, не
переписываются в цикле.

Запись (`infra/routing/feeds.write_dnsmasq_conf`) ждёт отметку применения; не дождалась
(запись отметки после перезапуска отказывает, списки больше предела проверки от root) —
отказ. Тот же текст при том же файле переписывается заново не чаще раза в
`REWRITE_AGAIN_S`: между попытками — отказ теми же словами, без проверки, записи и
перезапуска резолвера. По сроку — снова запись и ожидание; отметка совпала — «без
изменений» и счёт заново; другой текст — запись сразу.

Цена ошибки: каждая сверка будит разовый юнит, перезапускает резолвер зоны (кэш DNS
пользователей резерва сбрасывается) и ждёт его срок — раз в сверку, бесконечно.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from awgbot.infra.routing import feeds
from awgbot.infra.routing.base import RoutingError
from tests.zonekit import ZoneRuns, resolver_watch

pytestmark = pytest.mark.unit

TEXT = "nftset=/example.org/4#inet#awg_bot_route#vpn_base\n"
OTHER = "nftset=/example.net/4#inet#awg_bot_route#vpn_base\n"


@pytest.fixture()
def world(tmp_path, monkeypatch):
    now = [5000.0]
    monkeypatch.setattr(feeds, "_clock", lambda: now[0])
    monkeypatch.setattr(feeds, "APPLY_WAIT_S", 0)
    monkeypatch.setattr(feeds, "_again", {})
    zone = ZoneRuns(monkeypatch)
    resolver_watch(monkeypatch, restarts=False)          # отметка не появляется никогда
    return tmp_path / "dnsmasq-rf.conf", zone, now


def _fail(path) -> str:
    with pytest.raises(RoutingError) as ei:
        feeds.write_dnsmasq_conf(TEXT, str(path))
    return str(ei.value)


def test_the_same_text_not_applied_is_not_rewritten_before_its_term(world):
    path, zone, now = world
    said = _fail(path)
    ino = os.stat(path).st_ino
    for step in (1.0, feeds.REWRITE_AGAIN_S / 2, feeds.REWRITE_AGAIN_S - 2.0):
        now[0] = 5000.0 + step
        assert _fail(path) == said, "отказ между попытками — не словами прежнего"
    assert len(zone.argv()) == 1, "проверка и запись — между попытками"
    assert os.stat(path).st_ino == ino, "файл переписан — наблюдение перезапустило бы резолвер"


def test_after_its_term_the_text_is_written_and_waited_for_again(world):
    path, zone, now = world
    _fail(path)
    ino = os.stat(path).st_ino
    now[0] += feeds.REWRITE_AGAIN_S
    _fail(path)
    assert len(zone.argv()) == 2 and os.stat(path).st_ino != ino
    now[0] += 1.0
    _fail(path)
    assert len(zone.argv()) == 2, "срок повторной записи считается от последней попытки"
    assert feeds._again["n"] == 2


def test_the_resolver_applying_the_text_ends_the_hold(world, monkeypatch):
    path, zone, now = world
    _fail(path)
    mark = Path(feeds.applied_path())
    mark.parent.mkdir(parents=True, exist_ok=True)
    mark.write_text(TEXT, encoding="utf-8")               # резолвер всё же поднялся с этим текстом
    assert feeds.write_dnsmasq_conf(TEXT, str(path)) is False
    assert feeds._again == {}
    mark.unlink()
    restarts = resolver_watch(monkeypatch)
    assert feeds.write_dnsmasq_conf(TEXT, str(path)) is True, "после применения — снова держит"
    assert restarts == [str(path)]


def test_another_text_is_written_at_once(world, monkeypatch):
    path, zone, now = world
    _fail(path)
    restarts = resolver_watch(monkeypatch)
    assert feeds.write_dnsmasq_conf(OTHER, str(path)) is True
    assert restarts == [str(path)] and path.read_text(encoding="utf-8") == OTHER


def test_another_file_with_the_same_text_is_not_held(world, tmp_path):
    path, zone, now = world
    _fail(path)
    other = tmp_path / "other.conf"
    other.write_text(TEXT, encoding="utf-8")
    with pytest.raises(RoutingError):
        feeds.write_dnsmasq_conf(TEXT, str(other))
    assert len(zone.argv()) == 2, "держит чужой файл"
