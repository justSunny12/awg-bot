"""
Поколения AmneziaWG: манифест против состояния хоста, блокировка обновления,
хэштег поколения в релизе, протокол по интерфейсу (docs/ROADMAP.md, п.8).

Поколение растёт редко и ломает совместимость: ошибка здесь либо оставляет
пользователей на ядре, которое их больше не обслуживает, либо размазывает профили
по трём интерфейсам, откуда их нечем мигрировать.
"""
from __future__ import annotations

import pytest

from tests.botscript import flat

from awgbot.common import config
from awgbot.infra import awglock, updates


@pytest.fixture()
def lockdir(tmp_path, monkeypatch):
    """Манифест поставки и файл состояния хоста — во временном каталоге."""
    lock = tmp_path / "awg.lock"
    lock.write_text("AWG_GENERATION=2\nAWG_PROTOCOL_ID=amnezia-awg3\n"
                    "AWG_MODULE_TAG=v9.9.1\nAWG_MODULE_VERSION=9.9.1\n", encoding="utf-8")
    monkeypatch.setattr(awglock, "LOCK_PATH", lock)
    monkeypatch.setattr(awglock, "STATE_PATH", tmp_path / "awg.state")
    return tmp_path


# ── манифест и состояние ─────────────────────────────────────────────────────

def test_missing_state_means_the_floor_generation_not_the_deliverys(lockdir):
    """Файла состояния нет — хост на первом поколении, а не на поколении
    поставки: обновления прыгают через ступени, и хост с домантифестной версии
    на gen-2 поставке иначе считался бы переехавшим, не переезжая. Лучше лишний
    раз объявить переезд, чем молча его пропустить."""
    assert awglock.generation() == 2
    assert awglock.applied_generation() == awglock.GENERATION_FLOOR == 1
    assert awglock.needs_migration()


def test_needs_migration_when_delivery_moves_ahead(lockdir):
    awglock.write_state(applied=1)
    assert awglock.applied_generation() == 1 and awglock.needs_migration()
    assert awglock.target_generation() == 1, "цели переезда ещё нет — равна применённой"
    awglock.write_state(target=2)
    assert awglock.target_generation() == 2


def test_state_is_written_by_atomic_replace(lockdir, monkeypatch):
    """Файл поколения пишется подменой имени, а не write_text: крах посреди
    записи оставлял пустой файл, и установщик читал «поколение 0» — новый
    переезд с нуля. Крах до подмены — прежнее содержимое цело, права 0644:
    файл читает установщик от своего пользователя."""
    import os
    from awgbot.util import fsatomic
    awglock.write_state(applied=1, target=2)
    path = lockdir / "awg.state"
    assert oct(os.stat(path).st_mode & 0o777) == "0o644"
    real_replace = os.replace

    def crash(src, dst):
        raise OSError("диск пропал")
    monkeypatch.setattr(fsatomic.os, "replace", crash)
    awglock.write_state(applied=2, target=0)                 # отказ — в журнал, не наружу
    monkeypatch.setattr(fsatomic.os, "replace", real_replace)
    assert awglock.applied_generation() == 1 and awglock.target_generation() == 2, "прежний файл испорчен"
    assert [p.name for p in lockdir.iterdir() if p.name.endswith(".tmp")] == [], "временный файл не убран"


def test_finishing_migration_clears_the_target(lockdir):
    awglock.write_state(applied=1, target=2)
    awglock.write_state(applied=2, target=0)
    assert awglock.applied_generation() == 2 and awglock.target_generation() == 2
    assert not awglock.needs_migration()
    assert "TARGET" not in (lockdir / "awg.state").read_text(encoding="utf-8")


def test_no_manifest_means_no_generation_management(tmp_path, monkeypatch):
    """Поставки до v2.10.0 манифеста не возят: поколениями не управляем вовсе,
    а не считаем их нулевыми и не требуем переезда на каждом старте."""
    monkeypatch.setattr(awglock, "LOCK_PATH", tmp_path / "нет.lock")
    monkeypatch.setattr(awglock, "STATE_PATH", tmp_path / "awg.state")
    assert awglock.generation() == 0 and not awglock.needs_migration()
    assert not awglock.blocks_update(0, True)


# ── блокировка обновления ────────────────────────────────────────────────────

def test_update_blocked_only_past_the_migration_target(lockdir):
    awglock.write_state(applied=1, target=2)
    assert not awglock.blocks_update(2, migration_running=True), "цель переезда — можно"
    assert not awglock.blocks_update(3, migration_running=False), "переезда нет — можно"
    assert awglock.blocks_update(3, migration_running=True), "дальше цели — нельзя"


