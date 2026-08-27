"""知微能碳 — 用户认证 API（本地登录 + JWT）"""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from auth import hash_password, verify_password, create_token, decode_token
from db import ok, err, get_db
import os, json

router = APIRouter(prefix="/api/auth", tags=["用户认证"])

# 本地账号（密码可用环境变量覆盖：DEFAULT_ADMIN_PASS / DEFAULT_AUDITOR_PASS /
# DEFAULT_OPERATOR_PASS / DEFAULT_GUEST_PASS）
USERS = {
    "admin":    {"password_hash": hash_password(os.getenv("DEFAULT_ADMIN_PASS", "admin123")),
                 "role": "super_admin", "real_name": "系统管理员"},
    "auditor":  {"password_hash": hash_password(os.getenv("DEFAULT_AUDITOR_PASS", "auditor123")),
                 "role": "auditor", "real_name": "审核员"},
    "operator": {"password_hash": hash_password(os.getenv("DEFAULT_OPERATOR_PASS", "operator123")),
                 "role": "operator", "real_name": "操作员"},
    "guest":    {"password_hash": hash_password(os.getenv("DEFAULT_GUEST_PASS", "123")),
                 "role": "guest", "real_name": "访客用户"},
}
UID_MAP = {"admin": 1, "auditor": 2, "operator": 3, "guest": 4}


def ensure_users():
    """启动时确保 users 表存在并以硬编码账号种子化（仅首次，不覆盖已有账号）。"""
    conn = get_db(); c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username VARCHAR(50) UNIQUE,
        password_hash VARCHAR(128),
        role VARCHAR(20),
        real_name VARCHAR(50),
        status VARCHAR(20) DEFAULT 'active',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
    if c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        for u, info in USERS.items():
            c.execute("INSERT INTO users (username, password_hash, role, real_name) VALUES (?,?,?,?)",
                      (u, info["password_hash"], info["role"], info["real_name"]))
    conn.commit(); conn.close()


@router.post("/login")
async def login(body: dict):
    username = body.get("username", "")
    password = body.get("password", "")
    if not username or not password:
        return err("用户名和密码不能为空")
    conn = get_db(); c = conn.cursor()
    row = c.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    conn.close()
    if row and verify_password(password, row["password_hash"]):
        token = create_token({
            "user_id": row["id"], "username": username,
            "role": row["role"], "real_name": row["real_name"],
        })
        resp = JSONResponse(content=ok({
            "token": token,
            "user": {"username": username, "role": row["role"], "real_name": row["real_name"]}
        }))
        resp.set_cookie(key="token", value=token, httponly=True, max_age=86400, samesite="lax")
        return resp
    return err("用户名或密码错误")


@router.get("/me")
async def get_me(request: Request):
    """获取当前登录用户信息（从Cookie或Header读取Token）"""
    token = request.cookies.get("token") or ""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:]
    if not token:
        return JSONResponse(content={"code": 1, "message": "未登录"})
    try:
        payload = decode_token(token)
        return ok({
            "user_id": payload.get("user_id"),
            "username": payload.get("username"),
            "role": payload.get("role"),
            "real_name": payload.get("real_name"),
        })
    except HTTPException:
        return JSONResponse(content={"code": 1, "message": "Token 无效或已过期"})


@router.post("/logout")
async def logout():
    """退出登录"""
    resp = JSONResponse(content=ok({"message": "已退出"}))
    resp.delete_cookie("token")
    return resp


# 服务启动时确保 users 表与种子账号存在
ensure_users()
