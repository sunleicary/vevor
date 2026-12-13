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
    aliases = {"盛世": "盛世通州", "00cl": "oocl", "seatradeenterprisescanadainc": "seatrade",
               "上海飞力达物流科技有限公司": "飞力达",
               "青岛盛世通州国际货运代理有限公司": "盛世通州",
               "运去哪物流科技集团有限公司": "运去哪"}
    return "待分配/未记录" if name in ("", "nan", "none", "<na>", "港后拖车测试") else aliases.get(name, name)


def allocation_comparison(containers, month, rules, date_field, has_plan, regions=None, end_month=None):
    regions = REGIONS if regions is None else regions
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
    month_values = dates.dt.strftime("%Y-%m")
    mask = month_values.ge(month) & month_values.le(end_month or month)
    if date_field != "ETA日期":
        mask &= dates.dt.normalize().le(pd.Timestamp(date.today()))
    z = z.loc[mask].copy()
    z["供应商键"] = z["港后拖车行"].fillna("").map(supplier_key)
    result = []
    for code, region in regions.items():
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

ALLOCATION_ALIAS_VERSION = 11

def reference_rules():
    return {code: {name: (None, share) for name, share in entries.items()}
            for code, entries in REFERENCE_ALLOCATION.items()}

def allocation_excel(frame, month, plan, basis, regions=None):
    regions = REGIONS if regions is None else regions
    count_label = '七' if len(regions) == 7 else '六'
    from io import BytesIO
    import pandas as pd
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.chart import BarChart, Reference
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = f"{count_label}大区域占比对比"
    ws.append([f"美国{count_label}大区域计划占比与实际占比对比分析"])
    ws.merge_cells("A1:F1")
    ws["A1"].font = Font(size=16, bold=True, color="17365D")
    ws.append([f"实际月份：{month} | 计划月份：{plan['month'] if plan else '未配置'} | 统计口径：{basis}"])
    ws.merge_cells("A2:F2")
    ws.append(["区域", "供应商", "实际柜量", "计划分配占比", "实际分配占比", "占比差额（百分点）"])
    for cell in ws[3]:
        cell.fill = PatternFill("solid", fgColor="17365D")
        cell.font = Font(bold=True, color="FFFFFF")
    for index, code in enumerate(regions):
        part = frame.loc[frame["区域"].eq(code)]
        start = ws.max_row + 1
        for _, row in part.iterrows():
            p, a, d = (None if pd.isna(row[k]) else float(row[k])
                       for k in ("计划占比 %", "实际占比 %", "占比差额 pp"))
            ws.append([code, str(row["供应商"]), int(row["实际柜量"]),
                       p/100 if p is not None else None,
                       a/100 if a is not None else None, d])
            n = ws.max_row
            ws.cell(n, 2).data_type = "s"
            ws.cell(n, 3).number_format = "#,##0"
            for col in (4, 5):
                ws.cell(n, col).number_format = "0.00%"
            ws.cell(n, 6).number_format = "+0.00;-0.00;0.00"
            for cell in ws[n]:
                cell.fill = PatternFill("solid", fgColor="EDF3F8" if index % 2 == 0 else "FFFFFF")
            if d:
                ws.cell(n, 6).font = Font(color="167347" if d > 0 else "B42318")
        if part.empty:
            ws.append([code, "无计划或实际记录"])
            continue
        chart = BarChart()
        chart.type = "col"
        chart.grouping = "clustered"
        chart.overlap = 0
        chart.title = f"{code} 计划与实际占比"
        chart.y_axis.numFmt = "0%"
        chart.y_axis.scaling.min = 0
        chart.y_axis.scaling.max = 1
        chart.add_data(Reference(ws, min_col=4, max_col=5, min_row=start, max_row=ws.max_row))
        chart.set_categories(Reference(ws, min_col=2, min_row=start, max_row=ws.max_row))
        from openpyxl.chart.series import SeriesLabel
        for series, label, color in zip(chart.series, ("计划占比", "实际占比"), ("94A3B8", "3976C5")):
            series.title = SeriesLabel(v=label)
            series.graphicalProperties.solidFill = color
        chart.width = 17
        chart.height = 9
        chart.legend.position = "b"
        if len(regions)==7:
            from openpyxl.chart.label import DataLabelList
            chart.dLbls = DataLabelList(showVal=True, numFmt="0.00%", dLblPos="outEnd")
            chart.y_axis.scaling.max = 1.15
        ws.add_chart(chart, f"{'H' if index % 2 == 0 else 'Q'}{4 + (index // 2)*19}")
    ws.freeze_panes = "C4"
    ws.auto_filter.ref = f"A3:F{ws.max_row}"
    for i, width in enumerate([12, 32, 15, 20, 20, 24], 1):
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.append(["说明：按排柜单号去重；未分配计入区域总柜量；差额为实际减计划。"])
    ws.merge_cells(start_row=ws.max_row, start_column=1, end_row=ws.max_row, end_column=6)
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def show_allocation_charts(result, region, regions=None):
    regions = REGIONS if regions is None else regions
    import pandas as pd
    import streamlit as st
    import altair as alt

    st.markdown("### 供应商计划与实际分配占比")
    st.caption("灰色：计划占比；蓝色：实际占比。偏差 = 实际 − 计划（百分点）。")
    codes = list(regions) if region == "全部区域" else [region]
    for offset in range(0, len(codes), 2):
        columns = st.columns(2) if len(codes) > 1 else [st.container()]
        for panel, code in zip(columns, codes[offset:offset+2]):
            with panel:
                part = result.loc[result["区域"].eq(code)].copy()
                total = int(part["区域总柜量"].iloc[0]) if not part.empty else 0
                st.markdown(f"**{code} · {total:,} 柜**")
                if part.empty:
                    st.info("暂无计划或实际记录")
                    continue
                order = part.sort_values("实际柜量", ascending=False, kind="stable")["供应商"].tolist()
                long = part.melt(id_vars=["供应商", "实际柜量", "占比差额 pp"],
                                 value_vars=["计划占比 %", "实际占比 %"],
                                 var_name="类型", value_name="占比")
                long["类型"] = long["类型"].map({"计划占比 %":"计划占比", "实际占比 %":"实际占比"})
                long["标签"] = long["占比"].map(lambda x: f"{x:.2f}%" if pd.notna(x) else "—")
                base = alt.Chart(long).encode(
                    y=alt.Y("供应商:N", sort=order, title=None, axis=alt.Axis(labelLimit=180)),
                    yOffset=alt.YOffset("类型:N", sort=["计划占比","实际占比"]),
                    x=alt.X("占比:Q", scale=alt.Scale(domain=[0,115]), title=None,
                            axis=alt.Axis(values=[0,25,50,75,100], labelExpr="datum.value + '%'")),
                    tooltip=[alt.Tooltip("供应商:N"), alt.Tooltip("类型:N"),
                             alt.Tooltip("占比:Q", format=".2f"), alt.Tooltip("实际柜量:Q"),
                             alt.Tooltip("占比差额 pp:Q", format="+.2f")])
                bars = base.mark_bar(size=13, cornerRadiusEnd=2).encode(
                    color=alt.Color("类型:N", scale=alt.Scale(domain=["计划占比","实际占比"],
                                    range=["#94A3B8","#3976C5"]), legend=None))
                labels = base.mark_text(align="left", dx=4, fontSize=11).encode(text="标签:N")
                st.altair_chart((bars + labels).properties(height=max(130, len(order)*48)),
                                use_container_width=True)
                delta = part[["供应商","占比差额 pp"]].copy()
                delta["占比差额 pp"] = delta["占比差额 pp"].map(
                    lambda x: f"{x:+.2f} pp" if pd.notna(x) else "—")
                st.caption("分配偏差：" + "  |  ".join(f"{n} {d}" for n,d in delta.itertuples(index=False, name=None)))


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
    show_allocation_charts(result, region)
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
    st.download_button("导出美国六大区域计划占比与实际占比对比分析 Excel",
                       allocation_excel(result, month, selected_plan, basis),
                       file_name=f"美国六大区域计划与实际占比_{month}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       key="allocation_excel_export_all")
    with st.expander("实际业务货柜明细"):
        rows = detail if region == "全部区域" else detail.loc[detail["区域"].eq(REGIONS[region])]
        cols = [c for c in ["排柜单号","箱号","区域","港后拖车行",field] if c in rows.columns]
        st.dataframe(rows[cols],hide_index=True,use_container_width=True)


# Warehouse allocation is independent of the six operational regions.
WAREHOUSE_REGIONS = {**REGIONS, "STL": "圣路易斯 STL"}
DEC_WAREHOUSE_PLAN = {
    "ATL": {"运去哪": (55,10), "SEA TRADE": (25,25), "盛世通州": (20,60), "IDC": (0,5)},
    "LA": {"SEA TRADE": (50,40), "FLYING FISH": (30,30), "飞力达": (20,30), "LC": (0,0)},
    "NY": {"FLYING FISH": (50,25), "飞力达": (50,50), "盛世通州": (0,25)},
    "HOU": {"运去哪": (70,50), "FLYING FISH": (30,50), "OOCL": (0,0)},
    "CHI": {"FLYING FISH": (70,70), "运去哪": (30,30)},
    "SAV": {"SEA TRADE": (70,70), "运去哪": (30,30), "飞力达": (0,0)},
    "STL": {"IDC": (100,100), "OOCL": (0,0)},
}


def warehouse_allocation_region(row):
    import re
    name = re.sub(r"\s+", "", str(row.get("实际送货仓", "")).casefold())
    if not name or name in ("nan", "none", "<na>"):
        return "待确认"
    if any(x in name for x in ("圣路易斯", "st.louis", "stlouis", "saintlouis")):
        return WAREHOUSE_REGIONS["STL"]
    if any(x in name for x in ("芝加哥", "chicago")):
        return WAREHOUSE_REGIONS["CHI"]
    for code, tokens in {"NY":("新泽西","newjersey"), "LA":("洛杉矶","losangeles","longbeach"),
                         "ATL":("亚特兰大","atlanta"), "HOU":("休斯顿","houston"),
                         "SAV":("萨凡纳","萨瓦纳","savannah")}.items():
        if any(x in name for x in tokens):
            return WAREHOUSE_REGIONS[code]
    return "待确认"


def parse_warehouse_plan(upload):
    import pandas as pd
    import re
    cols = ["区域","供应商","供应商类型","原始中标占比","计划占比","产能上限"]
    raw = pd.read_excel(upload, header=None)
    for i in range(min(15,len(raw))):
        headers = [re.sub(r"\s+","",str(v)) for v in raw.iloc[i]]
        if set(cols).issubset(headers):
            frame = raw.iloc[i+1:].copy()
            frame.columns = headers
            return frame[cols].dropna(how="all")
        if "POD" not in headers or not any("调整后中标份额" in h for h in headers):
            continue
        pod = headers.index("POD")
        old = next((j for j,h in enumerate(headers) if "中标服务商及份额" in h),None)
        new = next(j for j,h in enumerate(headers) if "调整后中标份额" in h)
        if old is None:
            raise ValueError("缺少中标服务商及份额列")
        def shares(value):
            import unicodedata
            out = {}
            if pd.isna(value):
                return out
            value = unicodedata.normalize("NFKC",str(value))
            pattern = r"([^()%\n,;、/]+?)\s*(?:\(\s*(?:(\d+(?:\.\d+)?)\s*%|(备选|备用))\s*\)|(\d+(?:\.\d+)?)\s*%)"
            for name,pct,backup,bare in re.findall(pattern,value):
                name = name.strip(" /、\t:：")
                if not name:
                    continue
                name = {"盛世":"盛世通州","00CL":"OOCL"}.get(name,name)
                key = supplier_key(name)
                item = (name,float(pct or bare) if (pct or bare) else 0,bool(backup))
                if key in out and out[key][1:] != item[1:]:
                    raise ValueError(f"供应商 {name} 存在冲突份额")
                out[key] = item
            return out
        records = []
        seen = set()
        blocks = {}
        code = None
        for _, row in raw.iloc[i+1:].iterrows():
            value = str(row.iloc[pod]).strip().upper()
            matched = next((code for prefix,code in [("ATL","ATL"),("LAX","LA"),("NYC","NY"),("NY","NY"),("HOU","HOU"),("CHI","CHI"),("SAV","SAV"),("STL","STL")] if value.startswith(prefix)),None)
            if matched:
                code = matched
            elif not pd.isna(row.iloc[pod]):
                code = None
            if not code:
                continue
            before,after = blocks.setdefault(code,({},{}))
            for target,cell in ((before,row.iloc[old]),(after,row.iloc[new])):
                for key,item in shares(cell).items():
                    if key in target and target[key][1:] != item[1:]:
                        raise ValueError(f"{code} 供应商 {item[0]} 存在冲突份额")
                    target[key]=item
        for code,(before,after) in blocks.items():
            if not after:
                continue
            seen.add(code)
            total = sum(x[1] for x in after.values())
            if abs(total-100)>0.000001:
                detail = "、".join(f"{x[0]} {x[1]:g}%" for x in after.values())
                raise ValueError(f"{code} 解析后计划占比合计 {total:g}%（应为100%）；已识别：{detail}。请核对原始份额单元格。")
            for key,(name,pct,backup) in after.items():
                records.append([code,name,"备选" if backup else "正式中标",before.get(key,(None,0,False))[1],pct,None])
            for key,(name,pct,backup) in before.items():
                if key not in after:
                    records.append([code,name,"备选",pct,0,None])
        if seen != set(WAREHOUSE_REGIONS):
            raise ValueError("未完整识别七区计划，缺少：" + "、".join(sorted(set(WAREHOUSE_REGIONS)-seen)))
        return pd.DataFrame(records,columns=cols)
    raise ValueError("无法识别表头，请使用标准六列模板或含 POD、中标服务商及份额、调整后中标份额的原始表格。")


def warehouse_plan_dates(upload):
    import pandas as pd
    import re
    from openpyxl import load_workbook
    upload.seek(0)
    wb = load_workbook(upload, read_only=True, data_only=True)
    found = {"start":set(),"end":set()}
    def parse(v):
        if isinstance(v,(date,datetime)):
            return v.isoformat()[:10]
        if isinstance(v,str):
            m = re.search(r"(20\d{2})[年./-](\d{1,2})[月./-](\d{1,2})日?",v)
            if m:
                return date(*map(int,m.groups())).isoformat()
        return None
    try:
        for ws in wb.worksheets:
            rows = list(ws.iter_rows(min_row=1,max_row=min(ws.max_row,500),max_col=min(ws.max_column,50),values_only=True))
            for i,row in enumerate(rows):
                for j,v in enumerate(row):
                    if not isinstance(v,str):
                        continue
                    label = re.sub(r"\s+","",v)
                    kind = "start" if any(x in label for x in ("有效期开始","生效日期","开始日期","有效期起始")) else "end" if any(x in label for x in ("有效期结束","失效日期","结束日期","有效期截止")) else None
                    if kind:
                        direct = parse(v)
                        candidates = [direct] if direct else [parse(rows[k][j]) for k in range(i+1,len(rows)) if rows[k][j] is not None]
                        candidates = [x for x in candidates if x]
                        if not candidates and j+1<len(row):
                            candidates = [parse(row[j+1])]
                        found[kind].update(x for x in candidates if x)
                    elif "有效期" in label:
                        matches = re.findall(r"20\d{2}[年./-]\d{1,2}[月./-]\d{1,2}日?",v)
                        if len(matches)==2:
                            found["start"].add(parse(matches[0]))
                            found["end"].add(parse(matches[1]))
    finally:
        wb.close()
        upload.seek(0)
    if any(len(v)>1 for v in found.values()):
        raise ValueError("文件包含多个有效期，请按有效期拆分为独立文件导入。")
    return tuple(next(iter(found[k]),None) for k in ("start","end"))


def warehouse_effective_comparison(z, month, periods, end_month=None):
    import pandas as pd
    import calendar
    end_month = end_month or month
    result, detail, missing = allocation_comparison(z,month,{},"实际送仓时间",False,WAREHOUSE_REGIONS,end_month=end_month)
    first = date.fromisoformat(month+"-01")
    end_first = date.fromisoformat(end_month+"-01")
    last = date(end_first.year,end_first.month,calendar.monthrange(end_first.year,end_first.month)[1])
    period_label = month if month == end_month else f"{month} 至 {end_month}"
    cutoff = min(last,date.today())
    days = pd.to_datetime(detail["实际送仓时间"],errors="coerce",format="mixed").dt.strftime("%Y-%m-%d")
    active = [(a,b,rows) for a,b,rows in periods if a<=cutoff.isoformat() and b>=first.isoformat()]
    covered = pd.Series(False,index=detail.index)
    weights = {}
    labels = {}
    caps = {}
    for a,b,rows in active:
        mask = days.ge(a)&days.le(b)
        covered |= mask
        for row in rows:
            code,name = row["区域"],row["供应商"]
            k = (code,supplier_key(name))
            labels[k]=name
            caps[k]=row["产能上限"] if len(active)==1 and month==end_month else None
            n = int((mask & detail["区域"].eq(WAREHOUSE_REGIONS[code])).sum())
            weights[k]=weights.get(k,0)+n*row["计划占比"]
    actual = {(r["区域"],supplier_key(r["供应商"])):r for r in result.to_dict("records")}
    output=[]
    for code in WAREHOUSE_REGIONS:
        regionmask=detail["区域"].eq(WAREHOUSE_REGIONS[code])
        total=int(regionmask.sum())
        complete=bool(active) and not bool((regionmask & ~covered).any())
        keys=sorted(k for k in set(actual)|set(labels) if k[0]==code)
        for k in keys:
            r=actual.get(k,{})
            n=int(r.get("实际柜量",0))
            p=weights.get(k,0)/total if complete and total else None
            if not total and len(active)==1:
                p=next((x["计划占比"] for x in active[0][2] if x["区域"]==code and supplier_key(x["供应商"])==k[1]),0)
            a=n/total*100 if total else None
            output.append(dict(zip(result.columns,[period_label,code,labels.get(k,r.get("供应商",k[1])),total,caps.get(k),n,p,round(a,2) if a is not None else None,round(a-p,2) if a is not None and p is not None else None])))
    return pd.DataFrame(output,columns=result.columns),detail,missing,int((~covered & detail["区域"].isin(WAREHOUSE_REGIONS.values())).sum()),active


def warehouse_template_snapshot(upload):
    from openpyxl import load_workbook
    upload.seek(0)
    with closing(load_workbook(upload, read_only=False, data_only=True)) as wb:
        ws = wb.worksheets[0]
        if ws.max_row > 2000 or ws.max_column > 100:
            raise ValueError("模板超过2000行或100列，请精简后导入")
        rows = [[str(v) if v is not None else "" for v in row] for row in ws.values]
        merges = [str(r) for r in ws.merged_cells.ranges]
    upload.seek(0)
    return {"sheet":ws.title,"rows":rows,"merges":merges}


def show_warehouse_template(snapshot):
    import streamlit as st
    from html import escape
    from openpyxl.utils.cell import range_boundaries
    rows = snapshot["rows"]
    spans, skip = {}, set()
    for area in snapshot.get("merges",[]):
        a,b,c,d = range_boundaries(area)
        spans[(b,a)] = (d-b+1,c-a+1)
        skip.update((i,j) for i in range(b,d+1) for j in range(a,c+1) if (i,j)!=(b,a))
    # Award shares apply to the entire POD block, not individual warehouse rows.
    header = next((i for i,row in enumerate(rows,1) if any(str(v).strip().upper()=="POD" for v in row)),None)
    if header:
        h = rows[header-1]
        pod = next(j for j,v in enumerate(h,1) if str(v).strip().upper()=="POD")
        award = [j for j,v in enumerate(h,1) if "中标服务商及份额" in str(v) or "调整后中标份额" in str(v)]
        starts = [i for i in range(header+1,len(rows)+1) if pod<=len(rows[i-1]) and str(rows[i-1][pod-1]).strip().upper().startswith(("ATL","LAX","NYC","HOU","CHI","SAV","STL"))]
        for n,start in enumerate(starts):
            end = starts[n+1]-1 if n+1<len(starts) else len(rows)
            while end>start and not any(str(v).strip() for v in rows[end-1]):
                end-=1
            for j in [pod]+award:
                if any((i,j) in skip for i in range(start,end+1)) or (start,j) in spans:
                    continue
                if any(j<=len(rows[i-1]) and str(rows[i-1][j-1]).strip() for i in range(start+1,end+1)):
                    continue
                if end>start:
                    spans[(start,j)]=(end-start+1,1)
                    skip.update((i,j) for i in range(start+1,end+1))
    st.caption("中标服务商及份额、调整后中标份额均为POD区域级计划，适用于该区域全部仓库。")
    parts = ['<div style="overflow-x:auto"><table style="border-collapse:collapse;width:100%;font-size:14px">']
    for i,row in enumerate(rows,1):
        parts.append("<tr>")
        for j,value in enumerate(row,1):
            if (i,j) in skip:
                continue
            rs,cs = spans.get((i,j),(1,1))
            parts.append(f'<td rowspan="{rs}" colspan="{cs}" style="border:1px solid #888;padding:8px;white-space:pre-wrap;min-width:90px">{escape(value)}</td>')
        parts.append("</tr>")
    parts.append("</table></div>")
    st.markdown("".join(parts),unsafe_allow_html=True)


def show_warehouse_excel_layout(result):
    import pandas as pd
    import streamlit as st
    import altair as alt
    st.subheader("美国七大区域计划占比与实际占比对比分析")
    fields = ["区域","供应商","实际柜量","计划占比 %","实际占比 %","占比差额 pp"]
    names = ["区域","供应商","实际柜量","计划分配占比","实际分配占比","占比差额（百分点）"]
    pieces = []
    for code in WAREHOUSE_REGIONS:
        part = result.loc[result["区域"].eq(code),fields].copy()
        if part.empty:
            part = pd.DataFrame([[code,"无计划或实际记录",None,None,None,None]],columns=fields)
        pieces.append(part)
    table = pd.concat(pieces,ignore_index=True)
    table.columns = names
    def band(row):
        color = "#EDF3F8" if list(WAREHOUSE_REGIONS).index(row["区域"])%2==0 else "#FFFFFF"
        styles = [f"background-color:{color};color:#17365D"]*len(row)
        delta = row.iloc[-1]
        if pd.notna(delta) and delta != 0:
            styles[-1] += ";color:" + ("#167347" if delta>0 else "#B42318")
        return styles
    styled = table.style.apply(band,axis=1).format({"实际柜量":"{:,.0f}","计划分配占比":"{:.2f}%","实际分配占比":"{:.2f}%","占比差额（百分点）":"{:+.2f}"},na_rep="—")
    st.dataframe(styled,hide_index=True,use_container_width=True,height=min(900,38+35*len(table)))
    st.markdown("#### 区域分配占比图表")
    st.caption("浅蓝灰：计划占比 · 深海蓝：实际占比 · 柱顶显示百分比，缺失值不绘制。")
    codes = list(WAREHOUSE_REGIONS)
    for offset in range(0,len(codes),2):
        for panel,code in zip(st.columns(2),codes[offset:offset+2]):
            with panel:
                with st.container(border=True):
                    part = result.loc[result["区域"].eq(code)]
                    st.markdown(f"**{WAREHOUSE_REGIONS[code]}**")
                    if part.empty:
                        st.info("无计划或实际记录")
                        continue
                    st.caption(f"区域累计到仓：{int(part['区域总柜量'].iloc[0]):,} 柜")
                    order = part["供应商"].tolist()
                    long = part.melt(id_vars=["供应商"],value_vars=["计划占比 %","实际占比 %"],var_name="类型",value_name="占比")
                    long["类型"] = long["类型"].map({"计划占比 %":"计划占比","实际占比 %":"实际占比"})
                    long["标签"] = long["占比"].map(lambda v: f"{v:.2f}%" if pd.notna(v) else "")
                    base = alt.Chart(long).encode(
                        x=alt.X("供应商:N",sort=order,title=None,axis=alt.Axis(labelAngle=-25,labelLimit=180,labelFontSize=11)),
                        xOffset=alt.XOffset("类型:N",sort=["计划占比","实际占比"]),
                        y=alt.Y("占比:Q",title=None,scale=alt.Scale(domain=[0,115]),axis=alt.Axis(values=[0,25,50,75,100],labelExpr="datum.value + '%'",gridColor="#CBD5E1",gridOpacity=0.35)),
                        tooltip=["供应商:N","类型:N",alt.Tooltip("占比:Q",format=".2f")])
                    bars = base.mark_bar(cornerRadiusTopLeft=4,cornerRadiusTopRight=4).encode(color=alt.Color("类型:N",scale=alt.Scale(domain=["计划占比","实际占比"],range=["#94A3B8","#3976C5"]),legend=alt.Legend(orient="bottom",title=None)))
                    labels = base.mark_text(dy=-7,fontSize=11,fontWeight="bold").encode(text="标签:N",color=alt.value("#64748B"))
                    chart = (bars+labels).properties(height=280).configure_view(stroke=None).configure_axis(domain=False,tickSize=0)
                    st.altair_chart(chart,use_container_width=True)



def show_warehouse_detail_comparison(containers, periods):
    import pandas as pd
    import streamlit as st
    import altair as alt
    from io import BytesIO
    from datetime import timedelta
    today = date.today()
    previous = (today.replace(day=1)-timedelta(days=1)).strftime("%Y-%m")
    years = sorted(set(range(today.year-5,today.year+2)) | {int(a[:4]) for a,b,_ in periods} | {int(b[:4]) for a,b,_ in periods})
    months = [f"{y:04d}-{m:02d}" for y in years for m in range(1,13)]
    with st.expander("筛选条件", expanded=False):
        left,right = st.columns(2)
        start = left.selectbox("开始月份",months,index=months.index(previous),key="warehouse_detail_start")
        ends = [m for m in months if m>=start]
        end = right.selectbox("结束月份",ends,index=ends.index(previous) if previous in ends else 0,key=f"warehouse_detail_end_{start}")
    st.caption("仓库计划占比继承所属区域有效计划；实际占比按各仓库独立计算，不代表独立仓库合同承诺。")
    required = {"实际送货仓","实际送仓时间","排柜单号","港后拖车行"}
    if not required.issubset(containers.columns):
        st.warning("台账缺少到仓统计字段。")
        return
    z = containers.copy()
    z["港后拖车行"] = z["港后拖车行"].map(lambda v: "其他" if str(v).strip()=="深圳云翔国际货运代理有限公司" else v)
    z["区域"] = z.apply(warehouse_allocation_region,axis=1)
    _,detail,missing = allocation_comparison(z,start,{},"实际送仓时间",False,WAREHOUSE_REGIONS,end_month=end)
    unknown = detail.loc[~detail["区域"].isin(WAREHOUSE_REGIONS.values())]
    detail = detail.loc[detail["区域"].isin(WAREHOUSE_REGIONS.values())].copy()
    detail["实际送货仓"] = detail["实际送货仓"].astype(str).str.strip()
    fields = ["区域","海外仓","供应商","仓库总柜量","实际柜量","计划分配占比","实际分配占比","占比差额（百分点）"]
    pieces = []
    for (region,warehouse),part in detail.groupby(["区域","实际送货仓"],sort=False):
        result,_,_,uncovered,_ = warehouse_effective_comparison(part,start,periods,end)
        code = next(k for k,v in WAREHOUSE_REGIONS.items() if v==region)
        result = result.loc[result["区域"].eq(code)].copy()
        result["海外仓"] = warehouse
        result = result.rename(columns={"区域总柜量":"仓库总柜量","计划占比 %":"计划分配占比","实际占比 %":"实际分配占比","占比差额 pp":"占比差额（百分点）"})
        pieces.append(result[fields])
    report = pd.concat(pieces,ignore_index=True) if pieces else pd.DataFrame(columns=fields)
    report["_order"] = report["区域"].map({k:i for i,k in enumerate(WAREHOUSE_REGIONS)})
    report = report.sort_values(["_order","海外仓","供应商"]).drop(columns="_order")
    k1,k2,k3 = st.columns(3)
    k1.metric("已识别到仓柜量",f"{len(detail):,}")
    k2.metric("实际到仓仓库数",detail["实际送货仓"].nunique())
    k3.metric("未识别区域柜量",len(unknown))
    if len(unknown):
        with st.expander("待确认区域货柜"):
            st.dataframe(unknown[["排柜单号","实际送货仓","港后拖车行"]],hide_index=True)
    st.caption(f"日期缺失：{missing:,} 柜；无有效计划的仓库保留实际占比，计划及差额留空。")
    with st.expander("筛选条件", expanded=False):
        region = st.selectbox("运营区域",["全部区域"]+list(WAREHOUSE_REGIONS),key="warehouse_detail_region")
        visible = report if region=="全部区域" else report.loc[report["区域"].eq(region)]
        warehouses = sorted(visible["海外仓"].unique())
        selected = st.selectbox("海外仓",["全部海外仓"]+warehouses,key="warehouse_detail_name")
    if selected!="全部海外仓":
        visible = visible.loc[visible["海外仓"].eq(selected)]
    st.dataframe(visible.style.format({"仓库总柜量":"{:,.0f}","实际柜量":"{:,.0f}","计划分配占比":"{:.2f}%","实际分配占比":"{:.2f}%","占比差额（百分点）":"{:+.2f}"},na_rep="—").map(lambda v: "color:#167347" if pd.notna(v) and v>0 else "color:#B42318" if pd.notna(v) and v<0 else "",subset=["占比差额（百分点）"]),hide_index=True,use_container_width=True)
    groups = list(visible.groupby(["区域","海外仓"],sort=False))
    for offset in range(0,len(groups),2):
        for panel,((code,name),part) in zip(st.columns(2),groups[offset:offset+2]):
            with panel:
                with st.container(border=True):
                    st.markdown(f"**{code} · {name}**")
                    st.caption(f"累计到仓：{int(part['仓库总柜量'].iloc[0]):,} 柜")
                    long = part.melt(id_vars=["供应商"],value_vars=["计划分配占比","实际分配占比"],var_name="类型",value_name="占比")
                    long["标签"] = long["占比"].map(lambda v:f"{v:.2f}%" if pd.notna(v) else "")
                    base = alt.Chart(long).encode(x=alt.X("供应商:N",sort=part["供应商"].tolist(),title=None,axis=alt.Axis(labelAngle=-25)),xOffset=alt.XOffset("类型:N",sort=["计划分配占比","实际分配占比"]),y=alt.Y("占比:Q",title=None,scale=alt.Scale(domain=[0,115]),axis=alt.Axis(values=[0,25,50,75,100],labelExpr="datum.value + '%'")))
                    bars = base.mark_bar(cornerRadiusTopLeft=4,cornerRadiusTopRight=4).encode(color=alt.Color("类型:N",scale=alt.Scale(domain=["计划分配占比","实际分配占比"],range=["#94A3B8","#3976C5"]),legend=alt.Legend(orient="bottom",title=None)),tooltip=["供应商:N","类型:N",alt.Tooltip("占比:Q",format=".2f")])
                    labels = base.mark_text(dy=-7,fontSize=11,fontWeight="bold").encode(text="标签:N",color=alt.value("#64748B"))
                    st.altair_chart((bars+labels).properties(height=260).configure_view(stroke=None),use_container_width=True)
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    export = visible.copy()
    for col in ["计划分配占比","实际分配占比"]:
        export[col] = pd.to_numeric(export[col],errors="coerce")/100
    buffer = BytesIO()
    with pd.ExcelWriter(buffer,engine="openpyxl") as writer:
        export.to_excel(writer,index=False,sheet_name="海外仓占比对比",startrow=2)
        ws = writer.sheets["海外仓占比对比"]
        ws.cell(1,1,f"海外仓计划与实际占比对比：{start} 至 {end}")
        ws.merge_cells("A1:H1")
        ws["A1"].font = Font(bold=True,size=15,color="17365D")
        for cell in ws[3]:
            cell.fill=PatternFill("solid",fgColor="17365D")
            cell.font=Font(bold=True,color="FFFFFF")
        for row in ws.iter_rows(min_row=4):
            for cell in row:
                if cell.data_type=="f":
                    cell.data_type="s"
            for idx in (5,6):
                row[idx].number_format="0.00%"
            row[7].number_format="+0.00;-0.00;0.00"
            if isinstance(row[7].value,(int,float)) and row[7].value:
                row[7].font=Font(color="167347" if row[7].value>0 else "B42318")
        for i,width in enumerate([12,48,28,16,14,18,18,24],1):
            ws.column_dimensions[get_column_letter(i)].width=width
        ws.freeze_panes="D4"
        ws.auto_filter.ref=f"A3:H{ws.max_row}"
    st.download_button("导出海外仓计划与实际占比 Excel",buffer.getvalue(),file_name=f"海外仓计划与实际占比_{start}_{end}.xlsx",mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",key="warehouse_detail_export")


def show_warehouse_delivery_query(containers, periods):
    import pandas as pd
    import streamlit as st
    from datetime import timedelta
    from io import BytesIO
    st.subheader("美国港后供应商产能计划与实际送仓查询")
    st.caption("按实际送仓日期、实际送货仓及排柜单号查询；计划占比继承所属区域有效计划。")
    required = {"实际送货仓","实际送仓时间","排柜单号","港后拖车行"}
    if not required.issubset(containers.columns):
        st.warning("台账缺少必要字段。")
        return
    today = date.today()
    previous = today.replace(day=1)-timedelta(days=1)
    with st.expander("筛选条件", expanded=False):
        a,b = st.columns(2)
        start = a.date_input("开始送仓日期",previous.replace(day=1),key="delivery_query_start")
        end = b.date_input("结束送仓日期",previous,key="delivery_query_end")
        if not start or not end or start>end:
            st.warning("请选择有效日期范围。")
            return
        z = containers.copy()
        z["港后拖车行"] = z["港后拖车行"].map(lambda v:"其他" if str(v).strip()=="深圳云翔国际货运代理有限公司" else v)
        z["区域"] = z.apply(warehouse_allocation_region,axis=1)
        _,detail,_ = allocation_comparison(z,start.strftime("%Y-%m"),{},"实际送仓时间",False,WAREHOUSE_REGIONS,end_month=end.strftime("%Y-%m"))
        dates = pd.to_datetime(detail["实际送仓时间"],errors="coerce",format="mixed").dt.normalize()
        detail = detail.loc[dates.between(pd.Timestamp(start),pd.Timestamp(end))].copy()
        detail["实际送货仓"] = detail["实际送货仓"].fillna("未记录").astype(str).str.strip().replace("","未记录")
        a,b = st.columns(2)
        region = a.selectbox("运营区域",["全部区域"]+list(WAREHOUSE_REGIONS.values())+["待确认"],key="delivery_query_region")
        scope = detail if region=="全部区域" else detail.loc[detail["区域"].eq(region)]
        warehouses = sorted(scope["实际送货仓"].unique())
        warehouse = b.selectbox("实际送货仓",["全部海外仓"]+warehouses,key="delivery_query_warehouse_"+region)
        scope = scope if warehouse=="全部海外仓" else scope.loc[scope["实际送货仓"].eq(warehouse)]
        names = sorted(scope["供应商键"].unique())
        a,b = st.columns(2)
        supplier = a.selectbox("港后拖车商",["全部供应商"]+names,key="delivery_query_supplier_"+region+"_"+warehouse)
        query = b.text_input("排柜单号 / 箱号",key="delivery_query_search").strip()
    pieces = []
    for (reg,wh),part in scope.groupby(["区域","实际送货仓"]):
        if reg not in WAREHOUSE_REGIONS.values():
            continue
        result,_,_,_,_ = warehouse_effective_comparison(part,start.strftime("%Y-%m"),periods,end.strftime("%Y-%m"))
        code = next(k for k,v in WAREHOUSE_REGIONS.items() if v==reg)
        result = result.loc[result["区域"].eq(code)].copy()
        result["海外仓"] = wh
        pieces.append(result[["区域","海外仓","供应商","区域总柜量","实际柜量","计划占比 %","实际占比 %","占比差额 pp"]])
    summary = pd.concat(pieces,ignore_index=True) if pieces else pd.DataFrame(columns=["区域","海外仓","供应商","区域总柜量","实际柜量","计划占比 %","实际占比 %","占比差额 pp"])
    summary = summary.rename(columns={"区域总柜量":"仓库总柜量"})
    visible = scope if supplier=="全部供应商" else scope.loc[scope["供应商键"].eq(supplier)]
    if query:
        mask = visible["排柜单号"].astype(str).str.contains(query,case=False,regex=False)
        for col in ("箱号","集装箱号","货柜号"):
            if col in visible:
                mask |= visible[col].astype(str).str.contains(query,case=False,regex=False)
        visible = visible.loc[mask]
    k1,k2,k3 = st.columns(3)
    k1.metric("仓库范围实际到仓柜量",f"{len(scope):,}")
    k2.metric("查询匹配柜量",f"{len(visible):,}")
    k3.metric("涉及海外仓",visible["实际送货仓"].nunique())
    st.markdown("#### 供应商计划与实际占比")
    st.caption("占比以所选仓库及日期范围全部柜量为分母，不受供应商或柜号搜索影响；未识别区域不计算计划占比。")
    st.dataframe(summary.style.format({"计划占比 %":"{:.2f}%","实际占比 %":"{:.2f}%","占比差额 pp":"{:+.2f}"},na_rep="—"),hide_index=True,use_container_width=True)
    st.markdown("#### 实际送仓货柜明细")
    fields = ["区域","实际送货仓","港后拖车行","排柜单号","箱号","集装箱号","货柜号","实际送仓时间","预计送仓时间","进口实际提箱时间","实际还柜日期","目的港","港后内部备注"]
    fields = [f for f in fields if f in visible.columns]
    rows = visible.assign(_sort=pd.to_datetime(visible["实际送仓时间"],errors="coerce",format="mixed")).sort_values("_sort",ascending=False)[fields]
    size = st.selectbox("每页记录数",[50,100,200],key="delivery_query_page_size")
    pages = max(1,(len(rows)+size-1)//size)
    page = st.number_input("页码",min_value=1,max_value=pages,value=1,step=1,key=f"delivery_query_page_{pages}")
    st.caption(f"共 {len(rows):,} 条记录 / {pages} 页")
    st.dataframe(rows.iloc[(page-1)*size:page*size],hide_index=True,use_container_width=True)
    buffer = BytesIO()
    with pd.ExcelWriter(buffer,engine="openpyxl") as writer:
        export = summary.copy()
        for col in ("计划占比 %","实际占比 %"):
            export[col] = pd.to_numeric(export[col],errors="coerce")/100
        export.to_excel(writer,index=False,sheet_name="仓库占比汇总")
        rows.to_excel(writer,index=False,sheet_name="实际送仓明细")
        from openpyxl.styles import Font, PatternFill
        for ws in writer.sheets.values():
            ws.freeze_panes="A2"
            ws.auto_filter.ref=ws.dimensions
            for cell in ws[1]:
                cell.fill=PatternFill("solid",fgColor="17365D")
                cell.font=Font(bold=True,color="FFFFFF")
            for row in ws.iter_rows(min_row=2):
                for cell in row:
                    if cell.data_type=="f":
                        cell.data_type="s"
        for row in writer.sheets["仓库占比汇总"].iter_rows(min_row=2):
            for idx in (5,6):
                row[idx].number_format="0.00%"
    st.download_button("导出送仓查询 Excel",buffer.getvalue(),file_name=f"实际送仓查询_{start}_{end}.xlsx",mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",key="delivery_query_export")


def show_warehouse_capacity(db, user, containers):
    import pandas as pd
    import streamlit as st
    from auth import is_admin
    st.title("美国港后供应商计划与执行管理")
    with closing(connect(db)) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS gtms_warehouse_annual_plan (
            valid_from TEXT NOT NULL, valid_to TEXT NOT NULL, payload TEXT NOT NULL,
            updated_by TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(valid_from,valid_to))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS gtms_warehouse_annual_template (valid_from TEXT NOT NULL, valid_to TEXT NOT NULL, snapshot TEXT NOT NULL, PRIMARY KEY(valid_from,valid_to))""")
        snapshots = {(r[0],r[1]):json.loads(r[2]) for r in conn.execute("SELECT valid_from,valid_to,snapshot FROM gtms_warehouse_annual_template").fetchall()}
        periods = [(r[0],r[1],json.loads(r[2])) for r in conn.execute(
            "SELECT valid_from,valid_to,payload FROM gtms_warehouse_annual_plan ORDER BY valid_from").fetchall()]
    cols = ["区域","供应商","供应商类型","原始中标占比","计划占比","产能上限"]
    records = []
    edit, compare, warehouse_compare, delivery_query = st.tabs(["年度计划导入","计划与实际对比","计划与实际占比-到仓","计划与实际送仓查询"])
    with edit:
        st.caption("按POD区域统一分配：同一区域全部仓库共享一套中标及调整后份额，不按仓库重复累计。产能未提供时留空。")
        st.dataframe(pd.DataFrame([{"有效期开始":a,"有效期结束":b,"供应商配置数":len(rows)} for a,b,rows in periods]),hide_index=True)
        if periods:
            selected_period = st.selectbox("查看已导入年度计划", [(a,b) for a,b,_ in periods], format_func=lambda x: f"{x[0]} 至 {x[1]}")
            if selected_period in snapshots:
                show_warehouse_template(snapshots[selected_period])
            else:
                st.info("此历史计划未保存原始模板，请参考解析明细。")
                st.dataframe(pd.DataFrame(next(rows for a,b,rows in periods if (a,b)==selected_period)),hide_index=True)
        frame = pd.DataFrame(records, columns=cols)
        frame["产能上限"] = pd.to_numeric(frame["产能上限"], errors="coerce").astype("Int64")
        if is_admin(user) or user.get("role") == "港后运营人员":
            upload = st.file_uploader("导入七区计划 Excel（支持原始中标方案或标准六列格式）", type=["xlsx"], key="warehouse_plan_upload")
            detected = (None,None)
            valid_upload = False
            if upload:
                try:
                    snapshot = warehouse_template_snapshot(upload)
                    detected = warehouse_plan_dates(upload)
                    frame = parse_warehouse_plan(upload)
                    frame["产能上限"] = pd.to_numeric(frame["产能上限"], errors="raise").astype("Int64")
                    valid_upload = True
                except Exception as exc:
                    st.error(f"导入失败：{exc}")
            start = st.date_input("有效期开始日期", value=date.fromisoformat(detected[0]) if detected[0] else None, key=f"annual_start_{detected}")
            end = st.date_input("有效期结束日期", value=date.fromisoformat(detected[1]) if detected[1] else None, key=f"annual_end_{detected}")
            if not all(detected):
                st.warning("未识别完整有效期，请手动确认开始及结束日期。")
            edited = frame
            if valid_upload:
                st.subheader("原始计划模板预览")
                show_warehouse_template(snapshot)
                with st.expander("后台解析明细（仅供核对）"):
                    st.dataframe(frame,hide_index=True)
            if st.button("保存年度到仓计划", key="warehouse_plan_save", disabled=not valid_upload):
                try:
                    if not start or not end or start > end:
                        raise ValueError("请填写有效的开始和结束日期")
                    clean = []
                    seen = set()
                    for row in edited.to_dict("records"):
                        code, name = row["区域"], str(row["供应商"]).strip()
                        k = (code, supplier_key(name))
                        if code not in WAREHOUSE_REGIONS or k in seen or k[1] == "待分配/未记录":
                            raise ValueError("区域或供应商无效、重复")
                        seen.add(k)
                        p = whole_number(row["计划占比"], "计划占比", 10000, 100)
                        old = whole_number(None if pd.isna(row["原始中标占比"]) else row["原始中标占比"], "原始中标占比", 10000, 100)
                        cap = whole_number(None if pd.isna(row["产能上限"]) else row["产能上限"], "产能上限")
                        if p is None or row["供应商类型"] not in ("正式中标","备选") or (row["供应商类型"] == "备选" and p != 0):
                            raise ValueError("请检查供应商类型及占比")
                        clean.append(dict(zip(cols,[code,name,row["供应商类型"],old/100 if old is not None else None,p/100,cap])))
                    for code in WAREHOUSE_REGIONS:
                        if abs(sum(x["计划占比"] for x in clean if x["区域"]==code)-100)>0.000001:
                            raise ValueError(f"{code} 计划占比须合计100%；当前合计 {sum(x['计划占比'] for x in clean if x['区域']==code):g}%；明细：" + "、".join(f"{x['供应商']} {x['计划占比']:g}%" for x in clean if x["区域"]==code))
                    with closing(connect(db)) as conn, conn:
                        overlap = conn.execute("SELECT valid_from,valid_to FROM gtms_warehouse_annual_plan WHERE valid_from<=? AND valid_to>=?",(end.isoformat(),start.isoformat())).fetchall()
                        if overlap:
                            raise ValueError("有效期与已保存计划重叠，请拆分日期后导入；原计划不会被覆盖。")
                        conn.execute("INSERT INTO gtms_warehouse_annual_plan VALUES (?,?,?,?,?)",
                            (start.isoformat(),end.isoformat(),json.dumps(clean,ensure_ascii=False),user["username"],datetime.now(timezone.utc).isoformat()))
                        conn.execute("INSERT INTO gtms_warehouse_annual_template VALUES (?,?,?)",(start.isoformat(),end.isoformat(),json.dumps(snapshot,ensure_ascii=False)))
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))
        else:
            if not periods:
                st.info("暂无年度计划。")
        st.caption("旧月度计划保留在原表，不自动推断年度有效期。")
    with delivery_query:
        show_warehouse_delivery_query(containers, periods)
    with warehouse_compare:
        show_warehouse_detail_comparison(containers, periods)
    with compare:
        today = date.today()
        years = sorted(set(range(today.year-5,today.year+2)) | {int(a[:4]) for a,b,_ in periods} | {int(b[:4]) for a,b,_ in periods})
        months = [f"{y:04d}-{m:02d}" for y in years for m in range(1,13)]
        current = (today.replace(day=1) - __import__("datetime").timedelta(days=1)).strftime("%Y-%m")
        left,right = st.columns(2)
        month = left.selectbox("开始月份", months, index=months.index(current), key="warehouse_compare_start_v2")
        end_options = [m for m in months if m>=month]
        end_month = right.selectbox("结束月份", end_options, index=end_options.index(current) if current in end_options else 0, key=f"warehouse_compare_end_v2_{month}")
        period_label = month if month==end_month else f"{month} 至 {end_month}"
        st.caption(f"当前统计期间：{period_label}（包含首尾月份，按实际送仓日期）")
        if "实际送货仓" not in containers.columns or "实际送仓时间" not in containers.columns:
            st.warning("台账缺少实际送货仓或实际送仓时间字段，无法计算到仓实际占比。")
            return
        z = containers.copy()
        z["原运营区域"] = z["区域"]
        z["港后拖车行"] = z["港后拖车行"].map(lambda v: "其他" if str(v).strip() == "深圳云翔国际货运代理有限公司" else v)
        z["区域"] = z.apply(warehouse_allocation_region, axis=1)
        result, detail, missing, uncovered, active = warehouse_effective_comparison(z,month,periods,end_month)
        st.caption("匹配有效期：" + ("；".join(f"{a} 至 {b}" for a,b,_ in active) or "未配置"))
        if uncovered:
            st.warning(f"{uncovered} 柜没有匹配有效计划；涉及区域的计划占比及偏差留空。")
        st.caption("跨有效期按各有效期实际区域柜量加权计算计划占比；多月产能上限不直接累计。")
        unknown = detail.loc[detail["区域"].eq("待确认")]
        st.caption(f"按实际送仓月份、实际送货仓及排柜单号去重统计；日期缺失 {missing:,} 柜。")
        k1,k2,k3 = st.columns(3)
        k1.metric("七区累计到仓柜量", f"{len(detail)-len(unknown):,}")
        k2.metric("有效计划覆盖柜量", f"{len(detail)-len(unknown)-uncovered:,}")
        k3.metric("未匹配计划柜量", f"{uncovered:,}")
        if len(unknown):
            st.warning(f"未识别到仓区域 {len(unknown)} 柜，不计入七区分母。")
            with st.expander("待确认货柜"):
                st.dataframe(unknown[[k for k in ["排柜单号","实际送货仓","原运营区域","港后拖车行"] if k in unknown]],hide_index=True)
        show_warehouse_excel_layout(result)
        st.download_button("导出美国七大区域计划与实际占比 Excel",
            allocation_excel(result,period_label,{"month":"；".join(f"{a} 至 {b}" for a,b,_ in active)} if active else None,"实际送仓月份",WAREHOUSE_REGIONS),
            file_name=f"美国七大区域到仓计划与实际占比_{month}_{end_month}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
