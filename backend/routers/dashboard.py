"""知微能碳 — 驾驶舱 API"""
from fastapi import APIRouter, Query
from db import get_db, ok, CF
from timeutil import span_bounds, day_hi
from datetime import datetime, timedelta

router = APIRouter(tags=["驾驶舱"])


@router.get("/api/dashboard/reference_date")
def dashboard_reference_date():
    """返回数据库中“有完整数据”的最新日期，作为前端“今天”的锚点。

    模拟器不会持续写入，若直接返回数据最后一日，可能只有零星几个点（如凌晨 00:55），
    导致趋势图当日曲线后半段为空。因此当最新日未到 23:50 时，退回到前一天作为演示“今天”。
    """
    conn = get_db()
    c = conn.cursor()
    # 用设备级时序(device_energy)的精确截止时间；其格式为 'YYYY-MM-DD HH:MM'（无秒），
    # 需兼容解析。DNA 真实数据以此为准，能反映真实采集的最后时刻。
    row = c.execute("SELECT MAX(timestamp) FROM device_energy").fetchone()
    conn.close()
    if not row or not row[0]:
        ref = datetime.now().strftime('%Y-%m-%d')
    else:
        ts_str = row[0]
        try:
            ts = datetime.strptime(ts_str, '%Y-%m-%d %H:%M:%S')
        except ValueError:
            ts = datetime.strptime(ts_str, '%Y-%m-%d %H:%M')
        if ts.hour >= 23 and ts.minute >= 50:
            ref = ts.strftime('%Y-%m-%d')
        else:
            ref = (ts - timedelta(days=1)).strftime('%Y-%m-%d')
    return ok({"date": ref})


@router.get("/api/dashboard/summary")
def dashboard_summary(date: str = Query(default=None)):
    if not date:
        date = datetime.now().strftime('%Y-%m-%d')
    conn = get_db()
    c = conn.cursor()
    t = datetime.strptime(date, '%Y-%m-%d')
    y = (t - timedelta(days=1)).strftime('%Y-%m-%d')
    m_start = t.strftime('%Y-%m') + '-01'
    y_start = t.strftime('%Y') + '-01-01'

    today_kwh = c.execute(
        "SELECT SUM(total_energy_kwh) FROM energy_records WHERE timestamp>=? AND timestamp<?",
        span_bounds(date, date)).fetchone()[0] or 0
    yesterday_kwh = c.execute(
        "SELECT SUM(total_energy_kwh) FROM energy_records WHERE timestamp>=? AND timestamp<?",
        span_bounds(y, y)).fetchone()[0] or 0
    month_kwh = c.execute(
        "SELECT SUM(total_energy_kwh) FROM energy_records WHERE timestamp>=? AND timestamp<?",
        span_bounds(m_start, date)).fetchone()[0] or 0
    year_kwh = c.execute(
        "SELECT SUM(total_energy_kwh) FROM energy_records WHERE timestamp>=? AND timestamp<?",
        span_bounds(y_start, date)).fetchone()[0] or 0
    lm = (t.replace(day=1) - timedelta(days=1)).strftime('%Y-%m')
    lm_end = f"{lm}-{min(t.day, 28):02d}"
    last_month_kwh = c.execute(
        "SELECT SUM(total_energy_kwh) FROM energy_records WHERE timestamp>=? AND timestamp<?",
        (f"{lm}-01", day_hi(lm_end))).fetchone()[0] or 0
    ly = t.year - 1
    ly_end = f"{ly}-{t.month:02d}-{min(t.day, 28):02d}"
    last_year_kwh = c.execute(
        "SELECT SUM(total_energy_kwh) FROM energy_records WHERE timestamp>=? AND timestamp<?",
        (f"{ly}-{t.month:02d}-01", day_hi(ly_end))).fetchone()[0] or 0
    conn.close()

    carbon_today = round(today_kwh * CF, 2)
    return ok({
        "date": date,
        "today_kwh": round(today_kwh, 2), "yesterday_kwh": round(yesterday_kwh, 2),
        "month_kwh": round(month_kwh, 2), "year_kwh": round(year_kwh, 2),
        "last_month_kwh": round(last_month_kwh, 2), "last_year_kwh": round(last_year_kwh, 2),
        "today_vs_yesterday_pct": round((today_kwh - yesterday_kwh) / yesterday_kwh * 100, 2) if yesterday_kwh else 0,
        "month_vs_last_month_pct": round((month_kwh - last_month_kwh) / last_month_kwh * 100, 2) if last_month_kwh else 0,
        "year_vs_last_year_pct": round((year_kwh - last_year_kwh) / last_year_kwh * 100, 2) if last_year_kwh else 0,
        "carbon_emission_kg": carbon_today, "carbon_emission_ton": round(carbon_today / 1000, 4),
    })


