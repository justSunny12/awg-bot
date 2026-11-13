"""serve.py — сокет агента: договоры модулей для команд терминала и для бота.

Команда терминала (`awg-bot call`, `admin`, `apikey`, на шлюзе `ask` и
`repair`) не открывает базу сама: второй писатель при живой службе обошёл бы её замки и
кэши. Она зовёт операцию модуля по локальному сокету, и исполняет её тот же
процесс, что и вызовы прежнего слоя, — теми же объектами модулей.

Кто вправе. Сокет лежит в каталоге, доступном только root (`0700`), файл —
`0600`; класс клиента один — `cli`, его получает процесс с uid 0 (кого назвало
ядро, `SO_PEERCRED`), остальным соединение закрывается до привета. Актор у
класса тоже один — `cli:root`. Права актора на операцию и на её цель проверяет
модуль прав по своей политике: операция без записи политики закрыта, операции
«модуль — модулю» с провода не зовутся никем. Там же ограждение: на сервере,
лишённом кворума, действие вне перечня политики не исполняется, какой бы класс
его ни звал, — отказ приходит раньше тела.

Что вокруг вызова — хуки ядра: действие пишется в журнал действий (успехом или
отказом, с целью из политики), повтор действия под тем же ключом отдаёт прежний
исход и после перезапуска службы (исходы — в базе), пачка чтений идёт одной
читающей транзакцией.

Гостевой экземпляр сокета не поднимает: его терминала нет.

Бот — второй класс вызывающего, `bot`: актор у него только аккаунт чата
(`ACTORS`), действия ему открываются своим перечнем, чтения — те же, что
терминалу. Пока бот живёт в процессе агента, он зовёт тот же диспетчер в
процессе (`inproc`): права актора, журнал действий, повтор под ключом и пачка
чтений — те же хуки, что у сокета, меняется только транспорт.

Модулю, вокруг действий которого прежний слой ещё делает своё, сборка сокета
может дать исполнителя для терминала: тот же договор, ответы модуля и то, что
вокруг (фильтру входа — сообщения в чат о пробе входа); только тогда действия
этого модуля открыты терминалу.

На шлюзе сокет тот же и с теми же правилами — путь, класс, актор, журнал,
повтор под ключом. Модули на нём — идентичность, права и договор шлюза
(вопросы канала конфигурации, ответ на них, восстановление обвязки,
здоровье), очередь событий и настройки установки; какие модули и действия открыты, решает сборка:
агент сервера или агент шлюза.
"""
from __future__ import annotations

import logging
import os
import stat
from typing import Final, Iterable, Mapping

from awgbot.agent.access import api as access_api
from awgbot.agent.backups import api as backups_api
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.configs import api as configs_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.gw import api as gw_api
from awgbot.agent.gwserver import GwAgent
from awgbot.agent.health import api as health_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.idem import DbIdem
from awgbot.agent.migration import api as migration_api
from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.peers import api as peers_api
from awgbot.agent.reserve import api as reserve_api
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.routing import api as routing_api
from awgbot.agent.server import Agent
from awgbot.agent.settings import api as settings_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.sshaccess import api as sshaccess_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.updates import api as updates_api
from awgbot.agent.users import api as users_api
from awgbot.common import callers
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.hello import Greeter
from awgbot.proto.ops import kind_of, ops_of
from awgbot.proto.transport.fds import Cred
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.transport.local import UnixServer

log = logging.getLogger("awgbot.agent")

SOCK: Final = "/run/awg-agent/agent.sock"
PART: Final = "agent"
CLASSES: Final = frozenset({"cli", "bot"})
PRIMARY: Final = CLASSES                         # чтения открыты обоим классам: права на них — политика модуля прав
PARTS: Final = {"cli": frozenset({"cli"}), "bot": frozenset({"bot"})}
ACTORS: Final = {"cli": ("cli:root",), "bot": ("telegram:",)}
# потоков исполнителя: терминал — человек, а не поток запросов; бот — чаты всех пользователей разом
SHARES: Final = {"cli": 2, "bot": 8}
DIR_MODE: Final = 0o700
SOCK_MODE: Final = 0o600

# Действия, открытые терминалу. Чтения открыты все (права — политика модуля прав). Действие же,
# позванное с провода, исполняет только модуль: доводку, которую вокруг него пока делает прежний
# слой (уведомления, пересборка таблицы, записи соседних модулей), оно пропустило бы. Поэтому
# действие попадает сюда, когда его тело полно само; остальные с провода закрыты.
# Подтверждение показа ждущих событий (`notify.eventq.ack`) — тоже: тело — подтверждение очереди тем же
# путём, что у бота, с действием «после доставки» в той же транзакции.
ACTS: Final = frozenset({"identity.admin_code", "identity.apikey_issue", "identity.apikey_revoke",
                         "notify.eventq.ack"})
