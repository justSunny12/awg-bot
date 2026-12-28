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
автомата на руку не действует).

Отказ службы хоста — общей формы `unavailable{via: core, op, code, why, detail}`; «не узнать» отрицательным фактом не
становится.

Развёртывание обвязки — долгая операция: `provision` принимает и отвечает состоянием, исход доводит такт
`routing.provision` и говорит событием `evt_regionalRouting_provision` (`done` / `failed`, ключ обновляемого
сообщения `provision`) — ровно одним на принятое развёртывание, и после перезапуска агента тоже.

Модуль объявляет ядру (`routing/build.py` → `Built`): такты `routing.liveness`, `routing.sync`, `routing.provision`,
`routing.grants_told` (слово о разрешении по итогу), `routing.lists` (поход
за общими списками — по сроку `routing_lists_next`, а при пустом кэше — сразу: кэш списков — память процесса, и первый
такт после старта качает списки, не дожидаясь срока), `routing.feeds`; шаг старта `routing.cold_start`; замечания
(`RemarkCode`); логические имена `routing.apply_told`; реакцию на `app.routing.enabled`. Исполняет порты нижних (`routing/serves.py`): `slots.Traffic` (`active`,
`release`), `slots.Policy` (`put`), `users.Dependents` (`profile_leaving`: личный список и разрешение — наследнику
либо прочь), `devices.Lifecycle` (`device_leaving`: строка переключателя прочь), `traffic.Links`. Строки модуля по
уходящему профилю и устройству убираются в транзакции снятия — удаление не отказывает из-за данных модуля.
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADAPTERS, ADMINS, CHAT, HANDS, DeviceId, ProfileId, internal, rule
from awgbot.agent.routing.model import (Active, Changed, DeviceSwitches, Doctor, Domain, DomainsAdded, Engine,
                                        Entries, Grant, Lists, Monitor, Probe, SlotHealth, Subject, Switch)
from awgbot.agent.users.model import ProfileSet
from awgbot.agent.slots.model import SlotId, SlotRoute
from awgbot.proto.ops import act, read


