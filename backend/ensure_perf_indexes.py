"""为既有实例补齐性能索引（幂等，默认 dry-run）

背景：2026-10-21 全站性能排查发现「数据质量校验」页耗时 11 秒，根因是
`SELECT device_id, MAX(power_kw), AVG(power_kw), COUNT(*), SUM(energy_kwh)
 FROM device_energy GROUP BY device_id` 对百万行大表做全表扫描 + 回表。
补一个覆盖索引即可纯索引扫描，免回表。

用法（在实例后端目录执行）：
    python3 ensure_perf_indexes.py           # dry-run，只报告缺哪些索引
    python3 ensure_perf_indexes.py --apply   # 实际创建（百万行约需 10~40 秒）

2026-10-23 补充：`idx_device_ts_kwh(timestamp, energy_kwh)` 把 energy_kwh 装进索引，
按时间区间 `SUM(energy_kwh)` 可纯索引扫描（实测单月聚合 151ms → 27ms）。
它已覆盖 `idx_device_ts(timestamp)` 的前缀，故后者列入 SUPERSEDED 自动清理——
窄索引留着只会白白增加写入开销和磁盘占用。

新实例无需执行：`schema/tenant_base.sql` 已包含这些索引。
"""
import sys
import time

from db import get_db

# (索引名, 表名, 列定义, 说明)
PERF_INDEXES = [
    ("idx_de_dev_pw_kwh", "device_energy", "device_id, power_kw, energy_kwh",
     "覆盖索引：device/energy_check 全历史逐设备聚合免回表"),
    ("idx_device_ts_kwh", "device_energy", "timestamp, energy_kwh",
     "覆盖索引：按时间区间 SUM(energy_kwh) 免回表"),
]

# (冗余索引名, 表名, 已被哪个索引覆盖) —— 仅在覆盖者已存在时才删
SUPERSEDED_INDEXES = [
    ("idx_device_ts", "device_energy", "idx_device_ts_kwh"),
]


def main():
    apply = "--apply" in sys.argv
    conn = get_db()
    c = conn.cursor()
    existing = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    todo = []
    for name, table, cols, desc in PERF_INDEXES:
        if table not in tables:
            print(f"[skip] 表 {table} 不存在")
            continue
        if name in existing:
            print(f"[ok]   {name} 已存在")
            continue
        print(f"[miss] {name} ON {table}({cols}) — {desc}")
        todo.append((name, table, cols))

    # 冗余索引：只有覆盖者已存在（或本轮将创建）才可删
    will_exist = existing | {n for n, *_ in todo}
    drop = []
    for name, table, covered_by in SUPERSEDED_INDEXES:
        if table not in tables or name not in existing:
            continue
        if covered_by not in will_exist:
            print(f"[keep] {name} 暂不能删：覆盖者 {covered_by} 尚不存在")
            continue
        print(f"[redundant] {name} ON {table} — 已被 {covered_by} 覆盖，可删")
        drop.append(name)

    if not todo and not drop:
        print("无需变更。")
        conn.close()
        return

    if not apply:
        print(f"\n共 {len(todo)} 个索引待创建、{len(drop)} 个冗余索引待删除。加 --apply 执行。")
        conn.close()
        return

    for name, table, cols in todo:
        t0 = time.time()
        try:
            c.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table}({cols})")
            conn.commit()
            n = c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            print(f"[done] {name} 创建完成（{n} 行，{time.time() - t0:.1f}s）")
        except Exception as e:
            print(f"[fail] {name}: {e}")
    for name in drop:
        try:
            c.execute(f"DROP INDEX IF EXISTS {name}")
            conn.commit()
            print(f"[drop] {name} 已删除（冗余，已由覆盖索引替代）")
        except Exception as e:
            print(f"[fail] drop {name}: {e}")
    conn.close()


if __name__ == "__main__":
    main()
