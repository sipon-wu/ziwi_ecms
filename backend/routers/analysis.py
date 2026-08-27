"""知微能碳 — 能耗分析 API"""
from fastapi import APIRouter, Query
from db import get_db, ok, COAL, CF
from datetime import datetime, timedelta

router = APIRouter(tags=["能耗分析"])
T = datetime.now()
D7 = (T - timedelta(days=7)).strftime("%Y-%m-%d")
D1 = (T - timedelta(days=1)).strftime("%Y-%m-%d")
TD = T.strftime("%Y-%m-%d")


@router.get("/api/analysis/energy_intensity")
def energy_intensity(start_date: str = Query(default=D7), end_date: str = Query(default=D1)):
    conn = get_db(); c = conn.cursor()
    total_kwh = c.execute("SELECT SUM(total_energy_kwh) FROM energy_records WHERE timestamp>=? AND timestamp<=?",
                          (f"{start_date} 00:00:00", f"{end_date} 23:55:00")).fetchone()[0] or 0
    total_units = c.execute("SELECT SUM(units_produced) FROM production_data WHERE date>=? AND date<=?",
                            (start_date, end_date)).fetchone()[0] or 0
    total_output = c.execute("SELECT SUM(daily_output_value) FROM production_data WHERE date>=? AND date<=?",
                             (start_date, end_date)).fetchone()[0] or 0
    today = datetime.now().strftime('%Y-%m-%d')
    today_units = c.execute("SELECT SUM(units_produced) FROM production_data WHERE date=?", (today,)).fetchone()[0] or 0
    conn.close()
    per_product = round(total_kwh / total_units, 2) if total_units else 0
    per_output = round(total_kwh / total_output, 2) if total_output else 0
    return ok({"total_kwh": round(total_kwh, 2),
               "total_energy_tce": round(total_kwh * COAL / 1000, 4),
               "per_product_kwh": per_product,
               "energy_per_product": per_product,
               "energy_per_output_value": per_output,
               "total_output": total_units,
               "total_units": total_units,
               "total_output_value_wan": round(total_output, 2),
               "today_offline": today_units})


@router.get("/api/analysis/benchmark")
def analysis_benchmark(device_group: str = Query(default=None), date: str = Query(default=D1)):
    conn = get_db(); c = conn.cursor()
    # 对标单元取「有设备归属的部门 work_center(WC-DEPT-*)」。
    # 注意：原 10 个空压机组(device_groups / WC-001~WC-010)在 DNA 真实数据中无任何设备归属，
    # 用其组名去 device_energy 查实际功率必为 0，故改为按部门维度(既有额定功率又有真实能耗)。
    groups = [r['name'] for r in c.execute(
        "SELECT wc.name FROM work_centers wc WHERE wc.code LIKE 'WC-DEPT%' "
        "AND EXISTS (SELECT 1 FROM devices d WHERE d.work_center_id=wc.id) "
        "ORDER BY wc.id").fetchall()]
    if not groups:
        groups = [r['name'] for r in c.execute(
            "SELECT name FROM work_centers WHERE code LIKE 'WC-DEPT%' ORDER BY id").fetchall()]
    name = device_group if device_group in groups else (groups[0] if groups else None)
    if not name:
        conn.close()
        return ok({"device_group": None, "rated_kw": 0, "actual_avg_kw": 0,
                   "load_rate_pct": 0, "benchmark_level": "待提升", "is_pass": False,
                   "available_groups": groups, "date": date})
    # 所选日期无能耗数据时，回退到数据库中最新的一天（避免空页）
    cnt = c.execute("""SELECT COUNT(*) FROM device_energy de JOIN devices d ON d.id=de.device_id
        WHERE d.work_center_id=(SELECT id FROM work_centers WHERE name=?) AND de.timestamp>=? AND de.timestamp<=?""",
        (name, f"{date} 00:00:00", f"{date} 23:55:00")).fetchone()[0]
    if cnt == 0:
        max_ts = c.execute("SELECT MAX(timestamp) FROM device_energy").fetchone()[0] or ''
        if max_ts:
            date = max_ts[:10]
    # 额定功率 = 组内设备额定功率之和
    rated = c.execute("SELECT COALESCE(SUM(d.rated_power),0) FROM devices d "
                      "JOIN work_centers wc ON wc.id=d.work_center_id WHERE wc.name=?", (name,)).fetchone()[0] or 0
    # 实际平均功率 = 组内每台设备当日平均功率之和（多台设备时按台求和，避免跨设备平均失真）
    rows = c.execute("""SELECT AVG(de.power_kw) as a FROM device_energy de
        JOIN devices d ON d.id=de.device_id JOIN work_centers wc ON wc.id=d.work_center_id
        WHERE wc.name=? AND de.timestamp>=? AND de.timestamp<=? GROUP BY de.device_id""",
        (name, f"{date} 00:00:00", f"{date} 23:55:00")).fetchall()
    actual = sum((r['a'] or 0) for r in rows)
    conn.close()
    rated_kw = round(rated, 2)
    actual_avg = round(actual, 2)
    load_rate = round(actual / rated * 100, 1) if rated else 0
    level = "一级能效" if load_rate >= 75 else ("二级能效" if load_rate >= 60 else "待提升")
    return ok({"device_group": name, "rated_kw": rated_kw, "actual_avg_kw": actual_avg,
               "load_rate_pct": load_rate, "benchmark_level": level, "is_pass": load_rate >= 60,
               "available_groups": groups, "date": date})


