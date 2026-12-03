"""知微能碳 — 碳管理 API"""
import json
from fastapi import APIRouter, Query, Depends
from db import get_db, ok
# 排放因子与能源类型表统一从 defaults.py 取（此前本文件重复硬编码，与 db.py 形成双源）
from defaults import CF, ENERGY_TYPES
from auth import require_perm, require_perm_user, write_op_log
from timeutil import span_bounds, day_lo, day_hi, month_bounds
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

# 范围划分：范围1=柴油/汽油/水，范围2=电力，范围3 当前无数据
SCOPE_TYPES = {'1': ['diesel', 'gasoline', 'water'], '2': ['electricity'], '3': []}
ALL_ENERGY_TYPES = {'electricity', 'diesel', 'gasoline', 'water'}


def _energy_co2(c, start, end, wanted=None):
    """按能源类型汇总碳排放（kgCO2）—— 碳核算与碳预算的**唯一取数函数**。

    口径：`daily_energy` 各类型活动量 × `defaults.ENERGY_TYPES` 对应因子，
    区间为左闭右开 [start, end)。此前 carbon_budget 单独读 `energy_records` 只算电，
    与 carbon_accounting 的全能源口径打架（dna 差 16%、demo 差 5 倍），故合并到此处。

    返回 (total_co2_kg, breakdown, db_vals)；total 为逐项 round(2) 后的和，
    与历史 `sum(e['co2_kg'])` 行为逐分一致。
    """
    if wanted is None:
        wanted = ALL_ENERGY_TYPES
    rows = c.execute(
        "SELECT energy_type, SUM(value) AS total FROM daily_energy "
        "WHERE date>=? AND date<? GROUP BY energy_type", (start, end)).fetchall()
    db_vals = {r["energy_type"]: (r["total"] or 0) for r in rows}

    total_co2 = 0.0
    breakdown = []
    for etype, label, unit, factor in ENERGY_TYPES:
        if etype not in wanted:
            continue
        val = db_vals.get(etype, 0)
        co2 = round(val * factor, 2) if factor else 0
        total_co2 += co2
        breakdown.append({"type": etype, "source": label, "value": round(val, 2),
                          "unit": unit, "factor": factor, "co2_kg": co2})
    return round(total_co2, 2), breakdown, db_vals


def _scope_types(scope):
    """把 "1,2,3" 解析成能源类型集合；未匹配到时回退全部可用类型。"""
    wanted = set()
    for s in str(scope).replace(' ', '').split(','):
        wanted |= set(SCOPE_TYPES.get(s, []))
    return wanted or set(ALL_ENERGY_TYPES)


@router.get("/api/carbon/accounting")
def carbon_accounting(start_date: str = Query(default=D7), end_date: str = Query(default=D1), scope: str = "1,2,3"):
    conn = get_db(); c = conn.cursor()
    # 统一以 daily_energy 分项(各能源类型×排放因子)为唯一口径，headline 与分项保持一致
    # scope 生效：范围1=柴油/汽油/水, 范围2=电力, 范围3 当前无数据
    wanted = _scope_types(scope)
    break_co2, breakdown, db_vals = _energy_co2(
        c, day_lo(start_date), day_hi(end_date), wanted)
    conn.close()
    energy_types = [{
        "source": e["source"], "kwh": e["value"] if e["type"] == 'electricity' else 0,
        "value": e["value"], "unit": e["unit"], "co2_kg": e["co2_kg"], "ratio_pct": 0,
    } for e in breakdown]
    for e in energy_types:
        e['ratio_pct'] = round(e['co2_kg'] / break_co2 * 100, 1) if break_co2 else 0
    # headline 与分项一致（不再用总能耗×电力因子的双口径）
    total_co2 = break_co2
    total_kwh = round(db_vals.get('electricity', 0), 2)
    return ok({"period": f"{start_date} ~ {end_date}", "scope": scope, "total_kwh": total_kwh,
               "total_co2_kg": round(total_co2, 2), "total_co2_ton": round(total_co2 / 1000, 4),
               "source_breakdown": energy_types})


