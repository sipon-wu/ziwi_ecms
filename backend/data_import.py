"""
知微能碳管理系统 — Excel 数据导入模块
支持从 Excel 文件导入系统数据，替换模拟数据/硬编码数据
"""
import os, json, sqlite3
from datetime import datetime
from openpyxl import load_workbook, Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from defaults import ELECTRICITY_FACTOR, SUPPLIER_FACTORS

DB = os.path.join(os.path.dirname(__file__), "energy_data.db")
IMPORT_DIR = os.path.join(os.path.dirname(__file__), "import_data")
os.makedirs(IMPORT_DIR, exist_ok=True)


def db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn


# ========== 导入模板定义 ==========
# 每个模板定义：表名、说明、字段列表(field_name, field_label, field_type, required, example)
TEMPLATES = {
    "devices": {
        "title": "设备台账（主数据）",
        "desc": "设备主数据。按「设备编码」幂等写入：已存在则更新，不存在则新增（不会清空原有设备）。"
                "「使用部门」会自动创建同名工作中心（已存在则复用）。额定功率是能耗分摊的必需项，不能留空。",
        "fields": [
            ("device_code", "设备编码（唯一键）", "文本", True, "DEV-001"),
            ("device_name", "设备名称", "文本", True, "双螺杆空压机组"),
            ("dept", "使用部门/车间", "文本", False, "总装车间"),
            ("rated_power", "额定功率(kW)", "数值", True, "88.5"),
            ("utilization", "稼动率(0-1)", "数值", False, "0.65"),
            ("device_type", "设备类型", "文本", False, "空压机"),
            ("status", "状态", "选项(active/inactive/maintenance)", False, "active"),
            ("notes", "备注", "文本", False, "2024年购入"),
        ],
    },
    "device_groups": {
        "title": "耗能单元基础信息（按名称幂等）",
        "desc": "定义耗能单元：生产单元（车间/产线）→ 设备组 → 单个设备。按「单元名称」幂等写入（重名则更新）。"
                "⚠️ 层级靠「单元类型」字段表达，device_groups 表无父子关系字段，不支持树形嵌套。",
        "fields": [
            ("name", "单元名称", "文本", True, "A车间"),
            ("unit_type", "单元类型", "选项(production_unit/device_group/device)", True, "production_unit"),
            ("rated_kw", "额定功率(kW)", "数值", False, "500.0"),
            ("location", "位置", "文本", False, "1号厂房"),
        ],
    },
    "production_data": {
        "title": "日产量数据",
        "desc": "各日的产品产量和产值数据，用于计算单位产品能耗和单位产值能耗。按「日期」幂等：同一天重复导入会覆盖。",
        "fields": [
            ("date", "日期", "日期(YYYY-MM-DD)", True, "2026-06-01"),
            ("units_produced", "产量(件)", "整数", True, "120"),
            ("daily_output_value", "产值(万元)", "数值", True, "36.5"),
        ],
    },
    "energy_records": {
        "title": "能耗时序数据",
        "desc": "全厂能耗时序记录，建议5分钟一条记录，可批量导入历史数据。按「采集时间」幂等：同一时刻重复导入会覆盖。",
        "fields": [
            ("timestamp", "采集时间", "日期时间(YYYY-MM-DD HH:MM)", True, "2026-06-01 08:00"),
            ("total_energy_kwh", "累计电能(kWh)", "数值", True, "23456.7"),
            ("total_active_power_kw", "总有功功率(kW)", "数值", True, "320.5"),
            ("power_factor", "功率因数", "数值", False, "0.92"),
        ],
        "note": "表中设备分项功率(空压/机加工/CNC/测试台/辅助)与相电流电压可留空，导入时置空。",
    },
    "device_energy": {
        "title": "设备能耗数据",
        "desc": "各设备/设备组的实时功率和能耗数据，可按时间批量导入。按「采集时间 + 设备名称」幂等，"
                "并自动回填 device_id（使设备维度查询走索引）。",
        "fields": [
            ("timestamp", "采集时间", "日期时间(YYYY-MM-DD HH:MM)", True, "2026-06-01 08:00"),
            ("device_name", "设备名称", "文本", True, "双螺杆空压机组"),
            ("power_kw", "功率(kW)", "数值", True, "88.5"),
            ("energy_kwh", "时段电能(kWh)", "数值", True, "7.4"),
            ("current_a", "电流(A)", "数值", False, "135.2"),
            ("voltage_v", "电压(V)", "数值", False, "380.0"),
            ("power_factor", "功率因数", "数值", False, "0.91"),
        ],
    },
    "alarm_rules": {
        "title": "报警规则",
        "desc": "配置各设备组的监控报警规则，支持功率/电流/功率因数等指标。按「设备组 + 监控指标」幂等。",
        "fields": [
            ("device_group", "设备组", "文本", True, "双螺杆空压机组"),
            ("metric", "监控指标", "文本", True, "功率"),
            ("threshold", "阀值", "数值", True, "150"),
            ("operator", "比较符", "选项(gt/lt)", True, "gt"),
            ("level", "报警级别", "选项(warning/error/critical)", True, "warning"),
            ("message", "描述", "文本", False, "功率超限"),
            ("enabled", "启用", "整数(1/0)", False, "1"),
        ],
    },
    "suppliers": {
        "title": "供应商基础信息",
        "desc": "供应商清单管理，由系统管理员导入。碳评分和等级由系统根据提交数据自动计算。"
                "按「供应商编码」幂等：已存在则更新名称/联系人/邮箱，不会重复创建，也不会重置供应商门户账号口令。",
        "fields": [
            ("supplier_name", "供应商名称", "文本", True, "上海XX钢材有限公司"),
            ("supplier_code", "供应商编码", "文本", True, "SHTEEL001"),
            ("contact_person", "联系人", "文本", False, "张三"),
            ("contact_email", "联系邮箱", "文本", False, "zhang@steel.com"),
        ],
    },
    "supplier_monthly_data": {
        "title": "供应商月度能碳数据",
        "desc": "供应商按月提交的原始能耗统计数据。系统自动计算碳排放量和碳评分，供应商只需填写各能源消耗量。"
                "按「供应商编码 + 报告月份」幂等（该组合在库中是唯一键）。",
        "fields": [
            ("supplier_code", "供应商编码", "文本", True, "SHTEEL001"),
            ("report_month", "报告月份", "日期(YYYY-MM)", True, "2026-06"),
            ("production_units", "产品产量(件)", "整数", True, "15000"),
            ("electricity_kwh", "外购电力(kWh)", "数值", True, "125000"),
            ("natural_gas_m3", "天然气(m³)", "数值", False, "5000"),
            ("steam_ton", "蒸汽(吨)", "数值", False, "200"),
            ("water_ton", "水(吨)", "数值", False, "3000"),
            ("diesel_l", "柴油(升)", "数值", False, "3000"),
            ("gasoline_l", "汽油(升)", "数值", False, "1000"),
            ("coal_ton", "煤炭(吨)", "数值", False, "0"),
            ("compressed_air_m3", "压缩空气(m³)", "数值", False, "0"),
            ("notes", "备注", "文本", False, "本月正常生产"),
        ],
    },
    "carbon_trade_prices": {
        "title": "碳交易价格趋势",
        "desc": "替换当前硬编码的碳价走势图数据，支持按日期导入价格。按「日期」幂等。",
        "fields": [
            ("date", "日期", "日期(YYYY-MM-DD)", True, "2026-06-01"),
            ("price", "价格(元/吨)", "数值", True, "58.5"),
            ("volume", "成交量(吨)", "数值", False, "35000"),
        ],
    },
    "ccer_projects": {
        "title": "CCER项目",
        "desc": "替换当前硬编码的CCER项目列表，支持导入碳减排项目。按「项目名称」幂等。",
        "fields": [
            ("name", "项目名称", "文本", True, "德耐尔光伏屋顶项目"),
            ("type", "项目类型", "选项(可再生能源/节能增效/碳汇)", True, "可再生能源"),
            ("status", "状态", "选项(已备案/开发中/已核证)", True, "已备案"),
            ("reduction", "预计减排量(吨)", "数值", True, "850"),
            ("progress", "进度(%)", "数值(0-100)", False, "75"),
        ],
    },
    "emission_factors": {
        "title": "碳排放因子",
        "desc": "配置各排放源的碳排放因子，用于碳排放核算（替换全局CF值）。按「因子名称」幂等："
                "重名会覆盖旧值，不会留下多份同名因子。",
        "fields": [
            ("factor_name", "因子名称", "文本", True, "电力排放因子"),
            ("value", "因子值(kgCO₂/kWh)", "数值", True, str(ELECTRICITY_FACTOR)),
            ("effective_year", "生效年份", "整数", False, "2026"),
        ],
    },
    "carbon_quotas": {
        "title": "碳配额",
        "desc": "各组织的年度碳配额和已使用量。按「组织 + 年份」幂等：重复导入同一组织同一年份会覆盖，不会新增。"
                "组织用「组织名称」指定即可（系统自动反查 ID），不必手填看不到的 org_id。",
        "fields": [
            ("org_name", "组织名称（优先，须与「组织架构」中的名称一致）", "文本", False, "德耐尔集团"),
            ("org_id", "组织ID（填了组织名称则本列可留空）", "整数", False, "1"),
            ("year", "年份", "整数(YYYY)", True, "2026"),
            ("total_quota_ton", "总配额(吨)", "数值", True, "15000"),
            ("used_ton", "已用(吨)", "数值", True, "8200"),
        ],
    },
    "optimization_tasks": {
        "title": "优化任务",
        "desc": "能效优化任务管理，导入后可在优化任务页面查看。按「任务名称」幂等。",
        "fields": [
            ("title", "任务名称", "文本", True, "空压机变频改造"),
            ("device_group", "设备组", "文本", True, "双螺杆空压机组"),
            ("expected_saving_kwh", "预估节能(kWh/年)", "数值", True, "15000"),
            ("status", "状态", "选项(待执行/执行中/已完成)", True, "待执行"),
        ],
    },
    "org_structure": {
        "title": "组织架构",
        "desc": "企业组织架构树，支持多级组织（用「上级组织名称」表达层级）。按「组织名称」幂等："
                "已存在则更新，不会清空整表；父节点可以是库中已有的，也可以是本次文件里后出现的行。",
        "fields": [
            ("name", "组织名称", "文本", True, "德耐尔集团"),
            ("parent_name", "上级组织名称（根节点留空）", "文本", False, ""),
            ("level", "层级(0=根)", "整数", True, "0"),
        ],
    },
    "energy_flow_config": {
        "title": "能流分析配置",
        "desc": "替换硬编码的能流桑基图流向分配系数。按「流入节点+流出节点」幂等写入（比例请填数字，如 28 表示 28%）",
        "fields": [
            ("from_node", "流入节点", "文本", True, "购入电力"),
            ("to_node", "流出节点", "文本", True, "空压机组"),
            ("ratio_pct", "分配比例(%)", "数值(0-100)", True, "28"),
        ],
    },
    "data_sources": {
        "title": "数据源配置",
        "desc": "管理系统中的所有数据采集来源，包括Excel、MQTT、HTTP、ERP等。导入后可在数据源管理页面查看配置。"
                "按「数据源名称」幂等。",
        "fields": [
            ("source_name", "数据源名称", "文本", True, "1号电表"),
            ("source_type", "数据源类型", "选项(excel/mqtt/http/erp)", True, "excel"),
            ("config", "配置参数(JSON)", "文本", False, '{"note":"Excel人工上传"}'),
            ("status", "状态", "选项(active/inactive)", False, "active"),
            ("remark", "备注", "文本", False, "A车间总进线电表"),
        ],
    },
    # 注：import_logs 已从可导入清单中移除（2026-10-15）——它是系统自动写入的审计表，
    # 手工导入等于伪造审计记录。页面仍可通过「导入记录」区域读取，但不再作为导入目标。
}

