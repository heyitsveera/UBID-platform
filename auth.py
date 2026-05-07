# auth.py — Authentication & Authorization for UBID Platform
# Handles: user management, password hashing, JWT tokens, role-based access
import sqlite3, uuid, datetime, json, os, hashlib, hmac, base64
from functools import wraps
from flask import request, jsonify, g
from config import DB_PATH

# ── JWT Implementation (no external library needed) ───────────────────────
JWT_SECRET  = os.environ.get("JWT_SECRET", "ubid-platform-secret-karnataka-2024-change-in-production")
JWT_ALGO    = "HS256"
JWT_EXPIRY  = int(os.environ.get("JWT_EXPIRY_HOURS", 8))  # hours

def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

def _b64url_decode(s: str) -> bytes:
    pad = 4 - len(s) % 4
    return base64.urlsafe_b64decode(s + "=" * (pad % 4))

def create_jwt(payload: dict) -> str:
    header  = _b64url_encode(json.dumps({"alg": JWT_ALGO, "typ": "JWT"}).encode())
    payload["iat"] = int(datetime.datetime.utcnow().timestamp())
    payload["exp"] = int((datetime.datetime.utcnow() + datetime.timedelta(hours=JWT_EXPIRY)).timestamp())
    body    = _b64url_encode(json.dumps(payload).encode())
    sig_input = f"{header}.{body}".encode()
    sig     = hmac.new(JWT_SECRET.encode(), sig_input, hashlib.sha256).digest()
    return f"{header}.{body}.{_b64url_encode(sig)}"

def verify_jwt(token: str) -> dict | None:
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        header, body, sig = parts
        sig_input = f"{header}.{body}".encode()
        expected  = hmac.new(JWT_SECRET.encode(), sig_input, hashlib.sha256).digest()
        if not hmac.compare_digest(_b64url_encode(expected).encode(), sig.encode()):
            return None
        payload = json.loads(_b64url_decode(body))
        if payload.get("exp", 0) < int(datetime.datetime.utcnow().timestamp()):
            return None
        return payload
    except Exception:
        return None

# ── Password hashing (stdlib only — sha256+salt) ──────────────────────────
def hash_password(password: str) -> str:
    salt = os.urandom(16).hex()
    h    = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 260000)
    return f"{salt}${h.hex()}"

def verify_password(password: str, stored: str) -> bool:
    try:
        salt, h = stored.split("$")
        check   = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 260000)
        return hmac.compare_digest(h, check.hex())
    except Exception:
        return False

# ── User DB ───────────────────────────────────────────────────────────────
def get_auth_conn():
    c = sqlite3.connect(str(DB_PATH))
    c.row_factory = sqlite3.Row
    return c

def init_auth_db():
    c = get_auth_conn()
    c.executescript("""
CREATE TABLE IF NOT EXISTS users(
  id          TEXT PRIMARY KEY,
  email       TEXT UNIQUE NOT NULL,
  full_name   TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  role        TEXT NOT NULL DEFAULT 'viewer',
  is_active   INTEGER NOT NULL DEFAULT 1,
  last_login  TEXT,
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);

CREATE TABLE IF NOT EXISTS auth_sessions(
  id         TEXT PRIMARY KEY,
  user_id    TEXT NOT NULL,
  token_hash TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  revoked    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON auth_sessions(user_id);
""")
    c.commit()

    # Seed default users if table is empty
    count = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if count == 0:
        _seed_users(c)
    c.commit()
    c.close()
    print("✅ Auth DB initialised")

def _seed_users(c):
    now = datetime.datetime.utcnow().isoformat()
    default_users = [
        {
            "id":        str(uuid.uuid4()),
            "email":     "admin@karnataka.gov.in",
            "full_name": "Admin User",
            "password":  "Admin@1234",
            "role":      "admin",
        },
        {
            "id":        str(uuid.uuid4()),
            "email":     "reviewer@karnataka.gov.in",
            "full_name": "Review Officer",
            "password":  "Review@1234",
            "role":      "reviewer",
        },
        {
            "id":        str(uuid.uuid4()),
            "email":     "viewer@karnataka.gov.in",
            "full_name": "Data Analyst",
            "password":  "Viewer@1234",
            "role":      "viewer",
        },
    ]
    for u in default_users:
        c.execute(
            "INSERT INTO users VALUES(?,?,?,?,?,?,?,?,?)",
            (u["id"], u["email"], u["full_name"],
             hash_password(u["password"]), u["role"],
             1, None, now, now)
        )
    print("✅ Default users seeded")

# ── Role definitions ───────────────────────────────────────────────────────
ROLE_PERMISSIONS = {
    "admin":    ["dashboard","ubids","departments","review","link","events","query","api","bootstrap","manage_users"],
    "reviewer": ["dashboard","ubids","departments","review","link","events","query","api"],
    "viewer":   ["dashboard","ubids","departments","events","query"],
}

def has_permission(role: str, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, [])

