"""updates.py — часть пакета notices (см. __init__): итог self-update после
рестарта и список изменений под катом (его же рисует экран обновлений бота)."""

from __future__ import annotations

from awgbot.render import updates as _render
from awgbot.render.words import ver


# ── Обновления бота (self-update) ────────────────────────────────────────────
# Лимит сообщения Telegram — 4096 символов. Changelog кладём в сворачиваемую
# цитату; если тело релиза + шапка не влезают, режем тело по границе строки.
_TG_LIMIT = _render.TG_LIMIT
CHANGELOG_URL = _render.CHANGELOG_URL


def _repo() -> str:
    from awgbot.common import config
    return getattr(config, "UPDATES_REPO", "") or _render.REPO


def release_url(tag: str) -> str:
    """Страница релиза на GitHub — список изменений версии. Админ читает
    релиз, а не коммиты и диффы."""
    return _render.release_url(tag, _repo())


def changelog_link(tag: str = "") -> str:
    """Хвост обрезанного списка изменений — ссылка на страницу релиза; без
    тега — на журнал целиком."""
    return _render.changelog_link(tag, _repo() if tag else "")


def _changelog_block(body: str, header: str, tag: str = "") -> str:
    """<blockquote expandable> с телом релиза, усечённым под лимит Telegram
    (обрезали — честный хвост ссылкой на страницу релиза)."""
    return _render.changelog_block(body, header, tag, _repo() if tag else "")


def _ver(v: str) -> str:
    """Версия с буквой v: голое «2.4.2.8» Telegram принимает за IP-адрес и
    рисует ссылкой. Теги релизов уже с буквой — не удваиваем."""
    return ver(v)


def update_applied(tag: str, body: str) -> str:
    """Итог успешного self-update (после рестарта): остаётся в истории.
    Changelog установленной версии — под катом, как в уведомлении."""
    return _render.applied(tag, body, _repo() if tag else "")


def prev_data_dropped(version: str) -> str:
    """Снимок данных прежней версии убран по сроку (суточный такт уборки):
    возврата командой больше нет. `version` — чьи данные были в снимке;
    пусто — в снимке она не записана, строка идёт без неё."""
    return _render.prev_data_dropped(version)


def update_not_applied(tag: str, installed: str) -> str:
    return _render.not_applied(tag, installed)