# На шлюзе к ним — ответ на вопрос канала и восстановление обвязки: тела полны сами, ответ серверу
# уходит из модуля тем же путём, что ответ из чата бота шлюза
GW_ACTS: Final = ACTS | frozenset({"gw.answer", "gw.repair"})
NOBODY: Final[frozenset[str]] = frozenset()
# Действия модуля, которому сборка сокета дала исполнителя для терминала (`terminal`): доводку вокруг
# действия делает он. У фильтра входа это сообщения в чат о пробе — начало с кнопками и итог, который
# получил терминал. Без такого исполнителя эти действия с провода закрыты, как прочие.
TERMINAL_ACTS: Final[Mapping[str, frozenset[str]]] = {
    "firewall": frozenset({"firewall.sync", "firewall.disable", "firewall.allow_add", "firewall.allow_remove",
                           "firewall.trial_start", "firewall.confirm", "firewall.rollback", "firewall.open_ports_put"}),
}
# Действия, открытые боту, — по тому же правилу, что терминалу: тело действия полно само, у прежней
# обёртки вокруг него были только слова отказа (они у бота). По областям:
# - шлюз: ответ на вопрос канала и восстановление обвязки зовут и чат бота шлюза, и терминал шлюза —
#   ответ серверу модуль шлёт сам (модуля шлюза в сборке сервера нет — там они не появляются);
#   экраны бота шлюза: порт SSH, адреса и фильтр снаружи (замок, перевыставление обвязки и откат файла —
#   в теле), свои списки (счётчики в снимке панели — в теле; сверка и отправка серверу — отдельным
#   действием, в прежнем порядке экрана), перезапуск AWG;
# - настройки: проверку по таблице допустимого и реакции на изменившиеся ключи делает сам модуль
#   настроек (у сервера и у шлюза);
# - идентичность: имя аккаунта чата на привязке бот пишет на входе — одна строка привязки; код
#   (приглашение, передача устройства, код администратора) предъявляет любой аккаунт чата — сведение
#   после записи (наборы доступа через шлюзы, файл окружения) делают достройщики сборки;
# - устройства: имя, код передачи и его перевыпуск, предел трафика устройства (правило «не выше
#   предела профиля» — в теле), новое устройство (SSH к хосту и записи резолвера для устройства
#   администратора делает само тело портом сборки; конфиг бот читает отдельно; место под него и слово
#   владельцу о месте — в теле), устройство для передачи (имя, предел и код — одной операцией, отказ
#   шага убирает заведённое — в теле); перенос и снятие (что сказать сторонам и кто снял — в теле, по актору);
# - блокировки: своя и чужая ручная причина устройства (слова сторонам — в теле);
# - подписка: отсрочка, приостановка и её снятие (держателям — в теле); профили: новое приглашение,
#   число мест;
# - почта установки: проверка записанного ящика, тестовое письмо, отключение; порт входа SSH;
# - переезд профилей: включение, отмена, завершение, имя интерфейса, ставшего основным.
# - резервные копии: ключевая фраза; восстановление отложенной копии — подготовка (выпуск копии, файл на
#   месте восстановления), запуск службой хоста, отказ от отложенной копии; копия кнопкой, её письмо
#   (подпись прежними словами портом, отметка события — в теле) и доставка в чат (отметка события);
#   осмотр присланного файла (отложить под отпечатком — в теле).
# Действие с доводкой вокруг (уведомления людям, второй модуль) сюда не идёт, пока доводка не в теле.
# прежнего слоя не было, кроме слов отказа (они у бота). Перезапуск своей службы из «🔧 Сервис» и
# сообщение «бот перезапускается», которое подменит новый процесс, — одна запись и приказ службе хоста.
# Набор обновлений: проверка выпусков перед ходом, заглушка уведомлений, начало хода, повтор хода и
# догона шлюза, номер живого сообщения хода — записи модуля; шаги хода делает такт набора, его бот
# зовёт после кнопки отдельно.
# - переезд профилей: включение, отмена, завершение, имя интерфейса, ставшего основным;
# - доступ через шлюзы: переключатели устройств субъекта одной сверкой, личный список адресов (сверка
#   наборов и досев — в телах); разрешение профилям (события адресатам — в теле, `notify`), замер
#   шлюза при включении, обновление списков сейчас, развёртывание обвязки, переключение трафика на
#   слот рукой (сверку наборов после выключателя доступа делает реакция модуля настроек).
# - слоты шлюзов: подпись, предпочтительный слот, тумблер «SMB в туннеле».
# - фильтр входа из «🛡 SSH-доступ»: включение, выключение, адрес в список и из списка, подтверждение и
#   откат проверки входа (слово шлюзам, «SMB в туннеле», своя правка настроек, итог снятой пробы —
#   в теле); перезапуск AWG сервера (сверка метки старта и блокировок — в теле); запись ящика почты
#   мастером подключения.
# - слоты шлюзов: подпись, предпочтительный слот, тумблер «SMB в туннеле»; локальные подсети и VPN-транзит,
#   замер пинга, снятие слота, смена ключей линка с предложением шлюзу, токен бота шлюза и «без бота»
#   (доставка шлюзу каналом — в телах); подключение шлюза командой: команда (слушатель на адресе линка
#   заявки — в теле), сообщение подключения, токен бота до кода, код и отмена (шаги сессии сопряжения
#   портом к слушателю канала и возврат линка — в телах).
# - профили у администратора: создание (срок и предел — той же операцией), имя, места, удаление (держателям
#   снятых устройств — событием тела); срок — продление, правка дат, снятие приостановки; предел трафика
#   профиля; ручные блокировки профиля и устройства и их снятие (слова людям — события тел; снятие
#   причин профиля — одна операция: приостановку администратора перед ними снимает тело).
# - резерв: отметка «администратор второго сервера открыл бот» — одна запись тела; действия раздела
#   «🛟 Резерв» — тумблеры готовности и «Шлюзы для резерва», рычаг возврата, аварийный код (показ, отметка
#   показа, смена, письмо), «🌐 DNS-запись» (провайдер, токен, проверка), приглашение и его сообщение, код
#   сопряжения, отмена, принятие, удаление пары (пакеты зоны, слова и шаги канала пары — в телах); кнопки
#   хода — переезд, возврат, «вернуть без …», просьба вернуть пользователей второго сервера, пульт, «не
#   ждать», возврат записи гостю, просьба гостевого экземпляра о возврате: тела резерва как есть, их кортежи
#   действий исполняет прежний исполнитель портом сборки, операция ждёт его итога.
BOT_ACTS: Final = frozenset({
    "backups.inspect",
    "backups.mail",
    "backups.make",
    "backups.make_delivered",
    "backups.phrase_set",
    "backups.restore_drop",
    "backups.restore_prepare",
    "backups.restore_start",
    "blocks.device_block",
    "blocks.device_unblock",
    "blocks.profile_block",
    "blocks.profile_unblock",
    "devices.add",
    "devices.add_handover",
    "devices.handover",
    "devices.handover_regenerate",
    "devices.move",
    "devices.remove",
    "devices.rename",
    "firewall.allow_add",
    "firewall.allow_remove",
    "firewall.confirm",
    "firewall.disable",
    "firewall.enable",
    "firewall.rollback",
    "gw.admin_mark",
    "gw.answer",
    "gw.lan_domains",
    "gw.own_sync",
    "gw.question_drop_stale",
    "gw.repair",
    "gw.restart_awg",
    "gw.ssh_allow_add",
    "gw.ssh_allow_remove",
    "gw.ssh_filter_put",
    "gw.ssh_port_change",
    "health.restart_awg",
    "identity.claim",
    "identity.label_put",
    "migration.cancel",
    "migration.finish",
    "migration.promoted_pop",
    "migration.start",
    "notify.mail.check",
    "notify.mail.forget",
    "notify.mail.put",
    "notify.mail.send_test",
    "reserve.accept_go",
    "reserve.c9_drop",
    "reserve.code_mail",
    "reserve.code_renew",
    "reserve.code_show",
    "reserve.code_shown",
    "reserve.dns_check",
    "reserve.dns_provider_next",
    "reserve.dns_token_put",
    "reserve.evict",
    "reserve.force",
    "reserve.guest_back",
    "reserve.invite",
    "reserve.invite_cancel",
    "reserve.invite_message_put",
    "reserve.move",
    "reserve.pair_code",
    "reserve.peer_admin_opened",
    "reserve.pult_give",
    "reserve.ready_put",
    "reserve.rearm",
    "reserve.return_put",
    "reserve.return_start",
    "reserve.rf_mine_put",
    "reserve.unpair",
    "routing.domain_remove",
    "routing.domains_add",
    "routing.domains_clear",
    "routing.lists_refresh",
    "routing.probe",
    "routing.profiles_put",
    "routing.provision",
    "routing.subject_put",
    "routing.switch",
    "settings.set",
    "slots.bot_off",
    "slots.bot_put",
    "slots.join_bot_put",
    "slots.join_cancel",
    "slots.join_code",
    "slots.join_issue",
    "slots.join_message",
    "slots.label",
    "slots.lan_mode",
    "slots.lan_nets",
    "slots.ping",
    "slots.prefer",
    "slots.rekey",
    "slots.remove",
    "slots.smb_tunnel_put",
    "sshaccess.port_change",
    "subscription.dates_put",
    "subscription.extend",
    "subscription.grace_take",
    "subscription.pause",
    "subscription.resume",
    "traffic.limit_device_put",
    "traffic.limit_profile_put",
    "updates.check",
    "updates.fleet_gw_retry",
    "updates.fleet_message_put",
    "updates.fleet_retry",
    "updates.fleet_start",
    "updates.mute",
    "updates.restart",
    "updates.restart_wait_put",
    "users.create",
    "users.invite",
    "users.limit_put",
    "users.name_put",
    "users.remove",
})


