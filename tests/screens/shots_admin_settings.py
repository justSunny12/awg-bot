"""Снимки админа: настройки — уведомления, сервер AWG, резолвер, SSH-доступ, подписки, сервис."""
from __future__ import annotations

from awgbot.bot.callbacks import CancelCB, SetCB

from tests.screens.base import NOW, Shot, in_zone
from tests.screens.shots_admin_common import _email_on, _fw, _iso, _people, _raise, _restarts, _tag


# кнопки «С/До» есть только при включённых тихих часах
_QUIET_ON = {"quiet_hours.quiet_hours_enabled": True}
_FW_ALLOW = {"allow": ["203.0.113.5", "198.51.100.0/24"], "raw_allow": ["203.0.113.5", "198.51.100.0/24"]}


def _srv(host: str = "vpn.example.org", dns: str = "10.8.1.1", **over):
    """«🖥 Сервер AWG» из настроек снимка; ядро AWG и поколение — константы
    (на хосте их читает modinfo), over — поверх (расхождение порта, переезд)."""
    def build(services):
        from awgbot.common import settings
        who = _people(services)
        d1, _, d2 = dns.partition(",")
        settings.set_value("app.network.server_host", host)
        settings.set_value("app.client_config.server_name", "AWG-SRV")
        settings.set_value("app.client_config.dns1", d1.strip())
        settings.set_value("app.client_config.dns2", (d2 or d1).strip())
        real = services.server_screen
        services.server_screen = lambda: {**real(), "kernel": "3.1.20260812", "generation": 1, **over}
        return who
    return build


_PHRASE = "DUMMY-passphrase-1234"


def _with_phrase(services):
    """Ключевая фраза задана: без неё у сервера AWG раздел — одна «🔐 Шифрование»."""
    who = _people(services)
    services.backup_set_passphrase(_PHRASE)
    return who


def _backup_files(services, mp):
    """«Сделать сейчас» в чат: модуль копий агента снимает копию настоящей операцией,
    подменён только сам архив — файл копии в каталоге копий прогона."""
    from awgbot.agent.backups import _events
    from awgbot.common import config
    who = _with_phrase(services)
    config.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    path = config.BACKUP_DIR / "awg-bot-backup-main-20260915_120000.tgz.enc"
    path.write_bytes(b"DUMMY")
    mp.setattr(_events, "make", lambda m: [str(path)])
    return who


def _backup_many(services, mp):
    """«Сделать сейчас» при 15 шлюзах с длинными именами, все не на связи:
    подпись файла не длиннее 1024 — остальное «и ещё N». Имя бота для ссылок
    подписи бот берёт у Bot API — макет отвечает тем же именем, что у раздела."""
    from tests.screens import harness
    from tests.screens.shots_admin_common import ADM
    who = _backup_files(services, mp)
    mp.setattr(harness, "BOT_USERNAME", "awg_test_bot")
    for slot in range(1, 16):
        dev = services.add_device(ADM, f"Шлюз-с-очень-длинным-именем-номер-{slot:02d}").device_id
        services.db.gateway_add(dev, "awglink" if slot == 1 else f"awglink{slot}", 8000 + slot,
                                f"10.99.{slot}.0/30", slot_id=slot)
        services.db.gateway_update(slot, label=f"дальняя площадка {slot:02d}")
        services.db.set_state(f"gwlink_seen_{slot}", "2026-10-12T09:00:00+03:00")
        services.db.set_state(f"gwkeep_{slot}", '{"v": 1, "at": "2026-10-12T08:40:00+03:00"}')
    services.bot_username = "awg_test_bot"
    return who


def _backup_gw(phrase: bool = True):
    """Два шлюза: у первого агент старше 3.4.0 (на связь выходил, копии
    настроек не шлёт), второй не на связи — его настройки в бэкапе на дату."""
    def build(services, mp):
        from tests.screens.shots_admin_common_gw import _slots
        who = _slots(2)(services, mp)
        if phrase:
            services.backup_set_passphrase(_PHRASE)
        services.db.set_state("gwlink_seen_1", _iso(NOW))
        services.db.set_state("gwlink_caps_1", "cfg1,own1")
        services.db.set_state("gwlink_seen_2", "2026-10-12T09:00:00+03:00")
        services.db.set_state("gwlink_caps_2", "cfg1,own1,keep1")
        services.db.set_state("gwkeep_2", '{"v": 1, "at": "2026-10-12T08:40:00+03:00"}')
        services.db.gateway_update(2, label="дача")
        return who
    return build


