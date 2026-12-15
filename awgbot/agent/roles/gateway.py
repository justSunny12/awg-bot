"""gateway.py — сборка роли шлюза (правила сборки — шапка пакета `roles`)."""
from __future__ import annotations

from awgbot.agent.access import build as access_build, model as access_model
from awgbot.agent.access import needs as access_needs, serves as access_serves
from awgbot.agent.channels.telegram import api as telegram_api, build as telegram_build
from awgbot.agent.channels.telegram import serves as telegram_serves
from awgbot.agent.channels.telegram._host import core as telegram_core
from awgbot.agent.gw.ask import build as ask_build, needs as ask_needs
from awgbot.agent.gw.calls import part as calls_part
from awgbot.agent.gw.cfg import build as cfg_build, serves as cfg_serves
from awgbot.agent.gw.channel import build as channel_build, needs as channel_needs
from awgbot.agent.gw.host import build as gwhost_build
from awgbot.agent.gw.host._host import core as gwhost_core
from awgbot.agent.gw.join import build as join_build, needs as join_needs, serves as join_serves
from awgbot.agent.gw.keep import build as keep_build, serves as keep_serves
from awgbot.agent.gw.lan import build as lan_build, serves as lan_serves
from awgbot.agent.gw.lan._host import core as lan_core
from awgbot.agent.gw.mon import build as mon_build, serves as mon_serves
from awgbot.agent.gw.mon._host import core as mon_core
from awgbot.agent.gw.own import build as own_build, serves as own_serves
from awgbot.agent.gw.own._host import core as own_core
from awgbot.agent.gw.rekey import build as rekey_build, needs as rekey_needs, serves as rekey_serves
from awgbot.agent.gw.sshaccess import build as gwssh_build, names as gwssh_names
from awgbot.agent.gw.sshaccess._host import core as gwssh_core
from awgbot.agent.gw.svc import build as svc_build, serves as svc_serves
from awgbot.agent.gw.svc._host import core as svc_core
from awgbot.agent.gw.upd import build as upd_build, serves as upd_serves
from awgbot.agent.health import build as health_build
from awgbot.agent.health._host import core as health_core
from awgbot.agent.identity import build as identity_build, needs as identity_needs, serves as identity_serves
from awgbot.agent.kernel.host import HostClient
from awgbot.agent.kernel.wiring import Base, Bind, Built, Plug, Solo, Writes
from awgbot.agent.notify.eventq import build as eventq_build, needs as eventq_needs
from awgbot.agent.notify.mail import build as mail_build, needs as mail_needs, serves as mail_serves
from awgbot.agent.notify.mail._net import Smtp
from awgbot.agent.roles import Assembled, Site, _apis, _based, _models, _served, defs
from awgbot.agent.settings import build as settings_build, model as settings_model
from awgbot.agent.settings import needs as settings_needs, serves as settings_serves
from awgbot.agent.updates import build as updates_build, needs as updates_needs
from awgbot.agent.updates._host import core as updates_core
from awgbot.agent.updates._net import GitHub
from awgbot.common import dnsauth
from awgbot.render.mail import WORDS as mail_words