class Api(Protocol):
    # ── доступ целиком ───────────────────────────────────────────────────────
    @read(time="apply")
    @rule(ADMINS | ADAPTERS)
    def engine(self) -> Engine:
        """Развёрнут ли, записан ли линк обвязки, включён ли, работает ли. Интерфейсу открыто от его имени: пока шлюзов
        нет, по нему он решает, быть ли им в панели. Самопроверка обвязки — из памяти: к службе
        хоста идут шаг старта, вызов после обновления списков или развёртывания и перепроверка отрицательного
        вердикта по сроку (60 → 300 с); ответ «не узнать» прежнее «работает» не затирает. Пока обвязка
        разворачивается — идёт принятое развёртывание (`deploy`) либо развёртывание после восстановления из копии
        ещё не принято (порт `Provisioning`), — не развёрнутая обвязка и отказ самопроверки — `why = provisioning`.
        `deploy` — идущее развёртывание либо последний отказ."""

    @read
    @rule(ADMINS)
    def active(self) -> Active:
        """Какой слот несёт трафик — записанный выбор; `None` — никто: слотов выбора нет либо выбора ещё не было
        (делает шаг холодного старта и первый такт). Мгновенная."""

    @read
    @rule(ADMINS)
    def slot(self, slot: SlotId) -> SlotHealth:
        """Живость слота по замерам такта, без обращений к хосту. Нет слота — `failed{why: no_slot}`; шлюз слота
        чужой линии — `failed{why: line}`."""

    @read
    @rule(ADMINS)
    def slots(self) -> list[SlotHealth]:
        """Живость всех слотов выбора (пригодные слоты шлюзов), активный первым."""

    @read
    @rule(ADMINS)
    def monitor(self) -> Monitor:
        """Числа автомата — производные настроек."""

    @read(time="apply")
    @rule(ADMINS)
    def doctor(self) -> Doctor:
        """Послойная проверка тракта снизу вверх (экран диагностики): линк обвязки,
        обвязка хоста (самопроверка заново, без памяти), рукопожатие линка, маршрут, правило метки, подрезка MSS,
        зонд наружу путём пользователей, рубильник, наборы, учёт трафика через шлюзы (два чтения с паузой). Только
        читает — ничего не чинит. Состав и данные проверок — `model.CheckCode`; слова — у бота и терминала."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def provision(self) -> Engine:
        """Принять развёртывание обвязки доступа через шлюзы: запись «идёт», задание `route.provision` запущено,
        ответ — состояние (`Engine.deploy` — `running`, прежний отказ замещён). Идёт принятое развёртывание —
        `busy{why: job, kind: routeprov}`, второго задания нет. Отказ входа службы хоста (нет скриптов, идёт
        установка, …) — её общей формой сразу, записи нет, события не будет; ответ на запуск не узнан — тот же
        отказ, но запись стоит: исход доведёт такт, повтор ответит `busy`. Исход — такт `routing.provision` (ждёт
        задание до `route.model.PROVISION_S`) событием `evt_regionalRouting_provision`: `done` — шаги прошли и линк
        обвязки записан (`slots.base_link_put`), затем сверка наборов и правил (её отказ — строка журнала);
        `failed` — `script` (шаг отказал), `base_link` (линк не записан), `interrupted` (итог не узнан, обвязка по
        факту не стоит); отказ остаётся в `Engine.deploy` до следующего принятого. Выключатель доступа не трогает
        (`enabled_put`)."""

    @act
    @rule(ADMINS, via=CHAT)
    def enabled_put(self, on: bool) -> Engine:
        """Включить или выключить доступ целиком: своя настройка `app.routing.enabled`; наборы и правила ставятся
        или снимаются этим же вызовом (выключение гасит и уже размеченный трафик). Включение, когда слотов нет ни
        одного, — `failed{why: no_slots}`: трафик нести некому (ушёл последний слот — доступ выключается сам,
        `release`; включённым без слотов он оказался иначе — выключает такт `routing.sync`). Выключение слотов не спрашивает."""

    @act(journal=False)
    @rule(ADMINS, via=CHAT)
    def probe(self) -> Probe | None:
        """Замерить слот, несущий трафик, сейчас — тем путём, которым ходят пользователи (две попытки по
        `PROBE_TRY_S`). Замерять нечего — `None`."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def switch(self, slot: SlotId) -> None:
        """Переложить трафик на слот рукой. Слот уже несёт трафик — ничего. Нет слота — `failed{why: no_slot}`; шлюз
        слота чужой линии — `failed{why: line}`; идёт автоматическое переключение — `busy{why: switching}` (под ключом
        не хранится: повтор тем же вызовом исполнится). События нет:
        о своём действии администратору не говорится."""

    @act(time="script")
    @internal
    def release(self, slot: SlotId) -> None:
        """Слот уходит (снятие слота): трафик с него — на другой живой, а нет такого — погасить. Таблицу слота
        снимает такт маршрутизации, когда номера нет в составе (после коммита снятия). Окно, серии и удержание не стираются: их стирает порт `slots.Traffic.forget` в транзакции, где
        строка слота уходит. Перекладка не удалась — отказ службы хоста, слот остаётся как был. Ушёл последний
        слот — настройка `app.routing.enabled` выключается (включит администратор). Зовёт порт
        `slots.Traffic.release`."""

    @act
    @internal
    def slot_policy_put(self, route: SlotRoute) -> None:
        """Таблица и правило слота (путь зонда через его линк; `route.slot_put`). Идемпотентно. Часть политики не
        встала — строка журнала, повтор — тактом. Зовёт порт `slots.Policy.put`."""

    @read
    @internal
    def table(self) -> int:
        """Номер таблицы маршрутизации доступа через шлюзы — своя настройка `app.routing.table` (таблицы слотов —
        от неё плюс номер слота). Мгновенная."""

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
    def grants_put(self, profiles: ProfileSet, allowed: bool) -> Changed:
        """Разрешение администратора профилям. Выдача включает доступ на всех устройствах профиля сразу, переданных
        тоже; отзыв гасит действие, не трогая переключателей. Разрешение пишется сразу, а слово — итогом: через
        60 с после последнего касания профиля такт `routing.grants_told` сверяет нынешнее
        разрешение с тем, о котором говорили последним, и разошлись — событие `evt_regionalRouting_access_granted` /
        `_revoked` нынешнему владельцу и нынешним держателям его переданных устройств; совпали (туда и обратно за
        минуту) — ничего. У каждого профиля пачки — свой срок; перезапуск агента слова не теряет и не повторяет."""

    @read
    @rule(HANDS, owning="self", arg="profile")
    def subject(self, profile: ProfileId) -> Subject:
        """Доступ глазами профиля: состояние доступа, переключатели, переданные, счёт. Без обращений к хосту."""

    @read
    @internal
    def subjects(self) -> list[Subject]:
        """То же по всем субъектам с разрешённым доступом."""

    @read
    @rule(HANDS, owning="device", arg="device")
    def device(self, device: DeviceId) -> Switch:
        """Переключатель одного устройства — карточке устройства. Нет устройства — `failed{why: no_device}`."""

    @act
    @rule(HANDS, owning="self", arg="profile", target="profile", via=CHAT)
    def subject_put(self, profile: ProfileId, changes: DeviceSwitches) -> int:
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
    def domains_add(self, profile: ProfileId, entries: Entries) -> DomainsAdded:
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
        """Обновить общие списки сейчас, без срока (и при выключенном доступе). Ходит наружу (`LISTS_FETCH_S` на источник, соединение 5 с)."""


_ALL: Final = frozenset({"engine", "active", "slot", "slots", "monitor", "doctor", "provision", "enabled_put", "probe",
                         "switch", "release", "slot_policy_put", "grants", "grant", "grants_put",
                         "subject", "subjects", "device", "subject_put", "domains", "domains_add", "domain_remove",
                         "domains_clear", "lists", "lists_refresh", "table"})
SERVED: Final = {"server": _ALL, "gateway": frozenset()}
