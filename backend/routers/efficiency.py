"""知微能碳 — 能效管理 API

性能约定（2026-10-21）：
  device_energy 是百万行级时序表，查询必须让 `idx_de_device_ts(device_id, timestamp)` 生效。
  ❌ `WHERE date(de.timestamp) = ?` —— 列被函数包裹，索引直接失效，退化为全表扫描。
  ✅ `WHERE timestamp >= ? AND timestamp < ?` + `device_id IN (...)` —— 走索引范围扫描。
  同时避免「外层按天循环、每天一条 SQL」的 N+1，改为一次 GROUP BY 聚合。
"""
from datetime import date, timedelta

from fastapi import APIRouter, Query
from db import get_db, ok
from timeutil import span_bounds

router = APIRouter(tags=["能效管理"])


def _day_bounds(d):
    """返回某天的半开区间 [当日, 次日)，边界用**纯日期字符串**（实现见 timeutil）。

    ⚠️ 库内 timestamp 实际存的是 'YYYY-MM-DD HH:MM'（16 位，无秒）。
    若下界写成 'YYYY-MM-DD 00:00:00'，字符串比较下它比 'YYYY-MM-DD 00:00' **更大**，
    会把每天 00:00 那条读数漏掉（demo 实测 112 台设备每天各漏 1 条）。
    纯日期边界可同时兼容「带秒」与「不带秒」两种写法，且与旧代码 `date(ts)=?` 完全等价。
    """
    start = (d if isinstance(d, str) else d.isoformat())[:10]
    return span_bounds(start, start)


def _device_ids(c, where="1=1", params=()):
    rows = c.execute(f"SELECT id FROM devices WHERE {where}", params).fetchall()
    return [r["id"] for r in rows]


def _in_clause(ids):
    return ",".join("?" * len(ids))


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

    dids = _device_ids(c, "work_center_id = ?", (wc['id'],))
    if not dids:
        conn.close()
        return ok({"device_group": device_group, "rated_kw": rated_kw, "trend": []})

    ph = _in_clause(dids)
    # 取该部门有数据的最后一天，再向前开一个略宽于 days 的窗口（多留 7 天冗余以跳过空档日）
    max_ts = c.execute(
        f"SELECT MAX(timestamp) FROM device_energy WHERE device_id IN ({ph})", dids
    ).fetchone()[0]
    if not max_ts:
        conn.close()
        return ok({"device_group": device_group, "rated_kw": rated_kw, "trend": []})
    end_day = max_ts[:10]
    win_start = (date.fromisoformat(end_day) - timedelta(days=days + 7)).isoformat()
    lo, hi = win_start, _day_bounds(end_day)[1]

    # 一次聚合出「每设备每天」的平均/峰值功率，避免按天 N+1
    # 部门平均总功率 = 各设备当日平均功率之和（避免跨部门所有记录求平均导致量级失真）
    rows = c.execute(
        f"""SELECT device_id,
                   substr(timestamp, 1, 10) AS d,
                   AVG(power_kw) AS a,
                   MAX(power_kw) AS m
            FROM device_energy
            WHERE device_id IN ({ph}) AND timestamp >= ? AND timestamp < ?
            GROUP BY device_id, d""",
        list(dids) + [lo, hi]
    ).fetchall()

    per_day = {}
    for r in rows:
        acc = per_day.setdefault(r['d'], [0.0, 0.0])
        acc[0] += r['a'] or 0
        acc[1] = max(acc[1], r['m'] or 0)

    trend = []
    for day in sorted(per_day)[-days:]:
        avg_p, max_p = per_day[day]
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

    # 额定功率：按工作中心汇总 devices.rated_power
    rated_by_wc = {}
    for r in c.execute("""SELECT work_center_id AS wc, COALESCE(SUM(rated_power), 0) AS s
                          FROM devices WHERE work_center_id IS NOT NULL GROUP BY work_center_id"""):
        rated_by_wc[r['wc']] = r['s'] or 0

    # 当日各设备平均功率 —— 一次查询聚合，替代原来按工作中心循环的 N 条 SQL
    wc_of_dev = {}
    for r in c.execute("SELECT id, work_center_id FROM devices WHERE work_center_id IS NOT NULL"):
        wc_of_dev[r['id']] = r['work_center_id']

    actual_by_wc = {}
    if latest_day:
        lo, hi = _day_bounds(latest_day)
        for r in c.execute("""SELECT device_id, AVG(power_kw) AS a
                              FROM device_energy
                              WHERE timestamp >= ? AND timestamp < ?
                              GROUP BY device_id""", (lo, hi)):
            wc_id = wc_of_dev.get(r['device_id'])
            if wc_id is not None:
                actual_by_wc[wc_id] = actual_by_wc.get(wc_id, 0.0) + (r['a'] or 0)

    result = []
    for wc in wcs:
        rated_kw = rated_by_wc.get(wc['id']) or (wc['rated_power'] or 0)
        actual = round(actual_by_wc.get(wc['id'], 0.0), 2)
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
