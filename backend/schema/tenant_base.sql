-- ECMS 租户基础 schema
-- 来源：DNA 生产库（2026-10-19 导出），已排除历史备份表 *_bak_*
-- 用法：sqlite3 <新库路径> < tenant_base.sql   （或用 init_tenant_db.py 调用）
-- 注意：本文件是「建表基线」，不含任何业务数据。

PRAGMA journal_mode=WAL;

-- ---- alarm_rules ----
CREATE TABLE alarm_rules (
        id INTEGER PRIMARY KEY AUTOINCREMENT, device_group TEXT, metric TEXT,
        threshold REAL, operator TEXT, level TEXT, message TEXT, enabled INTEGER DEFAULT 1
    );

-- ---- alarms ----
CREATE TABLE alarms (
        id INTEGER PRIMARY KEY AUTOINCREMENT, device_group TEXT, meter_name TEXT,
        alarm_level TEXT, alarm_msg TEXT, current_value REAL, threshold_value REAL,
        status TEXT DEFAULT 'active', created_at TEXT, resolved_at TEXT
    , handle_result TEXT, handled_by TEXT, handled_at TEXT);

-- ---- carbon_audit ----
CREATE TABLE carbon_audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        year INTEGER,
        audit_status TEXT DEFAULT 'pending',
        audit_opinion TEXT,
        audited_by TEXT,
        audited_at TEXT,
        items TEXT,
        updated_at TEXT
    , stages TEXT);

-- ---- carbon_quotas ----
CREATE TABLE carbon_quotas (
        id INTEGER PRIMARY KEY AUTOINCREMENT, year INTEGER, total_quota_ton REAL,
        used_ton REAL DEFAULT 0, org_id INTEGER DEFAULT 1
    );

-- ---- carbon_trade_prices ----
CREATE TABLE carbon_trade_prices (id INTEGER PRIMARY KEY AUTOINCREMENT, trade_date DATE, price REAL, volume INTEGER, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);

-- ---- carbon_trades ----
CREATE TABLE carbon_trades (
        id INTEGER PRIMARY KEY AUTOINCREMENT, trade_date DATE, direction VARCHAR(10),
        quantity_ton REAL, price REAL, amount REAL, operator VARCHAR(50),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);

-- ---- ccer_projects ----
CREATE TABLE ccer_projects (id INTEGER PRIMARY KEY AUTOINCREMENT, project_name VARCHAR(200), project_type VARCHAR(100), status VARCHAR(50), estimated_reduction REAL, progress INTEGER, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);

-- ---- daily_energy ----
CREATE TABLE daily_energy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date DATE NOT NULL,
    energy_type VARCHAR(20) NOT NULL,
    value DECIMAL(15,2) NOT NULL,
    unit VARCHAR(10),
    scope VARCHAR(20) DEFAULT 'scope2',
    source_type VARCHAR(20) DEFAULT 'purchased',
    generation_method VARCHAR(30) DEFAULT 'actual',
    decomposition_method VARCHAR(30) DEFAULT 'follow_electricity',
    quality_flag VARCHAR(20) DEFAULT 'actual',
    data_source VARCHAR(50) DEFAULT 'manual',
    notes TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(date, energy_type)
);

-- ---- data_dict_items ----
CREATE TABLE data_dict_items (id INTEGER PRIMARY KEY AUTOINCREMENT, dict_type_id INTEGER, item_key VARCHAR(50), item_value VARCHAR(100), sort_order INTEGER DEFAULT 0, extra TEXT, enabled INTEGER DEFAULT 1, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);

-- ---- data_dict_types ----
CREATE TABLE data_dict_types (id INTEGER PRIMARY KEY AUTOINCREMENT, dict_code VARCHAR(50) UNIQUE, dict_name VARCHAR(100), description TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);

-- ---- data_sources ----
CREATE TABLE data_sources (id INTEGER PRIMARY KEY AUTOINCREMENT, source_name VARCHAR(100), source_type VARCHAR(50), config TEXT, status VARCHAR(20) DEFAULT 'active', last_data_at TIMESTAMP, remark TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);

-- ---- device_energy ----
CREATE TABLE "device_energy" (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp DATETIME NOT NULL,
    device_name TEXT NOT NULL,
    power_kw REAL,
    energy_kwh REAL,
    current_a REAL DEFAULT 0,
    voltage_v REAL DEFAULT 380,
    power_factor REAL DEFAULT 0.92,
    device_id INTEGER
);

-- ---- device_groups ----
CREATE TABLE device_groups (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, type TEXT NOT NULL,
        count INTEGER, rated_kw REAL, ratio_pct REAL, location TEXT DEFAULT ''
    );

-- ---- devices ----
CREATE TABLE devices (id INTEGER PRIMARY KEY AUTOINCREMENT,device_code VARCHAR(50) UNIQUE NOT NULL,device_name VARCHAR(200) NOT NULL,work_center_id INTEGER REFERENCES work_centers(id),rated_power REAL,device_type VARCHAR(100),tags TEXT,status VARCHAR(20) DEFAULT 'active',notes TEXT,created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, utilization REAL, process_category VARCHAR(200), input_energy VARCHAR(200), output_impact VARCHAR(200), impact_level VARCHAR(200), system_id VARCHAR(200), emission_source VARCHAR(200));

-- ---- emission_factors ----
CREATE TABLE emission_factors (
        id INTEGER PRIMARY KEY AUTOINCREMENT, factor_type TEXT, value REAL, effective_year INTEGER
    );

