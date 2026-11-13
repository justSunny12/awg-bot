"""Номер Telegram администратора — из идентичности (awgbot/domain/adminid.py,
`config.ADMIN_ID` через поставщика) и его зеркало в файле окружения.

- без поставщика, до сборки агента и при молчащем поставщике `config.ADMIN_ID` — значение
  окружения; с поставщиком — основная привязка Telegram администратора, смена на ходу видна
  без перезапуска (кэш сбрасывает любая запись в базу);
- второй аккаунт администратора (код «добавить») основную привязку не меняет и переживает
  старт: окружение называет аккаунт, который у администратора уже есть;
- смена аккаунта (код «заменить»): зеркало переписывает строки `ADMIN_ID` файла окружения,
  остальные строки и права файла целы;
- кто прав на старте — по отметке «каким было окружение при последнем сведении»: окружение не
  меняли (смена на ходу не дошла до файла: служба упала раньше такта, файл не записался) —
  идентичность, прежний администратор из устаревшего окружения не возвращается; окружение
  правил человек (перенастройка, в том числе поверх несостоявшегося зеркала) — администратор
  идёт за окружением, как прежде; названный в окружении второй аккаунт того же администратора
  ничего не меняет, файл сводится к основной привязке.

Цена ошибки: прежний аккаунт остаётся администратором после смены (во всех местах, где
«это администратор» решает число) или возвращается им после перезапуска; новый администратор
не получает уведомлений; команды терминала работают с прежним номером.
"""
from __future__ import annotations

import os
import stat

import pytest

from awgbot.agent.access import api as access_api
from awgbot.agent.identity.model import BindingRef
from awgbot.common import config
from awgbot.domain import adminid
from awgbot.domain.services import agentwire

pytestmark = pytest.mark.integration

OLD, NEW, SECOND = 7001, 7002, 7003


@pytest.fixture()
def world(services, monkeypatch, tmp_path):
    """Установка с администратором OLD из окружения и файлом окружения на диске."""
    monkeypatch.delitem(vars(config), "ADMIN_ID", raising=False)       # подмены прежних тестов — прочь: число снова производное
    monkeypatch.setattr(config, "_ENV_ADMIN_ID", OLD)
    monkeypatch.setenv("ADMIN_ID", str(OLD))
    env = tmp_path / "env"
    env.write_text(f"BOT_TOKEN=DUMMY\nADMIN_ID={OLD}\nOTHER=1\n", encoding="utf-8")
    os.chmod(env, 0o600)
    monkeypatch.setattr(config, "ENV_PATH", env)
    monkeypatch.setattr(config, "_admin_source", None)
    access_api.changes().changed()
    adminid.start(services)
    yield services, env
    adminid.stop()
    monkeypatch.setenv("ADMIN_ID", str(OLD))                     # зеркало пишет окружение процесса мимо подмен


def _replace(services, tg: int) -> None:
    """Смена аккаунта администратора (как код «заменить»): прежние привязки Telegram сняты."""
    services.agent.identity.admin_put([BindingRef(provider="telegram", subject=str(tg), label="", handle="")])


def _add(services, tg: int) -> None:
    """Второй аккаунт администратора кодом «добавить»."""
    code = services.agent.identity.admin_code("add").code
    with agentwire.acting(f"telegram:{tg}"):
        services.agent.identity.claim(code)


def _restart(services, monkeypatch) -> None:
    """Перезапуск службы: поставщика нет, окружение процесса — из файла."""
    adminid.stop()
    line = [x for x in config.ENV_PATH.read_text(encoding="utf-8").splitlines() if x.startswith("ADMIN_ID=")][0]
    monkeypatch.setattr(config, "_ENV_ADMIN_ID", int(line.partition("=")[2]))
    adminid.start(services)


# ── поставщик ───────────────────────────────────────────────────────────────

