"""tables.py — часть пакета reconcile (см. __init__): реконсиляция наборов,
цепочки и конфига dnsmasq, кэш скачанных списков, доклад о падении реконсиляции."""

from __future__ import annotations

from awgbot.common import config
from awgbot.common import settings
from awgbot.infra import routing
from awgbot.domain import routing as domain_routing
from awgbot.domain.services.types import Notification
from awgbot.domain.services.base import _e
from ..common import log, _TXT_RT_INFRA_BAD
from awgbot.proto import events as ev


class RoutingTablesMixin:
    """Реконсиляция таблиц, кэш списков, доклад о падении реконсиляции."""
    # ── Реконсиляция и мониторинг ────────────────────────────────────────────

    def reconcile_routing(self) -> None:
        """Привести инфраструктуру к состоянию БД. Идемпотентно.

        Единственная точка, где состояние фичи проецируется наружу: и тумблеры,
        и правки списков зовут её же. Дублировать «точечные» обновления рядом с
        полной сверкой значило бы завести второй путь, который однажды разойдётся
        с первым.
        """
        if not routing.available():          # инфраструктуры нет — трогать нечего
            return
        try:
            with routing.mutation_lock:
                if not settings.get_bool("app.routing.enabled", False):
                    self._routing_stand_down()
                else:
                    self._routing_apply()
        except routing.RoutingError as e:
            # Не только в лог. Сюда прилетает и отказ рестарта dnsmasq, а это не
            # «маршрутизация не применилась», а «резолвер лежит» — то есть у
            # ВСЕХ пользователей нет DNS. Бот при этом продолжал бы работать, считая
            # фичу живой, и сказать об этом было некому: журнал на сервере
            # читают, когда уже пришли разбираться.
            log.warning("reconcile_routing: %s", e)
            self.db.set_state(self._RT_INFRA_BAD, str(e)[:300])
            return
        self.db.set_state(self._RT_INFRA_BAD, "")

    def _routing_stand_down(self) -> None:
        """Снять всё, что фича делает с трафиком.

        Не «просто выйти»: выключатель обязан выключать уже размеченный трафик,
        а не только запрещать новые включения. Состояние в БД при этом цело —
        вернули условия, и следующая же реконсиляция всё восстановит.

        Единственный повод сюда попасть — выключение функции админом: пустой
        набор профилей равносилен выключенной функции сам по себе, и гасить
        ради него нечего.
        """
        routing.set_marking_enabled(False)
        routing.rebuild_chain(())

    def _routing_apply(self) -> None:
        """Разложить состояние БД по наборам, цепочке и конфигу dnsmasq.

        ДВА СОСТАВА ПРОФИЛЕЙ, и это главное здесь.

        `active` — чей трафик метить прямо сейчас. Меняется от каждого нажатия
        тумблера пользователем, и всё, что от него зависит, обязано быть
        дешёвым: состав наборов устройств.

        `known` — у кого вообще есть свой набор: кому админ разрешил функцию,
        плюс те, у кого есть личный список. Меняется только решением админа. На
        нём держится конфиг dnsmasq — потому что его применение стоит РЕСТАРТА
        РЕЗОЛВЕРА, а рестарт роняет кэш и на секунды лишает DNS всех пользователей
        разом, включая тех, кто ничего не переключал.

        Пока конфиг зависел от `active`, каждое нажатие тумблера любым
        пользователем переписывало все ~600 строк и перезапускало dnsmasq всем.
        Снаружи это выглядит как «включил режим — на минуту всё отвалилось», а
        для того, кто в этот момент резолвил имя, — как отказ на ровном месте.

        Работает разделение потому, что правило маркировки требует ОБОИХ
        совпадений: источник в наборе устройств И назначение в наборе
        назначений. У выключенного профиля устройств в наборах нет, поэтому
        наборы назначений могут спокойно наполняться — метить всё равно нечего.
        Побочная выгода: к моменту включения набор уже прогрет, и режим
        работает с первой секунды, не дожидаясь, пока устройство переспросит DNS.

        РАСКЛАДКА НАБОРОВ. Общий список учится в один набор (`vpn_base`), и
        метится по нему трафик устройств всех включённых профилей (`rt_src`).
        Свои наборы (`vpn_u<N>`, `rt_src_u<N>`) — только у профиля с личным
        списком. Прежде свой набор был у каждого и вмещал общий список вместе
        с личным; строка домена в конфиге резолвера перечисляла наборы всех
        профилей и упиралась в предел длины строки (~1024 байта — резолвер
        отвергает конфиг целиком).
        """
        addrs = self.db.routing_active_addresses(config.ADMIN_ID)
        domains = self.db.routing_domains_by_client()
        known_ids = sorted(set(self.db.routing_allowed_client_ids(config.ADMIN_ID))
                           | set(domains))
        # свой набор — только у профиля с личным списком; общий список у всех один
        personal_ids = [cid for cid in known_ids if domains.get(cid)]
        # Набор означает ДОМОЙ и наполняется только доменами: все скачиваемые
        # списки подсетей были про заграницу (Cloudflare, Google, Telegram) и
        # ушли вместе с обратной моделью. Российских подсетей сопровождаемого
        # источника не существует, поэтому здесь их нет.
        base_domains = list(self._routing_read_cache("tun_domains"))

        # ДИФФ ПЕРЕД ЗАПИСЬЮ. Реконсиляция идёт каждый тик монитора; один снимок
        # даёт имена всех наборов и состав наборов устройств — пишем только те,
        # что разошлись. Не удалось прочитать — пишем всё: тот же состав таблицу
        # не трогает и так.
        src_all = routing.src_all()
        owned = [src_all, *(routing.src_set(cid) for cid in personal_ids)]
        live = routing.snapshot_sets(only=owned)

        def current(name):
            return None if live is None else live.get(name)

        # Наборы устройств наши — пишем состав целиком (у выключенного профиля он
        # пуст, и это ровно то, что нужно); наборы назначений только СОЗДАЁМ:
        # наполняет их резолвер по мере ответов, и любая запись с нашей стороны
        # стёрла бы накопленное.
        routing.ensure_set(routing.base_set(), "hash:net", exists=live is not None and routing.base_set() in live)
        everyone = sorted({a for cid in known_ids for a in addrs.get(cid, ())})
        routing.replace_members(src_all, "hash:ip", everyone, current=current(src_all))
        for cid in personal_ids:
            src = routing.src_set(cid)
            routing.replace_members(src, "hash:ip", addrs.get(cid, ()), current=current(src))
            usr = routing.user_set(cid)
            routing.ensure_set(usr, "hash:net", exists=live is not None and usr in live)

        routing.rebuild_chain([(src_all, routing.base_set()),
                               *((routing.src_set(cid), routing.user_set(cid)) for cid in personal_ids)])
        self._routing_drop_orphan_sets(personal_ids, names=None if live is None else list(live))
        # Конфиг резолвера собирает и применяет тот, кто держит таблицу (на хосте — core):
        # отсюда уходит только «набор — домены». Негодное отсеивается здесь и молча: строки
        # личных списков приходят и с другой машины (реплика, журнал резерва), а один
        # негодный домен иначе отказал бы всем спискам разом.
        routing.put_domain_lists([
            (routing.base_set(), domain_routing.plain_domains(base_domains)),
            *((routing.user_set(cid), domain_routing.plain_domains(domains[cid])) for cid in personal_ids),
        ])

    def _routing_drop_orphan_sets(self, live_ids, names=None) -> None:
        """Снести свои наборы профилей, у которых личного списка больше нет
        (или самих профилей нет).

        Осиротевший набор сам по себе безвреден (правила на него уже нет), но
        накапливается и однажды совпадёт по имени с новым client_id — тогда
        чужие домены достанутся другому человеку. Ровно та же логика, по которой
        remove_device снимает осиротевший DROP. Общие наборы (`vpn_base`,
        `rt_src`) под снос не подпадают: у них нет номера.
        """
        live = {int(c) for c in live_ids}
        prefixes = (config.ROUTING_SET_SRC_PREFIX, config.ROUTING_SET_USER_PREFIX)   # сначала устройства, потом назначения
        found = routing.list_sets() if names is None else names
        for pref in prefixes:
            for name in found:
                tail = name[len(pref):] if name.startswith(pref) else ""
                if tail.isdigit() and int(tail) not in live:
                    routing.destroy_set(name)

    _RT_LISTS_KEY = "routing_lists_updated_at"

    # Скачанные списки лежат в КЭШЕ рядом с БД, а не сразу в наборах: наборы
    # пер-юзерные, их состав вычисляется при каждой реконсиляции, и держать
    # исходник отдельно от результата — единственный способ пересобрать состав
    # при появлении нового профиля, не выкачивая всё заново.
    def _routing_cache(self, kind: str):
        path = config.DATA_DIR / f"routing-{kind}.lst"
        if kind == "tun_domains" and not path.exists():
            # прежнее имя кэша — переносим, чтобы до первого обновления списков
            # туннель не остался без доменов
            old = config.DATA_DIR / "routing-home_domains.lst"
            try:
                if old.exists():
                    old.rename(path)
            except OSError as e:
                log.warning("routing: кэш %s не перенесён: %s", old, e)
        return path

    def _routing_write_cache(self, kind: str, items) -> None:
        path = self._routing_cache(kind)
        tmp = path.with_suffix(".tmp")
        try:
            tmp.write_text("\n".join(items) + "\n", encoding="utf-8")
            tmp.replace(path)                 # атомарно: без полуфайла
        except OSError as e:
            log.warning("routing: не записать кэш %s (%s)", kind, e)

    def _routing_read_cache(self, kind: str) -> list[str]:
        """Пусто — значит списки ещё не качали. Файл перечитывается только при
        смене mtime, inode или размера (одного mtime мало — на Linux две записи
        подряд его не различают): раньше ~600 строк читались с диска каждый тик."""
        path = self._routing_cache(kind)
        try:
            st = path.stat()
            key = (st.st_mtime_ns, st.st_ino, st.st_size)
        except OSError:
            return []
        mem = self.__dict__.setdefault("_routing_cache_mem", {})   # на экземпляр
        hit = mem.get(str(path))
        if hit and hit[0] == key:
            return list(hit[1])
        try:
            items = [l.strip() for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
        except OSError:
            return []
        mem[str(path)] = (key, items)
        return list(items)

    # Реконсиляция упала. Отдельный ключ, а не флаг рядом с источниками: там
    # «списки застыли», здесь «примениться не удалось», и чинятся они в разных
    # местах. Хранится текст ошибки — он же и есть половина диагноза.
    _RT_INFRA_BAD = "rt_infra_bad"
    _RT_INFRA_ANNOUNCED = "rt_infra_announced"

    def routing_infra_alerts(self) -> list[Notification]:
        """Реконсиляция маршрутизации падает — сказать админу. Один доклад.

        Главный случай — не поднявшийся после правки конфига dnsmasq: у пользователей
        при этом умирает DNS целиком, а внешне это «интернет работает через раз»,
        потому что всё уже отрезолвленное продолжает ходить. Связать такое с
        маршрутизацией без подсказки почти невозможно.
        """
        err = self.db.get_state(self._RT_INFRA_BAD) or ""
        announced = self.db.get_state(self._RT_INFRA_ANNOUNCED) == "1"
        if not err:
            if not announced:
                return []
            self.db.set_state(self._RT_INFRA_ANNOUNCED, "0")
            return [Notification(config.ADMIN_ID,
                                 "🟢 РФ-доступ снова работает", kind=ev.evt_regionalRouting_apply_restored)]
        if announced:
            return []
        self.db.set_state(self._RT_INFRA_ANNOUNCED, "1")
        return [Notification(config.ADMIN_ID, _TXT_RT_INFRA_BAD.format(err=_e(err)), critical=True,
                             kind=ev.evt_regionalRouting_apply_failed)]