TABLE_ORDER = [
    "devices", "device_groups", "org_structure", "production_data", "emission_factors", "carbon_quotas",
    "alarm_rules", "optimization_tasks",
    "suppliers", "supplier_monthly_data", "carbon_trade_prices", "ccer_projects", "energy_flow_config",
    "data_sources",
    "energy_records", "device_energy",
]


def get_schema(table_name):
    """获取指定表的字段定义"""
    return TEMPLATES.get(table_name, None)


def generate_template_excel(table_name):
    """生成指定表的空白导入模板 Excel"""
    schema = get_schema(table_name)
    if not schema:
        return None

    wb = Workbook()
    ws = wb.active
    ws.title = schema["title"]

    # 标题行
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(schema["fields"]))
    title_cell = ws.cell(row=1, column=1, value=f"{schema['title']} — 导入模板")
    title_cell.font = Font(bold=True, size=14, color="FFFFFF")
    title_cell.fill = PatternFill("solid", fgColor="0d7377")
    title_cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 30

    # 说明行
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(schema["fields"]))
    desc_cell = ws.cell(row=2, column=1, value=schema["desc"])
    desc_cell.font = Font(size=10, color="666666")
    desc_cell.alignment = Alignment(wrap_text=True)
    ws.row_dimensions[2].height = 25

    # 表头行
    headers = [f"{f[1]}（{'必填' if f[3] else '选填'}）" for f in schema["fields"]]
    example_row = [f[4] for f in schema["fields"]]

    header_fill = PatternFill("solid", fgColor="e8eaed")
    header_font = Font(bold=True, size=11)
    thin_border = Border(
        left=Side(style='thin', color='cccccc'),
        right=Side(style='thin', color='cccccc'),
        top=Side(style='thin', color='cccccc'),
        bottom=Side(style='thin', color='cccccc'),
    )

    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=3, column=col, value=h)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = thin_border

    # 示例行
    for col, val in enumerate(example_row, 1):
        cell = ws.cell(row=4, column=col, value=val)
        cell.font = Font(size=10, color="999999", italic=True)
        cell.border = thin_border

    # 空数据行（从第5行开始）
    for col in range(1, len(schema["fields"]) + 1):
        cell = ws.cell(row=5, column=col, value="")
        cell.border = thin_border

    # 列宽
    for col in range(1, len(schema["fields"]) + 1):
        ws.column_dimensions[chr(64 + col)].width = max(len(headers[col - 1]) * 2, 18)

    return wb


