# -*- coding: utf-8 -*-
"""regen_energy_records.py — 以 daily_energy 日值为准重建 energy_records（区间自洽修复）

背景（2026-10-22 实测）：
    demo 的 `daily_refresh.py` 长期停留在旧版「产量联动」实现（日志特征
    `本月产量150 → 今日目标 985 kWh`），按「月内累计产量 / 月内进度」推算当日目标，
    于是 9/1 起出现三种症状：
        1. 逐日单调爬升、每月 1 号重置（9/2=49.5 → 9/30=1,545 → 10/2=59.1）
        2. 绝对值远低于日历口径（工厂日历 2,400，实写 49~985）
        3. 同期还混入每天 288 条 total_energy_kwh=0 的空行（同刻重复，去重后仍 288）
    结果 energy_records 9/1~10/22 只有 36,060 kWh，而 daily_energy 同期 116,003 kWh（31%），
    表现为「用能概况 total_kwh 断崖」而「碳管理/年度柱图正常」的跨页打架。

    dna 不受影响：其 daily_refresh 早已切到 factory_calendar 口径，
    9/1~10/22 energy_records 87,492 vs daily_energy 85,140 = 102.8%，属噪声级偏差。

做法：
    以 `daily_energy` 的 electricity 逐日值为唯一目标量，按 `daily_refresh` 同一份
    日内负荷形状（早峰/午休/下午/晚班/夜间基础负荷）拆成 288 个 5 分钟点，
    生成后归一化，保证「当日各点电量之和 == 当日 daily_energy 值」（精确相等）。

    ⚠️ 不套用 factory_calendar 口径：demo 的 daily_energy 沿用历史口径（休息日 ~50%），
    而 factory_calendar 是 5%。套用会让周末从 1,238 掉到 116，制造新的断层。
    （该断层由 daily_refresh.target_from_daily_energy() 在增量侧兜住。）

用法：
    python3 regen_energy_records.py --db energy_data.db --start 2026-09-01 --end 2026-10-22
    python3 regen_energy_records.py --db energy_data.db --start 2026-09-01 --end 2026-10-22 --apply
默认 dry-run，不写库。
"""
import argparse
import os
import random
import sqlite3
import sys

SLOTS = [(h, m) for h in range(24) for m in range(0, 60, 5)]


def load_shape():
    """日内 5 分钟负荷形状 —— 与 daily_refresh.load_shape() 保持完全一致（同一系统口径）。"""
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


def build_day(day, day_total):
    """生成某天 288 点：先按形状带 ±2% 噪声分摊，再归一化对齐 day_total。"""
    rnd = random.Random(int(day.replace('-', '')) * 7919)
    fracs = [SHAPE[i] * (1 + (rnd.random() - 0.5) * 0.04) for i in range(len(SLOTS))]
    s = sum(fracs)
    rows = []
    for i, (h, m) in enumerate(SLOTS):
        kwh = day_total * fracs[i] / s
        power = kwh * 12
        pf = round(0.90 + rnd.random() * 0.08, 2)
        rows.append((f"{day} {h:02d}:{m:02d}", round(kwh, 2), round(power, 2), pf))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--start", required=True, help="起始日 YYYY-MM-DD（含）")
    ap.add_argument("--end", required=True, help="结束日 YYYY-MM-DD（含）")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    if not os.path.exists(args.db):
        print("库不存在:", args.db)
        sys.exit(2)

    conn = sqlite3.connect(args.db, timeout=300)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    # 目标量：daily_energy.electricity 逐日值（左闭右闭）
    targets = {}
    for r in cur.execute(
            "SELECT date, value FROM daily_energy WHERE energy_type='electricity' "
            "AND date>=? AND date<=? ORDER BY date", (args.start, args.end)):
        if r["value"]:
            targets[r["date"]] = float(r["value"])

    if not targets:
        print("区间内 daily_energy 无电力数据，退出")
        sys.exit(2)

    # 现状
    before = cur.execute(
        "SELECT COUNT(*) n, COALESCE(SUM(total_energy_kwh),0) k, "
        "SUM(CASE WHEN total_energy_kwh=0 THEN 1 ELSE 0 END) z "
        "FROM energy_records WHERE timestamp>=? AND timestamp<?",
        (args.start, args.end + ' 99')).fetchone()
    print(f"区间 {args.start} ~ {args.end}  目标天数 {len(targets)}  目标合计 {sum(targets.values()):,.1f} kWh")
    print(f"现状: 行数 {before['n']:,}  合计 {before['k']:,.1f} kWh  零值行 {before['z'] or 0:,}")

    # 计划
    plan = []
    for day in sorted(targets):
        plan.extend(build_day(day, targets[day]))
    print(f"计划: 行数 {len(plan):,}  合计 {sum(x[1] for x in plan):,.1f} kWh "
          f"({len(targets)} 天 × 288 点)")

    # 逐月对比
    print("\n月份    重建后kWh    daily_energy   偏差")
    mon = {}
    for ts, kwh, pw, pf in plan:
        mon[ts[:7]] = mon.get(ts[:7], 0) + kwh
    dmon = {}
    for d, v in targets.items():
        dmon[d[:7]] = dmon.get(d[:7], 0) + v
    for m in sorted(mon):
        d = dmon.get(m, 0)
        dev = (mon[m] / d - 1) * 100 if d else 0
        print("  %-8s %11.1f %13.1f   %+.4f%%" % (m, mon[m], d, dev))

    if not args.apply:
        print("\n[dry-run] 未写库。确认后加 --apply")
        conn.close()
        return

    cur.execute("DELETE FROM energy_records WHERE timestamp>=? AND timestamp<?",
                (args.start, args.end + ' 99'))
    deleted = cur.rowcount
    cur.executemany(
        "INSERT INTO energy_records (timestamp,total_energy_kwh,total_active_power_kw,power_factor) "
        "VALUES (?,?,?,?)", plan)
    conn.commit()

    after = cur.execute(
        "SELECT COUNT(*) n, COALESCE(SUM(total_energy_kwh),0) k, "
        "SUM(CASE WHEN total_energy_kwh=0 THEN 1 ELSE 0 END) z "
        "FROM energy_records WHERE timestamp>=? AND timestamp<?",
        (args.start, args.end + ' 99')).fetchone()
    print(f"\n已删除 {deleted:,} 行，写入 {len(plan):,} 行")
    print(f"结果: 行数 {after['n']:,}  合计 {after['k']:,.1f} kWh  零值行 {after['z'] or 0:,}")
    conn.close()


if __name__ == "__main__":
    main()