# ── Auth decorators ────────────────────────────────────────────────────────
def require_auth(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        token = None
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
        if not token:
            token = request.cookies.get("ubid_token")
        if not token:
            return jsonify({"error": "Authentication required", "code": "NO_TOKEN"}), 401
        payload = verify_jwt(token)
        if not payload:
            return jsonify({"error": "Invalid or expired token", "code": "INVALID_TOKEN"}), 401
        g.user_id   = payload["sub"]
        g.user_email = payload["email"]
        g.user_role  = payload["role"]
        g.user_name  = payload["name"]
        return f(*args, **kwargs)
    return decorated

def require_role(*roles):
    def decorator(f):
        @wraps(f)
        @require_auth
        def decorated(*args, **kwargs):
            if g.user_role not in roles:
                return jsonify({"error": f"Requires role: {', '.join(roles)}", "code": "FORBIDDEN"}), 403
            return f(*args, **kwargs)
        return decorated
    return decorator

# ── Auth route handlers (called from api.py) ──────────────────────────────
def handle_login():
    body     = request.get_json() or {}
    email    = (body.get("email") or "").strip().lower()
    password = body.get("password") or ""

    if not email or not password:
        return jsonify({"error": "Email and password are required"}), 400

    c    = get_auth_conn()
    user = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()

    if not user or not verify_password(password, user["password_hash"]):
        c.close()
        return jsonify({"error": "Invalid email or password"}), 401

    if not user["is_active"]:
        c.close()
        return jsonify({"error": "Account is deactivated. Contact admin."}), 403

    # Update last login
    now = datetime.datetime.utcnow().isoformat()
    c.execute("UPDATE users SET last_login=?, updated_at=? WHERE id=?",
              (now, now, user["id"]))
    c.commit()
    c.close()

    token = create_jwt({
        "sub":   user["id"],
        "email": user["email"],
        "name":  user["full_name"],
        "role":  user["role"],
    })

    resp = jsonify({
        "message": "Login successful",
        "token":   token,
        "user": {
            "id":        user["id"],
            "email":     user["email"],
            "full_name": user["full_name"],
            "role":      user["role"],
            "permissions": ROLE_PERMISSIONS.get(user["role"], []),
        }
    })
    # Also set cookie for HTML-only access
    resp.set_cookie("ubid_token", token, httponly=True,
                    max_age=JWT_EXPIRY * 3600, samesite="Lax")
    return resp

def handle_logout():
    resp = jsonify({"message": "Logged out"})
    resp.delete_cookie("ubid_token")
    return resp

def handle_me():
    return jsonify({
        "id":          g.user_id,
        "email":       g.user_email,
        "full_name":   g.user_name,
        "role":        g.user_role,
        "permissions": ROLE_PERMISSIONS.get(g.user_role, []),
    })

def handle_list_users():
    c     = get_auth_conn()
    users = c.execute("SELECT id,email,full_name,role,is_active,last_login,created_at FROM users ORDER BY created_at").fetchall()
    c.close()
    return jsonify({"users": [dict(u) for u in users]})

def handle_create_user():
    body      = request.get_json() or {}
    email     = (body.get("email") or "").strip().lower()
    full_name = (body.get("full_name") or "").strip()
    password  = body.get("password") or ""
    role      = body.get("role", "viewer")

    if not email or not full_name or not password:
        return jsonify({"error": "email, full_name and password are required"}), 400
    if role not in ROLE_PERMISSIONS:
        return jsonify({"error": f"Invalid role. Must be one of: {', '.join(ROLE_PERMISSIONS)}"}), 400
    if len(password) < 8:
        return jsonify({"error": "Password must be at least 8 characters"}), 400

    now = datetime.datetime.utcnow().isoformat()
    uid = str(uuid.uuid4())
    c   = get_auth_conn()
    try:
        c.execute("INSERT INTO users VALUES(?,?,?,?,?,?,?,?,?)",
                  (uid, email, full_name, hash_password(password), role, 1, None, now, now))
        c.commit()
    except sqlite3.IntegrityError:
        c.close()
        return jsonify({"error": "Email already exists"}), 409
    c.close()
    return jsonify({"message": "User created", "id": uid, "email": email, "role": role}), 201

def handle_update_user(user_id):
    body     = request.get_json() or {}
    c        = get_auth_conn()
    user     = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if not user:
        c.close()
        return jsonify({"error": "User not found"}), 404

    now      = datetime.datetime.utcnow().isoformat()
    fields   = []
    params   = []

    if "full_name" in body and body["full_name"]:
        fields.append("full_name=?"); params.append(body["full_name"])
    if "role" in body and body["role"] in ROLE_PERMISSIONS:
        fields.append("role=?"); params.append(body["role"])
    if "is_active" in body:
        fields.append("is_active=?"); params.append(1 if body["is_active"] else 0)
    if "password" in body and len(body["password"]) >= 8:
        fields.append("password_hash=?"); params.append(hash_password(body["password"]))

    if fields:
        fields.append("updated_at=?"); params.append(now)
        params.append(user_id)
        c.execute(f"UPDATE users SET {', '.join(fields)} WHERE id=?", params)
        c.commit()
    c.close()
    return jsonify({"message": "User updated"})

def handle_delete_user(user_id):
    if user_id == g.user_id:
        return jsonify({"error": "Cannot delete your own account"}), 400
    c = get_auth_conn()
    c.execute("DELETE FROM users WHERE id=?", (user_id,))
    c.commit()
    c.close()
    return jsonify({"message": "User deleted"})
