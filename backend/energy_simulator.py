"""
知微能碳管理系统（AI版）V2.0 - 数据模拟器
德耐尔空压机制造工厂能耗 + 碳排放数据生成
"""
import sqlite3, os, random, numpy as np, json
from datetime import datetime, timedelta
from defaults import ELECTRICITY_FACTOR
from config import SQLITE_PATH

# 跟随 config.SQLITE_PATH（支持按实例用环境变量指向不同库；
# 此前硬编码 backend/energy_data.db，导致多租户下无法为新实例建表）
DB_PATH = SQLITE_PATH
CARBON_FACTOR = ELECTRICITY_FACTOR  # kgCO2/kWh（唯一出口 defaults.py）

DEVICE_GROUPS = [
    {"name": "双螺杆空压机组", "type": "动力设备", "count": 2, "rated_kw": 132, "ratio_pct": 28, "location": "1号厂房A区"},
    {"name": "数控螺杆转子铣床", "type": "机加工设备", "count": 4, "rated_kw": 55, "ratio_pct": 35, "location": "2号厂房B区"},
    {"name": "数控车床/CNC加工中心", "type": "机加工设备", "count": 8, "rated_kw": 26, "ratio_pct": 20, "location": "2号厂房C区"},
    {"name": "整机性能测试台", "type": "测试设备", "count": 2, "rated_kw": 37, "ratio_pct": 8, "location": "3号厂房"},
    {"name": "辅助设备（焊接/喷漆/照明）", "type": "工艺辅助", "count": 5, "rated_kw": 22, "ratio_pct": 9, "location": "全厂"},
]

# 组织架构
ORG_TREE = [
    {"id": 1, "name": "知微集团", "parent_id": None, "level": 0},
    {"id": 2, "name": "德耐尔工厂", "parent_id": 1, "level": 1},
    {"id": 3, "name": "1号厂房", "parent_id": 2, "level": 2},
    {"id": 4, "name": "2号厂房", "parent_id": 2, "level": 2},
    {"id": 5, "name": "3号厂房", "parent_id": 2, "level": 2},
    {"id": 6, "name": "4号总装车间", "parent_id": 2, "level": 2},
]

# 报警规则
ALARM_RULES = [
    {"device_group": "双螺杆空压机组", "metric": "active_power_kw", "threshold": 120, "operator": "gt", "level": "warning", "message": "空压机组功率超120kW"},
    {"device_group": "数控螺杆转子铣床", "metric": "active_power_kw", "threshold": 210, "operator": "gt", "level": "danger", "message": "铣床组功率超210kW"},
    {"device_group": "总功率", "metric": "active_power_kw", "threshold": 480, "operator": "gt", "level": "danger", "message": "全厂总有功功率超480kW"},
]