def _rekey_busy(services, mp):
    """Идёт смена ключей линка первого шлюза: копия ждёт её конца (кто держит копию —
    у модуля копий агента)."""
    from tests.screens.shots_admin_common_gw import _slots
    who = _slots(1)(services, mp)
    services.backup_set_passphrase(_PHRASE)
    from awgbot.agent.backups import _slots as bk_slots
    from awgbot.domain.services.backups import BackupBusy
    mp.setattr(bk_slots, "rekey_busy", lambda m: BackupBusy(1, services._gw_name(services.db.gateway(1)), False))
    return who


def _email_alias(services):
    """Почта подключена, письма с кодом — на алиас, а не на сам ящик."""
    from awgbot.common import settings
    who = _email_on(services)
    settings.set_value("email.resume_address", "codes@example.org")
    return who


SETTINGS = [
    # ── 1.6 настройки ───────────────────────────────────────────────────────
    Shot("adm.set.root", role="admin", press=[SetCB(sec="root")], data=_people, title="корень настроек"),
    Shot("adm.set.notify", role="admin", press=[SetCB(sec="notify")], data=_people, title="уведомления"),
    Shot("adm.set.notify.off", role="admin", press=[SetCB(sec="notify")], data=_people,
         conf={"quiet_hours.quiet_hours_enabled": False, "resource_alerts.enabled": False},
         title="уведомления: тихие часы и алерты выключены"),
    Shot("adm.set.notify.mail_off", role="admin",
         press=[SetCB(sec="notify", act="toggle", key="notifications.email_fallback")], data=_people,
         title="аварии на e-mail без ящика"),
    Shot("adm.set.notify.edit", role="admin",
         press=[SetCB(sec="notify", act="edit", key="quiet_hours.quiet_hours_start")], data=_people,
         conf=_QUIET_ON, title="начало тихих часов: приглашение"),
    Shot("adm.set.notify.edit.done", role="admin",
         press=[SetCB(sec="notify", act="edit", key="quiet_hours.quiet_hours_start")], text="22",
         data=_people, conf=_QUIET_ON, title="начало тихих часов: итог"),
    Shot("adm.set.notify.edit.cancel", role="admin",
         press=[SetCB(sec="notify", act="edit", key="quiet_hours.quiet_hours_start"),
                CancelCB(kind="set_notify")], data=_people, conf=_QUIET_ON, title="ввод: «✖️ Отмена» — раздел"),
    Shot("adm.set.ncl", role="admin", press=[SetCB(sec="ncl")], data=_people, title="события профилей"),
    Shot("adm.set.srv", role="admin", press=[SetCB(sec="srv")], data=_srv(), title="сервер AWG"),
    Shot("adm.set.srv.ip", role="admin", press=[SetCB(sec="srv")],
         data=_srv(host="203.0.113.10", dns="1.1.1.1, 8.8.8.8", kernel=""),
         title="сервер без домена, DNS публичный"),
    Shot("adm.set.srv.blocked", role="admin", press=[SetCB(sec="srv")],
         data=_srv(migration_blocked="переезд уже идёт", port=45871, port_conf=43125),
         title="сервер: порт расходится, переезд недоступен"),
    Shot("adm.set.srv.host", role="admin",
         press=[SetCB(sec="srv", act="edit", key="app.network.server_host")], data=_srv(),
         title="домен: приглашение"),
    Shot("adm.set.srv.host.done", role="admin",
         press=[SetCB(sec="srv", act="edit", key="app.network.server_host")], text="vpn2.example.org",
         data=_srv(), title="домен: итог"),
    Shot("adm.set.srv.dns", role="admin",
         press=[SetCB(sec="srv", act="edit", key="app.client_config.dns1")], data=_srv(),
         title="DNS: приглашение"),
    Shot("adm.set.srv.dns.done", role="admin",
         press=[SetCB(sec="srv", act="edit", key="app.client_config.dns1")], text="1.1.1.1, 8.8.8.8",
         data=_srv(), title="DNS: итог"),
    Shot("adm.set.dns", role="admin", press=[SetCB(sec="dns")], data=_srv(dns="1.1.1.1, 8.8.8.8"),
         title="свой DNS-резолвер"),
    Shot("adm.set.dns.later", role="admin", press=[SetCB(sec="dns", act="do", key="later")],
         data=_srv(dns="1.1.1.1, 1.0.0.1"),
         title="резолвер «📥 При переезде» — всплывашка и «🖥 Сервер AWG»"),
    Shot("adm.set.dns.never", role="admin", press=[SetCB(sec="dns", act="do", key="never")],
         data=_srv(dns="1.1.1.1, 1.0.0.1"),
         title="резолвер «☑️ Не нужно» — всплывашка и «🖥 Сервер AWG»"),
    Shot("adm.set.dns.now", role="admin", press=[SetCB(sec="dns", act="do", key="now")], data=_people,
         title="резолвер — переехать сейчас"),
    Shot("adm.set.mig_prep", role="admin", press=[SetCB(sec="mig_prep")], data=_people,
         title="смена порта или подсети"),
    Shot("adm.set.mig_prep.port", role="admin", press=[SetCB(sec="mig_prep", act="edit", key="port")],
         data=_people, title="свой порт: приглашение"),
    Shot("adm.set.mig_prep.port.done", role="admin", press=[SetCB(sec="mig_prep", act="edit", key="port")],
         text="51820", data=_people, title="свой порт: экран с портом"),
    Shot("adm.set.fw", role="admin", press=[SetCB(sec="fw")], data=_fw(), title="SSH-доступ: адресов нет"),
    Shot("adm.set.fw.allow", role="admin", press=[SetCB(sec="fw")], data=_fw(**_FW_ALLOW),
         title="SSH-доступ: адреса есть, фильтр выключен"),
    Shot("adm.set.fw.on", role="admin", press=[SetCB(sec="fw")],
         data=_fw(enabled=True, present=True, **_FW_ALLOW), title="SSH-доступ: фильтр включён"),
    Shot("adm.set.fw.add", role="admin", press=[SetCB(sec="fw", act="edit", key="app.firewall.ssh_allow")],
         data=_fw(), title="адрес: приглашение"),
    Shot("adm.set.fw.add.done", role="admin",
         press=[SetCB(sec="fw", act="edit", key="app.firewall.ssh_allow")], text="203.0.113.5",
         data=_fw(), title="адрес добавлен"),
    Shot("adm.set.fw.del", role="admin",
         press=[SetCB(sec="fw", act="do", key="del", val=f"0.{_tag('203.0.113.5')}")],
         data=_fw(**_FW_ALLOW), title="адрес убран"),
    Shot("adm.set.fw.on.do", role="admin", press=[SetCB(sec="fw", act="do", key="on")],
         data=_fw(**_FW_ALLOW), title="фильтр включён"),
    Shot("adm.set.fw.port", role="admin", press=[SetCB(sec="fw", act="edit", key="port")], data=_fw(),
         title="порт SSH: приглашение"),
    Shot("adm.set.fw.port.owner", role="admin", press=[SetCB(sec="fw", act="edit", key="port")],
         data=_fw(owner="generator", owner_where="/etc/ssh/sshd_config.d/50-cloud-init.conf",
                  owner_detail="# generated by cloud-init, do not edit",
                  owner_files=["/etc/ssh/sshd_config.d/50-cloud-init.conf"]),
         title="порт SSH: конфигом владеет другая программа"),
    Shot("adm.set.fw.port.same", role="admin", press=[SetCB(sec="fw", act="edit", key="port")], text="22",
         data=_fw(), title="порт SSH: тот же"),
    Shot("adm.set.fw.port.busy", role="admin", press=[SetCB(sec="fw", act="edit", key="port")], text="8080",
         data=_fw(), title="порт SSH: занят"),
    Shot("adm.set.fw.port.done", role="admin", press=[SetCB(sec="fw", act="edit", key="port")], text="2222",
         data=_fw(), title="порт SSH: изменён"),
    Shot("adm.set.fw.port.retry", role="admin", press=[SetCB(sec="fw", act="do", key="port_retry")],
         data=_fw(), title="финишер: другой порт"),
    Shot("adm.set.email", role="admin", press=[SetCB(sec="email")], data=_people, title="e-mail: не подключён"),
    Shot("adm.set.email.on", role="admin", press=[SetCB(sec="email")], data=_email_on,
         title="e-mail: подключён"),
    Shot("adm.set.email.setup", role="admin", press=[SetCB(sec="email", act="do", key="setup")],
         data=_people, title="мастер почты: адрес"),
    Shot("adm.set.email.setup.known", role="admin", press=[SetCB(sec="email", act="do", key="setup")],
         text="admin@gmail.com", data=_people, title="мастер почты: известный провайдер — пароль"),
    Shot("adm.set.email.setup.unknown", role="admin", press=[SetCB(sec="email", act="do", key="setup")],
         text="admin@example.org", data=_people, title="мастер почты: свой сервер — IMAP"),
    Shot("adm.set.email.change", role="admin", press=[SetCB(sec="email", act="do", key="setup")],
         data=_email_on, title="сменить ящик: адрес"),
    Shot("adm.set.email.check", role="admin", press=[SetCB(sec="email", act="do", key="check")],
         data=_email_on, title="проверка соединения"),
    Shot("adm.set.email.test", role="admin", press=[SetCB(sec="email", act="do", key="test")],
         data=_email_on, title="тестовое письмо"),
    Shot("adm.set.email.forget", role="admin", press=[SetCB(sec="email", act="do", key="forget")],
         data=_email_on, title="отключить почту?"),
    Shot("adm.set.email.forget.yes", role="admin", press=[SetCB(sec="email", act="do", key="forget!")],
         data=_email_on, title="почта отключена"),
    Shot("adm.set.email.resume_addr", role="admin",
         press=[SetCB(sec="email", act="edit", key="email.resume_address")], data=_email_on,
         title="адрес для кода: приглашение"),
    Shot("adm.set.email.resume_addr.done", role="admin",
         press=[SetCB(sec="email", act="edit", key="email.resume_address")], text="codes@example.org",
         data=_email_on, title="адрес для кода: итог"),
    Shot("adm.set.email.resume_addr.self", role="admin",
         press=[SetCB(sec="email", act="edit", key="email.resume_address"),
                SetCB(sec="email", act="do", key="resume_self")],
         data=_email_alias,
         title="адрес для кода: кнопка «Сам ящик» — алиас снят"),
    Shot("adm.set.email.resume_addr.self.same", role="admin",
         press=[SetCB(sec="email", act="edit", key="email.resume_address"),
                SetCB(sec="email", act="do", key="resume_self")],
         data=_email_on, title="адрес для кода: «Сам ящик», когда код и так идёт на ящик"),
    Shot("adm.set.subs", role="admin", press=[SetCB(sec="subs")], data=_people, title="подписки"),
    Shot("adm.set.subs.edit", role="admin", press=[SetCB(sec="subs", act="edit", key="grace.grace_days")],
         data=_people, title="отсрочка: приглашение"),
    Shot("adm.set.subs.edit.done", role="admin",
         press=[SetCB(sec="subs", act="edit", key="grace.grace_days")], text="7", data=_people,
         title="отсрочка: итог"),
    Shot("adm.set.subs.bonus_off", role="admin", press=[SetCB(sec="subs")], data=_people,
         conf={"limits.traffic_bonus_gb": 0}, title="подписки: бонус выключен"),
    Shot("adm.set.subs.bonus_pct", role="admin", press=[SetCB(sec="subs")], data=_people,
         conf={"limits.traffic_bonus_gb": "10%"}, title="подписки: бонус 10% лимита"),
    Shot("adm.set.subs.bonus_pct_cap", role="admin", press=[SetCB(sec="subs")], data=_people,
         conf={"limits.traffic_bonus_gb": "10% 50"}, title="подписки: бонус 10% лимита, не более 50 ГБ"),
    Shot("adm.set.subs.bonus", role="admin",
         press=[SetCB(sec="subs", act="edit", key="limits.traffic_bonus_gb")], data=_people,
         title="бонус при исчерпании: приглашение"),
    Shot("adm.set.subs.bonus.bad", role="admin",
         press=[SetCB(sec="subs", act="edit", key="limits.traffic_bonus_gb")], text="10 ГБ", data=_people,
         title="бонус при исчерпании: непонятный ввод — переспрос"),
    Shot("adm.set.subs.bonus.done", role="admin",
         press=[SetCB(sec="subs", act="edit", key="limits.traffic_bonus_gb")], text="10% 50", data=_people,
         title="бонус при исчерпании: итог"),
    Shot("adm.set.mon", role="admin", press=[SetCB(sec="mon")], data=_people, title="мониторинг"),
    Shot("adm.set.mon.edit.done", role="admin",
         press=[SetCB(sec="mon", act="edit", key="app.scheduler.monitor_minutes")], text="5", data=_people,
         title="частота опроса: итог"),
    Shot("adm.set.backup", role="admin", press=[SetCB(sec="backup")], data=_people,
         title="бэкапы: фразы нет — только «🔐 Шифрование» (ключи устройств)"),
    Shot("adm.set.backup.nokey_gw", role="admin", press=[SetCB(sec="backup")], data=_backup_gw(phrase=False),
         title="бэкапы: фразы нет, шлюзы есть (ключи линков)"),
    Shot("adm.set.backup.phrase", role="admin", press=[SetCB(sec="backup")], data=_with_phrase,
         title="бэкапы: фраза задана"),
    Shot("adm.set.backup.gw", role="admin", press=[SetCB(sec="backup")], data=_backup_gw(),
         title="бэкапы со шлюзами: агент старше 3.4.0, шлюз не на связи"),
    Shot("adm.set.backup.off", role="admin", press=[SetCB(sec="backup")], data=_with_phrase,
         conf={"app.scheduler.backup_enabled": False}, title="бэкапы выключены"),
    Shot("adm.set.backup.email", role="admin", press=[SetCB(sec="backup")], data=_with_phrase,
         conf={"app.scheduler.backup_channel": "email"}, title="бэкапы на e-mail"),
    Shot("adm.set.backup.channel", role="admin",
         press=[SetCB(sec="backup", act="cycle", key="app.scheduler.backup_channel")], data=_with_phrase,
         title="канал на e-mail без ящика"),
    Shot("adm.set.backup.when", role="admin", press=[SetCB(sec="backup", act="edit", key="backup_when")],
         data=_with_phrase, title="день и час: приглашение"),
    Shot("adm.set.backup.when.done", role="admin",
         press=[SetCB(sec="backup", act="edit", key="backup_when")], text="5 3", data=_with_phrase,
         title="день и час: итог"),
    Shot("adm.set.backup.now", role="admin", press=[SetCB(sec="backup", act="do", key="now")],
         data=_backup_files, title="копия сейчас — файлом в чат"),
    Shot("adm.set.backup.now.many", role="admin", press=[SetCB(sec="backup", act="do", key="now")],
         data=_backup_many, title="копия сейчас при 15 шлюзах не на связи — подпись не длиннее 1024"),
    Shot("adm.set.backup.now.rekey", role="admin", press=[SetCB(sec="backup", act="do", key="now")],
         data=_rekey_busy, title="копия сейчас во время смены ключей линка"),
    Shot("adm.set.backup.enc", role="admin", press=[SetCB(sec="backup", act="do", key="enc")], data=_people,
         title="шифрование"),
    Shot("adm.set.backup.enc_set", role="admin", press=[SetCB(sec="backup", act="do", key="enc_set")],
         data=_people, title="фраза: первый ввод"),
    Shot("adm.set.backup.enc_set.first", role="admin", press=[SetCB(sec="backup", act="do", key="enc_set")],
         text="DUMMY-passphrase-1234", data=_people, title="фраза: повтор"),
    Shot("adm.set.svc", role="admin", press=[SetCB(sec="svc")], data=_people, title="сервис"),
    Shot("adm.set.svc.zone_conf", role="admin", press=[SetCB(sec="svc")],
         data=in_zone(_people, "Europe/Moscow", source="conf", host="Europe/London"),
         title="сервис: пояс задан ключом timezone и отличается от пояса сервера"),
    Shot("adm.set.svc.zone_bad", role="admin", press=[SetCB(sec="svc")],
         data=in_zone(_people, "Europe/London", source="conf_bad", bad="Europe/Moskva"),
         title="сервис: ключ timezone не распознан — открытая строка ⚠️, пояс сервера"),
    Shot("adm.set.svc.awg", role="admin", press=[SetCB(sec="svc", act="do", key="awg")], data=_restarts,
         title="перезапустить AWG?"),
    Shot("adm.set.svc.awg.yes", role="admin", press=[SetCB(sec="svc", act="do", key="awg!")],
         data=_restarts, title="AWG перезапущен"),
    Shot("adm.set.svc.bot", role="admin", press=[SetCB(sec="svc", act="do", key="bot")], data=_restarts,
         title="перезапустить бота?"),
    Shot("adm.set.svc.bot.yes", role="admin", press=[SetCB(sec="svc", act="do", key="bot!")],
         data=_restarts, title="бот перезапускается"),
]