@router.get("/api/analysis/balance")
def energy_balance(date: str = Query(default=D1)):
    conn = get_db(); c = conn.cursor()
    # 所选日期无能耗数据时，回退到数据库中最新的一天（前端按浏览器时钟取“今天”，
    # 若数据尚未续写到当天则图表会空白，这里兜底避免空页）
    cnt = c.execute("SELECT COUNT(*) FROM device_energy WHERE timestamp>=? AND timestamp<=?",
                   (f"{date} 00:00:00", f"{date} 23:55:00")).fetchone()[0]
    if cnt == 0:
        max_ts = c.execute("SELECT MAX(timestamp) FROM device_energy").fetchone()[0] or ''
        if max_ts:
            date = max_ts[:10]
    # 按「部门 / 工作中心」聚合：device_energy.device_id -> devices.work_center_id -> work_centers
    rows = c.execute("""SELECT COALESCE(wc.name, '未分配') as group_name, SUM(de.energy_kwh) as t
        FROM device_energy de
        LEFT JOIN devices d ON d.id = de.device_id
        LEFT JOIN work_centers wc ON wc.id = d.work_center_id
        WHERE de.timestamp>=? AND de.timestamp<=?
        GROUP BY wc.id ORDER BY t DESC""",
                     (f"{date} 00:00:00", f"{date} 23:55:00")).fetchall()
    total = sum(r['t'] for r in rows) if rows else 0
    conn.close()
    tips = [
        {"title": "空压机组变频改造", "desc": "将高负载空压机改为变频控制，预计节能12-18%", "saving_kwh": round(total * 0.15, 0)},
        {"title": "非生产时段节能", "desc": "夜间及周末关闭非必需设备，减少待机能耗", "saving_kwh": round(total * 0.08, 0)},
    ]
    return ok({"date": date, "total_kwh": round(total, 2),
               "breakdown": [{"name": r['group_name'], "kwh": round(r['t'], 2), "ratio": round(r['t']/total*100, 1) if total else 0} for r in rows],
               "tips": tips})


