"""知微能碳管理系统 — JWT 认证模块"""
from datetime import datetime, timedelta
from fastapi import Depends, HTTPException, status, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
import jwt
import bcrypt
from config import SECRET_KEY, ALGORITHM, ACCESS_TOKEN_EXPIRE_HOURS, ROLE_PERMISSIONS
from db import get_db

security = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(password.encode(), hashed.encode())


def create_token(payload: dict) -> str:
    data = payload.copy()
    data["exp"] = datetime.utcnow() + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    return jwt.encode(data, SECRET_KEY, algorithm=ALGORITHM)


def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token 已过期")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Token 无效")


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> dict:
    if credentials is None:
        raise HTTPException(status_code=401, detail="未登录")
    return decode_token(credentials.credentials)


# 供前端未登录时返回统一格式
def unauthorized():
    raise HTTPException(status_code=401, detail="未登录")


def _role_perms(role):
    """运行时从 role_permissions 表读取角色权限；表不可用（未初始化）时回退代码常量。"""
    try:
        conn = get_db(); c = conn.cursor()
        rows = c.execute("SELECT perm FROM role_permissions WHERE role=?", (role,)).fetchall()
        conn.close()
        return set(r["perm"] for r in rows)
    except Exception:
        return ROLE_PERMISSIONS.get(role, set())


def get_role_from_request(request: Request) -> str | None:
    """从 Cookie 或 Authorization 头中取出 JWT 并解析角色；无效/缺失返回 None。"""
    token = request.cookies.get("token") or ""
    auth_header = request.headers.get("Authorization", "")
    if not token and auth_header.startswith("Bearer "):
        token = auth_header[7:]
    if not token:
        return None
    try:
        return decode_token(token).get("role")
    except Exception:
        return None


def require_perm(perm: str):
    """依赖工厂：要求当前登录角色拥有指定权限，否则 401/403。供接口级鉴权使用。"""
    def checker(request: Request) -> str:
        role = get_role_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="未登录或登录已过期")
        if perm not in _role_perms(role):
            raise HTTPException(status_code=403, detail=f"当前账号无[{perm}]权限")
        return role
    return checker


def write_op_log(user, action: str, target: str = "", details: str = ""):
    """写操作日志到 operation_logs（审计留痕）。

    user 可以是 require_perm_user 返回的 token payload（dict），也可以是字符串用户名。
    日志写入失败不影响主业务，仅打印告警。
    """
    if isinstance(user, dict):
        username = user.get("username") or user.get("real_name") or "unknown"
    else:
        username = str(user or "unknown")
    try:
        conn = get_db(); c = conn.cursor()
        c.execute("""CREATE TABLE IF NOT EXISTS operation_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, username VARCHAR(50), action VARCHAR(50),
            target VARCHAR(200), details TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        c.execute("INSERT INTO operation_logs (username, action, target, details, created_at) VALUES (?,?,?,?,?)",
                  (username, action, target, details,
                   datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        conn.commit(); conn.close()
    except Exception as e:
        print(f"[write_op_log] 写审计日志失败: {e}")


def require_perm_user(perm: str | None = None):
    """依赖工厂：校验登录（及可选权限），返回完整 token payload（含 username/role/real_name）。

    用于需要把"操作人"按服务端身份写入审计字段（如 handled_by/audited_by）的写接口，
    避免前端伪造操作人（修复 P0-3）。
    """
    def checker(request: Request) -> dict:
        token = request.cookies.get("token") or ""
        auth_header = request.headers.get("Authorization", "")
        if not token and auth_header.startswith("Bearer "):
            token = auth_header[7:]
        if not token:
            raise HTTPException(status_code=401, detail="未登录或登录已过期")
        payload = decode_token(token)  # 无效/过期 → 401
        role = payload.get("role")
        if perm is not None and perm not in _role_perms(role):
            raise HTTPException(status_code=403, detail=f"当前账号无[{perm}]权限")
        return payload
    return checker