def parse_and_validate(ws, table_name):
    """解析 Excel 工作表并验证数据"""
    schema = get_schema(table_name)
    if not schema:
        return None, "未知表名"

    fields = schema["fields"]
    start_row = 5  # 数据从第5行开始

    records = []
    errors = []

    for row_idx in range(start_row, ws.max_row + 1):
        record = {}
        row_empty = True
        for col_idx, (field_name, _, field_type, required, _) in enumerate(fields, 1):
            cell_val = ws.cell(row=row_idx, column=col_idx).value
            if cell_val is None or str(cell_val).strip() == "":
                if required:
                    errors.append(f"第{row_idx}行「{field_name}」必填")
                record[field_name] = None
                continue
            row_empty = False
            val = str(cell_val).strip()
            # 类型转换
            # 注意：字段类型可能是 "数值" / "数值(0-100)" / "整数" / "整数(1/0)"，用前缀判断
            if field_type.startswith("数值"):
                # 容错：Excel 里常见 "28%" / "1,234.5" 写法
                v = val.replace(",", "").rstrip("%").strip()
                try:
                    record[field_name] = float(v)
                except ValueError:
                    errors.append(f"第{row_idx}行「{field_name}」应为数值，得到'{val}'")
            elif field_type.startswith("整数"):
                try:
                    record[field_name] = int(float(val))
                except ValueError:
                    errors.append(f"第{row_idx}行「{field_name}」应为整数，得到'{val}'")
            else:
                record[field_name] = val

        if row_empty:
            continue  # 跳过空行
        if not errors:
            records.append(record)

    return records, errors


