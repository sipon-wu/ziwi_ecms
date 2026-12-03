"""知微能碳管理系统 — 数据库连接管理"""
import sqlite3, os
from config import DB_TYPE, SQLITE_PATH
# 碳核算常量统一从 defaults.py 出口；此处再导出一次是为了兼容历史
# `from db import CF, COAL` 的大量调用点（analysis / dashboard / bigscreen）。
from defaults import CF, COAL  # noqa: F401

DB = SQLITE_PATH


def get_db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def ok(data=None, msg="success", code=0):
    return {"code": code, "message": msg, "data": data}


def err(msg="error"):
    return {"code": 1, "message": msg, "data": None}


# 常用常数：已移入 defaults.py（唯一出口），此处不再重复定义。
#   CF    电网排放因子 kgCO2/kWh  → defaults.ELECTRICITY_FACTOR
#   COAL  折标煤系数 kgce/kWh     → defaults.COAL_TCE