def acts(agent: Agent | GwAgent, terminal: Iterable[str] = ()) -> frozenset[str]:
    """Действия, открытые терминалу в этой сборке; `terminal` — модули, у которых на сокете
    исполнитель для терминала."""
    base = GW_ACTS if isinstance(agent, GwAgent) else ACTS
    return base.union(*(TERMINAL_ACTS.get(name, NOBODY) for name in terminal))


def modules(agent: Agent | GwAgent,
            terminal: Mapping[str, object] | None = None) -> list[tuple[str, type, object]]:
    """(имя модуля, договор, исполнитель) собранных модулей — в порядке договоров.
    Модуль, которого в этой сборке нет (гостевой экземпляр, порт не назван), пропущен.
    `terminal` — исполнители вместо модулей (по имени модуля): то же по договору и то,
    что вокруг действия терминала делает прежний слой; модуля в сборке нет — не нужен и он."""
    found = _built(agent)
    return [(name, api, (terminal or {}).get(name, impl)) for name, api, impl in found]


def _built(agent: Agent | GwAgent) -> list[tuple[str, type, object]]:
    if isinstance(agent, GwAgent):
        own: tuple[tuple[str, type, object | None], ...] = (
            ("identity", identity_api.Api, agent.identity),
            ("access", access_api.Api, agent.access),
            ("gw", gw_api.Api, agent.gw),
            ("notify.eventq", eventq_api.Api, agent.eventq),
            ("settings", settings_api.Api, agent.settings),
        )
        return [(name, api, impl) for name, api, impl in own if impl is not None]
    table: tuple[tuple[str, type, object | None], ...] = (
        ("identity", identity_api.Api, agent.identity),
        ("access", access_api.Api, agent.access),
        ("users", users_api.Api, agent.users),
        ("devices", devices_api.Api, agent.devices),
        ("blocks", blocks_api.Api, agent.blocks),
        ("configs", configs_api.Api, agent.configs),
        ("peers", peers_api.Api, agent.peers),
        ("subscription", subscription_api.Api, agent.subscription),
        ("notify.mail", mail_api.Api, agent.mail),
        ("notify.eventq", eventq_api.Api, agent.eventq),
        ("traffic", traffic_api.Api, agent.traffic),
        ("resolver", resolver_api.Api, agent.resolver),
        ("sshaccess", sshaccess_api.Api, agent.sshaccess),
        ("health", health_api.Api, agent.health),
        ("firewall", firewall_api.Api, agent.firewall),
        ("migration", migration_api.Api, agent.migration),
        ("backups", backups_api.Api, agent.backups),
        ("updates", updates_api.Api, agent.updates),
        ("reserve", reserve_api.Api, agent.reserve),
        ("routing", routing_api.Api, agent.routing),
        ("settings", settings_api.Api, agent.settings),
        # у слотов на провод идут операции с телом — их называет исполнитель
        ("slots", slots_api.Api if agent.slots is None else agent.slots.contract, agent.slots),
    )
    return [(name, api, impl) for name, api, impl in table if impl is not None]


