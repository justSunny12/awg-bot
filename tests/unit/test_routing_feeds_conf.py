"""Запись конфига списков резолвера (`infra/routing/feeds.write_dnsmasq_conf`):
проверка синтаксиса до того, как файл встанет на место.

Резолвер зоны перезапускает сам systemd по записи файла, поэтому проверяется
готовый временный файл рядом — сам по себе (`--conf-file`), — и на место он
встаёт только проверенным. Проверка не состоялась (нет программы, не
уложилась в срок, отказ доступа) или отвергла конфиг — отказ, прежний файл на
месте, временного не осталось, резолвер не перезапускался.

Цена ошибки: битый конфиг, вставший на место, роняет резолвер — DNS нет у
всех пользователей до следующего удачного скачивания; исключение мимо
`RoutingError` срывает такт монитора целиком.
"""
from __future__ import annotations

import subprocess

import pytest

from awgbot.infra.routing import feeds
from awgbot.infra.routing.base import RoutingError
from tests.zonekit import ZoneRuns, resolver_watch

pytestmark = pytest.mark.unit

TEXT = "nftset=/a.ru/4#inet#awg_bot_route#vpn_base\n"
OLD = "nftset=/old.ru/4#inet#awg_bot_route#vpn_base\n"


class _Dnsmasq:
    """`dnsmasq --test` (ответ задаётся, при проверке виден файл на месте) и перезапуски systemd."""

    def __init__(self, monkeypatch, path, *, code=0, raises=None):
        self.tests: list[tuple[str, ...]] = []
        self.seen_in_place: list[str | None] = []
        self.path = path
        self.zone = ZoneRuns(monkeypatch).on(("dnsmasq", "--test"), self._test)
        self.code, self.raises = code, raises
        self.restarts = resolver_watch(monkeypatch)

    def _test(self, args, stdin):
        self.tests.append(args)
        self.seen_in_place.append(self.path.read_text(encoding="utf-8") if self.path.exists() else None)
        if self.raises is not None:
            raise self.raises
        return (self.code, b"", b"bad line 3")

    def leftovers(self):
        return sorted(p.name for p in self.path.parent.iterdir() if p.name.endswith(".tmp"))


def test_the_file_is_checked_by_itself_before_it_stands_in_place(tmp_path, monkeypatch):
    path = tmp_path / "zone" / "dnsmasq-rf.conf"
    path.parent.mkdir()
    path.write_text(OLD, encoding="utf-8")
    d = _Dnsmasq(monkeypatch, path)
    assert feeds.write_dnsmasq_conf(TEXT, str(path)) is True
    [args] = d.tests
    assert args[:2] == ("dnsmasq", "--test") and len(args) == 3 and args[2].startswith("--conf-file="), args
    checked = args[2].split("=", 1)[1]
    assert checked != str(path) and checked.startswith(str(path.parent) + "/"), "проверялся не временный файл рядом"
    assert d.seen_in_place == [OLD], "файл встал на место раньше проверки"
    assert path.read_text(encoding="utf-8") == TEXT and d.restarts == [str(path)]
    assert d.leftovers() == []


@pytest.mark.parametrize("why", [subprocess.TimeoutExpired(["dnsmasq"], 30), FileNotFoundError(2, "dnsmasq"),
                                 PermissionError(13, "dnsmasq")], ids=["timeout", "no-dnsmasq", "denied"])
def test_a_check_that_did_not_happen_is_a_routing_error_and_the_old_file_stays(tmp_path, monkeypatch, why):
    path = tmp_path / "lists.conf"
    path.write_text(OLD, encoding="utf-8")
    d = _Dnsmasq(monkeypatch, path, raises=why)
    with pytest.raises(RoutingError, match="не проверен"):
        feeds.write_dnsmasq_conf("nftset=/new.ru/4#inet#awg_bot_route#vpn_base\n", str(path))
    assert path.read_text(encoding="utf-8") == OLD, "файл не прежний"
    assert d.restarts == [], "резолвер перезапущен с непроверенным конфигом"
    assert d.leftovers() == []


def test_a_check_that_did_not_happen_leaves_no_file_where_there_was_none(tmp_path, monkeypatch):
    path = tmp_path / "lists.conf"
    d = _Dnsmasq(monkeypatch, path, raises=subprocess.TimeoutExpired(["dnsmasq"], 30))
    with pytest.raises(RoutingError):
        feeds.write_dnsmasq_conf("nftset=/new.ru/4#inet#awg_bot_route#vpn_base\n", str(path))
    assert not path.exists(), "непроверенный конфиг остался там, где файла не было"
    assert d.leftovers() == []


def test_a_rejected_conf_keeps_the_old_file_and_names_the_reason(tmp_path, monkeypatch):
    path = tmp_path / "lists.conf"
    path.write_text("old\n", encoding="utf-8")
    d = _Dnsmasq(monkeypatch, path, code=1)
    with pytest.raises(RoutingError, match="bad line 3"):
        feeds.write_dnsmasq_conf("nftset=/x.ru/4#inet#awg_route#vpn_all\n", str(path))   # по форме, но резолвер отверг
    assert path.read_text(encoding="utf-8") == "old\n" and d.restarts == []
    assert d.leftovers() == []
