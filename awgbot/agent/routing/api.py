"""api.py — договор модуля routing: доступ через шлюзы на сервере.

Три слоя: администратор включает доступ целиком и разрешает его профилям; владелец или держатель включает его на
устройствах; профиль ведёт свой список адресов сверх общих. Субъект маршрутизации — держатель устройства, а нет его
— владелец; разрешение — всегда владельца устройства. Профилю администратора разрешено без выдачи. Устройства в слотах
шлюзов в доступе не участвуют. Новое устройство разрешённого владельца — включено: строку `routing_device` заводит
сверка такта, а чтение без строки отдаёт то же значение, что записала бы сверка («владельцу разрешено сейчас»).

Трафик несёт один слот, и только пригодный — шлюз своей линии выпуска (`slots`): слот чужой линии в выбор не входит
(не мерится, трафик не несёт, в `slots()` не назван); несущий трафик слот, ставший чужой линии, отдаёт трафик
ближайшим тактом `routing.liveness` (переложить на живой пригодный — `reason: line`, такого нет — погасить: трафик
пользователей идёт с адреса сервера, событие `evt_regionalRouting_unavailable · line`). Автомат перекладывает трафик на живой слот по окну замеров (зонды — вне замка и транзакции;
рука переключила во время замера — автомат этим тактом не переключает), человек — операцией `switch` (интервал
автомата на руку не действует). Запасные слоты (шлюзы второго сервера, слот гостевой зоны) участвуют в выборе
наравне со слотами шлюзов через порт `Spare` и уступают стабильно живому слоту шлюза.

Отказ службы хоста — общей формы `unavailable{via: core, op, code, why, detail}`; «не узнать» отрицательным фактом не
становится.

Модуль объявляет ядру (`routing/build.py` → `Built`): такты `routing.liveness`, `routing.sync`, `routing.lists` (поход
за общими списками — по сроку `routing_lists_next`, а при пустом кэше — сразу: кэш списков — память процесса, и первый
такт после старта качает списки, не дожидаясь срока), `routing.feeds`; шаг старта `routing.cold_start`; замечания
(`RemarkCode`); логические имена `routing.apply_told`; реакцию на `app.routing.enabled`. Исполняет порты нижних (`routing/serves.py`): `slots.Traffic` (`active`,
`release`), `slots.Policy` (`put`), `users.Dependents` (`profile_leaving`: личный список и разрешение — наследнику
либо прочь), `devices.Lifecycle` (`device_leaving`: строка переключателя прочь), `traffic.Links`. Строки модуля по
уходящему профилю и устройству убираются в транзакции снятия — удаление не отказывает из-за данных модуля.
"""
from __future__ import annotations

from typing import Final, Mapping, Protocol, Sequence

from awgbot.agent.access.model import ADMINS, CHAT, HANDS, DeviceId, ProfileId, internal, rule
from awgbot.agent.routing.model import (Active, Changed, DeviceSwitch, Doctor, Domain, DomainsAdded, Engine, Entry,
                                        Grant, Lists, Mark, Monitor, NoBackupCode, PairHop, PeerName, Probe,
                                        SlotHealth, SpareRoute, Subject, Switch, Verdict)
from awgbot.agent.slots.model import SlotId, SlotRoute
from awgbot.proto.ops import act, read
from awgbot.proto.types import IfName, Net4


class Spare(Protocol):
    """Порт у routing; привязка — `reserve` (`rfpeer`, `zone/rfzone`). Запасной РФ-доступ: шлюзы второго сервера
    (слот 29, линк пары) и слот гостевой зоны (30). Вердикт запасного нужен в том же такте, что и решение о
    переключении, — событием не снять. Роль без пары — исполнение «запасных нет» (`routing/serves.py::NoSpare`)."""

    def slots(self) -> list[SpareRoute]:
        """Запасные слоты, которые сейчас участвуют в выборе активного (резерв согласен их дать)."""

    def verdict(self, slot: SlotId, active: bool) -> Verdict:
        """Замер запасного слота — своим путём резерва (`routing.probe_via` не чаще своего срока, между замерами —
        последний вердикт)."""

    def yields(self, active: SlotId | None, stable: list[SlotId]) -> bool:
        """Запасной слот, несущий трафик, уступает: есть стабильно живой слот шлюза."""

    def absent(self) -> tuple[NoBackupCode, PeerName] | None:
        """Почему запасного доступа через второй сервер нет, и имя второго сервера — событию «доступ через шлюзы
        недоступен» и замечанию при запуске; `None` — запасной есть или пары нет."""

    def pair(self) -> PairHop | None:
        """Пара даёт шлюзы этому серверу: линк пары и адрес второй стороны в нём — правилу линка пары
        (`route.rfpeer_put`: трафик второго сервера через шлюзы этого) и учёту РФ-трафика через второй сервер
        (`traffic.Links`). Согласие решает резерв: пары нет или шлюзы не даются — `None` (правило линка пары
        снимается тем же ритмом)."""


