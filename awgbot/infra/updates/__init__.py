"""Self-update из ПУБЛИЧНОГО GitHub-репо — прежний путь обновлений.

Выпуски на GitHub (модель «последний, с обязательными ступенями», метаданные
релиза, выбор цели роли, скачивание поставки и подписи) — в
`awgbot/agent/updates/github/`; её устройство описано там. Части `model`,
`meta`, `pick`, `github` этого пакета — те же объекты модулей, что `release`,
`meta`, `pick`, `fetch` агента, а не копии: подмены атрибутов модулей доходят
до тела. Соседей прежнего слоя (настройки установки, сеть «только IPv4», часы
показа) частям агента ставят при импорте их прежние пути.

Здесь же — install: установка и её служебные команды через службу хоста
(архив дескриптором, фиксация и откат набора, отметка жизни, перезапуск своей
службы).
Пакет переотдаёт имена частей: `from awgbot.infra import updates` работает
как раньше. Сетевые вызовы частей идут через пакет — подмена имени пакета
(`updates._request`, `updates.list_releases`) видна им всем.
"""
from __future__ import annotations

from awgbot.common import config

from .model import (
    UpdateError, Release, parse_version, version_at_least,
    _SEMVER_RE, _REQUIRES_RE, _AUDIENCE_RE, _ROLE_KEY, _ROLE_TAG, _GENERATION_RE)
from . import meta
from .meta import MetaError, META_ONLY_FROM
from .github import (
    _API, _TIMEOUT, _request, _digest_hex, list_releases, _strip_tag,
    download_asset, release_body)
from .install import apply, alive, commit, revert, revert_ready, prev_sweep, restart_service
from .pick import next_release, _is_release_build, pick_target, waiting_target, chain_need, skipped

__all__ = [
    "config", "UpdateError", "Release", "parse_version", "version_at_least",
    "_SEMVER_RE", "_REQUIRES_RE", "_AUDIENCE_RE", "_ROLE_KEY", "_ROLE_TAG", "_GENERATION_RE",
    "meta", "MetaError", "META_ONLY_FROM",
    "_API", "_TIMEOUT", "_request", "_digest_hex", "list_releases",
    "_strip_tag", "download_asset", "apply", "release_body",
    "alive", "commit", "revert", "revert_ready", "prev_sweep", "restart_service",
    "next_release", "_is_release_build", "pick_target", "waiting_target", "chain_need", "skipped"]
