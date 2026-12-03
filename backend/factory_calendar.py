# -*- coding: utf-8 -*-
"""factory_calendar.py — 工厂日历与能耗推算的单一真相源

背景（2026-10-21 建立）：
    原有推算有三处硬伤：
      1. 只把周日权重降到 0.12，法定假期完全没判断 → 分母虚大 28.7%
      2. 用「本月累计产量 ÷ 整月权重」当分母 → 日能耗随月内天数单调爬升
         （dna 实测 420 → 584 → 月底约 1183，假的「能耗恶化」曲线）
      3. 产量侧按 weekday()>=5 判休息（周六日全停），与租户实际的「大小周」不符
    本模块把「哪天生产」和「生产日/放假日各用多少电」收敛到一处，所有脚本从这里取。

口径由环境变量 WORK_CALENDAR 决定（不设则按双休，保证 DEMO 行为不变）：
    WORK_CALENDAR=double_rest                 周一~周五生产，周六日休息
    WORK_CALENDAR=big_small:<YYYY-MM-DD>      大小周；日期为「单休周」的周一

用法：
    from factory_calendar import is_workday, day_kind, daily_kwh, month_summary
    is_workday(date(2026, 10, 10))   # True（单休周的周六）
    daily_kwh(date(2026, 10, 10))    # 2328.24
"""
import os
from datetime import date, timedelta

# ---------------------------------------------------------------------------
# 一、法定假期（2026 年 · 国务院办公厅 2025-11-04 通知）
# ---------------------------------------------------------------------------
# ⚠️ 每年 11 月国务院公布次年安排，**跨年必须更新本节**（含调休补班日）
#
# 原文要点：
#   元旦  1月1日(周四)~3日(周六) 放假3天      1月4日(周日)上班
#   春节  2月15日(周日)~23日(周一) 放假9天    2月14日(周六)、2月28日(周六)上班
#   清明  4月4日(周六)~6日(周一) 放假3天
#   劳动  5月1日(周五)~5日(周二) 放假5天      5月9日(周六)上班
#   端午  6月19日(周五)~21日(周日) 放假3天
#   中秋  9月25日(周五)~27日(周日) 放假3天
#   国庆  10月1日(周四)~7日(周三) 放假7天     9月20日(周日)、10月10日(周六)上班
HOLIDAYS = set()
HOLIDAYS |= {date(2026, 1, d) for d in (1, 2, 3)}            # 元旦
HOLIDAYS |= {date(2026, 2, d) for d in range(15, 24)}        # 春节 9 天
HOLIDAYS |= {date(2026, 4, d) for d in (4, 5, 6)}            # 清明
HOLIDAYS |= {date(2026, 5, d) for d in range(1, 6)}          # 劳动节 5 天
HOLIDAYS |= {date(2026, 6, d) for d in (19, 20, 21)}         # 端午
HOLIDAYS |= {date(2026, 9, d) for d in (25, 26, 27)}         # 中秋
HOLIDAYS |= {date(2026, 10, d) for d in range(1, 8)}         # 国庆 7 天

# 调休上班日（落在周末但国务院要求上班）—— 优先级高于一切，落在周日照样上班
MAKEUP_WORKDAYS = {
    date(2026, 1, 4),    # 元旦调休（周日）
    date(2026, 2, 14),   # 春节调休（周六）
    date(2026, 2, 28),   # 春节调休（周六）
    date(2026, 5, 9),    # 劳动节调休（周六）
    date(2026, 9, 20),   # 国庆调休（周日）
    date(2026, 10, 10),  # 国庆调休（周六）
}


# ---------------------------------------------------------------------------
# 二、日历模式
# ---------------------------------------------------------------------------
def _load_mode():
    """返回 (mode, anchor)。anchor 仅在 big_small 模式下有意义。"""
    raw = os.environ.get("WORK_CALENDAR", "").strip()
    if not raw:
        return "double_rest", None
    parts = raw.split(":")
    mode = parts[0].strip().lower()
    if mode in ("big_small", "bigsmall", "big_small_week"):
        if len(parts) < 2:
            raise ValueError("WORK_CALENDAR=big_small 缺少锚点，格式 big_small:YYYY-MM-DD")
        y, m, d = (int(x) for x in parts[1].strip().split("-"))
        return "big_small", date(y, m, d)
    return "double_rest", None


MODE, ANCHOR = _load_mode()


def _monday(d):
    return d - timedelta(days=d.weekday())


def is_single_rest_week(d):
    """大小周模式下：d 所在周是否为「单休周」（仅周日休息）。"""
    if MODE != "big_small" or ANCHOR is None:
        return False
    weeks = (_monday(d) - _monday(ANCHOR)).days // 7
    return weeks % 2 == 0


