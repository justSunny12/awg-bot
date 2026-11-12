"""Прежний путь плана восстановления — тот же модуль, что `awgbot/agent/backups/plan.py`,
а не копия: импорт отсюда отдаёт его, и подмены атрибутов модуля доходят до кода.

Место плана (пути установки, ключи линков на диске, число администратора, профили
сверх него, «сейчас») ставится здесь: прежние вызовы без места — инструменты
терминала, слияние, тесты — получают прежние умолчания, читаемые в момент вызова."""
import sys

from awgbot.agent.backups import plan as _same


class _Site:
    def awg_dir(self):
        from awgbot.common import config
        return config.AWG_DIR

    def root_dir(self):
        from awgbot.domain.backup import meta
        return meta.ROOT_DIR

    def conf_dir(self):
        from awgbot.common import config
        return str(config.CONF_DIR)

    def db_path(self):
        from awgbot.common import config
        return str(config.DB_PATH)

    def now(self):
        from awgbot.util import timeutil
        return timeutil.now()

    def link_pubs(self, link_if, *, awg_dir, root_dir):
        from awgbot.domain.backup import meta
        return meta.link_pubs(link_if, awg_dir=awg_dir, root_dir=root_dir)

    def profiles_besides_admin(self, con):
        from awgbot.common import config
        from awgbot.infra.db import Database
        return Database.profiles_besides_tg(con, config.ADMIN_ID)


_same.SITE = _Site()
sys.modules[__name__] = _same