@router.get("/api/carbon/product_footprint")
@router.get("/api/carbon/footprint")
def product_footprint(product_model: str = Query(default="DV-15")):
    conn = get_db(); c = conn.cursor()
    # 取 production_data 中且在 energy_records 有对应能耗数据的最后一天（避免选到无能耗的日期导致单位碳足迹为 0）
    prod_date = c.execute("SELECT MAX(p.date) FROM production_data p WHERE p.date IN (SELECT date(timestamp) FROM energy_records)").fetchone()[0] or D1
    total_kwh = c.execute("SELECT SUM(total_energy_kwh) FROM energy_records WHERE timestamp>=? AND timestamp<?",
                          span_bounds(prod_date, prod_date)).fetchone()[0] or 0
    units = c.execute("SELECT units_produced FROM production_data WHERE date=?", (prod_date,)).fetchone()
    units = units[0] if units else 8
    per_unit_kwh = total_kwh / units if units else 0
    conn.close()
    per_co2 = round(per_unit_kwh * CF, 2)
    # 单位产品碳足迹(footprint_kgco2)基于真实产量与能耗计算；
    # 阶段拆分比例当前无产品级阶段活动数据支撑，为示意估算（明确标注，避免误导）
    breakdown = [
        {"stage": "原材料生产", "co2_kg": round(per_co2 * 0.45, 2), "ratio": 45},
        {"stage": "加工制造", "co2_kg": round(per_co2 * 0.35, 2), "ratio": 35},
        {"stage": "组装测试", "co2_kg": round(per_co2 * 0.15, 2), "ratio": 15},
        {"stage": "包装物流", "co2_kg": round(per_co2 * 0.05, 2), "ratio": 5},
    ]
    return ok({"product_model": product_model, "date": prod_date, "units_produced": units,
               "footprint_kgco2": per_co2, "per_unit_kwh": round(per_unit_kwh, 2),
               "breakdown": breakdown, "breakdown_is_estimate": True,
               "note": "单位产品碳足迹基于真实产量与能耗计算；阶段拆分比例为示意估算，需产品级阶段活动数据支撑"})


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
        annual = round((d.pop('calculated_co2_kg') or 0) * 12 / 1000, 2)
        score = round(d.get('carbon_score') or 0, 1)
        level = d.get('carbon_level') or ''
        # 统一对外字段名（前端读 score/grade/annual_emission）；同时保留库内原名兼容旧调用
        d.update({"score": score, "grade": level, "annual_emission": annual,
                  "carbon_score": score, "carbon_level": level, "annual_co2_ton": annual})
        suppliers.append(d)
    grade_dist = {}
    for s in suppliers:
        g = s["grade"] or "未评级"
        grade_dist[g] = grade_dist.get(g, 0) + 1
    total_annual = round(sum(s["annual_emission"] for s in suppliers), 2)
    avg_score = round(sum(s["score"] for s in suppliers) / len(suppliers), 1) if suppliers else 0
    return ok({"suppliers": suppliers, "supplier_count": len(suppliers),
               "grade_distribution": grade_dist, "total_annual_emission": total_annual,
               "avg_score": avg_score})


@router.get("/api/carbon/budget")
def carbon_budget(month: str = Query(default=None)):
    """碳预算使用进度：所选月份**已排放**（全能源口径） vs 月预算额度。

    口径要点：
    1. 已用量走 `_energy_co2`（daily_energy 各能源类型 × 各自因子），
       含柴油/汽油/水，与 `/api/carbon/accounting` 完全同源。旧实现只读 `energy_records`
       算电力，dna 少算 16%、demo 少算 5 倍。
    2. 区间按月左闭右开；但 daily_energy 会**预生成整月**（当前月含未来日期），
       当前月的上界必须截到今天，否则把还没发生的 9 天算成"已排放"。
    3. ⚠️ 历史坑：上界曾写死 f"{month}-28"，每月 29/30/31 日不计入
       （31 天月漏 7.7%~13.3%，进度条被系统性低估、80% 警告线永不触发）。已用 month_bounds 修正。
    """
    conn = get_db(); c = conn.cursor()
    month = month or datetime.now().strftime("%Y-%m")  # 默认当月（模块级 TM 只在 import 时求值）
    lo, hi = month_bounds(month)
    # 左闭右开：date < today_hi 即含今天；当前月/未来月才需要截断
    # 注意用实时 datetime.now()，模块级 T 只在 import 时求值，服务跨天不重启会过期
    today_hi = day_hi(datetime.now().strftime("%Y-%m-%d"))
    if hi > today_hi:
        hi = today_hi
    month_co2_kg, breakdown, _ = _energy_co2(c, lo, hi) if lo < hi else (0.0, [], {})
    month_co2 = round(month_co2_kg / 1000, 2)
    budget = c.execute("SELECT config_value FROM system_config WHERE config_key='carbon_budget_monthly'").fetchone()
    budget = round(float(budget[0])) if budget else 50  # 缺配置时的兜底，取真实排放量级（旧值 350 无依据）
    conn.close()
    return ok({"month": month, "allocated_ton": budget, "used_ton": month_co2,
               "remaining_ton": round(budget - month_co2, 2),
               "percent": round(month_co2 / budget * 100, 1) if budget else 0,
               "warning": (month_co2 / budget >= 0.8) if budget else False,
               # 数据截至日（当月=今天；历史月=月末次日）与分项，便于核对口径
               "counted_until": hi,
               "used_breakdown": breakdown,
               "scope_note": "已用量含电力/柴油/汽油/水，口径与碳排放核算一致"})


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
    write_op_log(user, "提交碳核查", f"carbon_audit#{year}",
                 f"阶段={STAGE_LABELS.get(stage, stage or '清单')} 结论={AUDIT_STATUS_TEXT.get(status, status or '-')} "
                 f"整体={AUDIT_STATUS_TEXT.get(overall, overall)} 意见={opinion or '(空)'}")
    return ok({"message": "已保存核查结论", "year": year, "stage": stage, "audit_status": overall})