# ── шаг 5: настройки — ветки из e2e ─────────────────────────────────────────
BRANCHES = [
    Shot("adm.set.notify.quiet", role="admin", press=[SetCB(sec="notify")], data=_people,
         conf={"quiet_hours.quiet_hours_enabled": True, "quiet_hours.quiet_hours_start": 22,
               "quiet_hours.quiet_hours_end": 6, "resource_alerts.thresholds_percent.cpu": 90},
         title="уведомления: тихие часы включены — границы в тексте и «С»/«До», свой порог CPU"),
    Shot("adm.set.mig_prep.port.bad", role="admin", press=[SetCB(sec="mig_prep", act="edit", key="port")],
         text="abc", data=_people, title="свой порт: буквы — не порт"),
]


def _trial_end(outcome: str, ended_by: str | None = None):
    """Итог проверки входа №3 ответом модуля фильтра: включение фильтра с двумя адресами, начата из
    терминала; `ended_by` — канал того, кто её снял."""
    from awgbot.agent.firewall.model import By, TrialEnd
    return TrialEnd(id=3, outcome=outcome, kind="on", allow=list(_FW_ALLOW["raw_allow"]), was=None, now=None,
                    by=By(channel="terminal", user="admin"),
                    ended_by=By(channel=ended_by, user="") if ended_by else None, msg=0, told=False,
                    until=_iso(NOW))


