#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""初始化一个 ECMS 租户的空库。

做什么
------
  1. 执行 schema/tenant_base.sql —— 建全部业务表与索引（基线来自 DNA 生产库）
  2. 写入品牌 6 键（system_config）—— 代码不提供默认值，必须显式插入
  3. 写入 system_config 基础运行参数
  4. 写入 emission_factors 6 条（值取自 defaults.py，与代码常量保持一致）
  5. 创建一个强口令管理员账号

不做什么
--------
  ❌ 不灌任何业务数据（设备 / 产量 / 能耗 / 告警 / 碳审计 / 操作日志 全部 0 起点）
  ❌ 不复制其他实例的库
  ❌ 不触碰已有实例

三层数据模型：主数据必须真实（等客户给）/ 时序模拟必须打标 / 业务产物必须真人产生。

用法
----
    python init_tenant_db.py --tenant xgn                  # dry-run，只打印计划
    python init_tenant_db.py --tenant xgn --apply          # 真建库
    python init_tenant_db.py --tenant xgn --apply --db /path/to/x.db --admin-pass 'xxx'
"""
import argparse
import os
import secrets
import sqlite3
import string
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SCHEMA = os.path.join(BASE_DIR, 'schema', 'tenant_base.sql')

# 基础运行参数（与 energy_simulator 的历史默认值保持一致）
BASE_CONFIGS = [
    ('peak_start', '08:00', '峰时开始'),
    ('peak_end', '20:00', '峰时结束'),
    ('carbon_budget_monthly', '180', '月度碳预算 吨'),
    ('refresh_interval', '10', '实时刷新间隔 秒'),
    ('page_size', '20', '默认分页大小'),
    ('alarm_retention_days', '90', '告警保留天数'),
]

# 落库的排放因子（factor_type 用中文名，与既有实例一致）
FACTOR_ROWS = [
    ('电力排放因子', 'electricity'),
    ('天然气排放因子', 'natural_gas'),
    ('蒸汽排放因子', 'steam'),
    ('柴油排放因子', 'diesel'),
    ('汽油排放因子', 'gasoline'),
    ('煤炭排放因子', 'coal'),
]


def load_tenant(code):
    import yaml
    path = os.path.join(BASE_DIR, '..', 'tenants', code, 'tenant.yaml')
    path = os.path.normpath(path)
    if not os.path.exists(path):
        sys.exit(f'!! 租户配置不存在: {path}')
    with open(path, encoding='utf-8') as f:
        cfg = yaml.safe_load(f) or {}
    d = cfg.get('deploy') or {}
    return cfg, (d.get('db_path') or os.path.join(BASE_DIR, 'energy_data.db')), cfg.get('brand') or {}


def gen_password(n=16):
    alphabet = string.ascii_letters + string.digits + '!@#$%'
    while True:
        p = ''.join(secrets.choice(alphabet) for _ in range(n))
        if (any(c.islower() for c in p) and any(c.isupper() for c in p)
                and any(c.isdigit() for c in p)):
            return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--tenant', required=True, help='租户代号')
    ap.add_argument('--db', default=None, help='目标库路径（默认取 tenant.yaml 的 db_path）')
    ap.add_argument('--apply', action='store_true', help='真正建库；不加则只打印计划')
    ap.add_argument('--admin-user', default='admin')
    ap.add_argument('--admin-pass', default=None, help='为空则随机生成 16 位强口令')
    ap.add_argument('--admin-name', default=None)
    args = ap.parse_args()

    cfg, db_path, brand = load_tenant(args.tenant)
    db_path = args.db or db_path
    t = cfg.get('tenant') or {}

    if not os.path.exists(SCHEMA):
        sys.exit(f'!! schema 文件不存在: {SCHEMA}')

    print('=' * 66)
    print(f'租户    : {t.get("code")}  {t.get("name_cn", "")}')
    print(f'tenant_id: {t.get("tenant_id")}')
    print(f'目标库  : {db_path}')
    print(f'schema  : {SCHEMA}  ({os.path.getsize(SCHEMA) / 1024:.1f} KB)')
    print(f'模式    : {"APPLY" if args.apply else "DRY-RUN（不写库）"}')
    print('=' * 66)

    brand_keys = ['app_title', 'app_sidebar_title', 'app_logo',
                  'app_footer_logo', 'app_copyright_owner', 'app_icp']
    miss = [k for k in brand_keys if not brand.get(k)]
    if miss:
        sys.exit(f'!! tenant.yaml 的 brand 段缺少: {", ".join(miss)}')

    print('\n品牌 6 键：')
    for k in brand_keys:
        print(f'   {k:22s} = {brand[k]}')

    print('\n基础参数：')
    for k, v, _ in BASE_CONFIGS:
        print(f'   {k:22s} = {v}')

    print('\n排放因子（来自 defaults.py）：')
    from defaults import ENERGY_FACTOR
    for zh, key in FACTOR_ROWS:
        print(f'   {zh:12s} = {ENERGY_FACTOR[key]}')

    admin_pass = args.admin_pass or gen_password()
    admin_name = args.admin_name or t.get('name_cn', '')

    if not args.apply:
        print('\nDRY-RUN 结束：未创建任何文件。确认后加 --apply。')
        return 0

    if os.path.exists(db_path):
        sys.exit(f'!! 目标库已存在，拒绝覆盖: {db_path}')

    os.makedirs(os.path.dirname(db_path) or '.', exist_ok=True)

    conn = sqlite3.connect(db_path)
    c = conn.cursor()
    c.execute('PRAGMA journal_mode=WAL')

    # 1) schema
    with open(SCHEMA, encoding='utf-8') as f:
        c.executescript(f.read())
    tabs = [r[0] for r in c.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    print(f'\n[1/5] schema 执行完成，建表 {len(tabs)} 张')

    # 2) 品牌键
    for k in brand_keys:
        c.execute('INSERT OR REPLACE INTO system_config (config_key,config_value,description) VALUES (?,?,?)',
                  (k, str(brand[k]), f'品牌配置（由 tenant.yaml 注入）'))
    print(f'[2/5] 品牌 {len(brand_keys)} 键已写入')

    # 3) 基础参数
    for k, v, desc in BASE_CONFIGS:
        c.execute('INSERT OR IGNORE INTO system_config (config_key,config_value,description) VALUES (?,?,?)',
                  (k, v, desc))
    c.execute('INSERT OR REPLACE INTO system_config (config_key,config_value,description) VALUES (?,?,?)',
              ('emission_factor', str(ENERGY_FACTOR['electricity']), '电网排放因子 kgCO2/kWh'))
    print(f'[3/5] 基础参数 {len(BASE_CONFIGS) + 1} 项已写入')

    # 4) 排放因子
    c.execute('DELETE FROM emission_factors')
    for zh, key in FACTOR_ROWS:
        c.execute('INSERT INTO emission_factors (factor_type,value,effective_year) VALUES (?,?,?)',
                  (zh, ENERGY_FACTOR[key], 2026))
    print(f'[4/5] 排放因子 {len(FACTOR_ROWS)} 条已写入')

    # 5) 管理员
    from auth import hash_password
    c.execute('INSERT INTO users (username, password_hash, role, real_name) VALUES (?,?,?,?)',
              (args.admin_user, hash_password(admin_pass), 'admin', admin_name))
    print(f'[5/5] 管理员已创建: {args.admin_user}')

    conn.commit()

    # 收尾：确认业务表是 0 起点
    print('\n业务表起点核对（应全部为 0）：')
    for tb in ('devices', 'energy_records', 'device_energy', 'production_data', 'daily_energy',
               'alarms', 'operation_logs', 'carbon_audit', 'carbon_trades', 'import_logs',
               'suppliers', 'supplier_carbon_data'):
        n = c.execute(f'SELECT COUNT(*) FROM {tb}').fetchone()[0]
        flag = 'OK ' if n == 0 else '!! '
        print(f'   {flag}{tb:22s} {n}')
    conn.close()

    print('\n' + '=' * 66)
    print('初始化完成')
    print(f'  库路径  : {db_path}')
    print(f'  表数量  : {len(tabs)}')
    print(f'  管理员  : {args.admin_user}')
    print(f'  口令    : {admin_pass}')
    print('  ⚠️ 口令仅此一次显示，请立即保存到口令清单')
    print('=' * 66)
    return 0


if __name__ == '__main__':
    sys.exit(main())
