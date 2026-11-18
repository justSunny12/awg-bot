"""roles.py — словарь роли бота и роль человека в чате (договорная часть; словари `MAIN`, `GATEWAY`, `GUEST` —
тело; слова роли — те же, что в выпуске 4.2).

Роль бота (по слову роли в привете агента: `server`, `gateway`, `guest`) — не роль человека (`HumanRole`, по
`access.whoami`). Словарь — данные, не поведение: законченные слова роли (хост в падежах, цена перезапуска, что
считается аварией, подписи кнопок монитора), ключи настроек, которые читает общий раздел (сами ключи объявляет
владелец настройки, пределы — `settings.rules`), состав корня «⚙️ Настроек» и главный экран — видами экранов
реестра (а не строками «модуль:функция»), переводчик колбэков роли (упакованные кнопки
в чатах обязаны работать). Есть ли раздел или кнопка — не флаг словаря, а `Agent.serves` операций экрана
(`Screen.needs`). Признак у словаря один — `updates_stale` (разосланные в чаты кнопки прежних «⬆️ Обновлений» бота шлюза).

Гостевой экземпляр отличается от бота сервера набором операций своего агента (`SERVED["guest"]`) и корнем
настроек из одного раздела «🛟 Резерв»; разосланная раньше кнопка раздела, которого у него нет,
отвечает словами гостевого экземпляра. Шлюз без бота — не роль бота: процесса бота нет вовсе.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final, Literal, Mapping, Protocol

RoleWord = Literal["server", "gateway", "guest"]
# роль человека в чате; `stranger` — актор без участника: ему бот молчит, кроме кода и `/start <код>`
HumanRole = Literal["admin", "peer_admin", "user", "holder", "stranger"]
HUMAN_ROLES: Final[tuple[HumanRole, ...]] = ("admin", "peer_admin", "user", "holder", "stranger")


class RoleCB(Protocol):
    """Переводчик между языком разделов (раздел, действие, ключ, значение) и колбэком роли: у сервера — прямой
    (`SetCB`), у шлюза — таблица разосланных имён (`GwCB`) и общее правило для остального."""

    def pack(self, sec: str, act: str = "open", key: str = "", val: str = "") -> str:
        ...

    def parse(self, data: str) -> tuple[str, str, str, str] | None:
        ...


@dataclass(frozen=True)
class Keys:
    """Какие ключи настроек читает общий раздел роли (объявляет их владелец: `health`, `gw.mon`)."""
    monitor_minutes: str
    outage: str
    outage_loud: str
    temp_alert: str                              # пусто — у роли порога температуры нет


@dataclass(frozen=True)
class BotRole:
    name: RoleWord                               # для журнала и выбора словаря; ветвлений по нему в разделах нет
    host: str                                    # «сервер» / «шлюз» в падежах — ниже
    host_gen: str
    host_loc: str
    awg_restart_cost: str
    awg_restart_cost_carrying: str
    bot_restart_cost: str
    svc_about: str
    svc_about_carrying: str
    awg_restart_fail_hint: str
    mail_alarms: str
    email_purpose: str
    email_forget_tail: str
    mon_outage: str
    mon_outage_button: str
    ssh_port_tail: str
    settings_root: tuple[str, ...]               # виды экранов реестра — корень «⚙️ Настроек» по порядку
    subsections: tuple[str, ...]
    root_labels: Mapping[str, str]
    main: str                                    # вид экрана главной роли
    keys: Keys
    updates_stale: bool = False
    cb: RoleCB | None = field(default=None, compare=False)


# поля, законно пустые у одной из ролей (сторож заполненности словарей их пропускает)
OPTIONAL: Final = frozenset({"keys.temp_alert", "ssh_port_tail", "subsections", "awg_restart_fail_hint"})


def of_role(word: str) -> BotRole:
    """Словарь роли бота по слову роли из привета агента; незнакомое слово — `ValueError` (бот не стартует с
    чужой сборкой агента — строка журнала и выход)."""
    ...


__all__ = ["BotRole", "HUMAN_ROLES", "HumanRole", "Keys", "OPTIONAL", "RoleCB", "RoleWord", "of_role"]