def test_release_generation_comes_from_the_body_hashtag():
    """Поколение надо знать ДО скачивания: в ассете оно лежит внутри архива."""
    def rel(body):
        return updates.Release(tag="v3.0.0", version=(3, 0, 0), body=body,
                               asset_url=None, sha256=None)
    assert rel("#all_bots\n#awg_gen2\n- ядро новее").awg_generation() == 2
    assert rel("#main_bot\nобычный релиз").awg_generation() == 0
    assert rel("").awg_generation() == 0


def test_service_refuses_to_apply_a_blocked_update(tmp_path, monkeypatch):
    from awgbot.domain.selfupdate import SelfUpdateMixin

    class Svc(SelfUpdateMixin):
        def __init__(self):
            self.db = None
        def migration_running(self):
            return True

    monkeypatch.setattr(awglock, "LOCK_PATH", tmp_path / "awg.lock")
    monkeypatch.setattr(awglock, "STATE_PATH", tmp_path / "awg.state")
    awglock.write_state(applied=1, target=2)
    svc = Svc()
    rel = updates.Release(tag="v3.0.0", version=(3, 0, 0), body="#awg_gen3",
                          asset_url="u", sha256="x")
    reason = svc.update_block_reason(rel)
    assert "переезд" in reason and "v3.0.0" in reason
    with pytest.raises(updates.UpdateError):
        svc.apply_update(rel)
    ok = updates.Release(tag="v2.9.9", version=(2, 9, 9), body="#awg_gen2",
                         asset_url="u", sha256="x")
    assert svc.update_block_reason(ok) == "", "поставка на цель переезда не блокируется"


def test_during_a_migration_the_target_stops_at_the_ceiling_and_the_screen_explains(
        tmp_path, monkeypatch):
    """Идёт переезд на поколение 2: цель обновления — последний релиз не выше
    поколения 2 (он и предлагается, причины блокировки нет). Под потолком
    ничего — экран объясняет, чего ждём."""
    from awgbot.domain.selfupdate import SelfUpdateMixin

    class Svc(SelfUpdateMixin):
        def __init__(self):
            self.db = None
        def migration_running(self):
            return True

    monkeypatch.setattr(awglock, "LOCK_PATH", tmp_path / "awg.lock")
    monkeypatch.setattr(awglock, "STATE_PATH", tmp_path / "awg.state")
    awglock.write_state(applied=1, target=2)
    monkeypatch.setattr(config, "INSTALLED_VERSION", "2.0.0")

    def rel(tag, gen):
        return updates.Release(tag=tag, version=updates.parse_version(tag),
                               body=f"#requires_main_2.0.0\n#awg_gen{gen}", asset_url="u", sha256="x")
    releases = [rel("v2.0.0", 1), rel("v2.1.0", 2), rel("v2.2.0", 2), rel("v3.0.0", 3)]
    monkeypatch.setattr(updates, "list_releases", lambda: releases)
    svc = Svc()
    assert svc.update_next().tag == "v2.2.0"
    assert svc.update_block_reason() == ""

    releases[:] = [rel("v2.0.0", 1), rel("v3.0.0", 3)]
    assert svc.update_next() is None
    reason = svc.update_block_reason()
    assert "переезд" in reason and "v3.0.0" in reason


# ── протокол по интерфейсу ───────────────────────────────────────────────────

def test_protocol_id_is_per_interface_in_the_migration_window(lockdir, monkeypatch):
    """Идентификатор вморожен в каждую выданную ссылку. Старые обязаны остаться
    со старым (иначе приложение перестанет опознавать импортированные профили),
    двойники — получить новый."""
    from awgbot.domain import configgen
    monkeypatch.setattr(config, "PROTOCOL_ID", "amnezia-awg2")
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "awg1")
    assert configgen.protocol_id_for("awg0") == "amnezia-awg2"
    assert configgen.protocol_id_for("") == "amnezia-awg2"
    assert configgen.protocol_id_for("awg1") == "amnezia-awg3"
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "")
    assert configgen.protocol_id_for("awg1") == "amnezia-awg2", "вне окна — общий"


