"""知微能碳 — 设备管理体系 API（工作中心 + 独立设备ID + 标签）"""
import datetime
from fastapi import APIRouter, Query, Request, Depends
from db import get_db, ok
from auth import require_perm_user, write_op_log

router = APIRouter(prefix="/api/device", tags=["设备管理"])


@router.get("/workcenters")
def list_workcenters():
    """获取树状工作中心"""
    conn = get_db(); c = conn.cursor()
    c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='work_centers'")
    if not c.fetchone():
        conn.close()
        return ok({"tree": []})
    rows = c.execute("SELECT * FROM work_centers ORDER BY level, sort_order, id").fetchall()
    conn.close()
    # 构建树
    tree = []; cm = {}
    for r in rows:
        node = dict(r)
        node['children'] = []
        cm[node['id']] = node
        if not node['parent_id']:
            tree.append(node)
        elif node['parent_id'] in cm:
            cm[node['parent_id']]['children'].append(node)
    return ok({"tree": tree, "flat": [dict(r) for r in rows]})


@router.get("/list")
def list_devices(work_center_id: int = Query(default=None), tag: str = Query(default=None)):
    """获取设备列表，可按工作中心或标签筛选"""
    conn = get_db(); c = conn.cursor()
    c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='devices'")
    if not c.fetchone():
        conn.close()
        return ok({"devices": []})
    sql = "SELECT d.*, wc.name as work_center_name FROM devices d LEFT JOIN work_centers wc ON d.work_center_id = wc.id WHERE 1=1"
    params = []
    if work_center_id:
        # 包括子工作中心
        wc_ids = _get_child_wc_ids(c, work_center_id)
        placeholders = ','.join('?' * len(wc_ids))
        sql += f" AND d.work_center_id IN ({placeholders})"
        params.extend(wc_ids)
    if tag:
        sql += " AND d.tags LIKE ?"
        params.append(f'%{tag}%')
    sql += " ORDER BY d.id"
    rows = c.execute(sql, params).fetchall()
    conn.close()
    return ok({"devices": [dict(r) for r in rows]})


@router.get("/tags")
def list_tags():
    """获取所有设备标签（去重）"""
    conn = get_db(); c = conn.cursor()
    c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='devices'")
    if not c.fetchone():
        conn.close()
        return ok({"tags": []})
    rows = c.execute("SELECT tags FROM devices WHERE tags IS NOT NULL AND tags != ''").fetchall()
    conn.close()
    all_tags = set()
    for r in rows:
        try:
            import json
            for t in json.loads(r['tags']):
                all_tags.add(t)
        except: pass
    return ok({"tags": sorted(all_tags)})


EMISSION_MAP = {
    'electricity': 'scope2_electricity',
    'diesel': 'scope1_diesel',
    'gasoline': 'scope1_gasoline',
    'gas': 'scope1_gas',
    'water': '',   # 水本身非燃烧能源, 不对应 scope1/2
}


def derive_emission(input_energy):
    """由 input_energy(逗号分隔) 推导 EMISSION_SOURCE(scope 列表)"""
    toks = [t.strip() for t in (input_energy or '').split(',') if t.strip()]
    scopes = sorted({EMISSION_MAP.get(t) for t in toks if EMISSION_MAP.get(t)})
    return ','.join(scopes)


def _get_child_wc_ids(c, parent_id):
    """递归获取所有子工作中心ID（含自身）"""
    ids = [parent_id]
    children = c.execute("SELECT id FROM work_centers WHERE parent_id=?", (parent_id,)).fetchall()
    for ch in children:
        ids.extend(_get_child_wc_ids(c, ch['id']))
    return ids


@router.put("/{device_id}")
async def update_device(device_id: int, request: Request, op: dict = Depends(require_perm_user("edit_config"))):
    """更新设备档案属性（计量层级/工艺分类/输入能源/输出影响因子/重点级别/系统等）"""
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    conn = get_db(); c = conn.cursor()
    allowed = ['device_type', 'process_category', 'input_energy', 'output_impact',
               'impact_level', 'system_id', 'rated_power', 'device_name', 'notes',
               'emission_source']
    sets, vals = [], []
    for k in allowed:
        if k in payload and payload[k] is not None:
            # input_energy 变化时同步推导 emission_source, 保证 EMISSION_SOURCE 轴不漂移
            if k == 'input_energy':
                inp = payload[k]
                sets.append("input_energy=?")
                vals.append(inp)
                sets.append("emission_source=?")
                vals.append(derive_emission(inp))
            # system_id 存入字符串形式，便于与 work_center_id 聚合对齐
            elif k == 'system_id':
                sets.append("system_id=?")
                vals.append(str(payload[k]))
            else:
                sets.append(f"{k}=?")
                vals.append(payload[k])
    if not sets:
        conn.close(); return ok({"updated": 0})
    c.execute(f"UPDATE devices SET {','.join(sets)} WHERE id=?", vals + [device_id])
    rc = c.rowcount
    conn.commit(); conn.close()
    if rc:
        changed = "；".join(f"{k}={payload[k]}" for k in allowed if k in payload and payload[k] is not None)
        write_op_log(op, "修改设备档案", f"devices#{device_id}", changed[:900])
    return ok({"updated": rc})
