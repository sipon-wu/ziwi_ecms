#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ECMS 生产后端部署（按 CVM 现有部署形态重建）

CVM 运行时事实（2026-12-03 实测 systemctl cat）：
  demo  /var/www/demo/ecms-backend   127.0.0.1:8088  ecms.service            无额外 Environment
  dna   /var/www/dna/ecms-backend    127.0.0.1:8089  dna-ecms-backend.service  LICENSE_DIR / INSTANCE_DOMAIN
  xgn   /var/www/xgn/ecms-backend    127.0.0.1:8082  xgn-ecms-backend.service  + SQLITE_PATH
  python: /usr/bin/python3 (3.10.12)，无 venv，依赖在系统 site-packages
  启动: python3 -m uvicorn main:app --host 127.0.0.1 --port <port>

设计原则：
  1. 默认 dry-run，只比对 sha256，不写任何东西；--apply 才上传 + 重启服务。
  2. 只走 systemctl restart <unit>，绝不 pkill/fuser，避免误杀其他租户实例。
  3. 逐文件 sha256：上传前比对、上传后复验，任一不一致立即中止且不重启。
  4. 覆盖前把远端旧文件备份到 /root/ecms_backup/deploy/<tenant>_<时间戳>/（保留相对路径）。
     ⚠️ 备份目录刻意放在后端目录**之外**：ecms_sync_check.sh 会 os.walk 整个后端目录做同源比对，
        备份放在树内（旧做法 <后端目录>/.deploy_bak.<ts>/）会被当成"某环境独有文件"而每早误报
        （2026-12-04 踩过，目录名是 _bak 不含 ".bak"，哨兵旧规则拦不住）。
  5. 永不触碰：energy_data.db*、license/license.key、*.log、__pycache__、*.bak.*
  6. 二进制原样传输，不做行尾转换；仅行尾不同（CRLF/LF）的文件标记 [EOL] 并跳过。

用法：
  python deploy_backend.py --tenant demo                 # 预演（默认）
  python deploy_backend.py --tenant demo --apply         # 真实部署
  python deploy_backend.py --tenant dna --apply --only routers/carbon.py
