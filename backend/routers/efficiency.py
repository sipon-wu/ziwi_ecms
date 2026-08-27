"""知微能碳 — 能效管理 API"""
from fastapi import APIRouter, Query
from db import get_db, ok

router = APIRouter(tags=["能效管理"])


@router.get("/api/efficiency/trend")
def efficiency_trend(device_group: str = None, days: int = 7):
    conn = get_db(); c = conn.cursor()
    # 维度统一为部门工作中心（WC-DEPT）。空压机组(WC-00x)在 devices 中无设备归属，无真实数据。
    if not device_group:
        row = c.execute("SELECT name FROM work_centers WHERE code LIKE 'WC-DEPT%' LIMIT 1").fetchone()
        device_group = row['name'] if row else None
    wc = c.execute("SELECT id, rated_power FROM work_centers WHERE name=?", (device_group,)).fetchone()
    if not wc:
        conn.close()
        return ok({"device_group": device_group, "rated_kw": 0, "trend": []})
    rated_kw = wc['rated_power'] or 0
    # 部门平均总功率 = 各设备当日平均功率之和（避免跨部门所有记录求平均导致量级失真）
    days_rows = c.execute("""SELECT DISTINCT date(de.timestamp) as d
        FROM device_energy de JOIN devices d ON d.id = de.device_id
        WHERE d.work_center_id = ? ORDER BY d DESC LIMIT ?""", (wc['id'], days)).fetchall()
    trend = []
    for dr in reversed(days_rows):
        day = dr['d']
        r = c.execute("""SELECT SUM(a) as avg_p, MAX(m) as max_p FROM (
            SELECT AVG(de2.power_kw) as a, MAX(de2.power_kw) as m
            FROM device_energy de2 JOIN devices d2 ON d2.id = de2.device_id
            WHERE d2.work_center_id = ? AND date(de2.timestamp) = ? GROUP BY de2.device_id)""",
            (wc['id'], day)).fetchone()
        avg_p = r['avg_p'] or 0
        max_p = r['max_p'] or 0
        trend.append({"date": day, "avg_power_kw": round(avg_p, 2), "max_power_kw": round(max_p, 2),
                      "efficiency_pct": round(avg_p / rated_kw * 100, 1) if rated_kw else 0})
    conn.close()
    return ok({"device_group": device_group, "rated_kw": rated_kw, "trend": trend})


@router.get("/api/efficiency/overview")
def efficiency_overview():
    conn = get_db(); c = conn.cursor()
    de_latest = c.execute("SELECT MAX(timestamp) FROM device_energy").fetchone()[0] or ''
    latest_day = de_latest[:10] if de_latest else ''
    wcs = c.execute("SELECT id, name, rated_power FROM work_centers WHERE code LIKE 'WC-DEPT%' ORDER BY id").fetchall()
    result = []
    for wc in wcs:
        sum_rated = c.execute("SELECT COALESCE(SUM(rated_power), 0) FROM devices WHERE work_center_id=?",
                              (wc['id'],)).fetchone()[0]
        rated_kw = sum_rated or (wc['rated_power'] or 0)
        r = c.execute("""SELECT SUM(a) as avg_p FROM (
            SELECT AVG(de.power_kw) as a FROM device_energy de
            JOIN devices d ON d.id = de.device_id
            WHERE d.work_center_id = ? AND date(de.timestamp) = ? GROUP BY de.device_id)""",
            (wc['id'], latest_day)).fetchone()
        actual = round(r['avg_p'], 2) if r and r['avg_p'] else 0
        load = round(actual / rated_kw * 100, 1) if rated_kw else 0
        level = "一级" if load >= 75 else ("二级" if load >= 60 else "三级")
        potential = round(rated_kw * 0.15 * 24 * 365 / 10000, 2)
        result.append({"name": wc['name'], "rated_kw": round(rated_kw, 2), "actual_kw": actual,
                       "load_pct": load, "level": level, "potential_wan_kwh": potential})
    conn.close()
    return ok({"devices": result})


@router.get("/api/efficiency/optimization_tasks")
def optimization_tasks():
    conn = get_db(); c = conn.cursor()
    rows = c.execute("SELECT * FROM optimization_tasks ORDER BY status, id").fetchall()
    conn.close()
    return ok({"tasks": [dict(r) for r in rows]})
