BEGIN TRANSACTION;
CREATE TABLE client_block_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id           INTEGER NOT NULL,
    block_reason        INTEGER NOT NULL,             -- снятая маска (что за биты были)
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
);
CREATE TABLE client_grace (
    client_id           INTEGER PRIMARY KEY,
    grace_used          INTEGER NOT NULL DEFAULT 0,   -- 0/1: бралась ли отсрочка в текущем периоде
    grace_pending_cut   INTEGER NOT NULL DEFAULT 0,   -- сек «долга», вычесть из следующего периода
    FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);
INSERT INTO "client_grace" VALUES(12,1,1209600);
CREATE TABLE client_grace_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id           INTEGER NOT NULL,
    grace_used          INTEGER NOT NULL DEFAULT 0,
    grace_pending_cut   INTEGER NOT NULL DEFAULT 0,
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
);
CREATE TABLE client_pause (
    client_id           INTEGER PRIMARY KEY,
    pause_active_since  TEXT,                         -- ISO входа; NULL = не на паузе (но строка может жить ради used_days)
    pause_reserved_days INTEGER NOT NULL DEFAULT 0,   -- зарезервировано дней вперёд (user/admin_fixed)
    pause_used_days     INTEGER NOT NULL DEFAULT 0,   -- израсходовано дней за период (только user)
    -- Счёт дней паузы (v2.22.0): годовая — 28 за период, ежемесячная — +2 за
    -- каждое своевременное продление (накопление до 12 таких). Вход в паузу
    -- списывает резерв, досрочный выход возвращает неиспользованное.
    pause_balance_days  INTEGER NOT NULL DEFAULT 0,
    pause_mode          TEXT,                         -- user | admin_fixed | admin_open
    pause_saved_end     TEXT,                         -- снимок period_end для admin_open
    resume_code         TEXT,                         -- одноразовый код email-выхода (NULL вне паузы)
    FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);
INSERT INTO "client_pause" VALUES(3,NULL,0,0,28,NULL,NULL,NULL);
INSERT INTO "client_pause" VALUES(4,NULL,0,0,2,NULL,NULL,NULL);
INSERT INTO "client_pause" VALUES(6,NULL,0,0,28,NULL,NULL,NULL);
INSERT INTO "client_pause" VALUES(7,NULL,0,0,28,NULL,NULL,NULL);
INSERT INTO "client_pause" VALUES(8,NULL,0,0,28,NULL,NULL,NULL);
INSERT INTO "client_pause" VALUES(9,NULL,0,0,2,NULL,NULL,NULL);
INSERT INTO "client_pause" VALUES(10,'2026-11-05T15:31:11+03:00',5,0,23,'user',NULL,'gtdEux7K');
INSERT INTO "client_pause" VALUES(11,'2026-11-05T15:31:11+03:00',10,0,2,'admin_fixed',NULL,NULL);
INSERT INTO "client_pause" VALUES(12,NULL,0,0,28,NULL,NULL,NULL);
INSERT INTO "client_pause" VALUES(13,NULL,0,0,28,NULL,NULL,NULL);
INSERT INTO "client_pause" VALUES(14,NULL,0,0,2,NULL,NULL,NULL);
INSERT INTO "client_pause" VALUES(15,NULL,0,0,28,NULL,NULL,NULL);
INSERT INTO "client_pause" VALUES(16,NULL,0,0,28,NULL,NULL,NULL);
CREATE TABLE client_pause_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id           INTEGER NOT NULL,
    pause_active_since  TEXT,
    pause_reserved_days INTEGER NOT NULL DEFAULT 0,
    pause_used_days     INTEGER NOT NULL DEFAULT 0,
    pause_balance_days  INTEGER NOT NULL DEFAULT 0,
    pause_mode          TEXT,
    pause_saved_end     TEXT,
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
);
CREATE TABLE client_quota (
    client_id           INTEGER PRIMARY KEY,
    traffic_limit       INTEGER NOT NULL DEFAULT 0,   -- байты, тотал-потолок за месяц; 0 = безлимит
    bonus_bytes         INTEGER NOT NULL DEFAULT 0,   -- разовая доп.квота текущего месяца
    bonus_granted_month INTEGER NOT NULL DEFAULT 0,   -- 0/1: выдавали ли доп.квоту в этом месяце
    traffic_notified    TEXT    NOT NULL DEFAULT '',  -- CSV меток трафик-уведомлений, сброс 1-го числа
    FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);
