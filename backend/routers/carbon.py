"""知微能碳 — 碳管理 API"""
import json
from fastapi import APIRouter, Query, Depends
from db import get_db, ok
from auth import require_perm, require_perm_user
from datetime import datetime, timedelta

NOW = lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S")

# 核查清单默认项（演示种子，审核员可勾选确认）
DEFAULT_AUDIT_ITEMS = [
    {"name": "组织边界确认", "description": "确认排放源边界和组织范围", "done": True},
    {"name": "排放源识别", "description": "识别范围1和范围2排放源", "done": True},
    {"name": "活动数据收集", "description": "收集能源消耗和物料使用数据", "done": True},
    {"name": "排放因子确认", "description": "确认使用的碳排放因子", "done": True},
    {"name": "排放量计算", "description": "完成碳排放量核算", "done": False},
    {"name": "数据质量审核", "description": "审核数据的完整性和准确性", "done": False},
    {"name": "核查报告编制", "description": "编制碳排放核查报告", "done": False},
]

AUDIT_STATUS_TEXT = {"pending": "待核查", "in_progress": "核查中",
                     "completed": "已通过", "failed": "未通过"}

# 碳核查支撑材料（参考信息，演示占位）
AUDIT_FILES = [
    {"name": "碳排放报告", "format": "PDF", "size": "2.3MB"},
    {"name": "排放因子清单", "format": "XLSX", "size": "1.1MB"},
    {"name": "活动数据台账", "format": "XLSX", "size": "3.5MB"},
    {"name": "核查声明", "format": "PDF", "size": "0.8MB"},
]


# 四阶段审核状态机
STAGE_KEYS = ["data_quality", "methodology", "report", "material"]
STAGE_LABELS = {"data_quality": "数据质量", "methodology": "核算方法学",
                "report": "报告签发", "material": "材料提交"}
DEFAULT_STAGES = {k: {"status": "pending", "opinion": "", "by": "", "at": "",
                      "submit_org": "", "submit_date": ""} for k in STAGE_KEYS}


def derive_overall(stages):
    vals = [s.get("status", "pending") for s in stages.values()]
    if all(v == "completed" for v in vals):
        return "completed"
    if all(v == "pending" for v in vals):
        return "pending"
    return "in_progress"


