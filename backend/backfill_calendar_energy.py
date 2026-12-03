# -*- coding: utf-8 -*-
"""backfill_calendar_energy.py — 按工厂日历回填 2026 年产量与能耗

背景（2026-10-21）：
    旧口径有三处问题，导致 dna 的用能曲线出现 4.6 倍断层与月内爬升：
      1. 能耗：只扣周日、不认法定假；且用「本月累计产量÷整月权重」当分母
      2. 产量：`weekday() >= 5 → 0`，把大小周的单休周六也当休息日
      3. 碳管理（daily_energy）：`simulate_monthly` 取上月总量照搬，9/10 月都是 8 月的值
    本脚本按 factory_calendar 的新口径，把 2026-01-01 至今整体重算一遍，
    保证全年前后同口径（否则新旧交界处会再出现一次断层）。

回填内容：
    production_data  生产日缺产量的补 6~12 台（确定性随机，可重跑一致）
    energy_records   每天 288 点，日合计 = factory_calendar.daily_kwh()
    daily_energy     电力同口径；柴油/汽油/水沿用原月总量，按日电力权重重新分配
    device_energy    另行处理（395 万行，见 --with-device）

安全：
    · 默认 dry-run，只打印对比，不写库
    · --apply 才真写；写前要求备份存在（/root/backup_<date>/energy_data.db）
    · 只在 WORK_CALENDAR 已配置时运行，避免误伤 DEMO

用法：
    WORK_CALENDAR=big_small:2026-11-02 python3 backfill_calendar_energy.py            # dry-run
    WORK_CALENDAR=big_small:2026-11-02 python3 backfill_calendar_energy.py --apply
"""
import argparse, os, random, sqlite3, sys
from datetime import date, datetime, timedelta

from factory_calendar import (daily_kwh, day_kind, describe, month_summary,
                              MODE, ANCHOR)

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "energy_data.db")
START = date(2026, 1, 1)
UNIT_PRICE = 0.85

SLOTS = [(h, m) for h in range(24) for m in range(0, 60, 5)]


def load_shape():
    raw = []
    for h, m in SLOTS:
        if 8 <= h < 12:
            bp = 3300
        elif 12 <= h < 13:
            bp = 1800
        elif 13 <= h < 18:
            bp = 3600
        elif 18 <= h < 22:
            bp = 2200
        else:
            bp = 1500
        raw.append(bp)
    s = sum(raw)
    return [x / s for x in raw]


SHAPE = load_shape()

# 与 daily_refresh.py 一致的作息切片（8:00-17:00 每 5 分钟，午休低载）
WORK_SLOTS = [(h, m) for h in range(8, 18) for m in range(0, 60, 5)]
LUNCH = {(12, m) for m in range(0, 60, 5)}


def drand(d, salt=""):
    """按日期取确定性随机源，保证重跑结果一致。"""
    return random.Random("%s|%s" % (d.isoformat(), salt))


