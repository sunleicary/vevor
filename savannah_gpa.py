"""GPA import availability. Keep credentials and rate limits on the server."""
import json
import os
import re
from urllib.parse import urlencode
from urllib.request import Request
from zoneinfo import ZoneInfo

from db_backend import connect
from houston_evp import NoRedirect, LookupFailure
from urllib.request import build_opener
from urllib.error import HTTPError
from http.client import HTTPException
from datetime import datetime, timedelta
from time import monotonic
from contextlib import contextmanager


def sanitize(value):
    if isinstance(value, list):
        return [sanitize(x) for x in value]
    if isinstance(value, dict):
        return {k: ("已隐藏" if re.search("token|password|secret|authorization|cookie|api.key", k, re.I)
                    else sanitize(v)) for k, v in value.items()}
    return value


def fetch(request, stage, allow_list=False, trace=None, ids=None):
    auth = ids is None
    info = {"步骤": stage, "请求柜数": "—" if auth else len(ids), "HTTP": "—",
            "返回条数": "—", "匹配柜数": "—", "结果": "响应校验失败",
            "发起时间（美东）": datetime.now(ET).strftime("%m/%d %H:%M:%S %Z")}
    detail = {"接口": request.get_method() + " " + request.full_url.split("?")[0]}
    if not auth:
        detail["请求参数"] = json.loads(request.data) if request.data else {"containerNbr": ids[0]}
    if trace is not None:
        trace.append((info, detail))
    start = monotonic()
    try:
        with build_opener(NoRedirect).open(request, timeout=15) as response:
            info["HTTP"] = response.status
            obj = json.load(response)
    except HTTPError as exc:
        info.update(HTTP=exc.code, 结果="请求失败")
        exc.close()
        hint = {401:"请核对凭据", 403:"请核对权限", 429:"请稍后重试"}.get(exc.code, "请联系管理员")
        raise LookupFailure(f"{stage}失败（HTTP {exc.code}），{hint}。") from None
    except (OSError, HTTPException, ValueError):
        info["结果"] = "未收到完整响应" if info["HTTP"] == "—" else "响应无法解析"
        raise LookupFailure(stage + "未收到有效响应，请检查网络或稍后重试。") from None
    finally:
        info["耗时（毫秒）"] = round((monotonic() - start) * 1000)
    if not auth:
        detail["响应报文（脱敏）"] = sanitize(obj)
    if not (isinstance(obj, dict) or allow_list and isinstance(obj, list)):
        raise LookupFailure(stage + "返回格式异常。")
    return obj


def validated(trace, rows=None):
    if not trace:
        return
    info = trace[-1][0]
    info["结果"] = "成功"
    if rows is not None:
        info["返回条数"] = len(rows)
        info["匹配柜数"] = len({r["containerNbr"] for r in rows})
        if not rows:
            info["结果"] = "成功，未匹配"


@contextmanager
def diagnostics(st, admin, auth_only=False):
    trace = []
    try:
        yield trace
    finally:
        st.subheader("接口调用诊断")
        steps = ["GPA 认证"] if auth_only else ["GPA 认证", "GPA 可提状态查询", "GPA 历史动态查询"]
        actual = {info["步骤"]: info for info, _ in trace}
        st.table([{k: str(v) for k, v in actual.get(step, {"步骤": step, "结果": "未调用"}).items()} for step in steps])
        if not auth_only:
            st.caption("仅对可提接口未匹配的柜号补查历史。同一柜号可返回多条历史记录。")
        if admin and trace:
            with st.expander("管理员 · 请求参数与响应报文"):
                st.caption("认证仅显示接口地址。密钥、令牌及错误响应正文不展示。")
                for _, detail in trace:
                    st.json(detail, expanded=False)


BASE = "https://api.gaports.com"
ET = ZoneInfo("America/New_York")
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


