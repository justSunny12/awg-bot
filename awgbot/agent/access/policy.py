"""policy.py — политика прав: одна запись на операцию агента.

Операции без записи закрыты всем внешним акторам (`denied{why: no_rule}`):
новая операция не становится доступной, пока её права не названы здесь.
Из той же записи берётся цель для журнала действий — права на цель и запись
о ней не могут разойтись.

Запись с пустыми `roles` и без `anyone` — операция для своих: её зовут модули
агента в своём процессе, мимо диспетчера; с провода она не доступна никому.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Mapping

from awgbot.agent.access.model import Owning, RoleName, Via


@dataclass(frozen=True)
class Rule:
    """Права на одну операцию. `roles` — кому можно (пусто — никому снаружи:
    операцию зовут только модули агента в своём процессе); `anyone` — можно и
    актору без ролей и без участника (предъявить код). `admin` и `peer_admin`
    проходят правило владения, только если операцию открывает им сама эта роль
    (она названа в `roles`): цель тогда доказывать не нужно; прошёл другой ролью —
    цель доказывается по ней. `owning` и `arg` — правило владения и имя
    аргумента с целью; `via` — через каких
    поставщиков операция доступна (пусто — через любого). `target` — вид цели
    для журнала действий (`profile`, `device`; пусто — цели нет). `unclaimed` —
    операция открыта терминалу сервера (`cli:root`), пока роли `admin` нет ни
    у кого: на установке без администратора root и есть тот, кто вправе его
    назначить, а участника у его привязки ещё нет. `fenced` — действие исполняется
    и на сервере, лишённом кворума: без него администратор не вернёт кворум и не
    уведёт пользователей; прочим действиям такой сервер отказывает до тела — на
    хосте оно совершилось бы, а база решение не запишет. Чтений это не касается."""
    roles: frozenset[RoleName] = frozenset()
    anyone: bool = False
    unclaimed: bool = False
    fenced: bool = False
    owning: Owning = "none"
    arg: str = ""
    via: frozenset[Via] = frozenset()
    target: str = ""


ADMINS: Final[frozenset[RoleName]] = frozenset({"admin"})
STAFF: Final[frozenset[RoleName]] = frozenset({"admin", "peer_admin"})

USERS: Final[frozenset[RoleName]] = frozenset({"admin", "user"})             # администратор и владелец профиля
HANDS: Final[frozenset[RoleName]] = frozenset({"admin", "user", "holder"})   # и держатель переданного устройства

_REMOTE: Final[frozenset[Via]] = frozenset({"cli", "apikey"})                   # терминал сервера и ключ API
_ON_GATEWAY: Final[frozenset[Via]] = frozenset({"telegram", "cli"})           # чат бота шлюза и терминал шлюза
_CHAT: Final[frozenset[Via]] = frozenset({"telegram"})                         # только из чата бота
_OWN: Final = Rule()                                     # только модули агента в своём процессе
_TERMINAL: Final = Rule(roles=ADMINS, via=frozenset({"cli"}))   # администратор с терминала сервера
_RESERVE: Final = Rule(roles=ADMINS, via=_CHAT, fenced=True)    # действие раздела «🛟 Резерв»: и без кворума

POLICY: Final[Mapping[str, Rule]] = {
    "access.whoami": Rule(anyone=True),
    # identity: кто это — знать нужно только самому агенту (клиенту хватает whoami)
    "identity.of_binding": _OWN,
    "identity.get": _OWN,
    "identity.admin": _OWN,
    "identity.peer_admin": _OWN,
    # код предъявляет кто угодно — в том числе посторонний: кодом он и перестаёт им быть
    "identity.claim": Rule(anyone=True, via=frozenset({"telegram"})),
    "identity.code_issue": _OWN,
    "identity.code_drop": _OWN,
    "identity.code_retarget": _OWN,
    "identity.code_live": _OWN,
    "identity.admin_code": Rule(roles=ADMINS, via=frozenset({"cli"}), unclaimed=True),
    "identity.admin_put": _OWN,
    "identity.peer_admin_put": _OWN,
    # имя аккаунта, каким его называет поставщик, бот пишет на входе от имени самого человека (администратор,
    # пользователь, держатель); правила владения привязкой у политики нет — свою бот выбирает сам
    "identity.label_put": Rule(roles=HANDS, via=_CHAT),
    "identity.participant_drop": _OWN,
    "identity.apikey_issue": _TERMINAL,
    "identity.apikey_revoke": _TERMINAL,
    "identity.apikey_list": _TERMINAL,
    "identity.apikey_verify": _OWN,                      # ключ сверяет привет сессии, не клиент
    # users: профилями распоряжается администратор; пользователь видит только свой, держатель — свой
    # профиль-держатель (профиль владельца переданного ему устройства — нет)
    "users.get": Rule(roles=HANDS, owning="self", arg="profile"),
    "users.list": Rule(roles=ADMINS),
    # кому уходит объявление по отмеченным профилям — участники и их привязки; адрес выбирает бот
    "users.recipients": Rule(roles=ADMINS),
    "users.admin": Rule(roles=ADMINS),
    "users.of_participant": _OWN,
    # служебный профиль — номер: устройства на нём администратор видит строкой «без профиля»
    "users.service": Rule(roles=ADMINS),
    "users.create": Rule(roles=ADMINS),
    "users.invite": Rule(roles=ADMINS, arg="profile", target="profile"),
    "users.name_put": Rule(roles=ADMINS, arg="profile", target="profile"),
    "users.limit_put": Rule(roles=ADMINS, arg="profile", target="profile"),
    "users.remove": Rule(roles=ADMINS, arg="profile", target="profile"),
    "users.admin_ensure": _OWN,
    "users.holder_ensure": _OWN,
    "users.mask_put": _OWN,
    "users.claimed": _OWN,                               # достройщика зовёт identity.claim, не клиент
    # devices: своими устройствами распоряжается владелец; держателю — смотреть, получать конфиг и
    # снять (его переданные устройства называет whoami)
    "devices.get": Rule(roles=HANDS, owning="device", arg="device"),
    "devices.list": Rule(roles=USERS, owning="profile", arg="profile"),
    # переданные профилю: пользователь, которому передавали устройства, держит их своим же профилем
    "devices.held": Rule(roles=USERS, owning="profile", arg="holder"),
    "devices.count": Rule(roles=USERS, owning="profile", arg="profile"),
    "devices.owners": _OWN,
    "devices.wire": _OWN,
    "devices.secret": _OWN,                              # ключи — только сборке конфига
    "devices.add": Rule(roles=USERS, owning="profile", arg="profile", target="profile"),
    # устройство для передачи — тем же правом, что новое устройство и код передачи своего устройства
    "devices.add_handover": Rule(roles=USERS, owning="profile", arg="profile", target="profile"),
    # снять устройство может и держатель — то, что ему передали (экран держателя давал «🗑 Удалить»)
    "devices.remove": Rule(roles=HANDS, owning="device", arg="device", target="device"),
    "devices.rename": Rule(roles=USERS, owning="owned", arg="device", target="device"),
    "devices.rekey": Rule(roles=ADMINS, arg="device", target="device"),
    "devices.move": Rule(roles=ADMINS, arg="device", target="device"),
    "devices.handover": Rule(roles=USERS, owning="owned", arg="device", target="device"),
    "devices.handover_regenerate": Rule(roles=USERS, owning="owned", arg="device", target="device"),
    # кто владелец и держатель — назвать их человеку: тем, кто устройство видит
    "devices.parties": Rule(roles=HANDS, owning="device", arg="device"),
    # закрыт ли профиль владельца и работает ли его подписка — главная держателя
    "devices.donor": Rule(roles=HANDS, owning="device", arg="device"),
    "devices.mask_put": _OWN,
    "devices.lost": _OWN,
    "devices.quarantine": _OWN,
    "devices.claimed": _OWN,
    # blocks: устройство закрывает владелец, держатель и администратор (кому какая причина —
    # решает операция); профиль — только администратор
    "blocks.device_block": Rule(roles=HANDS, owning="device", arg="device", target="device"),
    "blocks.device_unblock": Rule(roles=HANDS, owning="device", arg="device", target="device"),
    "blocks.profile_block": Rule(roles=ADMINS, arg="profile", target="profile"),
    "blocks.profile_unblock": Rule(roles=ADMINS, arg="profile", target="profile"),
    "blocks.device_put": _OWN,
    "blocks.profile_put": _OWN,
    "blocks.device_inherit": _OWN,
    "blocks.device_follow": _OWN,
    "configs.of_device": Rule(roles=HANDS, owning="device", arg="device"),
    "configs.of_gateway": _OWN,                          # конфиг шлюза — только набору шлюза
    # peers: сверки зовут такты агента
    "peers.sweep": _OWN,
    "peers.blocks_sync": _OWN,
    # subscription: сроком распоряжается администратор; владелец видит свой срок, берёт
    # отсрочку и приостановку; такты и снятие кодом из письма — у агента
    "subscription.get": Rule(roles=HANDS, owning="self", arg="profile"),
    "subscription.remaining": Rule(roles=ADMINS),
    "subscription.pause_available": Rule(roles=USERS, owning="profile", arg="profile"),
    # «🟡 истекает» на главной и в «💳 Подписка» владельца — своему профилю
    "subscription.warned": Rule(roles=USERS, owning="profile", arg="profile"),
    "subscription.expiring": Rule(roles=ADMINS),
    "subscription.days_plan": Rule(roles=ADMINS),
    "subscription.credit_for": _OWN,
    "subscription.extend_kinds": Rule(roles=ADMINS),             # перечень сроков — экрану продления администратора
    "subscription.start": Rule(roles=ADMINS, arg="profile", target="profile"),
    "subscription.extend": Rule(roles=ADMINS, arg="profile", target="profile"),
    "subscription.dates_put": Rule(roles=ADMINS, arg="profile", target="profile"),
    "subscription.days_add": Rule(roles=ADMINS),
    "subscription.grace_take": Rule(roles=USERS, owning="profile", arg="profile", target="profile"),
    "subscription.pause": Rule(roles=USERS, owning="profile", arg="profile", target="profile"),
    "subscription.resume": Rule(roles=USERS, owning="profile", arg="profile", target="profile"),
    "subscription.pause_admin": _OWN,                    # вместе с блокировкой профиля — зовёт модуль блокировок
    "subscription.resume_by_code": _OWN,                 # код из письма предъявляет модуль почты
    "subscription.code_live": _OWN,
    "subscription.expiry_tick": _OWN,
    "subscription.pause_tick": _OWN,
    # traffic: предел профиля ставит администратор; свой расход видят владелец и держатель устройства
    "traffic.month": Rule(roles=HANDS, owning="self", arg="profile"),
    "traffic.of_device": Rule(roles=HANDS, owning="device", arg="device"),
    "traffic.owner_limit": Rule(roles=HANDS, owning="device", arg="device"),
    "traffic.of_devices": Rule(roles=USERS, owning="profile", arg="profile"),
    "traffic.month_total": Rule(roles=ADMINS),
    "traffic.rf_by_profile": Rule(roles=ADMINS),
    "traffic.months": Rule(roles=ADMINS),
    "traffic.online": Rule(roles=ADMINS),
    "traffic.rf_shown": Rule(roles=ADMINS),
    "traffic.bonus": Rule(roles=ADMINS),
    "traffic.bonus_parse": Rule(roles=ADMINS),
    # предел своего устройства (переданного тоже: оно в пределах владельца) ставит и владелец
    "traffic.limit_device_put": Rule(roles=USERS, owning="owned", arg="device", target="device"),
    "traffic.limit_profile_put": Rule(roles=ADMINS, arg="profile", target="profile"),
    "traffic.period_reset": _OWN,
    "traffic.poll": _OWN,
    "traffic.limits_tick": _OWN,
    "traffic.month_reset": _OWN,
    # notify.mail: ящик настраивает администратор; куда слать код выхода из приостановки,
    # видит и владелец; отправка — только модулям агента
    "notify.mail.box": Rule(roles=ADMINS),
    "notify.mail.put": Rule(roles=ADMINS),
    "notify.mail.forget": Rule(roles=ADMINS),
    "notify.mail.check": Rule(roles=ADMINS),
    "notify.mail.last_check": Rule(roles=ADMINS),
    "notify.mail.send_test": Rule(roles=ADMINS),
    "notify.mail.resume_where": Rule(roles=USERS),
    "notify.mail.fallback_on": _OWN,
    "notify.mail.send": _OWN,
    "notify.mail.resume_tick": _OWN,
    # notify.eventq: очередь событий — администратору в терминале (сервера и шлюза); подтверждает
    # он показанное ему же — и без кворума: о потере кворума терминал узнаёт этой же очередью
    "notify.eventq.recent": _TERMINAL,
    "notify.eventq.pending": _TERMINAL,
    "notify.eventq.ack": Rule(roles=ADMINS, via=frozenset({"cli"}), fenced=True),
    # firewall: фильтром входа распоряжается администратор. Сразу, без пробы, фильтр включается
    # только из чата (чат от входа по SSH не зависит); с терминала и по ключу API — пробой
    "firewall.state": Rule(roles=ADMINS),
    "firewall.preview": Rule(roles=ADMINS, via=_REMOTE),
    "firewall.trial": Rule(roles=ADMINS),
    "firewall.last": Rule(roles=ADMINS),
    "firewall.enabled": _OWN,
    "firewall.due": _OWN,
    "firewall.sync": Rule(roles=ADMINS, via=frozenset({"cli"})),
    "firewall.enable": Rule(roles=ADMINS, via=frozenset({"telegram"})),
    "firewall.disable": Rule(roles=ADMINS),
    "firewall.allow_add": Rule(roles=ADMINS),
    "firewall.open_ports_put": Rule(roles=ADMINS),
    "firewall.allow_remove": Rule(roles=ADMINS),
    "firewall.trial_start": Rule(roles=ADMINS, via=_REMOTE),
    "firewall.trial_attach": _OWN,
    "firewall.confirm": Rule(roles=ADMINS),              # любым каналом: проверяет вход тот, кто вошёл
    "firewall.rollback": Rule(roles=ADMINS),
    "firewall.tick": _OWN,
    "firewall.told": _OWN,
    "firewall.legacy_gate_retire": _OWN,
    # sshaccess: порт входа меняет администратор
    "sshaccess.port": Rule(roles=ADMINS),
    "sshaccess.owner": Rule(roles=ADMINS),
    "sshaccess.port_busy": Rule(roles=ADMINS),
    "sshaccess.port_change": Rule(roles=ADMINS),
    "sshaccess.tick": _OWN,
    # resolver: переход на свой резолвер решает администратор; шаги переезда — у модуля переезда
    "resolver.info": Rule(roles=ADMINS),
    "resolver.decision_put": Rule(roles=ADMINS),
    "resolver.offer_due": Rule(roles=ADMINS),
    "resolver.for_migration": _OWN,
    "resolver.on_migration_start": _OWN,
    "resolver.on_promote": _OWN,
    "resolver.on_cancel": _OWN,
    "resolver.ensure_dropin": _OWN,
    "resolver.tick": _OWN,
    # health: работает ли сервер, видят все, у кого есть доступ; остальное — администратору
    "health.status": Rule(roles=ADMINS),
    "health.server_ok": Rule(roles=HANDS),
    "health.shown": Rule(roles=ADMINS),
    "health.refresh": Rule(roles=ADMINS),
    "health.restart_awg": Rule(roles=ADMINS),
    "health.observe": _OWN,
    "health.resources": _OWN,
    "health.resource_told": _OWN,
    "health.started_put": _OWN,
    # slots: слоты шлюзов ведёт администратор; вход канала операциями не становится
    "slots.list": Rule(roles=ADMINS),
    "slots.get": Rule(roles=ADMINS),
    "slots.channel": Rule(roles=ADMINS),
    "slots.remove": Rule(roles=ADMINS),
    "slots.prefer": Rule(roles=ADMINS),
    "slots.label": Rule(roles=ADMINS),
    "slots.lan_nets": Rule(roles=ADMINS),
    "slots.lan_mode": Rule(roles=ADMINS),
    "slots.ping": Rule(roles=ADMINS),
    "slots.rekey_state": Rule(roles=ADMINS),
    "slots.rekey": Rule(roles=ADMINS),
    "slots.rekey_cancel": Rule(roles=ADMINS),
    "slots.join_issue": Rule(roles=ADMINS),
    "slots.join_code": Rule(roles=ADMINS),
    "slots.join_cancel": Rule(roles=ADMINS),
    "slots.join_message": Rule(roles=ADMINS),
    "slots.join_bot_put": Rule(roles=ADMINS),
    "slots.bot_put": Rule(roles=ADMINS),
    "slots.bot_off": Rule(roles=ADMINS),
    "slots.smb_tunnel_put": Rule(roles=ADMINS),
    # чтения экранов слотов — администратору, как прежние экраны шлюзов
    "slots.card": Rule(roles=ADMINS),
    "slots.overview": Rule(roles=ADMINS),
    "slots.resolver": Rule(roles=ADMINS),
    "slots.peers": Rule(roles=ADMINS),
    "slots.peer_nets": Rule(roles=ADMINS),
    "slots.drift": Rule(roles=ADMINS),
    "slots.by_device": Rule(roles=ADMINS),
    "slots.rekey_slots": Rule(roles=ADMINS),
    "slots.token_slots": Rule(roles=ADMINS),
    "slots.old_uplink": Rule(roles=ADMINS),
    "slots.smb_tunnel": Rule(roles=ADMINS),
    "slots.bot": Rule(roles=ADMINS),
    "slots.join": Rule(roles=ADMINS),
    "slots.join_wait": Rule(roles=ADMINS),
    "slots.join_command": Rule(roles=ADMINS),
    "slots.join_peek": Rule(roles=ADMINS),
    "slots.candidates": Rule(roles=ADMINS),
    # routing: включение, разрешение профилям и переключение — администратор; переключатели
    # устройств — владелец и держатель; личный список и счёт — владелец профиля
    "routing.state": Rule(roles=ADMINS),
    "routing.provision": Rule(roles=ADMINS),
    "routing.probe": Rule(roles=ADMINS),                 # замер шлюза при включении доступа (экран «🛰 Шлюзы»)
    "routing.switch": Rule(roles=ADMINS),
    "routing.profiles_put": Rule(roles=ADMINS),
    "routing.counts": Rule(roles=USERS, owning="profile", arg="profile"),
    "routing.device_put": Rule(roles=HANDS, owning="device", arg="device"),
    "routing.devices_put": _OWN,                         # пачка — прежнему слою в процессе: цель у неё не одна
    # пачка одного субъекта: цель — субъект (держатель — свой профиль-держатель), что каждое
    # устройство его — проверяет тело
    "routing.subject_put": Rule(roles=HANDS, owning="self", arg="profile", target="profile"),
    "routing.health": Rule(roles=USERS, owning="profile", arg="profile"),
    # раздел и личный список у держателя — свои, на его профиле-держателе (прежний экран гостя)
    "routing.domains": Rule(roles=HANDS, owning="self", arg="profile"),
    "routing.domains_add": Rule(roles=HANDS, owning="self", arg="profile", target="profile"),
    "routing.domain_remove": Rule(roles=HANDS, owning="self", arg="profile", target="profile"),
    "routing.domains_clear": Rule(roles=HANDS, owning="self", arg="profile", target="profile"),
    "routing.lists_refresh": Rule(roles=ADMINS),         # «🔄 Обновить списки» в «⚙️ Параметрах»; такт — в процессе
    # что видят экраны профиля: владелец и держатель — свой, администратор — любой
    "routing.shown": Rule(roles=HANDS, owning="self", arg="profile"),
    "routing.panel": Rule(roles=HANDS, owning="self", arg="profile"),
    "routing.grantable": Rule(roles=ADMINS),
    "routing.admin_shown": Rule(roles=ADMINS),
    "routing.params": Rule(roles=ADMINS),
    # gw (роль шлюза): отвечает на вопросы и чинит обвязку только администратор шлюза — в чате
    # бота шлюза или с терминала шлюза; ключом API — нет: ответ на вопрос решает, кому верит шлюз
    "gw.questions": Rule(roles=ADMINS, via=_ON_GATEWAY),
    "gw.answer": Rule(roles=ADMINS, via=_ON_GATEWAY),
    # вопрос, потерявший смысл после ручной правки на шлюзе, снимает тот же администратор
    "gw.question_drop_stale": Rule(roles=ADMINS, via=_ON_GATEWAY),
    # диалог администратора с ботом шлюза доказан его же сообщением (/start в чате бота шлюза)
    "gw.admin_mark": Rule(roles=ADMINS, via=_ON_GATEWAY),
    "gw.repair": Rule(roles=ADMINS, via=_ON_GATEWAY),
    "gw.health": Rule(roles=ADMINS, via=_ON_GATEWAY),
    # экраны бота шлюза — те же, что прежний чат бота шлюза открывал только администратору
    "gw.status": Rule(roles=ADMINS, via=_ON_GATEWAY),
    "gw.ssh_screen": Rule(roles=ADMINS, via=_ON_GATEWAY),
    "gw.ssh_allow": Rule(roles=ADMINS, via=_ON_GATEWAY),
    "gw.ssh_port_busy": Rule(roles=ADMINS, via=_ON_GATEWAY),
    "gw.ssh_port_change": Rule(roles=ADMINS, via=_ON_GATEWAY),
    "gw.ssh_allow_add": Rule(roles=ADMINS, via=_ON_GATEWAY),
    "gw.ssh_allow_remove": Rule(roles=ADMINS, via=_ON_GATEWAY),
    "gw.ssh_filter_put": Rule(roles=ADMINS, via=_ON_GATEWAY),
    "gw.lan": Rule(roles=ADMINS, via=_ON_GATEWAY),
    "gw.router": Rule(roles=ADMINS, via=_ON_GATEWAY),
    "gw.own": Rule(roles=ADMINS, via=_ON_GATEWAY),
    "gw.link": Rule(roles=ADMINS, via=_ON_GATEWAY),
    "gw.channel": Rule(roles=ADMINS, via=_ON_GATEWAY),
    "gw.upd_panel": Rule(roles=ADMINS, via=_ON_GATEWAY),
    "gw.lan_domains": Rule(roles=ADMINS, via=_ON_GATEWAY),
    "gw.own_sync": Rule(roles=ADMINS, via=_ON_GATEWAY),
    "gw.restart_awg": Rule(roles=ADMINS, via=_ON_GATEWAY),
    # migration: переезд профилей на второй интерфейс ведёт администратор; двойник при выдаче устройства,
    # повод сказать человеку и такт — модулям своего процесса
    "migration.state": Rule(roles=ADMINS),
    "migration.progress": Rule(roles=ADMINS),
    "migration.pending": Rule(roles=ADMINS),
    "migration.overview": Rule(roles=ADMINS),
    "migration.profile_devices": Rule(roles=ADMINS),
    "migration.profile_progress": Rule(roles=ADMINS),
    "migration.start_preview": Rule(roles=ADMINS),
    "migration.finish_preview": Rule(roles=ADMINS),
    "migration.moved_devices": Rule(roles=ADMINS),
    "migration.orphans": Rule(roles=ADMINS),
    "migration.orphan_names": Rule(roles=ADMINS),
    "migration.prepare": Rule(roles=ADMINS),
    "migration.start": Rule(roles=ADMINS),
    "migration.cancel": Rule(roles=ADMINS),
    "migration.finish": Rule(roles=ADMINS),
    "migration.dedup_twins": Rule(roles=ADMINS),
    "migration.watch": _OWN,
    "migration.greeting": _OWN,
    "migration.birth_twin": _OWN,
    "migration.restart_done": _OWN,
    # интерфейс, ставший основным на финале, — слово администратору под итогом завершения в чате
    "migration.promoted_pop": Rule(roles=ADMINS),
    # backups: копии ведёт администратор — фраза, копия кнопкой, осмотр присланной и восстановление;
    # такты, события соседей, итог восстановления и слияние возврата — модулям своего процесса
    "backups.state": Rule(roles=ADMINS),
    "backups.open": Rule(roles=ADMINS),
    "backups.phrase_set": Rule(roles=ADMINS),
    "backups.make": Rule(roles=ADMINS),
    "backups.mail": Rule(roles=ADMINS),                      # копия кнопкой — письмом, если выбрана почта
    "backups.make_delivered": Rule(roles=ADMINS),            # копия кнопкой дошла до чата
    "backups.inspect": Rule(roles=ADMINS),
    "backups.restore_ready": Rule(roles=ADMINS),             # кнопка «♻️ Восстановить» — до ответа на нажатие
    "backups.restore_prepare": Rule(roles=ADMINS),
    "backups.restore_start": Rule(roles=ADMINS),
    "backups.restore_drop": Rule(roles=ADMINS),
    "backups.restore_done": _OWN,
    "backups.event_mark": _OWN,
    "backups.event_tick": _OWN,
    "backups.monthly": _OWN,
    "backups.copy_delivered": _OWN,                      # доставку копии такта закрывает планировщик своего процесса
    "backups.missed_told": _OWN,
    "backups.restore_wait_start": _OWN,
    "backups.restore_wait_hello": _OWN,
    "backups.restore_wait_tick": _OWN,
    "backups.merge_return": _OWN,                        # слияние зовёт резерв при возврате пользователей
    # updates: выпуски, своя установка и набор — администратору; ступень, отметка жизни, такты,
    # снятие слота и переход на выпуск копии — модулям своего процесса; номера сообщений в чате
    # хранятся за бота, пока у него нет своего хранилища, и с провода тоже закрыты
    "updates.state": Rule(roles=ADMINS),
    "updates.available": Rule(roles=ADMINS),
    "updates.check": Rule(roles=ADMINS),
    "updates.mute": Rule(roles=ADMINS),
    "updates.restart": Rule(roles=ADMINS),
    "updates.fleet_plan": Rule(roles=ADMINS),
    "updates.fleet_progress": Rule(roles=ADMINS),
    "updates.fleet_card": Rule(roles=ADMINS),
    "updates.fleet_running": Rule(roles=ADMINS),
    "updates.fleet_release": Rule(roles=ADMINS),
    "updates.fleet_gw_target": Rule(roles=ADMINS),
    "updates.fleet_start": Rule(roles=ADMINS),
    "updates.fleet_retry": Rule(roles=ADMINS),
    "updates.fleet_gw_retry": Rule(roles=ADMINS),
    "updates.apply": _OWN,
    "updates.tick_check": _OWN,
    "updates.on_start": _OWN,
    "updates.fleet_tick": _OWN,
    "updates.fleet_hello": _OWN,
    "updates.fleet_ack": _OWN,
    "updates.fleet_delivered": _OWN,
    "updates.prev_sweep": _OWN,
    "updates.alive": _OWN,
    "updates.slot_drop": _OWN,
    "updates.after_restore": _OWN,
    "updates.release_plan": _OWN,                        # копиям: осмотр и восстановление
    "updates.release_fetch": _OWN,
    "updates.reports_put": _OWN,
    "updates.reports_pop": _OWN,
    "updates.restart_wait_put": Rule(roles=ADMINS),       # «🔧 Сервис»: обещание «бот перезапускается»
    "updates.restart_wait_pop": _OWN,
    "updates.fleet_message_put": Rule(roles=ADMINS),      # «⬆️ Обновить»: живое сообщение хода, которое правит такт
    # reserve: что о паре серверов нужно соседним модулям — только им, в своём процессе; боту — вход
    "reserve.away_guard": _OWN,
    "reserve.refusal": _OWN,
    "reserve.hosting": _OWN,
    "reserve.pair_alive": _OWN,
    # ограждение и пульт бот спрашивает на входе о каждом, кто пишет, — и о постороннем
    "reserve.fenced": Rule(anyone=True, via=_CHAT),
    "reserve.pult": Rule(anyone=True, via=_CHAT),
    "reserve.after_version": _OWN,
    "reserve.quorum_pause": _OWN,
    # строка главной и экраны «🛟 Резерв» — администратору, как прежние, и только из чата бота (терминал их не
    # показывал); экран роли и приглашение кода — и администратору второго сервера (общий администратор
    # обоих видит экран роли разделом своего «🛟 Резерв»)
    "reserve.main_status": Rule(roles=ADMINS, via=_CHAT),
    "reserve.guest_state": Rule(roles=ADMINS, via=_CHAT),     # первая строка главной гостевого экземпляра
    "reserve.unpaired": Rule(roles=ADMINS, via=_CHAT),
    "reserve.card": Rule(roles=ADMINS, via=_CHAT),
    "reserve.emergency": Rule(roles=ADMINS, via=_CHAT),
    "reserve.pairing": Rule(roles=ADMINS, via=_CHAT),
    "reserve.self_admin": Rule(roles=ADMINS, via=_CHAT),
    # кнопки хода переезда и возврата, пульт, «не ждать», возврат записи гостю — администратору, как
    # прежние кнопки раздела; у гостевого экземпляра — его карточка и просьба о возврате. Действия
    # раздела (`_RESERVE`) исполняются и без кворума: ими возвращают кворум и уводят пользователей
    "reserve.move_ask": Rule(roles=ADMINS, via=_CHAT),
    "reserve.move": _RESERVE,
    "reserve.return_ask": Rule(roles=ADMINS, via=_CHAT),
    "reserve.return_start": _RESERVE,
    "reserve.force_ask": Rule(roles=ADMINS, via=_CHAT),
    "reserve.force": _RESERVE,
    "reserve.evict_ask": Rule(roles=ADMINS, via=_CHAT),
    "reserve.evict": _RESERVE,
    "reserve.pult_give": _RESERVE,
    "reserve.c9_wait": Rule(roles=ADMINS, via=_CHAT),
    "reserve.c9_drop": _RESERVE,
    "reserve.rearm_ask": Rule(roles=ADMINS, via=_CHAT),
    "reserve.rearm": _RESERVE,
    "reserve.guest_card": Rule(roles=ADMINS, via=_CHAT),
    "reserve.guest_back": _RESERVE,
    "reserve.dns": Rule(roles=ADMINS, via=_CHAT),
    "reserve.toggles": Rule(roles=ADMINS, via=_CHAT),
    # действия раздела «🛟 Резерв» — тоже администратору и только из чата бота: аварийный код уходит
    # тому, кто действует, строка приглашения несёт закрытый ключ линка
    "reserve.ready_put": _RESERVE,
    "reserve.rf_mine_put": _RESERVE,
    "reserve.return_put": _RESERVE,
    "reserve.code_show": _RESERVE,
    "reserve.code_shown": _RESERVE,
    "reserve.code_renew": _RESERVE,
    "reserve.code_mail": _RESERVE,
    "reserve.dns_provider_next": _RESERVE,
    "reserve.dns_token_put": _RESERVE,
    "reserve.dns_check": _RESERVE,
    "reserve.invite": _RESERVE,
    "reserve.invite_message_put": _RESERVE,
    "reserve.pair_code": _RESERVE,
    "reserve.invite_cancel": _RESERVE,
    "reserve.accept_check": Rule(roles=ADMINS, via=_CHAT),
    "reserve.accept_go": _RESERVE,
    "reserve.unpair": _RESERVE,
    "reserve.peer_admin": Rule(roles=STAFF, via=_CHAT),
    "reserve.code_prompt": Rule(roles=STAFF, via=_CHAT),
    "reserve.peer_admin_opened": Rule(roles=frozenset({"peer_admin"}), via=_CHAT, fenced=True),
    "reserve.gw_sections": _OWN,
    "reserve.gw_snapshot_in": _OWN,
    "reserve.after_gateway_change": _OWN,
    "reserve.spare": _OWN,
    # settings: настройки установки читает и пишет администратор (у сервера и у шлюза)
    "settings.get": Rule(roles=ADMINS),
    "settings.set": Rule(roles=ADMINS),
    # channels.telegram: передачу канала ведут переезд и возврат пользователей — модули своего процесса
    "channels.telegram.prepare": _OWN,
    "channels.telegram.hand": _OWN,
    "channels.telegram.take": _OWN,
    "channels.telegram.check": _OWN,
}