def caps(agent: Agent | GwAgent, *, guest: bool = False) -> tuple[str, ...]:
    """Возможности набора роли — в ответе на привет: по ним клиент ветвится, а не по
    своим догадкам о роли. Агент шлюза — `gateway`; у сервера — модули, которые собраны
    (переезд, резервные копии, пара серверов, слоты шлюзов), и `guest` у гостевого
    экземпляра — его называет сборка процесса."""
    if isinstance(agent, GwAgent):
        return ("gateway",)
    built = (("migration", agent.migration), ("backups", agent.backups), ("reserve", agent.reserve),
             ("slots", agent.link))
    return tuple(word for word, module in built if module is not None) + (("guest",) if guest else ())


def dispatcher(agent: Agent | GwAgent, *, greeter: Greeter | None = None,
               terminal: Mapping[str, object] | None = None, guest: bool = False) -> Dispatcher:
    """Исполнитель договоров модулей `agent` с хуками ядра. `greeter` — привет
    сокета (не назван — собирается здесь с возможностями сборки; отпечаток поставки
    снимается при сборке). `terminal` — исполнители для терминала вместо модулей
    (`modules`). `guest` — это гостевой экземпляр (возможность в привете)."""
    kernel = agent.kernel
    out = Dispatcher(classes=CLASSES, primary=PRIMARY,
                     greeter=greeter if greeter is not None else Greeter(PART, parts=PARTS,
                                                                         caps=caps(agent, guest=guest)),
                     actor_rules=ACTORS,
                     authorize=agent.access.authorize, authorize_args=agent.access.authorize_args,
                     idem=DbIdem(kernel),
                     on_act=ActionLog(kernel, target_of=agent.access.target_of).on_act,
                     read_scope=kernel.snapshot)
    served = modules(agent, terminal)
    opened = {"cli": acts(agent, [name for name, _api, _impl in served if name in (terminal or {})]),
              "bot": BOT_ACTS}
    for name, api, impl in served:
        # действие — только классам, которым оно открыто перечнем; чтения — основным классам
        grants = {f"{name}.{op}": frozenset(c for c, open_acts in opened.items() if f"{name}.{op}" in open_acts)
                  for op, fn in ops_of(api, name).items() if kind_of(fn) == "act"}
        out.add(name, api, impl, clients=grants)
    return out