def _ensure_column(c, table, col, decl):
    """按需加列：已存在则跳过。用于跨实例表结构不一致时兜底（dna 与本地/新租户的 devices 列数不同）。"""
    try:
        c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        return True
    except sqlite3.OperationalError:
        return False  # 列已存在


def _resolve_work_center(c, dept):
    """按部门/车间名取工作中心 id，不存在则新建（code 有唯一约束，冲突时自动加后缀）。"""
    if not dept:
        return None
    row = c.execute("SELECT id FROM work_centers WHERE name=?", (dept,)).fetchone()
    if row:
        return row["id"]
    base = f"WC-{dept}"
    code, i = base, 1
    while c.execute("SELECT id FROM work_centers WHERE code=?", (code,)).fetchone():
        i += 1
        code = f"{base}-{i}"
    c.execute("INSERT INTO work_centers (code, name, level) VALUES (?,?,1)", (code, dept))
    return c.lastrowid


def import_devices(records):
    """设备台账（主数据）— 按 device_code 幂等 upsert。
    与 import_devices.py 脚本的区别：
      1. 不做 DELETE 清空，只更新/新增（重复导入不会翻倍，也不会冲掉手工补录的设备）
      2. 按「使用部门」自动创建/复用工作中心
      3. 跨实例列差异（utilization 等）用 PRAGMA 探测，缺列则按需补
    """
    conn = db(); c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS devices (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        device_code VARCHAR(50) UNIQUE NOT NULL,
        device_name VARCHAR(200) NOT NULL,
        work_center_id INTEGER, rated_power REAL, device_type VARCHAR(100),
        tags TEXT, status VARCHAR(20) DEFAULT 'active', notes TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
    # 兜底补列（dna 已有 utilization；本地/新租户可能没有）
    _ensure_column(c, "devices", "utilization", "REAL")
    conn.commit()

    cols = {r[1] for r in c.execute("PRAGMA table_info(devices)")}
    wc_cache = {}
    count = 0
    for r in records:
        code = (r.get("device_code") or "").strip()
        if not code:
            continue
        dept = (r.get("dept") or "").strip()
        if dept and dept not in wc_cache:
            wc_cache[dept] = _resolve_work_center(c, dept)
        wc_id = wc_cache.get(dept)

        row = c.execute("SELECT id FROM devices WHERE device_code=?", (code,)).fetchone()
        if row:  # 已存在 → 更新
            sets = ["device_name=?", "rated_power=?"]
            vals = [r.get("device_name"), r.get("rated_power")]
            if wc_id is not None and "work_center_id" in cols:
                sets.append("work_center_id=?"); vals.append(wc_id)
            if "device_type" in cols:
                sets.append("device_type=?"); vals.append(r.get("device_type"))
            if "status" in cols and r.get("status"):
                sets.append("status=?"); vals.append(r.get("status"))
            if "notes" in cols:
                sets.append("notes=?"); vals.append(r.get("notes"))
            if "utilization" in cols and r.get("utilization") is not None:
                sets.append("utilization=?"); vals.append(r.get("utilization"))
            vals.append(code)
            c.execute(f"UPDATE devices SET {','.join(sets)} WHERE device_code=?", vals)
        else:  # 新增
            ins_cols = ["device_code", "device_name", "rated_power"]
            ins_vals = [code, r.get("device_name"), r.get("rated_power")]
            if wc_id is not None and "work_center_id" in cols:
                ins_cols.append("work_center_id"); ins_vals.append(wc_id)
            if "device_type" in cols:
                ins_cols.append("device_type"); ins_vals.append(r.get("device_type"))
            if "tags" in cols:
                ins_cols.append("tags")
                ins_vals.append(json.dumps([r["device_type"]], ensure_ascii=False) if r.get("device_type") else None)
            if "status" in cols:
                ins_cols.append("status"); ins_vals.append(r.get("status") or "active")
            if "notes" in cols:
                ins_cols.append("notes"); ins_vals.append(r.get("notes"))
            if "utilization" in cols:
                ins_cols.append("utilization"); ins_vals.append(r.get("utilization"))
            c.execute(f"INSERT INTO devices ({','.join(ins_cols)}) VALUES ({','.join(['?'] * len(ins_cols))})", ins_vals)
        count += 1
    conn.commit(); conn.close()
    return count


def import_device_groups(records):
    """耗能单元导入（按名称幂等 upsert，不再整体清空）"""
    conn = db(); c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS device_groups (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, type TEXT NOT NULL,
        count INTEGER DEFAULT 1, rated_kw REAL, ratio_pct REAL, location TEXT)""")
    conn.commit()
    count = 0
    for r in records:
        name = (r.get("name") or "").strip()
        if not name:
            continue
        unit_type = r.get("unit_type") or "production_unit"
        rated = r.get("rated_kw") or 0
        loc = r.get("location") or ""
        row = c.execute("SELECT id FROM device_groups WHERE name=?", (name,)).fetchone()
        if row:
            c.execute("UPDATE device_groups SET type=?, rated_kw=?, location=? WHERE id=?",
                      (unit_type, rated, loc, row["id"]))
        else:
            c.execute("INSERT INTO device_groups (name, type, rated_kw, location, count) VALUES (?,?,?,?,?)",
                      (name, unit_type, rated, loc, 1))
        count += 1
    conn.commit(); conn.close()
    return count


def import_production_data(records):
    """日产量 — 按 date 幂等。date 上的索引非唯一，INSERT OR REPLACE 不会去重，故显式先删后插。"""
    conn = db(); c = conn.cursor()
    count = 0
    for r in records:
        if not r.get("date"):
            continue
        c.execute("DELETE FROM production_data WHERE date=?", (r["date"],))
        c.execute("INSERT INTO production_data (date, units_produced, daily_output_value) VALUES (?,?,?)",
                  (r["date"], r.get("units_produced"), r.get("daily_output_value")))
        count += 1
    conn.commit(); conn.close()
    return count


def import_energy_records(records):
    """全厂能耗时序 — 按 timestamp 幂等（避免重复导入导致同一时刻多条记录）"""
    conn = db(); c = conn.cursor()
    count = 0
    for r in records:
        if not r.get("timestamp"):
            continue
        c.execute("DELETE FROM energy_records WHERE timestamp=?", (r["timestamp"],))
        c.execute("INSERT INTO energy_records (timestamp, total_energy_kwh, total_active_power_kw, power_factor, compressor_power_kw, milling_power_kw, cnc_power_kw, testbench_power_kw, aux_power_kw, phase_current_a, phase_voltage_v) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (r["timestamp"], r.get("total_energy_kwh"), r.get("total_active_power_kw"),
                   r.get("power_factor"), r.get("compressor_power_kw"), r.get("milling_power_kw"),
                   r.get("cnc_power_kw"), r.get("testbench_power_kw"), r.get("aux_power_kw"),
                   r.get("phase_current_a"), r.get("phase_voltage_v")))
        count += 1
    conn.commit(); conn.close()
    return count


def import_device_energy(records):
    """设备能耗时序 — 按 (timestamp, device_name) 幂等；并按设备名回填 device_id，
    使 idx_de_device_ts(device_id, timestamp) 能真正生效（此前 importer 从不填 device_id）。"""
    conn = db(); c = conn.cursor()
    count = 0
    dev_cache = {}
    for r in records:
        if not r.get("timestamp") or not r.get("device_name"):
            continue
        dn = r["device_name"]
        if dn not in dev_cache:
            # 先按设备名匹配，匹配不到再按设备编码匹配（Excel 里常拿编码当名称填）
            row = c.execute("SELECT id FROM devices WHERE device_name=?", (dn,)).fetchone()
            if not row:
                row = c.execute("SELECT id FROM devices WHERE device_code=?", (dn,)).fetchone()
            dev_cache[dn] = row["id"] if row else None
        c.execute("DELETE FROM device_energy WHERE timestamp=? AND device_name=?", (r["timestamp"], dn))
        c.execute("INSERT INTO device_energy (timestamp, device_name, power_kw, energy_kwh, current_a, voltage_v, power_factor, device_id) VALUES (?,?,?,?,?,?,?,?)",
                  (r["timestamp"], dn, r.get("power_kw"), r.get("energy_kwh"),
                   r.get("current_a"), r.get("voltage_v"), r.get("power_factor"), dev_cache[dn]))
        count += 1
    conn.commit(); conn.close()
    return count


def import_alarm_rules(records):
    """报警规则 — 按 (设备组, 监控指标) 幂等"""
    conn = db(); c = conn.cursor()
    count = 0
    for r in records:
        c.execute("DELETE FROM alarm_rules WHERE device_group=? AND metric=?",
                  (r.get("device_group"), r.get("metric")))
        c.execute("INSERT INTO alarm_rules (device_group, metric, threshold, operator, level, message, enabled) VALUES (?,?,?,?,?,?,?)",
                  (r["device_group"], r["metric"], r["threshold"], r.get("operator", "gt"),
                   r.get("level", "warning"), r.get("message", ""), r.get("enabled", 1)))
        count += 1
    conn.commit(); conn.close()
    return count


def import_suppliers(records):
    """供应商基础信息 — 按 supplier_code 幂等 upsert，并仅在新建时创建 portal 账号。

    ⚠️ 此前用 INSERT OR IGNORE：供应商已存在时整行被静默丢弃，
    用户改了联系人/邮箱重新导入**不生效**，且返回「导入 0 条」让人以为失败。现改为 upsert。
    """
    # 建 portal 账号需要 auth.hash_password；缺依赖时不应拖垮整个供应商导入，降级为只写主表
    try:
        from auth import hash_password
    except Exception as e:
        print(f"[import_suppliers] 无法加载口令哈希模块，本次不创建门户账号：{e}")
        hash_password = None
    conn = db(); c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS suppliers (id INTEGER PRIMARY KEY AUTOINCREMENT, supplier_code VARCHAR(50) UNIQUE, supplier_name VARCHAR(200), contact_person VARCHAR(100), contact_email VARCHAR(200), contact_phone VARCHAR(50), carbon_score REAL DEFAULT 0, carbon_level VARCHAR(10), annual_co2_ton REAL DEFAULT 0, status VARCHAR(20) DEFAULT 'active', source VARCHAR(20) DEFAULT 'manual', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
    c.execute("CREATE TABLE IF NOT EXISTS supplier_users (id INTEGER PRIMARY KEY AUTOINCREMENT, supplier_id INTEGER, username VARCHAR(100) UNIQUE, password_hash VARCHAR(128), api_key VARCHAR(64), must_change_password INTEGER DEFAULT 1, is_active INTEGER DEFAULT 1, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
    count = 0
    for r in records:
        code = (r.get("supplier_code") or "").strip()
        if not code:
            continue
        row = c.execute("SELECT id FROM suppliers WHERE supplier_code=?", (code,)).fetchone()
        if row:
            # 已存在 → 更新（不重建账号）
            c.execute("UPDATE suppliers SET supplier_name=?, contact_person=?, contact_email=? WHERE id=?",
                      (r.get("supplier_name"), r.get("contact_person"), r.get("contact_email"), row["id"]))
            count += 1
            continue
        c.execute("INSERT INTO suppliers (supplier_code, supplier_name, contact_person, contact_email) VALUES (?,?,?,?)",
                  (code, r.get("supplier_name"), r.get("contact_person"), r.get("contact_email")))
        # 仅新建供应商才创建 portal 账号（避免重复导入时反复重置口令）
        if hash_password is None:
            continue
        sid = c.lastrowid
        import random, string
        chars = string.ascii_uppercase + string.ascii_lowercase + string.digits
        pwd = "GP@" + ''.join(random.choice(string.ascii_uppercase) for _ in range(6)) + ''.join(random.choice(string.digits) for _ in range(2))
        c.execute("INSERT INTO supplier_users (supplier_id, username, password_hash) VALUES (?,?,?)",
                  (sid, f"sup_{sid}", hash_password(pwd)))
    conn.commit(); conn.close()
    return count


def import_carbon_trade_prices(records):
    """碳交易价格 — 插入carbon_trade_prices表"""
    conn = db(); c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS carbon_trade_prices (id INTEGER PRIMARY KEY AUTOINCREMENT, trade_date DATE, price REAL, volume INTEGER, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
    count = 0
    for r in records:
        if not r.get("date"):
            continue
        # 按交易日幂等（表上无唯一约束，OR REPLACE 无效）
        c.execute("DELETE FROM carbon_trade_prices WHERE trade_date=?", (r["date"],))
        c.execute("INSERT INTO carbon_trade_prices (trade_date, price, volume) VALUES (?,?,?)",
                  (r["date"], r.get("price"), r.get("volume")))
        count += 1
    conn.commit(); conn.close()
    return count


def import_ccer_projects(records):
    """CCER项目 — 插入ccer_projects表"""
    conn = db(); c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS ccer_projects (id INTEGER PRIMARY KEY AUTOINCREMENT, project_name VARCHAR(200), project_type VARCHAR(100), status VARCHAR(50), estimated_reduction REAL, progress INTEGER, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
    count = 0
    for r in records:
        if not r.get("name"):
            continue
        # 按项目名称幂等
        c.execute("DELETE FROM ccer_projects WHERE project_name=?", (r["name"],))
        c.execute("INSERT INTO ccer_projects (project_name, project_type, status, estimated_reduction, progress) VALUES (?,?,?,?,?)",
                  (r.get("name"), r.get("type"), r.get("status"), r.get("reduction"), r.get("progress")))
        count += 1
    conn.commit(); conn.close()
    return count


def import_emission_factors(records):
    """排放因子 — 按因子名称幂等（表无唯一约束，重复导入会产生多份同名因子）"""
    conn = db(); c = conn.cursor()
    count = 0
    for r in records:
        try:
            fname = r.get("factor_name") or r.get("factor_type")
            if not fname:
                continue
            c.execute("DELETE FROM emission_factors WHERE factor_type=?", (fname,))
            c.execute("INSERT INTO emission_factors (factor_type, value, effective_year) VALUES (?,?,?)",
                      (fname, r.get("value"), r.get("effective_year") or 2026))
            count += 1
        except Exception as e:
            print(f'  ⚠️ emission_factors插入失败: {e}')
    conn.commit(); conn.close()
    return count


def import_carbon_quotas(records):
    """碳配额 — 表上无唯一约束，INSERT OR REPLACE 不会去重，故按 (org_id, year) 显式先删后插。

    org_id 用户在界面上看不到，故支持填「组织名称」：优先用 org_name 反查 org_structure.id，
    查不到才退回 org_id 原值（可为 NULL）。
    """
    conn = db(); c = conn.cursor()
    count = 0
    for r in records:
        org_id = r.get("org_id")
        org_name = (r.get("org_name") or "").strip()
        if org_name:
            try:
                row = c.execute("SELECT id FROM org_structure WHERE name=?", (org_name,)).fetchone()
                if row:
                    org_id = row["id"]
            except Exception:
                pass  # 实例里可能还没有 org_structure 表，退回用 org_id
        c.execute("DELETE FROM carbon_quotas WHERE org_id IS ? AND year=?", (org_id, r.get("year")))
        c.execute("INSERT INTO carbon_quotas (org_id, year, total_quota_ton, used_ton) VALUES (?,?,?,?)",
                  (org_id, r.get("year"), r.get("total_quota_ton"), r.get("used_ton")))
        count += 1
    conn.commit(); conn.close()
    return count


def import_optimization_tasks(records):
    """优化任务 — 按任务名称幂等（同一任务重复导入不新增）"""
    conn = db(); c = conn.cursor()
    count = 0
    for r in records:
        if r.get("title"):
            c.execute("DELETE FROM optimization_tasks WHERE title=?", (r["title"],))
        c.execute("INSERT INTO optimization_tasks (title, device_group, expected_saving_kwh, status) VALUES (?,?,?,?)",
                  (r["title"], r["device_group"], r["expected_saving_kwh"], r["status"]))
        count += 1
    conn.commit(); conn.close()
    return count


def import_supplier_monthly_data(records):
    """供应商月度能耗数据 — 只存原始统计值，不存评分"""
    conn = db(); c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS supplier_carbon_data (id INTEGER PRIMARY KEY AUTOINCREMENT, supplier_code VARCHAR(50), supplier_id INTEGER, report_month DATE, production_units INTEGER DEFAULT 0, electricity_kwh REAL DEFAULT 0, natural_gas_m3 REAL DEFAULT 0, steam_ton REAL DEFAULT 0, water_ton REAL DEFAULT 0, diesel_l REAL DEFAULT 0, gasoline_l REAL DEFAULT 0, coal_ton REAL DEFAULT 0, compressed_air_m3 REAL DEFAULT 0, calculated_co2_kg REAL DEFAULT 0, carbon_score REAL DEFAULT 0, carbon_level VARCHAR(10), notes TEXT, data_source VARCHAR(20) DEFAULT 'excel', submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE(supplier_code, report_month))")
    count = 0
    # 排放因子（系统统一配置，唯一出口 defaults.py；注意柴油/汽油此处为**按升**口径）
    factors = SUPPLIER_FACTORS
    for r in records:
        # 计算碳排放（kg CO2）
        co2 = 0.0
        for field, factor in factors.items():
            val = r.get(field, 0) or 0
            co2 += float(val) * factor
        # 碳评分 = 基础分(100) - 排放强度系数
        units = r.get("production_units", 1) or 1
        intensity = co2 / float(units)  # kgCO2/件
        score = max(0, min(100, round(100 - intensity * 0.5, 1)))
        level = "A" if score >= 80 else ("B" if score >= 60 else ("C" if score >= 40 else "D"))
        # 查找对应的 supplier_id
        sid = None
        srow = c.execute("SELECT id FROM suppliers WHERE supplier_code=?", (r["supplier_code"],)).fetchone()
        if srow: sid = srow['id']
        c.execute("""INSERT OR REPLACE INTO supplier_carbon_data
            (supplier_code, supplier_id, report_month, production_units, electricity_kwh, natural_gas_m3,
             steam_ton, water_ton, diesel_l, gasoline_l, coal_ton, compressed_air_m3,
             calculated_co2_kg, carbon_score, carbon_level, notes, data_source)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (r["supplier_code"], sid, r["report_month"] + "-01", r.get("production_units", 0),
                   r.get("electricity_kwh", 0), r.get("natural_gas_m3", 0),
                   r.get("steam_ton", 0), r.get("water_ton", 0),
                   r.get("diesel_l", 0), r.get("gasoline_l", 0),
                   r.get("coal_ton", 0), r.get("compressed_air_m3", 0),
                   round(co2, 2), score, level, r.get("notes", ""), "excel"))
        count += 1
    conn.commit(); conn.close()
    return count