def reserve(auth=False, schedule=False):
    # Atomic conditional update; commit before HTTP so concurrent sessions share one slot.
    col, interval = ("auth_after", "30 seconds" if schedule else "15 seconds") if auth else ("query_after", "60 minutes")
    with connect(None) as db:
        ok = db.execute(f"""UPDATE gtms_gpa_state SET {col}=now()+interval '{interval}'
            WHERE id=1 AND ({col} IS NULL OR {col}<=now()) RETURNING id""").fetchone()
        if not ok:
            raise LookupFailure("认证请求间隔过短，请稍后再试。" if auth else "本小时查询额度已使用。")


def token(credentials, trace=None, schedule=False):
    user, password, secret = credentials
    if not all(credentials):
        raise LookupFailure("请填写 GPA 用户名、密码和 Client Secret。")
    reserve(auth=True, schedule=schedule)
    data = urlencode(dict(grant_type="password", client_id="kong", audience="profile",
                          username=user, password=password, client_secret=secret)).encode()
    result = fetch(Request(BASE + "/token", data=data,
                           headers={"Content-Type": "application/x-www-form-urlencoded"}), "GPA 认证", trace=trace)
    value = result.get("access_token")
    if not isinstance(value, str) or not value or re.search(r"\s", value):
        raise LookupFailure("GPA 未返回有效令牌。")
    validated(trace)
    return value


EVENTS = {
    "UNIT_DISCH": "卸船", "UNIT_LOAD": "装载", "UNIT_UNDO_DISCH": "撤销卸船",
    "UNIT_UNDO_LOAD": "撤销装载", "UNIT_IN_VESSEL": "船舶进场事件",
    "UNIT_OUT_VESSEL": "船舶出场事件", "UNIT_IN_GATE": "进闸", "UNIT_OUT_GATE": "出闸",
    "RAILINTIN": "铁路交接入场", "RAILINTOUT": "铁路交接出场",
    "UNIT_CTR_AVAILABLE": "转为可提", "UNIT_CTR_NOT_AVAILABLE": "转为不可提",
}


def activity(ids, bearer, trace=None):
    req = Request(BASE + "/container-activity",
                  data=json.dumps({"containerNbrs": ids, "eventTypeIds": list(EVENTS)}).encode(),
                  headers={"Authorization": "Bearer " + bearer, "Content-Type": "application/json",
                           "Accept": "application/json"})
    rows = fetch(req, "GPA 历史动态查询", allow_list=True, trace=trace, ids=ids)
    visits = {n: [] for n in ids}
    for row in ([rows] if isinstance(rows, dict) else rows):
        if not isinstance(row, dict) or row.get("containerNbr") not in ids:
            raise LookupFailure("历史动态返回的柜号与请求不符。")
        events = row.get("events")
        if not isinstance(events, list) or any(
                not isinstance(e, dict) or not isinstance(e.get("eventType"), str)
                or not isinstance(e.get("eventTime"), str) for e in events):
            raise LookupFailure("GPA 历史事件格式异常。")
        visits[row["containerNbr"]].append(dict(row, events=sorted(events, key=lambda e: e["eventTime"])))
    validated(trace, [rows] if isinstance(rows, dict) else rows)
    return {n: {"visits": v} for n, v in visits.items()}