class Nat(Protocol):
    """Порт у routing; привязка — `firewall` (маскарад подсетей пользователей держит его таблица). Нужен слою
    самопроверки обвязки в том же вызове. У гостевого экземпляра NAT держит хост резерва — исполнение
    `routing/serves.py::ZoneNat` («покрыто»)."""

    def covers(self, subnet: Net4) -> bool | None:
        """Маскарад подсети стоит в принятой таблице; `None` — не узнать."""


class Api(Protocol):
    # ── доступ целиком ───────────────────────────────────────────────────────
    @read
    @rule(ADMINS)
    def engine(self) -> Engine:
        """Развёрнут ли, спит ли до перезапуска, включён ли, работает ли. Самопроверка обвязки — из памяти: к службе
        хоста идут первый вызов, вызов после обновления списков и перепроверка отрицательного вердикта по сроку (60 →
        300 с)."""

    @read
    @rule(ADMINS)
    def active(self) -> Active:
        """Какой слот несёт трафик. Мгновенная."""

    @read
    @rule(ADMINS)
    def slot(self, slot: SlotId) -> SlotHealth:
        """Живость слота по замерам такта, без обращений к хосту. Нет слота — `failed{why: no_slot}`; шлюз слота
        чужой линии — `failed{why: line}`."""

    @read
    @rule(ADMINS)
    def slots(self) -> list[SlotHealth]:
        """Живость всех слотов выбора (пригодные слоты шлюзов и запасные), активный первым."""

    @read
    @rule(ADMINS)
    def monitor(self) -> Monitor:
        """Числа автомата — производные настроек."""

    @read(time="apply")
    @rule(ADMINS)
    def doctor(self) -> Doctor:
        """Послойная проверка тракта снизу вверх (`awg-bot routing doctor`, экран диагностики): линк обвязки,
        обвязка хоста (самопроверка заново, без памяти), рукопожатие линка, маршрут, правило метки, подрезка MSS,
        зонд наружу путём пользователей, рубильник, наборы, учёт трафика через шлюзы (два чтения с паузой). Только
        читает — ничего не чинит. Состав и данные проверок — `model.CheckCode`; слова — у бота и терминала."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def provision(self) -> None:
        """Развернуть обвязку доступа через шлюзы (`route.provision` → `job.wait` до 2 400 с →
        `route.provision_result`). Шаг отказал — `failed{why: script, step, end, ran_why, detail}`; идёт такое же
        развёртывание — `unavailable{via: core, code: busy, why: job}`; гостевой экземпляр — `failed{why: guest}`."""

    @act
    @rule(ADMINS, via=CHAT)
    def enabled_put(self, on: bool) -> Engine:
        """Включить или выключить доступ целиком: своя настройка `app.routing.enabled`; наборы и правила ставятся
        или снимаются этим же вызовом (выключение гасит и уже размеченный трафик)."""

    @act
    @rule(ADMINS, via=CHAT)
    def probe(self) -> Probe | None:
        """Замерить слот, несущий трафик, сейчас — тем путём, которым ходят пользователи (две попытки по
        `PROBE_TRY_S`). Замерять нечего — `None`."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def switch(self, slot: SlotId) -> None:
        """Переложить трафик на слот рукой. Слот уже несёт трафик — ничего. Нет слота — `failed{why: no_slot}`; шлюз
        слота чужой линии — `failed{why: line}`; идёт автоматическое переключение — `failed{why: busy}`. События нет:
        о своём действии администратору не говорится (`SwitchWhy.manual` не выпускается)."""

    @act(time="script")
    @internal
    def release(self, slot: SlotId) -> None:
        """Слот уходит (снятие слота, замена его устройства): трафик с него — на другой живой, а нет такого —
        погасить; окно, серии, удержание и таблица слота — стереть. Перекладка не удалась — отказ службы хоста,
        слот остаётся как был. Ушёл последний слот — настройка `app.routing.enabled` выключается (включит
        администратор). Зовёт порт `slots.Traffic.release`."""

    @act
    @internal
    def slot_policy_put(self, route: SlotRoute) -> None:
        """Таблица и правило слота (путь зонда через его линк; `route.slot_put`). Идемпотентно. Часть политики не
        встала — строка журнала, повтор — тактом. Зовёт порт `slots.Policy.put`."""

    @read(time="apply")
    @internal
    def probe_via(self, link: IfName, mark: Mark | None, standby: bool) -> Verdict:
        """Замер через таблицу запасного слота тем же зондом, что у слотов шлюзов: `mark` — метка его таблицы
        (`None` — метка доступа: путь трафика пользователей); `standby` — короткий срок замера запасного. Зовёт
        резерв, исполняя порт `Spare.verdict`."""

    @read
    @internal
    def table(self) -> int:
        """Номер таблицы маршрутизации доступа через шлюзы — своя настройка `app.routing.table` (таблицы слотов и
        запасных — от неё плюс номер слота). Резерву: подсети гостевой зоны на каждый вызов. Мгновенная."""

    # ── разрешение и устройства ──────────────────────────────────────────────
    @read
    @rule(ADMINS)
    def grants(self) -> list[Grant]:
        """Разрешения всех профилей (кроме служебного), в порядке профилей."""

    @read
    @rule(HANDS, owning="self", arg="profile")
    def grant(self, profile: ProfileId) -> Grant:
        """Разрешение одного профиля."""

    @act
    @rule(ADMINS, via=CHAT)
    def grants_put(self, profiles: list[ProfileId], allowed: bool) -> Changed:
        """Разрешение администратора профилям. Выдача включает доступ на всех устройствах профиля сразу, переданных
        тоже; отзыв гасит действие, не трогая переключателей. Тем, у кого разрешение сменилось, — события
        `evt_regionalRouting_access_granted` / `_revoked` (владельцу и держателям его переданных устройств)."""

    @read
    @rule(HANDS, owning="self", arg="profile")
    def subject(self, profile: ProfileId) -> Subject:
        """Доступ глазами профиля: виден ли, переключатели, переданные, счёт. Без обращений к хосту."""

    @read
    @rule(ADMINS)
    def subjects(self) -> list[Subject]:
        """То же по всем субъектам с разрешённым доступом — перечням администратора."""

    @read
    @rule(HANDS, owning="device", arg="device")
    def device(self, device: DeviceId) -> Switch:
        """Переключатель одного устройства — карточке устройства. Нет устройства — `failed{why: no_device}`."""

    @act
    @rule(HANDS, owning="self", arg="profile", target="profile", via=CHAT)
    def subject_put(self, profile: ProfileId, changes: list[DeviceSwitch]) -> int:
        """Переключатели устройств субъекта одной сверкой наборов; в окне переезда — вместе с двойником. Пачка
        проверяется целиком до записи: устройство другого субъекта — `denied{why: owner}`; включение при
        неразрешённом владельце — `failed{why: not_allowed, device}`; устройство в слоте шлюза — `failed{why:
        gateway, device}`; несуществующее пропускается. Ответ — сколько изменилось."""

    # ── личный список адресов ────────────────────────────────────────────────
    @read
    @rule(HANDS, owning="self", arg="profile")
    def domains(self, profile: ProfileId) -> list[Domain]:
        """Личный список профиля, в порядке добавления."""

    @act
    @rule(HANDS, owning="self", arg="profile", target="profile", via=CHAT)
    def domains_add(self, profile: ProfileId, entries: list[Entry]) -> DomainsAdded:
        """Добавить адреса пачкой — как ввёл человек (в записи их может быть несколько). Профилю доступ не разрешён —
        `failed{why: not_allowed}`. Запрещённые домены (`app.routing.denylist`, адреса сервера и почты) — отказ
        записью. Досев направляет новые адреса сразу (≤ 10 с на всё: запрос к своему резолверу)."""

    @act
    @rule(HANDS, owning="self", arg="profile", target="profile", via=CHAT)
    def domain_remove(self, profile: ProfileId, domain: Domain) -> bool:
        """`False` — такого адреса не было. Не разрешён — `failed{why: not_allowed}`."""

    @act
    @rule(HANDS, owning="self", arg="profile", target="profile", via=CHAT)
    def domains_clear(self, profile: ProfileId) -> int:
        """Очистить список; ответ — сколько убрано. Не разрешён — `failed{why: not_allowed}`."""

    # ── общие списки ─────────────────────────────────────────────────────────
    @read
    @rule(ADMINS)
    def lists(self) -> Lists:
        """Общие списки: сколько записей, когда обновлялись, источники и их беды. Из состояния и кэша."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def lists_refresh(self) -> Lists:
        """Обновить общие списки сейчас, без срока (и при выключенном доступе). Гостевой экземпляр — `failed{why:
        guest}`. Ходит наружу (`LISTS_FETCH_S` на источник, соединение 5 с)."""

    @read
    @internal
    def lists_export(self) -> Mapping[str, Sequence[str]]:
        """Последний сохранённый общий список по видам — резерву, в пакет второму серверу (у гостевого экземпляра
        источники списков недоступны): вид `LISTS_KIND` → строки, как лежат в кэше, не больше `LISTS_EXPORT_MAX`.
        Списка ещё не было — пусто. Без сети и без записи."""


_ALL: Final = frozenset({"engine", "active", "slot", "slots", "monitor", "doctor", "provision", "enabled_put", "probe",
                         "switch", "release", "slot_policy_put", "probe_via", "grants", "grant", "grants_put",
                         "subject", "subjects", "device", "subject_put", "domains", "domains_add", "domain_remove",
                         "domains_clear", "lists", "lists_refresh", "table", "lists_export"})
# у гостевого экземпляра модуль собирается над службой хоста зоны: развёртывание и общие списки — `failed{why: guest}`
SERVED: Final = {"server": _ALL, "gateway": frozenset(), "guest": _ALL}
