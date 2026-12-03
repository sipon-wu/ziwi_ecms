# -*- coding: utf-8 -*-
"""
知微能碳 — 全局缺省系数（唯一出口 / single source of truth）

为什么会有这个文件
------------------
2026-10-19 核查发现：碳核算因子此前硬编码散落在**四处**：
    1) db.py 的 CF / COAL 常量
    2) routers/carbon.py 重复定义了一次 CF
    3) routers/carbon.py 的 ALL_TYPES 里又内嵌一整套「能源类型→因子」表
    4) data_import.py 的供应商报表因子字典
而 `emission_factors` 表虽然建了、也导了数据，**代码根本不读它** ——
导入该表不会改变任何计算结果。要改因子，只能改这里的代码常量。

口径（2026-10-19 拍板：采用国内通用缺省值，不再向客户索取）
------------------------------------------------------------
    电力      生态环境部《2023 年电力二氧化碳排放因子》公告 2025 年第 47 号
              全国平均值 0.5306 kgCO2/kWh
              （2022 为 0.5366，2021 为 0.5568 —— 旧值勿再用）
    化石燃料  GB/T 46053-2025 表 A.1；液体燃料按体积口径另见下方注释
    折标煤    GB/T 2589-2020（当量值）
    水        0.298 kgCO2/t（自来水处理与输送常用缺省值）

⚠️ 两处易混口径，勿混用：
    - 电力**二氧化碳排放因子** 0.5306 kgCO2/kWh   ← 范围 2 核算用（本项目用这个）
    - 电力**碳足迹因子** 0.5777 kgCO2e/kWh（2024）← 产品碳足迹用，不是这个
"""

# ================================================================ 基础常量
# 全国电网平均二氧化碳排放因子（kgCO2/kWh）
ELECTRICITY_FACTOR = 0.5306

# 折标煤系数（kgce/kWh，当量值）
# 注意：当前仅 analysis.py 的「综合能耗(吨标煤)」用它对**电**折算，
#       气/蒸汽/水未参与加总 —— 该指标实为「总电耗折标煤」，非全能源综合能耗。
COAL_TCE = 0.1229


# ================================================================ 能源类型注册表
# (key, 显示名, 计量单位, 排放因子 kgCO2/单位)
# 🔴 这是系统**实际使用的口径**：柴油/汽油按「升(L)」、煤/水/蒸汽按「吨」，
#    与采购单据和现场仪表一致。不要用按 kg 的教科书值替换这里。
ENERGY_TYPES = [
    ("electricity",    "电力",      "kWh", ELECTRICITY_FACTOR),
    ("diesel",         "柴油",      "L",   2.63),
    ("gasoline",       "汽油",      "L",   2.30),
    ("natural_gas",    "天然气",     "m³",  2.1622),
    ("water",          "水",        "吨",  0.298),
    ("steam",          "蒸汽",      "吨",  276.0),
    ("heat",           "热力",      "GJ", 0.0),
    ("coal",           "煤炭",      "吨",  1900.3),
    ("lpg",            "LPG",      "kg", 1.76),
    ("compressed_air", "压缩空气",   "m³",  0.0),
]

# 便捷索引
ENERGY_FACTOR = {k: f for k, _, _, f in ENERGY_TYPES}
ENERGY_LABEL = {k: (zh, unit) for k, zh, unit, _ in ENERGY_TYPES}


# ================================================================ 按质量口径（参考值）
# GB/T 46053-2025 表 A.1 原值，单位为 kgCO2/kg 或 kgCO2/m³。
# 仅供对外说明 / 报表换算参考，**不参与系统现算**（现算走 ENERGY_TYPES 的体积口径）。
MASS_FACTORS = {
    "diesel": 3.0987,    # kgCO2/kg（÷0.84 ≈ 2.60 kgCO2/L，与 ENERGY_TYPES 一致）
    "gasoline": 2.9277,  # kgCO2/kg（÷0.745 ≈ 2.18 kgCO2/L）
}


# ================================================================ 供应商月度报表口径
# 字段名带单位后缀，与 data_import.import_supplier_monthly_data 的入参一一对应。
# 说明：此前该处水因子写 0（不计碳），与 carbon.py 的 0.298 不一致；
#       2026-10-19 统一到 0.298。煤炭由 2060 调整为通用值 1900.3。
SUPPLIER_FACTORS = {
    "electricity_kwh": ENERGY_FACTOR["electricity"],
    "natural_gas_m3": ENERGY_FACTOR["natural_gas"],
    "steam_ton": ENERGY_FACTOR["steam"],
    "diesel_l": ENERGY_FACTOR["diesel"],
    "gasoline_l": ENERGY_FACTOR["gasoline"],
    "coal_ton": ENERGY_FACTOR["coal"],
    "compressed_air_m3": ENERGY_FACTOR["compressed_air"],
    "water_ton": ENERGY_FACTOR["water"],
}


# ================================================================ 兼容别名
# 历史代码从 db.py 导入 CF / COAL，保留同名以避免大面积改动。
CF = ELECTRICITY_FACTOR
COAL = COAL_TCE
EMISSION_FACTORS = ENERGY_FACTOR  # 旧名，等价于 ENERGY_FACTOR


def factor(energy_type: str) -> float:
    """取某能源类型的排放因子；未登记的能源类型返回 0（不参与碳排）。"""
    return float(ENERGY_FACTOR.get(energy_type, 0.0))


def all_factors() -> dict:
    """返回可落库的因子清单（保留 0 值项，便于表结构一致）。"""
    return dict(ENERGY_FACTOR)