GROUPS = {
    "放行与限制": "available 可提状态 lineStatus 航司放行 customsStatus 海关放行 hasOtherHolds 其他扣留 inbondStatus 保税转运状态",
    "货柜与单证": "containerNbr 柜号 category 业务类型 lineId 航司 billOfLadings 提单号 bookingNbr 订舱号 sizeTypeHeight 尺寸及箱型 iso ISO箱型 freightKind 装载状态 grossWtInLb 毛重（磅） tempInFarenheit 温度（°F） reefer 冷藏柜 hazardous 危险品",
    "港口与运输": "facilityId 码头 terminal 码头代码 locType 位置类型 railRoad 铁路公司 vessel 船名 portOfLoad 装货港 portOfDischarge 卸货港 dwell 停留天数",
    "作业时间": "eta 预计到港 discharged 卸船 ingate 进闸 outgate 出闸 inTime 进场 outTime 出场",
    "进场运输": "inCarrierMode 运输方式 inCarrierId 运输工具编号 inVesselName 船名 inCarrierETA 预计到达 inCarrierATA 实际到达 inCarrierETD 预计离开 inCarrierATD 实际离开",
    "出场运输": "outCarrierMode 运输方式 outCarrierId 运输工具编号 outVesselName 船名 outCarrierETA 预计到达 outCarrierATA 实际到达 outCarrierETD 预计离开 outCarrierATD 实际离开",
}
CODES = {"RELEASED": "已放行", "HOLD": "扣留", "RAIL": "铁路", "TRAIN": "火车",
         "TRUCK": "卡车", "VESSEL": "船舶", "IMPRT": "进口", "EXPRT": "出口",
         "FCL": "整箱", "MTY": "空箱"}


def display(v):
    if v is None or v == "" or v == [] or v == {}:
        return "—"
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, list):
        return "、".join(display(x) for x in v)
    if isinstance(v, dict):
        return " / ".join(f"{k}：{display(x)}" for k, x in v.items())
    return f"{CODES[v]} ({v})" if v in CODES else str(v)


def details(st, record):
    extra = dict(record)
    for title, labels in GROUPS.items():
        parts = labels.split()
        fields = [(label, display(extra.pop(key))) for key, label in zip(parts[::2], parts[1::2])
                  if key in extra]
        if fields:
            st.markdown(f"**{title}**")
            cols = st.columns(3)
            for i, (label, val) in enumerate(fields):
                cols[i % 3].caption(label)
                cols[i % 3].text(val)
    if extra:
        st.markdown("**其他港口字段**")
        st.table([{"字段": k, "内容": display(v)} for k, v in extra.items()])


def show_history(st, row):
    if row.get("history_error"):
        st.warning("历史查询未完成。" + row["history_error"])
        return
    if not row["visits"]:
        st.info("两个接口均未匹配，无法判断该柜当前位置。")
        return
    st.caption("GPA 历史记录仅反映港口作业，无法判断 ATL 铁路场站当前是否可提。")
    for i, v in enumerate(sorted(row["visits"], key=lambda v: str(v.get("inTime") or ""), reverse=True), 1):
        st.subheader(f"第 {i} 次记录 · 进场 {display(v.get('inTime'))} · 出场 {display(v.get('outTime'))}")
        events = sorted(v["events"], key=lambda e: e["eventTime"])
        if events:
            st.table([{"事件时间": e["eventTime"], "动态": EVENTS.get(e["eventType"], "其他"),
                       "事件代码": e["eventType"], **({"补充信息": display({k:x for k,x in e.items()
                       if k not in ("eventTime","eventType")})} if len(e)>2 else {})} for e in events])
        else:
            st.caption("该次进出场未返回事件明细。")
        details(st, {k:x for k,x in v.items() if k != "events"})


def overview(n, row):
    status = describe(row) if row else "未匹配"
    visits = row.get("visits", [])
    v = max(visits, key=lambda x: str(x.get("inTime") or ""), default=row)
    latest = max(v.get("events", []), key=lambda e: e["eventTime"], default={})
    code = latest.get("eventType")
    return {"柜号": n, "查询结果": status, "码头": display(v.get("terminal") or v.get("facilityId")),
            "航司": display(v.get("lineId")), "航司放行": display(row.get("lineStatus")),
            "海关放行": display(row.get("customsStatus")), "出场方式": display(v.get("outCarrierMode")),
            "出场时间": display(v.get("outTime") or v.get("outgate")),
            "最近历史事件": EVENTS.get(code, code or "—"), "事件时间": display(latest.get("eventTime"))}


