"""server.py — сборка роли сервера AWG (правила сборки — шапка пакета `roles`)."""
from __future__ import annotations

from awgbot.agent.access import build as access_build, model as access_model, needs as access_needs
from awgbot.agent.backups import build as backups_build, serves as backups_serves
from awgbot.agent.backups._host import core as backups_core
from awgbot.agent.blocks import build as blocks_build, needs as blocks_needs, serves as blocks_serves
from awgbot.agent.blocks._host import core as blocks_core
from awgbot.agent.channels.telegram import api as telegram_api, build as telegram_build
from awgbot.agent.channels.telegram import serves as telegram_serves
from awgbot.agent.channels.telegram._host import core as telegram_core
from awgbot.agent.configs import build as configs_build, needs as configs_needs
from awgbot.agent.devices import build as devices_build, needs as devices_needs, serves as devices_serves
from awgbot.agent.firewall import build as firewall_build, needs as firewall_needs, serves as firewall_serves
from awgbot.agent.firewall import _net as firewall_net
from awgbot.agent.firewall._host import core as firewall_core
from awgbot.agent.health import build as health_build
from awgbot.agent.health._host import core as health_core
from awgbot.agent.identity import build as identity_build, needs as identity_needs, serves as identity_serves
from awgbot.agent.kernel import schema as kschema
from awgbot.agent.kernel.host import HostClient
from awgbot.agent.kernel.secretfile import PATH_IN_PART, EnvFile
from awgbot.agent.kernel.wiring import AssemblyError, Base, Bind, Built, Plug, Solo, Writes
from awgbot.agent.migration import build as migration_build, serves as migration_serves
from awgbot.agent.migration._host import core as migration_core
from awgbot.agent.notify.eventq import build as eventq_build, needs as eventq_needs, serves as eventq_serves
from awgbot.agent.notify.mail import build as mail_build, needs as mail_needs, serves as mail_serves
from awgbot.agent.notify.mail._net import Smtp
from awgbot.agent.peers import build as peers_build, needs as peers_needs, serves as peers_serves
from awgbot.agent.peers._host import core as peers_core
from awgbot.agent.people import build as people_build, serves as people_serves
from awgbot.agent.resolver import build as resolver_build
from awgbot.agent.resolver._host import core as resolver_core
from awgbot.agent.resolver._net import Udp53
from awgbot.agent.roles import Assembled, Site, _apis, _based, _models, _served, defs
from awgbot.agent.routing import build as routing_build, needs as routing_needs, serves as routing_serves
from awgbot.agent.routing._host import core as routing_core
from awgbot.agent.routing._net import Web
from awgbot.agent.settings import build as settings_build, model as settings_model
from awgbot.agent.settings import needs as settings_needs, serves as settings_serves
from awgbot.agent.slots import build as slots_build, model as slots_model, needs as slots_needs
from awgbot.agent.slots import serves as slots_serves
from awgbot.agent.slots import _net as slots_net
from awgbot.agent.slots._host import core as slots_core
from awgbot.agent.slots.channel.transport import Tcp
from awgbot.agent.sshaccess import build as sshaccess_build, serves as sshaccess_serves
from awgbot.agent.sshaccess._host import core as sshaccess_core
from awgbot.agent.subscription import build as subscription_build, serves as subscription_serves
from awgbot.agent.traffic import build as traffic_build, needs as traffic_needs, serves as traffic_serves
from awgbot.agent.traffic._host import core as traffic_core
from awgbot.agent.updates import build as updates_build, serves as updates_serves
from awgbot.agent.updates._host import core as updates_core
from awgbot.agent.updates._net import GitHub
from awgbot.agent.users import build as users_build, needs as users_needs, serves as users_serves
from awgbot.render.mail import WORDS as mail_words


