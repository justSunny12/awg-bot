"""_start.py — когорта, включение рычага, рождение двойников."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final, Optional

from awgbot.agent.enums import FriendStatus
from awgbot.agent.migration._common import (LEVER, LIVE_DAYS, READY_ANNOUNCED, STATE_KEY, STATE_RUNNING,
                                            MigrationStart, ServiceErrorMigration, log)
from awgbot.agent.migration._ports import Conflict, HostError
from awgbot.agent.migration.model import CONFLICT, PEER, RESOLVER

if TYPE_CHECKING:
    from awgbot.agent.migration.ops import Migration

# шаг рождения двойника, чей отказ уходит исключением соседа как есть (см. `birth_twin`)
REFUSED_RESERVE: Final = "reserve"
REFUSED_PEER: Final = PEER


# ── когорта ──────────────────────────────────────────────────────────────────

def is_live(m: Migration, dev: Any) -> bool:
    """Хендшейк не старше LIVE_DAYS. Опора — device_traffic.last_handshake:
    он персистентный и намеренно «не затирается пустым», то есть переживает
    пересоздание интерфейса. Живой сигнал из ядра для этого не годится — он
    обнуляется вместе с интерфейсом."""
    hs = dev.last_handshake
    if not hs:
        return False
    return (m.clock.now().timestamp() - int(hs)) <= LIVE_DAYS * 86400


def migratable(m: Migration) -> list[Any]:
    """Устройства, которым положен двойник: все, КРОМЕ карантина.

    Мёртвым двойники тоже нужны: переезд задуман бесшовным, отказаться от
    него нельзя, а оживший пир должен найти себя на новом интерфейсе без
    отдельного вмешательства.

    Карантин исключён по существу: у подхваченных с сервера пиров нет
    приватного ключа, генерить им конфиг нечем, и они вообще не наши.
    """
    service_id = m.p.devices.service_client_id()
    return [d for d in m.p.devices.all()
            if d.client_id != service_id
            and d.twin_of is None
            and m.p.peers.iface_of(d.iface) != m.p.setup.migration_interface()
            and d.private_key]


# ── включение рычага ─────────────────────────────────────────────────────────

def start_preview(m: Migration) -> tuple[int, int, int]:
    """Что произойдёт при включении: (профилей, устройств в когорте,
    сколько профилей предстоит создать). НИЧЕГО не меняет.

    Когорта считается ровно так же, как её заморозит старт, — иначе
    подтверждение обещало бы один знаменатель, а прогресс показывал другой.
    Уже замороженную (повтор после сбоя) берём как есть, не пересобирая.
    """
    origins = migratable(m)
    frozen = m.p.devices.cohort_ids()
    live = ([d for d in origins if d.id in frozen] if frozen
            else [d for d in origins if is_live(m, d)])
    existing = m.p.devices.twins_by_origin()
    to_birth = sum(1 for d in origins if d.id not in existing)
    return len({d.client_id for d in live}), len(live), to_birth


def start(m: Migration) -> MigrationStart:
    """Включить рычаг: заморозить когорту и родить двойников.

    ИДЕМПОТЕНТНО. Рождение N двойников — это N раз «сгенерировать ключи →
    выделить адрес → записать в БД → добавить пира», а не одна транзакция.
    Сбой на середине (сервер моргнул, адреса кончились) обязан лечиться
    повторным включением: докидываем тех, у кого двойника ещё нет, по
    twin_of, ничего не задваивая.

    Параллельный вызов (двойное нажатие) — отказ, не второй заход: оба
    читали бы один и тот же список «без двойника» и рожали бы каждому по
    два. Пока пользователи на резерве — тоже отказ: двойники родились бы
    в базе, которой сейчас не верят.
    """
    m.p.reserve.refuse_if_away()
    with LEVER("запускается"):
        return _start_locked(m)


def _start_locked(m: Migration) -> MigrationStart:
    if not m.p.hooks.available():
        raise ServiceErrorMigration("Переезд не настроен: не заполнены ключи в app.yaml")
    # Свой DNS двойников — ДО рождения: конфиг двойника рождается с этим
    # адресом, и выдать его раньше, чем на нём кто-то отвечает, нельзя.
    try:
        m.p.resolver.on_start(m.p.setup.migration_subnet_prefix())
    except Exception as e:                                # noqa: BLE001
        raise ServiceErrorMigration(f"резолвер пользователей на новом интерфейсе не запущен: {e}", why=RESOLVER,
                                    data={"detail": str(e)})

    origins = migratable(m)
    existing = m.p.devices.twins_by_origin()
    res = MigrationStart()

    # Когорту замораживаем ПЕРВЫМ делом и только при первом включении:
    # повторный заход после сбоя не должен пересобрать её по свежим
    # хендшейкам — за это время кто-то мог ожить или замолчать, и
    # знаменатель поехал бы.
    if not m.p.devices.cohort_ids():
        live = [d for d in origins if is_live(m, d)]
        m.p.devices.cohort_set([d.id for d in live])
        res.cohort_devices = len(live)
        res.cohort_clients = len({d.client_id for d in live})
    else:
        ids = m.p.devices.cohort_ids()
        res.cohort_devices = len(ids)
        res.cohort_clients = len({d.client_id for d in origins if d.id in ids})

    owners: dict[int, str] = {}                           # имя профиля — один запрос на профиль
    for dev in origins:
        if dev.id in existing:
            res.already += 1
            continue
        try:
            m._birth_twin(dev)
            res.born += 1
        except Exception as e:                            # noqa: BLE001
            log.warning("migration: двойник для %s (id=%s) не создан: %s",
                        dev.name, dev.id, e)
            if dev.client_id not in owners:
                owner = m.p.devices.client(dev.client_id)
                owners[dev.client_id] = owner.name if owner else "?"
            res.failed.append(f"{owners[dev.client_id]} — {dev.name}")   # чьё — видно в итоге и снимке
            res.failed_names.append((owners[dev.client_id], dev.name))

    if res.born == 0 and res.already == 0 and res.failed:
        # Не родился НИ ОДИН, и опереться не на что — рычаг не включаем.
        # Когорту размораживаем: она заморожена этим же заходом, а к
        # следующей попытке состав живых мог измениться.
        m.p.devices.cohort_clear()
        res.started = False
        return res

    m.store.put(STATE_KEY, STATE_RUNNING)
    m.store.put(READY_ANNOUNCED, "")                      # следующий переезд доложит сам
    # Админ переезжает первым и проверяет собой всю затею — SSH-фильтр
    # обязан знать его новый адрес ДО того, как он переимпортирует конфиг.
    m.p.sshaccess.reconcile()
    return res


def birth_twin(m: Migration, dev: Any, *, refused_at: Optional[list[str]] = None) -> int:
    """Родить двойника одному устройству — копию по всему, кроме транспорта.

    Каждая неперенесённая строка это молчаливая регрессия, а не заметный
    отказ: человек подключается, всё «работает», и только потом выясняется,
    что режим выключился, лимит пропал или друг потерял доступ.

    Отказ резерва и отказ пира уходят исключением соседа как есть — их ловят
    вызывающие прежнего слоя; `refused_at` (если дан) получает шаг, чей это
    отказ (`REFUSED_RESERVE`, `REFUSED_PEER`), — по нему договор даёт код, не
    разбирая чужих исключений.
    """
    iface = m.p.setup.migration_interface()
    with m.p.peers.mutation_lock():
        # Под тем же замком, что и запись: список «без двойника» читался до
        # него, и второй поток (заведение устройства в окне, повторное
        # включение) мог родить двойника первым. Уникальный индекс по
        # twin_of отказал бы в create_device — но уже после выделения адреса
        # и ключей, и с IntegrityError вместо ответа «двойник уже есть».
        have = m.p.devices.twins_by_origin().get(dev.id)
        if have is not None:
            log.info("migration: двойник для %s (id=%s) уже есть (id=%s)", dev.name, dev.id, have)
            return have
        occupied_live = m.p.peers.occupied(iface)
        # Второй интерфейс ставит awg-server-init.sh: сервер на .1 всегда,
        # даже если у первого (прежняя раскладка) он на .0 и ip_host_start=1
        ip = m.p.devices.allocate_ip(
            subnet_prefix=m.p.setup.migration_subnet_prefix(),
            occupied_extra=occupied_live,
            start_host=max(int(m.p.setup.ip_host_start()), 2),
            end_host=m.p.setup.ip_host_end(),
        )
        priv, pub = m.p.peers.keypair()
        psk = m.p.peers.psk(iface)
        try:
            new_id = m.p.devices.create_twin(
                dev.client_id, dev.name, pub, psk, ip, private_key=priv,
                traffic_limit=dev.traffic_limit,
                iface=iface, twin_of=dev.id,
                # Заблокированный обязан родиться заблокированным: ждать
                # ближайшего reconcile_blocks значило бы подарить окно в
                # минуты, за которое переезд оказывается амнистией.
                block_reason=int(dev.block_reason),
            )
        except Conflict as e:
            refused = m.p.reserve.refusal(e.cause)
            if refused is not None:                        # следование: решения пишет бот на резерве
                if refused_at is not None:
                    refused_at.append(REFUSED_RESERVE)
                raise refused from e.cause
            raise ServiceErrorMigration(f"конфликт сетевых адресов: {e}", why=CONFLICT)
        step = ""
        try:
            # флаг маршрутизации — внутри блока отката: отказ записи оставлял
            # строку двойника без пира, и повторное включение считало её «есть»
            m.p.devices.update(new_id, routing_on=int(dev.routing_on))
            step = REFUSED_PEER
            m.p.peers.add(pub, psk, ip, iface)
        except Exception:                                 # noqa: BLE001
            m.p.devices.delete(new_id, None)              # откат, не архив
            if step and refused_at is not None:           # после отката: его отказ — уже не отказ пира
                refused_at.append(step)
            raise
        # Инвайт-код переносится ПОСЛЕ пира: раньше он стирался у оригинала
        # до add_peer, и откат оставлял ссылку друга мёртвой
        inherit_friend(m, dev, new_id)
    if int(dev.block_reason) != 0:
        try:
            m.p.gate.close(ip)
        except HostError:
            pass                                          # доберёт reconcile_blocks
    return new_id


def dedup_twins(m: Migration) -> int:
    """Старт: у исходного устройства больше одного двойника (параллельные
    включения рычага прежних выпусков) — оставить одного, остальных убрать,
    после чего база ставит уникальный индекс по twin_of.

    Остаётся двойник с самым свежим рукопожатием, при равенстве — старший.
    Лишний без рукопожатия — на нём никого не было: пир снимается, строка
    удаляется (не архив — это не устройство человека, а след гонки). Лишний
    С рукопожатием — на нём кто-то сидит: его не роняем и не прячем, а
    отцепляем от пары (twin_of пусто): он остаётся обычным устройством на
    новом интерфейсе, виден в списках, и человек решает, какой из двух
    оставить; в журнал — поимённо. Возвращает число убранных и отцепленных."""
    groups = m.p.devices.twin_duplicates()
    if not groups:
        return 0
    fixed = 0
    for origin_id, twin_ids in groups.items():
        twins = [t for t in (m.p.devices.device(i) for i in twin_ids) if t is not None]
        if len(twins) < 2:
            continue
        keep = max(twins, key=lambda t: (int(t.last_handshake or 0), -t.id))
        for extra in twins:
            if extra.id == keep.id:
                continue
            if extra.last_handshake:
                m.p.devices.update(extra.id, twin_of=None)
                log.warning("переезд: лишний двойник %s (id=%s) исходного id=%s с рукопожатием — "
                            "отцеплен от пары, остался устройством на %s; двойник пары — id=%s",
                            extra.name, extra.id, origin_id, m.p.peers.iface_of(extra.iface), keep.id)
                fixed += 1
                continue
            try:
                m.p.peers.remove(extra.public_key, m.p.peers.iface_of(extra.iface))
            except HostError as e:
                log.warning("переезд: лишний двойник %s (id=%s) не снят с сервера, оставлен до "
                            "следующего старта: %s", extra.name, extra.id, e)
                continue
            if int(extra.block_reason) != 0:
                try:
                    m.p.gate.open(extra.address)
                except HostError:
                    pass                                  # доберёт reconcile_blocks(prune)
            m.p.devices.delete(extra.id, None)
            log.warning("переезд: лишний двойник %s (id=%s) исходного id=%s без рукопожатия убран; "
                        "двойник пары — id=%s", extra.name, extra.id, origin_id, keep.id)
            fixed += 1
    m.p.devices.ensure_twin_unique()
    return fixed


def inherit_friend(m: Migration, dev: Any, new_id: int) -> None:
    """Гостевой доступ у двойника.

    Активная связь КОПИРУЕТСЯ — друг остаётся другом того же устройства.

    Невыбранный инвайт-код ПЕРЕНОСИТСЯ, а не копируется: поиск устройства по
    коду делает fetchone по неуникальной колонке, и с двумя строками под
    одним кодом активация попала бы в неопределённую из них. Отказ был бы
    отложенным и необъяснимым — всплыл бы, когда человек наконец нажмёт на
    присланную ссылку.
    """
    if not dev.friend_status:
        return
    if dev.friend_status == FriendStatus.ACTIVE:
        # держатель — тот же: set_device_holder снимает
        # приглашение, а у двойника его и нет
        m.p.devices.set_holder(new_id, dev.holder_client_id)
        return
    m.p.devices.move_friend(dev.id, new_id)               # приглашение — двойнику, со старого снято
