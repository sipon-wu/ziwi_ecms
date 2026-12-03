"""知微能碳 — 碳资产 / 组织碳管理 / 系统管理 API"""
from fastapi import APIRouter, Query, Depends
from db import get_db, ok, err
from config import ROLE_PERMISSIONS
from auth import require_perm_user, hash_password, write_op_log
from timeutil import span_bounds
from datetime import datetime, timedelta

T = datetime.now(); D1 = (T - timedelta(days=1)).strftime("%Y-%m-%d")

# ============ 碳资产 ============
asset_router = APIRouter(tags=["碳资产管理"])


@asset_router.get("/api/carbon_asset/quota")
def carbon_quota(year: int = 2026):
    conn = get_db(); c = conn.cursor()
    rows = c.execute("SELECT * FROM carbon_quotas WHERE year=? ORDER BY org_id", (year,)).fetchall()
    conn.close()
    items = []
    total_q = total_u = 0
    for r in rows:
        items.append({"org_id": r['org_id'],
                       "total_quota_ton": round(r['total_quota_ton'], 2),
                       "used_ton": round(r['used_ton'], 2),
                       "surplus_ton": round(r['total_quota_ton'] - r['used_ton'], 2)})
        total_q += r['total_quota_ton']; total_u += r['used_ton']
    return ok({"year": year, "total_quota_ton": round(total_q, 2), "total_used_ton": round(total_u, 2),
               "surplus_ton": round(total_q - total_u, 2), "details": items})