def test_vpn_link_carries_the_interface_protocol(lockdir, monkeypatch):
    """Ссылка двойника несёт протокол НОВОГО поколения, ссылка с основного
    интерфейса — прежний."""
    from awgbot.domain import configgen
    monkeypatch.setattr(config, "PROTOCOL_ID", "amnezia-awg2")
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "awg1")
    monkeypatch.setattr(config, "SERVER_HOST", "203.0.113.10")
    params = {"obfuscation": {"Jc": "4"}, "listen_port": 51820,
              "server_pubkey": "SPUB=", "psk": "PSK="}
    twin = configgen.decode_vpn(
        configgen.generate("PRIV=", "PUB=", "10.9.1.5", params, iface="awg1")["vpn"])
    assert twin["defaultContainer"] == "amnezia-awg3"
    assert twin["containers"][0]["container"] == "amnezia-awg3"
    old = configgen.decode_vpn(
        configgen.generate("PRIV=", "PUB=", "10.8.1.5", params, iface="awg0")["vpn"])
    assert old["defaultContainer"] == "amnezia-awg2"


# ── согласование с установщиком ──────────────────────────────────────────────

def test_state_file_and_keys_match_the_installer():
    """Файл состояния пишет установщик (shell), читает бот (python). Разойдись
    путь или имя ключа — установщик пишет в одно место, бот читает пустоту,
    `applied_generation` усыновляет поколение поставки, и переезд не будет
    объявлен НИКОГДА. Тихо, без единой ошибки."""
    import re
    script = flat()
    assert 'AWG_STATE="$ETC_DIR/awg.state"' in script
    assert 'ETC_DIR="/etc/awg-bot"' in script
    # путь бота: рядом с conf, то есть /etc/awg-bot/awg.state
    import awgbot.infra.awglock as al
    # conftest подменяет STATE_PATH на временный — сверяем формулу по исходнику
    import inspect
    assert 'STATE_PATH = Path(config.CONF_DIR).parent / "awg.state"' in inspect.getsource(al), \
        "бот читает состояние рядом с conf — там же, где ETC_DIR установщика"
    for key in (al._KEY_APPLIED, al._KEY_TARGET):
        assert f"awg_state_set {key}" in script or f"awg_state_get {key}" in script, \
            f"{key} не встречается в awg-bot.sh"
    # и наоборот: shell не пишет ключей, которых бот не знает
    written = set(re.findall(r"awg_state_set (AWG_[A-Z_]+)", script))
    assert written <= {al._KEY_APPLIED, al._KEY_TARGET}, written


def test_real_manifest_is_readable_by_the_bot():
    """Манифест поставки и его читатель не должны разъезжаться по формату."""
    import awgbot.infra.awglock as al
    assert al.LOCK_PATH.exists(), "install/awg.lock пропал из репозитория"
    assert al.generation() >= 1 and al.protocol_id()
    assert al.lock()["AWG_MODULE_VERSION"]
    # Тождество ведётся по тегу: version.h у апстримных тегов один и тот же.
    assert al.module_tag().startswith("v")


def test_blocked_release_is_not_marked_as_notified(tmp_path, monkeypatch):
    """Иначе единственное уведомление о версии сгорит во время переезда, и
    после его завершения о ней никто не напомнит."""
    from awgbot.domain.selfupdate import SelfUpdateMixin

    state: dict = {}

    class DB:
        def get_state(self, k):
            return state.get(k, "")
        def set_state(self, k, v):
            state[k] = v

    # релиз эпохи метаданных: поколение — из awg-bot-release.json, не из тела
    rel = updates.Release(tag="v9.0.0", version=(9, 0, 0), body="", asset_url="u", sha256="x",
                          meta={"schema": 1, "version": "9.0.0", "awg_gen": 3,
                                "roles": {"main": {"requires": "1.0.0"}}})

    class Svc(SelfUpdateMixin):
        def __init__(self):
            self.db = DB()
        def migration_running(self):
            return True
        def update_next(self):
            return rel

    monkeypatch.setattr(awglock, "LOCK_PATH", tmp_path / "awg.lock")
    monkeypatch.setattr(awglock, "STATE_PATH", tmp_path / "awg.state")
    awglock.write_state(applied=1, target=2)
    monkeypatch.setattr("awgbot.common.settings.get", lambda k, d=None: d)
    svc = Svc()
    assert svc.update_to_notify() is None
    assert state.get(svc._NOTIFIED_KEY, "") == "", "версия помечена уведомлённой зря"


def test_built_tag_is_the_only_honest_record(lockdir):
    """Строка версии у v3.1.20260812…0906 одна и та же — «что собрано» знает
    только состояние хоста, куда это записал установщик."""
    assert awglock.built_module_tag() == "", "пустое состояние не должно выдумывать тег"
    (lockdir / "awg.state").write_text("AWG_MODULE_TAG_BUILT=v3.1.20260906\n", encoding="utf-8")
    assert awglock.built_module_tag() == "v3.1.20260906"