def import_org_structure(records):
    """组织架构 — 按「组织名称」幂等 upsert（**不再 DELETE 全表**）。
    两遍处理：第一遍保证所有节点存在（按名称去重，同名后者覆盖），第二遍统一解析父子关系。
    这样父节点既可以是库里已有的，也可以是本批次里后出现的行，且不产生孤儿节点。"""
    conn = db(); c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS org_structure (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name VARCHAR(100) NOT NULL,
        parent_id INTEGER, level INTEGER DEFAULT 0)""")
    conn.commit()
    count = 0
    seen = set()
    # 第一遍：确保节点存在
    for r in records:
        name = (r.get("name") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        level = r.get("level")
        if level is None:
            level = 0
        row = c.execute("SELECT id FROM org_structure WHERE name=?", (name,)).fetchone()
        if row:
            c.execute("UPDATE org_structure SET level=? WHERE id=?", (level, row["id"]))
        else:
            c.execute("INSERT INTO org_structure (name, level) VALUES (?,?)", (name, level))
        count += 1
    conn.commit()
    # 第二遍：解析父子关系
    for r in records:
        name = (r.get("name") or "").strip()
        if not name:
            continue
        pn = (r.get("parent_name") or "").strip()
        parent_id = None
        if pn:
            prow = c.execute("SELECT id FROM org_structure WHERE name=?", (pn,)).fetchone()
            if prow:
                parent_id = prow["id"]
        c.execute("UPDATE org_structure SET parent_id=? WHERE name=?", (parent_id, name))
    conn.commit(); conn.close()
    return count


def import_energy_flow_config(records):
    """能流分析配置 — 落库（此前只写 JSON 文件，导致导入页永远显示「需导入」，用户以为没成功）
    按 (流入节点, 流出节点) 幂等写入。"""
    conn = db(); c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS energy_flow_config (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        from_node VARCHAR(100) NOT NULL, to_node VARCHAR(100) NOT NULL,
        ratio_pct REAL NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(from_node, to_node))""")
    conn.commit()
    count = 0
    for r in records:
        if not r.get("from_node") or not r.get("to_node"):
            continue
        c.execute("INSERT OR REPLACE INTO energy_flow_config (from_node, to_node, ratio_pct) VALUES (?,?,?)",
                  (r["from_node"], r["to_node"], r.get("ratio_pct") or 0))
        count += 1
    conn.commit(); conn.close()
    return count


