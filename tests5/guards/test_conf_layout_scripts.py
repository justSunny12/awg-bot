"""Скрипты поставки не знают прежней раскладки настроек.

Роль и пути хоста — в файле окружения службы хоста (`core/core.env`), настройки — в каталогах
частей (`agent/`, `bot/`), токен бота пишет только служба хоста. Имя прежней раскладки в
скрипте (`conf/app.yaml`, файл окружения `env`, `AWG_BOT_CONF_DIR`, проверка конфигурации
`config.validate()`, вопросы о токене и администраторе) — чтение файла, которого на хосте 5.x
нет, или вызов модуля, которого в коде нет: на сервере это пустое значение без отказа, на
первом прогоне — обрыв установки.

Два скрипта обвязки ещё читают прежний файл настроек — закрытым перечнем с потолком числа
строк, только вниз: перечень не растёт, а исправленный файл в перечне — красный. Шаблонов
`conf/*.yaml` верхнего уровня нет: их никто не читает, а досев раскладывал бы их мимо частей.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]

OLD_LAYOUT = re.compile(
    r"app\.yaml|ENV_FILE|\bCONF_DIR\b|AWG_BOT_CONF_DIR|AWG_BOT_ENV|validate_config|config\.validate"
    r"|ADMIN_ID|BOT_TOKEN|setup_secrets|pair_admin|awgbot\.core import settings|common import settings")

# Только вниз: файл → потолок строк с прежней раскладкой. Обвязка хоста и линков читает
# прежний файл настроек сама — её перевод на каталог агента идёт отдельно от оболочки.
PENDING: dict[str, int] = {
    "install/routing-host-setup.sh": 10,
    "install/routing-link-setup.sh": 9,
}


def _scripts() -> list[Path]:
    return [ROOT / "awg-bot.sh", *sorted(p for p in (ROOT / "install").rglob("*") if p.is_file())]


def _hits(path: Path) -> list[str]:
    return [f"{n}: {line.strip()}" for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
            if OLD_LAYOUT.search(line)]


def test_the_walk_sees_the_scripts():
    """Сторож не зелёный по пустоте: оболочка и скрипты поставки — не меньше десятка файлов."""
    names = {str(p.relative_to(ROOT)) for p in _scripts()}
    assert len(names) >= 10 and "awg-bot.sh" in names and "install/lib/update.sh" in names, sorted(names)
    assert set(PENDING) <= names, "в перечне — файл, которого нет"


def test_the_scripts_do_not_name_the_old_layout():
    bad = {}
    for path in _scripts():
        rel = str(path.relative_to(ROOT))
        found = _hits(path)
        if rel in PENDING:
            if len(found) > PENDING[rel]:
                bad[rel] = found
        elif found:
            bad[rel] = found
    assert bad == {}, f"прежняя раскладка настроек в скриптах: {bad}"


def test_the_pending_list_only_shrinks():
    """Потолок — ровно нынешнее число строк: исправленная строка требует снизить потолок, а
    файл без строк — снять его из перечня."""
    loose = {rel: (cap, len(_hits(ROOT / rel))) for rel, cap in PENDING.items() if len(_hits(ROOT / rel)) < cap}
    assert loose == {}, f"потолок выше нынешнего числа строк — снизь или сними: {loose}"


def test_the_pattern_sees_the_old_names():
    """Сторож самого сторожа: каждое имя прежней раскладки опознаётся, соседние имена новой — нет."""
    for old in ('yaml_get "$CONF_DIR/app.yaml" role', 'ENV_FILE="$ETC_DIR/env"', "AWG_BOT_CONF_DIR=x",
                "AWG_BOT_ENV=x", "validate_config", "python -c 'config.validate()'", "ADMIN_ID=1",
                "BOT_TOKEN=x", "setup_secrets", "pair_admin"):
        assert OLD_LAYOUT.search(old), old
    for new in ('AGENT_CONF="$ETC_DIR/agent"', 'BOT_CONF="$ETC_DIR/bot"', 'CORE_CONF="$ETC_DIR/core"',
                'yaml_get "$AGENT_CONF/network.yaml" interface', "AWG_BOT_ETC_DIR=x", 'BOT_ENV="$CORE_CONF/bot.env"'):
        assert not OLD_LAYOUT.search(new), new


def test_there_are_no_top_level_conf_templates():
    top = sorted(p.name for p in (ROOT / "conf").glob("*.yaml"))
    assert top == [], f"шаблоны прежней раскладки в conf/: {top}"
    assert sorted(p.name for p in (ROOT / "conf").iterdir() if p.is_dir()) == ["agent", "bot"]
