"""
能源数据全量重算（季节性 + 按实际月值等比拆日）
- 通用工具：DB 路径作为位置参数传入，可对任意租户库运行(已在 dna / 主站复用)
- 电量月值 = 62550 × 季节系数(夏高冬低，6/7/8月=1.05/1.10/1.08)；燃料 柴油4500/汽油100/水1000 按实际月值
- 每月按 工作日1.0 / 周末0.5 权重等比拆成每日(daily_energy)
- 电量同时生成 energy_records(5分钟) 与 device_energy(按设备额定功率×稼动率分摊, 8:00-17:00 生产, 午休低载)
用法: python3 regen_seasonal.py <DB_PATH> [--start 2026-01-01] [--end 2026-08-31] [--dry-run]
"""
import sqlite3, random, os, argparse, sys
from datetime import datetime, timedelta

SEASONAL = {1:0.93,2:0.90,3:0.96,4:1.00,5:1.00,6:1.05,7:1.10,8:1.08,9:1.00,10:0.97,11:0.94,12:0.92}
BASE_ELEC = 62550.0          # 电量月基准 kWh（再乘季节系数）
FUEL = {'diesel':4500.0,'gasoline':100.0,'water':1000.0}
ET_META = {
    'electricity':{'unit':'kWh','scope':'scope2','decompose':'follow_electricity'},
    'diesel':     {'unit':'L','scope':'scope1','decompose':'follow_electricity'},
    'gasoline':   {'unit':'L','scope':'scope1','decompose':'follow_electricity'},
    'water':      {'unit':'ton','scope':'scope1','decompose':'follow_electricity'},
}
SLOTS = [(h,m) for h in range(24) for m in range(0,60,5)]
WORK_SLOTS = [(h,m) for h in range(8,18) for m in range(0,60,5)]
LUNCH = {(12,m) for m in range(0,60,5)}

def load_shape():
    raw=[]
    for h,m in SLOTS:
        if 8<=h<12: bp=3300
        elif 12<=h<13: bp=1800
        elif 13<=h<18: bp=3600
        elif 18<=h<22: bp=2200
        else: bp=1500
        raw.append(bp)
    s=sum(raw); return [x/s for x in raw]
SHAPE = load_shape()

def month_days(y,m):
    if m==12: return 31
    return (datetime(y,m+1,1)-datetime(y,m,1)).days

def day_weights(y,m):
    w=[]
    for d in range(1,month_days(y,m)+1):
        wd=datetime(y,m,d).weekday()
        w.append(1.0 if wd<5 else 0.5)
    return w

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('db')
    ap.add_argument('--start',default='2026-01-01')
    ap.add_argument('--end',default='2026-08-31')
    ap.add_argument('--dry-run',action='store_true')
    args=ap.parse_args()
    start=datetime.strptime(args.start,'%Y-%m-%d')
    end=datetime.strptime(args.end,'%Y-%m-%d')

    conn=sqlite3.connect(args.db); conn.row_factory=sqlite3.Row; c=conn.cursor()
    devices=c.execute("SELECT id,device_name,rated_power,COALESCE(utilization,0.4) util FROM devices WHERE rated_power>0").fetchall()
    weights=[d['rated_power']*d['util'] for d in devices]; tw=sum(weights) or 1
    conn.close()

    like_s=f"{args.start} 00:00"; like_e=f"{args.end} 23:55"
    print(f"[*] 范围 {args.start}~{args.end}  dry={args.dry_run}")
    if not args.dry_run:
        conn=sqlite3.connect(args.db); c=conn.cursor()
        c.execute("DELETE FROM daily_energy WHERE date>=? AND date<=?",(args.start,args.end))
        c.execute("DELETE FROM energy_records WHERE timestamp>=? AND timestamp<=?",(like_s,like_e))
        c.execute("DELETE FROM device_energy WHERE timestamp>=? AND timestamp<=?",(like_s,like_e))
        conn.commit(); conn.close()
        print("[*] 已清空旧数据")

    day=start; rows_de=[]; rows_er=[]; rows_daily=[]
    while day<=end:
        y,m=day.year,day.month; d=day.day
        seasonal=SEASONAL[m]
        elec_month=BASE_ELEC*seasonal
        w=day_weights(y,m); tot=sum(w); dw=w[d-1]
        # daily_energy 各品种
        elec_day=elec_month*dw/tot
        rows_daily.append((f"{day:%Y-%m-%d}",'electricity',round(elec_day,2),'kWh','scope2','purchased','actual','follow_electricity','actual','regen','月值62550×季节系数'))
        for et,tot_v in FUEL.items():
            v=tot_v*dw/tot
            meta=ET_META[et]
            rows_daily.append((f"{day:%Y-%m-%d}",et,round(v,2),meta['unit'],meta['scope'],'purchased','actual',meta['decompose'],'actual','regen','月值柴油4500/汽油100/水1000'))
        # energy_records: 288 点
        random.seed(int(day.strftime('%Y%m%d')))
        er=[]
        for i,(h,mm) in enumerate(SLOTS):
            frac=SHAPE[i]*(1+(random.random()-0.5)*0.04)
            kwh=elec_day*frac; p=kwh*12; pf=round(0.90+random.random()*0.08,2)
            er.append((f"{day:%Y-%m-%d} {h:02d}:{mm:02d}",round(kwh,2),round(p,2),pf))
        rows_er+=er
        # device_energy: 生产时段按设备权重分摊
        per_dev=[(d,dev,elec_day*(weights[i]/tw)) for i,dev in enumerate(devices)]
        for dev,ddaily in [(x[1],x[2]) for x in per_dev]:
            ps=ddaily/len(WORK_SLOTS)
            for (h,mm) in WORK_SLOTS:
                f=0.12 if (h,mm) in LUNCH else 1.0
                pw=ps*12*f*(1+(random.random()-0.5)*0.05)
                rows_de.append((f"{day:%Y-%m-%d} {h:02d}:{mm:02d}",dev['device_name'],round(pw,2),round(pw*5/60,2),round(pw/(1.732*0.38*0.9),1),round(375+random.random()*10,1),round(0.85+random.random()*0.12,2),dev['id']))
        day+=timedelta(days=1)

    print(f"[*] 待写: daily_energy={len(rows_daily)} energy_records={len(rows_er)} device_energy={len(rows_de)}")
    if args.dry_run:
        return
    conn=sqlite3.connect(args.db); c=conn.cursor()
    c.executemany("INSERT INTO daily_energy (date,energy_type,value,unit,scope,source_type,generation_method,decomposition_method,quality_flag,data_source,notes) VALUES (?,?,?,?,?,?,?,?,?,?,?)",rows_daily)
    c.executemany("INSERT INTO energy_records (timestamp,total_energy_kwh,total_active_power_kw,power_factor) VALUES (?,?,?,?)",rows_er)
    c.executemany("INSERT INTO device_energy (timestamp,device_name,power_kw,energy_kwh,current_a,voltage_v,power_factor,device_id) VALUES (?,?,?,?,?,?,?,?)",rows_de)
    conn.commit()
    # 校验
    chk=c.execute("SELECT substr(date,1,7) ym,energy_type,ROUND(SUM(value),1) FROM daily_energy WHERE date>=? AND date<=? GROUP BY ym,energy_type ORDER BY ym,energy_type",(args.start,args.end)).fetchall()
    conn.close()
    print("[*] 校验 daily_energy 月值:")
    for r in chk: print(f"    {r[0]} {r[1]:10s} {r[2]}")

if __name__=='__main__':
    main()