def _trial_rollback(outcome: str):
    """Ответ модуля фильтра на «Откатить сейчас» под сообщением проверки №3: откат этим нажатием
    (итог ещё не сообщался) или её прежний итог — тексты настоящие."""
    from awgbot.agent.firewall.model import RolledBack
    rolled = outcome == "rolled"
    end = _trial_end(outcome, "chat" if rolled else None)          # откат — этим нажатием кнопки
    return {"firewall.rollback": lambda trial=0, user="": RolledBack(end=end, fresh=rolled)}


def _trial_confirm(outcome: str):
    """Ответ модуля фильтра на «✅ Подтвердить» под сообщением той же проверки №3 (она идёт)."""
    from awgbot.agent.firewall.model import By, Trial
    trial = Trial(id=3, kind="on", allow=list(_FW_ALLOW["raw_allow"]), was=None, seconds=180, until=_iso(NOW),
                  by=By(channel="terminal", user="admin"), msg=0)
    return {"firewall.trial": lambda: trial, "firewall.last": lambda: None,
            "firewall.confirm": lambda trial=0: _trial_end(outcome)}


def _refuse_entry(entry: str):
    """Отказ модуля фильтра: запись не адрес, не подсеть и не имя."""
    def boom(*_a, **_k):
        from awgbot.proto.errors import ApiError
        raise ApiError("failed", {"why": "entry", "entry": entry})
    return boom


