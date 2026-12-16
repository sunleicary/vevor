"""Streamlit local user accounts. Store the credential DB on persistent storage in production."""
import hashlib
import hmac
import os
import secrets
import sqlite3
from db_backend import connect as db_connect, is_neon
from datetime import datetime, timezone

import psycopg
from psycopg_pool import PoolTimeout

import streamlit as st

AUTH_DB = os.environ.get("AUTH_DB_PATH", os.path.join(os.path.dirname(__file__), "users.db"))
ROLES = ("系统管理员", "港后运营人员", "港后拖车商", "财务结算", "海外仓运营人员")
LEGACY_ROLES = {"管理员": "系统管理员", "运营人员": "港后运营人员", "只读用户": "海外仓运营人员"}
# Stable permission IDs keep existing role grants and usage history intact.
PORT_LABELS = {"萨凡纳港口海柜状态查询":"美国萨凡纳港口海柜查询","萨凡纳船舶到港计划":"美国萨凡纳船舶到港计划查询","休斯顿港口海柜查询":"美国休斯顿港口海柜查询","休斯顿港口船舶访问计划":"美国休斯顿船舶到港计划查询"}
MENU_SCHEMA_VERSION = "3.2.0-28"
MODULES = {
    "运营监控": ["全球国际物流运营总览", "港口与铁路到站动态监控中心-美国", "美国码头拥堵监控", "港口与铁路到站动态监控中心-加拿大", "港口与铁路到站动态监控中心-澳洲", "港口与铁路到站动态监控中心-墨西哥", "港口与铁路到站动态监控中心-欧洲与英国", "港后LFD智能预警管理", "港后LFD智能预警管理-非美国"],
    "港后业务执行": ["港后运营工作台-美国", "港后运营工作台-非美国", "港后拖车商DO分配", "货柜详细信息查询", "港后运输协同执行中心", "电子POD签收管理中心"],
    "全球港后数据中心": ["已到港未送达海柜导出", "海柜释放及可提状态监控中心", "萨凡纳港口海柜状态查询", "萨凡纳船舶到港计划", "休斯顿港口海柜查询", "休斯顿港口船舶访问计划"],
    "计划与绩效分析": ["美国港后供应商计划与执行管理", "港后供应商绩效管理", "端到端国际物流时效分析"],
    "商务与费用结算": ["拖车行合同管理", "拖车行异常费用管理", "账期与费用结算管理"],
    "基础主数据管理": ["全球国家与业务区域管理", "全球港口与码头管理", "船司管理", "清关行管理", "海外仓主数据管理", "拖车行主数据管理"],
    "系统管理": ["业务数据导入管理", "国际物流服务商KPI数据导入", "用户管理", "角色管理", "系统数据备份", "数据库连接状态管理", "定时任务管理中心", "港口API账号管理", "系统使用情况分析", "帮助中心"],
}
ALL_MODULES = [name for group in MODULES.values() for name in group]
SUPPLIER_PAGES = {
    "运营总览": "本公司待办、DO响应、可提柜及本周送仓计划",
    "DO接收与确认": "接收分配任务、批量确认及异常反馈",
    "海柜可提状态管理": "维护船司放行、海关放行、Available、Hold及LFD",
    "送仓预约管理": "周送仓计划、仓库剩余产能及自主预约",
    "司机及运输任务分配": "司机、车辆、运输任务及电子POD链接发送",
    "提柜与送仓执行": "提柜、预计到仓、实际送仓及POD反馈",
    "电子POD签收管理": "交付凭证提交、签收状态及历史POD",
    "还空管理": "提空、还空地点、实际还空及EIR反馈",
    "异常反馈管理": "业务异常、原因及证明材料",
    "业务履约绩效": "本公司预约履约及港后业务绩效",
}
SUPPLIER_GROUP = "港后供应商门户"
SUPPLIER_MODULES = {"supplier:" + name: name for name in SUPPLIER_PAGES}

WAREHOUSE_GROUP = "海外仓门户"
WAREHOUSE_PAGES = {
    "海外仓接收产能管理": "仓库常规及每日接收产能",
    "周送仓计划管理": "未来七天滚动送仓计划",
    "每日到仓预约管理": "预约核验及到仓安排",
    "货柜到仓及电子签收": "货柜交接核验及电子签名",
    "夜间甩柜授权管理": "甩柜区域、时段及授权",
    "异常交付管理": "交付异常及审核",
    "历史POD查询": "历史签收凭证查询",
}
WAREHOUSE_MODULES = {"warehouse:" + name: name for name in WAREHOUSE_PAGES}
INTERNAL_MODULES = set(ALL_MODULES)