def ensure_audit_table():
    conn = get_db(); c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS carbon_audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        year INTEGER,
        audit_status TEXT DEFAULT 'pending',
        audit_opinion TEXT,
        audited_by TEXT,
        audited_at TEXT,
        items TEXT,
        stages TEXT,
        updated_at TEXT
    )''')
    cols = [r[1] for r in c.execute("PRAGMA table_info(carbon_audit)")]
    if "stages" not in cols:
        c.execute("ALTER TABLE carbon_audit ADD COLUMN stages TEXT")
    conn.commit(); conn.close()

router = APIRouter(tags=["碳管理"])
T = datetime.now()
D7 = (T - timedelta(days=7)).strftime("%Y-%m-%d")
D1 = (T - timedelta(days=1)).strftime("%Y-%m-%d")
TM = T.strftime("%Y-%m")
CF = 0.5566


@router.get("/api/carbon/accounting")
def carbon_accounting(start_date: str = Query(default=D7), end_date: str = Query(default=D1), scope: str = "1,2"):
    conn = get_db(); c = conn.cursor()
    total_kwh = c.execute("SELECT SUM(total_energy_kwh) FROM energy_records WHERE timestamp>=? AND timestamp<=?",
                          (f"{start_date} 00:00:00", f"{end_date} 23:55:00")).fetchone()[0] or 0
    # 从 daily_energy 获取各能源类型的月累计值
    total_co2 = total_kwh * 0.5566
    rows = c.execute("""SELECT energy_type, SUM(value) as total FROM daily_energy
        WHERE date>=? AND date<=? GROUP BY energy_type""",
                     (start_date, end_date)).fetchall()
    db_vals = {r['energy_type']: r['total'] or 0 for r in rows}
    
    ALL_TYPES = [
        ('electricity', '电力', 'kWh', 0.5566),
        ('diesel', '柴油', 'L', 2.63),
        ('gasoline', '汽油', 'L', 2.30),
        ('natural_gas', '天然气', 'm³', 2.16),
        ('water', '水', '吨', 0.298),
        ('steam', '蒸汽', '吨', 276.0),
        ('heat', '热力', 'GJ', 0),
        ('coal', '煤炭', '吨', 2060.0),
        ('lpg', 'LPG', 'kg', 1.76),
        ('compressed_air', '压缩空气', 'm³', 0),
    ]
    energy_types = []
    for etype, label, unit, factor in ALL_TYPES:
        val = db_vals.get(etype, 0)
        co2 = val * factor if factor else 0
        energy_types.append({
            "source": label, "kwh": round(val, 2) if etype == 'electricity' else 0,
            "value": round(val, 2), "unit": unit, "co2_kg": round(co2, 2), "ratio_pct": 0
        })
    conn.close()
    break_co2 = sum(e['co2_kg'] for e in energy_types)
    for e in energy_types:
        e['ratio_pct'] = round(e['co2_kg'] / break_co2 * 100, 1) if break_co2 else 0
    return ok({"period": f"{start_date} ~ {end_date}", "total_kwh": round(total_kwh, 2),
               "total_co2_kg": round(total_co2, 2), "total_co2_ton": round(total_co2 / 1000, 4),
               "source_breakdown": energy_types})


@router.get("/api/carbon/product_footprint")
@router.get("/api/carbon/footprint")
def product_footprint(product_model: str = Query(default="DV-15")):
    conn = get_db(); c = conn.cursor()
    prod_date = c.execute("SELECT MAX(date) FROM production_data").fetchone()[0] or D1
    total_kwh = c.execute("SELECT SUM(total_energy_kwh) FROM energy_records WHERE timestamp>=? AND timestamp<=?",
                          (prod_date + " 00:00:00", prod_date + " 23:55:00")).fetchone()[0] or 0
    units = c.execute("SELECT units_produced FROM production_data WHERE date=?", (prod_date,)).fetchone()
    units = units[0] if units else 8
    per_unit_kwh = total_kwh / units if units else 0
    conn.close()
    per_co2 = round(per_unit_kwh * CF, 2)
    return ok({"product_model": product_model, "date": prod_date, "units_produced": units,
               "footprint_kgco2": per_co2, "per_unit_kwh": round(per_unit_kwh, 2),
               "breakdown": [
                   {"stage": "原材料生产", "co2_kg": round(per_co2 * 0.45, 2), "ratio": 45},
                   {"stage": "加工制造", "co2_kg": round(per_co2 * 0.35, 2), "ratio": 35},
                   {"stage": "组装测试", "co2_kg": round(per_co2 * 0.15, 2), "ratio": 15},
                   {"stage": "包装物流", "co2_kg": round(per_co2 * 0.05, 2), "ratio": 5},
               ]})


@router.get("/api/carbon/supply")
def supply_chain_carbon():
    conn = get_db(); c = conn.cursor()
    c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='supplier_carbon_data'")
    has_data = c.fetchone() is not None
    if not has_data:
        conn.close()
        return ok({"suppliers": []})
    # 取每个供应商最新一条数据的评分
    rows = c.execute("""SELECT s.supplier_name as name, sc.carbon_score, sc.carbon_level,
        sc.calculated_co2_kg
        FROM supplier_carbon_data sc
        JOIN suppliers s ON s.supplier_code = sc.supplier_code
        WHERE sc.id IN (SELECT MAX(id) FROM supplier_carbon_data GROUP BY supplier_code)
        ORDER BY sc.carbon_score DESC""").fetchall()
    conn.close()
    suppliers = []
    for r in rows:
        d = dict(r)
        d['annual_co2_ton'] = round((d.pop('calculated_co2_kg') or 0) * 12 / 1000, 2)
        suppliers.append(d)
    return ok({"suppliers": suppliers})


@router.get("/api/carbon/budget")
def carbon_budget(month: str = Query(default=TM)):
    conn = get_db(); c = conn.cursor()
    month_kwh = c.execute("SELECT SUM(total_energy_kwh) FROM energy_records WHERE timestamp>=? AND timestamp<=?",
                          (f"{month}-01 00:00:00", f"{month}-28 23:55:00")).fetchone()[0] or 0
    month_co2 = round(month_kwh * CF / 1000, 2)
    budget = c.execute("SELECT config_value FROM system_config WHERE config_key='carbon_budget_monthly'").fetchone()
    budget = round(float(budget[0])) if budget else 350
    conn.close()
    return ok({"month": month, "allocated_ton": budget, "used_ton": month_co2, "remaining_ton": round(budget - month_co2, 2),
               "percent": round(month_co2 / budget * 100, 1), "warning": month_co2 / budget >= 0.8})


@router.get("/api/carbon/audit_support")
@router.get("/api/carbon/audit")
def carbon_audit_support(year: int = 2026, _: str = Depends(require_perm("audit"))):
    ensure_audit_table()
    conn = get_db(); c = conn.cursor()
    row = c.execute(
        "SELECT audit_status, audit_opinion, audited_by, audited_at, items, stages FROM carbon_audit WHERE year=?",
        (year,)).fetchone()
    if not row:
        items_json = json.dumps(DEFAULT_AUDIT_ITEMS, ensure_ascii=False)
        stages_json = json.dumps(DEFAULT_STAGES, ensure_ascii=False)
        c.execute("INSERT INTO carbon_audit (year, audit_status, items, stages, updated_at) VALUES (?,?,?,?,?)",
                  (year, "pending", items_json, stages_json, NOW()))
        conn.commit()
        status, opinion, by, at, items, stages = "pending", None, None, None, DEFAULT_AUDIT_ITEMS, dict(DEFAULT_STAGES)
    else:
        status = row["audit_status"] or "pending"
        opinion = row["audit_opinion"]
        by = row["audited_by"]
        at = row["audited_at"]
        try:
            items = json.loads(row["items"]) if row["items"] else DEFAULT_AUDIT_ITEMS
        except Exception:
            items = DEFAULT_AUDIT_ITEMS
        try:
            stages = json.loads(row["stages"]) if row["stages"] else dict(DEFAULT_STAGES)
        except Exception:
            stages = dict(DEFAULT_STAGES)
        for k in STAGE_KEYS:
            stages.setdefault(k, dict(DEFAULT_STAGES[k]))
    conn.close()
    return ok({
        "year": year,
        "download_url": "",
        "materials": "",
        "checklist": ["能源消费台账", "排放因子引用文件", "各月度排放计算底稿", "第三方核查报告模板"],
        "status": status,
        "audit_status": status,
        "audit_status_text": AUDIT_STATUS_TEXT.get(status, status),
        "items": items,
        "stages": stages,
        "audit_opinion": opinion,
        "audited_by": by,
        "audited_at": at,
        "audit_files": AUDIT_FILES,
        "last_audit_date": "",
        "auditor": "",
    })


@router.post("/api/carbon/audit")
async def carbon_audit_submit(payload: dict, user: dict = Depends(require_perm_user("audit"))):
    year = int(payload.get("year", 2026))
    stage = payload.get("stage")
    status = payload.get("status")
    opinion = (payload.get("opinion") or "").strip()
    items = payload.get("items")
    submit_org = (payload.get("submit_org") or "").strip()
    submit_date = (payload.get("submit_date") or "").strip()
    # 操作人/审核人按服务端 token 身份写入，不信任前端传入（修复 P0-3 审计留痕伪造）
    by = user.get("real_name") or user.get("username")
    ensure_audit_table()
    conn = get_db(); c = conn.cursor()
    row = c.execute("SELECT stages, items FROM carbon_audit WHERE year=?", (year,)).fetchone()
    if row:
        try:
            stages = json.loads(row["stages"]) if row["stages"] else {k: dict(DEFAULT_STAGES[k]) for k in STAGE_KEYS}
        except Exception:
            stages = {k: dict(DEFAULT_STAGES[k]) for k in STAGE_KEYS}
        items_json = json.dumps(items, ensure_ascii=False) if isinstance(items, list) else row["items"]
    else:
        stages = {k: dict(DEFAULT_STAGES[k]) for k in STAGE_KEYS}
        items_json = json.dumps(items, ensure_ascii=False) if isinstance(items, list) else json.dumps(DEFAULT_AUDIT_ITEMS, ensure_ascii=False)
    for k in STAGE_KEYS:
        stages.setdefault(k, dict(DEFAULT_STAGES[k]))
    if stage in stages:
        if status not in AUDIT_STATUS_TEXT:
            return ok({"error": "invalid status"}, code=400)
        # 阶段顺序校验：非首阶段置为「已通过」时，其前置阶段必须已完成，
        # 禁止跳阶、禁止单个角色一次性把四阶段全打成通过（修复 P1-4）。
        idx = STAGE_KEYS.index(stage)
        if status == "completed" and idx > 0:
            prev = STAGE_KEYS[idx - 1]
            if stages[prev].get("status") != "completed":
                return ok({"error": f"请先完成上一阶段【{STAGE_LABELS[prev]}】再提交本阶段"}, code=400)
        stages[stage] = {
            "status": status,
            "opinion": opinion,
            "by": by,
            "at": NOW(),
            "submit_org": submit_org or stages[stage].get("submit_org", ""),
            "submit_date": submit_date or stages[stage].get("submit_date", ""),
        }
    overall = derive_overall(stages)
    stages_json = json.dumps(stages, ensure_ascii=False)
    if row:
        c.execute(
            "UPDATE carbon_audit SET audit_status=?, stages=?, items=COALESCE(?, items), "
            "audited_by=?, audited_at=?, updated_at=? WHERE year=?",
            (overall, stages_json, items_json, by, NOW(), NOW(), year))
    else:
        c.execute(
            "INSERT INTO carbon_audit (year, audit_status, audit_opinion, audited_by, audited_at, items, stages, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (year, overall, opinion, by, NOW(), items_json, stages_json, NOW()))
    conn.commit(); conn.close()
    return ok({"message": "已保存核查结论", "year": year, "stage": stage, "audit_status": overall})