def _core_refuses(op: str, code: str, detail: str):
    """Отказ службы хоста в ответе модуля фильтра: её операция, вид отказа и её слова."""
    def boom(*_a, **_k):
        from awgbot.proto.errors import ApiError
        raise ApiError("unavailable", {"via": "core", "op": op, "code": code, "why": "", "detail": detail})
    return boom


def _fw_with(extra: dict | None = None, agent: dict | None = None, **over):
    """SSH-доступ (_FwHost) с подменами сверх него: extra — {метод сервиса:
    функция} (ответы CLI-таймера, отказы nft), agent — {«модуль.операция»
    агента: функция} (ответы и отказы порта sshd)."""
    def build(services):
        who = _fw(**over)(services)
        for k, v in (extra or {}).items():
            setattr(services, k, v)
        for op, v in (agent or {}).items():
            module, _, name = op.rpartition(".")
            setattr(getattr(services.agent, module), name, v)
        return who
    return build


def _refuse(why: str, detail: str):
    """Отказ модуля агента кодом `failed{why}` со словами `detail`."""
    def boom(*_a, **_k):
        from awgbot.proto.errors import ApiError
        raise ApiError("failed", {"why": why, "detail": detail})
    return boom


_DNS_PUBLIC = {"mode": "public", "dns1": "1.1.1.1", "dns2": "1.0.0.1", "target": "10.8.1.1"}


