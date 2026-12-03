"""统一「按天/按区间」查询的时间边界（单一真相源）。

背景
----
库内 `timestamp` 列存在两种写法，都是合法字面量：
    '2026-10-22 00:00'      16 位、无秒   （DNA 真实设备时序 / energy_records 现存数据）
    '2026-10-22 00:00:00'   19 位、有秒   （部分历史写入、datetime('now') 默认格式）

SQLite 的 TEXT 用**字符串比较**，而 '2026-10-22 00:00:00' > '2026-10-22 00:00'，
因此旧写法 `WHERE ts >= 'D 00:00:00' AND ts <= 'D 23:55:00'`
会把每天 00:00 那一条读数漏掉（demo 112 台设备各漏 1 条，日合计约低 0.35%）。
又因为 `<= 'D 23:55:00'` 本身能覆盖 'D 23:55'，问题只出在**下界**。

统一改法：**纯日期 + 左闭右开**
    WHERE ts >= 'D'  AND  ts < 'D+1'
序关系（字符串比较）：
    'D' < 'D 00:00' < 'D 23:55' < 'D 00:00:00' < 'D+1'
跨月/跨年同样成立：
    '2026-10-31 23:55' < '2026-11-01'
    '2026-12-31 23:55' < '2027-01-01'

用法
----
    from timeutil import span_bounds
    lo, hi = span_bounds(start_date, end_date)
    c.execute("SELECT ... WHERE ts >= ? AND ts < ?", (lo, hi))
单日查询直接传同一个日期：span_bounds(date, date)。

注意：`date` / `production_data.date` 这类**本来就是纯日期**的列不要用本模块，
直接用 `>= ? AND <= ?` 即可。
"""
from datetime import date as _date, timedelta as _timedelta


def _as_date(d):
    """把 'YYYY-MM-DD' / date / datetime 统一成 date。"""
    if isinstance(d, _date):
        # datetime 是 date 的子类，先处理
        if hasattr(d, "date") and not isinstance(d, _date):
            return d.date()
        return d
    s = str(d).strip()
    return _date.fromisoformat(s[:10])


def day_lo(d):
    """当天起始（含）。返回纯日期串，能命中 'D 00:00' 与 'D 00:00:00' 两种格式。"""
    return _as_date(d).isoformat()


def day_hi(d):
    """次日起始（不含）。作为上界使用 `ts < day_hi(d)`。"""
    return (_as_date(d) + _timedelta(days=1)).isoformat()


def span_bounds(start, end):
    """区间 [start, end] 的 (下界, 上界) —— 下界含、上界不含。"""
    return day_lo(start), day_hi(end)


def month_bounds(ym):
    """某月**整月**的 (下界, 上界) —— 下界含首日、上界不含次月 1 日。

    ym 支持 'YYYY-MM' 或 'YYYY-MM-DD'（只取年月）。
    ⚠️ 别再用 f"{month}-01" ~ f"{month}-28" 这种写法：
    它会把每月 29/30/31 日整个漏掉（31 天月漏 ~11%，30 天月漏 ~8%）。
    """
    s = str(ym).strip()
    y, m = int(s[:4]), int(s[5:7])
    return _date(y, m, 1).isoformat(), _date(y + m // 12, m % 12 + 1, 1).isoformat()