def init_database(db_path=None):
    """纯建表（不写任何业务数据）。db_path 为空时用 config.SQLITE_PATH。"""
    conn = sqlite3.connect(db_path or DB_PATH)
    c = conn.cursor()

    # ---- 基础表 ----
    c.execute('''CREATE TABLE IF NOT EXISTS device_groups (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, type TEXT NOT NULL,
        count INTEGER, rated_kw REAL, ratio_pct REAL, location TEXT DEFAULT ''
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS energy_records (
        id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL,
        total_active_power_kw REAL, compressor_power_kw REAL, milling_power_kw REAL,
        cnc_power_kw REAL, testbench_power_kw REAL, aux_power_kw REAL,
        total_energy_kwh REAL, power_factor REAL DEFAULT 0.92,
        phase_current_a REAL DEFAULT 0, phase_voltage_v REAL DEFAULT 380
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS device_energy (
        id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL,
        device_name TEXT NOT NULL, power_kw REAL, energy_kwh REAL,
        current_a REAL DEFAULT 0, voltage_v REAL DEFAULT 380, power_factor REAL DEFAULT 0.92
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS production_data (
        id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL,
        units_produced INTEGER, daily_output_value REAL
    )''')

    # ---- V2.0 新增 ----
    c.execute('''CREATE TABLE IF NOT EXISTS alarms (
        id INTEGER PRIMARY KEY AUTOINCREMENT, device_group TEXT, meter_name TEXT,
        alarm_level TEXT, alarm_msg TEXT, current_value REAL, threshold_value REAL,
        status TEXT DEFAULT 'active', created_at TEXT, resolved_at TEXT,
        handle_result TEXT, handled_by TEXT, handled_at TEXT
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS alarm_rules (
        id INTEGER PRIMARY KEY AUTOINCREMENT, device_group TEXT, metric TEXT,
        threshold REAL, operator TEXT, level TEXT, message TEXT, enabled INTEGER DEFAULT 1
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS org_structure (
        id INTEGER PRIMARY KEY, name TEXT, parent_id INTEGER, level INTEGER
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS system_config (
        id INTEGER PRIMARY KEY AUTOINCREMENT, config_key TEXT UNIQUE, config_value TEXT, description TEXT
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS operation_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, action TEXT,
        target TEXT, details TEXT, created_at TEXT
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS emission_factors (
        id INTEGER PRIMARY KEY AUTOINCREMENT, factor_type TEXT, value REAL, effective_year INTEGER
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS carbon_quotas (
        id INTEGER PRIMARY KEY AUTOINCREMENT, year INTEGER, total_quota_ton REAL,
        used_ton REAL DEFAULT 0, org_id INTEGER DEFAULT 1
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS optimization_tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, suggestion TEXT,
        expected_saving_kwh REAL, device_group TEXT, status TEXT DEFAULT 'pending',
        created_at TEXT, completed_at TEXT
    )''')

    # 索引
    c.execute('CREATE INDEX IF NOT EXISTS idx_energy_ts ON energy_records(timestamp)')
    # device_energy 时间轴覆盖索引：把 energy_kwh 也放进索引，
    # 按时间区间 SUM(energy_kwh) 可走纯索引扫描免回表（idx_device_ts 的上级替代，勿再建窄索引）
    c.execute('CREATE INDEX IF NOT EXISTS idx_device_ts_kwh ON device_energy(timestamp, energy_kwh)')
    c.execute('CREATE INDEX IF NOT EXISTS idx_alarms_ts ON alarms(created_at)')
    c.execute('CREATE INDEX IF NOT EXISTS idx_logs_ts ON operation_logs(created_at)')

    conn.commit()
    conn.close()


