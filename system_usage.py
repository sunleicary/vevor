"""Admin-only, country-level usage telemetry; no raw IP storage."""
import re
import uuid
from datetime import datetime, timedelta, timezone
import pandas as pd
import streamlit as st
from db_backend import connect, read_sql

SCHEMA_VERSION = 1

def ensure(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS gtms_usage_events_v1 (
        event_id TEXT PRIMARY KEY, app_name TEXT NOT NULL,
        occurred_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
        username TEXT NOT NULL, session_id TEXT NOT NULL,
        country TEXT NOT NULL, event_type TEXT NOT NULL, module TEXT NOT NULL
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS gtms_usage_app_time_idx ON gtms_usage_events_v1(app_name, occurred_at)")

def country_code():
    # Country headers are proxy hints, not verified physical location.
    try:
        headers = st.context.headers
        for key in ("CF-IPCountry", "X-Vercel-IP-Country", "CloudFront-Viewer-Country"):
            value = str(headers.get(key, "")).strip().upper()
            if re.fullmatch("[A-Z]{2}", value) and value not in ("XX", "ZZ", "T1"):
                return value
    except Exception:
        pass
    return "未知"

def record(user, module, app_name):
    try:
        username = str(user["username"])
        state = st.session_state
        if state.get("_usage_username") != username or "_usage_session" not in state:
            state["_usage_username"] = username
            state["_usage_session"] = uuid.uuid4().hex
            state["_usage_country"] = country_code()
            state.pop("_usage_last_module", None)
        session = state["_usage_session"]
        last = state.get("_usage_last_module")
        if last == module:
            return
        with connect(None) as conn:
            ensure(conn)
            if last is None:
                conn.execute("""INSERT INTO gtms_usage_events_v1
                    (event_id,app_name,username,session_id,country,event_type,module)
                    VALUES (?,?,?,?,?,?,?) ON CONFLICT (event_id) DO NOTHING""",
                    (session+"-login",app_name,username,session,state["_usage_country"],"login",""))
            conn.execute("""INSERT INTO gtms_usage_events_v1
                (event_id,app_name,username,session_id,country,event_type,module)
                VALUES (?,?,?,?,?,?,?)""",
                (uuid.uuid4().hex,app_name,username,session,state["_usage_country"],"page",module))
        state["_usage_last_module"] = module
        state.pop("_usage_write_failed", None)
    except Exception:
        st.session_state["_usage_write_failed"] = True

def show(user, app_name):
    from auth import is_admin
    if not is_admin(user):
        st.error("仅系统管理员可访问。")
        return
    title, filters = st.columns([5,1],vertical_alignment="center")
    title.title("系统使用情况分析")
    with filters.popover("筛选条件",use_container_width=True):
        days = st.selectbox("统计周期（滚动天数）",[7,30,90],index=1)
    now = datetime.now(timezone.utc)
    try:
        with connect(None) as conn:
            ensure(conn)
            d = read_sql("""SELECT occurred_at,username,session_id,country,event_type,module
                FROM gtms_usage_events_v1 WHERE app_name=? AND occurred_at>=?""",
                conn,(app_name,now-timedelta(days=max(30,days))))
    except Exception:
        st.error("访问日志暂不可用，请检查数据库连接及建表权限。")
        return
    if st.session_state.get("_usage_write_failed"):
        st.warning("当前会话日志写入失败，统计可能不完整。")
    if d.empty:
        st.info("暂无访问日志，数据从功能启用后开始累计。")
        return
    d["occurred_at"] = pd.to_datetime(d["occurred_at"],utc=True)
    local = d["occurred_at"].dt.tz_convert("America/New_York")
    today = now.astimezone(__import__("zoneinfo").ZoneInfo("America/New_York")).date()
    z = d[d["occurred_at"]>=now-timedelta(days=days)].copy()
    p = z[z.event_type.eq("page")]
    login = z[z.event_type.eq("login")]
    metrics = [("今日活跃账号",d.loc[local.dt.date.eq(today),"username"].nunique()),
        ("近7天活跃账号",d.loc[d.occurred_at>=now-timedelta(days=7),"username"].nunique()),
        ("近30天活跃账号",d.loc[d.occurred_at>=now-timedelta(days=30),"username"].nunique()),
        ("区间登录会话",len(login)),("区间页面访问",len(p))]
    for col,(label,value) in zip(st.columns(5),metrics):
        col.metric(label,f"{value:,}")
    st.caption("仅统计登录后的菜单访问；刷新及同一页面筛选不重复计数。登录会话不等于独立自然人。国家为代理提供的国家代码，缺失时显示未知。")
    st.subheader("全球使用分布")
    countries = p.groupby("country").agg(访问次数=("module","size"),独立账号=("username","nunique")).join(login.groupby("country").size().rename("登录会话"),how="outer").fillna(0).astype(int)
    countries["访问占比"] = countries["访问次数"]/max(len(p),1)
    st.dataframe(countries.sort_values("访问次数",ascending=False).reset_index().rename(columns={"country":"国家代码"}),hide_index=True,use_container_width=True,column_config={"访问占比":st.column_config.NumberColumn(format="percent")})
    st.subheader("每日使用趋势（美东日期）")
    z["日期"] = z.occurred_at.dt.tz_convert("America/New_York").dt.date
    trend = z.groupby(["日期","event_type"]).size().unstack(fill_value=0).reindex(columns=["login","page"],fill_value=0).rename(columns={"login":"登录会话","page":"页面访问"})
    st.line_chart(trend)
    st.subheader("功能使用排行")
    rank = p.groupby("module").agg(访问次数=("module","size"),使用账号=("username","nunique"),最近使用=("occurred_at","max")).sort_values("访问次数",ascending=False)
    st.dataframe(rank.reset_index().rename(columns={"module":"功能模块"}),hide_index=True,use_container_width=True)
    st.subheader("使用频率")
    freq = p.groupby("username").agg(访问次数=("module","size"),活跃天数=("occurred_at",lambda v:v.dt.tz_convert("America/New_York").dt.date.nunique())).sort_values("访问次数",ascending=False)
    freq["日均访问次数"] = (freq["访问次数"]/freq["活跃天数"]).round(2)
    st.dataframe(freq.reset_index().rename(columns={"username":"账号"}),hide_index=True,use_container_width=True)
