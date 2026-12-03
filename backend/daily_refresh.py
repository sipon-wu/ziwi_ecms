# -*- coding: utf-8 -*-
"""知微能碳 — 每日轻量级数据刷新

每天 0:00 cron 执行：
1. 补充今日能耗时序数据（energy_records）
2. 补充今日设备能耗数据（device_energy）
3. 不触碰配置表和历史数据
（注意：guest 操作记录由每月1日的 monthly_guest_cleanup.py 统一清除）

能耗口径（2026-10-21 重构，详见 factory_calendar.py）：
    生产日 = (基础负荷 1200 + 生产负荷 1200) × 季节系数
    放假日 =  基础负荷 1200 × 季节系数
    「哪天生产」由工厂日历决定（支持双休 / 大小周 / 法定假期）

重构原因（旧版三处硬伤）：
  1. 只扣周日，法定假期当满负荷 → 分母虚大 28.7%
  2. 用「本月累计产量 ÷ 整月权重」当分母 → 日能耗随月内天数单调爬升
     （dna 实测 10-16 起 420→466→505→584，月底会爬到约 1183 的假象）
  3. 与产量侧口径不一致：产量按周末全停，能耗却按周六满负荷摊
新口径下日能耗只随「生产日/放假日」与季节小幅变化，不再与月内进度挂钩。
"""
import sqlite3, random, os
from datetime import datetime

from factory_calendar import daily_kwh, day_kind, describe

DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "energy_data.db")

now_dt = datetime.now()
today = now_dt.strftime("%Y-%m-%d")
today_date = now_dt.date()
now = now_dt.strftime("%Y-%m-%d %H:%M")

random.seed(int(now_dt.strftime("%Y%m%d")))

SLOTS = [(h, m) for h in range(24) for m in range(0, 60, 5)]


def target_from_daily_energy(cursor, date_str):
    """优先以 `daily_energy` 当日电力值作为当日目标，取不到再回落工厂日历。

    为什么需要这层（2026-10-22）：
      `daily_energy` 是「用能概况年度柱图 / 碳管理核算」的唯一口径，`energy_records`
      是「用能概况 total_kwh / 驾驶舱」的口径。两者必须相等，否则同一个页面上下打架。
      dna 的 `daily_energy` 本就由 factory_calendar 生成（值完全相等，此层对 dna 无影响）；
      而 demo 的 `daily_energy` 沿用历史口径（休息日按 50%），若直接用 factory_calendar
      的 5%，周末会被写成 116 kWh 而非 1,238 kWh，差 10 倍 —— 本层用于消除该断层。
    """
    row = cursor.execute(
        "SELECT value FROM daily_energy WHERE date=? AND energy_type='electricity'",
        (date_str,)).fetchone()
    return float(row[0]) if row and row[0] else None


def load_shape():
    """日内 5 分钟负荷形状：早峰 / 午休 / 下午 / 晚班 / 夜间基础负荷。"""
    raw = []
    for h, m in SLOTS:
        if 8 <= h < 12:
            bp = 3300
        elif 12 <= h < 13:        # 午休：厂级基础负荷
            bp = 1800
        elif 13 <= h < 18:
            bp = 3600
        elif 18 <= h < 22:
            bp = 2200
        else:                     # 夜间基础负荷
            bp = 1500
        raw.append(bp)
    s = sum(raw)
    return [x / s for x in raw]


SHAPE = load_shape()

# 作息：每日 8:00-17:00 生产，午休 12:00-13:00 低载
WORK_SLOTS = [(h, m) for h in range(8, 18) for m in range(0, 60, 5)]
LUNCH = {(12, m) for m in range(0, 60, 5)}

print(f"[{now}] 每日数据刷新开始... date={today} 口径={describe()}")

conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row
c = conn.cursor()

# 0. 兜底：如果 optimization_tasks 为空，插入默认任务
cnt = c.execute("SELECT COUNT(*) FROM optimization_tasks").fetchone()[0]
if cnt == 0:
    tasks = [
        ('空压机群控优化',     '001-喷油螺杆大机组', 185000,  '执行中'),
        ('无油螺杆效率提升',   '002-无油螺杆组',     96000,   '待执行'),
        ('离心机组变频改造',   '006-离心机组',       220000,  '执行中'),
        ('车间照明LED改造',    '总装车间',           42000,   '已完成'),
        ('制氮机余热回收',     '008-制氮制氧机组',   150000,  '待执行'),
        ('真空泵待机节能',     '009-真空泵机组',     35000,   '待执行'),
    ]
    c.executemany(
        "INSERT INTO optimization_tasks (title, device_group, expected_saving_kwh, status) VALUES (?,?,?,?)",
        tasks
    )
    print(f"  [0] 初始化 optimization_tasks: {len(tasks)} 条")