INSERT INTO "client_quota" VALUES(1,0,0,0,'');
INSERT INTO "client_quota" VALUES(2,0,0,0,'');
INSERT INTO "client_quota" VALUES(3,0,0,0,'');
INSERT INTO "client_quota" VALUES(4,0,0,0,'');
INSERT INTO "client_quota" VALUES(5,0,0,0,'');
INSERT INTO "client_quota" VALUES(6,0,0,0,'');
INSERT INTO "client_quota" VALUES(7,0,0,0,'dev_over:9');
INSERT INTO "client_quota" VALUES(8,2147483648,107374182400,1,'bonus,cli80,cli_over');
INSERT INTO "client_quota" VALUES(9,0,0,0,'');
INSERT INTO "client_quota" VALUES(10,0,0,0,'');
INSERT INTO "client_quota" VALUES(11,0,0,0,'');
INSERT INTO "client_quota" VALUES(12,0,0,0,'');
INSERT INTO "client_quota" VALUES(13,0,0,0,'');
INSERT INTO "client_quota" VALUES(14,0,0,0,'');
INSERT INTO "client_quota" VALUES(15,0,0,0,'');
INSERT INTO "client_quota" VALUES(16,0,0,0,'');
INSERT INTO "client_quota" VALUES(17,0,0,0,'');
INSERT INTO "client_quota" VALUES(18,0,0,0,'');
CREATE TABLE client_quota_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id           INTEGER NOT NULL,
    traffic_limit       INTEGER NOT NULL DEFAULT 0,
    bonus_bytes         INTEGER NOT NULL DEFAULT 0,
    bonus_granted_month INTEGER NOT NULL DEFAULT 0,
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
);
INSERT INTO "client_quota_histories" VALUES(1,8,2147483648,0,0,'2026-11-05T15:31:11+03:00','bonus_granted');
CREATE TABLE client_routing_domains (
    client_id           INTEGER NOT NULL,
    domain              TEXT    NOT NULL,             -- нормализованный (нижний регистр, без схемы/www)
    added_at            TEXT    NOT NULL,
    PRIMARY KEY (client_id, domain),
    FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);
INSERT INTO "client_routing_domains" VALUES(3,'example.org','2026-11-05T15:31:11+03:00');
INSERT INTO "client_routing_domains" VALUES(3,'example.net','2026-11-05T15:31:11+03:00');
CREATE TABLE client_subscription (
    client_id           INTEGER PRIMARY KEY,
    period_start        TEXT,                         -- ISO-8601 UTC+3; NULL у служебного
    period_end          TEXT,                         -- ISO-8601 UTC+3; NULL у служебного/бессрочного
    period_kind         TEXT,                         -- day|week|month|year|never
    status              TEXT    NOT NULL DEFAULT 'active',   -- active | expired
    notified_thresholds TEXT    NOT NULL DEFAULT '',  -- CSV порогов истечения
    FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);