def test_without_a_source_the_number_is_the_one_of_the_environment(monkeypatch):
    monkeypatch.delitem(vars(config), "ADMIN_ID", raising=False)
    monkeypatch.setattr(config, "_ENV_ADMIN_ID", 41)
    monkeypatch.setattr(config, "_admin_source", None)
    assert config.ADMIN_ID == 41 == config.admin_env()
    for bad in (lambda: 0, lambda: None, lambda: 1 / 0):
        monkeypatch.setattr(config, "_admin_source", bad)
        assert config.ADMIN_ID == 41, "молчащий поставщик увёл число от окружения"
    monkeypatch.setattr(config, "_admin_source", lambda: 42)
    assert config.ADMIN_ID == 42
    with pytest.raises(AttributeError):
        config.NO_SUCH_SETTING


def test_the_source_answers_only_over_a_built_agent(services, monkeypatch):
    monkeypatch.delitem(vars(config), "ADMIN_ID", raising=False)
    monkeypatch.setattr(config, "_ENV_ADMIN_ID", OLD)
    access_api.changes().changed()
    fresh = type(services)(services.db)                          # агент ещё не собран
    assert adminid.source(fresh)() == 0, "поставщик полез собирать агента"
    assert "agent" not in fresh.__dict__


def test_the_admin_of_the_environment_is_the_primary_binding_after_the_start(world):
    services, _env = world
    assert adminid.primary(services) == OLD == config.ADMIN_ID


def test_a_changed_account_is_seen_without_a_restart(world):
    services, _env = world
    _replace(services, NEW)
    assert config.ADMIN_ID == NEW, "смена аккаунта не видна до перезапуска"
    assert config.admin_env() == OLD, "окружение сменилось без зеркала"


# ── второй аккаунт ──────────────────────────────────────────────────────────

def test_a_second_account_keeps_the_primary_and_survives_the_start(world, monkeypatch):
    services, env = world
    _add(services, SECOND)
    admin = services.agent.identity.admin()
    assert {b.subject for b in admin.bindings if b.provider == "telegram"} == {str(OLD), str(SECOND)}
    assert config.ADMIN_ID == OLD and adminid.mirror(services) and f"ADMIN_ID={OLD}\n" in env.read_text()
    _restart(services, monkeypatch)
    admin = services.agent.identity.admin()
    assert {b.subject for b in admin.bindings if b.provider == "telegram"} == {str(OLD), str(SECOND)}, \
        "старт снял второй аккаунт администратора"


# ── зеркало ─────────────────────────────────────────────────────────────────

def test_the_mirror_rewrites_only_the_admin_line_and_keeps_the_mode(world):
    services, env = world
    _replace(services, NEW)
    assert adminid.mirror(services)
    assert env.read_text(encoding="utf-8") == f"BOT_TOKEN=DUMMY\nADMIN_ID={NEW}\nOTHER=1\n"
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    assert config.admin_env() == NEW and os.environ["ADMIN_ID"] == str(NEW)
    assert services.db.get_state(adminid.MIRRORED_KEY) == str(NEW)
    assert adminid.mirror(services), "повтор зеркала — отказ"


def test_a_file_without_the_line_gets_it(world):
    services, env = world
    env.write_text("BOT_TOKEN=DUMMY", encoding="utf-8")
    _replace(services, NEW)
    assert adminid.mirror(services) and env.read_text(encoding="utf-8") == f"BOT_TOKEN=DUMMY\nADMIN_ID={NEW}\n"


def _refuse_writes(monkeypatch) -> None:
    from awgbot.util import fsatomic

    def refuse(*a, **kw):
        raise OSError("DUMMY: read-only")
    monkeypatch.setattr(fsatomic, "write_atomic", refuse)


def test_a_failed_write_does_not_let_the_start_bring_the_old_admin_back(world, monkeypatch):
    services, env = world
    _replace(services, NEW)
    with monkeypatch.context() as m:
        _refuse_writes(m)
        assert not adminid.mirror(services)
    assert services.db.get_state(adminid.MIRRORED_KEY) == str(OLD) and f"ADMIN_ID={OLD}" in env.read_text()
    _restart(services, monkeypatch)                              # окружение процесса — из устаревшего файла
    assert adminid.primary(services) == NEW, "старт вернул прежнего администратора из устаревшего окружения"
    assert config.ADMIN_ID == NEW and f"ADMIN_ID={NEW}" in env.read_text(), "зеркало на старте не дописано"
    assert services.db.get_state(adminid.MIRRORED_KEY) == str(NEW)


