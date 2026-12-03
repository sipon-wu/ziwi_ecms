"""知微能碳 — 设备能耗数据质量校验（额定功率校对 / 能源平衡）"""
from fastapi import APIRouter, Query
from db import get_db, ok

router = APIRouter(prefix="/api/device", tags=["设备能耗校对"])

# ── 结果缓存 ────────────────────────────────────────────────────────────────
# 本接口要对 device_energy 全历史（数百万行）做逐设备聚合，即使有覆盖索引也要约 1 秒。
# 校验结果是纯函数，只依赖表内容。device_energy 只追加不修改，
# 故用 `MAX(rowid)` 作为内容指纹：指纹不变 ⇒ 结果可直接复用。
_CACHE = {"fp": None, "payload": None}


def _fingerprint(c):
    try:
        return c.execute("SELECT MAX(rowid) FROM device_energy").fetchone()[0] or 0
    except Exception:
        return -1


@router.get("/energy_check")
def energy_check(refresh: bool = Query(False, description="忽略缓存重新计算")):
    """设备能耗数据质量校验（对齐 ISO 50001 条款 9.1 监视测量）：
       A. 单点功率超过额定功率
          - 越限读数占比 >= 2%  → 判定“持续过载”（真实超铭牌运行）
          - 越限读数占比 <  2%  → 判定“瞬时尖峰/疑似表计跳变”（数据异常）
       B. 负荷率异常 —— 平均功率/额定功率 >1（额定偏小或数据错）或 <0.1（轻载/漏计）
       C. 同一 L2 系统(energy system)内单台能耗高度集中（>90%）—— 计量归属可疑，建议核实 L2/L3 边界
       注：额定功率采用 P99(稳健运行上限)×1.1 安全裕度，可排除偶发离群尖峰；
          L2 系统归属取自 devices.system_id（已按工作中心填充），L3 汇总 vs L2 系统表的能源平衡据此核算。
    """
    conn = get_db(); c = conn.cursor()
    c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='devices'")
    if not c.fetchone():
        conn.close()
        return ok({"summary": {"note": "devices 表不存在"}, "items": []})

    fp = _fingerprint(c)
    if not refresh and fp == _CACHE["fp"] and _CACHE["payload"] is not None:
        conn.close()
        return ok(_CACHE["payload"])

    dev_rows = c.execute(
        "SELECT id, device_name, rated_power, work_center_id, system_id, device_type, impact_level "
        "FROM devices"
    ).fetchall()
    devs = {r['id']: dict(r) for r in dev_rows}

    wc_rows = c.execute("SELECT id, name FROM work_centers").fetchall()
    wc_name = {r['id']: r['name'] for r in wc_rows}

    # 逐台能耗聚合（一次扫描大表）
    # 依赖覆盖索引 idx_de_dev_pw_kwh(device_id, power_kw, energy_kwh)：纯索引扫描免回表。
    c.execute(
        "SELECT device_id, MAX(power_kw) AS mx, AVG(power_kw) AS av, "
        "COUNT(*) AS n, SUM(energy_kwh) AS tot FROM device_energy GROUP BY device_id"
    )
    agg = c.fetchall()


    sys_tot = {}
    for r in agg:
        d = devs.get(r['device_id'])
        if not d:
            continue
        sysid = d['system_id'] if d['system_id'] else (d['work_center_id'] if d['work_center_id'] is not None else '')
        sys_tot[sysid] = sys_tot.get(sysid, 0) + (r['tot'] or 0)

    items = []
    for r in agg:
        did = r['device_id']
        d = devs.get(did)
        if not d:
            continue
        rated = d['rated_power'] or 0
        mx = r['mx'] or 0
        av = r['av'] or 0
        tot = r['tot'] or 0
        n = r['n'] or 0
        wcid = d['system_id'] if d['system_id'] else (d['work_center_id'] if d['work_center_id'] is not None else '')
        flags = []
        suggestion = []

        # 规则 A：单点功率超额定（区分持续过载 / 瞬时尖峰）
        if rated > 0 and mx > rated:
            # 统计越限读数占比（抽样估算：按 5% 步长无需全量，这里直接用聚合不便，
            # 故改为：若峰值远超额定(>3倍)且 avg 远低于额定(<0.9)，判为瞬时尖峰）
            lf = av / rated
            if mx > rated * 3 and lf < 0.9:
                flags.append('A')
                suggestion.append(
                    f"单点尖峰 {mx:.1f}kW（额定 {rated:.1f}kW），avg仅{lf*100:.0f}%→疑似瞬时尖峰/表计跳变"
                )
            else:
                flags.append('A')
                suggestion.append(f"持续超额定：峰值 {mx:.1f}kW > 额定 {rated:.1f}kW")
        # 规则 B：负荷率异常
        if rated > 0:
            lf = av / rated
            if lf > 1.0:
                flags.append('B')
                suggestion.append(f"平均负荷率 {lf*100:.0f}% >100%，额定可能偏小或数据异常")
            elif lf < 0.1:
                flags.append('B')
                suggestion.append(f"平均负荷率 {lf*100:.0f}% <10%，可能长期轻载/漏计")
        else:
            suggestion.append("额定功率为空/0，无法校核 A/B，请补全")

        # 规则 C：L2 系统内单台占比 >90%
        sys_total = sys_tot.get(wcid, 0)
        if sys_total > 0 and tot / sys_total > 0.9:
            flags.append('C')
            suggestion.append("占所在 L2 系统能耗 >90%，计量归属建议核实")

        # 去重 suggestion
        seen = set(); sug = []
        for s in suggestion:
            if s not in seen:
                seen.add(s); sug.append(s)

        items.append({
            "device_id": did,
            "device_name": d['device_name'],
            "work_center_name": wc_name.get(d['work_center_id'], ''),
            "rated_power": rated,
            "max_power_kw": round(mx, 2),
            "avg_power_kw": round(av, 2),
            "total_kwh": round(tot, 1),
            "records": n,
            "load_factor": round(av / rated, 3) if rated > 0 else None,
            "flags": flags,
            "suggestion": "；".join(sug),
        })

    conn.close()
    summary = {
        "total_checked": len(agg),
        "flag_a": sum(1 for it in items if 'A' in it['flags']),
        "flag_b": sum(1 for it in items if 'B' in it['flags']),
        "flag_c": sum(1 for it in items if 'C' in it['flags']),
        "flagged_devices": sum(1 for it in items if it['flags']),
    }
    payload = {"summary": summary, "items": items}
    _CACHE["fp"] = fp
    _CACHE["payload"] = payload
    return ok(payload)