ADMIN_ONLY_MODULES = set(MODULES["系统管理"])
CONFIGURABLE_ROLES = ("港后运营人员", "财务结算", "海外仓运营人员")
DEFAULT_PERMISSIONS = {
    "系统管理员": ALL_MODULES,
    "港后运营人员": MODULES["运营监控"] + MODULES["港后业务执行"] + MODULES["全球港后数据中心"] + ["美国港后供应商计划与执行管理", "港后供应商绩效管理", "拖车行异常费用管理", "全球国家与业务区域管理", "全球港口与码头管理", "船司管理", "清关行管理", "海外仓主数据管理", "拖车行主数据管理"],
    # External suppliers must not access unscoped business reports until supplier-level isolation is implemented.
    "港后拖车商": [],
    "财务结算": ["拖车行合同管理", "拖车行异常费用管理", "账期与费用结算管理"],
    "海外仓运营人员": [],
}
def canonical_role(role):
    return LEGACY_ROLES.get(role, role)
def is_admin(user):
    return canonical_role(user["role"]) == "系统管理员"
def ensure_roles():
    with _connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS gtms_role_permissions (
            role TEXT NOT NULL, module TEXT NOT NULL,
            PRIMARY KEY (role, module)
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS gtms_roles (
            role TEXT PRIMARY KEY, description TEXT NOT NULL DEFAULT ''
        )""")
        for role in ROLES:
            exists = conn.execute("SELECT 1 FROM gtms_roles WHERE role=?", (role,)).fetchone()
            if exists:
                continue
            conn.execute("INSERT INTO gtms_roles (role, description) VALUES (?, ?)", (role, "系统预设角色"))
            for module in DEFAULT_PERMISSIONS[role]:
                conn.execute("INSERT INTO gtms_role_permissions (role, module) VALUES (?, ?) ON CONFLICT (role, module) DO NOTHING", (role, module))
        conn.execute("INSERT INTO gtms_role_permissions (role, module) SELECT role, ? FROM gtms_role_permissions WHERE module=? ON CONFLICT (role, module) DO NOTHING", ("港后供应商绩效管理", "港后供应商绩效KPI管理"))
        conn.execute("DELETE FROM gtms_role_permissions WHERE module=?", ("港后供应商绩效KPI管理",))
        for old_module, new_module in (("港后运营工作台", "港后运营工作台-美国"), ("港口与铁路到站动态监控中心", "港口与铁路到站动态监控中心-美国")):
            conn.execute("INSERT INTO gtms_role_permissions (role, module) SELECT role, ? FROM gtms_role_permissions WHERE module=? ON CONFLICT (role, module) DO NOTHING", (new_module, old_module))
            conn.execute("DELETE FROM gtms_role_permissions WHERE module=?", (old_module,))
        for old_module in ("美国港后供应商产能与计划管理", "港后供应商产能与计划管理", "美国港后供应商产能与计划分析-到仓", "美国港后供应商产能与计划管理-到仓"):
            conn.execute("INSERT INTO gtms_role_permissions (role, module) SELECT role, ? FROM gtms_role_permissions WHERE module=? ON CONFLICT (role, module) DO NOTHING", ("美国港后供应商计划与执行管理", old_module))
            conn.execute("DELETE FROM gtms_role_permissions WHERE module=?", (old_module,))
        conn.execute("INSERT INTO gtms_role_permissions (role, module) SELECT role, ? FROM gtms_role_permissions WHERE module=? ON CONFLICT (role, module) DO NOTHING", ("端到端国际物流时效分析", "端到端国际物流时效分析-含还空柜"))
        conn.execute("DELETE FROM gtms_role_permissions WHERE module=?", ("端到端国际物流时效分析-含还空柜",))
        conn.execute("DELETE FROM gtms_role_permissions WHERE module=?", ("港前供应商绩效管理",))
        conn.execute("DELETE FROM gtms_role_permissions WHERE module=?", ("物流AI助理",))
        # Preserve the existing SAV audience once. Later menu grants are independent.
        conn.execute("CREATE TABLE IF NOT EXISTS gtms_menu_migrations (name TEXT PRIMARY KEY)")
        if conn.execute("INSERT INTO gtms_menu_migrations(name) VALUES (?) ON CONFLICT DO NOTHING RETURNING name",
                        ("sav_menu_v1",)).fetchone():
            conn.execute("""INSERT INTO gtms_role_permissions(role,module)
                SELECT role, ? FROM gtms_role_permissions WHERE role=? AND module=?
                ON CONFLICT (role,module) DO NOTHING""",
                ("萨凡纳港口海柜状态查询", "港后运营人员", "货柜详细信息查询"))
        if conn.execute("INSERT INTO gtms_menu_migrations(name) VALUES (?) ON CONFLICT DO NOTHING RETURNING name",
                        ("hou_menu_v1",)).fetchone():
            conn.execute("""INSERT INTO gtms_role_permissions(role,module)
                SELECT role, ? FROM gtms_role_permissions WHERE role=? AND module=?
                ON CONFLICT (role,module) DO NOTHING""",
                ("休斯顿港口海柜查询", "港后运营人员", "货柜详细信息查询"))
        if conn.execute("INSERT INTO gtms_menu_migrations(name) VALUES (?) ON CONFLICT DO NOTHING RETURNING name",
                        ("sav_schedule_v1",)).fetchone():
            conn.execute("""INSERT INTO gtms_role_permissions(role,module)
                SELECT role, ? FROM gtms_role_permissions WHERE module=?
                ON CONFLICT (role,module) DO NOTHING""",
                ("萨凡纳船舶到港计划", "萨凡纳港口海柜状态查询"))
        if conn.execute("INSERT INTO gtms_menu_migrations(name) VALUES (?) ON CONFLICT DO NOTHING RETURNING name",
                        ("hou_visits_v1",)).fetchone():
            conn.execute("""INSERT INTO gtms_role_permissions(role,module)
                SELECT role, ? FROM gtms_role_permissions WHERE module=?
                ON CONFLICT (role,module) DO NOTHING""",
                ("休斯顿港口船舶访问计划", "休斯顿港口海柜查询"))
        if conn.execute("INSERT INTO gtms_menu_migrations(name) VALUES (?) ON CONFLICT DO NOTHING RETURNING name",
                        ("us_congestion_v1",)).fetchone():
            conn.execute("""INSERT INTO gtms_role_permissions(role,module)
                SELECT DISTINCT role, ? FROM gtms_role_permissions WHERE role=? AND module IN (?,?)
                ON CONFLICT (role,module) DO NOTHING""",
                ("美国码头拥堵监控", "港后运营人员", "萨凡纳港口海柜状态查询","休斯顿港口海柜查询"))
        if conn.execute("INSERT INTO gtms_menu_migrations(name) VALUES (?) ON CONFLICT DO NOTHING RETURNING name",
                        ("hou_yard_release_v1",)).fetchone():
            conn.execute("""INSERT INTO gtms_role_permissions(role,module)
                SELECT role, ? FROM gtms_role_permissions WHERE module=? AND role=?
                ON CONFLICT (role,module) DO NOTHING""",
                ("海柜释放及可提状态监控中心","休斯顿港口海柜查询","港后运营人员"))
        if conn.execute("INSERT INTO gtms_menu_migrations(name) VALUES (?) ON CONFLICT DO NOTHING RETURNING name",
                        ("pending_export_v1",)).fetchone():
            conn.execute("""INSERT INTO gtms_role_permissions(role,module)
                SELECT role, ? FROM gtms_role_permissions WHERE module=? AND role=?
                ON CONFLICT (role,module) DO NOTHING""",
                ("已到港未送达海柜导出","海柜释放及可提状态监控中心","港后运营人员"))
        # Convert legacy roles without losing existing user accounts or password hashes.
        for old, new in LEGACY_ROLES.items():
            conn.execute("UPDATE users SET role=? WHERE role=?", (new, old))
def effective_permissions(role, grants=()):
    role = canonical_role(role)
    if role == "系统管理员":
        return INTERNAL_MODULES | set(SUPPLIER_MODULES) | set(WAREHOUSE_MODULES)
    if role == "港后拖车商":
        return set(SUPPLIER_MODULES) | {"帮助中心"}
    if role in CONFIGURABLE_ROLES:
        return (set(grants) & ((INTERNAL_MODULES - ADMIN_ONLY_MODULES) | (set(WAREHOUSE_MODULES) if role == "海外仓运营人员" else set()))) | {"帮助中心"}
    return set()

def permitted_modules(user):
    role = canonical_role(user["role"])
    if role not in CONFIGURABLE_ROLES:
        return effective_permissions(role)
    with _connect() as conn:
        grants = {r["module"] for r in conn.execute("SELECT module FROM gtms_role_permissions WHERE role=?", (role,)).fetchall()}
    return effective_permissions(role, grants)

def navigation_for(user):
    if canonical_role(user["role"]) == "港后拖车商":
        return {SUPPLIER_GROUP: list(SUPPLIER_MODULES), "系统管理": ["帮助中心"]}
    navigation = {group: list(items) for group, items in MODULES.items()}
    if is_admin(user):
        navigation[SUPPLIER_GROUP] = list(SUPPLIER_MODULES)
    if is_admin(user) or canonical_role(user["role"]) == "海外仓运营人员":
        navigation[WAREHOUSE_GROUP] = list(WAREHOUSE_MODULES)
    return {group: navigation[group] for group in sorted(navigation, key=lambda group: (group == "系统管理", group == "基础主数据管理"))}

def manage_roles(user):
    if not is_admin(user):
        st.error("仅系统管理员可管理角色。")
        return
    st.title("角色管理")
    st.caption(f"菜单配置版本：{MENU_SCHEMA_VERSION} · {len(INTERNAL_MODULES)} 个内部菜单 + {len(SUPPLIER_MODULES)} 个供应商菜单 + {len(WAREHOUSE_MODULES)} 个海外仓菜单")
    initialize_auth(MENU_SCHEMA_VERSION)
    with _connect() as conn:
        rows = conn.execute("SELECT role, module FROM gtms_role_permissions").fetchall()
    grants = {r: {v["module"] for v in rows if v["role"] == r} for r in ROLES}
    st.dataframe([{"登录角色": r,
        "内部运营菜单": "全部" if r == "系统管理员" else "不显示" if r == "港后拖车商" else "按角色授权",
        "港后供应商菜单": "全部" if r in ("系统管理员","港后拖车商") else "不显示",
        "海外仓已授权": len(effective_permissions(r,grants[r]) & set(WAREHOUSE_MODULES)),
        "内部已授权": len(effective_permissions(r,grants[r]) & INTERNAL_MODULES),
        "供应商已授权": len(effective_permissions(r,grants[r]) & set(SUPPLIER_MODULES))}
        for r in ROLES],hide_index=True,use_container_width=True)
    role = st.selectbox("选择角色", ROLES)
    effective = effective_permissions(role, grants[role])
    if role == "系统管理员":
        st.info("系统管理员拥有全部菜单，权限固定。")
    elif role == "港后拖车商":
        st.info("供应商仅拥有全部供应商菜单，权限固定；业务数据隔离尚未启用。")
    else:
        st.caption("按需授权内部菜单，系统管理及供应商菜单不可授权。")
        if role == "海外仓运营人员":
            st.warning("当前内部报表未实现按仓库隔离，仅向有权查看全量数据的内部人员授权。")
    groups = navigation_for(user)
    with st.form("role_permissions_v12_"+role):
        chosen = []
        for group, modules in groups.items():
            st.markdown("**" + group + "**")
            for module in modules:
                locked = role not in CONFIGURABLE_ROLES or module in ADMIN_ONLY_MODULES or module in SUPPLIER_MODULES or (module in WAREHOUSE_MODULES and role != "海外仓运营人员")
                if st.checkbox(SUPPLIER_MODULES.get(module,WAREHOUSE_MODULES.get(module,PORT_LABELS.get(module,module))),value=module in effective,disabled=locked,key="role_v12_"+role+"_"+module):
                    chosen.append(module)
        save = st.form_submit_button("保存角色权限",disabled=role not in CONFIGURABLE_ROLES)
    if save and role in CONFIGURABLE_ROLES:
        with _connect() as conn:
            conn.execute("DELETE FROM gtms_role_permissions WHERE role=?", (role,))
            for module in effective_permissions(role,chosen):
                conn.execute("INSERT INTO gtms_role_permissions (role, module) VALUES (?, ?)", (role,module))
        st.success("角色权限已保存。")
        st.rerun()


def _connect():
    conn = db_connect(AUTH_DB, timeout=15)
    if not is_neon():
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute("""CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY COLLATE NOCASE,
            salt TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""")
        conn.commit()
    return conn


def _hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                              bytes.fromhex(salt), 600000).hex()


def _new_password(password):
    salt = secrets.token_hex(16)
    return salt, _hash(password, salt)


def bootstrap():
    """Create the first admin from Streamlit Secrets, never from public source code."""
    with _connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if count:
            return True
        initial = str(st.secrets.get("ADMIN_PASSWORD", ""))
        if not initial or len(initial) < 12:
            return False
        salt, digest = _new_password(initial)
        now = datetime.now(timezone.utc).isoformat()
        conn.execute("INSERT INTO users VALUES (?,?,?,?,?,?,?)",
                     ("admin", salt, digest, "系统管理员", 1, now, now))
    return True


def authenticate(username, password):
    with _connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE username=? AND enabled=1",
                           (username.strip(),)).fetchone()
    if row is None:
        # Keep a comparable password derivation even for unknown usernames.
        _hash(password, "00" * 16)
        return None
    actual = _hash(password, row["salt"])
    if hmac.compare_digest(actual, row["password_hash"]):
        return {"username": row["username"], "role": row["role"]}
    return None


def current_user():
    username = st.session_state.get("auth_username")
    if not username:
        return None
    with _connect() as conn:
        row = conn.execute("SELECT username, role, enabled FROM users WHERE username=?",
                           (username,)).fetchone()
    if row is None or not row["enabled"]:
        st.session_state.pop("auth_username", None)
        return None
    return {"username": row["username"], "role": row["role"]}


@st.cache_resource(show_spinner=False)
def initialize_auth(schema_version):
    if not bootstrap():
        return False
    ensure_roles()
    return True


PORTAL_UI_VERSION = 3

def is_supplier(user):
    return canonical_role(user["role"]) == "港后拖车商"

def login_gate():
    try:
        ready = initialize_auth(MENU_SCHEMA_VERSION)
        if not ready:
            initialize_auth.clear()
        user = current_user() if ready else None
    except (psycopg.OperationalError, sqlite3.OperationalError, PoolTimeout, RuntimeError) as exc:
        # Authentication must fail closed: never switch to a local credential DB.
        # Do not render database URLs, usernames, or driver exception text.
        st.error("登录服务暂时无法连接数据库，请稍后重试。")
        st.info("请在 Streamlit Cloud 的应用日志中检查 PostgreSQL 连接失败原因，并核实 Neon 数据库状态、DATABASE_URL、SSL 和网络连接。")
        if st.button("重新尝试连接数据库",key="auth_db_retry"):
            st.rerun()
        st.stop()
    if not ready:
        st.error("尚未初始化管理员。请在 Streamlit Cloud → App settings → Secrets 配置长度至少 12 位的 ADMIN_PASSWORD。")
        st.stop()
    if user:
        st.session_state.pop("auth_portal", None)
        return user
    # Self-contained macOS-inspired logistics wallpaper, no remote assets.
    st.markdown("""<style>
    .stApp {background:url("data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%22%20viewBox%3D%220%200%201600%20900%22%20preserveAspectRatio%3D%22xMidYMid%20slice%22%3E%0A%3Cdefs%3E%3ClinearGradient%20id%3D%22sea%22%20x2%3D%220%22%20y2%3D%221%22%3E%3Cstop%20stop-color%3D%22%238dcaff%22%20stop-opacity%3D%22.15%22%2F%3E%3Cstop%20offset%3D%221%22%20stop-color%3D%22%2308152b%22%20stop-opacity%3D%22.5%22%2F%3E%3C%2FlinearGradient%3E%3Cpattern%20id%3D%22boxes%22%20width%3D%2246%22%20height%3D%2225%22%20patternUnits%3D%22userSpaceOnUse%22%3E%3Crect%20x%3D%221%22%20y%3D%221%22%20width%3D%2243%22%20height%3D%2222%22%20rx%3D%222%22%20fill%3D%22%239cc7eb%22%20fill-opacity%3D%22.09%22%20stroke%3D%22%23a9d5f5%22%20stroke-opacity%3D%22.45%22%2F%3E%3Cpath%20d%3D%22M8%204V20M15%204V20M22%204V20M29%204V20M36%204V20%22%20stroke%3D%22%23a9d5f5%22%20stroke-opacity%3D%22.16%22%2F%3E%3C%2Fpattern%3E%3C%2Fdefs%3E%0A%3Cg%20fill%3D%22none%22%20stroke%3D%22%23a7d9ff%22%20stroke-width%3D%221.3%22%20opacity%3D%22.24%22%3E%3Cellipse%20cx%3D%22800%22%20cy%3D%22260%22%20rx%3D%22580%22%20ry%3D%22205%22%2F%3E%3Cellipse%20cx%3D%22800%22%20cy%3D%22260%22%20rx%3D%22580%22%20ry%3D%22125%22%2F%3E%3Cellipse%20cx%3D%22800%22%20cy%3D%22260%22%20rx%3D%22580%22%20ry%3D%2245%22%2F%3E%3Cellipse%20cx%3D%22800%22%20cy%3D%22260%22%20rx%3D%22350%22%20ry%3D%22205%22%2F%3E%3Cellipse%20cx%3D%22800%22%20cy%3D%22260%22%20rx%3D%22150%22%20ry%3D%22205%22%2F%3E%3Cpath%20d%3D%22M220%20260H1380M800%2055V465%22%2F%3E%3C%2Fg%3E%0A%3Cg%20fill%3D%22none%22%20stroke%3D%22%23b8e5ff%22%20stroke-width%3D%222%22%20stroke-dasharray%3D%225%209%22%20opacity%3D%22.55%22%3E%3Cpath%20d%3D%22M290%20230Q540%20-30%201080%20155T1400%20320%22%2F%3E%3Cpath%20d%3D%22M290%20230Q670%20410%201080%20155%22%2F%3E%3Cpath%20d%3D%22M1080%20155Q1200%20300%201320%20380%22%2F%3E%3C%2Fg%3E%3Cg%20fill%3D%22%23b9e7ff%22%20opacity%3D%22.8%22%3E%3Ccircle%20cx%3D%22290%22%20cy%3D%22230%22%20r%3D%225%22%2F%3E%3Ccircle%20cx%3D%221080%22%20cy%3D%22155%22%20r%3D%225%22%2F%3E%3Ccircle%20cx%3D%221400%22%20cy%3D%22320%22%20r%3D%225%22%2F%3E%3Ccircle%20cx%3D%221320%22%20cy%3D%22380%22%20r%3D%224%22%2F%3E%3C%2Fg%3E%0A%3Cpath%20d%3D%22M0%20715H1600V900H0Z%22%20fill%3D%22url(%23sea)%22%2F%3E%0A%3Cg%20stroke%3D%22%23a6d2f4%22%20stroke-width%3D%223%22%20fill%3D%22none%22%20opacity%3D%22.38%22%3E%3Cpath%20d%3D%22M40%20690V365H260V690M40%20365L110%20275H340L260%20365M110%20275V690M260%20365L340%20275M340%20275V465M40%20365H400M400%20365V410M400%20410V500%22%2F%3E%3Cpath%20d%3D%22M200%20690V420H390V690M200%20420L260%20340H465L390%20420M260%20340V690M390%20420L465%20340M465%20340V470M200%20420H500M500%20420V535%22%2F%3E%3C%2Fg%3E%0A%3Cg%20opacity%3D%22.75%22%3E%3Cpath%20d%3D%22M-30%20680H465L540%20650L492%20750H45Z%22%20fill%3D%22%23142c49%22%20stroke%3D%22%238bbde8%22%20stroke-opacity%3D%22.7%22%20stroke-width%3D%222%22%2F%3E%3Crect%20x%3D%2255%22%20y%3D%22603%22%20width%3D%22368%22%20height%3D%2275%22%20fill%3D%22url(%23boxes)%22%2F%3E%3Crect%20x%3D%22101%22%20y%3D%22553%22%20width%3D%22276%22%20height%3D%2250%22%20fill%3D%22url(%23boxes)%22%2F%3E%3Cpath%20d%3D%22M18%20675V570H55V675M18%20588H55M30%20570V542%22%20fill%3D%22%2326496a%22%20stroke%3D%22%23a8d5f6%22%20stroke-opacity%3D%22.7%22%20stroke-width%3D%222%22%2F%3E%3C%2Fg%3E%0A%3Cg%20opacity%3D%22.65%22%3E%3Cpath%20d%3D%22M1110%20718H1600V755H1110Z%22%20fill%3D%22%23132b43%22%20stroke%3D%22%238dbce1%22%20stroke-opacity%3D%22.5%22%2F%3E%3Crect%20x%3D%221190%22%20y%3D%22618%22%20width%3D%22414%22%20height%3D%22100%22%20fill%3D%22url(%23boxes)%22%2F%3E%3Crect%20x%3D%221282%22%20y%3D%22568%22%20width%3D%22276%22%20height%3D%2250%22%20fill%3D%22url(%23boxes)%22%2F%3E%3Cpath%20d%3D%22M1210%20618V440H1510V618M1210%20440L1270%20390H1570L1510%20440M1270%20390V618M1510%20440L1570%20390M1430%20440V560%22%20fill%3D%22none%22%20stroke%3D%22%23a6d2f4%22%20stroke-width%3D%223%22%20opacity%3D%22.65%22%2F%3E%3Crect%20x%3D%221090%22%20y%3D%22748%22%20width%3D%22145%22%20height%3D%2249%22%20rx%3D%223%22%20fill%3D%22url(%23boxes)%22%2F%3E%3Cpath%20d%3D%22M1235%20797V758H1260L1285%20780V797Z%22%20fill%3D%22%23315676%22%20stroke%3D%22%23a6d2f4%22%2F%3E%3Cpath%20d%3D%22M1245%20762H1258L1270%20777H1245Z%22%20fill%3D%22%239cc7eb%22%20opacity%3D%22.6%22%2F%3E%3Ccircle%20cx%3D%221115%22%20cy%3D%22800%22%20r%3D%2210%22%20fill%3D%22%230e2036%22%20stroke%3D%22%23a6d2f4%22%2F%3E%3Ccircle%20cx%3D%221265%22%20cy%3D%22800%22%20r%3D%2210%22%20fill%3D%22%230e2036%22%20stroke%3D%22%23a6d2f4%22%2F%3E%3C%2Fg%3E%0A%3Cg%20fill%3D%22none%22%20stroke%3D%22%239bc9ed%22%20opacity%3D%22.18%22%3E%3Cpath%20d%3D%22M0%20775Q200%20765%20400%20775T800%20775T1200%20775T1600%20775%22%2F%3E%3Cpath%20d%3D%22M0%20825Q200%20815%20400%20825T800%20825T1200%20825T1600%20825%22%2F%3E%3Cpath%20d%3D%22M0%20865Q200%20855%20400%20865T800%20865T1200%20865T1600%20865%22%2F%3E%3C%2Fg%3E%0A%3Cg%20fill%3D%22%23c4def3%22%20opacity%3D%22.48%22%20font-family%3D%22Arial%2Csans-serif%22%20font-size%3D%2212%22%20letter-spacing%3D%223%22%3E%3Ctext%20x%3D%2255%22%20y%3D%22850%22%3EOCEAN%20FREIGHT%20%C2%B7%20PORT%20OPERATIONS%3C%2Ftext%3E%3Ctext%20x%3D%221545%22%20y%3D%22850%22%20text-anchor%3D%22end%22%3EGLOBAL%20SHIPPING%20%C2%B7%20INTERMODAL%3C%2Ftext%3E%3C%2Fg%3E%3C%2Fsvg%3E") center center / cover no-repeat,radial-gradient(ellipse at 12% 18%,#3579ba 0%,transparent 46%),radial-gradient(ellipse at 88% 15%,#6253a4 0%,transparent 42%),radial-gradient(ellipse at 76% 90%,#147e8a 0%,transparent 44%),linear-gradient(145deg,#101d38,#172b53 55%,#111e36)!important;background-attachment:fixed!important}
    [data-testid="stMainBlockContainer"],.block-container {max-width:390px!important;width:calc(100% - 36px)!important;min-height:100dvh!important;display:flex!important;flex-direction:column!important;justify-content:center!important;padding:28px 0!important;margin:auto!important}
    [data-testid="stMain"] [data-testid="stForm"] {background:rgba(20,32,56,.76)!important;backdrop-filter:blur(24px);-webkit-backdrop-filter:blur(24px);border:1px solid rgba(255,255,255,.24)!important;border-radius:28px!important;padding:32px!important;box-shadow:0 24px 80px rgba(0,0,0,.32)!important}
    .gtms-login-brand {text-align:center;color:#ff8758;font-size:34px;font-weight:800;letter-spacing:-1.8px;line-height:1.2;margin:4px 0 16px}
    .gtms-login-title {text-align:center;color:#fff;font-size:24px;font-weight:650;line-height:1.35;margin:0 0 8px}
    .gtms-login-sub {text-align:center;color:#d4e0f1;font-size:12px;line-height:1.5;margin-bottom:22px}
    [data-testid="stForm"] label p {color:#e6edf8!important;font-size:13px!important}
    [data-testid="stForm"] [data-baseweb="input"] {background:#f5f7fc!important;border:1px solid #dbe3ef!important;border-radius:12px!important}
    [data-testid="stForm"] [data-baseweb="input"] input {color:#17263c!important;background:transparent!important}
    [data-testid="stForm"] [data-baseweb="input"] button {color:#17263c!important}
    [data-testid="stFormSubmitButton"] button {width:100%!important;background:#0071e3!important;color:white!important;border:0!important;border-radius:12px!important;min-height:44px!important}
    [data-testid="stFormSubmitButton"] button:hover {background:#005bbd!important}
    [data-testid="stFormSubmitButton"] button p {color:white!important;font-size:14px!important}
    [data-testid="stHeader"] {background:transparent!important}
    @media(max-width:480px){[data-testid="stMain"] [data-testid="stForm"]{padding:24px!important}}
    </style>""", unsafe_allow_html=True)
    with st.form("user_login", clear_on_submit=True):
        st.markdown('<div class="gtms-login-brand">VEVOR®</div><div class="gtms-login-title">全球运输管理系统</div><div class="gtms-login-sub">Global Transportation Management System</div>', unsafe_allow_html=True)
        username = st.text_input("用户名", value="admin")
        password = st.text_input("密码", type="password")
        submitted = st.form_submit_button("登录工作台", type="primary", use_container_width=True)
    if submitted:
        verified = authenticate(username, password)
        if verified:
            st.session_state.clear()
            st.session_state["auth_username"] = verified["username"]
            st.rerun()
        st.error("登录失败：请核实账号、密码及账号启用状态。")
    st.stop()


def _user_rows():
    with _connect() as conn:
        return conn.execute(
            "SELECT username, role, enabled, created_at FROM users ORDER BY username"
        ).fetchall()


def _verified_user(username):
    # A fresh connection verifies the committed row is visible beyond the write transaction.
    with _connect() as conn:
        return conn.execute(
            "SELECT username, role, enabled FROM users WHERE lower(username)=lower(?)",
            (username,),
        ).fetchone()


def manage_users(user):
    if not is_admin(user):
        st.error("仅管理员可访问用户管理。")
        return
    st.subheader("👥 用户管理")
    st.caption("用户账号保存在当前应用实际连接的数据库。创建成功后会使用独立连接核实持久化结果。")
    st.caption("当前数据库：" + ("Neon PostgreSQL" if is_neon() else "SQLite（本地）"))
    message = st.session_state.pop("user_management_notice", None)
    if message:
        st.success(message)

    with st.expander("➕ 新建用户"):
        with st.form("create_user", clear_on_submit=True):
            username = st.text_input("新用户名")
            password = st.text_input("初始密码（至少12位）", type="password")
            role = st.selectbox("角色", ROLES)
            submit = st.form_submit_button("创建账号")
        if submit:
            username = username.strip()
            allowed = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-"
            if not username or len(username) > 64 or any(c not in allowed for c in username):
                st.error("用户名仅允许英文字母、数字、下划线、点和短横线，最长64位。")
            elif len(password) < 12:
                st.error("密码至少12位。")
            else:
                try:
                    if _verified_user(username) is not None:
                        st.error("用户名已存在（用户名不区分大小写）。")
                    else:
                        salt, digest = _new_password(password)
                        now = datetime.now(timezone.utc).isoformat()
                        with _connect() as conn:
                            conn.execute(
                                "INSERT INTO users (username,salt,password_hash,role,enabled,created_at,updated_at) "
                                "VALUES (?,?,?,?,?,?,?)",
                                (username, salt, digest, role, 1, now, now),
                            )
                        saved = _verified_user(username)
                        if saved is None or saved["role"] != role or not saved["enabled"]:
                            st.error("写入后未能从数据库重新读取到该账号，创建未通过验证。请检查数据库连接和日志。")
                        else:
                            st.session_state["user_management_notice"] = (
                                f"账号 {saved['username']} 已提交数据库并通过独立连接验证。"
                            )
                            st.rerun()
                except (sqlite3.IntegrityError, psycopg.errors.UniqueViolation):
                    st.error("用户名已存在。")
                except Exception as exc:
                    st.error("创建账号失败，请检查数据库连接和写入权限。")
                    st.caption("错误类型：" + type(exc).__name__)

    try:
        rows = _user_rows()
    except Exception as exc:
        st.error("无法刷新用户列表。")
        st.caption("错误类型：" + type(exc).__name__)
        return

    st.markdown("#### 已保存用户")
    st.caption(f"当前数据库共 {len(rows)} 个账号；此列表每次打开页面都从数据库重新查询。")
    st.dataframe(
        [{"用户名": r["username"], "角色": r["role"],
          "状态": "启用" if r["enabled"] else "停用",
          "创建时间": str(r["created_at"])[:19]} for r in rows],
        hide_index=True, use_container_width=True,
    )
    if not rows:
        st.info("当前数据库中没有用户。")
        return
    with st.expander("🛠️ 修改账号 / 重置密码"):
        selected = st.selectbox("选择账号", [r["username"] for r in rows])
        existing = next(r for r in rows if r["username"] == selected)
        with st.form("edit_user"):
            new_role = st.selectbox("角色", ROLES, index=ROLES.index(existing["role"]))
            enabled = st.checkbox("启用账号", value=bool(existing["enabled"]))
            new_password = st.text_input("重置密码（留空则不修改）", type="password")
            save = st.form_submit_button("保存修改")
        if save:
            if new_password and len(new_password) < 12:
                st.error("新密码至少12位。")
            elif selected.lower() == user["username"].lower() and (not enabled or new_role != "管理员"):
                st.error("不能停用自己或取消自己的管理员权限。")
            else:
                try:
                    with _connect() as conn:
                        if new_password:
                            salt, digest = _new_password(new_password)
                            conn.execute(
                                "UPDATE users SET role=?, enabled=?, salt=?, password_hash=?, updated_at=? WHERE username=?",
                                (new_role, int(enabled), salt, digest,
                                 datetime.now(timezone.utc).isoformat(), selected),
                            )
                        else:
                            conn.execute(
                                "UPDATE users SET role=?, enabled=?, updated_at=? WHERE username=?",
                                (new_role, int(enabled), datetime.now(timezone.utc).isoformat(), selected),
                            )
                    saved = _verified_user(selected)
                    if saved is None or saved["role"] != new_role or bool(saved["enabled"]) != enabled:
                        st.error("修改后验证失败，请检查数据库状态。")
                    else:
                        st.session_state["user_management_notice"] = f"账号 {selected} 修改成功并通过数据库验证。"
                        st.rerun()
                except Exception as exc:
                    st.error("保存账号修改失败。")
                    st.caption("错误类型：" + type(exc).__name__)


def change_own_password(user):
    st.subheader("修改我的密码")
    with st.form("change_own_password", clear_on_submit=True):
        old = st.text_input("当前密码", type="password")
        new = st.text_input("新密码（至少12位）", type="password")
        confirm = st.text_input("确认新密码", type="password")
        submit = st.form_submit_button("修改密码")
    if submit:
        if not authenticate(user["username"], old):
            st.error("当前密码不正确。")
        elif len(new) < 12 or new != confirm:
            st.error("新密码至少12位，且两次输入必须一致。")
        else:
            salt, digest = _new_password(new)
            with _connect() as conn:
                conn.execute("UPDATE users SET salt=?, password_hash=?, updated_at=? WHERE username=?",
                             (salt, digest, datetime.now(timezone.utc).isoformat(), user["username"]))
            st.success("密码修改成功。")