def inproc(agent: Agent | GwAgent, *, guest: bool = False) -> InProc:
    """Вызывающая сторона бота в процессе агента: тот же диспетчер с теми же хуками
    (права актора, журнал действий, повтор под ключом, пачка чтений одной читающей
    транзакцией), что у сокета; запрос и ответ проходят строку провода. Класс
    вызывающего — `bot`: актор только аккаунт чата, открытые действия — `BOT_ACTS`.
    Первым вызовом клиент шлёт привет (`InProc.hello`) — в ответе возможности сборки."""
    return InProc(dispatcher(agent, guest=guest), client="bot", part="bot", via=PART)


def unit_of(pid: int) -> str | None:
    """Юнит systemd процесса на том конце (`common.callers.unit_of`); файл читает `open` этого модуля."""
    return callers.unit_of(pid, opener=open)


def classify(cred: Cred) -> str | None:
    """Класс клиента по тому, кого назвало ядро: root — терминал, остальным класса нет.
    Процесс юнита гостевой зоны резерва или процесса её открытия — тоже root, но не терминал:
    гостевой экземпляр обрабатывает данные второй стороны пары, и права администратора этого
    хоста ему не положены — класса нет (тот же перечень юнитов, что у службы хоста). Каталог
    сокета ему закрыт и самим юнитом — здесь второй рубеж."""
    if cred.uid != 0:
        return None
    if cred.pid and callers.unit_class(unit_of(cred.pid)):
        return None
    return "cli"


def folder(path: str) -> None:
    """Каталог сокета — только владельцу процесса: создаётся `0700`, готовый — приводится
    к `0700`. Чужой каталог или не каталог на этом месте — `OSError`: сокет туда не ставится."""
    here = os.path.dirname(os.path.abspath(path))
    try:
        os.mkdir(here, DIR_MODE)
    except FileExistsError:
        pass
    st = os.lstat(here)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid():
        raise OSError(f"каталог сокета агента {here} — не каталог этого процесса")
    if stat.S_IMODE(st.st_mode) != DIR_MODE:
        os.chmod(here, DIR_MODE)


def listener(agent: Agent | GwAgent, path: str = SOCK, *,
             terminal: Mapping[str, object] | None = None) -> UnixServer:
    """Слушатель сокета агента (не запущен): `await listener.start()`."""
    folder(path)
    return UnixServer(path, dispatcher(agent, terminal=terminal), part=PART, classify=classify, shares=SHARES,
                      mode=SOCK_MODE)