"""
import argparse
import hashlib
import os
import sys
import tempfile
import time

try:
    import paramiko
except ImportError:
    sys.exit("缺少 paramiko：请用 C:/Python314/python.exe 运行（自带 paramiko）")

HOST = os.environ.get("ECMS_HOST", "193.112.163.147")
USER = os.environ.get("ECMS_USER", "root")
KEY = os.path.expanduser(os.environ.get("ECMS_KEY", "~/.ssh/id_ed25519"))
SRC_DEFAULT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend")

TENANTS = {
    "demo": {"dir": "/var/www/demo/ecms-backend", "port": 8088,
             "svc": "ecms.service", "domain": "https://ziwi.cn/demo/ecms/"},
    "dna": {"dir": "/var/www/dna/ecms-backend", "port": 8089,
            "svc": "dna-ecms-backend.service", "domain": "https://dna.ecms.ziwi.cn/"},
    "xgn": {"dir": "/var/www/xgn/ecms-backend", "port": 8082,
            "svc": "xgn-ecms-backend.service", "domain": "https://yzxgn.ecms.ziwi.cn/"},
}

EXCLUDE_DIRS = {"__pycache__", ".git", "node_modules", "import_data", ".deploy_bak"}
EXCLUDE_SUFFIX = (".pyc", ".db", ".db-wal", ".db-shm", ".log", ".pyo")
EXCLUDE_NAME_KEY = ("license.key", ".env")
EXCLUDE_MARK = (".bak.",)
INCLUDE_SUFFIX = (".py", ".sql", ".json", ".pem", ".md", ".txt", ".sh")

# 备份根目录：必须在后端目录之外，否则会污染同源哨兵的 os.walk 比对（见文件头第 4 条）
BAK_ROOT = os.environ.get("ECMS_BAK_ROOT", "/root/ecms_backup/deploy")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def norm_sha256(path):
    """把 CRLF 归一成 LF 后求 sha，用于识别"仅行尾不同"。"""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def should_ship(rel):
    parts = rel.split("/")
    if any(p in EXCLUDE_DIRS for p in parts[:-1]):
        return False
    name = parts[-1]
    if name.endswith(EXCLUDE_SUFFIX):
        return False
    if any(k in name for k in EXCLUDE_NAME_KEY):
        return False
    if any(m in name for m in EXCLUDE_MARK):
        return False
    return name.endswith(INCLUDE_SUFFIX)


def collect_local(src):
    out = {}
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
        for fn in files:
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, src).replace("\\", "/")
            if should_ship(rel):
                out[rel] = full
    return out


def sh(ssh, cmd, timeout=120):
    _, o, e = ssh.exec_command(cmd, timeout=timeout)
    out = o.read().decode("utf-8", "replace")
    err = e.read().decode("utf-8", "replace")
    rc = o.channel.recv_exit_status()
    return rc, out, err


def put_list(ssh, rels):
    """把远端文件清单写到 CVM 的 /tmp，供 while read 复用。"""
    local = os.path.join(tempfile.gettempdir(), "_ecms_deploy_list.txt")
    with open(local, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(rels) + "\n")
    sftp = ssh.open_sftp()
    sftp.put(local, "/tmp/_ecms_deploy_list.txt")
    sftp.close()
    os.remove(local)


def remote_hashes(ssh, rdir, files):
    """一次调用拿回远端这批文件的 sha256: {rel: hash}"""
    if not files:
        return {}
    put_list(ssh, files)
    cmd = (
        "cd %s && while IFS= read -r f; do "
        "if [ -f \"$f\" ]; then sha256sum -- \"$f\"; fi; done < /tmp/_ecms_deploy_list.txt"
    ) % rdir
    rc, out, err = sh(ssh, cmd)
    res = {}
    for line in out.splitlines():
        line = line.strip()
        if not line or "  " not in line:
            continue
        h, p = line.split("  ", 1)
        p = p.lstrip("./")
        res[p] = h
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tenant", required=True, choices=sorted(TENANTS))
    ap.add_argument("--src", default=SRC_DEFAULT, help="本地 backend 目录")
    ap.add_argument("--apply", action="store_true", help="真实执行（默认 dry-run）")
    ap.add_argument("--only", default="", help="只处理这些相对路径，逗号分隔")
    ap.add_argument("--no-restart", action="store_true", help="上传后不重启服务")
    args = ap.parse_args()

    t = TENANTS[args.tenant]
    rdir, port, svc = t["dir"], t["port"], t["svc"]

    if not os.path.isdir(args.src):
        sys.exit("本地源目录不存在：%s" % args.src)

    local = collect_local(args.src)
    if args.only:
        keep = {x.strip().replace("\\", "/") for x in args.only.split(",") if x.strip()}
        missing = keep - set(local)
        if missing:
            sys.exit("--only 指定的文件在本地不存在：%s" % ", ".join(sorted(missing)))
        local = {k: v for k, v in local.items() if k in keep}

    print("=" * 72)
    print("ECMS 部署  tenant=%s  host=%s" % (args.tenant, HOST))
    print("  远端目录 : %s" % rdir)
    print("  服务/端口: %s / %s" % (svc, port))
    print("  本地源   : %s" % args.src)
    print("  本地文件 : %d 个" % len(local))
    print("  模式     : %s" % ("APPLY（真实执行）" if args.apply else "DRY-RUN（预演，不写任何东西）"))
    print("=" * 72)

    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    # 显式用 Ed25519 解析器：key_filename 会让 paramiko 依次尝试 RSA/ECDSA 解析，
    # 在 Windows 上对 ~/.ssh/id_ed25519 会抛 PermissionError（errno 13）。
    try:
        pkey = paramiko.Ed25519Key.from_private_key_file(KEY)
        ssh.connect(HOST, username=USER, pkey=pkey, timeout=20,
                    look_for_keys=False, allow_agent=False)
    except Exception:
        ssh.connect(HOST, username=USER, key_filename=KEY, timeout=20,
                    look_for_keys=False, allow_agent=False)

    rc, out, err = sh(ssh, "systemctl is-active %s" % svc)
    print("服务当前状态 : %s" % out.strip())

    rels = sorted(local)
    rh = remote_hashes(ssh, rdir, rels)

    same, diff, new, eol = [], [], [], []
    for rel in rels:
        if rel not in rh:
            new.append(rel)
            continue
        if sha256_file(local[rel]) == rh[rel]:
            same.append(rel)
        elif norm_sha256(local[rel]) == rh[rel]:
            eol.append(rel)
        else:
            diff.append(rel)

    print("\n比对结果：相同 %d | 内容变化 %d | 远端缺失 %d | 仅行尾不同 %d"
          % (len(same), len(diff), len(new), len(eol)))
    if diff:
        print("\n[变化]")
        for r in diff:
            print("  M  %s" % r)
    if new:
        print("\n[新增]")
        for r in new:
            print("  A  %s" % r)
    if eol:
        print("\n[仅行尾 CRLF/LF 不同，跳过]")
        for r in eol:
            print("  =  %s" % r)

    todo = diff + new
    if not todo:
        print("\n无内容变化，终止。")
        ssh.close()
        return 0

    if not args.apply:
        print("\nDRY-RUN 结束，未做任何修改。确认无误后加 --apply。")
        ssh.close()
        return 0

    ts = time.strftime("%Y%m%d_%H%M%S")
    bak = "%s/%s_%s" % (BAK_ROOT, args.tenant, ts)
    sftp = ssh.open_sftp()

    # 1) 备份将被覆盖的远端文件
    if diff:
        put_list(ssh, diff)
        cmd = (
            "cd %s && while IFS= read -r f; do "
            "mkdir -p \"%s/$(dirname \"$f\")\"; cp -a \"$f\" \"%s/$f\"; done < /tmp/_ecms_deploy_list.txt"
        ) % (rdir, bak, bak)
        rc, out, err = sh(ssh, cmd)
        if rc != 0:
            sftp.close(); ssh.close()
            sys.exit("备份失败，已中止（未上传任何文件）：%s" % err[:300])
        print("\n已备份 %d 个旧文件到 %s" % (len(diff), bak))

    # 2) 上传
    print("\n上传中 ...")
    fail = []
    for rel in todo:
        remote = "%s/%s" % (rdir, rel)
        rparent = os.path.dirname(remote)
        sh(ssh, 'mkdir -p "%s"' % rparent)
        try:
            sftp.put(local[rel], remote)
        except Exception as e:
            fail.append((rel, str(e)))

    # 3) 复验
    print("\n复验 sha256 ...")
    rh2 = remote_hashes(ssh, rdir, todo)
    bad = []
    for rel in todo:
        if sha256_file(local[rel]) != rh2.get(rel):
            bad.append(rel)

    sftp.close()
    if fail or bad:
        for r, e in fail:
            print("  PUT失败 %s: %s" % (r, e))
        for r in bad:
            print("  校验不符 %s" % r)
        ssh.close()
        sys.exit("\n上传未全部成功，已中止且未重启服务。远端备份在 %s" % bak)
    print("  %d/%d 全部一致" % (len(todo), len(todo)))

    # 4) 重启
    if args.no_restart:
        print("\n--no-restart，跳过重启。")
        ssh.close()
        return 0

    print("\n重启 %s ..." % svc)
    rc, out, err = sh(ssh, "systemctl restart %s; sleep 3; systemctl is-active %s" % (svc, svc))
    print("  状态: %s" % out.strip())

    rc, out, err = sh(ssh, "curl -s -o /dev/null -w '%%{http_code}' http://127.0.0.1:%s/docs" % port)
    code = out.strip()
    print("  /docs HTTP: %s" % code)

    if out.strip() != "200":
        rc, log, _ = sh(ssh, 'journalctl -u %s --since "2 min ago" --no-pager | tail -30' % svc)
        print("\n启动异常，最近日志：\n%s" % log)
        ssh.close()
        sys.exit(1)

    print("\n部署完成：%s" % t["domain"])
    print("远端备份：%s" % bak)
    print("回滚全部：cd %s && cp -a %s/. . && systemctl restart %s" % (rdir, bak, svc))
    print("回滚单件：cp -a %s/<相对路径> %s/<相对路径>" % (bak, rdir))
    ssh.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