def server(base: Base, host: HostClient, site: Site) -> Assembled:
    """Сервер AWG. Каталоги — из `site`, оба обязательны: не назван каталог данных или каталог частей — отказ
    `AssemblyError` до первого модуля. На каталоге данных стоят метки установщика (`updates`), маркеры итога
    восстановления и следы интерфейса восстановленной копии (`backups`), каталог копий (вложения почты и снимки
    копий — один), фиды локальной сети (`slots`), ждущие части интерфейса бота (модуль канала); на каталоге
    частей — файлы настроек (наблюдатель правок руками у `settings`, копия у `backups`) и файл секретов агента
    (токены ботов шлюзов у `slots`). Таблица правил — `access.model.table` по объявлениям роли; последняя
    привязка — `settings` получает порт `Owners` над проверками и реакциями настроек всех `Built`;
    `site.files` — принятые значения настроек, только модулю `settings` (то же ядро настроек, что `base.conf`).
    Адаптера бота может не быть (установка «настроить позже»): сборка от этого не зависит — разница только в
    факте `adapter().on` модуля канала. Пары нет — `writes.put(Solo())`."""
    data, conf = site.data_dir, site.conf_dir
    if data is None or conf is None:
        raise AssemblyError("сборке сервера не назван " + ("каталог данных агента" if data is None
                                                           else "каталог частей"))
    found = defs("server")
    of = _based(base, site.queue)                        # основание модуля: выпуск только своих событий
    rules = access_model.table(_apis(found))
    copies = data / backups_build.COPIES                 # один каталог копий: вложения почты и снимки копий
    writes: Bind[Writes] = Bind("kernel.writes")
    actors: Bind[access_needs.Actors] = Bind("access.actors")
    access_owners: Bind[access_needs.Owners] = Bind("access.owners")
    access = access_build.build(of("access"), rules=rules, actors=actors, owners=access_owners)
    invites: Bind[identity_needs.Completes] = Bind("identity.completes.profile")
    handovers: Bind[identity_needs.Completes] = Bind("identity.completes.holder")
    admin_profile: Bind[identity_needs.AdminProfile] = Bind("identity.admin_profile")
    identity = identity_build.build(of("identity"), access=access.api, completes={"profile": invites, "holder": handovers},
                                    admin_profile=admin_profile)
    owners: Bind[settings_needs.Owners] = Bind("settings.owners")
    settings = settings_build.build(of("settings"), declared=settings_model.collect(_models(found)), owners=owners,
                                    table=site.files, root=conf, changed=site.setting_changed)
    mailer: Bind[eventq_needs.Mailer] = Bind("notify.eventq.mailer")
    presence: Bind[eventq_needs.Presence] = Bind("notify.eventq.presence")
    dialog: Bind[eventq_needs.Dialog] = Bind("notify.eventq.dialog")
    sources: Bind[eventq_needs.Sources] = Bind("notify.eventq.sources")
    eventq = eventq_build.build(of("notify.eventq"), queue=site.queue, mailer=mailer, presence=presence, dialog=dialog,
                                identity=identity.api, sources=sources,
                                # чьи записи шлюз вправе прислать: модули его роли, у которых есть события
                                foreign=tuple(d.name for d in defs("gateway") if d.events is not None))
    egress: Bind[mail_needs.Egress] = Bind("notify.mail.egress")
    mail = mail_build.build(of("notify.mail"), net=Smtp(), egress=egress, words=mail_words, copies=copies)
    ui: Plug[telegram_api.Ui] = Plug(telegram_serves.NoUi())
    telegram = telegram_build.build(of(telegram_build.NAME), host=telegram_core.Core(host), ui=ui, ui_dir=data / telegram_build.UI_WAIT)
    health = health_build.build(of("health"), host=health_core.Core(host))
    dependents: Bind[tuple[users_needs.Dependents, ...]] = Bind("users.dependents")
    users = users_build.build(of("users"), identity=identity.api, access=access.api, dependents=dependents)
    peering: Bind[devices_needs.Peering] = Bind("devices.peering")
    lifecycle: Bind[tuple[devices_needs.Lifecycle, ...]] = Bind("devices.lifecycle")
    relocation: Bind[devices_needs.Relocation] = Bind("devices.relocation")
    reserved: Bind[devices_needs.Reserved] = Bind("devices.reserved")
    devices = devices_build.build(of("devices"), users=users.api, identity=identity.api, access=access.api,
                                  peering=peering, lifecycle=lifecycle, relocation=relocation, reserved=reserved)
    window: Bind[peers_needs.Window] = Bind("peers.window")
    peers = peers_build.build(of("peers"), host=peers_core.Core(host), devices=devices.api, window=window)
    resolver = resolver_build.build(of("resolver"), host=resolver_core.Core(host), peers=peers.api, net=Udp53())
    lan: Bind[configs_needs.Lan] = Bind("configs.lan")
    generation: Bind[configs_needs.Generation] = Bind("configs.generation")
    configs = configs_build.build(of("configs"), devices=devices.api, users=users.api, peers=peers.api,
                                  resolver=resolver.api, lan=lan, generation=generation)
    pauses: Bind[blocks_needs.Pauses] = Bind("blocks.pauses")
    blocks = blocks_build.build(of("blocks"), host=blocks_core.Core(host), users=users.api, devices=devices.api,
                                access=access.api, pauses=pauses)
    links: Bind[traffic_needs.Links] = Bind("traffic.links")
    traffic = traffic_build.build(of("traffic"), host=traffic_core.Core(host), users=users.api, devices=devices.api,
                                  peers=peers.api, health=health.api, blocks=blocks.api, links=links)
    subscription = subscription_build.build(of("subscription"), users=users.api, devices=devices.api, blocks=blocks.api,
                                            traffic=traffic.api, mail=mail.api, access=access.api, words=mail_words)
    people = people_build.build(of("people"), users=users.api, devices=devices.api, blocks=blocks.api, traffic=traffic.api,
                                subscription=subscription.api, identity=identity.api)
    slots_traffic: Bind[slots_needs.Traffic] = Bind("slots.traffic")
    slots_policy: Bind[slots_needs.Policy] = Bind("slots.policy")
    slots_filter: Bind[slots_needs.Filter] = Bind("slots.filter")
    slots_releases: Bind[slots_needs.Releases] = Bind("slots.releases")
    slots_riders: Bind[tuple[slots_needs.Rider, ...]] = Bind("slots.riders")
    slot_secrets = [s.key for s in (*slots_model.BOT_TOKENS, *slots_model.JOIN_BOT_TOKENS)]
    slots = slots_build.build(of("slots"), host=slots_core.Core(host),
                              secrets=EnvFile(conf / PATH_IN_PART, slot_secrets, read_only=site.read_only),
                              identity=identity.api, mail=mail.api, eventq=eventq.api, settings_api=settings.api, telegram=telegram.api,
                              health=health.api, users=users.api, devices=devices.api, peers=peers.api,
                              resolver=resolver.api, configs=configs.api, traffic=slots_traffic,
                              policy=slots_policy, filter=slots_filter, releases=slots_releases, riders=slots_riders,
                              feeds_path=data / slots_build.FEEDS, names=slots_net.Dns(), transport=Tcp())
    nat: Bind[routing_needs.Nat] = Bind("routing.nat")
    provisioning: Bind[routing_needs.Provisioning] = Bind("routing.provisioning")
    routing = routing_build.build(of("routing"), host=routing_core.Core(host), users=users.api, devices=devices.api,
                                  slots=slots.api, resolver=resolver.api, peers=peers.api, configs=configs.api,
                                  health=health.api, mail=mail.api, nat=nat, provisioning=provisioning, net=Web())
    sshd: Bind[firewall_needs.Sshd] = Bind("firewall.sshd")
    firewall = firewall_build.build(of("firewall"), host=firewall_core.Core(host), devices=devices.api, peers=peers.api,
                                    resolver=resolver.api, slots=slots.api, sshd=sshd, names=firewall_net.Dns())
    sshaccess = sshaccess_build.build(of("sshaccess"), host=sshaccess_core.Core(host), firewall=firewall.api)
    migration = migration_build.build(of("migration"), host=migration_core.Core(host), peers=peers.api, devices=devices.api,
                                      users=users.api, traffic=traffic.api, resolver=resolver.api,
                                      configs=configs.api, slots=slots.api, identity=identity.api,
                                      sshaccess=sshaccess.api)
    updates = updates_build.build(of("updates"), host=updates_core.Core(host, data), net=GitHub(), slots=slots.api,
                                  routing=routing.api, migration=migration.api, telegram=telegram.api)
    backups = backups_build.build(of("backups"), host=backups_core.Core(host), identity=identity.api, mail=mail.api,
                                  telegram=telegram.api, slots=slots.api, peers=peers.api, updates=updates.api,
                                  configs=configs.api, words=mail_words, data=data, copies=copies, conf_root=conf,
                                  routing=routing.api,
                                  schema=tuple(s for t in kschema.collect(found) for s in t.statements))

    # ── привязка портов нижних: исполнения — классы serves.py верхних; пары нет — `Solo` ──
    writes.put(Solo())
    actors.put(identity_serves.Actors(identity.api))
    access_owners.put(devices_serves.Owners(devices.api))
    invites.put(people_serves.Invites(people.api))
    handovers.put(devices_serves.Handovers(devices.api))
    admin_profile.put(users_serves.AdminProfile(users.api))
    mailer.put(mail_serves.Mailer(mail.api, egress, mail_words))
    presence.put(eventq_serves.Always())
    dialog.put(telegram_serves.Dialog(telegram.api))
    egress.put(mail_serves.Always())
    dependents.put((devices_serves.Dependents(devices.api), blocks_serves.Dependents(blocks.api),
                    traffic_serves.Dependents(traffic.api), subscription_serves.Dependents(subscription.api),
                    routing_serves.Dependents(routing.api)))
    pauses.put(subscription_serves.Pauses(subscription.api))
    peering.put(peers_serves.Peering(peers.api))
    lifecycle.put((blocks_serves.Lifecycle(blocks.api), traffic_serves.Lifecycle(traffic.api),
                   slots_serves.Lifecycle(slots.api), routing_serves.Lifecycle(routing.api)))
    relocation.put(migration_serves.Relocation(migration.api))
    reserved.put(slots_serves.Reserved(slots.api))
    sources.put(slots_serves.Sources(slots.api))
    window.put(migration_serves.Window(migration.api))
    lan.put(slots_serves.Lan(slots.api))
    generation.put(migration_serves.Generation(migration.api))
    links.put(routing_serves.Links(routing.api))
    slots_traffic.put(routing_serves.Traffic(routing.api))
    slots_policy.put(routing_serves.Policy(routing.api))
    slots_filter.put(firewall_serves.Filter(firewall.api))
    slots_releases.put(updates_serves.Releases(updates.api))
    slots_riders.put((updates_serves.Rider(updates.api), backups_serves.Rider(backups.api)))
    nat.put(firewall_serves.Nat(firewall.api))
    provisioning.put(backups_serves.Provisioning(backups.api))
    sshd.put(sshaccess_serves.Sshd(sshaccess.api))
    built: tuple[Built[object], ...] = (
        access, identity, settings, eventq, mail, telegram, health, users, devices, peers, resolver, configs,
        blocks, traffic, subscription, people, slots, routing, firewall, sshaccess, migration, updates, backups)
    owners.put(settings_serves.Owners.of(built))
    return Assembled("server", base, built, rules, _served(found, "server"), writes, ui,
                     access_build.guard(access))


__all__ = ["server"]