def _dns_blocked_by(reason: str):
    """Свой резолвер не решён, переезд сейчас невозможен: reason — ответ
    migration_blocked_reason (идёт другой переезд или второй интерфейс уже
    поднят, а переезд не начат)."""
    def build(services):
        who = _srv(dns="1.1.1.1, 1.0.0.1")(services)
        services.private_dns_info = lambda: {**_DNS_PUBLIC, "decision": ""}
        services.migration_blocked_reason = lambda: reason
        return who
    return build


_dns_blocked = _dns_blocked_by("переезд уже идёт")


def _mig_prepare(ok: bool):
    """Подготовка переезда: второй интерфейс поднят (awg1, порт 443) или
    отказ хоста; перезапуск бота — только по кнопке, здесь не зовётся."""
    def build(services):
        who = _people(services)
        services.migration_prepare = ((lambda port=None: {"iface": "awg1", "subnet": "10.9.1.0/24",
                                                          "port": str(port or 443)})
                                      if ok else _raise("runtime", "порт 443 занят"))
        services.restart_bot = _raise("runtime", "перезапуск без кнопки")
        return who
    return build


_PORT = [("press", SetCB(sec="fw", act="edit", key="port"))]


SSH = [
    Shot("adm.set.fw.on.empty", role="admin", press=[SetCB(sec="fw")], data=_fw(enabled=True, present=True),
         title="SSH-доступ: фильтр включён, адресов нет — выключить можно"),
    Shot("adm.set.fw.confirm", role="admin", press=[SetCB(sec="fw", act="do", key="confirm", val="3")],
         data=_fw_with(agent=_trial_confirm("confirmed"), enabled=True, present=True,
                       trial=120, **_FW_ALLOW),
         title="«✅ Подтвердить» под сообщением проверки входа: итог новым сообщением, проверка убрана"),
    Shot("adm.set.fw.confirm.expired", role="admin", press=[SetCB(sec="fw", act="do", key="confirm", val="3")],
         data=_fw_with(agent=_trial_confirm("expired"), enabled=False, present=True,
                       **_FW_ALLOW),
         title="«✅ Подтвердить» после срока: изменения не применены"),
    Shot("adm.set.fw.rollback", role="admin", press=[SetCB(sec="fw", act="do", key="rollback", val="3")],
         data=_fw_with(agent=_trial_rollback("rolled"), enabled=False, present=True,
                       trial=120, **_FW_ALLOW),
         title="«Откатить сейчас» под сообщением проверки входа: итог новым сообщением, проверка убрана"),
    Shot("adm.set.fw.rollback.late", role="admin", press=[SetCB(sec="fw", act="do", key="rollback", val="3")],
         data=_fw_with(agent=_trial_rollback("confirmed"), enabled=True, present=True,
                       **_FW_ALLOW),
         title="«Откатить сейчас» после подтверждения: ничего не откатывается, сообщение — итогом"),
    Shot("adm.set.fw.rollback.old", role="admin", press=[SetCB(sec="fw", act="do", key="rollback")],
         data=_fw_with({}, enabled=False, present=True, trial=120, **_FW_ALLOW),
         title="«Откатить сейчас» без номера проверки (сообщение прежнего выпуска): только «Скрыть», ничего не откатывается"),
    Shot("adm.set.fw.add.bad", role="admin",
         press=[SetCB(sec="fw", act="edit", key="app.firewall.ssh_allow")], text="мусор",
         data=_fw_with(agent={"firewall.allow_add": _refuse_entry("мусор")}),
         title="адрес: не адрес — отказ, ввод открыт"),
    Shot("adm.set.fw.del.stale", role="admin", press=[SetCB(sec="fw", act="do", key="del", val="5")],
         data=_fw(**_FW_ALLOW), title="убрать адрес: список изменился — номер вне списка"),
    Shot("adm.set.fw.unknown", role="admin", press=[SetCB(sec="fw", act="do", key="чего-то-нет")],
         data=_fw(), title="неизвестное действие раздела — кнопка устарела"),
    Shot("adm.set.fw.on.fail", role="admin", press=[SetCB(sec="fw", act="do", key="on")],
         data=_fw_with(agent={"firewall.enable": _core_refuses("host_put", "failed", "nft: Operation not permitted")},
                       **_FW_ALLOW),
         title="включить фильтр: служба хоста таблицу не поставила — её словами, раздел перерисован"),
    Shot("adm.set.fw.owner", role="admin", press=[SetCB(sec="fw")],
         data=_fw(owner="generator", owner_detail="managed by ansible", owner_files=["/etc/ssh/sshd_config"]),
         title="SSH-доступ: конфигом sshd владеет другой процесс"),
    Shot("adm.set.fw.drift", role="admin", press=[SetCB(sec="fw")],
         data=_fw(enabled=True, present=True, listening=2222, drift=True, **_FW_ALLOW),
         title="SSH-доступ: sshd слушает не тот порт, что держит фильтр"),
    Shot("adm.set.fw.drift.off", role="admin", press=[SetCB(sec="fw")], data=_fw(listening=2222, drift=True),
         title="SSH-доступ: фильтр выключен, sshd слушает не тот порт, что в настройках"),
    Shot("adm.set.fw.firewalld", role="admin", press=[SetCB(sec="fw")], data=_fw(firewalld=True),
         title="SSH-доступ: firewalld активен"),
    Shot("adm.set.fw.port.busy.unknown", role="admin", steps=_PORT + [("text", "8443")],
         data=_fw_with(agent={"sshaccess.port_busy": lambda port: "?"}),
         title="порт SSH занят, имя процесса не видно"),
    Shot("adm.set.fw.port.range", role="admin", steps=_PORT + [("text", "70000")], data=_fw(),
         title="порт SSH вне 1–65535 — переспрос"),
    Shot("adm.set.fw.port.refused", role="admin", steps=_PORT + [("text", "2222")],
         data=_fw_with(agent={"sshaccess.port_change": _refuse("sshd", "sshd -t: Bad configuration option")}),
         title="порт SSH: sshd отказал — первой строкой раздела"),
    Shot("adm.set.fw.port.back", role="admin", press=[SetCB(sec="fw", act="do", key="port_back")],
         data=_fw(), title="финишер порта: «Назад» — раздел"),
    Shot("adm.set.srv.pending", role="admin", press=[SetCB(sec="srv")],
         data=_srv(dns="1.1.1.1, 1.0.0.1", private_dns={**_DNS_PUBLIC, "decision": "pending"}),
         title="сервер: DNS публичный, при переезде станет свой"),
    Shot("adm.set.dns.blocked", role="admin", press=[SetCB(sec="dns")], data=_dns_blocked,
         title="свой резолвер при невозможном переезде — без «Переехать сейчас», причина строкой"),
    Shot("adm.set.dns.now.blocked", role="admin", press=[SetCB(sec="dns", act="do", key="now")],
         data=_dns_blocked, title="«Переехать сейчас», когда идёт переезд — объяснение"),
    Shot("adm.set.dns.prepared", role="admin", press=[SetCB(sec="dns")],
         data=_dns_blocked_by("второй интерфейс уже поднят — начни переезд в «🔧 Сервис» или отмени его"),
         title="свой резолвер: интерфейс поднят, переезд не начат — настоящая причина"),
    Shot("adm.set.mig_prep.go", role="admin", press=[SetCB(sec="mig_prep", act="do", key="go", val="443")],
         data=_mig_prepare(True), title="подготовка переезда: интерфейс поднят, перезапуск по кнопке"),
    Shot("adm.set.mig_prep.go.fail", role="admin", press=[SetCB(sec="mig_prep", act="do", key="go")],
         data=_mig_prepare(False), title="подготовка переезда: отказ — ничего не тронуто"),
]