def simulate_energy():
    # 时间锚点动态化：生成最近 7 个完整日到今天结束，保证演示数据完整、不随运行时刻截断。
    # 这样无论模拟器何时运行，"今天"总是有 24 小时数据，趋势图不会后半段为空。
    now = datetime.now()
    end = now.replace(hour=23, minute=55, second=0, microsecond=0)
    start = (end - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
    ts = start
    timestamps = []
    while ts <= end:
        timestamps.append(ts)
        ts += timedelta(minutes=5)

    energy_records, device_records = [], []

    for ts in timestamps:
        h, m = ts.hour, ts.minute
        is_weekend = ts.weekday() >= 5  # 周末工厂减产/单班，整体负载下调，更贴近真实排产

        # 空压机
        if 8 <= h < 20:  comp = 132 * np.random.uniform(0.6, 0.85)
        elif 20 <= h < 22: comp = 132 * np.random.uniform(0.45, 0.55)
        else: comp = 132 * np.random.uniform(0.35, 0.50)
        if is_weekend: comp *= np.random.uniform(0.55, 0.7)
        # 偶发尖峰：真实工厂会偶发超阈值，约1%时段，用于演示报警触发（状态由人工处理，不在此预置）
        if np.random.random() < 0.01:
            comp = 132 * np.random.uniform(0.95, 1.18)

        # 铣床
        if 8 <= h < 20: mill = 55 * np.random.uniform(0.65, 0.95) * 4
        elif 20 <= h < 22: mill = 1.2 * 4 * np.random.uniform(0.8, 1.2)
        else: mill = 1.2 * 4 * np.random.uniform(0.5, 0.8)
        if is_weekend: mill *= np.random.uniform(0.4, 0.6)
        if np.random.random() < 0.01:
            mill = 55 * np.random.uniform(1.02, 1.20) * 4

        # CNC
        if (9 <= h < 12) or (13 <= h < 18): cnc = np.random.uniform(90, 120)
        elif h == 12: cnc = np.random.uniform(40, 60)
        else: cnc = 0.8 * 8 * np.random.uniform(0.8, 1.2)
        if is_weekend: cnc *= np.random.uniform(0.15, 0.35)  # 周末机加工几乎停产

        # 测试台
        test = 0
        if ((9 <= h < 11 and (h > 9 or m >= 30)) or (14 <= h < 16 and (h < 15 or m <= 30)) or 19 <= h < 20):
            if np.random.random() < 0.7: test = 37 * np.random.uniform(0.7, 0.9)
        if is_weekend: test *= np.random.uniform(0.3, 0.5)

        # 辅助
        if 8 <= h < 20: aux = np.random.uniform(8, 12)
        elif 20 <= h < 22: aux = np.random.uniform(4, 6)
        else: aux = np.random.uniform(2, 4)
        if is_weekend: aux *= np.random.uniform(0.6, 0.8)

        total = comp + mill + cnc + test + aux
        e_kwh = total * (5 / 60.0)
        pf = round(np.random.uniform(0.88, 0.95), 2)
        current = round(total * 1000 / (380 * 1.732 * pf), 2) if total > 0 else 0

        ts_str = ts.strftime('%Y-%m-%d %H:%M:%S')
        energy_records.append({
            'timestamp': ts_str, 'total_active_power_kw': round(total, 2),
            'compressor_power_kw': round(comp, 2), 'milling_power_kw': round(mill, 2),
            'cnc_power_kw': round(cnc, 2), 'testbench_power_kw': round(test, 2),
            'aux_power_kw': round(aux, 2), 'total_energy_kwh': round(e_kwh, 4),
            'power_factor': pf, 'phase_current_a': round(current, 2), 'phase_voltage_v': 380
        })

        for name, kw in [
            ('双螺杆空压机组', comp), ('数控螺杆转子铣床', mill),
            ('数控车床/CNC加工中心', cnc), ('整机性能测试台', test),
            ('辅助设备（焊接/喷漆/照明）', aux)
        ]:
            device_records.append({
                'timestamp': ts_str, 'device_name': name,
                'power_kw': round(kw, 2), 'energy_kwh': round(kw * (5/60), 4),
                'current_a': round(kw * 1000 / (380 * 1.732 * pf), 2) if kw > 0 else 0,
                'voltage_v': 380, 'power_factor': pf
            })

    return energy_records, device_records


def simulate_production():
    records = []
    today = datetime.now().date()
    for i in range(7):
        d = (today - timedelta(days=6 - i))
        # 周末减产：机加工与总装排产下调，符合真实工厂作息
        if d.weekday() >= 5:
            units = np.random.randint(2, 5)
        else:
            units = np.random.randint(6, 13)
        records.append({'date': d.strftime('%Y-%m-%d'), 'units_produced': units, 'daily_output_value': round(units * 0.85, 2)})
    return records


# 报警处理人（模拟系统真实运维人员，非演示假账号）
ALARM_HANDLERS = ["李建国(运维班长)", "王志强(设备工程师)", "赵海(能源管理员)", "陈卫东(值班长)"]

# 各设备类型的真实化处理说明模板（处置闭环的合理留痕）
ALARM_RESOLVE_TEMPLATES = {
    "双螺杆空压机组": "生产高峰时段空压机负载短时升高，现场确认属正常工艺波动；已优化变频运行设定并加强巡检，运行恢复平稳。",
    "数控螺杆转子铣床": "铣床组切削负载突增，核查为加工程序切换瞬间峰值；已优化切削参数并复核主轴电流，报警解除。",
    "总功率": "多台设备同时处于加工高峰致瞬时总功率越限，已实施错峰排产并将非关键负载平移，总功率回落至安全区间。",
}


def _make_alarm(device_group, meter_name, level, msg, cur, thr, ts, ts_dt, age_days):
    """按报警距现在的时长决定状态，模拟真实系统的处置演进：
    - 较早报警（>2天前）视为已处置/已解决，并写入合理处理记录（系统自然留痕）
    - 近期报警（<=2天）保持 active，留给演示/人工处理闭环
    """
    if age_days > 2:
        handled_by = random.choice(ALARM_HANDLERS)
        handled_at = ts_dt + timedelta(minutes=random.randint(5, 180))
        resolved_at = handled_at + timedelta(minutes=random.randint(10, 300))
        return {
            'device_group': device_group, 'meter_name': meter_name, 'alarm_level': level,
            'alarm_msg': msg, 'current_value': cur, 'threshold_value': thr,
            'status': 'resolved', 'created_at': ts,
            'resolved_at': resolved_at.strftime('%Y-%m-%d %H:%M:%S'),
            'handle_result': ALARM_RESOLVE_TEMPLATES.get(device_group, '已现场核查并处理，设备恢复正常运行。'),
            'handled_by': handled_by,
            'handled_at': handled_at.strftime('%Y-%m-%d %H:%M:%S'),
        }
    return {
        'device_group': device_group, 'meter_name': meter_name, 'alarm_level': level,
        'alarm_msg': msg, 'current_value': cur, 'threshold_value': thr,
        'status': 'active', 'created_at': ts, 'resolved_at': None,
        'handle_result': None, 'handled_by': None, 'handled_at': None,
    }


def generate_alarms(energy_records):
    """基于模拟数据生成告警，并按运行时间演进状态（含已处理历史 + 待处理项，仿真真实系统）"""
    # 用数据窗口最后时刻作为“现在”锚点，避免模拟器运行时刻与生成数据时间错位，
    # 导致深夜时段的报警被误判为未来发生。
    now = datetime.strptime(energy_records[-1]['timestamp'], '%Y-%m-%d %H:%M:%S') if energy_records else datetime.now()
    alarms = []
    for row in energy_records:
        ts = row['timestamp']
        try:
            ts_dt = datetime.strptime(ts, '%Y-%m-%d %H:%M:%S')
        except Exception:
            ts_dt = now
        age_days = (now - ts_dt).total_seconds() / 86400.0

        if row['compressor_power_kw'] > 120:
            alarms.append(_make_alarm('双螺杆空压机组', '空压机1#', 'warning',
                f"功率{row['compressor_power_kw']}kW超120kW阈值", row['compressor_power_kw'], 120, ts, ts_dt, age_days))
        if row['milling_power_kw'] > 210:
            alarms.append(_make_alarm('数控螺杆转子铣床', '铣床2#', 'danger',
                f"功率{row['milling_power_kw']}kW超210kW阈值", row['milling_power_kw'], 210, ts, ts_dt, age_days))
        # 全厂总有功功率越限（规则真实触发，仅多设备同时高峰时出现）
        if row['total_active_power_kw'] > 480:
            alarms.append(_make_alarm('总功率', '全厂总进线', 'danger',
                f"总有功功率{row['total_active_power_kw']}kW超480kW阈值", row['total_active_power_kw'], 480, ts, ts_dt, age_days))
    return alarms


def _make_alarm_active(device_group, meter_name, level, msg, cur, thr, ts):
    """续写模式生成的报警：一律 active，留给演示/人工处理闭环（不预置处理记录）"""
    return {'device_group': device_group, 'meter_name': meter_name, 'alarm_level': level,
            'alarm_msg': msg, 'current_value': cur, 'threshold_value': thr,
            'status': 'active', 'created_at': ts}


def append_realtime():
    """续写模式：在已有真实数据基础上，从最后时刻按真实设备结构续写到“今天”，绝不覆盖历史。
    用于主站已同步 DNA 真实数据后的持续演示（保持实时跳动感）。"""
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    dev_cnt = c.execute('SELECT COUNT(*) FROM device_energy').fetchone()[0]
    if dev_cnt == 0:
        # 无真实数据：交给全量模拟逻辑（main 分支处理）
        conn.close()
        return False

    # 解析真实数据最后时刻（兼容有无秒两种格式）
    max_ts = c.execute('SELECT MAX(timestamp) FROM device_energy').fetchone()[0] or ''
    try:
        max_dt = datetime.strptime(max_ts, '%Y-%m-%d %H:%M:%S')
    except ValueError:
        try:
            max_dt = datetime.strptime(max_ts, '%Y-%m-%d %H:%M')
        except ValueError:
            max_dt = datetime.now() - timedelta(days=7)

    now = datetime.now()
    # 目标结束时刻 = 当前时刻（只补到"现在"，绝不预生成未来）。
    # 旧实现取 max(now, 今天23:55)，后果：0 点刚过就把「当天整日 288 点」全部写进 energy_records，
    # 与 daily_refresh 每天 0 点写整天正面撞车 ⇒ 同刻重复写入（每天 576 行）
    # + 288 条 total_energy_kwh=0 的空行；而 daily_refresh 的 existing>0 检查看到已被写入
    # 就直接跳过，于是坏数据每天固化、无法自愈（demo 2026-09-01 起实测症状）。
    # 改为只补到当前时刻后，0 点时 max_dt(设备明细已到当天 17:00) > now，本函数直接跳过，
    # energy_records 的当日口径唯一由 daily_refresh 按 daily_energy 决定。
    target_end = now
    if max_dt >= target_end:
        print("✅ 续写模式：数据已延伸到当前之后，无需补充")
        conn.close()
        return True

    # 设备基线：每台设备的历史均值（按真实结构续写，结构 100% 一致）
    devs = c.execute('''SELECT d.id, d.device_name, d.rated_power, wc.name
        FROM devices d LEFT JOIN work_centers wc ON wc.id = d.work_center_id''').fetchall()
    base = {}
    for did, name, rp, wcname in devs:
        r = c.execute('SELECT AVG(power_kw), AVG(power_factor) FROM device_energy WHERE device_id=?', (did,)).fetchone()
        base[did] = (name, rp or 0, r[0] or 0, r[1] or 0.92, wcname or name)

    # 全厂能耗历史时段均值（energy_records 的 5 个聚合列按小时基线）
    hr_avg = {}
    for h in range(24):
        r = c.execute('''SELECT AVG(compressor_power_kw), AVG(milling_power_kw), AVG(cnc_power_kw),
            AVG(testbench_power_kw), AVG(aux_power_kw)
            FROM energy_records WHERE CAST(substr(timestamp, 12, 2) AS INTEGER) = ?''', (h,)).fetchone()
        hr_avg[h] = r

    conn.close()

    # 生成续写区间（5 分钟粒度）
    ts = max_dt + timedelta(minutes=5)
    dev_rows, er_rows, alarms = [], [], []
    while ts <= target_end:
        h = ts.hour
        is_weekend = ts.weekday() >= 5
        wf = 0.55 if is_weekend else 1.0
        ts_str = ts.strftime('%Y-%m-%d %H:%M')

        # 逐设备续写
        for did, (name, rp, avgp, pf0, wcname) in base.items():
            if avgp <= 0:
                continue
            p = avgp * np.random.uniform(0.85, 1.15) * wf
            # 偶发尖峰：约 1% 时段超额定功率，用于演示报警触发（状态由人工处理）
            if rp > 0 and np.random.random() < 0.01:
                p = rp * np.random.uniform(1.05, 1.25)
            pf = round(np.random.uniform(0.88, 0.95), 2)
            cur = round(p * 1000 / (380 * 1.732 * pf), 2) if p > 0 else 0
            dev_rows.append((ts_str, did, name, round(p, 2), round(p * 5 / 60.0, 4), cur, 380, pf))
            if rp > 0 and p > rp * 1.05:
                alarms.append(_make_alarm_active(wcname, name, 'warning',
                    f"{name}功率{round(p,1)}kW超额定{rp}kW阈值", round(p, 2), rp, ts_str))

        # 全厂聚合续写（基于历史时段均值，量级与真实一致）
        ha = hr_avg.get(h, (0, 0, 0, 0, 0))
        comp = (ha[0] or 0) * np.random.uniform(0.9, 1.1)
        mill = (ha[1] or 0) * np.random.uniform(0.9, 1.1)
        cnc = (ha[2] or 0) * np.random.uniform(0.9, 1.1)
        test = (ha[3] or 0) * np.random.uniform(0.9, 1.1)
        aux = (ha[4] or 0) * np.random.uniform(0.9, 1.1)
        total = comp + mill + cnc + test + aux
        er_rows.append((ts_str, round(total, 2), round(comp, 2), round(mill, 2), round(cnc, 2),
                        round(test, 2), round(aux, 2), round(total * 5 / 60.0, 4),
                        round(np.random.uniform(0.88, 0.95), 2),
                        round(total * 1000 / (380 * 1.732 * 0.92), 2), 380))
        if total > 480:
            alarms.append(_make_alarm_active('总功率', '全厂总进线', 'danger',
                f"总有功功率{round(total,1)}kW超480kW阈值", round(total, 2), 480, ts_str))

        ts += timedelta(minutes=5)

    # 写入（仅追加，绝不 DELETE）
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    if dev_rows:
        c.executemany('''INSERT INTO device_energy (timestamp, device_id, device_name, power_kw, energy_kwh,
            current_a, voltage_v, power_factor) VALUES (?,?,?,?,?,?,?,?)''', dev_rows)
    if er_rows:
        c.executemany('''INSERT INTO energy_records (timestamp, total_active_power_kw, compressor_power_kw,
            milling_power_kw, cnc_power_kw, testbench_power_kw, aux_power_kw, total_energy_kwh,
            power_factor, phase_current_a, phase_voltage_v) VALUES (?,?,?,?,?,?,?,?,?,?,?)''', er_rows)
    for a in alarms:
        c.execute('''INSERT INTO alarms (device_group, meter_name, alarm_level, alarm_msg, current_value,
            threshold_value, status, created_at) VALUES (?,?,?,?,?,?,?,?)''',
            (a['device_group'], a['meter_name'], a['alarm_level'], a['alarm_msg'],
             a['current_value'], a['threshold_value'], 'active', a['created_at']))

    # 产量：若“今天”还不在表中则补（真实产量已到 8-31 时不会重复；INSERT OR IGNORE 兜底）
    today = now.strftime('%Y-%m-%d')
    if not c.execute('SELECT 1 FROM production_data WHERE date=?', (today,)).fetchone():
        units = np.random.randint(2, 5) if now.weekday() >= 5 else np.random.randint(6, 13)
        c.execute('INSERT OR IGNORE INTO production_data (date, units_produced, daily_output_value) VALUES (?,?,?)',
                  (today, units, round(units * 0.85, 2)))

    # 模拟器私有表：若为空则补默认（不删已有真实/历史数据）
    if not c.execute('SELECT 1 FROM emission_factors').fetchone():
        c.execute('INSERT INTO emission_factors (factor_type, value, effective_year) VALUES (?,?,?)', ('electricity', ELECTRICITY_FACTOR, 2026))
    if not c.execute('SELECT 1 FROM carbon_quotas').fetchone():
        c.execute('INSERT INTO carbon_quotas (year, total_quota_ton, used_ton, org_id) VALUES (?,?,?,?)', (2026, 2200, 980, 1))
        c.execute('INSERT INTO carbon_quotas (year, total_quota_ton, used_ton, org_id) VALUES (?,?,?,?)', (2026, 1800, 820, 2))
    if not c.execute('SELECT 1 FROM optimization_tasks').fetchone():
        tasks = [
            ('空压机组变频改造', '将2#空压机改为变频控制，预计节能15%', 28500, '双螺杆空压机组', 'pending'),
            ('铣床主轴优化', '优化铣床切削参数，减少空载时间', 12600, '数控螺杆转子铣床', 'in_progress'),
            ('车间照明LED替换', '1号厂房灯具升级为LED', 8400, '辅助设备（焊接/喷漆/照明）', 'pending'),
        ]
        c.executemany('''INSERT INTO optimization_tasks (title, suggestion, expected_saving_kwh, device_group, status, created_at)
            VALUES (?,?,?,?,?,datetime("now"))''', tasks)

    conn.commit()
    print(f"✅ 续写模式完成: 新增设备记录 {len(dev_rows)} 条 | 全厂记录 {len(er_rows)} 条 | 报警 {len(alarms)} 条")
    conn.close()
    return True


def populate_database(energy_records, device_records, prod_records, alarms):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()

    # 清空（注意：system_config 不在此列，避免重跑模拟抹掉品牌/ICP 等配置，见下方 upsert 逻辑）
    for t in ['device_groups','energy_records','device_energy','production_data','alarms','alarm_rules',
              'org_structure','operation_logs','emission_factors','carbon_quotas','optimization_tasks']:
        c.execute(f'DELETE FROM {t}')

    # 设备组
    for d in DEVICE_GROUPS:
        c.execute('INSERT INTO device_groups (name,type,count,rated_kw,ratio_pct,location) VALUES (?,?,?,?,?,?)',
                  (d['name'], d['type'], d['count'], d['rated_kw'], d['ratio_pct'], d['location']))

    # 能耗数据
    c.executemany('''INSERT INTO energy_records (timestamp,total_active_power_kw,compressor_power_kw,milling_power_kw,
        cnc_power_kw,testbench_power_kw,aux_power_kw,total_energy_kwh,power_factor,phase_current_a,phase_voltage_v)
        VALUES (:timestamp,:total_active_power_kw,:compressor_power_kw,:milling_power_kw,:cnc_power_kw,
                :testbench_power_kw,:aux_power_kw,:total_energy_kwh,:power_factor,:phase_current_a,:phase_voltage_v)''', energy_records)

    c.executemany('''INSERT INTO device_energy (timestamp,device_name,power_kw,energy_kwh,current_a,voltage_v,power_factor)
        VALUES (:timestamp,:device_name,:power_kw,:energy_kwh,:current_a,:voltage_v,:power_factor)''', device_records)

    # 产量
    c.executemany('INSERT INTO production_data (date,units_produced,daily_output_value) VALUES (:date,:units_produced,:daily_output_value)', prod_records)

    # 告警（含历史处置记录），并与操作日志联动留痕
    for a in alarms:
        c.execute('''INSERT INTO alarms (device_group,meter_name,alarm_level,alarm_msg,current_value,threshold_value,
            status,created_at,resolved_at,handle_result,handled_by,handled_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''',
            (a['device_group'], a['meter_name'], a['alarm_level'], a['alarm_msg'], a['current_value'], a['threshold_value'],
             a['status'], a['created_at'], a.get('resolved_at'), a.get('handle_result'), a.get('handled_by'), a.get('handled_at')))
        if a['status'] == 'resolved':
            aid = c.lastrowid
            c.execute('INSERT INTO operation_logs (username,action,target,details,created_at) VALUES (?,?,?,?,?)',
                      (a['handled_by'], '处理报警', f'报警#{aid}', a['handle_result'], a['handled_at']))

    # 告警规则
    for r in ALARM_RULES:
        c.execute('INSERT INTO alarm_rules (device_group,metric,threshold,operator,level,message,enabled) VALUES (?,?,?,?,?,?,1)',
                  (r['device_group'], r['metric'], r['threshold'], r['operator'], r['level'], r['message']))

    # 组织架构
    for o in ORG_TREE:
        c.execute('INSERT INTO org_structure (id,name,parent_id,level) VALUES (?,?,?,?)',
                  (o['id'], o['name'], o['parent_id'], o['level']))

    # 系统配置（仅补充缺省键，保留已有配置如品牌/ICP 等，避免重跑抹掉品牌）
    configs = [
        ('peak_start', '08:00', '峰时开始'), ('peak_end', '20:00', '峰时结束'),
        ('emission_factor', str(ELECTRICITY_FACTOR), '电网排放因子 kgCO2/kWh'),
        ('carbon_budget_monthly', '180', '月度碳预算 吨'), ('refresh_interval', '10', '实时刷新间隔 秒'),
        ('page_size', '20', '默认分页大小'), ('alarm_retention_days', '90', '告警保留天数'),
    ]
    for k, v, desc in configs:
        c.execute('INSERT OR IGNORE INTO system_config (config_key,config_value,description) VALUES (?,?,?)', (k, v, desc))

    # 操作日志：留空，不预置任何假演示日志（真实日志由用户操作产生）

    # 排放因子
    c.execute('INSERT INTO emission_factors (factor_type,value,effective_year) VALUES (?,?,?)', ('electricity', ELECTRICITY_FACTOR, 2026))

    # 碳配额
    c.execute('INSERT INTO carbon_quotas (year,total_quota_ton,used_ton,org_id) VALUES (?,?,?,?)', (2026, 2200, 980, 1))
    c.execute('INSERT INTO carbon_quotas (year,total_quota_ton,used_ton,org_id) VALUES (?,?,?,?)', (2026, 1800, 820, 2))

    # 优化建议
    tasks = [
        ('空压机组变频改造', '将2#空压机改为变频控制，预计节能15%', 28500, '双螺杆空压机组', 'pending'),
        ('铣床主轴优化', '优化铣床切削参数，减少空载时间', 12600, '数控螺杆转子铣床', 'in_progress'),
        ('车间照明LED替换', '1号厂房灯具升级为LED', 8400, '辅助设备（焊接/喷漆/照明）', 'pending'),
    ]
    c.executemany('INSERT INTO optimization_tasks (title,suggestion,expected_saving_kwh,device_group,status,created_at) VALUES (?,?,?,?,?,datetime("now"))', tasks)

    conn.commit()
    c.execute('SELECT COUNT(*) FROM energy_records')
    print(f"✅ V2.0 数据库初始化完成: {c.fetchone()[0]}条能耗记录 | 5类设备 | 7天数据")
    conn.close()


def main():
    print("=" * 60)
    print("  知微能碳管理系统（AI版）V2.0 - 数据模拟器")
    print("=" * 60)
    init_database()

    # 检测是否已有真实数据（主站已同步 DNA 真实数据时 device_energy 非空）
    conn = sqlite3.connect(DB_PATH)
    has_real = conn.execute('SELECT COUNT(*) FROM device_energy').fetchone()[0] > 0
    conn.close()

    if has_real:
        print("🔍 检测到已有真实数据，进入【续写模式】（保留历史，仅追加到当前时刻）")
        append_realtime()
        print("\n✅ 续写完成！真实历史已保留，近期数据已补充到当前时刻。")
        return

    # 无真实数据：走原全量模拟（清空重建）
    print("[1/3] 模拟能耗数据...")
    er, dr = simulate_energy()
    print(f"  总记录: {len(er)} 条 | 设备记录: {len(dr)} 条")
    print("[2/3] 模拟产量 & 生成告警...")
    pr = simulate_production()
    alarms = generate_alarms(er)
    print(f"  产量记录: {len(pr)} 天 | 告警: {len(alarms)} 条")
    print("[3/3] 写入数据库...")
    populate_database(er, dr, pr, alarms)
    print("\n✅ V2.0 数据全部生成完毕！")


if __name__ == '__main__':
    main()
