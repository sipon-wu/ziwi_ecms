"""知微能碳 — 能耗分析 API"""
from fastapi import APIRouter, Query
from db import get_db, ok, COAL, CF
from timeutil import span_bounds
from datetime import datetime, timedelta

router = APIRouter(tags=["能耗分析"])
T = datetime.now()
D7 = (T - timedelta(days=7)).strftime("%Y-%m-%d")
D1 = (T - timedelta(days=1)).strftime("%Y-%m-%d")
TD = T.strftime("%Y-%m-%d")


@router.get("/api/analysis/energy_intensity")
def energy_intensity(start_date: str = Query(default=D7), end_date: str = Query(default=D1)):
    conn = get_db(); c = conn.cursor()
    total_kwh = c.execute("SELECT SUM(total_energy_kwh) FROM energy_records WHERE timestamp>=? AND timestamp<?",
                          span_bounds(start_date, end_date)).fetchone()[0] or 0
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
        WHERE d.work_center_id=(SELECT id FROM work_centers WHERE name=?) AND de.timestamp>=? AND de.timestamp<?""",
        (name, *span_bounds(date, date))).fetchone()[0]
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
        WHERE wc.name=? AND de.timestamp>=? AND de.timestamp<? GROUP BY de.device_id""",
        (name, *span_bounds(date, date))).fetchall()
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
    cnt = c.execute("SELECT COUNT(*) FROM device_energy WHERE timestamp>=? AND timestamp<?",
                   span_bounds(date, date)).fetchone()[0]
    if cnt == 0:
        max_ts = c.execute("SELECT MAX(timestamp) FROM device_energy").fetchone()[0] or ''
        if max_ts:
            date = max_ts[:10]
    # 按「部门 / 工作中心」聚合：device_energy.device_id -> devices.work_center_id -> work_centers
    rows = c.execute("""SELECT COALESCE(wc.name, '未分配') as group_name, SUM(de.energy_kwh) as t
        FROM device_energy de
        LEFT JOIN devices d ON d.id = de.device_id
        LEFT JOIN work_centers wc ON wc.id = d.work_center_id
        WHERE de.timestamp>=? AND de.timestamp<?
        GROUP BY wc.id ORDER BY t DESC""",
                     span_bounds(date, date)).fetchall()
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
    # 无数据日回退到最新一天（与 balance 一致的兜底，避免空页）
    cnt = c.execute("SELECT COUNT(*) FROM device_energy WHERE timestamp>=? AND timestamp<?",
                    span_bounds(start_date, end_date)).fetchone()[0]
    if cnt == 0:
        max_ts = c.execute("SELECT MAX(timestamp) FROM device_energy").fetchone()[0] or ''
        if max_ts:
            start_date = max_ts[:10]; end_date = max_ts[:10]

    nodes = []
    links = []
    palette = ["#fac858", "#ee6666", "#73c0de", "#3ba272", "#9a60b4", "#ea7ccc",
               "#48b8d0", "#fc8452", "#c0c0c0", "#91cc75", "#5470c6", "#d87a80",
               "#f6c1b0", "#bda29a"]

    # 1) 电力：按部门工作中心聚合 device_energy（kWh 原值），再汇入综合能耗
    nodes.append({"name": "购入电力", "itemStyle": {"color": "#5470c6"}})
    elec_rows = c.execute("""SELECT COALESCE(wc.name, '未分配') as g, SUM(de.energy_kwh) as k
        FROM device_energy de
        LEFT JOIN devices d ON d.id = de.device_id
        LEFT JOIN work_centers wc ON wc.id = d.work_center_id
        WHERE de.timestamp>=? AND de.timestamp<?
        GROUP BY wc.id ORDER BY k DESC""",
                          span_bounds(start_date, end_date)).fetchall()
    for i, r in enumerate(elec_rows):
        nm = r['g']
        nodes.append({"name": nm, "itemStyle": {"color": palette[i % len(palette)]}})
        links.append({"source": "购入电力", "target": nm, "value": round(r['k'], 2)})
        links.append({"source": nm, "target": "综合能耗", "value": round(r['k'], 2)})

    # 2) 燃料/水：daily_energy 折算当量并入桑基图（柴油/汽油→kWh当量，水→取水量吨单列）
    #    daily_energy 暂无部门字段，故燃料统一汇入「综合能耗」汇总节点
    KWH_PER_L = {"diesel": 10.3, "gasoline": 9.1}   # 柴油/汽油 低位发热量折算 kWh/L
    fuel_meta = {
        "diesel":   {"label": "购入柴油", "color": "#fc8452"},
        "gasoline": {"label": "购入汽油", "color": "#ee6666"},
        "water":    {"label": "购入水",   "color": "#73c0de"},
    }
    fuel_rows = c.execute("""SELECT energy_type, SUM(value) as v
        FROM daily_energy WHERE date>=? AND date<=? GROUP BY energy_type""",
                          (start_date, end_date)).fetchall()
    if not fuel_rows:  # 当期无燃料数据时退回到全量，避免页面看不到燃料
        fuel_rows = c.execute("SELECT energy_type, SUM(value) as v FROM daily_energy GROUP BY energy_type").fetchall()
    for r in fuel_rows:
        et = r['energy_type']; v = float(r['v'] or 0)
        m = fuel_meta.get(et)
        if not m:
            continue  # electricity 已由 device_energy 按部门呈现，避免重复计入
        val = v * KWH_PER_L[et] if et in KWH_PER_L else v   # 水用原吨数（量级很小，作取水量单列）
        nodes.append({"name": m["label"], "itemStyle": {"color": m["color"]}})
        links.append({"source": m["label"], "target": "综合能耗", "value": round(val, 2)})

    nodes.append({"name": "综合能耗", "itemStyle": {"color": "#3ba272"}})
    total = sum(l['value'] for l in links if l['target'] == '综合能耗') or 0
    conn.close()
    return ok({"period": f"{start_date} ~ {end_date}", "total_kwh": round(total, 2),
               "nodes": nodes, "links": links,
               "note": "电力按部门(设备表)→综合能耗；柴油/汽油按折算当量(kWh)并入；水为取水量(吨)单列。燃料暂无部门维度，故汇总至综合能耗。"})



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
    # 2026-10-21 性能重构：
    # 旧版从 device_energy（数百万行明细）实时 GROUP BY 求月合计，实测 5.0~6.3 秒，
    # 是「用能概况」整页 8.7 秒的主因（即使加覆盖索引仍需 3 秒扫描 400 万行）。
    # 现改用日汇总表 daily_energy（千余行，electricity 与 device_energy 已对齐 99.6%+），
    # 查询降到毫秒级。月度柱与设备下钻的差异仅为随机扰动舍入（<0.5%）。
    rows = c.execute("""SELECT CAST(substr(date, 6, 2) AS INTEGER) AS m,
                               SUM(value) AS k
                        FROM daily_energy
                        WHERE energy_type = 'electricity'
                          AND date >= ? AND date <= ?
                        GROUP BY m ORDER BY m""",
                     (f"{year}-01-01", f"{year}-12-31")).fetchall()
    data = [0.0] * 12
    for r in rows:
        data[r['m'] - 1] = round(r['k'] or 0, 2)
    conn.close()
    return ok({"year": year, "months": list(range(1, 13)), "kwh": data})


