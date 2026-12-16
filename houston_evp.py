"""Read-only Port Houston EVP lookup. Persist only encrypted credentials; tokens are request-scoped."""
import json
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError

TOKEN = "https://auth-v1.america.naviscloudops.com/auth/realms/phaprod/protocol/openid-connect/token"
UNITS = "https://api.america.naviscloudops.com/v3/evp/inventory/units"
CT = ZoneInfo("America/Chicago")
FIELDS = ("unitId,category,line,transitState,stopFlags.stoppedRoad,impediments.impedimentRoad,"
          "timestamps.timeIn,timestamps.timeOut,ufvFlex.flexDate02,ufvBilling.lineLastFreeDay,"
          "ufvBilling.paidThruDay,actualIbVisit.visitId")


class LookupFailure(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(request, stage, allow_list=False, trace=None):
    try:
        with build_opener(NoRedirect).open(request, timeout=15) as response:
            if trace is not None:
                trace.append(response.status)
            obj = json.load(response)
        if isinstance(obj, dict) or (allow_list and isinstance(obj, list)):
            return obj
    except HTTPError as exc:
        hint = {401: "请核对港口凭据", 403: "请核对接口授权", 429: "请稍后重试"}.get(exc.code, "请联系管理员")
        raise LookupFailure(f"{stage}失败（HTTP {exc.code}），{hint}。") from None
    except (OSError, ValueError):
        pass
    raise LookupFailure(stage + "未收到有效响应，请检查网络或稍后重试。")


def _box():
    import base64
    import os
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    from db_backend import database_url
    from psycopg.conninfo import conninfo_to_dict

    # Key material stays outside Neon. Re-enroll after rotating the backing secret.
    source = os.environ.get("HOUSTON_VAULT_SECRET") or conninfo_to_dict(database_url()).get("password")
    if not source:
        raise LookupFailure("缺少加密配置，请管理员设置 HOUSTON_VAULT_SECRET。")
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
               info=b"vevorgtms/houston-evp/v1").derive(source.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def _load():
    from db_backend import connect
    with connect(None) as db:
        if not db.execute("SELECT to_regclass('public.gtms_houston_credentials')").fetchone()[0]:
            return None
        row = db.execute("SELECT encrypted FROM public.gtms_houston_credentials WHERE id=1").fetchone()
    if not row:
        return None
    return json.loads(_box().decrypt(row[0].encode()))


def _save(client, secret, replace):
    from db_backend import connect
    sealed = _box().encrypt(json.dumps([client, secret]).encode()).decode()
    conflict = ("DO UPDATE SET encrypted=excluded.encrypted, updated_at=CURRENT_TIMESTAMP"
                if replace else "DO NOTHING")
    with connect(None) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS public.gtms_houston_credentials (
            id smallint PRIMARY KEY CHECK (id = 1), encrypted text NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        db.execute("INSERT INTO public.gtms_houston_credentials(id,encrypted) VALUES (1,?) "
                   "ON CONFLICT (id) " + conflict, (sealed,))


def _configure(st, admin, settings=False):
    from cryptography.fernet import InvalidToken
    locked = False
    try:
        saved = _load()
    except InvalidToken:
        saved = None
        locked = True
        st.warning("已保存的凭据无法解密。请管理员重新验证并保存。")
    except Exception:
        st.error("暂时无法读取休斯顿港凭据，请检查数据库配置。")
        return None
    if admin and settings:
        with st.expander("管理员 · 休斯顿港账号设置", expanded=not saved):
            st.caption("验证通过后加密保存，授权运营人员可直接查柜。更换加密来源后需重新保存。")
            with st.form("houston_credentials", clear_on_submit=True):
                client = st.text_input("Client ID", value=saved[0] if saved else "pha-vevor")
                secret = st.text_input("Client Secret", type="password", autocomplete="off")
                save = st.form_submit_button("验证并加密保存")
            if save:
                client, secret = client.strip(), secret.strip()
                if not client or not secret:
                    st.warning("请填写完整账号和密钥。")
                else:
                    try:
                        _authenticate(client, secret)
                        _save(client, secret, replace=True)
                        saved = [client, secret]
                        st.success("认证通过，账号已加密保存。")
                    except LookupFailure as exc:
                        st.warning(str(exc))
                    except Exception:
                        st.error("未完成验证和保存，请检查数据库权限及加密配置。")
    if saved:
        return saved
    if not locked:
        try:
            client = st.secrets.get("HOUSTON_CLIENT_ID", "pha-vevor")
            secret = st.secrets.get("HOUSTON_CLIENT_SECRET", "")
            if client and secret:
                return [client.strip(), secret.strip()]
        except (FileNotFoundError, ValueError):
            pass
    if not settings:
        st.info("请管理员在系统管理 → 港口API账号管理中配置休斯顿港账号。")
    return None


def _authenticate(client, secret):
    body = urlencode(dict(client_id=client, client_secret=secret, grant_type="client_credentials"))
    token = fetch(Request(TOKEN, data=body.encode()), "港口认证").get("access_token")
    if not isinstance(token, str) or not token or re.search(r"\s", token):
        raise LookupFailure("认证响应缺少有效令牌。")
    return token


def lookup(number, client, secret):
    number = re.sub(r"[ -]", "", number.strip().upper())
    if not re.fullmatch(r"[A-Z]{4}[0-9]{7}", number):
        raise LookupFailure("请输入完整柜号（4 位英文字母和 7 位数字）。")
    token = _authenticate(client, secret)
    query = urlencode(dict(operator="POHA", predicate="unitId=" + number, fields=FIELDS))
    result = fetch(Request(UNITS + "?" + query, headers={"Authorization": "Bearer " + token}), "柜号查询")
    rows = result.get("content")
    if not isinstance(rows, list):
        raise LookupFailure("港口返回结构异常，无法判断状态。")
    matches = [r for r in rows if isinstance(r, dict) and r.get("unitId") == number]
    if rows and not matches:
        raise LookupFailure("港口响应与柜号不匹配，已停止显示。")
    return matches, bool(result.get("paging"))


def field(row, path):
    for key in path.split("."):
        if not isinstance(row, dict) or key not in row:
            return None
        row = row[key]
    return row


def local(value, date_only=False):
    if value is None or value == "":
        return "未返回"
    try:
        raw = str(value)
        if re.fullmatch(r"\d{4}-\d\d-\d\d", raw):
            return raw
        dt = (datetime.fromtimestamp(int(raw) / 1000, timezone.utc) if raw.isdigit()
              else datetime.fromisoformat(raw.replace("Z", "+00:00")))
        if not dt.tzinfo:
            return raw
        return dt.astimezone(CT).strftime("%Y-%m-%d" if date_only else "%Y-%m-%d %H:%M %Z")
    except (ValueError, OverflowError, OSError):
        return "日期待核实"


def summary(row):
    state = row.get("transitState")
    stop = field(row, "stopFlags.stoppedRoad")
    hold = str(field(row, "impediments.impedimentRoad") or "").strip()
    status = "待核实"
    if field(row, "timestamps.timeOut") or state == "S70_DEPARTED":
        status = "已离场"
    elif not row.get("category"):
        status = "待核实"
    elif row.get("category") != "IMPRT":
        status = "非进口记录"
    elif state and state != "S40_YARD":
        status = "非在场状态"
    elif stop is True:
        status = "不可提 · 存在限制"
    elif state == "S40_YARD" and stop is False and not hold:
        status = "可提（港口状态）"

    def flag(pattern):
        if re.search(pattern, hold, re.I):
            return "存在限制"
        return "未见该限制" if hold or stop is False else "未知"

    return {"提柜判断": status, "进港航次": field(row, "actualIbVisit.visitId") or "未返回",
            "航司": row.get("line") or "未知", "类别": row.get("category") or "未知", "状态码": state or "未知",
            "公路提柜限制": "有" if stop is True else "无" if stop is False else "未知",
            "航司 / 运费": flag("LINE|FREIGHT"), "海关": flag("CUSTOMS"),
            "港口 LFD": local(field(row, "ufvFlex.flexDate02"), True),
            "航司 LFD": local(field(row, "ufvBilling.lineLastFreeDay"), True),
            "已付至": local(field(row, "ufvBilling.paidThruDay"), True),
            "进场 / 卸船": local(field(row, "timestamps.timeIn")),
            "出场": local(field(row, "timestamps.timeOut")), "Hold 原文": hold or "无明细"}


def show(admin):
    import streamlit as st
    with st.container(border=True):
        st.subheader("美国休斯顿港口海柜查询")
        st.caption("Port Houston EVP ｜ 仅查本公司业务柜号。按柜号直查港口，不受台账筛选影响。")
        credentials = _configure(st, admin)
        if not credentials:
            return
        client, secret = credentials
        with st.form("houston_lookup"):
            number = st.text_input("休斯顿港柜号", max_chars=20, placeholder="4 位字母 + 7 位数字")
            submit = st.form_submit_button("实时查询港口状态", type="primary")
        if not submit:
            return
        if not client.strip() or not secret.strip():
            st.warning("请填写港口认证信息。")
            return
        try:
            with st.spinner("正在查询 Port Houston…"):
                rows, paging = lookup(number, client.strip(), secret.strip())
        except LookupFailure as exc:
            st.warning(str(exc))
            return
        except Exception:
            st.error("本次港口查询失败，请联系管理员。")
            return
        if not rows:
            st.info("港口未返回匹配记录，请核对柜号、码头及账号范围。")
            return
        st.caption(datetime.now(CT).strftime("查询时间 %Y-%m-%d %H:%M:%S %Z") + " · 休斯顿当地时间")
        if len(rows) > 1 or paging:
            st.warning("请按航次和进场时间核对记录。如有分页，仅展示首批结果。")
        for row in rows:
            info = summary(row)
            st.text(row["unitId"] + "  ·  " + info.pop("提柜判断"))
            st.table([{"港口字段": k, "返回结果": str(v)} for k, v in info.items()])
        st.caption("航司和海关限制按 Hold 原文识别。未见限制不等于正式放行；可提仍需核实预约。")


VISIT_URL = "https://api.america.naviscloudops.com/v3/evp/vessel/vesselvisits"
PHASES = {"10CREATED":"已计划", "20ARRIVED":"已抵港", "40WORKING":"作业中",
          "50COMPLETE":"作业完成", "60DEPARTED":"已离港", "70CLOSED":"已关闭",
          "80CANCELED":"已取消", "90ARCHIVED":"已归档"}
VISIT_FIELDS = ("visitId vesName vesId visitPhase serviceId serviceName lineId lineName ibVyg obVyg "
                "eta ata etd atd publishedEta publishedEtd startWork endWork timeDischargeComplete "
                "timeFirstAvailability cargoCutoff reeferCutoff hazCutoff beginReceive lloydsId "
                "estDischarge estLoad facility").split()


def visit_page(credentials, active, cursor, trace):
    bearer = _authenticate(*credentials)
    params = {"operator":"POHA"}
    if cursor:
        params["next"] = cursor
    url = VISIT_URL + ("/active" if active else "") + "?" + urlencode(params)
    data = fetch(Request(url, headers={"Authorization":"Bearer " + bearer,
                                      "Accept":"application/json"}), "船期查询", allow_list=True,
                 trace=trace)
    rows = data.get("content") if isinstance(data, dict) else data
    paging = (data.get("paging") or {}) if isinstance(data, dict) else {}
    if not isinstance(rows, list) or not isinstance(paging, dict):
        raise LookupFailure("船期响应格式异常，未更新记录。")
    nxt = paging.get("next")
    if nxt and (not isinstance(nxt,str) or nxt == cursor):
        raise LookupFailure("分页标记异常，请重新刷新。")
    clean = []
    for row in rows:
        if not isinstance(row, dict) or not (row.get("visitId") or row.get("vesName")):
            raise LookupFailure("未识别船舶访问记录，未更新缓存。")
        v = {k:row.get(k) for k in VISIT_FIELDS}
        v["facility"] = row.get("facility") or field(row,"scope.facility_id") or "未返回"
        for key, fields in (("berths","quayId eta ata etd atd"), ("lines","lineId lineInVoyNbr lineOutVoyNbr beginReceive cargoCutoff reeferCutoff hazCutoff")):
            v[key] = [{k:x.get(k) for k in fields.split()} for x in (row.get(key) or []) if isinstance(x,dict)]
        clean.append(v)
    return clean, nxt


def visit_cache(mode, snapshot=None):
    from db_backend import connect
    with connect(None) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS gtms_hou_vessel_visits(
            mode text PRIMARY KEY, checked timestamptz NOT NULL, payload text NOT NULL)""")
        if snapshot:
            stamp, rows, nxt = snapshot
            db.execute("""INSERT INTO gtms_hou_vessel_visits(mode,checked,payload) VALUES(?,?,?)
                ON CONFLICT(mode) DO UPDATE SET checked=excluded.checked,payload=excluded.payload
                WHERE gtms_hou_vessel_visits.checked < excluded.checked""",
                (mode,stamp,json.dumps([rows,nxt],ensure_ascii=False)))
        hit = db.execute("SELECT checked,payload FROM gtms_hou_vessel_visits WHERE mode=?", (mode,)).fetchone()
    if hit:
        return (hit[0].astimezone(CT), *json.loads(hit[1]))


def visit_summary(v):
    phase = v.get("visitPhase")
    return {"预计到港 ETA":local(v.get("eta")), "船名":v.get("vesName"), "进口航次":v.get("ibVyg"),
            "码头":v.get("facility"), "状态":PHASES.get(phase,phase or "未返回"),
            "实际到港 ATA":local(v.get("ata")), "预计离港 ETD":local(v.get("etd")),
            "实际离港 ATD":local(v.get("atd")), "出口航次":v.get("obVyg"),
            "航司":v.get("lineName") or v.get("lineId"), "航线":v.get("serviceName") or v.get("serviceId"),
            "泊位":"、".join(str(b["quayId"]) for b in v["berths"] if b.get("quayId")),
            "访问编号":v.get("visitId"), "劳氏编号":v.get("lloydsId"),
            "开始作业":local(v.get("startWork")), "卸船完成":local(v.get("timeDischargeComplete")),
            "结束作业":local(v.get("endWork")), "预计卸载量":v.get("estDischarge"), "预计装载量":v.get("estLoad"),
            "开始收柜":local(v.get("beginReceive")), "普通截收":local(v.get("cargoCutoff")),
            "冷柜截收":local(v.get("reeferCutoff")), "危险品截收":local(v.get("hazCutoff"))}


def show_visits(admin):
    import streamlit as st
    st.title("美国休斯顿船舶到港计划查询")
    st.caption("Port Houston EVP · 休斯顿当地时间 · 仅显示账号可访问的记录。")
    mode = st.radio("船期范围", ["船舶访问计划","当前活跃船舶"], horizontal=True)
    active = mode == "当前活跃船舶"
    key = "active" if active else "visits"
    try:
        snap = visit_cache(key)
    except Exception:
        st.error("船期数据库读取失败，请检查连接和表权限。")
        return
    a,b = st.columns(2)
    refresh = a.button("从港口刷新船期", type="primary")
    more = b.button("加载下一页", disabled=not (snap and snap[2]))
    attempt = "hou_checked_" + key
    credentials = _configure(st, admin)
    if refresh or more or (not snap and not st.session_state.get(attempt)):
        st.session_state[attempt] = True
        if credentials:
            trace = []
            try:
                with st.spinner("正在请求休斯顿港船期…"):
                    stamp = datetime.now(CT)
                    page, nxt = visit_page(credentials,active,snap[2] if more else None,trace)
                st.info(f"船期接口 · HTTP {trace[0]} · 本页返回 {len(page)} 条")
                if page or more:
                    records = (snap[1] if more else []) + page
                    current = (stamp, records, nxt)
                    try:
                        snap = visit_cache(key, current)
                    except Exception:
                        snap = current
                        st.warning("数据库写入失败，当前显示未保存的实时结果。")
                else:
                    st.warning("港口返回空列表，未覆盖上次保存的船期。")
            except LookupFailure as exc:
                st.error(str(exc))
            except Exception:
                st.error("船期响应处理失败，请核对接口返回格式。")
    if not snap:
        st.info("暂无船期。请确认已在美国休斯顿港口海柜查询中配置账号，再点击刷新。")
        return
    stamp,rows,nxt = snap
    st.caption(f"最近采集 {stamp:%Y-%m-%d %H:%M:%S %Z} · 筛选仅针对已加载记录。刷新从第一页重新开始。")
    if nxt:
        st.info("港口还有后续记录，点击「加载下一页」继续获取。")
    a,b,c = st.columns([2,1,1])
    q = a.text_input("搜索船名、航次、航司或访问编号").strip().casefold()
    ports = b.multiselect("码头",sorted({v["facility"] for v in rows}))
    stages = c.multiselect("访问状态",sorted({PHASES.get(v["visitPhase"],v["visitPhase"] or "未返回") for v in rows}))
    pairs = [(visit_summary(v),v) for v in rows if (not ports or v["facility"] in ports)
             and (not q or q in json.dumps(v,ensure_ascii=False).casefold())]
    pairs = sorted([p for p in pairs if not stages or p[0]["状态"] in stages], key=lambda p:p[0]["预计到港 ETA"])
    for col,label,num in zip(st.columns(3),["已加载航次","筛选后航次","作业中"],
                              [len(rows),len(pairs),sum(v["visitPhase"]=="40WORKING" for _,v in pairs)]):
        col.metric(label,num)
    if not pairs:
        st.info("当前筛选范围内没有匹配航次。")
        return
    st.dataframe([r for r,v in pairs],hide_index=True,use_container_width=True)
    labels = [f"{i+1} · {r['预计到港 ETA']} · {r['船名']} · {r['进口航次']} · {r['码头']}" for i,(r,v) in enumerate(pairs)]
    chosen = st.selectbox("航次详情",labels)
    row,v = pairs[labels.index(chosen)]
    st.table([{"项目":k,"内容":str(x) if x is not None and x!="" else "—"} for k,x in row.items()])
    if v["berths"]:
        st.markdown("**泊位安排**")
        st.table([{"泊位":x["quayId"],"预计靠泊":local(x["eta"]),"实际靠泊":local(x["ata"]),
                   "预计离泊":local(x["etd"]),"实际离泊":local(x["atd"])} for x in v["berths"]])
    if v["lines"]:
        st.markdown("**各航司收柜安排**")
        st.table([{"航司":x["lineId"],"进口航次":x["lineInVoyNbr"],"出口航次":x["lineOutVoyNbr"],
                   "开始收柜":local(x["beginReceive"]),"普通截收":local(x["cargoCutoff"]),
                   "冷柜截收":local(x["reeferCutoff"]),"危险品截收":local(x["hazCutoff"])} for x in v["lines"]])

GLOBAL_PORT_LABELS_V2 = True
