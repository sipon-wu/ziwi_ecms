"""知微能碳 — 数据监控 API"""
from datetime import datetime
from fastapi import APIRouter, Query, Depends
from db import get_db, ok, err
from auth import require_perm_user, write_op_log

router = APIRouter(tags=["数据监控"])

# 报警规则支持的比较运算符与指标（前端下拉与后端校验共用同一份枚举，避免枚举错配）
OPERATORS = {"gt": ">", "lt": "<", "gte": ">=", "lte": "<=", "eq": "="}
# 指标名 → device_energy 列名（同时兼容中文与英文列名写法）
METRICS = {
    "功率": "power_kw", "power_kw": "power_kw", "有功功率": "power_kw",
    "电流": "current_a", "current_a": "current_a",
    "电压": "voltage_v", "voltage_v": "voltage_v",
    "功率因数": "power_factor", "power_factor": "power_factor",
}
LEVELS = {"info", "warning", "error"}


@router.get("/api/monitoring/current")
def monitoring_current(view: str = "groups"):
    """实时数据监控
       view=groups: 按工作中心聚合设备组功率
       view=devices: 按单个设备显示
    """
    _auto_evaluate_rules()
    conn = get_db(); c = conn.cursor()
    latest = c.execute("SELECT MAX(timestamp) FROM energy_records").fetchone()[0]
    rec = c.execute("SELECT * FROM energy_records WHERE timestamp=? LIMIT 1", (latest,)).fetchone()
    if not rec:
        conn.close()
        return ok({"timestamp": latest, "total_active_power_kw": 0, "devices": [], "view": view})

    # 设备数据使用 device_energy 的最新时间
    de_latest = c.execute("SELECT MAX(timestamp) FROM device_energy").fetchone()[0] or latest

    if view == "groups":
        # 按 device_id 分组，避免同名设备(如"工业风扇"x24台)被串味合并；rated_power 取该设备真实值
        rows = c.execute("""SELECT de.device_id as device_id, de.device_name as name, d.rated_power as rated_power,
            SUM(de.power_kw) as total_pw, AVG(de.power_kw) as avg_pw,
            AVG(de.power_factor) as avg_pf, SUM(de.current_a) as total_a
            FROM device_energy de
            LEFT JOIN devices d ON d.id = de.device_id
            WHERE de.timestamp=? GROUP BY de.device_id ORDER BY total_pw DESC""",
                         (de_latest,)).fetchall()
        devices = [{"device_id": r['device_id'], "name": r['name'], "active_power_kw": round(r['total_pw'], 2),
                     "rated_power_kw": r['rated_power'] or 0,
                     "current_a": round(r['total_a'], 1),
                     "voltage_v": 380, "power_factor": round(r['avg_pf'], 3) if r['avg_pf'] else 0.92} for r in rows]
    else:
        rows = c.execute("SELECT * FROM device_energy WHERE timestamp=? ORDER BY power_kw DESC",
                         (de_latest,)).fetchall()
        devices = [{"name": d['device_name'], "active_power_kw": d['power_kw'],
                     "current_a": d['current_a'], "voltage_v": d['voltage_v'],
                     "power_factor": d['power_factor']} for d in rows]

    conn.close()
    # 总功率 = 设备表格各行有功功率之和，保证「当前总功率」卡片与下方设备列表一致
    total_kw = round(sum(d["active_power_kw"] for d in devices), 2) if devices else (rec['total_active_power_kw'] or 0)
    return ok({
        "timestamp": latest,
        "total_active_power_kw": total_kw,
        "power_factor": rec['power_factor'],
        "view": view,
        "devices": devices
    })