@router.get("/api/dashboard/daily_kwh")
def dashboard_daily_kwh(start: str = Query(...), end: str = Query(...)):
    """区间内每日总电量，一条 SQL 返回整段。

    2026-10-21 新增：此前「用能概况」的 7 日柱图是前端逐日循环调用
    /api/dashboard/summary（每天一次、每次 6 条 SQL），7 天合计 42 条 SQL 且串行，
    实测页面耗时 8.7 秒。改为本接口一次查完，配合前端 Promise.all 并行，
    降至 1 秒以内。
    """
    conn = get_db()
    c = conn.cursor()
    rows = c.execute(
        """SELECT substr(timestamp, 1, 10) AS d, SUM(total_energy_kwh) AS kwh
           FROM energy_records
           WHERE timestamp >= ? AND timestamp < ?
           GROUP BY d ORDER BY d""",
        span_bounds(start, end)).fetchall()
    conn.close()
    return ok({"start": start, "end": end,
               "daily": {r["d"]: round(r["kwh"] or 0, 2) for r in rows}})


@router.get("/api/dashboard/trend")
def dashboard_trend(date: str = Query(default=None)):
    if not date:
        date = datetime.now().strftime('%Y-%m-%d')
    conn = get_db()
    c = conn.cursor()
    t = datetime.strptime(date, '%Y-%m-%d')
    y = (t - timedelta(days=1)).strftime('%Y-%m-%d')
    # GROUP BY timestamp：防御同时刻重复行（2026-12-04 前的零值行曾使曲线出现锯齿双点）。
    # 取 MAX 而非 AVG：同刻一真一零时保留真值，不被零值拉低。
    cur = c.execute(
        "SELECT timestamp, MAX(total_active_power_kw) AS total_active_power_kw FROM energy_records "
        "WHERE timestamp>=? AND timestamp<? GROUP BY timestamp ORDER BY timestamp",
        span_bounds(date, date)).fetchall()
    yst = c.execute(
        "SELECT timestamp, MAX(total_active_power_kw) AS total_active_power_kw FROM energy_records "
        "WHERE timestamp>=? AND timestamp<? GROUP BY timestamp ORDER BY timestamp",
        span_bounds(y, y)).fetchall()
    conn.close()
    ct, cp = [r['timestamp'].split(' ')[1][:5]
              for r in cur], [round(r['total_active_power_kw'], 2) for r in cur]
    yt, yp = [r['timestamp'].split(' ')[1][:5]
              for r in yst], [round(r['total_active_power_kw'], 2) for r in yst]
    pi, pv = max(enumerate(cp), key=lambda x: x[1]) if cp else (0, 0)
    return ok({"current_date": date, "yesterday_date": y, "current_timestamps": ct, "current_power": cp,
               "yesterday_timestamps": yt, "yesterday_power": yp,
               "peak": {"index": pi, "time": ct[pi] if ct else "", "value": round(pv, 2)}})


@router.get("/api/dashboard/ranking")
def dashboard_ranking(date: str = Query(default=None), limit: int = 10):
    if not date:
        date = datetime.now().strftime('%Y-%m-%d')
    conn = get_db()
    c = conn.cursor()
    rows = c.execute("""SELECT de.device_name as group_name, d.rated_power as rated_power, SUM(de.energy_kwh) as t, AVG(de.power_kw) as a
        FROM device_energy de
        LEFT JOIN devices d ON d.id = de.device_id
        WHERE de.timestamp>=? AND de.timestamp<?
        GROUP BY de.device_name ORDER BY t DESC LIMIT ?""",
                     (*span_bounds(date, date), limit)).fetchall()
    total = sum(r['t'] for r in rows) if rows else 0
    conn.close()
    return ok({"date": date, "ranking": [{"device_name": r['group_name'],
                                           "group_name": r['group_name'],
                                           "rated_power_kw": r['rated_power'] or 0,
                                           "consumption_kwh": round(r['t'], 2),
                                           "avg_power_kw": round(r['a'], 2),
                                           "ratio_pct": round(r['t'] / total * 100, 1) if total else 0,
                                           "load_rate_pct": round(r['a'] / (r['rated_power'] or 132) * 100, 1) if r['rated_power'] else 0} for r in rows]})
