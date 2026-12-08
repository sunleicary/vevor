"""Monthly US drayage capacity, allocation targets, and DO execution."""
from contextlib import closing
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from io import BytesIO
import json
from zipfile import BadZipFile, ZipFile
from xml.etree.ElementTree import ParseError

from db_backend import connect


REGIONS = {
    "NY": "新泽西 NJ", "LA": "洛杉矶 LA/LB", "ATL": "亚特兰大 ATL",
    "HOU": "休斯顿 HOU", "CHI": "芝加哥 CHI", "SAV": "萨凡纳 SAV",
}
ACTIVE_DO = ("已分配待确认", "供应商已确认")


def whole_number(value, label, maximum=None, scale=1):
    if value is None or str(value) in ("", "nan", "<NA>"):
        return None
    try:
        number = Decimal(str(value)) * scale
        if number.is_finite() and number == number.to_integral_value():
            if number >= 0 and (maximum is None or number <= maximum):
                return int(number)
    except InvalidOperation:
        pass
    raise ValueError(f"{label}填写无效，请检查范围与小数位。")


def parse_capacity_workbook(content, worksheet):
    """Read the six-region matrix. The supplier detail is authoritative."""
    from openpyxl import load_workbook

    with ZipFile(BytesIO(content)) as archive:
        if sum(info.file_size for info in archive.infolist()) > 32 * 1024 * 1024:
            raise ValueError("Excel 解压后的文件过大。")
    with closing(load_workbook(BytesIO(content), read_only=True)) as workbook:
        sheet = workbook[worksheet]
        rows = iter(sheet.iter_rows(min_row=1, max_row=503, min_col=1, max_col=13))
        first, header = next(rows), next(rows)
        if first[0].value not in ("服务商", "供应商"):
            raise ValueError("A1 应为「服务商」或「供应商」。")
        codes = [str(header[i].value or "").strip().upper() for i in range(1, 13, 2)]
        if set(codes) != set(REGIONS):
            raise ValueError("第 2 行应包含 NY、LA、ATL、HOU、CHI、SAV，每区两列：产能、占比。")
        rules = {code: {} for code in codes}
        totals, demands, seen = {}, None, set()
        for row_number, row in enumerate(rows, start=3):
            if not any(cell.value is not None for cell in row):
                continue
            if row_number == 503:
                raise ValueError("工作表最多支持 500 行配置和汇总数据。")
            name = row[0].value
            if not isinstance(name, str) or not name.strip() or row[0].data_type == "f":
                raise ValueError(f"A{row_number} 请填写服务商名称。")
            name = name.strip()
            if name == "中标CP合计产能":
                if totals:
                    raise ValueError("发现重复的合计行。")
                totals = {code: (row[i].coordinate, row[i].value, row[i].data_type)
                          for code, i in zip(codes, range(1, 13, 2))
                          if row[i].value is not None}
                continue
            if name in ("司顺需求", "月需求", "区域需求"):
                if demands is not None:
                    raise ValueError("发现重复的月需求行。")
                demands = {code: workbook_number(row[i]) for code, i in zip(codes, range(1, 13, 2))}
                continue
            if name.casefold() in seen:
                raise ValueError(f"A{row_number} 服务商重复：{name}。")
            seen.add(name.casefold())
            for code, i in zip(codes, range(1, 13, 2)):
                cap, share = workbook_number(row[i]), workbook_number(row[i + 1], percentage=True)
                if cap is not None or share is not None:
                    rules[code][name] = (cap, share)
    demands = demands or {}
    errors, excess = plan_issues(demands, rules)
    if errors:
        raise ValueError("；".join(errors))
    warnings = []
    if totals:
        with closing(load_workbook(BytesIO(content), read_only=True, data_only=True)) as cached:
            for code, (cell, value, kind) in totals.items():
                entered = cached[worksheet][cell].value if kind == "f" else value
                calculated = sum(cap or 0 for cap, _ in rules[code].values())
                if entered is None or str(entered) != str(calculated):
                    if entered is not None and isinstance(entered, (int, float)) and entered == calculated:
                        continue
                    shown = str(entered) if entered is not None else "无缓存值"
                    warnings.append(f"{code} 源表合计 {shown}，系统按明细汇总为 {calculated} 柜。")
    return demands, rules, warnings, excess