@router.get("/api/monitoring/alarms")
def monitoring_alarms(status: str = "active", device_group: str = "", meter_name: str = "",
                      page: int = 1, page_size: int = 20):
    conn = get_db(); c = conn.cursor()
    where = "WHERE 1=1"
    params = []
    if status != "all":
        where += " AND status=?"
        params.append(status)
    if device_group:
        where += " AND device_group=?"
        params.append(device_group)
    if meter_name:
        where += " AND meter_name=?"
        params.append(meter_name)
    total = c.execute(f"SELECT COUNT(*) FROM alarms {where}", params).fetchone()[0]
    rows = c.execute(f"SELECT * FROM alarms {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                     params + [page_size, (page - 1) * page_size]).fetchall()
    conn.close()
    return ok({"total": total, "page": page, "items": [dict(r) for r in rows]})


@router.get("/api/monitoring/alarm_rules")
def get_alarm_rules():
    conn = get_db(); c = conn.cursor()
    rows = c.execute("SELECT * FROM alarm_rules ORDER BY id").fetchall()
    conn.close()
    return ok({"rules": [dict(r) for r in rows]})


@router.get("/api/monitoring/alarm_rules/options")
def alarm_rule_options():
    """新增报警规则时的可选项：真实存在数据的监测目标 + 受支持的指标/运算符/等级。

    目标分两类：部门（work_centers，按部门所有设备聚合评估）与设备（devices.device_name，逐台评估）。
    只暴露 device_energy 中真实有数据的目标，避免新建的规则永远命中不到数据。
    """
    conn = get_db(); c = conn.cursor()
    depts = [r[0] for r in c.execute("""SELECT DISTINCT wc.name FROM work_centers wc
        JOIN devices d ON d.work_center_id = wc.id
        JOIN device_energy de ON de.device_id = d.id
        WHERE wc.code LIKE 'WC-DEPT%' ORDER BY wc.name""")]
    devs = [r[0] for r in c.execute("""SELECT DISTINCT d.device_name FROM devices d
        JOIN device_energy de ON de.device_id = d.id ORDER BY d.device_name""")]
    conn.close()
    return ok({"departments": depts, "devices": devs,
               "metrics": ["功率", "电流", "电压", "功率因数"],
               "operators": [{"value": k, "label": v} for k, v in OPERATORS.items()],
               "levels": [{"value": "warning", "label": "警告"}, {"value": "error", "label": "严重"},
                          {"value": "info", "label": "提示"}]})


@router.post("/api/monitoring/alarm_rules")
async def add_alarm_rule(body: dict, op: dict = Depends(require_perm_user("edit_config"))):
    target = (body.get('device_group') or body.get('target') or '').strip()
    metric = (body.get('metric') or '').strip()
    operator = (body.get('operator') or 'gt').strip()
    level = (body.get('level') or 'warning').strip()
    message = (body.get('message') or body.get('name') or '').strip()
    if not target:
        return err("监测目标（部门/设备）不能为空")
    if metric not in METRICS:
        return err(f"不支持的指标：{metric}，支持：{'、'.join(sorted(set(k for k in METRICS if not k.isascii())))}")
    if operator not in OPERATORS:
        return err(f"不支持的比较条件：{operator}，支持：{'/'.join(OPERATORS)}")
    if level not in LEVELS:
        return err(f"不支持的报警等级：{level}，支持：{'/'.join(sorted(LEVELS))}")
    try:
        threshold = float(body.get('threshold'))
    except (TypeError, ValueError):
        return err("阈值必须是数值")
    if not message:
        message = f"{target} {metric}{OPERATORS[operator]}{threshold}"
    conn = get_db(); c = conn.cursor()
    c.execute("INSERT INTO alarm_rules (device_group,metric,threshold,operator,level,message,enabled) VALUES (?,?,?,?,?,?,1)",
              (target, metric, threshold, operator, level, message))
    conn.commit()
    rid = c.lastrowid
    conn.close()
    write_op_log(op, "新增报警规则", f"alarm_rules#{rid}",
                 f"{target} {metric}{OPERATORS[operator]}{threshold} 等级={level}")
    return ok({"id": rid, "message": "规则已添加"})


@router.delete("/api/monitoring/alarm_rules/{rule_id}")
async def delete_alarm_rule(rule_id: int, op: dict = Depends(require_perm_user("edit_config"))):
    conn = get_db(); c = conn.cursor()
    row = c.execute("SELECT * FROM alarm_rules WHERE id=?", (rule_id,)).fetchone()
    if not row:
        conn.close(); return err("规则不存在")
    c.execute("DELETE FROM alarm_rules WHERE id=?", (rule_id,))
    conn.commit(); conn.close()
    write_op_log(op, "删除报警规则", f"alarm_rules#{rule_id}",
                 f"{row['device_group']} {row['metric']} 阈值={row['threshold']}")
    return ok({"message": "规则已删除"})


def _cmp(value, operator, threshold):
    if operator == "gt":  return value > threshold
    if operator == "lt":  return value < threshold
    if operator == "gte": return value >= threshold
    if operator == "lte": return value <= threshold
    if operator == "eq":  return abs(value - threshold) < 1e-9
    return False


def evaluate_alarm_rules(operator_name: str = "system"):
    """规则引擎：用最新一批 device_energy 数据评估 alarm_rules，命中则写入 alarms。

    闭环设计（修复「规则配了但永不产生报警」）：
    - 规则的 device_group 既可以是部门名（按该部门所有设备的指标合计评估），
      也可以是设备名（逐台设备评估，与 alarms 表既有「部门+设备」语义一致）；
    - 同一规则+同一对象若已有 active 报警则不重复插入，避免刷屏；
    - 无法匹配到任何真实数据的规则会在返回结果中列出，便于运维发现失效规则。
    """
    conn = get_db(); c = conn.cursor()
    ts = c.execute("SELECT MAX(timestamp) FROM device_energy").fetchone()[0]
    if not ts:
        conn.close()
        return {"evaluated": 0, "created": 0, "matched": 0, "unmatched_rules": [], "timestamp": None}
    rules = c.execute("SELECT * FROM alarm_rules WHERE enabled=1").fetchall()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    created, matched, unmatched = 0, 0, []

    for r in rules:
        col = METRICS.get((r['metric'] or '').strip())
        oper = (r['operator'] or 'gt').strip()
        if not col or oper not in OPERATORS:
            unmatched.append({"id": r['id'], "target": r['device_group'],
                              "reason": f"指标/条件不支持({r['metric']}/{r['operator']})"})
            continue
        target = (r['device_group'] or '').strip()
        try:
            threshold = float(r['threshold'])
        except (TypeError, ValueError):
            unmatched.append({"id": r['id'], "target": target, "reason": "阈值非数值"})
            continue

        # 聚合方式：功率/电流按设备求和（同一设备同一时刻仅一条记录，等价于取值）；
        # 电压/功率因数取平均更符合物理含义
        agg = "AVG" if col in ("voltage_v", "power_factor") else "SUM"

        # 先按设备名匹配（逐台评估）
        rows = c.execute(f"""SELECT d.id as did, d.device_name as dname, wc.name as dept,
                {agg}(de.{col}) as val
            FROM device_energy de
            JOIN devices d ON d.id = de.device_id
            LEFT JOIN work_centers wc ON wc.id = d.work_center_id
            WHERE de.timestamp=? AND d.device_name=?
            GROUP BY d.id""", (ts, target)).fetchall()
        scope = "device"
        if not rows:
            # 再按部门名匹配（部门所有设备合计）
            rows = c.execute(f"""SELECT NULL as did, ? as dname, wc.name as dept,
                    {agg}(de.{col}) as val
                FROM device_energy de
                JOIN devices d ON d.id = de.device_id
                JOIN work_centers wc ON wc.id = d.work_center_id
                WHERE de.timestamp=? AND wc.name=?
                GROUP BY wc.id""", ("（全部门合计）", ts, target)).fetchall()
            scope = "department"
        if not rows:
            unmatched.append({"id": r['id'], "target": target, "reason": "该目标在能耗数据中不存在"})
            continue

        for row in rows:
            val = row['val']
            if val is None:
                continue
            matched += 1
            if not _cmp(float(val), oper, threshold):
                continue
            dept = row['dept'] or target
            meter = row['dname'] if scope == "device" else "（全部门合计）"
            dup = c.execute("""SELECT id FROM alarms WHERE device_group=? AND meter_name=?
                AND alarm_msg=? AND status='active'""", (dept, meter, r['message'])).fetchone()
            if dup:
                continue
            c.execute("""INSERT INTO alarms (device_group, meter_name, alarm_level, alarm_msg,
                current_value, threshold_value, status, created_at)
                VALUES (?,?,?,?,?,?,'active',?)""",
                      (dept, meter, r['level'] or 'warning', r['message'],
                       round(float(val), 2), threshold, now))
            created += 1

    conn.commit(); conn.close()
    return {"evaluated": len(rules), "matched": matched, "created": created,
            "unmatched_rules": unmatched, "timestamp": ts, "run_at": now,
            "operator": operator_name}


_LAST_EVAL_AT = [0.0]
_EVAL_MIN_INTERVAL_SEC = 60


def _auto_evaluate_rules():
    """实时监测页被访问时惰性触发规则检测（60 秒节流）。

    系统没有常驻后台任务，若只靠人工点按钮，规则永远不会自动变成报警。
    这里以「数据被查看即评估」的方式让闭环持续生效；写入侧有 active 去重，不会刷屏。
    """
    import time
    now = time.time()
    if now - _LAST_EVAL_AT[0] < _EVAL_MIN_INTERVAL_SEC:
        return
    _LAST_EVAL_AT[0] = now
    try:
        evaluate_alarm_rules("auto")
    except Exception as e:
        print(f"[alarm_rules] 自动检测失败: {e}")


@router.post("/api/monitoring/alarm_rules/evaluate")
async def run_alarm_rules(op: dict = Depends(require_perm_user("edit_config"))):
    """立即按报警规则检测最新数据并生成报警（打通「规则 → 报警」闭环）"""
    result = evaluate_alarm_rules(op.get("real_name") or op.get("username"))
    write_op_log(op, "执行报警规则检测", f"data_ts={result.get('timestamp')}",
                 f"规则{result['evaluated']}条，命中对象{result['matched']}个，新增报警{result['created']}条，"
                 f"失效规则{len(result['unmatched_rules'])}条")
    result["message"] = (f"检测完成：评估 {result['evaluated']} 条规则，"
                         f"新增 {result['created']} 条报警")
    return ok(result)


@router.post("/api/monitoring/alarms/{alarm_id}/handle")
async def handle_alarm(alarm_id: int, body: dict, user: dict = Depends(require_perm_user(None))):
    """人工处理报警：记录处理状态与处理意见（正确数据流闭环）

    body: {status: 'pending'|'resolved', handle_result: str}
    处理人/处理时间由服务端按当前登录 token 身份写入（修复 P0-3，不信任前端传入）。
    """
    conn = get_db(); c = conn.cursor()
    if not c.execute("SELECT id FROM alarms WHERE id=?", (alarm_id,)).fetchone():
        conn.close()
        return {"code": 1, "message": "报警不存在"}
    status = body.get("status") or "resolved"
    if status not in ("pending", "resolved", "active"):
        status = "resolved"
    handle_result = (body.get("handle_result") or "").strip()
    handled_by = user.get("real_name") or user.get("username")
    handled_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    resolved_at = handled_at if status == "resolved" else None
    c.execute(
        "UPDATE alarms SET status=?, handle_result=?, handled_by=?, handled_at=?, resolved_at=? WHERE id=?",
        (status, handle_result, handled_by, handled_at, resolved_at, alarm_id),
    )
    conn.commit(); conn.close()
    write_op_log(user, "处理报警", f"alarms#{alarm_id}",
                 f"状态={status} 处理意见={handle_result or '(空)'}")
    return ok({"id": alarm_id, "status": status, "handled_by": handled_by, "handled_at": handled_at,
               "message": "处理已保存"})
