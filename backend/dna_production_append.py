# -*- coding: utf-8 -*-
"""DNA 产量续写
   已部署至 /var/www/dna/ecms-backend/dna_production_append.py
   由 /etc/cron.d/dna_append（*/10）经 /usr/local/bin/dna_append.sh 调用

口径（2026-10-21 改为查工厂日历，不再写死 weekday）：
    生产日 random.randrange(6,13) 台；**休息日/法定假记 0 台**
    单价 0.85 万元/台；仅当该日不存在时写入（幂等）

「哪天生产」由 factory_calendar 决定：
    WORK_CALENDAR=big_small:<锚点> → 大小周（单休周周一~周六生产，双休周周一~周五生产）
    WORK_CALENDAR 未设置            → 双休
改动原因：旧版 `weekday() >= 5 → 0` 把单休周的周六也当休息日，与租户实际作息不符
（dna 2026-06~10 所有周六产量均为 0，回填时需补齐单休周六）。

与 DEMO 有意保留的差异：
  1) 只写 production_data —— 不触碰 device_energy / energy_records / alarms。
     能耗由 daily_refresh.py 每日续；alarms 属业务产物，按"0 起点、真人产生"规则不代写。
  2) 逐日补齐：从 MAX(date)+1 补到今天，机器宕机造成的空档可自愈。

用法: python3 dna_production_append.py [db_path]
"""
import os, sys, sqlite3, random
from datetime import datetime, date, timedelta

from factory_calendar import is_workday, day_kind

HERE = os.path.dirname(os.path.abspath(__file__))
DB = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, 'energy_data.db')
UNIT_PRICE = 0.85
MAX_CATCHUP = 90


def units_for(d):
    """生产日 6~12 台；休息日/法定假 0 台（口径来自工厂日历）。"""
    if not is_workday(d):
        return 0
    return random.randrange(6, 13)


def main():
    today = date.today()
    conn = sqlite3.connect(DB, timeout=30)
    c = conn.cursor()
    row = c.execute("SELECT MAX(date) FROM production_data").fetchone()
    last = row[0] if row and row[0] else None
    if last:
        try:
            start = date.fromisoformat(str(last)[:10]) + timedelta(days=1)
        except ValueError:
            start = today
    else:
        start = today
    if start > today:
        conn.close()
        return  # 已最新：静默退出，不产生日志
    added, detail = 0, []
    d = max(start, today - timedelta(days=MAX_CATCHUP))
    while d <= today:
        ds = d.isoformat()
        if not c.execute("SELECT 1 FROM production_data WHERE date=?", (ds,)).fetchone():
            u = units_for(d)
            c.execute("INSERT INTO production_data (date, units_produced, daily_output_value) VALUES (?,?,?)",
                      (ds, u, round(u * UNIT_PRICE, 2)))
            added += 1
            detail.append("%s=%d" % (ds, u))
        d += timedelta(days=1)
    conn.commit()
    conn.close()
    if added:
        print("[%s] production_data 续写 %d 天: %s" % (
            datetime.now().strftime('%F %T'), added, ", ".join(detail)))


if __name__ == '__main__':
    main()
