"""Пакет второй стороны: нет файла, не та запись, не то поколение, чужой ключ, нет обязательной части, токен не того
вида, пустая реплика, нет администратора — отказ кодом до подъёма зоны."""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.agent.reserve.package.model import PkgFailed

from ._make import GEN, code_data, make, parts


def _no_zone(rig) -> None:
    assert "take" not in rig.host_ops(), f"клон поднят при плохом пакете: {rig.host_ops()}"
    assert rig.dns.calls_of("put") == [], "запись DNS тронута при плохом пакете"
    assert all(c["name"] != "tg_take" for c in rig.host.calls_of("guest_put")), "отметка вебхука при плохом пакете"


def test_a_missing_package_is_pkg_missing(tmp_path: Path) -> None:
    """Цена ошибки: без пакета процесс падает трассой или идёт дальше — агент не получает кода «данных нет» и не
    говорит администратору, что открывать нечего."""
    rig = make(tmp_path, pkg=None)
    assert rig.run(code_data()) == 1
    assert rig.fail().fail == "pkg_missing", f"нет пакета: {rig.fail()!r}"
    assert rig.fail().pre_m is True, "отказ до ключа основы на пути кода без pre_m"
    _no_zone(rig)


def test_a_package_that_is_not_a_package_is_pkg_form(tmp_path: Path) -> None:
    """Цена ошибки: порченый заголовок пакета роняет процесс или выдаётся за неверный код — попытка кода в счёт
    уходит на порчу файла."""
    rig = make(tmp_path)
    rig.seal.reset("header").raises("header", PkgFailed("format"))
    assert rig.run(code_data()) == 1
    assert rig.fail().fail == "pkg_form", f"порченый заголовок: {rig.fail()!r}"
    _no_zone(rig)


def test_a_package_of_another_generation_than_the_agent_saw_is_pkg_form(tmp_path: Path) -> None:
    """Цена ошибки: пакет сменился между решением агента и запуском процесса, а процесс открывает новый — ящик кода
    и поколение возврата расходятся с тем, что агент запомнил."""
    rig = make(tmp_path, header_gen=GEN + 1)
    assert rig.run(code_data()) == 1
    assert rig.fail().fail == "pkg_form", f"пакет другого поколения: {rig.fail()!r}"
    _no_zone(rig)


@pytest.mark.parametrize("part", ["vpn", "conf.agent", "conf.bot", "app_guest", "lists"])
def test_a_package_without_a_required_part_is_pkg_part(tmp_path: Path, part: str) -> None:
    """Цена ошибки: пакет без обязательной части поднимает клон без настроек или без интерфейса — пользователи основы
    приходят на резерв в пустоту."""
    rig = make(tmp_path, pkg_parts=parts(drop=(part,)))
    assert rig.run(code_data()) == 1
    assert rig.fail().fail == "pkg_part", f"нет части {part!r}: {rig.fail()!r}"
    _no_zone(rig)


@pytest.mark.parametrize("token", ["", "two words", "x" * 200])
def test_a_bot_token_not_of_the_form_is_token(tmp_path: Path, token: str) -> None:
    """Цена ошибки: гость поднимается без токена бота основы или с мусором — пользователи у резерва, а бот основы
    молчит, и администратор не понимает почему."""
    rig = make(tmp_path, pkg_parts=parts(token=token))
    assert rig.run(code_data()) == 1
    assert rig.fail().fail == "token", f"токен не того вида: {rig.fail()!r}"
    _no_zone(rig)


def test_an_empty_replica_is_replica(tmp_path: Path) -> None:
    """Цена ошибки: пустая реплика ложится базой гостя — гость стартует без профилей, пользователи основы
    отвергнуты."""
    rig = make(tmp_path, db=b"", pkg_parts=parts(jrn=False))
    assert rig.run(code_data()) == 1
    assert rig.fail().fail == "replica", f"пустая реплика: {rig.fail()!r}"
    _no_zone(rig)


def test_without_an_administrator_with_telegram_the_zone_is_not_raised(tmp_path: Path) -> None:
    """Цена ошибки: гость поднимается без администратора с привязкой Telegram — пользователи на резерве, а управлять
    ботом основы некому; отказ должен прийти до подъёма зоны."""
    rig = make(tmp_path, admin=None)
    assert rig.run(code_data()) == 1
    fail = rig.fail()
    assert fail.fail == "no_admin", f"нет администратора: {fail!r}"
    assert fail.record_changed is False
    _no_zone(rig)


def test_a_failure_inside_the_journal_build_is_journal(tmp_path: Path) -> None:
    """Цена ошибки: отказ сборки базы по журналу выдаётся за успех — гость стартует на базе без событий основы после
    снимка, решения пользователей пропадают."""
    from awgbot.agent.reserve.journal.store.model import OpenerFailed
    rig = make(tmp_path)
    rig.opener.reset("build").raises("build", OpenerFailed("journal"))
    assert rig.run(code_data()) == 1
    assert rig.fail().fail == "journal", f"отказ сборки по журналу: {rig.fail()!r}"
    _no_zone(rig)


def test_without_a_journal_part_the_base_is_the_replica_and_the_journal_builder_is_not_called(tmp_path: Path) -> None:
    """Цена ошибки: пакет без журнала идёт через сборщик по журналу — отказ «нет таблиц журнала» вместо открытия по
    реплике, как у пары без журнала."""
    rig = make(tmp_path, pkg_parts=parts(jrn=False))
    assert rig.run(code_data()) == 0, f"открытие по реплике не прошло: {rig.kinds()}"
    assert rig.opener.calls_of("build") == [], "сборщик по журналу позван без журнала в пакете"
