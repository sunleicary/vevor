"""GPA import availability. Keep credentials and rate limits on the server."""
import json
import os
import re
from urllib.parse import urlencode
from urllib.request import Request
from zoneinfo import ZoneInfo

from db_backend import connect
from houston_evp import fetch, LookupFailure

BASE = "https://api.gaports.com"
ET = ZoneInfo("America/New_York")
FIELDS = ("containerNbr", "lineStatus", "customsStatus", "available", "hasOtherHolds",
          "facilityId", "vessel", "lineId", "discharged", "ingate", "outgate", "eta",
          "dwell", "sizeTypeHeight", "locType")


def numbers(text):
    ids = list(dict.fromkeys(re.split(r"[,，;；\s]+", text.strip().upper())))
    if len(ids) > 50 or not all(re.fullmatch("[A-Z]{4}[0-9]{7}", i) for i in ids):
        raise LookupFailure("请输入 1–50 个完整柜号，每个柜号为 4 位字母和 7 位数字。")
    return ids


def initialize():
    with connect(None) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS gtms_gpa_state (
            id integer PRIMARY KEY CHECK(id=1), sealed text, auth_after timestamptz,
            query_after timestamptz)""")
        db.execute("INSERT INTO gtms_gpa_state(id) VALUES(1) ON CONFLICT DO NOTHING")
        db.execute("""CREATE TABLE IF NOT EXISTS gtms_gpa_cache (
            number text PRIMARY KEY, payload text NOT NULL, checked timestamptz NOT NULL)""")
        return db.execute("SELECT sealed FROM gtms_gpa_state WHERE id=1").fetchone()[0]


def box():
    import base64
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    from db_backend import database_url
    from psycopg.conninfo import conninfo_to_dict

    key = os.getenv("GPA_VAULT_SECRET") or conninfo_to_dict(database_url()).get("password")
    if not key:
        raise LookupFailure("缺少加密配置，请设置 GPA_VAULT_SECRET。")
    kdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"vevorgtms/gpa/v1")
    return Fernet(base64.urlsafe_b64encode(kdf.derive(key.encode())))


def reserve(auth=False):
    # Atomic conditional update; commit before HTTP so concurrent sessions share one slot.
    col, interval = ("auth_after", "15 seconds") if auth else ("query_after", "60 minutes")
    with connect(None) as db:
        ok = db.execute(f"""UPDATE gtms_gpa_state SET {col}=now()+interval '{interval}'
            WHERE id=1 AND ({col} IS NULL OR {col}<=now()) RETURNING id""").fetchone()
        if not ok:
            raise LookupFailure("认证请求间隔过短，请稍后再试。" if auth else "本小时查询额度已使用。")


def token(credentials):
    user, password, secret = credentials
    if not all(credentials):
        raise LookupFailure("请填写 GPA 用户名、密码和 Client Secret。")
    reserve(auth=True)
    data = urlencode(dict(grant_type="password", client_id="kong", audience="profile",
                          username=user, password=password, client_secret=secret)).encode()
    result = fetch(Request(BASE + "/token", data=data,
                           headers={"Content-Type": "application/x-www-form-urlencoded"}), "GPA 认证")
    value = result.get("access_token")
    if not isinstance(value, str) or not value or re.search(r"\s", value):
        raise LookupFailure("GPA 未返回有效令牌。")
    return value


EVENTS = {
    "UNIT_DISCH": "卸船", "UNIT_LOAD": "装载", "UNIT_UNDO_DISCH": "撤销卸船",
    "UNIT_UNDO_LOAD": "撤销装载", "UNIT_IN_VESSEL": "船舶进场事件",
    "UNIT_OUT_VESSEL": "船舶出场事件", "UNIT_IN_GATE": "进闸", "UNIT_OUT_GATE": "出闸",
    "RAILINTIN": "铁路交接入场", "RAILINTOUT": "铁路交接出场",
    "UNIT_CTR_AVAILABLE": "转为可提", "UNIT_CTR_NOT_AVAILABLE": "转为不可提",
}


def activity(ids, bearer):
    req = Request(BASE + "/container-activity",
                  data=json.dumps({"containerNbrs": ids, "eventTypeIds": list(EVENTS)}).encode(),
                  headers={"Authorization": "Bearer " + bearer, "Content-Type": "application/json",
                           "Accept": "application/json"})
    rows = fetch(req, "GPA 历史动态查询", allow_list=True)
    visits = {n: [] for n in ids}
    for row in ([rows] if isinstance(rows, dict) else rows):
        if not isinstance(row, dict) or row.get("containerNbr") not in ids:
            raise LookupFailure("历史动态返回的柜号与请求不符。")
        events = row.get("events")
        if not isinstance(events, list) or any(
                not isinstance(e, dict) or not isinstance(e.get("eventType"), str)
                or not isinstance(e.get("eventTime"), str) for e in events):
            raise LookupFailure("GPA 历史事件格式异常。")
        visit = {k: row.get(k) for k in ("terminal", "inVesselName", "lineId", "inTime",
                                         "outTime", "outCarrierMode", "category")}
        visit["events"] = sorted([{"eventTime": e["eventTime"], "eventType": e["eventType"]}
                                  for e in events], key=lambda e: e["eventTime"])
        visits[row["containerNbr"]].append(visit)
    return {n: {"visits": v} for n, v in visits.items()}


def show_history(st, row):
    if row.get("history_error"):
        st.warning("可提状态未匹配，历史查询未完成。" + row["history_error"])
        return
    st.caption("当前可提状态未匹配。以下为 GPA 历史记录，请核对航次时间，不能据此判断 ATL 场站当前是否可提。")
    for v in sorted(row["visits"], key=lambda v: v["inTime"] or "", reverse=True):
        st.table([{"码头": v["terminal"], "类别": v["category"], "船名": v["inVesselName"],
                   "航司": v["lineId"], "进场": v["inTime"], "出场": v["outTime"],
                   "出场方式": v["outCarrierMode"]}])
        if v["events"]:
            st.table([{"事件时间": e["eventTime"], "动态": EVENTS.get(e["eventType"], "其他"),
                       "事件代码": e["eventType"]} for e in v["events"]])
        else:
            st.caption("该次进出场未返回事件明细。")


def request_units(ids, bearer):
    headers = {"Authorization": "Bearer " + bearer, "Accept": "application/json"}
    if len(ids) == 1:
        req = Request(BASE + "/import-availability?" + urlencode({"containerNbr": ids[0]}), headers=headers)
    else:
        headers["Content-Type"] = "application/json"
        req = Request(BASE + "/import-availability-bulk",
                      data=json.dumps({"containerNbrs": ids}).encode(), headers=headers)
    reserve()
    result = fetch(req, "GPA 可提状态查询", allow_list=True)
    if isinstance(result, dict):
        result = [result]
    found = {}
    for row in result:
        if not isinstance(row, dict) or row.get("containerNbr") not in ids:
            raise LookupFailure("港口返回与所查柜号不匹配，未更新记录。")
        n = row["containerNbr"]
        if "available" not in row and "outgate" not in row:
            raise LookupFailure("未收到有效的可提状态，已保留原缓存。")
        if n in found:
            raise LookupFailure("港口返回重复柜号，请联系 GPA 核对。")
        found[n] = {key: row.get(key) for key in FIELDS}
    missing = [n for n in ids if n not in found]
    if missing:
        try:
            found.update(activity(missing, bearer))
        except LookupFailure as exc:
            found.update({n: {"history_error": str(exc)} for n in missing})
    with connect(None) as db:
        for n in ids:
            db.execute("""INSERT INTO gtms_gpa_cache(number,payload,checked) VALUES(?,?,now())
                ON CONFLICT(number) DO UPDATE SET payload=excluded.payload,checked=excluded.checked""",
                       (n, json.dumps(found.get(n))))
    return found


def cached(ids):
    with connect(None) as db:
        after = db.execute("SELECT query_after FROM gtms_gpa_state WHERE id=1 AND query_after>now()").fetchone()
        rows = db.execute("SELECT number,payload,checked FROM gtms_gpa_cache WHERE number=ANY(?)",
                          (ids,)).fetchall()
    return (after[0] if after else None), {r[0]: (json.loads(r[1]), r[2]) for r in rows}


def describe(row):
    if row.get("history_error"):
        return "历史查询失败"
    if "visits" in row:
        return "已查到历史动态" if row["visits"] else "可提状态及历史动态均未匹配"
    if row.get("outgate"):
        return "已出场"
    if row.get("available") is False:
        return "不可提"
    if row.get("available") is True:
        if row.get("hasOtherHolds") is True or any("HOLD" in str(row.get(k)).upper()
                                                  for k in ("lineStatus", "customsStatus")):
            return "状态冲突，待核实"
        return "可提"
    return "未知"


def show(admin):
    import streamlit as st
    st.title("萨凡纳港口海柜状态查询")
    st.caption("SAV  /  Georgia Ports Authority · 进口重柜   ｜   GPA 不提供码头或航司 LFD")
    try:
        sealed = initialize()
        creds = None
        if sealed:
            try:
                creds = json.loads(box().decrypt(sealed.encode()))
            except Exception:
                st.warning("无法解密，请管理员重新保存 GPA 凭据。")
        else:
            try:
                values = [st.secrets.get(k, default) for k, default in
                          [("GPA_USERNAME", "vevor"), ("GPA_PASSWORD", ""), ("GPA_CLIENT_SECRET", "")]]
                if all(values):
                    creds = values
            except (FileNotFoundError, ValueError):
                pass
        if admin:
            with st.expander("GPA 账号设置 · 仅管理员", expanded=not creds):
                with st.form("sav_setup", clear_on_submit=True):
                    name = st.text_input("Username", value="vevor")
                    password = st.text_input("GPA 激活时设置的密码", type="password", autocomplete="off")
                    secret = st.text_input("Client Secret", type="password", autocomplete="off")
                    if st.form_submit_button("验证并加密保存"):
                        new = [name.strip(), password, secret.strip()]
                        token(new)
                        ciphertext = box().encrypt(json.dumps(new).encode()).decode()
                        with connect(None) as db:
                            db.execute("UPDATE gtms_gpa_state SET sealed=? WHERE id=1", (ciphertext,))
                        creds = new
                        st.success("认证成功，已保存。请在 15 秒后查柜。")
        if not creds:
            st.info("请管理员先配置 GPA 账号。可查询已有缓存。")
        after, _ = cached([])
        if after:
            st.button("检查查询额度", key="sav_check")
            st.info("本轮仅查缓存，下次可请求港口时间 " + after.astimezone(ET).strftime("%m/%d %H:%M:%S %Z"))
        with st.form("sav_query"):
            raw = st.text_area("柜号", placeholder="输入一个或多个柜号，用换行、空格或逗号分隔", height=90)
            st.caption("仅限本公司业务。可提状态未匹配的柜号将自动批量补查历史动态。所有用户共享每小时一次港口查询，最多 50 柜。失败也保留冷却时间。")
            refresh = st.form_submit_button("查询港口状态", type="primary", disabled=bool(after or not creds))
            read = st.form_submit_button("仅查缓存")
        if not (refresh or read):
            return
        ids = numbers(raw)
        if refresh and after:
            raise LookupFailure("已进入限流时段，请点击仅查缓存。")
        if refresh:
            with st.spinner("正在请求 GPA…"):
                results = request_units(ids, token(creds))
                errors = sum("history_error" in r for r in results.values())
                history = sum(bool(r.get("visits")) for r in results.values())
                empty = sum(r.get("visits") == [] for r in results.values())
                current = len(ids) - errors - history - empty
                st.info(f"共 {len(ids)} 柜 · 可提接口匹配 {current} · 历史匹配 {history} · 均未匹配 {empty} · 历史查询失败 {errors}")
        _, data = cached(ids)
        if not refresh:
            st.warning("以下为历史快照，请核对采集时间。")
        for n in ids:
            if n not in data:
                st.info(n + " · 暂无缓存")
                continue
            row, checked = data[n]
            with st.container(border=True):
                st.subheader(n + " · " + (describe(row) if row else "旧缓存未匹配，请重新查询港口状态"))
                st.caption(("本次查询" if refresh else "缓存") + " · " + checked.astimezone(ET).strftime("%Y-%m-%d %H:%M:%S %Z"))
                if not row:
                    continue
                if "visits" in row or "history_error" in row:
                    show_history(st, row)
                    continue
                def value(k):
                    return "未返回" if row.get(k) in (None, "") else str(row[k])
                x,y,z = st.columns(3)
                x.metric("航司释放", value("lineStatus"))
                y.metric("海关释放", value("customsStatus"))
                z.metric("其他限制", {True:"有",False:"无"}.get(row.get("hasOtherHolds"), "未知"))
                st.table([{"码头":value("facilityId"),"航司":value("lineId"),"船名":value("vessel"),
                           "柜型":value("sizeTypeHeight"),"停留天数":value("dwell")}])
                st.table([{"ETA":value("eta"),"卸船":value("discharged"),"进场":value("ingate"),
                           "出场":value("outgate")}])
    except LookupFailure as exc:
        st.warning(str(exc))
    except Exception:
        st.error("查询未完成，请核对数据库和 GPA 配置，或稍后仅查缓存。")