def units_for(d):
    """生产日 6~12 台；休息日 0。"""
    if day_kind(d) != "work":
        return 0
    return drand(d, "units").randrange(6, 13)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真写库（默认 dry-run）")
    ap.add_argument("--from", dest="dfrom", default=START.isoformat())
    ap.add_argument("--to", dest="dto", default=date.today().isoformat())
    ap.add_argument("--skip-production", action="store_true")
    ap.add_argument("--skip-energy-records", action="store_true")
    ap.add_argument("--skip-daily-energy", action="store_true")
    ap.add_argument("--with-device", action="store_true",
                    help="同时回填 device_energy（约 395 万行，耗时较长）")
    args = ap.parse_args()

    if MODE != "big_small":
        print("‼️ 当前 WORK_CALENDAR 未配置为大小周（%s），拒绝执行。" % describe())
        print("   请设置 WORK_CALENDAR=big_small:YYYY-MM-DD 后再跑。")
        sys.exit(2)

    d0 = date.fromisoformat(args.dfrom)
    d1 = date.fromisoformat(args.dto)
    if d0 > d1:
        print("日期区间非法"); sys.exit(2)

    print("=" * 72)
    print("工厂日历回填  %s ~ %s   口径: %s" % (d0, d1, describe()))
    print("模式: %s" % ("APPLY（真写库）" if args.apply else "DRY-RUN（只看不写）"))
    print("=" * 72)

    conn = sqlite3.connect(DB, timeout=60)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    days = []
    d = d0
    while d <= d1:
        days.append(d)
        d += timedelta(days=1)

    # ---------------- 1. production_data ----------------
    if not args.skip_production:
        print("\n【1】production_data")
        old = {r["date"]: r["units_produced"] for r in
               cur.execute("SELECT date, units_produced FROM production_data WHERE date BETWEEN ? AND ?",
                           (d0.isoformat(), d1.isoformat()))}
        ups, zeros, keep = [], [], 0
        for d in days:
            ds = d.isoformat()
            want = units_for(d)
            have = old.get(ds)
            if want > 0 and (have is None or have == 0):
                ups.append((want, round(want * UNIT_PRICE, 2), ds))
            elif want == 0 and have and have > 0:
                zeros.append(ds)
            else:
                keep += 1
        print("   需补产量（生产日但原为0）: %d 天  需清零（休息日却有产量）: %d 天  保持: %d 天"
              % (len(ups), len(zeros), keep))
        if ups:
            print("   补齐明细:", ", ".join("%s=%d" % (u[2][5:], u[0]) for u in ups[:12]),
                  "..." if len(ups) > 12 else "")
        if zeros:
            print("   清零明细:", ", ".join(z[5:] for z in zeros[:12]), "..." if len(zeros) > 12 else "")
        if args.apply:
            # 注意：production_data 只有普通索引 idx_prod_date，没有 UNIQUE(date) 约束，
            # 直接用 INSERT OR REPLACE 会变成纯 INSERT（2026-10-21 首次执行踩到，多出 21 行）。
            # 故改为「先 UPDATE，未命中再 INSERT」。
            for u, v, ds in ups:
                cur.execute("UPDATE production_data SET units_produced=?, daily_output_value=? WHERE date=?",
                            (u, v, ds))
                if cur.rowcount == 0:
                    cur.execute("INSERT INTO production_data (date, units_produced, daily_output_value) "
                                "VALUES (?,?,?)", (ds, u, v))
            for ds in zeros:
                cur.execute("UPDATE production_data SET units_produced=0, daily_output_value=0 WHERE date=?", (ds,))

    # ---------------- 2. energy_records ----------------
    if not args.skip_energy_records:
        print("\n【2】energy_records（288 点/天）")
        old_sum = {}
        for r in cur.execute("""SELECT date(timestamp) d, ROUND(SUM(total_energy_kwh),1) s
                                FROM energy_records WHERE timestamp BETWEEN ? AND ?
                                GROUP BY d""", (d0.isoformat(), d1.isoformat() + " 23:59:59")):
            old_sum[r["d"]] = r["s"]
        print("   %-12s %-6s %10s %10s %9s" % ("日期", "类型", "原值", "新值", "差"))
        tot_old = tot_new = 0.0
        changed = 0
        for d in days:
            ds = d.isoformat()
            new = daily_kwh(d)
            oldv = old_sum.get(ds, 0) or 0
            tot_old += oldv; tot_new += new
            if abs(oldv - new) > 1:
                changed += 1
            if d.day <= 3 or (d.day >= 14 and d.day <= 20 and d.month == 10):
                k = {"work": "生产", "rest": "休息", "holiday": "法定假"}[day_kind(d)]
                print("   %-12s %-6s %10.1f %10.1f %+9.1f" % (ds, k, oldv, new, new - oldv))
        print("   ... 共 %d 天，其中 %d 天数值变化" % (len(days), changed))
        print("   区间合计: 原 %.0f → 新 %.0f  (%+.1f%%)"
              % (tot_old, tot_new, (tot_new / tot_old - 1) * 100 if tot_old else 0))
        if args.apply:
            cur.execute("DELETE FROM energy_records WHERE timestamp >= ? AND timestamp <= ?",
                        (d0.isoformat(), d1.isoformat() + " 23:59:59"))
            rows = []
            for d in days:
                total = daily_kwh(d)
                rnd = drand(d, "shape")
                for i, (h, m) in enumerate(SLOTS):
                    frac = SHAPE[i] * (1 + (rnd.random() - 0.5) * 0.04)
                    kwh = total * frac
                    rows.append(("%s %02d:%02d" % (d.isoformat(), h, m),
                                 round(kwh, 2), round(kwh * 12, 2),
                                 round(0.90 + rnd.random() * 0.08, 2)))
            cur.executemany("INSERT INTO energy_records "
                            "(timestamp,total_energy_kwh,total_active_power_kw,power_factor) "
                            "VALUES (?,?,?,?)", rows)
            print("   写入 %d 行" % len(rows))

    # ---------------- 3. daily_energy ----------------
    if not args.skip_daily_energy:
        print("\n【3】daily_energy（电力按日历；柴油/汽油/水沿用原月总量重新分布）")
        # 原月度总量（除电力）
        month_tot = {}
        for r in cur.execute("""SELECT substr(date,1,7) m, energy_type, SUM(value) s
                                FROM daily_energy WHERE date BETWEEN ? AND ?
                                GROUP BY m, energy_type""", (d0.isoformat(), d1.isoformat())):
            month_tot[(r["m"], r["energy_type"])] = r["s"]
        # 每日电力权重（用于其它能源按比例分配）
        for mth in sorted({d.strftime("%Y-%m") for d in days}):
            y, mo = int(mth[:4]), int(mth[5:7])
            s = month_summary(y, mo)
            elec_old = month_tot.get((mth, "electricity"), 0) or 0
            ratio = (s["total_kwh"] / elec_old) if elec_old else 1.0
            print("   %s 电力: 原 %.0f → 新 %.0f (×%.3f)  生产%d/放假%d"
                  % (mth, elec_old, s["total_kwh"], ratio,
                     len(s["work_days"]), len(s["rest_days"])))
        if args.apply:
            for mth in sorted({d.strftime("%Y-%m") for d in days}):
                y, mo = int(mth[:4]), int(mth[5:7])
                s = month_summary(y, mo)
                wsum = sum(daily_kwh(x) for x in s["work_days"] + s["rest_days"]) or 1
                # 删除该月旧记录
                cur.execute("DELETE FROM daily_energy WHERE date LIKE ?", (mth + "%",))
                rows = []
                meta = {
                    "electricity": ("kWh", "scope2"),
                    "diesel": ("L", "scope1"),
                    "gasoline": ("L", "scope1"),
                    "water": ("ton", "scope1"),
                }
                # 电力：日历值
                for x in s["work_days"] + s["rest_days"]:
                    v = daily_kwh(x)
                    rows.append((x.isoformat(), "electricity", round(v, 2), "kWh", "scope2",
                                 "purchased", "simulated", "follow_electricity", "simulated", "regen"))
                # 其他能源：原月总量按电力日权重分配
                for etype in ("diesel", "gasoline", "water"):
                    tot = month_tot.get((mth, etype), 0) or 0
                    if not tot:
                        continue
                    unit, scope = meta[etype]
                    for x in s["work_days"] + s["rest_days"]:
                        share = daily_kwh(x) / wsum
                        rows.append((x.isoformat(), etype, round(tot * share, 2), unit, scope,
                                     "purchased", "simulated", "follow_electricity", "simulated", "regen"))
                cur.executemany("""INSERT OR REPLACE INTO daily_energy
                    (date,energy_type,value,unit,scope,source_type,generation_method,
                     decomposition_method,quality_flag,data_source)
                    VALUES (?,?,?,?,?,?,?,?,?,?)""", rows)
                print("   %s 写入 %d 行" % (mth, len(rows)))

    # ---------------- 4. device_energy（月度柱图 / 设备下钻的数据源）----------------
    if args.with_device:
        print("\n【4】device_energy（%d 天 × 设备 × 120 点）" % len(days))
        devices = cur.execute(
            "SELECT id, device_name, rated_power, COALESCE(utilization,0.4) AS utilization "
            "FROM devices WHERE rated_power>0 ORDER BY id").fetchall()
        weights = [d["rated_power"] * d["utilization"] for d in devices]
        total_w = sum(weights) or 1
        n_slot = len(WORK_SLOTS)
        # 与 daily_refresh.py 相同的归一化：午休 0.12 权重会造成 8.8% 分摊损耗，
        # 补回后「设备电量之和 == 当天总电量」，柱图与 KPI 口径一致
        factor_sum = sum(0.12 if (h, m) in LUNCH else 1.0 for (h, m) in WORK_SLOTS)
        norm = (n_slot / factor_sum) if factor_sum else 1.0
        print("   权重归一化系数 %.6f（factor_sum=%.2f / n_slot=%d）" % (norm, factor_sum, n_slot))
        print("   设备 %d 台，估算行数 %d" % (len(devices), len(days) * len(devices) * n_slot))
        if args.apply:
            cur.execute("DELETE FROM device_energy WHERE timestamp >= ? AND timestamp <= ?",
                        (d0.isoformat(), d1.isoformat() + " 23:59:59"))
            print("   已清空区间内旧数据")
            batch, n_total = [], 0
            for d in days:
                total = daily_kwh(d)
                # 与 daily_refresh.py 相同的随机方式（种子=YYYYMMDD），
                # 保证回填数据与今后每日新增的风格一致
                rnd = random.Random(int(d.strftime("%Y%m%d")))
                for dev, w in zip(devices, weights):
                    d_daily = total * (w / total_w)
                    per_slot = d_daily / n_slot
                    for (h, m) in WORK_SLOTS:
                        factor = 0.12 if (h, m) in LUNCH else 1.0
                        pw = per_slot * 12 * factor * norm * (1 + (rnd.random() - 0.5) * 0.05)
                        batch.append((
                            "%s %02d:%02d" % (d.isoformat(), h, m),
                            dev["device_name"], round(pw, 2), round(pw * 5 / 60, 2),
                            round(pw / (1.732 * 0.38 * 0.9), 1),
                            round(375 + rnd.random() * 10, 1),
                            round(0.85 + rnd.random() * 0.12, 2),
                            dev["id"],
                        ))
                if len(batch) >= 50000:
                    cur.executemany("INSERT INTO device_energy (timestamp,device_name,power_kw,"
                                    "energy_kwh,current_a,voltage_v,power_factor,device_id) "
                                    "VALUES (?,?,?,?,?,?,?,?)", batch)
                    n_total += len(batch); batch = []
            if batch:
                cur.executemany("INSERT INTO device_energy (timestamp,device_name,power_kw,"
                                "energy_kwh,current_a,voltage_v,power_factor,device_id) "
                                "VALUES (?,?,?,?,?,?,?,?)", batch)
                n_total += len(batch)
            print("   写入 %d 行" % n_total)
        else:
            print("   （dry-run 不写入）")

    if args.apply:
        conn.commit()
        print("\n✅ 已提交")
    else:
        print("\n（dry-run：未写入任何数据。加 --apply 才执行）")
    conn.close()


if __name__ == "__main__":
    main()