INSERT INTO "client_subscription" VALUES(1,NULL,NULL,NULL,'active','');
INSERT INTO "client_subscription" VALUES(2,'2026-11-05T15:31:11+03:00',NULL,NULL,'active','');
INSERT INTO "client_subscription" VALUES(3,'2026-11-05T15:31:11+03:00','2027-11-05T15:31:11+03:00','year','active','');
INSERT INTO "client_subscription" VALUES(4,'2026-11-05T15:31:11+03:00','2026-12-05T15:31:11+03:00','month','active','');
INSERT INTO "client_subscription" VALUES(5,'2026-11-05T15:31:11+03:00',NULL,'never','active','');
INSERT INTO "client_subscription" VALUES(6,'2026-11-05T15:31:11+03:00','2027-11-05T15:31:11+03:00','year','active','');
INSERT INTO "client_subscription" VALUES(7,'2026-11-05T15:31:11+03:00','2027-11-05T15:31:11+03:00','year','active','');
INSERT INTO "client_subscription" VALUES(8,'2026-11-05T15:31:11+03:00','2027-11-05T15:31:11+03:00','year','active','');
INSERT INTO "client_subscription" VALUES(9,'2026-09-26T15:31:11+03:00','2026-11-02T15:31:11+03:00','month','expired','');
INSERT INTO "client_subscription" VALUES(10,'2026-11-05T15:31:11+03:00','2027-11-10T15:31:11+03:00','year','active','');
INSERT INTO "client_subscription" VALUES(11,'2026-11-05T15:31:11+03:00','2026-12-15T15:31:11+03:00','month','active','');
INSERT INTO "client_subscription" VALUES(12,'2025-11-07T15:31:11+03:00','2026-11-21T15:31:11+03:00','year','active','43200');
INSERT INTO "client_subscription" VALUES(13,'2026-11-05T15:31:11+03:00','2027-11-05T15:31:11+03:00','year','active','');
INSERT INTO "client_subscription" VALUES(14,'2026-09-06T15:31:11+03:00','2026-10-06T15:31:11+03:00','month','expired','');
INSERT INTO "client_subscription" VALUES(15,'2026-11-05T15:31:11+03:00','2027-11-05T15:31:11+03:00','year','active','');
INSERT INTO "client_subscription" VALUES(16,'2026-11-05T15:31:11+03:00','2027-11-05T15:31:11+03:00','year','active','');
INSERT INTO "client_subscription" VALUES(17,NULL,NULL,NULL,'active','');
INSERT INTO "client_subscription" VALUES(18,NULL,NULL,NULL,'active','');
CREATE TABLE client_subscription_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id           INTEGER NOT NULL,
    period_start        TEXT,
    period_end          TEXT,                         -- плановый конец (может ≠ archived_at)
    period_kind         TEXT,
    status              TEXT,
    archived_at         TEXT    NOT NULL,             -- фактический момент закрытия
    close_reason        TEXT
);
CREATE TABLE clients (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id               INTEGER UNIQUE,               -- nullable: до активации инвайта NULL
    name                TEXT    NOT NULL,
    device_limit        INTEGER NOT NULL DEFAULT 1,
    block_reason        INTEGER NOT NULL DEFAULT 0,   -- маска ClientBlock; 0 = не заблокирован
    activation_status   TEXT    NOT NULL DEFAULT 'pending',  -- pending | active
    invite_code         TEXT,                         -- гасится (NULL) после активации
    is_service          INTEGER NOT NULL DEFAULT 0,   -- 1 = служебный «Устройства без пользователя»
    created_at          TEXT    NOT NULL,
    -- Тип профиля: owner — со своей подпиской; guest —
    -- гость без подписки, держит переданные ему устройства одного владельца.
    kind                TEXT    NOT NULL DEFAULT 'owner',
    -- Имя Telegram-аккаунта (first + last name) — для ссылок на человека в
    -- текстах; обновляет middleware по каждому сообщению, пусто — ещё не писал.
    tg_name             TEXT    NOT NULL DEFAULT '',
    tg_name_at          TEXT,                         -- когда имя обновлялось; NULL — никогда
    tg_username         TEXT    NOT NULL DEFAULT '',  -- публичный @username, если есть: ссылка t.me/ работает у всех
    -- Условная маршрутизация. Здесь только
    -- РАЗРЕШЕНИЕ админа; само «включено» живёт пер-девайсно (devices.routing_on),
    -- а состояние профиля выводится из него. Снятие разрешения гасит эффект, но
    -- флаги устройств НЕ стирает: вернул разрешение — настройка восстановилась.
    routing_allowed     INTEGER NOT NULL DEFAULT 0    -- 0/1: админ разрешил фичу клиенту
);
INSERT INTO "clients" VALUES(1,NULL,'Устройства без пользователя',0,0,'active',NULL,1,'2026-11-05T15:31:11+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(2,100000001,'Администратор',0,0,'active','Cwhe1tmay5Ab',0,'2026-11-05T15:31:11+03:00','owner','Администратор','2026-11-05T15:31:11+03:00','admin_handle',0);
INSERT INTO "clients" VALUES(3,200000101,'Анна',3,0,'active',NULL,0,'2026-11-05T15:31:11+03:00','owner','Анна К.','2026-11-05T15:31:11+03:00','anna_k',1);
INSERT INTO "clients" VALUES(4,200000102,'Борис',2,0,'active',NULL,0,'2026-11-05T15:31:11+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(5,200000103,'Вера',2,0,'active',NULL,0,'2026-11-05T15:31:11+03:00','owner','Вера','2026-11-05T15:31:11+03:00','',0);
INSERT INTO "clients" VALUES(6,200000104,'Глеб',1,16,'active',NULL,0,'2026-11-05T15:31:11+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(7,200000105,'Дина',2,0,'active',NULL,0,'2026-11-05T15:31:11+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(8,200000106,'Егор',2,4,'active',NULL,0,'2026-11-05T15:31:11+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(9,200000107,'Жанна',1,1,'active',NULL,0,'2026-11-05T15:31:11+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(10,200000108,'Зоя',2,64,'active',NULL,0,'2026-11-05T15:31:11+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(11,200000109,'Игорь',1,0,'active',NULL,0,'2026-11-05T15:31:11+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(12,200000110,'Кира',1,0,'active',NULL,0,'2026-11-05T15:31:11+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(13,NULL,'Лев (ждёт)',2,0,'pending','CbWb4Pddeuic',0,'2026-11-05T15:31:11+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(14,NULL,'Мира (не пришла)',1,1,'pending','C09HVTALzk61',0,'2026-11-05T15:31:11+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(15,NULL,'Нина (перевыпуск)',1,0,'pending','CsORkroXlepJ',0,'2026-11-05T15:31:11+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(16,NULL,'Олег (ждёт, с устройством)',2,0,'pending','Crcr3GC3SX4Y',0,'2026-11-05T15:31:11+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(17,200000201,'Мама Веры',0,0,'active',NULL,0,'2026-11-05T15:31:11+03:00','guest','',NULL,'',0);
INSERT INTO "clients" VALUES(18,200000202,'Сын Бориса',0,0,'active',NULL,0,'2026-11-05T15:31:11+03:00','guest','',NULL,'',0);
CREATE TABLE clients_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id           INTEGER NOT NULL,             -- исходный id (снимок на момент удаления)
    tg_id               INTEGER,
    name                TEXT,
    device_limit        INTEGER,
    block_reason        INTEGER,
    is_service          INTEGER,
    created_at          TEXT,
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
);
CREATE TABLE device_friend (
    device_id           INTEGER PRIMARY KEY,
    friend_tg_id        INTEGER,
    friend_code         TEXT,                            -- инвайт-код
    friend_status       TEXT,                            -- pending
    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
);
INSERT INTO "device_friend" VALUES(18,NULL,'FWmjX4AJFlS6','pending');
CREATE TABLE device_friend_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id           INTEGER NOT NULL,
    client_id           INTEGER,                      -- владелец на момент архивации (для сшивки)
    friend_tg_id        INTEGER,
    friend_code         TEXT,
    friend_status       TEXT,
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
);
CREATE TABLE device_quota_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id           INTEGER NOT NULL,
    client_id           INTEGER,
    traffic_limit       INTEGER NOT NULL DEFAULT 0,
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
);
INSERT INTO "device_quota_histories" VALUES(1,9,7,0,'2026-11-05T15:31:11+03:00','limit_changed');
INSERT INTO "device_quota_histories" VALUES(2,8,7,0,'2026-11-05T15:31:11+03:00','limit_changed');
CREATE TABLE device_traffic (
    device_id           INTEGER PRIMARY KEY,
    traffic_limit       INTEGER NOT NULL DEFAULT 0,      -- байты, лимит устройства за месяц; 0 = безлимит
    traffic_rx_month    INTEGER NOT NULL DEFAULT 0,
    traffic_tx_month    INTEGER NOT NULL DEFAULT 0,
    traffic_rx_period   INTEGER NOT NULL DEFAULT 0,
    traffic_tx_period   INTEGER NOT NULL DEFAULT 0,
    rf_rx_month         INTEGER NOT NULL DEFAULT 0,      -- РФ-часть потребления за месяц (v3.1.0)
    rf_tx_month         INTEGER NOT NULL DEFAULT 0,
    last_handshake      INTEGER,                         -- unix; не затираем пустым
    missing_count       INTEGER NOT NULL DEFAULT 0,      -- сверок подряд без peer в конфиге
    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
);
INSERT INTO "device_traffic" VALUES(1,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(2,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(3,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(4,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(5,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(6,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(7,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(8,8589934592,51380224,91226112,51380224,91226112,0,0,1793881811,0);
INSERT INTO "device_traffic" VALUES(9,1073741824,629145600,734003200,629145600,734003200,0,0,1793881811,0);
INSERT INTO "device_traffic" VALUES(10,0,65997373440,54945382400,65997373440,54945382400,0,0,1793881811,0);
INSERT INTO "device_traffic" VALUES(11,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(12,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(13,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(14,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(15,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(16,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(17,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(18,0,0,0,0,0,0,0,NULL,0);
CREATE TABLE devices (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id           INTEGER NOT NULL,
    name                TEXT    NOT NULL,
    private_key         TEXT,                            -- nullable: NULL у пиров, подхваченных с сервера (карантин)
    public_key          TEXT    NOT NULL UNIQUE,         -- = clientId в терминах awg
    preshared_key       TEXT    NOT NULL,
    address             TEXT    NOT NULL UNIQUE,         -- 10.8.1.X ; UNIQUE = аллокатор
    block_reason        INTEGER NOT NULL DEFAULT 0,      -- маска DeviceBlock; 0 = не заблокирован
    routing_on          INTEGER NOT NULL DEFAULT 0,      -- 0/1: условная маршрутизация НА ЭТОМ устройстве
    -- Интерфейс, на котором живёт пир. ПУСТАЯ строка = интерфейс по умолчанию
    -- (config.AWG_INTERFACE), а не «неизвестно»: так миграция БД обходится без
    -- бэкфилла, а после переезда значение нормализуется обратно в пустое.
    iface               TEXT    NOT NULL DEFAULT '',
    is_gateway          INTEGER NOT NULL DEFAULT 0,      -- УСТАРЕЛО (v2.24.0): слоты шлюзов — таблица gateways; колонка пуста
    -- id старой строки у двойника, рождённого переездом. NULL = обычное
    -- устройство. По имени пару не собрать: name не уникален и его правят
    -- прямо в окне переезда.
    twin_of             INTEGER,
    created_at          TEXT    NOT NULL,
    -- Держатель: кто управляет устройством через бота,
    -- если не владелец. Слот, квота, подписка — у владельца (client_id).
    -- NULL = своё устройство.
    holder_client_id    INTEGER,
    FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE,
    FOREIGN KEY (holder_client_id) REFERENCES clients(id) ON DELETE SET NULL
);
INSERT INTO "devices" VALUES(1,2,'Админ','rohwVVdGSPdZmIZsRi1WElw0MIiim2nHRRi2ywjq2VE=','0CKbNBrvGtFVOuBTSdxZr5lRtYPDD1JJtgYROE35I1E=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.2',0,0,'',0,NULL,'2026-11-05T15:31:11+03:00',NULL);
INSERT INTO "devices" VALUES(2,2,'Ноутбук админа','8mjIs6VQVSF+hwdtfwKWDF5YfvG8EBnl35/STEjySPo=','I8eBi75PMq2t2wGfXnwtKrUR/B5IMdyffQMvT6be6E0=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.3',0,0,'',0,NULL,'2026-11-05T15:31:11+03:00',NULL);
INSERT INTO "devices" VALUES(3,3,'Телефон','ILzSzAFRpB48JPmWo9ZyCDyiZlRkISrJavb5cxnthsc=','326HIRgjER+TvTJOrbbjqx6fDfTsyp1+iqMwJqX2NzU=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.4',32,0,'',0,NULL,'2026-11-05T15:31:11+03:00',NULL);
INSERT INTO "devices" VALUES(4,3,'Ноутбук','IIraHUratK5sI/FsvyElOutrfsal3zjno2XNCP3MGXI=','ei5egFegfXBo8Z2SIcobi7I8ihrW3o2BueGIClIdjRM=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.5',8,0,'',0,NULL,'2026-11-05T15:31:11+03:00',NULL);
INSERT INTO "devices" VALUES(5,4,'Телефон','kWuSw0M1+tnA/60TUHthb7oQLHPbPXW59elH1mUz95k=','pzQQ9ZgiSafFHtGO2Uy3IuK8t5aZ+03DCoICHt5q63g=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.6',16,0,'',0,NULL,'2026-11-05T15:31:11+03:00',NULL);
INSERT INTO "devices" VALUES(6,5,'Планшет','1yIuah9RE19085AOpWZ9kv/VQudSdPbIr2xK5D5GT/4=','Y0VDN+GJk+4SS14gtw+Wk3Biv4eIv04OSUcC2wMC3AQ=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.7',0,0,'',0,NULL,'2026-11-05T15:31:11+03:00',NULL);
INSERT INTO "devices" VALUES(7,6,'Телефон','qjNxGeKnBmuIYxXdtAnZHhcF9gJVBGwLR12gUwxPr70=','rdraPjmmiY+Qh5ZfLCAQ+5CEYoZyOJIc1FPuFBNj1Eg=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.8',16,0,'',0,NULL,'2026-11-05T15:31:11+03:00',NULL);
INSERT INTO "devices" VALUES(8,7,'Телефон','Ki4OGYs4mBDCcHwoafVjITy9ElYEe4bb6ZjXOJpGKuU=','vDYVsmkME2KhPGRMYAyKfqDmj9ZIYD3A93OSGHLB+lM=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.9',0,0,'',0,NULL,'2026-11-05T15:31:11+03:00',NULL);
INSERT INTO "devices" VALUES(9,7,'Телевизор','6sfL1gO5FGs2R0S554qihJO9G9XjHuoieVyHKB4UstA=','Nc0AAWVQiKbqVLpZnXuasWk58InrJWRIoK0Ld9E1Fh0=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.10',2,0,'',0,NULL,'2026-11-05T15:31:11+03:00',NULL);
INSERT INTO "devices" VALUES(10,8,'Телефон','yxht9kkoi5v7EEMSOXuIMnFpMjdN2aoZcgTtiWRTNEo=','bHC5nh1CptP++RunkbV8XroeRjGASAJjyWCKvaUxKB4=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.11',4,0,'',0,NULL,'2026-11-05T15:31:11+03:00',NULL);
INSERT INTO "devices" VALUES(11,9,'Телефон','nwyi7Eh6Z2ecmOhz28/TBysEOOPlaUG+PSOZe75zH2o=','9Z/l78NHOno0Wx4VK54abHSDL2ebzPkvKXAvUasPoQo=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.12',1,0,'',0,NULL,'2026-11-05T15:31:11+03:00',NULL);
INSERT INTO "devices" VALUES(12,10,'Телефон','1iA/7RW+qJz4PSTWYyb+O+T8xVoVDagoSByz9jIydu4=','aTSf5dAFdOgd/6hw9j86EepD2352VOy7J1I9wfYgEEY=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.13',64,0,'',0,NULL,'2026-11-05T15:31:11+03:00',NULL);
INSERT INTO "devices" VALUES(13,11,'Телефон','UTGbXbp85pEpZEXVE156E0Wz03F0aA7zhN1osfVyQg0=','wERkENvHWHHw4bcTTuGM2n7A5t70fdxFXr2QtmqDkBc=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.14',0,0,'',0,NULL,'2026-11-05T15:31:11+03:00',NULL);
INSERT INTO "devices" VALUES(14,12,'Телефон','Kjz3/CnLgttFG+6AurivzADX91Gqe9G5/7e05A/2gGw=','B/P6f1T0ifvsTTvNkjbQuYrSpS9KDHqaJv9EB0TWLXE=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.15',0,0,'',0,NULL,'2026-11-05T15:31:11+03:00',NULL);
INSERT INTO "devices" VALUES(15,16,'Роутер','3accXBySO9QAPyQhmIC11AbmZgTjQl9qRsGg9/voPuA=','/JttSpqJDh573lrN59xGKp17w2Ho2YYY1XnD2K0kHWg=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.16',0,0,'',0,NULL,'2026-11-05T15:31:11+03:00',NULL);
INSERT INTO "devices" VALUES(16,5,'Телефон мамы','kygzg/Kv9NfhQs4MieJNXodk8JidcRRaOLb8nOVccOY=','cwjTaY03JCOgeUZq0u25mwIAvjbZA1z+gwwU+90c7WI=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.17',0,0,'',0,NULL,'2026-11-05T15:31:11+03:00',17);
INSERT INTO "devices" VALUES(17,4,'Ноутбук сына','tIWYQ50wvJHLd5cs9rnQ2vKTGyENSGSQXhkhs/Kom3c=','UlGE0FdV+tAkNTbhP1fw+zyL0Shu2+mhin/dbHlywwE=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.18',0,0,'',0,NULL,'2026-11-05T15:31:11+03:00',18);
INSERT INTO "devices" VALUES(18,10,'Приставка','BAlOCq/ZFg1hVlCJCt4lnsOeASnYLcHnchyMb0hn5HM=','yrMEDwbd5CgWu7u3sbZ/zb6zNIxwRudfmi0+b+D/Hjs=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.19',64,0,'',0,NULL,'2026-11-05T15:31:11+03:00',NULL);
CREATE TABLE devices_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id           INTEGER NOT NULL,
    client_id           INTEGER,
    name                TEXT,
    public_key          TEXT,
    address             TEXT,
    block_reason        INTEGER,
    traffic_limit       INTEGER,                      -- лимит на момент снимка
    created_at          TEXT,
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
);
CREATE TABLE gateways (
    id            INTEGER PRIMARY KEY,                   -- номер слота: 1, 2 …
    device_id     INTEGER NOT NULL UNIQUE,               -- аплинк шлюза — устройство админа
    link_if       TEXT    NOT NULL UNIQUE,               -- awglink, awglink2
    link_port     INTEGER NOT NULL UNIQUE,               -- 443, 8443
    link_cidr     TEXT    NOT NULL UNIQUE,               -- 10.99.99.0/30
    preferred     INTEGER NOT NULL DEFAULT 0,            -- 0/1: берёт трафик при холодном старте
    lan_subnets   TEXT    NOT NULL DEFAULT '',           -- локальные подсети за шлюзом, через пробел
    label         TEXT    NOT NULL DEFAULT '',           -- подпись места («дача»)
    lan_mode      INTEGER NOT NULL DEFAULT 0,            -- 0/1: «за шлюзом — без VPN»
    created_at    TEXT    NOT NULL,
    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
);
CREATE TABLE jrn_counts (
    s             INTEGER PRIMARY KEY AUTOINCREMENT,     -- номер пачки у получателя (jrn_seen) — только растёт
    month         TEXT    NOT NULL,                      -- 'YYYY-MM' по поясу бота
    device_id     INTEGER NOT NULL,
    rx            INTEGER NOT NULL DEFAULT 0,
    tx            INTEGER NOT NULL DEFAULT 0,
    rf_rx         INTEGER NOT NULL DEFAULT 0,
    rf_tx         INTEGER NOT NULL DEFAULT 0,
    hs            INTEGER                                -- последнее рукопожатие (unix), максимум
);
CREATE TABLE jrn_events (
    i             INTEGER PRIMARY KEY AUTOINCREMENT,     -- сквозной номер линии: не переиспользуется и после удаления
    e             INTEGER NOT NULL,                      -- эпоха
    t             TEXT    NOT NULL,                      -- таблица
    op            TEXT    NOT NULL,                      -- I | U | D | month | period | tmerge
    k             TEXT    NOT NULL,                      -- JSON ключа строки (или аргументов операции)
    c             TEXT,                                  -- JSON: колонки решений → новые значения
    o             TEXT,                                  -- JSON: прежние значения тех же колонок
    at            TEXT    NOT NULL
);
CREATE TABLE jrn_meta (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    epoch         INTEGER NOT NULL DEFAULT 0,            -- номер права записи; растёт на каждой передаче
    holder        TEXT    NOT NULL DEFAULT 'self',       -- self | peer (гость)
    role          TEXT    NOT NULL DEFAULT 'holder',     -- holder | follower: пишет ли решения этот процесс
    capture       INTEGER NOT NULL DEFAULT 0,            -- 1 — пара с журналом: решения пишутся событиями
    applying      INTEGER NOT NULL DEFAULT 0,
    applied       INTEGER NOT NULL DEFAULT 0,            -- последний применённый номер чужого события
    acked         INTEGER NOT NULL DEFAULT 0,            -- последний номер, подтверждённый резервом
    snap_i        INTEGER NOT NULL DEFAULT 0,            -- не используется (снимок — rsv_jrn_out.snap_i); снять при следующей правке схемы
    fork_i        INTEGER NOT NULL DEFAULT 0,            -- точка расхождения последней передачи
    cnt_bn        INTEGER NOT NULL DEFAULT 0,            -- пачки счётчиков этого хоста: последний выданный номер,
    cnt_ack       INTEGER NOT NULL DEFAULT 0,            --   последний подтверждённый,
    cnt_s0        INTEGER NOT NULL DEFAULT 0,            --   строки последней пачки (s0, s1]
    cnt_s1        INTEGER NOT NULL DEFAULT 0,
    changed_at    TEXT    NOT NULL DEFAULT '',           -- момент последней передачи (для диагностики: sqlite3)
    why           TEXT    NOT NULL DEFAULT ''            -- факт передачи (для диагностики: sqlite3)
);
INSERT INTO "jrn_meta" VALUES(1,0,'self','holder',0,0,0,0,0,0,0,0,0,0,'','');
CREATE TABLE jrn_seen (
    host          TEXT    PRIMARY KEY,
    s             INTEGER NOT NULL
);
CREATE TABLE jrn_tail (
    i             INTEGER PRIMARY KEY,
    e             INTEGER NOT NULL,
    t             TEXT    NOT NULL,
    op            TEXT    NOT NULL,
    k             TEXT    NOT NULL,
    c             TEXT,
    o             TEXT,
    at            TEXT    NOT NULL,
    state         TEXT    NOT NULL DEFAULT 'wait'        -- hold (отложен до точки расхождения) | wait (откачен, к отправке)
);
CREATE TABLE migration_cohort (
    device_id           INTEGER PRIMARY KEY,             -- id СТАРОГО устройства
    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
);
CREATE TABLE reserve_peer (
    id            INTEGER PRIMARY KEY,
    name          TEXT    NOT NULL DEFAULT '',           -- имя сервера резерва (его client_config.server_name)
    host          TEXT    NOT NULL,                      -- собственный адрес резерва
    pair_if       TEXT    NOT NULL,                      -- awgpair
    pair_port     INTEGER NOT NULL,                      -- порт линка пары у меня
    peer_port     INTEGER NOT NULL,                      -- порт линка пары у резерва
    pair_cidr     TEXT    NOT NULL,                      -- 10.99.98.0/30
    listener      INTEGER NOT NULL DEFAULT 0,            -- 1: канал пары слушаю я (пригласивший)
    bot_username  TEXT    NOT NULL DEFAULT '',           -- @бот резерва: ссылка в мою роль у него
    peer_admin_id INTEGER NOT NULL DEFAULT 0,            -- ADMIN_ID другой стороны: его роль в моём боте
    created_at    TEXT    NOT NULL
);
CREATE TABLE reserve_traffic_monthly (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    month         TEXT    NOT NULL,                      -- 'YYYY-MM' по поясу бота
    dir           TEXT    NOT NULL,                      -- out | in
    rx            INTEGER NOT NULL DEFAULT 0,
    tx            INTEGER NOT NULL DEFAULT 0,
    archived_at   TEXT    NOT NULL
);
CREATE TABLE rf_samples (
    device_id           INTEGER PRIMARY KEY,
    last_up             INTEGER NOT NULL,
    last_dn             INTEGER NOT NULL,
    last_update         TEXT    NOT NULL,
    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
);
CREATE TABLE server_state (
    key                 TEXT PRIMARY KEY,
    value               TEXT NOT NULL
);
INSERT INTO "server_state" VALUES('db_line','6cc891d461d68d41');
INSERT INTO "server_state" VALUES('service_started_at','2026-01-01T00:00:00+03:00');
INSERT INTO "server_state" VALUES('last_server_ok','1');
INSERT INTO "server_state" VALUES('admin_bootstrap_device','1');
INSERT INTO "server_state" VALUES('bot_identity','38a6798b000f870d');
INSERT INTO "server_state" VALUES('online_count','3');
INSERT INTO "server_state" VALUES('online_polled_at','1793881871');
INSERT INTO "server_state" VALUES('rt_infra_bad','');
INSERT INTO "server_state" VALUES('backup_passphrase','DUMMY db420 fixture phrase');
CREATE TABLE server_traffic_monthly (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    month               TEXT    NOT NULL,
    rf_rx               INTEGER NOT NULL DEFAULT 0,
    rf_tx               INTEGER NOT NULL DEFAULT 0,
    archived_at         TEXT    NOT NULL
);
CREATE TABLE traffic_monthly (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id           INTEGER NOT NULL,
    client_id           INTEGER,
    month               TEXT    NOT NULL,             -- 'YYYY-MM' завершившегося месяца
    rx                  INTEGER NOT NULL DEFAULT 0,
    tx                  INTEGER NOT NULL DEFAULT 0,
    rf_rx               INTEGER NOT NULL DEFAULT 0,      -- РФ-часть месяца (v3.1.0)
    rf_tx               INTEGER NOT NULL DEFAULT 0,
    archived_at         TEXT    NOT NULL
);
CREATE TABLE traffic_samples (
    device_id           INTEGER PRIMARY KEY,
    last_rx             INTEGER NOT NULL,
    last_tx             INTEGER NOT NULL,
    last_update         TEXT    NOT NULL,             -- когда счётчики последний раз менялись
    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
);
INSERT INTO "traffic_samples" VALUES(8,52428800,94371840,'2026-11-05T15:31:11+03:00');
INSERT INTO "traffic_samples" VALUES(9,629145600,734003200,'2026-11-05T15:31:11+03:00');
INSERT INTO "traffic_samples" VALUES(10,65997373440,54945382400,'2026-11-05T15:31:11+03:00');
CREATE TABLE ui_state (
    chat_id             INTEGER PRIMARY KEY,
    nav_message_id      INTEGER,              -- id единственного активного нав-сообщения
    content_msg_ids     TEXT                  -- JSON-список id выданных контент-сообщений (ссылка/QR/файл)
);
CREATE INDEX idx_devices_client   ON devices(client_id);
CREATE INDEX idx_devices_holder   ON devices(holder_client_id) WHERE holder_client_id IS NOT NULL;
CREATE INDEX idx_clients_invite   ON clients(invite_code);
CREATE UNIQUE INDEX idx_devices_gateway ON devices(is_gateway) WHERE is_gateway = 1;
CREATE UNIQUE INDEX idx_gateways_preferred ON gateways(preferred) WHERE preferred = 1;
CREATE UNIQUE INDEX idx_rsv_tm_month_dir ON reserve_traffic_monthly(month, dir);
CREATE INDEX idx_sub_end          ON client_subscription(status, period_end);
CREATE INDEX idx_friend_tg        ON device_friend(friend_tg_id);
CREATE INDEX idx_friend_code      ON device_friend(friend_code);
CREATE INDEX idx_h_pause_at   ON client_pause_histories(archived_at);
CREATE INDEX idx_h_pause_cli  ON client_pause_histories(client_id);
CREATE INDEX idx_h_grace_at   ON client_grace_histories(archived_at);
CREATE INDEX idx_h_grace_cli  ON client_grace_histories(client_id);
CREATE INDEX idx_h_sub_at     ON client_subscription_histories(archived_at);
CREATE INDEX idx_h_sub_cli    ON client_subscription_histories(client_id);
CREATE INDEX idx_h_quota_at   ON client_quota_histories(archived_at);
CREATE INDEX idx_h_quota_cli  ON client_quota_histories(client_id);
CREATE INDEX idx_h_friend_at  ON device_friend_histories(archived_at);
CREATE INDEX idx_h_friend_dev ON device_friend_histories(device_id);
CREATE INDEX idx_h_block_at   ON client_block_histories(archived_at);
CREATE INDEX idx_h_block_cli  ON client_block_histories(client_id);
CREATE INDEX idx_h_clients_at ON clients_histories(archived_at);
CREATE INDEX idx_h_devices_at ON devices_histories(archived_at);
CREATE INDEX idx_h_dquota_at   ON device_quota_histories(archived_at);
CREATE INDEX idx_h_dquota_dev  ON device_quota_histories(device_id);
CREATE INDEX idx_tm_at        ON traffic_monthly(archived_at);
CREATE INDEX idx_tm_dev_month ON traffic_monthly(device_id, month);
CREATE INDEX idx_tm_cli       ON traffic_monthly(client_id);
CREATE UNIQUE INDEX idx_devices_twin_uniq ON devices(twin_of) WHERE twin_of IS NOT NULL;
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('clients',18);
INSERT INTO "sqlite_sequence" VALUES('jrn_events',0);
INSERT INTO "sqlite_sequence" VALUES('devices',18);
INSERT INTO "sqlite_sequence" VALUES('device_quota_histories',2);
INSERT INTO "sqlite_sequence" VALUES('jrn_counts',0);
INSERT INTO "sqlite_sequence" VALUES('client_quota_histories',1);
COMMIT;