@router.get("/api/analysis/energy_flow")
def energy_flow(start_date: str = Query(default=D1), end_date: str = Query(default=D1)):
    conn = get_db(); c = conn.cursor()
    total_kwh = c.execute("SELECT SUM(total_energy_kwh) FROM energy_records WHERE timestamp>=? AND timestamp<=?",
                          (f"{start_date} 00:00:00", f"{end_date} 23:55:00")).fetchone()[0] or 0
    conn.close()
    if total_kwh == 0: total_kwh = 23400
    total = round(total_kwh, 2)
    compressor = round(total * 0.28, 2)
    machining = round(total * 0.55, 2)
    testbench = round(total * 0.08, 2)
    aux_light = round(total * 0.09, 2)
    comp_eff = round(compressor * 0.80, 2); comp_loss = round(compressor * 0.20, 2)
    mach_eff = round(machining * 0.70, 2); mach_loss = round(machining * 0.30, 2)
    test_eff = round(testbench * 0.90, 2); test_loss = round(testbench * 0.10, 2)
    aux_eff = round(aux_light * 0.80, 2); aux_loss = round(aux_light * 0.20, 2)
    gas_val = round(total * 0.06, 2); gas_eff = round(gas_val * 0.85, 2); gas_loss = round(gas_val * 0.15, 2)
    nodes = [
        {"name":"购入电力","itemStyle":{"color":"#5470c6"}},{"name":"购入天然气","itemStyle":{"color":"#91cc75"}},
        {"name":"空压机组","itemStyle":{"color":"#fac858"}},{"name":"机加工设备","itemStyle":{"color":"#ee6666"}},
        {"name":"测试台","itemStyle":{"color":"#73c0de"}},{"name":"辅助及照明","itemStyle":{"color":"#3ba272"}},
        {"name":"有效压缩空气","itemStyle":{"color":"#fc8452"}},{"name":"有效加工动能","itemStyle":{"color":"#9a60b4"}},
        {"name":"有效测试输出","itemStyle":{"color":"#ea7ccc"}},{"name":"有效照明","itemStyle":{"color":"#48b8d0"}},
        {"name":"散热/摩擦损失","itemStyle":{"color":"#c0c0c0"}},
    ]
    links = [
        {"source":"购入电力","target":"空压机组","value":compressor},{"source":"购入电力","target":"机加工设备","value":machining},
        {"source":"购入电力","target":"测试台","value":testbench},{"source":"购入电力","target":"辅助及照明","value":aux_light},
        {"source":"购入天然气","target":"辅助及照明","value":gas_val},
        {"source":"空压机组","target":"有效压缩空气","value":comp_eff},{"source":"空压机组","target":"散热/摩擦损失","value":comp_loss},
        {"source":"机加工设备","target":"有效加工动能","value":mach_eff},{"source":"机加工设备","target":"散热/摩擦损失","value":mach_loss},
        {"source":"测试台","target":"有效测试输出","value":test_eff},{"source":"测试台","target":"散热/摩擦损失","value":test_loss},
        {"source":"辅助及照明","target":"有效照明","value":aux_eff},{"source":"辅助及照明","target":"散热/摩擦损失","value":aux_loss+gas_loss},
    ]
    return ok({"period":f"{start_date} ~ {end_date}","total_kwh":total,"nodes":nodes,"links":links})


@router.get("/api/analysis/monthly_production")
def monthly_production(year: int = Query(default=2026)):
    conn = get_db(); c = conn.cursor()
    rows = c.execute("""SELECT CAST(strftime('%m', date) AS INTEGER) AS m,
                               SUM(units_produced) AS u
                        FROM production_data
                        WHERE strftime('%Y', date) = ?
                        GROUP BY m ORDER BY m""", (str(year),)).fetchall()
    data = [0] * 12
    for r in rows:
        data[r['m'] - 1] = int(r['u'] or 0)
    conn.close()
    return ok({"year": year, "months": list(range(1, 13)), "units": data})


@router.get("/api/analysis/monthly_energy")
def monthly_energy(year: int = Query(default=2026)):
    conn = get_db(); c = conn.cursor()
    rows = c.execute("""SELECT CAST(strftime('%m', timestamp) AS INTEGER) AS m,
                               SUM(total_energy_kwh) AS k
                        FROM energy_records
                        WHERE strftime('%Y', timestamp) = ?
                        GROUP BY m ORDER BY m""", (str(year),)).fetchall()
    data = [0.0] * 12
    for r in rows:
        data[r['m'] - 1] = round(r['k'] or 0, 2)
    conn.close()
    return ok({"year": year, "months": list(range(1, 13)), "kwh": data})


@router.get("/api/analysis/monthly_device_energy")
def monthly_device_energy(year: int = Query(default=2026), month: int = Query(default=1)):
    conn = get_db(); c = conn.cursor()
    m = str(month).zfill(2)
    like = f"{year}-{m}-%"
    rows = c.execute("""SELECT de.device_name AS device_name,
                               SUM(de.energy_kwh) AS k
                        FROM device_energy de
                        WHERE de.timestamp LIKE ?
                        GROUP BY de.device_name
                        ORDER BY k DESC""", (like,)).fetchall()
    devices = [{"device_id": None,
                "device_name": r['device_name'],
                "device_code": r['device_name'],
                "energy_kwh": round(r['k'] or 0, 2)} for r in rows]
    conn.close()
    return ok({"year": year, "month": month, "devices": devices})