# ---------------------------------------------------------------------------
# 三、日历判定
# ---------------------------------------------------------------------------
def day_kind(d):
    """返回 'holiday' / 'work' / 'rest'。"""
    if d in MAKEUP_WORKDAYS:
        return "work"
    if d in HOLIDAYS:
        return "holiday"
    if d.weekday() == 6:                      # 周日一律休
        return "rest"
    if d.weekday() == 5:                      # 周六看大小周
        if MODE == "big_small":
            return "work" if is_single_rest_week(d) else "rest"
        return "rest"
    return "work"                             # 周一~周五


def is_workday(d):
    return day_kind(d) == "work"


# ---------------------------------------------------------------------------
# 四、能耗参数与推算
# ---------------------------------------------------------------------------
# 标定依据（2026-10-21）：
#   生产日总量取 2,400 kWh（春秋基准），由工艺负荷决定，与产量弱相关
#   休息日 = 生产日 × 5%（2026-10-21 用户拍板：「休息日几乎不耗能，5% 就可以了」）
#   —— 旧版沿用 simulate_monthly 的 factor=0.5，导致休息日 1,161（占生产日一半），明显偏高；
#      真实停产日只有照明/安防/变压器空载等微量负荷。
PROD_TOTAL = float(os.environ.get("ECMS_PROD_TOTAL", 2400.0))   # 生产日总负荷
REST_RATIO = float(os.environ.get("ECMS_REST_RATIO", 0.05))     # 休息日 / 生产日
BASE_REST = round(PROD_TOTAL * REST_RATIO, 2)                   # 休息日基础负荷
BASE_PROD = round(PROD_TOTAL - BASE_REST, 2)                    # 生产日额外负荷

# 季节系数（沿用既有 SEASONAL_FACTOR，表示空调/采暖带来的小幅变动）
SEASONAL_FACTOR = {
    1: 0.93, 2: 0.90, 3: 0.96, 4: 1.00, 5: 1.00, 6: 1.05,
    7: 1.10, 8: 1.08, 9: 1.00, 10: 0.97, 11: 0.94, 12: 0.92,
}


def daily_kwh(d, jitter=0.0):
    """某天的目标电耗（kWh）。jitter 为 ±比例随机扰动，默认 0（不扰动）。"""
    base = (BASE_REST + BASE_PROD) if is_workday(d) else BASE_REST
    v = base * SEASONAL_FACTOR[d.month]
    if jitter:
        import random
        v *= 1.0 + random.uniform(-jitter, jitter)
    return round(v, 2)


def month_summary(y, m):
    """返回该月统计：生产日/放假日列表、日能耗、全月合计。"""
    dim = (date(y + (m == 12), (m % 12) + 1, 1) - date(y, m, 1)).days
    work, rest = [], []
    for i in range(1, dim + 1):
        d = date(y, m, i)
        (work if is_workday(d) else rest).append(d)
    per_work = round((BASE_REST + BASE_PROD) * SEASONAL_FACTOR[m], 2)
    per_rest = round(BASE_REST * SEASONAL_FACTOR[m], 2)
    total = len(work) * per_work + len(rest) * per_rest
    return {
        "month": "%04d-%02d" % (y, m),
        "work_days": work,
        "rest_days": rest,
        "per_work": per_work,
        "per_rest": per_rest,
        "total_kwh": round(total, 2),
    }


def describe():
    """一行说明当前生效的口径，供脚本启动时打印。"""
    if MODE == "big_small":
        return "大小周（锚点 %s 为单休周，单休=周一~周六）" % ANCHOR
    return "双休（周一~周五生产）"


if __name__ == "__main__":
    import sys
    print("当前口径:", describe())
    print("参数: 放假日 %.0f / 生产日额外 %.0f / 基准生产日 %.0f"
          % (BASE_REST, BASE_PROD, BASE_REST + BASE_PROD))
    print()
    if len(sys.argv) >= 2:
        y, m = (int(x) for x in sys.argv[1].split("-"))
    else:
        y, m = date.today().year, date.today().month
    s = month_summary(y, m)
    print("%s  生产 %d 天 / 放假 %d 天" % (s["month"], len(s["work_days"]), len(s["rest_days"])))
    print("  生产日 %.2f kWh/天   放假日 %.2f kWh/天   全月 %.0f kWh"
          % (s["per_work"], s["per_rest"], s["total_kwh"]))
    print("  生产日:", [d.day for d in s["work_days"]])
    print("  放假日:", [d.day for d in s["rest_days"]])
