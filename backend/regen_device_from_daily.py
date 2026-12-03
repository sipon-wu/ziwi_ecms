# -*- coding: utf-8 -*-
"""regen_device_from_daily.py — 以日汇总表为准，重建设备明细（demo 专用修复）

背景（2026-10-21）：
    demo 的 device_energy 与 daily_energy 严重不一致：
      1-8 月 device 合计 = daily 的 91%      ← 旧版午休分摊损失（Σfactor=109.44/120）
      9 月   device 合计 = daily 的 199.3%   ← 明细被重复写入
      10 月  device 合计 = daily 的 123.1%   ← 同上
    ⇒ 用能概况的「年度柱图」（读 daily_energy）与「点月份看设备」
      （读 device_energy）对不上，最大差 2 倍。

做法：
    以 daily_energy 的 electricity 为「当日应分摊总量」，按
    设备权重(rated_power × utilization) × 时段形状(8:00-17:00, 午休 0.12)
    重新分摊并写入，分摊后**归一化**，保证「各设备各时段之和 == 当日总量」。

    只处理 energy_records 与 daily_energy 都有数据的日期，
    未来日期（如 10-22 之后）不生成，避免明细跑在总表前面。

用法：
    python3 regen_device_from_daily.py --db /var/www/demo/ecms-backend/energy_data.db --dry-run
    python3 regen_device_from_daily.py --db /var/www/demo/ecms-backend/energy_data.db --apply
"""
import argparse, os, random, sqlite3, sys, time
from datetime import datetime, timedelta

WORK_SLOTS = [(h, m) for h in range(8, 18) for m in range(0, 60, 5)]
LUNCH = {(12, m) for m in range(0, 60, 5)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--start", help="起始日 YYYY-MM-DD（含），缺省=全部交集日期")
    ap.add_argument("--end", help="结束日 YYYY-MM-DD（含），缺省=全部交集日期")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    if not os.path.exists(args.db):
        print("库不存在:", args.db); sys.exit(2)

    conn = sqlite3.connect(args.db, timeout=300)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    devices = cur.execute(
        "SELECT id, device_name, rated_power, COALESCE(utilization,0.4) AS utilization "
        "FROM devices WHERE rated_power>0 ORDER BY id").fetchall()
    if not devices:
        print("没有 rated_power>0 的设备"); sys.exit(2)
    weights = [d["rated_power"] * d["utilization"] for d in devices]
    total_w = sum(weights) or 1
    n_slot = len(WORK_SLOTS)
    factor_sum = sum(0.12 if (h, m) in LUNCH else 1.0 for (h, m) in WORK_SLOTS)
    norm = n_slot / factor_sum

    # 交集日期：energy_records 有数据 且 daily_energy 有电力值
    # 支持 --start/--end 限定区间（单日修复不必重写全量 40 万行）
    rows = cur.execute("""
        SELECT e.d AS d, d.value AS target
        FROM (SELECT DISTINCT date(timestamp) AS d FROM energy_records) e
        JOIN daily_energy d ON d.date = e.d AND d.energy_type = 'electricity'
        WHERE e.d IS NOT NULL
          AND (? IS NULL OR e.d >= ?)
          AND (? IS NULL OR e.d <= ?)
        ORDER BY e.d""", (args.start, args.start, args.end, args.end)).fetchall()

    print("设备 %d 台 ｜ 归一化系数 %.6f ｜ 待处理 %d 天" % (len(devices), norm, len(rows)))
    print("预计写入 %d 行" % (len(rows) * len(devices) * n_slot))

    # 现状对比（抽样）
    print("\n%-12s %12s %12s %8s" % ("日期", "daily目标", "现device", "比值"))
    for r in rows[:5] + rows[-5:]:
        cur2 = conn.cursor()
        b = cur2.execute("SELECT SUM(energy_kwh) FROM device_energy WHERE timestamp LIKE ?",
                         (r["d"] + '%',)).fetchone()[0] or 0
        print("%-12s %12.1f %12.1f %7.1f%%" % (r["d"], r["target"], b, (b / r["target"] * 100) if r["target"] else 0))

    if not args.apply:
        print("\n（dry-run 未写入。加 --apply 执行）")
        conn.close(); return

    t0 = time.time()
    print("\n[1] 清空区间内旧明细")
    # 左闭右开 + 纯日期（不用 '23:59:59'）：
    # device_energy.timestamp 存 'YYYY-MM-DD HH:MM'（16 位），'... 00:00' 比 '... 00:00:00' 短 ⇒ 更小，
    # 旧写法 `>= d + ' 00:00:00'` 会把当天 00:00 那一批漏在外面，日积月累形成重复明细
    # （demo 2026-10-22 实测 45,696 行 = 3.4 天量）。上界取次日纯日期，天然包含当天 23:55。
    end_next = (datetime.strptime(rows[-1]["d"], "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    cur.execute("DELETE FROM device_energy WHERE timestamp >= ? AND timestamp < ?",
                (rows[0]["d"], end_next))
    deleted = cur.rowcount
    conn.commit()
    print("    已清空 %d 行（%.1fs）" % (deleted, time.time() - t0))

    print("[2] 重新分摊写入")
    batch, n = [], 0
    for r in rows:
        d = r["d"]; target = float(r["target"] or 0)
        rnd = random.Random(int(d.replace('-', '')))
        for dev, w in zip(devices, weights):
            d_daily = target * (w / total_w)
            per_slot = d_daily / n_slot
            for (h, m) in WORK_SLOTS:
                factor = 0.12 if (h, m) in LUNCH else 1.0
                pw = per_slot * 12 * factor * norm * (1 + (rnd.random() - 0.5) * 0.05)
                batch.append((
                    "%s %02d:%02d" % (d, h, m),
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
            n += len(batch); batch = []
    if batch:
        cur.executemany("INSERT INTO device_energy (timestamp,device_name,power_kw,"
                        "energy_kwh,current_a,voltage_v,power_factor,device_id) "
                        "VALUES (?,?,?,?,?,?,?,?)", batch)
        n += len(batch)
    conn.commit()
    print("    写入 %d 行，耗时 %.1fs" % (n, time.time() - t0))

    print("[3] 校验（抽样）")
    for r in rows[:3] + rows[-3:]:
        b = cur.execute("SELECT SUM(energy_kwh) FROM device_energy WHERE timestamp LIKE ?",
                        (r["d"] + '%',)).fetchone()[0] or 0
        print("    %s 目标 %10.1f 实际 %10.1f  比值 %6.1f%%"
              % (r["d"], r["target"], b, b / r["target"] * 100 if r["target"] else 0))
    print("    integrity:", cur.execute("PRAGMA integrity_check").fetchone()[0])
    print("    总行数:", cur.execute("SELECT COUNT(*) FROM device_energy").fetchone()[0])
    conn.close()


if __name__ == "__main__":
    main()