def request_units(ids, bearer, trace=None):
    headers = {"Authorization": "Bearer " + bearer, "Accept": "application/json"}
    if len(ids) == 1:
        req = Request(BASE + "/import-availability?" + urlencode({"containerNbr": ids[0]}), headers=headers)
    else:
        headers["Content-Type"] = "application/json"
        req = Request(BASE + "/import-availability-bulk",
                      data=json.dumps({"containerNbrs": ids}).encode(), headers=headers)
    reserve()
    result = fetch(req, "GPA 可提状态查询", allow_list=True, trace=trace, ids=ids)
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
        found[n] = row
    validated(trace, result)
    missing = [n for n in ids if n not in found]
    if missing:
        try:
            found.update(activity(missing, bearer, trace))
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


def load_credentials(st):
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
    return creds


def show_account_settings(admin):
    import streamlit as st
    if not admin:
        return
    try:
        creds = load_credentials(st)
        if admin:
            with st.expander("GPA 账号设置 · 仅管理员", expanded=True):
                with st.form("sav_setup", clear_on_submit=False):
                    name = st.text_input("Username", value=creds[0] if creds else "vevor")
                    password = st.text_input("GPA 激活时设置的密码", value=creds[1] if creds else "", type="password", autocomplete="off")
                    secret = st.text_input("Client Secret", value=creds[2] if creds else "", type="password", autocomplete="off")
                    st.caption("已保存的凭据自动填入；密码及密钥默认遮挡，可通过输入框的显示图标查看。")
                    if st.form_submit_button("验证并加密保存"):
                        new = [name.strip(), password, secret.strip()]
                        with diagnostics(st, admin, auth_only=True) as trace:
                            token(new, trace)
                        ciphertext = box().encrypt(json.dumps(new).encode()).decode()
                        with connect(None) as db:
                            db.execute("UPDATE gtms_gpa_state SET sealed=? WHERE id=1", (ciphertext,))
                        creds = new
                        st.success("认证成功，已保存。请在 15 秒后查柜。")
    except LookupFailure as exc:
        st.warning(str(exc))
    except Exception:
        st.error("GPA 账号验证或保存失败，请检查数据库及接口配置。")


def show(admin):
    import streamlit as st
    st.title("美国萨凡纳港口海柜查询")
    st.caption("SAV  /  Georgia Ports Authority · 进口重柜   ｜   GPA 不提供码头或航司 LFD")
    try:
        creds = load_credentials(st)
        if not creds:
            st.info("请管理员在系统管理 → 港口API账号管理配置 GPA 账号。可查询已有缓存。")
        mode = st.radio("查询方式", ["按柜号查询", "前三个工作日海柜历史动态"], index=int(st.query_params.get("port") == "sav-week"), horizontal=True, key="sav_lookup_mode")
        if mode == "前三个工作日海柜历史动态":
            show_weekly(st, creds)
            return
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
                with diagnostics(st, admin) as trace:
                    results = request_units(ids, token(creds, trace), trace)
                errors = sum("history_error" in r for r in results.values())
                history = sum(bool(r.get("visits")) for r in results.values())
                empty = sum(r.get("visits") == [] for r in results.values())
                current = len(ids) - errors - history - empty
                st.info(f"共 {len(ids)} 柜 · 可提接口匹配 {current} · 历史匹配 {history} · 均未匹配 {empty} · 历史查询失败 {errors}")
        _, data = cached(ids)
        if not refresh:
            st.warning("接口调用诊断 · 本次仅读取缓存，未请求 GPA。以下为历史快照，请核对采集时间。")
        st.caption("时间按 GPA 原值展示，查询时间为美国东部时间。— 表示无值。旧缓存仅含此前保存的字段。")
        if len(ids) > 1:
            st.subheader("批量查询总览")
            st.dataframe([overview(n, data[n][0] or {}) if n in data else
                          {"柜号": n, "查询结果": "暂无缓存"} for n in ids],
                         hide_index=True, use_container_width=True)
            st.caption("展开下方柜号查看全部字段及历史事件。")
        for n in ids:
            if n not in data:
                st.info(n + " · 暂无缓存")
                continue
            row, checked = data[n]
            label = describe(row) if row else "旧缓存未匹配，请重新查询港口状态"
            with st.expander(n + " · " + label, expanded=len(ids)==1):
                st.caption(("本次查询" if refresh else "缓存") + " · " + checked.astimezone(ET).strftime("%Y-%m-%d %H:%M:%S %Z"))
                if not row:
                    continue
                if "visits" in row or "history_error" in row:
                    show_history(st, row)
                else:
                    details(st, row)
                if admin:
                    st.caption("管理员核对 · 港口数据字段")
                    st.json(row, expanded=False)
    except LookupFailure as exc:
        st.warning(str(exc))
    except Exception:
        st.error("查询未完成，请核对数据库和 GPA 配置，或稍后仅查缓存。")