@router.get("/api/analysis/monthly_device_energy")
def monthly_device_energy(year: int = Query(default=2026), month: int = Query(default=1)):
    conn = get_db(); c = conn.cursor()
    # 2026-10-21：改用左闭右开范围，稳定命中时间轴索引（LIKE 前缀虽也能用索引，
    # 但范围条件对优化器更明确，且避免 % 通配带来的边界歧义）
    # 2026-10-23：索引升级为 idx_device_ts_kwh(timestamp, energy_kwh)，本查询走覆盖索引
    from datetime import date as _d
    _start = _d(year, month, 1)
    _end = _d(year + (1 if month == 12 else 0), (month % 12) + 1, 1)
    # 按 device_id 分组(避免同名设备串味)，回传真实 device_code 供下钻
    rows = c.execute("""SELECT de.device_id AS device_id, de.device_name AS device_name,
                               d.device_code AS device_code,
                               SUM(de.energy_kwh) AS k
                        FROM device_energy de
                        LEFT JOIN devices d ON d.id = de.device_id
                        WHERE de.timestamp >= ? AND de.timestamp < ?
                        GROUP BY de.device_id
                        ORDER BY k DESC""",
                     (_start.isoformat(), _end.isoformat())).fetchall()
    devices = [{"device_id": r['device_id'],
                "device_name": r['device_name'],
                "device_code": r['device_code'] or r['device_name'],
                "energy_kwh": round(r['k'] or 0, 2)} for r in rows]
    conn.close()
    return ok({"year": year, "month": month, "devices": devices})