def test_a_change_the_service_never_mirrored_survives_a_restart(world, monkeypatch):
    """Смена аккаунта на ходу, а служба перезапущена раньше, чем свела файл: окружение не меняли —
    истина идентичность."""
    services, env = world
    _replace(services, NEW)
    assert adminid.due(services), "расхождение идентичности и окружения такту не видно"
    _restart(services, monkeypatch)
    assert adminid.primary(services) == NEW == config.ADMIN_ID, "перезапуск вернул прежнего администратора"
    assert f"ADMIN_ID={NEW}" in env.read_text() and not adminid.due(services)
    assert services.db.get_client_by_tg(OLD) is None or adminid.primary(services) == NEW


def test_a_reconfigure_over_a_failed_mirror_wins(world, monkeypatch):
    """Зеркало не записалось, а человек тем временем назвал администратора заново: окружение правили —
    старт идёт за ним, а не переписывает его номером из идентичности."""
    services, env = world
    _replace(services, NEW)
    with monkeypatch.context() as m:
        _refuse_writes(m)
        assert not adminid.mirror(services)
    env.write_text(f"BOT_TOKEN=DUMMY\nADMIN_ID={SECOND}\n", encoding="utf-8")
    _restart(services, monkeypatch)
    assert adminid.primary(services) == SECOND == config.ADMIN_ID, "перенастройка потеряна"
    assert f"ADMIN_ID={SECOND}" in env.read_text()


def test_the_environment_naming_a_second_account_of_the_admin_is_brought_to_the_primary(world, monkeypatch):
    services, env = world
    _add(services, SECOND)
    assert adminid.mirror(services)
    env.write_text(f"BOT_TOKEN=DUMMY\nADMIN_ID={SECOND}\n", encoding="utf-8")
    _restart(services, monkeypatch)
    assert adminid.primary(services) == OLD == config.ADMIN_ID == config.admin_env(), \
        "служба и команды терминала видят разных администраторов"
    assert f"ADMIN_ID={OLD}" in env.read_text()


def test_every_admin_line_of_the_file_is_rewritten_and_blank_lines_stay(world):
    services, env = world
    env.write_text(f"BOT_TOKEN=DUMMY\n\n# admin\n\nADMIN_ID={OLD}\nOTHER=1\nADMIN_ID={OLD}\n", encoding="utf-8")
    _replace(services, NEW)
    assert adminid.mirror(services)
    assert env.read_text(encoding="utf-8") == f"BOT_TOKEN=DUMMY\n\n# admin\n\nADMIN_ID={NEW}\nOTHER=1\nADMIN_ID={NEW}\n"


def test_a_start_with_a_changed_environment_follows_it_as_before(world, monkeypatch):
    """Перенастройка: администратор назван заново в окружении — старт отдаёт роль ему."""
    services, env = world
    env.write_text(f"BOT_TOKEN=DUMMY\nADMIN_ID={NEW}\n", encoding="utf-8")
    _restart(services, monkeypatch)
    assert adminid.primary(services) == NEW == config.ADMIN_ID
    assert services.db.get_client_by_tg(NEW) is not None, "профиля нового администратора нет"


def test_a_restored_copy_of_another_install_does_not_bring_its_admin(world, monkeypatch):
    """Восстановлена копия другой установки: идентичность — из копии (администратор Y), отметка сведения
    тоже из копии (окружение ТОЙ установки), а файл окружения — этого хоста (X). Отметка с окружением
    не совпадает — администратора называет окружение, как до сведения; администратор из копии им не
    становится."""
    services, env = world
    _replace(services, NEW)                                      # база «из копии»: администратор NEW…
    services.db.set_state(adminid.MIRRORED_KEY, str(NEW))        # …и отметка окружения той установки
    _restart(services, monkeypatch)                              # окружение этого хоста — OLD
    assert adminid.primary(services) == OLD == config.ADMIN_ID, "администратором стал аккаунт из восстановленной копии"
    assert f"ADMIN_ID={OLD}" in env.read_text() and services.db.get_state(adminid.MIRRORED_KEY) == str(OLD)