def vessel_schedule(creds, trace):
    bearer = token(creds, trace, schedule=True)
    request = Request(BASE + "/vessel-schedule", headers={
        "Authorization": "Bearer " + bearer, "Accept": "application/json"})
    rows = fetch(request, "GPA 船期查询", allow_list=True, trace=trace)
    if not isinstance(rows, list) or any(
        not isinstance(v, dict) or not (v.get("vesselName") or v.get("vesselId"))
        or not isinstance(v.get("shippingLines") or [], list)
        or any(not isinstance(line, dict) for line in (v.get("shippingLines") or []))
        for v in rows
    ):
        raise LookupFailure("GPA 返回的船期格式异常，未更新上次结果。")
    trace[-1][0].update(结果="成功" if rows else "成功，暂无船期", 返回条数=len(rows))
    return sanitize(rows)


def vessel_time(value):
    if not value:
        return "—"
    try:
        dt = datetime.fromisoformat(str(value))
        if dt.tzinfo:
            dt = dt.astimezone(ET)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return str(value)


def vessel_table(rows):
    result = []
    for v in rows:
        lines = v.get("shippingLines") or []
        result.append({"预计到港 ETA": vessel_time(v.get("eta")), "船名": v.get("vesselName") or v["vesselId"],
            "进口航次": v.get("inVoyage"), "码头": v.get("terminal"), "泊位": v.get("berth"),
            "航线": v.get("service"), "船舶运营商": v.get("vesselOperator"),
            "船公司": "、".join(str(x["lineName"]) for x in lines if x.get("lineName")),
            "出口航次": v.get("outVoyage"), "实际到港 ATA": vessel_time(v.get("ata")),
            "预计离港 ETD": vessel_time(v.get("etd")), "实际离港 ATD": vessel_time(v.get("atd")),
            "干柜最早进场": vessel_time(v.get("dryEarliestReceive")),
            "冷藏柜最早进场": vessel_time(v.get("reeferEarliestReceive")),
            "码头截收": vessel_time(v.get("terminalCutOff")), "船舶编号": v.get("vesselId"),
            "劳氏编号": v.get("lloydsId"), "码头位置码": v.get("terminalUnloc"),
            "收柜日期锁定": display(v.get("erdlocked"))})
    return result


