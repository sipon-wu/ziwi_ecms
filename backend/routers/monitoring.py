"""知微能碳 — 数据监控 API"""
from datetime import datetime
from fastapi import APIRouter, Query, Depends
from db import get_db, ok
from auth import require_perm_user

router = APIRouter(tags=["数据监控"])


@router.get("/api/monitoring/current")
def monitoring_current(view: str = "groups"):
    """实时数据监控
       view=groups: 按工作中心聚合设备组功率
       view=devices: 按单个设备显示
    """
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


@router.post("/api/monitoring/alarm_rules")
async def add_alarm_rule(body: dict, _: dict = Depends(require_perm_user("edit_config"))):
    conn = get_db(); c = conn.cursor()
    c.execute("INSERT INTO alarm_rules (device_group,metric,threshold,operator,level,message,enabled) VALUES (?,?,?,?,?,?,1)",
              (body['device_group'], body['metric'], body['threshold'],
               body.get('operator', 'gt'), body.get('level', 'warning'), body.get('message', '')))
    conn.commit()
    rid = c.lastrowid
    conn.close()
    return ok({"id": rid, "message": "规则已添加"})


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
    return ok({"id": alarm_id, "status": status, "handled_by": handled_by, "handled_at": handled_at,
               "message": "处理已保存"})