def workbook_number(cell, percentage=False):
    value = cell.value
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if cell.data_type in ("f", "e", "b"):
        raise ValueError(f"{cell.coordinate} 请填写数值。")
    value = str(value).strip()
    if not percentage:
        return whole_number(value, cell.coordinate, maximum=1_000_000_000)
    if value.endswith("%"):
        value, scale = value[:-1].strip(), 100
    else:
        scale = 10000 if cell.data_type == "n" and "%" in cell.number_format else 100
    return whole_number(value, cell.coordinate, maximum=10000, scale=scale)


def allocation(demand, rules):
    """Return deterministic whole-container targets when shares total 100%."""
    if demand is None or sum(share or 0 for _, share in rules.values()) != 10000:
        return {}
    parts = {name: divmod(demand * (share or 0), 10000)
             for name, (_, share) in rules.items()}
    targets = {name: count for name, (count, _) in parts.items()}
    remaining = demand - sum(targets.values())
    ranked = sorted(parts, key=lambda name: (-parts[name][1], name))
    for name in ranked[:remaining]:
        targets[name] += 1
    return targets


def plan_issues(demands, rules):
    errors = []
    for code in REGIONS:
        entries = rules.get(code, {})
        if sum(share or 0 for _, share in entries.values()) != 10000:
            errors.append(f"{code} 计划占比须合计 100%。")
        keys = set()
        for name, (capacity, share) in entries.items():
            k = supplier_key(name)
            if k in keys or k == "待分配/未记录":
                errors.append(f"{code} 供应商重复或无效：{name}")
            keys.add(k)
            if share and capacity is None:
                errors.append(f"{code} · {name} 请填写产能上限。")
    return errors, []


def plan_connection(db):
    conn = connect(db)
    conn.execute("""CREATE TABLE IF NOT EXISTS gtms_us_monthly_capacity (
        month TEXT NOT NULL, revision INTEGER NOT NULL, status TEXT NOT NULL,
        payload TEXT NOT NULL, updated_by TEXT NOT NULL, updated_at TEXT NOT NULL,
        PRIMARY KEY (month, revision)
    )""")
    return conn


def load_plan(db, month, enabled_only=False):
    status = "AND status='已启用'" if enabled_only else ""
    with closing(plan_connection(db)) as conn:
        row = conn.execute(f"""SELECT * FROM gtms_us_monthly_capacity
            WHERE month=? {status} ORDER BY revision DESC LIMIT 1""", (month,)).fetchone()
        return dict(row) if row else None


def plan_history(db, month):
    with closing(plan_connection(db)) as conn:
        return [dict(row) for row in conn.execute(
            "SELECT * FROM gtms_us_monthly_capacity WHERE month=? ORDER BY revision DESC", (month,))]


