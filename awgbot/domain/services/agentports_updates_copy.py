"""
agentports_updates_copy.py — порты перехода на выпуск копии (модуль обновлений агента)
над прежним слоем.

План и скачивание — функциями прежнего пути `domain/fleet/restore.py`, набор после
восстановления — прежним методом `services`; всё по имени в момент вызова: тесты
подменяют `github.list_releases`, `github.download_asset`, `awglock.generation`,
`config.*` и методы на экземпляре, и подмена доходит до модуля. План — с тем же
кэшем метаданных проверки обновлений и тем же признаком «установка из выпуска»,
что у осмотра копии в чате. Архив или подпись не записались в каталог резервных
копий (или подпись рядом не читается) — тот же отказ «не скачался», что у сети и
sha256: копия не восстановится этим выпуском; ошибка ОС — строкой журнала.
"""
from __future__ import annotations

import logging

from awgbot.agent.updates.copyrel.ops import Ports, Refused
from awgbot.agent.updates.model import FETCH_FAILED, GITHUB_DOWN
from awgbot.common import config

# журнал — тот же, что у прежнего пути скачивания выпуска копии (domain/fleet/restore.py)
log = logging.getLogger("awgbot.domain.fleet.restore")


class _Restore:
    def __init__(self, services) -> None:
        self._s = services

    def plan(self, version, digest):
        from awgbot.domain.backup import meta
        from awgbot.domain.fleet import restore as fleet_restore
        cache = self._s._update_meta_cache() if hasattr(self._s, "_update_meta_cache") else None
        return fleet_restore.plan_release_why({"version": version, "digest": digest}, meta_cache=cache,
                                              installed_release=bool(meta.installed_digest(self._s.db)))

    def fetch(self, release, version):
        from awgbot.domain.fleet import restore as fleet_restore
        from awgbot.agent.updates.github.release import UpdateError
        try:
            return fleet_restore.fetch_release({"release": release, "version": version})
        except UpdateError:
            # прежний путь отказывает двумя случаями: выпуска в плане нет — и архив не скачался
            raise Refused(GITHUB_DOWN if release is None else FETCH_FAILED) from None
        except OSError as e:
            log.warning("выпуск копии %s не записан: %s", version, e)
            raise Refused(FETCH_FAILED) from None

    def sig(self, path):
        from awgbot.domain.fleet import restore as fleet_restore
        try:
            with open(path + fleet_restore.SIG_SUFFIX, "rb") as f:
                return f.read()
        except FileNotFoundError:
            return b""
        except OSError as e:
            log.warning("подпись выпуска копии не прочитана: %s", e)
            raise Refused(FETCH_FAILED) from None

    def guest(self) -> bool:
        return bool(config.GUEST)

    def after_restore(self, version) -> None:
        self._s.fleet_after_restore(version)


def ports(services) -> Ports:
    return Ports(restore=_Restore(services))