# 计算今日目标能耗 —— 优先跟随 daily_energy（与碳管理同源），回落工厂日历
kind = day_kind(today_date)
day_total = target_from_daily_energy(c, today)
if day_total is None:
    day_total = daily_kwh(today_date)
    src = "工厂日历"
else:
    src = "daily_energy"
kind_cn = {'work': '生产日', 'rest': '休息日', 'holiday': '法定假日'}[kind]
print(f"  [*] {kind_cn}: 今日目标 {day_total:,.0f} kWh（来源 {src}）")

# 1. 补充今日能耗时序（288个5分钟点）
existing = c.execute("SELECT COUNT(*) FROM energy_records WHERE timestamp LIKE ?", (f"{today}%",)).fetchone()[0]
if existing > 0:
    print(f"  [1] 今日能耗时序已存在 ({existing}条)，跳过")
else:
    rows = []
    for i, (h, m) in enumerate(SLOTS):
        frac = SHAPE[i] * (1 + (random.random() - 0.5) * 0.04)
        kwh = day_total * frac
        p = kwh * 12
        pf = round(0.90 + random.random() * 0.08, 2)
        rows.append((f"{today} {h:02d}:{m:02d}", round(kwh, 2), round(p, 2), pf))
    c.executemany(
        "INSERT INTO energy_records (timestamp,total_energy_kwh,total_active_power_kw,power_factor) VALUES (?,?,?,?)",
        rows,
    )
    print(f"  [1] 生成今日能耗时序: {len(rows)} 条")

# 2. 补充今日设备能耗（8:00-17:00 生产时段，午休低载；按 额定功率×稼动率 权重分摊）
devices = c.execute(
    "SELECT id, device_name, rated_power, COALESCE(utilization,0.4) AS utilization "
    "FROM devices WHERE rated_power>0"
).fetchall()

de_existing = c.execute("SELECT COUNT(*) FROM device_energy WHERE timestamp LIKE ?", (f"{today}%",)).fetchone()[0]
if de_existing > 0:
    print(f"  [2] 今日设备能耗已存在 ({de_existing}条)，跳过")
else:
    weights = [d["rated_power"] * d["utilization"] for d in devices]
    total_w = sum(weights) or 1
    n_slot = len(WORK_SLOTS)
    # 归一化（2026-10-21）：午休时段 factor=0.12 会让「分摊总量」比当天总电量少约 8.8%，
    # 导致月度柱图(device_energy) 与 KPI(energy_records) 对不上。此处把权重补回来，
    # 保证各设备各时段电量之和 == 当天总电量。
    factor_sum = sum(0.12 if (h, m) in LUNCH else 1.0 for (h, m) in WORK_SLOTS)
    norm = (n_slot / factor_sum) if factor_sum else 1.0
    rows = []
    for d, w in zip(devices, weights):
        d_daily = day_total * (w / total_w)
        per_slot = d_daily / n_slot
        for (h, m) in WORK_SLOTS:
            factor = 0.12 if (h, m) in LUNCH else 1.0
            pw = per_slot * 12 * factor * norm * (1 + (random.random() - 0.5) * 0.05)
            rows.append((
                f"{today} {h:02d}:{m:02d}",
                d["device_name"], round(pw, 2), round(pw * 5 / 60, 2),
                round(pw / (1.732 * 0.38 * 0.9), 1),
                round(375 + random.random() * 10, 1),
                round(0.85 + random.random() * 0.12, 2),
                d["id"],
            ))
    c.executemany(
        "INSERT INTO device_energy (timestamp,device_name,power_kw,energy_kwh,current_a,voltage_v,power_factor,device_id) VALUES (?,?,?,?,?,?,?,?)",
        rows,
    )
    print(f"  [2] 生成今日设备能耗: {len(rows)} 条 ({len(devices)}台设备)")

conn.commit()
conn.close()

print(f"[{now}] 每日数据刷新完成")
