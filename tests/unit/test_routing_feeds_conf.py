"""Запись конфига списков резолвера (`infra/routing/feeds.write_dnsmasq_conf`):
проверка синтаксиса до рестарта.

Файл в каталоге резолвера проверяется вместе с каталогом (`--conf-dir`), файл
вне его (у гостевого экземпляра — в каталоге зоны) — сам по себе
(`--conf-file`): проверка каталога его не увидела бы, и битая строка дошла бы
до рестарта. Проверка не состоялась (нет программы, не уложилась в срок) —
отказ и прежний файл на месте.

Цена ошибки: битый конфиг, дошедший до рестарта, роняет резолвер — DNS нет у
всех пользователей до следующего удачного скачивания списков; исключение
мимо `RoutingError` срывает такт монитора целиком.
"""
from __future__ import annotations

import subprocess
import types

import pytest

from awgbot.infra.routing import feeds
from awgbot.infra.routing.base import RoutingError

pytestmark = pytest.mark.unit


class _Dnsmasq:
    """`dnsmasq --test` и рестарт службы: ответ проверки задаётся, запуски копятся."""

    def __init__(self, monkeypatch, *, code=0, raises=None):
        self.tests: list[list[str]] = []
        self.restarts = 0
        self.code, self.raises = code, raises
        monkeypatch.setattr(feeds.subprocess, "run", self._run)
        monkeypatch.setattr(feeds.systemd, "restart", self._restart)

    def _run(self, args, **kw):
        self.tests.append(list(args))
        if self.raises is not None:
            raise self.raises
        return types.SimpleNamespace(returncode=self.code, stdout=b"", stderr=b"bad line 3")

    def _restart(self, unit, timeout=30):
        self.restarts += 1
        return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")


def test_a_file_in_the_resolver_dir_is_checked_with_the_dir(tmp_path, monkeypatch):
    conf_dir = tmp_path / "dnsmasq.d"
    conf_dir.mkdir()
    monkeypatch.setattr(feeds, "DNSMASQ_CONF_DIR", f"{conf_dir},.dpkg-dist,.dpkg-old,.dpkg-new")
    d = _Dnsmasq(monkeypatch)
    assert feeds.write_dnsmasq_conf("nftset=/a.ru/4#inet#awg_bot_route#vpn_base\n", str(conf_dir / "awg.conf"))
    assert d.tests == [["dnsmasq", "--test", f"--conf-dir={conf_dir},.dpkg-dist,.dpkg-old,.dpkg-new"]], d.tests
    assert d.restarts == 1


def test_a_file_outside_the_resolver_dir_is_checked_by_itself(tmp_path, monkeypatch):
    """Каталог зоны гостя — не каталог резолвера хоста: проверка каталога
    прочла бы чужие файлы и пропустила бы свой."""
    monkeypatch.setattr(feeds, "DNSMASQ_CONF_DIR", f"{tmp_path / 'dnsmasq.d'},.dpkg-dist")
    d = _Dnsmasq(monkeypatch)
    path = tmp_path / "zone" / "lists.conf"
    path.parent.mkdir()
    assert feeds.write_dnsmasq_conf("nftset=/a.ru/4#inet#awg_bot_route#vpn_base\n", str(path))
    assert d.tests == [["dnsmasq", "--test", f"--conf-file={path}"]], d.tests


@pytest.mark.parametrize("why", [subprocess.TimeoutExpired(["dnsmasq"], 30), FileNotFoundError(2, "dnsmasq"),
                                 PermissionError(13, "dnsmasq")], ids=["timeout", "no-dnsmasq", "denied"])
def test_a_check_that_did_not_happen_is_a_routing_error_and_the_old_file_returns(tmp_path, monkeypatch, why):
    path = tmp_path / "lists.conf"
    path.write_text("nftset=/old.ru/4#inet#awg_bot_route#vpn_base\n", encoding="utf-8")
    d = _Dnsmasq(monkeypatch, raises=why)
    with pytest.raises(RoutingError, match="не проверен"):
        feeds.write_dnsmasq_conf("nftset=/new.ru/4#inet#awg_bot_route#vpn_base\n", str(path))
    assert path.read_text(encoding="utf-8") == "nftset=/old.ru/4#inet#awg_bot_route#vpn_base\n", "файл не возвращён"
    assert d.restarts == 0, "резолвер перезапущен с непроверенным конфигом"


def test_a_check_that_did_not_happen_removes_a_file_that_was_not_there(tmp_path, monkeypatch):
    path = tmp_path / "lists.conf"
    _Dnsmasq(monkeypatch, raises=subprocess.TimeoutExpired(["dnsmasq"], 30))
    with pytest.raises(RoutingError):
        feeds.write_dnsmasq_conf("nftset=/new.ru/4#inet#awg_bot_route#vpn_base\n", str(path))
    assert not path.exists(), "непроверенный конфиг остался там, где файла не было"


def test_a_rejected_conf_returns_the_old_file_and_names_the_reason(tmp_path, monkeypatch):
    path = tmp_path / "lists.conf"
    path.write_text("old\n", encoding="utf-8")
    d = _Dnsmasq(monkeypatch, code=1)
    with pytest.raises(RoutingError, match="bad line 3"):
        feeds.write_dnsmasq_conf("nftset=/x.ru/4#inet#awg_route#vpn_all\n", str(path))   # по форме, но резолвер отверг
    assert path.read_text(encoding="utf-8") == "old\n" and d.restarts == 0