def save_plan(db, month, expected, enabled, demands, rules, note, username):
    errors, excess = plan_issues(demands, rules)
    if enabled and (errors or (excess and not note.strip())):
        raise ValueError("；".join(errors or ["超承诺时请填写缺口处理说明。"]))
    payload = json.dumps(dict(demands=demands, rules=rules, note=note.strip()), ensure_ascii=False)
    with closing(plan_connection(db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        latest = conn.execute("SELECT MAX(revision) FROM gtms_us_monthly_capacity WHERE month=?",
                              (month,)).fetchone()[0] or 0
        if latest != expected:
            raise ValueError("当前月份已被其他操作更新，请重新加载后再编辑。")
        conn.execute("INSERT INTO gtms_us_monthly_capacity VALUES (?,?,?,?,?,?)",
                     (month, latest + 1, "已启用" if enabled else "草稿", payload,
                      username, datetime.now(timezone.utc).isoformat()))


def execution(db, containers):
    from postport_do_assignment import read_assignments

    orders = dict(zip(containers["排柜单号"], containers["区域"]))
    codes = {name: code for code, name in REGIONS.items()}
    rows = []
    for order, assignment in read_assignments(db).items():
        code = codes.get(orders.get(order))
        if code and assignment["status"] in ACTIVE_DO:
            rows.append({"区域": code, "供应商": assignment["supplier_name"],
                         "排柜单号": order, "计划提柜日": assignment["planned_pickup"],
                         "DO状态": assignment["status"]})
    return rows


def execution_rows(code, month, demand, rules, actual):
    targets = allocation(demand, rules)
    matching = [row for row in actual if row["区域"] == code
                and row["计划提柜日"].startswith(month + "-")]
    suppliers = sorted(set(rules) | {row["供应商"] for row in matching})
    result = []
    for name in suppliers:
        cap, share = rules.get(name, (None, None))
        assigned = sum(row["供应商"] == name for row in matching)
        confirmed = sum(row["供应商"] == name and row["DO状态"] == "供应商已确认"
                        for row in matching)
        target = targets.get(name)
        result.append({"供应商": name, "承诺产能": cap,
                       "计划占比 %": share / 100 if share is not None else None,
                       "目标柜量": target,
                       "目标超承诺": max(0, target - cap) if target is not None and cap is not None else None,
                       "已分配 DO": assigned, "已确认 DO": confirmed,
                       "实际分单占比 %": round(assigned / len(matching) * 100, 2) if matching else None,
                       "承诺余量": cap - assigned if cap is not None else None})
    return result


def show_imported_matrix(rules):
    import pandas as pd
    import streamlit as st

    names = sorted({name for entries in rules.values() for name in entries})
    rows = []
    for name in names:
        row = {"供应商": name}
        for code in REGIONS:
            cap, share = rules.get(code, {}).get(name, (None, None))
            row[f"{code} 计划占比"] = share / 100 if share is not None else None
            row[f"{code} 产能上限"] = cap
        rows.append(row)
    if not rows:
        st.info("本月暂无供应商计划。")
        return
    config = {}
    for code in REGIONS:
        config[f"{code} 计划占比"] = st.column_config.NumberColumn(format="%.2f%%")
        config[f"{code} 产能上限"] = st.column_config.NumberColumn(format="%d")
    frame = pd.DataFrame(rows)
    for code in REGIONS:
        frame[f"{code} 产能上限"] = frame[f"{code} 产能上限"].astype("Int64")
    st.dataframe(frame, column_config=config, hide_index=True,
                 use_container_width=True)


def show_capacity_import(db, month, expected, user):
    import streamlit as st
    from openpyxl import load_workbook

    st.caption(f"导入月份：{month}。每区两列依次为产能上限和计划占比。占比可填写 Excel 百分比或 25%。")
    upload = st.file_uploader("上传六区月度矩阵（.xlsx）", type=["xlsx"], key=f"capacity_upload_{month}")
    if upload is None:
        return
    if upload.size > 5 * 1024 * 1024:
        st.error("Excel 文件须小于或等于 5 MB。")
        return
    content = upload.getvalue()
    try:
        with ZipFile(BytesIO(content)) as archive:
            if sum(info.file_size for info in archive.infolist()) > 32 * 1024 * 1024:
                raise ValueError("Excel 解压后的文件过大。")
        with closing(load_workbook(BytesIO(content), read_only=True)) as workbook:
            sheets = [sheet.title for sheet in workbook.worksheets if sheet.sheet_state == "visible"]
        if not sheets:
            raise ValueError("文件中没有可见工作表。")
        sheet = st.selectbox("导入工作表", sheets, key=f"capacity_sheet_{month}")
        demands, rules, warnings, excess = parse_capacity_workbook(content, sheet)
    except ValueError as exc:
        st.error(str(exc))
        return
    except (BadZipFile, OSError, KeyError, ParseError, SyntaxError, RuntimeError):
        st.error("无法读取该 Excel 文件，请用 Excel 重新保存为 .xlsx。")
        return
    for warning in warnings:
        st.warning(warning)
    st.caption("待导入计划预览")
    show_imported_matrix(rules)
    if st.button("确认导入并生效", type="primary", key=f"capacity_import_{month}_{expected}"):
        try:
            save_plan(db, month, expected, True, {}, rules, "", user["username"])
        except ValueError as exc:
            st.error(str(exc))
        else:
            st.session_state["capacity_saved"] = f"{month} 计划已更新。"
            st.rerun()


def show_monthly_capacity(db, user, containers):
    import streamlit as st
    from auth import is_admin

    st.title("美国六大区域月度产能与分单计划")
    selected = st.date_input("统计月份（所选日期所在月）", date.today().replace(day=1),
                             key="capacity_month")
    month = selected.strftime("%Y-%m")
    latest = load_plan(db, month)
    expected = latest["revision"] if latest else 0
    edit, comparison = st.tabs(["月度配比", "计划与实际对比"])
    with edit:
        if is_admin(user) or user.get("role") == "港后运营人员":
            show_capacity_import(db, month, expected, user)
        if latest:
            rules = json.loads(latest["payload"])["rules"]
            st.caption(f"已导入的月度配比 · {month} · 最后更新 {latest['updated_at']}")
            show_imported_matrix(rules)
        else:
            st.info("本月尚未导入计划。")
        message = st.session_state.pop("capacity_saved", "")
        if message:
            st.success(message)
    with comparison:
        show_allocation_comparison(db, month, containers, latest)


def show_summary(month, demands, rules, actual, details=False, key_suffix=""):
    import pandas as pd
    import streamlit as st

    totals, supplier_rows = [], {}
    for code in REGIONS:
        demand, entries = demands.get(code), rules.get(code, {})
        rows = execution_rows(code, month, demand, entries, actual)
        supplier_rows[code] = rows
        capacities = sum(cap or 0 for cap, _ in entries.values())
        excess = [row["目标超承诺"] for row in rows if row["目标柜量"]]
        complete = allocation(demand, entries) and all(value is not None for value in excess)
        totals.append({"区域": code, "月需求": demand, "已填承诺产能": capacities,
                       "计划占比合计 %": sum(share or 0 for _, share in entries.values()) / 100,
                       "区域产能缺口": max(0, demand - capacities) if demand is not None else None,
                       "目标分单超承诺": sum(excess) if complete else None,
                       "已分配 DO": sum(row["已分配 DO"] for row in rows),
                       "已确认 DO": sum(row["已确认 DO"] for row in rows)})
    st.dataframe(pd.DataFrame(totals), use_container_width=True, hide_index=True)
    code = st.selectbox("供应商明细区域", list(REGIONS), key=f"capacity_detail_{month}_{details}_{key_suffix}")
    if supplier_rows[code]:
        st.dataframe(pd.DataFrame(supplier_rows[code]), use_container_width=True, hide_index=True)
    if details:
        pending = [row for row in actual if row["区域"] == code and not row["计划提柜日"]]
        matching = [row for row in actual if row["区域"] == code
                    and row["计划提柜日"].startswith(month + "-")]
        with st.expander(f"本月 DO 明细（{len(matching)} 柜）"):
            if matching:
                st.dataframe(pd.DataFrame(matching), use_container_width=True, hide_index=True)
        with st.expander(f"待排程 DO（{len(pending)} 柜，跨月）"):
            if pending:
                st.dataframe(pd.DataFrame(pending), use_container_width=True, hide_index=True)


def show_workbench_capacity(db, month, code, actual):
    import pandas as pd
    import streamlit as st

    active = load_plan(db, month, enabled_only=True)
    if active:
        data = json.loads(active["payload"])
        rows = execution_rows(code, month, data["demands"].get(code),
                              data["rules"].get(code, {}), actual)
        with st.expander(f"{month} 分单执行 · {code}"):
            if rows:
                st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
            else:
                st.info("此区域暂无供应商配置或当月 DO。")


def supplier_key(value):
    """Normalize spelling/case/spacing only; do not guess corporate identities."""
    import re
    name = re.sub(r"\s+", "", str(value).strip()).casefold()
    name = name.rstrip(",，")
    aliases = {"seatradeenterprisescanadainc": "seatrade",
               "上海飞力达物流科技有限公司": "飞力达",
               "青岛盛世通州国际货运代理有限公司": "盛世通州",
               "运去哪物流科技集团有限公司": "运去哪"}
    return "待分配/未记录" if name in ("", "nan", "none", "<na>", "港后拖车测试") else aliases.get(name, name)


def allocation_comparison(containers, month, rules, date_field, has_plan):
    import pandas as pd
    z = containers.copy()
    keys = z["排柜单号"].fillna("").astype(str).str.strip()
    z = z.assign(排柜单号=keys)
    z = z.loc[keys.ne("")].drop_duplicates("排柜单号", keep="last").copy()
    dates = pd.to_datetime(z.get(date_field, pd.Series(index=z.index, dtype="object")), errors="coerce", format="mixed")
    if date_field == "ETA日期":
        for field in ("目的港预计卸柜时间", "ETA（计算）", "ETA(计算)"):
            dates = dates.fillna(pd.to_datetime(z.get(field, pd.Series(index=z.index, dtype="object")), errors="coerce", format="mixed"))
    missing = int(dates.isna().sum())
    mask = dates.dt.strftime("%Y-%m").eq(month)
    if date_field != "ETA日期":
        mask &= dates.dt.normalize().le(pd.Timestamp(date.today()))
    z = z.loc[mask].copy()
    z["供应商键"] = z["港后拖车行"].fillna("").map(supplier_key)
    result = []
    for code, region in REGIONS.items():
        part = z.loc[z["区域"].eq(region)]
        total = len(part)
        planned = {}
        for name, (_, share) in rules.get(code, {}).items():
            k = supplier_key(name)
            if k in planned:
                raise ValueError(f"{code} 计划供应商名称归一化后重复：{name}")
            planned[k] = (name, (share or 0)/100, _)
        counts = part["供应商键"].value_counts().to_dict()
        labels = dict(zip(part["供应商键"], part["港后拖车行"]))
        for k in sorted(set(planned) | set(counts)):
            name, target, capacity = planned.get(k, (labels.get(k, k), 0, None))
            if k == "待分配/未记录":
                name = k
            n = int(counts.get(k, 0))
            actual = n / total * 100 if total else None
            target = target if has_plan and abs(sum(v[1] for v in planned.values()) - 100) < 0.000001 else None
            delta = round(actual-target, 2) if actual is not None and target is not None else None
            result.append({"月份":month,"区域":code,"供应商":name,"区域总柜量":total,
                           "产能上限":capacity,"实际柜量":n,"计划占比 %":target,"实际占比 %":round(actual,2) if actual is not None else None,
                           "占比差额 pp":delta})
    return pd.DataFrame(result, columns=["月份","区域","供应商","区域总柜量","产能上限","实际柜量","计划占比 %","实际占比 %","占比差额 pp"]), z, missing


# Reference allocation from the 2026-12-07 workbook, Sheet1.
# Historical comparisons are benchmarks, not historical approved plans.
REFERENCE_ALLOCATION = {
    "NY": {"FLYING FISH": 2500, "盛世通州": 2500, "飞力达": 5000},
    "LA": {"FLYING FISH": 3000, "飞力达": 2000, "SEATRADE": 5000},
    "ATL": {"盛世通州": 2000, "SEATRADE": 2500, "运去哪": 5500},
    "HOU": {"FLYING FISH": 3000, "运去哪": 7000},
    "CHI": {"FLYING FISH": 6000, "IDC": 1000, "运去哪": 3000},
    "SAV": {"SEATRADE": 7000, "运去哪": 3000},
}

ALLOCATION_ALIAS_VERSION = 7

def reference_rules():
    return {code: {name: (None, share) for name, share in entries.items()}
            for code, entries in REFERENCE_ALLOCATION.items()}

def show_allocation_comparison(db, month, containers, latest):
    import pandas as pd
    import streamlit as st
    st.subheader("月度供应商计划与实际占比")
    fields = {"实际到港/站月份":"ATA日期","ETA月份":"ETA日期","实际提柜月份":"进口实际提箱时间"}
    basis = st.radio("统计月份口径", list(fields), horizontal=True, key="allocation_basis")
    field = fields[basis]
    if field not in containers.columns:
        st.warning("业务台账缺少所选日期字段，请检查数据导入。")
        return
    with closing(plan_connection(db)) as conn:
        versions = [dict(row) for row in conn.execute(
            """SELECT p.* FROM gtms_us_monthly_capacity p
               JOIN (SELECT month, MAX(revision) AS revision
                     FROM gtms_us_monthly_capacity GROUP BY month) v
               ON p.month=v.month AND p.revision=v.revision
               ORDER BY p.updated_at DESC, p.month DESC""")]
    selected_plan = None
    if versions:
        default_plan = next((i for i, row in enumerate(versions) if row["month"] == month), 0)
        selected_plan = st.selectbox(
            "计划占比来源月份", versions, index=default_plan,
            format_func=lambda row: f"{row['month']} · v{row['revision']} · {row['status']}",
            key=f"allocation_source_v4_{month}_{versions[0]['month']}_{versions[0]['revision']}_{latest['revision'] if latest else 0}")
        rules = json.loads(selected_plan["payload"])["rules"]
        st.caption(f"实际统计月份 {month} · 计划来源 {selected_plan['month']} v{selected_plan['revision']} · {selected_plan['status']} · {basis}")
        if selected_plan["month"] != month:
            st.warning("本次为跨月计划基准对比，不代表实际统计月份的历史批准计划。")
    else:
        rules = {}
        st.warning("数据库尚无已保存的月度计划，请先在月度配比中导入并保存。")
    try:
        result, detail, missing = allocation_comparison(containers, month, rules, field, selected_plan is not None)
    except ValueError as exc:
        st.error(str(exc))
        return
    st.caption(f"按排柜单号去重；未分配计入分母；全部历史记录中所选日期缺失 {missing:,} 柜（不计入月份）。差额为实际减计划，单位百分点。")
    region = st.selectbox("对比区域", ["全部区域"] + list(REGIONS), key="allocation_region")
    visible = result if region == "全部区域" else result.loc[result["区域"].eq(region)]
    st.metric("所选月份区域柜量", len(detail) if region == "全部区域" else int(detail["区域"].eq(REGIONS[region]).sum()))
    if visible.empty:
        st.info("所选月份无计划供应商或业务记录。")
    else:
        def shade(v):
            if pd.isna(v) or v == 0:
                return ""
            return "color: #167347" if v > 0 else "color: #b42318"
        visible = visible.copy()
        visible["产能上限"] = visible["产能上限"].astype("Int64")
        st.dataframe(visible.style.map(shade, subset=["占比差额 pp"]).format({"产能上限":"{:d}","计划占比 %":"{:.2f}","实际占比 %":"{:.2f}","占比差额 pp":"{:+.2f}"},na_rep="—"),hide_index=True,use_container_width=True)
        if region != "全部区域":
            st.bar_chart(visible.set_index("供应商")[["计划占比 %","实际占比 %"]])
        st.download_button("导出占比对比 CSV",visible.to_csv(index=False).encode("utf-8-sig"),file_name=f"供应商占比_{month}.csv",mime="text/csv",key="allocation_export")
    with st.expander("实际业务货柜明细"):
        rows = detail if region == "全部区域" else detail.loc[detail["区域"].eq(REGIONS[region])]
        cols = [c for c in ["排柜单号","箱号","区域","港后拖车行",field] if c in rows.columns]
        st.dataframe(rows[cols],hide_index=True,use_container_width=True)