def import_data_sources(records):
    """数据源配置 — 按 source_name 幂等写入（表可能不存在，先 ensure 建表）"""
    conn = db(); c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS data_sources (id INTEGER PRIMARY KEY AUTOINCREMENT, source_name VARCHAR(100) UNIQUE, source_type VARCHAR(50), config TEXT, status VARCHAR(20) DEFAULT 'active', last_data_at TIMESTAMP, remark TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
    conn.commit()
    count = 0
    for r in records:
        if not r.get("source_name"):
            continue
        config_json = r.get("config") or "{}"
        if isinstance(config_json, str):
            try: json.loads(config_json)
            except Exception: config_json = "{}"
        c.execute("DELETE FROM data_sources WHERE source_name=?", (r["source_name"],))
        c.execute("INSERT INTO data_sources (source_name, source_type, config, status, remark) VALUES (?,?,?,?,?)",
                  (r["source_name"], r.get("source_type", "excel"), config_json,
                   r.get("status", "active"), r.get("remark", "")))
        count += 1
    conn.commit(); conn.close()
    return count


def ensure_import_logs_table():
    conn = db(); c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS import_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        table_name VARCHAR(50), file_name VARCHAR(200), records_imported INTEGER DEFAULT 0,
        status VARCHAR(20), error_message TEXT, imported_by VARCHAR(50),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
    conn.commit(); conn.close()


def log_import(table_name, file_name, records_imported, status,
               error_message="", imported_by="管理员"):
    """记录一次导入操作（成功/失败都留痕），供数据导入页与审计查询。"""
    try:
        ensure_import_logs_table()
        conn = db(); c = conn.cursor()
        c.execute("""INSERT INTO import_logs (table_name, file_name, records_imported, status,
                     error_message, imported_by, created_at) VALUES (?,?,?,?,?,?,?)""",
                  (table_name, file_name, int(records_imported or 0), status,
                   str(error_message or "")[:500], imported_by,
                   datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        conn.commit(); conn.close()
    except Exception as e:
        print(f"[log_import] 写导入日志失败: {e}")


def list_import_logs(limit=20):
    try:
        ensure_import_logs_table()
        conn = db(); c = conn.cursor()
        rows = c.execute("""SELECT * FROM import_logs ORDER BY id DESC LIMIT ?""", (limit,)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception as e:
        print(f"[list_import_logs] 读取导入日志失败: {e}")
        return []


IMPORTERS = {
    "devices": import_devices,
    "device_groups": import_device_groups,
    "production_data": import_production_data,
    "energy_records": import_energy_records,
    "device_energy": import_device_energy,
    "alarm_rules": import_alarm_rules,
    "suppliers": import_suppliers,
    "carbon_trade_prices": import_carbon_trade_prices,
    "ccer_projects": import_ccer_projects,
    "emission_factors": import_emission_factors,
    "carbon_quotas": import_carbon_quotas,
    "optimization_tasks": import_optimization_tasks,
    "supplier_monthly_data": import_supplier_monthly_data,
    "org_structure": import_org_structure,
    "energy_flow_config": import_energy_flow_config,
    "data_sources": import_data_sources,
}


# 模板 key 与实际落库表名不一致的映射
REAL_TABLE_OF = {"supplier_monthly_data": "supplier_carbon_data"}


def list_importable_tables():
    """列出所有可导入的表，并带真实落库表的当前行数（供前端显示真实状态，替代硬编码判断）

    注：曾尝试用 `MAX(rowid)` 近似行数（SQLite 对裸 MAX(rowid) 是 O(1)），
    但本库历史上有大量「删除后重插」，rowid 与实际行数偏差 +600%~+1100%（实测 dna），
    显示出来是错的，故保留精确 COUNT(*)。实测 16 张表合计 dna 395ms / demo 55ms，本就不是瓶颈。
    """
    result = []
    conn = db(); c = conn.cursor()
    existing = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for key in TABLE_ORDER:
        t = TEMPLATES[key]
        real = REAL_TABLE_OF.get(key, key)
        row_count = None
        if real in existing:
            try:
                row_count = c.execute(f"SELECT COUNT(*) FROM {real}").fetchone()[0]
            except Exception:
                row_count = None
        result.append({
            "table_name": key,
            "title": t["title"],
            "desc": t["desc"],
            "field_count": len(t["fields"]),
            "target_table": real,
            "table_exists": real in existing,
            "row_count": row_count,
        })
    conn.close()
    return result


def import_excel(file_path, table_name):
    """导入 Excel 文件到指定表"""
    schema = get_schema(table_name)
    if not schema:
        return None, f"不支持的表名：{table_name}，支持的：{list(TEMPLATES.keys())}"

    try:
        wb = load_workbook(file_path)
        ws = wb.active
    except Exception as e:
        return None, f"Excel 文件解析失败：{str(e)}"

    records, errors = parse_and_validate(ws, table_name)
    if errors:
        return None, errors

    if not records:
        return None, "Excel 中没有有效数据行"

    importer = IMPORTERS.get(table_name)
    if not importer:
        return None, f"未找到 {table_name} 的导入处理器"

    try:
        count = importer(records)
        return {"imported": count, "table": table_name, "title": schema["title"]}, None
    except Exception as e:
        return None, f"导入 {table_name} 失败：{str(e)}"
