"""api.py — договор gw.mon: монитор шлюза — верх области: читает всех, его не зовёт никто.

Модуль объявляет ядру (`gw/mon/build.py` → `Built`):
- такт `gw.mon.tick` — раз в `app.gateway.monitor_minutes` (`when` над своей настройкой, `rethink` — она же), сдвиг 40 %
  периода, первый — сразу на старте (`at_start`), ходит в сеть (проба выхода наружу) — `network=True`. Шаги подряд,
  без общей транзакции базы — каждый сосед пишет свои факты своей короткой транзакцией, следующий видит их
  записанными: обход обвязки (`gw.host.probe` → `observed`) → SSH-доступ следует за портом (`gw.sshaccess.follow`)
  → VPN-транзит (`gw.lan.observe`) → сервисы (`gw.svc.observe`) → свои списки (`gw.own.observe`) — каждый по
  обходу того же такта, без своих чтений строк юнита и пира линка
  → железо (`health.hardware`) и выход наружу → запись монитора одной транзакцией в конце
  (проверки — только когда отличаются чем-то кроме момента замера; серии тревог и их события; обращений к службе
  хоста и сети внутри неё нет); железо и замер целиком — в памяти процесса. После замера и при
  любом его исходе — переспрос бота шлюза о связи с мессенджером при включённом адаптере (`adapter_up`), лечение
  обвязки (`gw.host.heal`; обхода не было — нет), затем `gw.own.tick(lan_mode)` (режим по обходу), `gw.cfg.tick()`
  и `gw.keep.tick()` (верхний зовёт нижних, в этом порядке);
- такт `gw.mon.push` — снимок серверу (`OnDemand`, `wake` — перечень `jobs.PUSH_WAKE`: нижние модули, чей коммит
  меняет поля снимка или отпечатки документа; факты, которые пишет только замер, будит сам замер в его конце, и в
  перечень их писатели не входят — иначе снимок собирался бы за такт дважды; не чаще `PUSH_GAP_S`): снимок только из локального (факты последнего такта модулей, отпечатки
  документа, адаптеры, поле `attn` — по правилу ниже) → `gw.channel.snapshot_put`. «Снимок
  сейчас» после ответа на вопрос, правки списков, показа ждущих событий, восстановления — коммит нижнего, разбудивший
  этот такт;
- действия после доставки `gw.mon.streak_armed` / `gw.mon.streak_disarmed` (`Ack.eager`: у шлюза без своего канала к
  администратору — при выпуске): тревога серии считается сказанной только по факту доставки;
- реакции на свои ключи с `keep` (`monitor_minutes`, `link_alert_loud`, `temp_alert_c`) — `gw.keep.tick()`;
- исполнение порта `notify.mail.Egress` (`gw/mon/serves.py::Egress`): `ready()` — живая проба выхода наружу к целям
  `app.gateway.egress_targets` (`EGRESS_PROBE_S` на цель); письмо шлюза не пробуется, пока выхода нет;
- исполнение порта `notify.eventq.Presence` (`gw/mon/serves.py::Presence`) по трём положениям ниже: `absent()` —
  адаптер Telegram выключен (шлюз без бота); `own()` — адаптер включён и диалог с нынешним ботом открыт (свой канал);
  оба ложны — шлюз с ботом до /start. Очередь спрашивает порт при каждом выпуске (`Events.own_channel_by(own,
  absent=…)`); ответ — из `channels.telegram.adapter()` и `identity.admin()` без сети.

«Свой канал к администратору» — правило тела, не модуль. Три положения:
- адаптер Telegram выключен (`channels.telegram.adapter().on` ложно) — шлюз без бота: ждущей очереди у него нет
  (несрочное — строкой журнала, срочное — письмом), поле `attn` в снимок не кладётся;
- адаптер включён, а привязки администратора с отметкой этого бота нет (`identity.admin().bindings[*].seen_by ==
  telegram:<номер бота>` — администратор ещё не нажал /start в нынешнем боте) — события ждут в очереди,
  `attn = notify.eventq.waiting_count()`; отказ чтения не глотается (снимок без поля сервер прочёл бы как «ждущих
  нет»);
- адаптер включён и отметка есть — свой канал: `attn` в снимок не кладётся.

Серии и события: `link` (`evt_gateway_link_down` вариант `loud`/`calm` по `app.gateway.link_alert_loud`, хвост
`rf_down` — шлюз активный и сервер не сказал о другом шлюзе; `evt_gateway_link_up`), `egress`
(`evt_gateway_uplink_down` с тем же хвостом `rf_down` / `_up`), `plumbing` (`evt_gateway_plumbing_broken` /
`_restored`, до трёх проверок, без мягких групп и без выхода наружу), `lan` (`evt_gateway_transit_broken` /
`_restored`), `kernels` (`evt_health_kernel_module_missing` / `_restored`), `power` (`evt_health_power_low` /
`_restored`), `temp` (`evt_health_overheat` / `_cleared`); разовое — `evt_gateway_tg_route_healed`. Правило серии —
`health.model.Streak`; длина серии `plumbing`, `lan`, `kernels`, `temp` — `health.alert_streak()` (внутреннее чтение
настройки `app.monitoring.alert_streak`). Первый замер процесса идёт в счёт (счётчики серий лежат в базе и
переживают перезапуск); замера нет — счётчики стоят; у `plumbing` и `lan` замера нет и тогда, когда по группе ничего
не узнано (все её проверки этого такта — «не проверено»; статика модуля из кэша не в счёт), — отбоя по молчанию
службы хоста нет. Счётчики линка не прочитаны — улики выхода наружу не трогаются (вердикт прежний). У шлюза без бота письмом уходят только записи с письмом «сразу»
(`mail_now`): `link`, `egress`, `plumbing`, `power`, `temp`; прочие — строкой журнала.
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, ON_HOST, rule
from awgbot.agent.gw.host.model import Reasserted
from awgbot.agent.gw.mon.model import Hardware, Health
from awgbot.proto.ops import act, read


class Api(Protocol):
    @read(time="script")
    @rule(ADMINS, via=ON_HOST)
    def state(self, live: bool = False) -> Health:
        """Проверки шлюза. Без `live` — по последнему такту; он старше двух тактов (такт пропущен) — живьём, как и с
        `live`: пробы заново, без сохранения (сохраняют только такт и `refresh`); `fresh` говорит, что отдано.
        Пояснение проверки `egress` (чем доказан выход наружу, мс пробы) есть только у замера этого процесса: после
        перезапуска до первого такта отдаётся запись без него — либо живой замер, если она старше двух тактов.
        Мгновенная или хост."""

    @read
    @rule(ADMINS, via=ON_HOST)
    def hardware(self) -> Hardware:
        """Железо и модуль AWG по последнему замеру этого процесса; процесс ещё не мерил (после перезапуска) —
        величин нет (`None`, модуль пустой). Мгновенная."""

    @act(time="script")
    @rule(ADMINS, via=ON_HOST)
    def refresh(self) -> Health:
        """«Статус» и «Монитор здоровья»: всё живьём и статика заново (модуль, ядра, SMART, автозапуск; владелец
        конфига sshd и правила файервола OMV — `gw.sshaccess.forget_static`), факты всех модулей шлюза сохраняются
        для следующих показов; тревог не выпускает. Хост."""

    @act(time="script")
    @rule(ADMINS, via=ON_HOST)
    def repair(self) -> Reasserted:
        """«🚑 Восстановить»: перевыставить обвязку (`gw.host.reassert("repair")`; под замком применения —
        параллельно с документом не идёт, занято — `busy{why: applying | activating | retrying | unit_unread}`), внеочередной
        обзор сервисов своей сети (`gw.svc.scan`); снимок серверу — тактом `push` и при неудаче. Хост."""


_ALL: Final = frozenset({"state", "hardware", "refresh", "repair"})
SERVED: Final = {"gateway": _ALL}