def gateway(base: Base, host: HostClient, site: Site) -> Assembled:
    """Шлюз: те же конструкторы модулей области «сервис», пары нет — `writes.put(Solo())`,
    порты пары — исполнения «пары нет» их владельцев; порт `notify.mail.Egress` — исполнение
    `gw/mon/serves.py::Egress` (живая проба выхода наружу). Адаптер Telegram выключен — шлюз «без
    бота»: разница только в факте `channels.telegram.adapter().on`, отдельной сборки нет.
    Перезапуска агента после сопряжения и нового токена нет."""
    found = defs("gateway")
    of = _based(base, site.queue)                        # основание модуля: выпуск только своих событий
    rules = access_model.table(_apis(found))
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
                                    table=site.files, root=site.conf_dir, changed=site.setting_changed)
    mailer: Bind[eventq_needs.Mailer] = Bind("notify.eventq.mailer")
    presence: Bind[eventq_needs.Presence] = Bind("notify.eventq.presence")
    dialog: Bind[eventq_needs.Dialog] = Bind("notify.eventq.dialog")
    eventq = eventq_build.build(of("notify.eventq"), queue=site.queue, mailer=mailer, presence=presence, dialog=dialog,
                                identity=identity.api)
    egress: Bind[mail_needs.Egress] = Bind("notify.mail.egress")
    mail = mail_build.build(of("notify.mail"), net=Smtp(), egress=egress, words=mail_words)
    ui: Plug[telegram_api.Ui] = Plug(telegram_serves.NoUi())
    # восстановления копии у шлюза нет — частям интерфейса ждать бота неоткуда: каталога ожидания нет
    telegram = telegram_build.build(of(telegram_build.NAME), host=telegram_core.Core(host), ui=ui, ui_dir=None)
    # период такта `monitor` — настройка планировщика: модулю её читать не своим объявлением
    health = health_build.build(of("health"), host=health_core.Core(host),
                                period=lambda: 60 * int(base.conf.get(settings_model.MONITOR_MINUTES)))
    # слотов, маршрутизации и переезда у шлюза нет — «нет» по месту, не умолчанием сборки; сессию с сервером для
    # уборки снимка знает канал, который собирается позже, — порт поздней привязкой
    sweep: Bind[updates_needs.SweepGate] = Bind("updates.sweep")
    updates = updates_build.build(of("updates"), host=updates_core.Core(host, site.data_dir), net=GitHub(), slots=None,
                                  routing=None, migration=None, telegram=telegram.api, sweep=sweep)
    gw_host, peers = gwhost_build.build(of("gw.host"), host=gwhost_core.Core(host), net=dnsauth.Names())
    askers: Bind[tuple[ask_needs.Asker, ...]] = Bind("gw.ask.askers")
    ask = ask_build.build(of("gw.ask"), askers=askers, queue=site.queue)
    parts: Bind[tuple[channel_needs.Part, ...]] = Bind("gw.channel.parts")
    channel = channel_build.build(of("gw.channel"), host=gw_host.api, updates=updates.api, parts=parts)
    gw_ssh, sshaccess, firewall = gwssh_build.build(of("gw.sshaccess"), host=gwssh_core.Core(host), gwhost=gw_host.api,
                                                    names=gwssh_names.Dns())
    lan = lan_build.build(of("gw.lan"), host=lan_core.Core(host), gwhost=gw_host.api, channel=channel.api)
    own = own_build.build(of("gw.own"), host=own_core.Core(host), gwhost=gw_host.api, channel=channel.api)
    svc = svc_build.build(of("gw.svc"), host=svc_core.Core(host), gwhost=gw_host.api, channel=channel.api)

    rekey_join: Bind[rekey_needs.JoinSide] = Bind("gw.rekey.join")
    rekey = rekey_build.build(of("gw.rekey"), host=gw_host.api, ask=ask.api, channel=channel.api, join=rekey_join)
    join_past: Bind[tuple[join_needs.Past, ...]] = Bind("gw.join.past")
    join = join_build.build(of("gw.join"), host=gw_host.api, rekey=rekey.api, channel=channel.api, identity=identity.api,
                            past=join_past, fresh=site.fresh)
    cfg = cfg_build.build(of("gw.cfg"), host=gw_host.api, join=join.api, ask=ask.api,
                          channel=channel.api, identity=identity.api, mail=mail.api, telegram=telegram.api)
    keep = keep_build.build(of("gw.keep"), host=gw_host.api, kept=settings.api, ssh=gw_ssh.api, mail=mail.api, cfg=cfg.api,
                            join=join.api, ask=ask.api, channel=channel.api)
    upd = upd_build.build(of("gw.upd"), updates=updates.api, rekey=rekey.api, channel=channel.api)
    # вызовы агента от сервера: часть канала, диспетчер ставит провод агента в `calls_seat`
    calls_seat = calls_part.seat()
    calls = calls_part.Part(channel=channel.api, identity=identity.api, seat=calls_seat)
    mon = mon_build.build(of("gw.mon"), host=mon_core.Core(host), gwhost=gw_host.api, channel=channel.api,
                          sshaccess=gw_ssh.api, lan=lan.api, own=own.api, svc=svc.api, cfg=cfg.api,
                          keep=keep.api, health=health.api, updates=updates.api, eventq=eventq.api,
                          telegram=telegram.api, identity=identity.api)

    # ── привязка портов нижних: исполнения — классы serves.py верхних; пары нет — исполнения владельцев ──
    writes.put(Solo())
    actors.put(identity_serves.Actors(identity.api))
    access_owners.put(access_serves.NoOwners())
    invites.put(identity_serves.NoCompletes())
    handovers.put(identity_serves.NoCompletes())
    admin_profile.put(identity_serves.NoAdminProfile())
    mailer.put(mail_serves.Mailer(mail.api, egress, mail_words))
    presence.put(mon_serves.Presence(mon.api))
    dialog.put(telegram_serves.Dialog(telegram.api))
    egress.put(mon_serves.Egress(mon.api))
    askers.put((rekey_serves.Asker(rekey.api), cfg_serves.Asker(cfg.api), keep_serves.Asker(keep.api)))
    parts.put((lan_serves.Part(lan.api), own_serves.Part(own.api), svc_serves.Part(svc.api),
               rekey_serves.Part(rekey.api), join_serves.Part(join.api), cfg_serves.Part(cfg.api), keep_serves.Part(keep.api), upd_serves.Part(upd.api),
               calls))
    rekey_join.put(join_serves.JoinSide(join.api))
    sweep.put(upd_serves.SweepGate(upd.api))
    join_past.put((cfg_serves.Past(cfg.api), keep_serves.Past(keep.api)))
    built: tuple[Built[object], ...] = (
        access, identity, settings, eventq, mail, telegram, health, updates,
        gw_host, peers, ask, channel, gw_ssh, sshaccess, firewall, lan, own, svc, rekey, join, cfg, keep, upd,
        mon)
    owners.put(settings_serves.Owners.of(built))
    return Assembled("gateway", base, built, rules, _served(found, "gateway"), writes, ui,
                     access_build.guard(access), calls=calls_seat)


__all__ = ["gateway"]