def ensure_trade_tables():
    conn = get_db(); c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS carbon_trade_prices (
        id INTEGER PRIMARY KEY AUTOINCREMENT, trade_date DATE, price REAL, volume INTEGER,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
    c.execute("""CREATE TABLE IF NOT EXISTS ccer_projects (
        id INTEGER PRIMARY KEY AUTOINCREMENT, project_name VARCHAR(200), project_type VARCHAR(100),
        status VARCHAR(50), estimated_reduction REAL, progress INTEGER,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
    c.execute("""CREATE TABLE IF NOT EXISTS carbon_trades (
        id INTEGER PRIMARY KEY AUTOINCREMENT, trade_date DATE, direction VARCHAR(10),
        quantity_ton REAL, price REAL, amount REAL, operator VARCHAR(50),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
    conn.commit(); conn.close()


@asset_router.get("/api/carbon_asset/trading")
def carbon_trading(days: int = 30):
    """碳交易行情：来源 carbon_trade_prices 表（原硬编码 7 天假数据已移除）"""
    ensure_trade_tables()
    conn = get_db(); c = conn.cursor()
    rows = c.execute("SELECT trade_date, price, volume FROM carbon_trade_prices ORDER BY trade_date DESC LIMIT ?",
                     (max(1, days),)).fetchall()
    rows = list(reversed(rows))
    trend = [{"date": str(r['trade_date']), "price": round(r['price'] or 0, 2),
              "volume": r['volume'] or 0} for r in rows]
    latest = trend[-1] if trend else {}
    prev = trend[-2] if len(trend) > 1 else latest
    change = round((latest.get("price", 0) - prev.get("price", 0)), 2) if trend else 0
    trades = c.execute("SELECT * FROM carbon_trades ORDER BY id DESC LIMIT 20").fetchall()
    conn.close()
    return ok({"current_price": latest.get("price", 0), "unit": "元/吨CO2",
               "price_date": latest.get("date", ""), "change": change,
               "trend": trend, "volume_today": latest.get("volume", 0), "volume_unit": "吨",
               "data_source": "carbon_trade_prices 表",
               "trades": [dict(t) for t in trades]})


@asset_router.post("/api/carbon_asset/trading/order")
async def create_carbon_trade(body: dict, op: dict = Depends(require_perm_user("edit_config"))):
    """提交碳配额交易（真实落库 carbon_trades，原前端仅 alert 假闭环）"""
    direction = (body.get("direction") or "").strip()
    if direction not in ("买入", "卖出"):
        return err("交易方向仅支持 买入 / 卖出")
    try:
        qty = float(body.get("quantity_ton") or 0)
    except (TypeError, ValueError):
        return err("数量格式不正确")
    if qty <= 0:
        return err("交易数量必须大于 0")
    ensure_trade_tables()
    conn = get_db(); c = conn.cursor()
    row = c.execute("SELECT trade_date, price FROM carbon_trade_prices ORDER BY trade_date DESC LIMIT 1").fetchone()
    if not row:
        conn.close(); return err("暂无碳价行情，无法成交")
    price = round(row['price'] or 0, 2)
    amount = round(qty * price, 2)
    trade_date = datetime.now().strftime("%Y-%m-%d")
    operator = op.get("real_name") or op.get("username")
    c.execute("""INSERT INTO carbon_trades (trade_date, direction, quantity_ton, price, amount, operator)
                 VALUES (?,?,?,?,?,?)""", (trade_date, direction, qty, price, amount, operator))
    tid = c.lastrowid
    conn.commit(); conn.close()
    write_op_log(op, "碳配额交易", f"carbon_trades#{tid}",
                 f"{direction} {qty}吨 @ {price}元/吨，金额 {amount}元")
    return ok({"id": tid, "direction": direction, "quantity_ton": qty, "price": price,
               "amount": amount, "trade_date": trade_date, "operator": operator,
               "message": f"{direction} {qty} 吨已成交，成交价 {price} 元/吨，金额 {amount} 元"})


@asset_router.get("/api/carbon_asset/ccer")
def ccer_management():
    """CCER 项目：来源 ccer_projects 表（原硬编码 3 条假项目已移除）"""
    ensure_trade_tables()
    conn = get_db(); c = conn.cursor()
    rows = c.execute("""SELECT project_name, project_type, status, estimated_reduction, progress
                        FROM ccer_projects ORDER BY id""").fetchall()
    conn.close()
    projects = [{"name": r['project_name'], "type": r['project_type'], "status": r['status'],
                 "estimated_reduction_ton": round(r['estimated_reduction'] or 0, 2),
                 "progress": r['progress'] or 0} for r in rows]
    total = round(sum(p["estimated_reduction_ton"] for p in projects), 2)
    certified = round(sum(p["estimated_reduction_ton"] for p in projects if p["status"] == "已核证"), 2)
    return ok({"projects": projects, "total_reduction_ton": total,
               "certified_reduction_ton": certified, "project_count": len(projects),
               "data_source": "ccer_projects 表"})


# ============ 组织碳管理 ============
org_router = APIRouter(tags=["组织碳管理"])


@org_router.get("/api/organization/tree")
def org_tree():
    conn = get_db(); c = conn.cursor()
    rows = c.execute("SELECT * FROM org_structure ORDER BY level, id").fetchall()
    conn.close()
    tree = []; cm = {}
    for r in rows:
        node = {"id": r['id'], "name": r['name'], "level": r['level'], "children": []}
        cm[r['id']] = node
        if r['parent_id'] is None:
            tree.append(node)
        elif r['parent_id'] in cm:
            cm[r['parent_id']]['children'].append(node)
    return ok({"tree": tree})


@org_router.get("/api/organization/carbon")
def org_carbon(org_id: int = 1):
    conn = get_db(); c = conn.cursor()
    row = c.execute("SELECT * FROM carbon_quotas WHERE org_id=?", (org_id,)).fetchone()
    conn.close()
    if not row:
        return err("组织不存在")
    return ok({"org_id": org_id, "year": row['year'], "total_quota_ton": row['total_quota_ton'],
               "used_ton": row['used_ton'], "per_unit_ton": round(row['used_ton'] / 365, 4)})


# ============ 系统管理 ============
sys_router = APIRouter(tags=["系统管理"])


@sys_router.get("/api/system/users")
def system_users(_: dict = Depends(require_perm_user("user_manage"))):
    conn = get_db(); c = conn.cursor()
    rows = c.execute("SELECT id, username, role, real_name, status, created_at FROM users ORDER BY id").fetchall()
    conn.close()
    return ok({"users": [dict(r) for r in rows]})


@sys_router.get("/api/system/config")
def system_config():
    conn = get_db(); c = conn.cursor()
    rows = c.execute("SELECT * FROM system_config ORDER BY id").fetchall()
    conn.close()
    return ok({"configs": [dict(r) for r in rows]})


@sys_router.get("/api/system/logs")
def system_logs(page: int = 1, page_size: int = 20, username: str = "", action: str = ""):
    """操作日志查询：支持按用户名/操作类型服务端过滤（保证过滤与分页语义一致）"""
    conn = get_db(); c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS operation_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, username VARCHAR(50), action VARCHAR(50),
        target VARCHAR(200), details TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
    where = "WHERE 1=1"; params = []
    if username:
        where += " AND username=?"; params.append(username)
    if action:
        where += " AND action=?"; params.append(action)
    total = c.execute(f"SELECT COUNT(*) FROM operation_logs {where}", params).fetchone()[0]
    rows = c.execute(f"SELECT * FROM operation_logs {where} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                     params + [page_size, (page - 1) * page_size]).fetchall()
    # 可选筛选项（用户名 / 操作类型），供前端下拉使用，避免前端本地过滤破坏分页
    usernames = [r[0] for r in c.execute("SELECT DISTINCT username FROM operation_logs ORDER BY username") if r[0]]
    actions = [r[0] for r in c.execute("SELECT DISTINCT action FROM operation_logs ORDER BY action") if r[0]]
    conn.close()
    return ok({"total": total, "page": page, "page_size": page_size,
               "usernames": usernames, "actions": actions,
               "items": [dict(r) for r in rows]})


@sys_router.get("/api/system/datasource")
@sys_router.get("/api/system/datasource/list")
def system_datasource():
    conn = get_db(); c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS data_sources (id INTEGER PRIMARY KEY AUTOINCREMENT, source_name VARCHAR(100), source_type VARCHAR(50), config TEXT, status VARCHAR(20) DEFAULT 'active', last_data_at TIMESTAMP, remark TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
    rows = c.execute("SELECT * FROM data_sources ORDER BY id").fetchall()
    if not rows:
        # 插入演示数据
        demo = [('本地Excel导入','excel','{"path":"import_data/"}','active','手动上传Excel文件'),
                ('生产系统API','http','{"url":"http://mes/api/energy"}','active','自动从MES系统同步'),
                ('手工录入','manual','{}','active','临时手工录入数据')]
        for n, t, cg, s, r in demo:
            c.execute("INSERT INTO data_sources (source_name, source_type, config, status, remark) VALUES (?,?,?,?,?)", (n, t, cg, s, r))
        conn.commit()
        rows = c.execute("SELECT * FROM data_sources ORDER BY id").fetchall()
    conn.close()
    return ok({"sources": [dict(r) for r in rows]})


@sys_router.get("/api/system/peak_valley")
def peak_valley(date: str = Query(default=D1)):
    conn = get_db(); c = conn.cursor()
    rows = c.execute("""SELECT substr(timestamp,12,2) as h, AVG(total_active_power_kw) as avg,
        MAX(total_active_power_kw) as mx, MIN(total_active_power_kw) as mn
        FROM energy_records WHERE timestamp>=? AND timestamp<? GROUP BY h ORDER BY h""",
                     span_bounds(date, date)).fetchall()
    conn.close()
    hrs = [{"hour": f"{r['h']}:00", "avg_kw": round(r['avg'], 2), "max_kw": round(r['mx'], 2), "min_kw": round(r['mn'], 2)} for r in rows]
    peak = max(hrs, key=lambda x: x['avg_kw']) if hrs else {}
    valley = min(hrs, key=lambda x: x['avg_kw']) if hrs else {}
    return ok({"date": date, "hours": hrs, "peak": peak, "valley": valley})


# ============ 用户管理（真实 CRUD，仅超管 user_manage） ============
def ensure_role_permissions():
    conn = get_db(); c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS role_permissions (
        role VARCHAR(20), perm VARCHAR(30), PRIMARY KEY(role, perm))""")
    if c.execute("SELECT COUNT(*) FROM role_permissions").fetchone()[0] == 0:
        for role, perms in ROLE_PERMISSIONS.items():
            for p in perms:
                c.execute("INSERT INTO role_permissions (role, perm) VALUES (?,?)", (role, p))
    conn.commit(); conn.close()


ensure_role_permissions()


@sys_router.post("/api/system/users")
async def create_user(body: dict, op: dict = Depends(require_perm_user("user_manage"))):
    username = (body.get("username") or "").strip()
    password = body.get("password") or ""
    role = body.get("role", "guest")
    real_name = (body.get("real_name") or "").strip()
    if not username or not password:
        return err("用户名和密码不能为空")
    if role not in ROLE_PERMISSIONS:
        return err("非法角色")
    conn = get_db(); c = conn.cursor()
    if c.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone():
        conn.close(); return err("用户名已存在")
    c.execute("INSERT INTO users (username, password_hash, role, real_name) VALUES (?,?,?,?)",
              (username, hash_password(password), role, real_name))
    uid = c.lastrowid; conn.commit(); conn.close()
    write_op_log(op, "新增用户", f"users#{uid}", f"用户名={username} 角色={role} 姓名={real_name}")
    return ok({"id": uid, "message": "用户已创建"})


@sys_router.put("/api/system/users/{uid}")
async def update_user(uid: int, body: dict, op: dict = Depends(require_perm_user("user_manage"))):
    conn = get_db(); c = conn.cursor()
    old = c.execute("SELECT username, role, real_name FROM users WHERE id=?", (uid,)).fetchone()
    if not old:
        conn.close(); return err("用户不存在")
    sets, vals, changed = [], [], []
    if "role" in body and body["role"] in ROLE_PERMISSIONS:
        sets.append("role=?"); vals.append(body["role"])
        changed.append(f"角色 {old['role']}→{body['role']}")
    if body.get("real_name"):
        sets.append("real_name=?"); vals.append(body["real_name"])
        changed.append(f"姓名 {old['real_name']}→{body['real_name']}")
    if body.get("password"):
        sets.append("password_hash=?"); vals.append(hash_password(body["password"]))
        changed.append("重置密码")
    if sets:
        c.execute(f"UPDATE users SET {','.join(sets)} WHERE id=?", vals + [uid])
        conn.commit()
    conn.close()
    if changed:
        write_op_log(op, "修改用户", f"users#{uid}({old['username']})", "；".join(changed))
    return ok({"updated": 1})


@sys_router.delete("/api/system/users/{uid}")
async def delete_user(uid: int, op: dict = Depends(require_perm_user("user_manage"))):
    conn = get_db(); c = conn.cursor()
    row = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not row:
        conn.close(); return err("用户不存在")
    if row["role"] == "super_admin":
        cnt = c.execute("SELECT COUNT(*) FROM users WHERE role='super_admin'").fetchone()[0]
        if cnt <= 1:
            conn.close(); return err("至少保留一个超级管理员")
    c.execute("DELETE FROM users WHERE id=?", (uid,))
    conn.commit(); conn.close()
    write_op_log(op, "删除用户", f"users#{uid}({row['username']})", f"角色={row['role']}")
    return ok({"message": "已删除"})


# ============ 系统配置写（仅超管 system_config） ============
@sys_router.put("/api/system/config")
async def update_config(body: dict, op: dict = Depends(require_perm_user("system_config"))):
    items = body if isinstance(body, list) else [body]
    conn = get_db(); c = conn.cursor()
    changed = []
    for it in items:
        k = it.get("config_key"); v = it.get("config_value")
        if k:
            old = c.execute("SELECT config_value FROM system_config WHERE config_key=?", (k,)).fetchone()
            if old is None or str(old[0]) != str(v):
                changed.append(f"{k}: {old[0] if old else '(新增)'}→{v}")
            c.execute("UPDATE system_config SET config_value=? WHERE config_key=?", (v, k))
    conn.commit(); conn.close()
    if changed:
        write_op_log(op, "修改系统配置", "system_config", "；".join(changed)[:900])
    return ok({"message": "已保存"})


# ============ 通知配置（真实持久化，原前端仅存 localStorage） ============
NOTIFY_KEYS = {
    "notify_smtp_host": "", "notify_smtp_port": "465", "notify_smtp_from": "",
    "notify_smtp_pwd": "", "notify_wecom_webhook": "", "notify_wecom_at": "",
    "notify_rule_warning": "email", "notify_rule_warning_timeout": "30",
    "notify_rule_error": "both",
}


def ensure_notify_config():
    conn = get_db(); c = conn.cursor()
    for k, v in NOTIFY_KEYS.items():
        if not c.execute("SELECT id FROM system_config WHERE config_key=?", (k,)).fetchone():
            c.execute("INSERT INTO system_config (config_key, config_value, description) VALUES (?,?,?)",
                      (k, v, "通知配置"))
    conn.commit(); conn.close()


@sys_router.get("/api/system/notify_config")
def get_notify_config():
    """读取通知配置（落库 system_config，跨浏览器/跨账号一致）"""
    ensure_notify_config()
    conn = get_db(); c = conn.cursor()
    rows = c.execute("SELECT config_key, config_value FROM system_config WHERE config_key LIKE 'notify_%'").fetchall()
    conn.close()
    d = {r['config_key']: r['config_value'] for r in rows}
    return ok({
        "smtp": {"host": d.get("notify_smtp_host", ""), "port": d.get("notify_smtp_port", "465"),
                 "from": d.get("notify_smtp_from", ""),
                 "pwd_set": bool(d.get("notify_smtp_pwd"))},
        "wecom": {"webhook": d.get("notify_wecom_webhook", ""), "at": d.get("notify_wecom_at", "")},
        "rules": {"warning": d.get("notify_rule_warning", "email"),
                  "warningTimeout": d.get("notify_rule_warning_timeout", "30"),
                  "error": d.get("notify_rule_error", "both")},
    })


@sys_router.put("/api/system/notify_config")
async def save_notify_config(body: dict, op: dict = Depends(require_perm_user("system_config"))):
    """保存通知配置。密码留空表示不修改，避免前端回显空值把已存密码清掉。"""
    ensure_notify_config()
    smtp = body.get("smtp") or {}
    wecom = body.get("wecom") or {}
    rules = body.get("rules") or {}
    updates = {
        "notify_smtp_host": smtp.get("host", ""),
        "notify_smtp_port": str(smtp.get("port", "465")),
        "notify_smtp_from": smtp.get("from", ""),
        "notify_wecom_webhook": wecom.get("webhook", ""),
        "notify_wecom_at": wecom.get("at", ""),
        "notify_rule_warning": rules.get("warning", "email"),
        "notify_rule_warning_timeout": str(rules.get("warningTimeout", "30")),
        "notify_rule_error": rules.get("error", "both"),
    }
    if smtp.get("pwd"):
        updates["notify_smtp_pwd"] = smtp["pwd"]
    conn = get_db(); c = conn.cursor()
    for k, v in updates.items():
        c.execute("UPDATE system_config SET config_value=? WHERE config_key=?", (str(v), k))
    conn.commit(); conn.close()
    write_op_log(op, "修改通知配置", "system_config",
                 f"SMTP={updates['notify_smtp_host']}:{updates['notify_smtp_port']} "
                 f"企微Webhook={'已配置' if updates['notify_wecom_webhook'] else '未配置'} "
                 f"warning={updates['notify_rule_warning']}/{updates['notify_rule_warning_timeout']}分钟 "
                 f"error={updates['notify_rule_error']}")
    return ok({"message": "通知配置已保存"})


# ============ 角色权限管理（真实 CRUD，仅超管 user_manage） ============
@sys_router.get("/api/system/role_permissions")
def get_role_perms(_: dict = Depends(require_perm_user("user_manage"))):
    conn = get_db(); c = conn.cursor()
    rows = c.execute("SELECT role, perm FROM role_permissions").fetchall()
    conn.close()
    d = {}
    for r in rows:
        d.setdefault(r["role"], []).append(r["perm"])
    return ok({"role_permissions": d})


@sys_router.put("/api/system/role_permissions")
async def set_role_perms(body: dict, op: dict = Depends(require_perm_user("user_manage"))):
    role = body.get("role")
    perms = body.get("perms", [])
    if role not in ROLE_PERMISSIONS:
        return err("非法角色")
    allowed = {"view_data", "edit_config", "export_report", "user_manage", "audit", "system_config"}
    conn = get_db(); c = conn.cursor()
    before = sorted(r[0] for r in c.execute("SELECT perm FROM role_permissions WHERE role=?", (role,)))
    c.execute("DELETE FROM role_permissions WHERE role=?", (role,))
    saved = []
    for p in perms:
        if p in allowed:
            c.execute("INSERT INTO role_permissions (role, perm) VALUES (?,?)", (role, p))
            saved.append(p)
    conn.commit(); conn.close()
    write_op_log(op, "修改角色权限", f"role={role}",
                 f"{','.join(before) or '(空)'} → {','.join(sorted(saved)) or '(空)'}")
    return ok({"message": "已保存"})