def read_schedule():
    with connect(None) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS gtms_gpa_schedule (
            id integer PRIMARY KEY CHECK(id=1), checked timestamptz NOT NULL,
            payload text NOT NULL)""")
        record = db.execute("SELECT checked,payload FROM gtms_gpa_schedule WHERE id=1").fetchone()
    if record:
        return record[0].astimezone(ET), json.loads(record[1])


def save_schedule(checked, rows):
    if not rows:
        return
    payload = json.dumps(sanitize(rows), ensure_ascii=False)
    with connect(None) as db:
        db.execute("""INSERT INTO gtms_gpa_schedule(id,checked,payload) VALUES(1,?,?)
            ON CONFLICT(id) DO UPDATE SET checked=excluded.checked,payload=excluded.payload
            WHERE gtms_gpa_schedule.checked < excluded.checked""", (checked, payload))


def show_schedule(admin):
    import streamlit as st
    st.title("美国萨凡纳船舶到港计划查询")
    st.caption("GPA · 采集时起未来 28 天 · 美东时间 ｜ 优先读取数据库。筛选不调用港口，刷新船期不占用查柜额度。")
    refresh = st.button("从 GPA 刷新并保存船期", type="primary")
    try:
        snapshot = read_schedule()
    except Exception:
        st.error("船期数据库读取失败，请检查数据库连接和表权限。")
        return
    key = "sav_schedule_snapshot"
    previous = st.session_state.get(key)
    if not snapshot and previous and previous[1] and not refresh:
        try:
            save_schedule(*previous)
            snapshot = previous
            st.session_state.pop(key, None)
        except Exception:
            st.error("上次查询结果未能保存，请检查数据库写入权限。")
            return
    source = "数据库"
    if refresh or (not snapshot and not st.session_state.get("sav_schedule_attempted")):
        st.session_state["sav_schedule_attempted"] = True
        trace = []
        try:
            creds = load_credentials(st)
            if not creds:
                raise LookupFailure("请管理员在系统管理 → 港口API账号管理配置 GPA 账号。")
            with st.spinner("正在获取 GPA 船期…"):
                rows = vessel_schedule(creds, trace)
            if rows:
                checked = datetime.now(ET)
                try:
                    save_schedule(checked, rows)
                    source = "GPA 实时查询 · 已保存到数据库"
                except Exception:
                    st.error("已获取船期，但数据库写入失败。以下为本次实时数据，尚未保存。")
                    source = "GPA 实时查询 · 未保存"
                    st.session_state[key] = (checked, rows)
                snapshot = (checked, rows)
            else:
                st.warning("GPA 返回空列表，未覆盖数据库。")
        except LookupFailure as exc:
            st.error(str(exc))
        except Exception:
            st.error("未完成船期查询，请检查 GPA 配置和数据库连接。")
        if trace:
            st.caption("本次请求诊断")
            st.table([{k:str(v) for k,v in info.items() if k not in ("请求柜数","匹配柜数")} for info, _ in trace])
        if snapshot and source == "数据库":
            st.warning("本次未更新，以下为数据库中上次保存的船期。")
    if not snapshot:
        st.info("数据库暂无船期，请点击上方按钮重新获取。")
        return
    checked, rows = snapshot
    st.caption("数据来源 · " + source + " ｜ 采集时间 " + checked.strftime("%Y-%m-%d %H:%M:%S %Z"))
    if (datetime.now(ET) - checked).total_seconds() >= 86400:
        st.warning("船期已超过 24 小时，请刷新以核对最新到港安排。")
    a,b = st.columns([2,1])
    q = a.text_input("搜索船名、航次、航线、船公司或劳氏编号").strip().casefold()
    terminals = sorted({v["terminal"] for v in rows if v.get("terminal")})
    selected = b.multiselect("码头（默认全部）", terminals)
    visible = sorted([v for v in rows if (not selected or v.get("terminal") in selected)
                      and (not q or q in json.dumps(v, ensure_ascii=False).casefold())],
                     key=lambda v: vessel_time(v.get("eta")))
    for col, label, count in zip(st.columns(3), ["返回航次", "筛选后航次", "涉及码头"],
                                 [len(rows), len(visible), len({v.get("terminal") for v in visible if v.get("terminal")})]):
        col.metric(label, count)
    if not visible:
        st.info("无匹配航次，请调整筛选条件。")
        return
    table = vessel_table(visible)
    st.dataframe(table, hide_index=True, use_container_width=True)
    st.subheader("航次详情")
    labels = [f"{i+1} · {v['预计到港 ETA']} · {v['船名']} · {v['进口航次'] or '—'} · {v['码头'] or '—'}"
              for i,v in enumerate(table)]
    choice = st.selectbox("选择航次", labels)
    idx = labels.index(choice)
    details = table[idx]
    st.table([{"项目": k, "内容": str(v or "—")} for k,v in details.items()])
    lines = visible[idx].get("shippingLines")
    if lines:
        st.markdown("**各船公司收柜安排**")
        st.table([{"船公司": x.get("lineName"), "干柜最早进场": vessel_time(x.get("dryEarliestReceive")),
                   "冷藏柜最早进场": vessel_time(x.get("reeferEarliestReceive")),
                   "码头截收": vessel_time(x.get("terminalCutOff"))} for x in lines])
    if admin:
        with st.expander("管理员 · 本航次原始字段"):
            st.json(visible[idx])


def previous_workdays(now):
    cursor = now.astimezone(ET).replace(hour=0, minute=0, second=0, microsecond=0)
    days = []
    while len(days) < 3:
        cursor -= timedelta(days=1)
        if cursor.weekday() < 5:
            days.append(cursor)
    return days[::-1]


def weekly_activity(creds, start, end, trace):
    payload = {"eventTypeIds": list(EVENTS),
               "eventFromDate": start.strftime("%Y-%m-%dT%H:%M:%S"),
               "eventToDate": end.strftime("%Y-%m-%dT%H:%M:%S")}
    bearer = token(creds, trace, schedule=True)
    request = Request(BASE + "/container-activity", data=json.dumps(payload).encode(),
                      headers={"Authorization": "Bearer " + bearer, "Content-Type": "application/json",
                               "Accept": "application/json"})
    rows = fetch(request, "GPA 前三个工作日历史动态", allow_list=True, trace=trace)
    if isinstance(rows, dict) and "containerNbr" in rows:
        rows = [rows]
    if not isinstance(rows, list):
        raise LookupFailure("历史动态响应结构异常，未更新数据库。")
    info = trace[-1][0]
    info["返回条数"] = len(rows)
    visits = []
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("containerNbr"), str)
                or not row["containerNbr"].strip() or not isinstance(row.get("events"), list)):
            raise LookupFailure("历史记录缺少柜号或事件列表，未更新数据库。")
        events = []
        for e in row["events"]:
            if not isinstance(e, dict) or not isinstance(e.get("eventType"), str):
                raise LookupFailure("历史事件格式异常，未更新数据库。")
            try:
                stamp = datetime.fromisoformat(e.get("eventTime"))
            except (TypeError, ValueError):
                raise LookupFailure("无法解析历史事件时间，未更新数据库。") from None
            stamp = stamp.astimezone(ET) if stamp.tzinfo else stamp.replace(tzinfo=ET)
            if start <= stamp < end and stamp.weekday() < 5:
                events.append({"eventTime": stamp.strftime("%Y-%m-%d %H:%M:%S %Z"),
                               "eventType": e["eventType"]})
        if events:
            visit = {k: row.get(k) for k in ("containerNbr", "terminal", "lineId", "category",
                     "inVesselName", "outCarrierMode", "inTime", "outTime", "sizeTypeHeight")}
            visits.append(dict(visit, events=events))
    info.update(结果="成功" if visits else "成功，前三个工作日无匹配事件",
                匹配柜数=len({v["containerNbr"] for v in visits}),
                前三个工作日事件数=sum(len(v["events"]) for v in visits))
    return visits


def week_cache(start, end=None, visits=None):
    with connect(None) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS gtms_gpa_three_day_activity (
            window_start date PRIMARY KEY, checked timestamptz NOT NULL, payload text NOT NULL)""")
        if visits:
            db.execute("""INSERT INTO gtms_gpa_three_day_activity(window_start,checked,payload)
                VALUES(?,?,?) ON CONFLICT(window_start) DO UPDATE SET
                checked=excluded.checked,payload=excluded.payload
                WHERE gtms_gpa_three_day_activity.checked < excluded.checked""",
                (start.date(), end, json.dumps(visits, ensure_ascii=False)))
        row = db.execute("SELECT checked,payload FROM gtms_gpa_three_day_activity WHERE window_start=?",
                         (start.date(),)).fetchone()
    if row:
        return row[0].astimezone(ET), json.loads(row[1])