-- ---- energy_records ----
CREATE TABLE "energy_records" (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp DATETIME NOT NULL,
    total_active_power_kw REAL,
    compressor_power_kw REAL,
    milling_power_kw REAL,
    cnc_power_kw REAL,
    testbench_power_kw REAL,
    aux_power_kw REAL,
    total_energy_kwh REAL,
    power_factor REAL DEFAULT 0.92,
    phase_current_a REAL DEFAULT 0,
    phase_voltage_v REAL DEFAULT 380
);

-- ---- import_logs ----
CREATE TABLE import_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        table_name VARCHAR(50), file_name VARCHAR(200), records_imported INTEGER DEFAULT 0,
        status VARCHAR(20), error_message TEXT, imported_by VARCHAR(50),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);

-- ---- operation_logs ----
CREATE TABLE operation_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, action TEXT,
        target TEXT, details TEXT, created_at TEXT
    );

-- ---- optimization_tasks ----
CREATE TABLE optimization_tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, suggestion TEXT,
        expected_saving_kwh REAL, device_group TEXT, status TEXT DEFAULT 'pending',
        created_at TEXT, completed_at TEXT
    );

-- ---- org_structure ----
CREATE TABLE org_structure (
        id INTEGER PRIMARY KEY, name TEXT, parent_id INTEGER, level INTEGER
    );

-- ---- production_data ----
CREATE TABLE "production_data" (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date DATE NOT NULL,
    units_produced INTEGER,
    daily_output_value REAL
);

-- ---- role_permissions ----
CREATE TABLE role_permissions (
        role VARCHAR(20), perm VARCHAR(30), PRIMARY KEY(role, perm));

-- ---- supplier_carbon_data ----
CREATE TABLE supplier_carbon_data (id INTEGER PRIMARY KEY AUTOINCREMENT, supplier_code VARCHAR(50), supplier_id INTEGER, report_month DATE, production_units INTEGER DEFAULT 0, electricity_kwh REAL DEFAULT 0, natural_gas_m3 REAL DEFAULT 0, steam_ton REAL DEFAULT 0, water_ton REAL DEFAULT 0, diesel_l REAL DEFAULT 0, gasoline_l REAL DEFAULT 0, coal_ton REAL DEFAULT 0, compressed_air_m3 REAL DEFAULT 0, calculated_co2_kg REAL DEFAULT 0, carbon_score REAL DEFAULT 0, carbon_level VARCHAR(10), notes TEXT, data_source VARCHAR(20) DEFAULT 'excel', submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE(supplier_code, report_month));

-- ---- supplier_users ----
CREATE TABLE supplier_users (id INTEGER PRIMARY KEY AUTOINCREMENT, supplier_id INTEGER, username VARCHAR(100) UNIQUE, password_hash VARCHAR(128), api_key VARCHAR(64), must_change_password INTEGER DEFAULT 1, is_active INTEGER DEFAULT 1, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);

-- ---- suppliers ----
CREATE TABLE suppliers (id INTEGER PRIMARY KEY AUTOINCREMENT, supplier_code VARCHAR(50) UNIQUE, supplier_name VARCHAR(200), contact_person VARCHAR(100), contact_email VARCHAR(200), contact_phone VARCHAR(50), carbon_score REAL DEFAULT 0, carbon_level VARCHAR(10), annual_co2_ton REAL DEFAULT 0, status VARCHAR(20) DEFAULT 'active', source VARCHAR(20) DEFAULT 'manual', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);

-- ---- system_config ----
CREATE TABLE system_config (
        id INTEGER PRIMARY KEY AUTOINCREMENT, config_key TEXT UNIQUE, config_value TEXT, description TEXT
    );

-- ---- users ----
CREATE TABLE users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username VARCHAR(50) UNIQUE,
    password_hash VARCHAR(128),
    role VARCHAR(20),
    real_name VARCHAR(50),
    status VARCHAR(20) DEFAULT 'active',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);

-- ---- work_centers ----
CREATE TABLE work_centers (id INTEGER PRIMARY KEY AUTOINCREMENT,code VARCHAR(50) UNIQUE,name VARCHAR(200) NOT NULL,parent_id INTEGER REFERENCES work_centers(id),level INTEGER DEFAULT 1,rated_power REAL,location VARCHAR(200),tags TEXT,sort_order INTEGER DEFAULT 0,created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);

CREATE INDEX idx_alarms_ts ON alarms(created_at);
CREATE INDEX idx_de_date ON daily_energy(date DESC);
CREATE INDEX idx_de_type_date ON daily_energy(energy_type, date);
CREATE INDEX idx_de_device_ts ON device_energy(device_id, timestamp);
-- 时间轴覆盖索引：含 energy_kwh，按区间 SUM(energy_kwh) 走纯索引扫描免回表。
-- 已覆盖 (timestamp) 前缀，故不再单建 idx_device_ts 窄索引。
CREATE INDEX idx_device_ts_kwh ON device_energy(timestamp, energy_kwh);
-- 覆盖索引：/api/device/energy_check 的全历史逐设备 MAX/AVG/COUNT/SUM 聚合走纯索引扫描免回表
CREATE INDEX IF NOT EXISTS idx_de_dev_pw_kwh ON device_energy(device_id, power_kw, energy_kwh);
CREATE INDEX idx_devices_work_center ON devices(work_center_id);
CREATE INDEX idx_energy_ts ON energy_records(timestamp);
CREATE INDEX idx_logs_ts ON operation_logs(created_at);
CREATE INDEX idx_prod_date ON production_data(date);