def weekly_table(visits):
    records = []
    for v in visits:
        for e in v["events"]:
            code = e["eventType"]
            records.append({"时间（美东）": e["eventTime"], "柜号": v["containerNbr"],
                            "动态": EVENTS.get(code, code), "码头": v["terminal"], "航司": v["lineId"],
                            "船名": v["inVesselName"], "类别": display(v["category"]),
                            "出场方式": display(v["outCarrierMode"]), "柜型": v["sizeTypeHeight"],
                            "进场时间": v["inTime"], "出场时间": v["outTime"], "事件代码": code})
    return sorted(records, key=lambda r: r["时间（美东）"], reverse=True)


def show_weekly(st, creds):
    days = previous_workdays(datetime.now(ET))
    start, end = days[0], days[-1] + timedelta(days=1)
    dates = "、".join(d.strftime("%Y-%m-%d") for d in days)
    st.subheader("前三个工作日海柜历史动态")
    st.caption(f"美东时间 · {dates} · 不含今天，按周一至周五计算 · GPA 账号可见范围 · 仅查询历史事件，不占用查柜额度。")
    refresh = st.button("从 GPA 更新前三个工作日动态", type="primary")
    snapshot = week_cache(start)
    key = "sav_three_day_attempt"
    if refresh or (not snapshot and creds and st.session_state.get(key) != start.date()):
        if not creds:
            st.warning("未配置 GPA 账号，无法刷新。")
        else:
            st.session_state[key] = start.date()
            trace = []
            previous = snapshot
            try:
                with st.spinner("正在查询前三个工作日卸船、放行状态变化、闸口和铁路交接事件…"):
                    visits = weekly_activity(creds, start, end, trace)
                if visits:
                    checked = datetime.now(ET)
                    try:
                        snapshot = week_cache(start, checked, visits)
                        st.success("前三个工作日动态已保存至数据库。")
                    except Exception:
                        snapshot = (checked, visits)
                        st.warning("数据库写入失败，以下为未保存的实时结果。")
                else:
                    st.warning("本次未匹配到所选日期的事件，未覆盖数据库。")
            except LookupFailure as exc:
                st.error(str(exc))
            if trace:
                st.table([{k:str(v) for k,v in info.items() if k != "请求柜数"} for info,_ in trace])
            if snapshot and snapshot is previous:
                st.warning("当前显示上次保存的记录。")
    if not snapshot:
        st.info("数据库暂无前三个工作日记录。可使用上方按钮重新查询。")
        return
    checked, visits = snapshot
    st.caption(f"采集时间 {checked:%Y-%m-%d %H:%M:%S %Z} · 筛选仅读取已获取的数据。历史可提事件不代表当前可提。")
    records = weekly_table(visits)
    a,b,c = st.columns([2,2,1])
    q = a.text_input("柜号、船名或航司", key="sav_week_search").strip().upper()
    kinds = b.multiselect("事件类型", sorted({r["动态"] for r in records}), key="sav_week_kinds")
    days = c.multiselect("事件日期", sorted({r["时间（美东）"][:10] for r in records}), key="sav_week_days")
    selected = [r for r in records if (not kinds or r["动态"] in kinds)
                and (not days or r["时间（美东）"][:10] in days)
                and (not q or any(q in str(r[k] or "").upper() for k in ("柜号","船名","航司")))]
    def count(*codes):
        return len({r["柜号"] for r in selected if not codes or r["事件代码"] in codes})
    for col,label,n in zip(st.columns(5), ["柜量（去重）","事件数","发生卸船","转为可提","铁路交接"],
                          [count(),len(selected),count("UNIT_DISCH"),count("UNIT_CTR_AVAILABLE"),
                           count("RAILINTIN","RAILINTOUT")]):
        col.metric(label,n)
    if selected:
        st.dataframe(selected, hide_index=True, use_container_width=True)
    else:
        st.info("没有符合筛选条件的事件。")

GLOBAL_PORT_LABELS_V2 = True
