import os
from importlib import reload
import sqlite3
from db_backend import connect as db_connect, read_sql, is_neon
import tempfile
from datetime import date, timedelta

import pandas as pd
import streamlit as st
import import_data
from container_detail import show_container_detail
from supplier_overview import show_supplier_overview
from kpi_overview import show_kpi_overview
from monthly_kpi import show_monthly_kpi
from monthly_supplier_entry import show_monthly_supplier_entry
from global_overview import show_global_overview, is_us_country
from theme import apply_theme
import auth
# Streamlit may retain imported modules across source updates.
if getattr(auth, "MENU_SCHEMA_VERSION", None) != "3.2.0-28" or getattr(auth, "PORTAL_UI_VERSION", None) != 3:
    try:
        reload(auth)
    except ImportError:
        st.error("权限模块更新尚未完成，请通过 Manage app → Reboot app 重启服务。")
        st.stop()
from auth import login_gate, manage_users, change_own_password, manage_roles, permitted_modules, is_admin
from database_backup import show_database_backup
from database_status import show_database_status
from drayage_suppliers import show_drayage_suppliers
from country_regions import show_country_regions
from global_ports_terminals import show_global_ports_terminals
from shipping_lines import show_shipping_lines
from customs_brokers import show_customs_brokers
from warehouses import show_warehouses
from drayage_master import show_drayage_master
import postport_do_assignment
import monthly_capacity
from contract_rates import show_contract_rates
# Keep navigation independent of hot-reloaded arrival module attributes.
import arrival_workbench
COUNTRY_LABELS = {"US":"美国","CA":"加拿大","AU":"澳洲","MX":"墨西哥","EU":"欧洲与英国"}
COUNTRY_ALIASES = {"US":{"美国","us","usa","america","united states","united states of america"},"CA":{"加拿大","ca","can","canada"},"AU":{"澳洲","澳大利亚","au","aus","australia"},"MX":{"墨西哥","mx","mex","mexico","méxico"}}
from arrival_europe_config import EU_ALIAS_TO_COUNTRY
COUNTRY_ALIASES["EU"] = set(EU_ALIAS_TO_COUNTRY)

ARRIVAL_PAGES = {"港口与铁路到站动态监控中心-"+label:code for code,label in COUNTRY_LABELS.items()}
default_arrival_eta_range = arrival_workbench.default_arrival_eta_range
show_arrival_workbench = arrival_workbench.show_arrival_workbench
CANADA_COUNTRIES = {"加拿大", "ca", "can", "canada"}
import intelligent_operations

# A Streamlit source update can rerun this entry point with old modules still loaded.
for dependency, release_attribute in (
    (monthly_capacity, "ALLOCATION_ALIAS_VERSION"),
    (postport_do_assignment, "read_assignments"),
    (import_data, "recent_imports"),
    (intelligent_operations, "LFD_GLASS"),
):
    if not hasattr(dependency, release_attribute):
        reload(dependency)

CAPACITY_REGIONS = monthly_capacity.REGIONS
capacity_execution = monthly_capacity.execution
show_monthly_capacity = monthly_capacity.show_monthly_capacity
show_workbench_capacity = monthly_capacity.show_workbench_capacity
DB, load = import_data.DB, import_data.load
show_do_assignment = postport_do_assignment.show_do_assignment
show_intelligent_lfd = intelligent_operations.show_intelligent_lfd
show_ai_fee_review = intelligent_operations.show_ai_fee_review
show_supplier_pickup_performance = intelligent_operations.show_supplier_pickup_performance

APP_VERSION = "2026-9.0"
APP_RELEASE_THEME = "从分析型系统向应用系统升级"
APP_NAME = "VevorTms"
st.set_page_config(page_title=f"司顺国际物流港后运营工作台 · {APP_NAME} {APP_VERSION}", page_icon="🚢", layout="wide")
apply_theme()

@st.cache_data(show_spinner=False, ttl=7200)
def read_db(mtime):
    with db_connect(DB) as conn:
        return read_sql("SELECT * FROM containers", conn)

def region(value):
    s = str(value).lower()
    mappings = {
        "新泽西 NJ": ["新泽西", "new jersey", "-nj", "nj-"],
        "洛杉矶 LA/LB": ["洛杉矶", "美西ca", "los angeles", "long beach"],
        "休斯顿 HOU": ["休斯顿", "houston", "德州", "texas"],
        "芝加哥 CHI": ["芝加哥", "chicago", "伊利诺伊"],
        "亚特兰大 ATL": ["亚特兰大", "atlanta", "佐治亚"],
        "萨凡纳 SAV": ["萨凡纳", "savannah"],
    }
    return next((name for name, keys in mappings.items() if any(k in s for k in keys)), "其他区域")

def grid(data, key="default", height=450):
    columns = ["排柜单号", "箱号", "柜号显示", "区域", "目的仓", "船公司", "实际船名", "实际航次",
               "ETA日期", "ATA日期", "港后拖车行", "LFD", "进口实际提箱时间", "预计还柜时间",
               "实际送仓时间", "实际还柜日期", "风险"]
    # Some pages pass raw database rows without the derived display column.
    # Build it locally so every report can reuse this detail table safely.
    data = data.copy()
    if "柜号显示" not in data.columns:
        container_no = data["箱号"] if "箱号" in data.columns else pd.Series("", index=data.index)
        order_no = data["排柜单号"] if "排柜单号" in data.columns else pd.Series("", index=data.index)
        data["柜号显示"] = container_no.replace("", pd.NA).fillna(order_no)
    for field in columns:
        if field not in data.columns:
            data[field] = ""
    visible = data[columns].rename(columns={"柜号显示": "显示柜号", "LFD": "提柜LFD", "预计还柜时间": "还柜LFD"})
    st.dataframe(visible, hide_index=True, use_container_width=True, height=height)
    st.download_button("导出当前结果 CSV",
                       visible.to_csv(index=False).encode("utf-8-sig"),
                       file_name="港后货柜查询.csv", mime="text/csv",
                       key=f"download_csv_{key}")

if st.query_params.get('pod'):
    from electronic_pod import driver_page
    driver_page(st.query_params.get('pod'))
    st.stop()

user = login_gate()
if st.query_params.get('pod_admin') == '1':
    if not is_admin(user):
        st.error('Access denied')
    else:
        from electronic_pod import admin_page
        admin_page(user)
    st.stop()

supplier_pages = auth.SUPPLIER_PAGES
SUPPLIER_GROUP = auth.SUPPLIER_GROUP
supplier_modules = auth.SUPPLIER_MODULES

def show_supplier_page(selected):
    if not (auth.is_supplier(user) or is_admin(user)):
        st.error("当前账号无权访问供应商工作台。")
        st.stop()
    st.title("港后供应商门户")
    st.subheader(selected)
    st.caption(supplier_pages[selected])
    st.info("门户功能框架已开放。供应商数据权限绑定及业务接口尚未启用，当前不读取或修改任何货柜业务数据。")
    if selected == "运营总览":
        labels = ["待确认DO", "待确认可提", "可提待约仓", "已约仓待送仓", "已送仓待还空", "LFD风险货柜"]
        for row_start in (0, 3):
            for col, label in zip(st.columns(3), labels[row_start:row_start+3]):
                col.metric(label, "—")

def render_sidebar_account():
    from html import escape
    username = escape(str(user["username"]))
    role = escape(str(user["role"]))
    initial = escape(str(user["username"])[:1].upper() or "U")
    backend = "Neon PostgreSQL" if is_neon() else "SQLite"
    with st.container(key="gtms_account_footer"):
        st.markdown(f'<div class="gtms-account"><div class="gtms-avatar">{initial}</div><div class="gtms-account-text"><strong>{username}</strong><span>{role}</span></div></div>', unsafe_allow_html=True)
        if st.button("退出登录", key="logout_user", icon=":material/logout:", use_container_width=True):
            st.session_state.clear()
            st.rerun()
        st.markdown(f'<div class="gtms-version"><span>Version {escape(str(APP_VERSION))} · 基线版本</span><span title="当前配置的数据库类型（非实时健康检查）"><i></i>{backend}</span></div>', unsafe_allow_html=True)

with st.sidebar:
    st.markdown('<div class="vevor-sidebar-logo">VEVOR® <b class="gtms-brand-suffix">GTMS</b><span>全球运输管理系统</span></div>', unsafe_allow_html=True)
    # Business domains; labels are kept separate from legacy handlers.
    navigation = auth.navigation_for(user)
    allowed_modules = permitted_modules(user)

    gpa_page = "萨凡纳港口海柜状态查询"
    hou_page = "休斯顿港口海柜查询"
    schedule_page = "萨凡纳船舶到港计划"
    hou_visits = "休斯顿港口船舶访问计划"
    requested_port = {"tasks":"定时任务管理中心","hou-yard":"海柜释放及可提状态监控中心", "congestion": "美国码头拥堵监控", "hou-visits": hou_visits, "sav-week": gpa_page, "sav-schedule": schedule_page, "sav": gpa_page, "hou": hou_page}.get(st.query_params.get("port"))
    if requested_port and requested_port in allowed_modules:
        st.session_state["gtms_active_module"] = requested_port
    elif requested_port == "定时任务管理中心":
        st.warning("仅系统管理员可访问定时任务管理中心。")
    elif requested_port == "海柜释放及可提状态监控中心":
        st.warning("当前角色未获「海柜释放及可提状态监控中心」权限，请管理员在角色管理 → 全球港后数据中心中核对授权。")
    elif requested_port in (schedule_page, hou_visits):
        st.warning(f"当前角色未获{auth.PORT_LABELS.get(requested_port, requested_port)}权限，请管理员在角色管理中核对授权。")
    visible_domains = [domain for domain in navigation if any(item in allowed_modules for item in navigation[domain])]
    # Tree navigation: expand/collapse first-level groups and click child pages.
    short_labels = {
        "港后LFD智能预警管理": "智能LFD预警-美国",
        "港后LFD智能预警管理-非美国": "智能LFD预警-非美国",
        "港口与铁路到站动态监控中心-美国": "到港 / 到站监控 · 美国",
        "港口与铁路到站动态监控中心-加拿大": "到港 / 到站监控 · 加拿大",
        "港口与铁路到站动态监控中心-澳洲": "到港 / 到站监控 · 澳洲",
        "港口与铁路到站动态监控中心-墨西哥": "到港 / 到站监控 · 墨西哥",
        "港口与铁路到站动态监控中心-欧洲与英国": "到港 / 到站监控 · 欧洲与英国",
        "美国港后供应商计划与执行管理": "美国供应商计划与执行",
        "国际物流服务商KPI数据导入": "KPI 数据导入",
    }
    short_labels.update(auth.PORT_LABELS)
    short_labels.update(supplier_modules)
    short_labels.update(auth.WAREHOUSE_MODULES)
    available_modules = [item for group in visible_domains for item in navigation[group] if item in allowed_modules]
    if not available_modules:
        st.warning("当前角色尚未开放业务页面，请联系系统管理员授权。")
        render_sidebar_account()
        st.stop()
    if st.session_state.get("gtms_active_module") not in available_modules:
        st.session_state["gtms_active_module"] = "港后运营工作台-美国" if "港后运营工作台-美国" in available_modules else available_modules[0]
    module = st.session_state["gtms_active_module"]
    for domain in visible_domains:
        with st.expander(
            domain,
            expanded=module in navigation[domain] or (domain == "全球港后数据中心" and "海柜释放及可提状态监控中心" in allowed_modules),
        ):
            for item in navigation[domain]:
                if item not in allowed_modules:
                    continue
                active = item == module
                if st.button(
                    f'{"▏ " if active else ""}{short_labels.get(item, item)}',
                    key=f"gtms_tree_{domain}_{item}",
                    use_container_width=True,
                    type="primary" if active else "secondary",
                ):
                    if st.query_params.get("port") in ("tasks", "sav", "hou", "sav-schedule", "sav-week", "hou-visits", "congestion", "hou-yard"):
                        del st.query_params["port"]
                    st.session_state["gtms_active_module"] = item
                    st.rerun()

    page_aliases = {
        "货柜详细信息查询": "货柜详情",
        "用户管理": "用户管理",
        "拖车行主数据管理": "港前港后拖车供应商管理",
        "港后LFD智能预警管理": "🧠 智能运营中心｜LFD预警与催办",
        "港后LFD智能预警管理-非美国": "🧠 智能运营中心｜LFD预警与催办-非美国",
        "港后供应商绩效管理": "港后供应商KPI考核",
        "拖车行异常费用管理": "🧠 智能运营中心｜AI异常费用审核",
        "系统数据备份": "数据库备份中心",
        "业务数据导入管理": "数据管理",
        "数据库连接状态管理": "数据库连接状态",
    }
    page = page_aliases.get(module, module)
    if module in ("港后运营工作台-美国", "港后运营工作台-非美国"):
        # Preserve all existing reporting functions inside the operations workbench.
        workbench_views = {
            "港后运营驾驶舱": "港后运营驾驶舱",
            "今日运营待办": "今日运营待办",
            "货柜全生命周期监控": "货柜全生命周期监控",
            "未来14天运营压力预测": "未来14天运营压力预测",
            "港后供应商运营分析": "港后供应商运营分析",
            "海外仓接收与送仓分析": "海外仓接收与送仓分析",
            "LFD及异常费用风险": "LFD及异常费用风险",
            "运营总览": "运营总览",
            "全美港后供应商总览": "全美港后供应商总览",
            "货柜查询": "货柜查询",
            "货柜详情": "货柜详情",
            "LFD预警": "LFD预警",
            "拖车商分析": "拖车商分析",
            "港后供应商KPI考核": "港后供应商KPI考核",
        }
        if module.endswith("非美国"):
            workbench_views["非美国港后供应商总览"] = workbench_views.pop("全美港后供应商总览")
            workbench_views.pop("港后供应商KPI考核")
        view = "运营总览"
        page = workbench_views[view]
    render_sidebar_account()

# Pages without a migrated backend are visible as planned modules, not fake data forms.
planned_modules = {

    "账期与费用结算管理": "待建设对账、账期和结算管理。",
    "港后运输协同执行中心": "待建设DO、可提、预约、运输及签收全流程监控。",
    "电子POD签收管理中心": "待建设统一电子签收凭证管理及审核。",
}
if module not in allowed_modules:
    st.error("当前账号无权访问此模块。")
    st.stop()


import system_usage
system_usage.record(user, module, APP_NAME)
if module == "美国码头拥堵监控":
    from terminal_congestion import show
    show(user)
    st.stop()
if module in auth.PORT_LABELS:
    if module in (hou_page, hou_visits):
        import houston_evp as port_api
    else:
        import savannah_gpa as port_api
    if not getattr(port_api, "GLOBAL_PORT_LABELS_V2", False):
        reload(port_api)
if module == schedule_page:
    import savannah_gpa
    if not hasattr(savannah_gpa, "read_schedule"):
        reload(savannah_gpa)
    savannah_gpa.show_schedule(is_admin(user))
    st.stop()
if module == hou_visits:
    import houston_evp
    if not hasattr(houston_evp, "show_visits"):
        reload(houston_evp)
    houston_evp.show_visits(is_admin(user))
    st.stop()
def arrived_undelivered(rows):
    arrival = pd.to_datetime(rows["ATA日期"], format="mixed", errors="coerce", utc=True)
    empty = rows["实际送仓时间"].fillna("").astype(str).str.strip().str.lower().isin(["", "nat", "none", "nan", "null", "-"])
    return rows.loc[arrival.le(pd.Timestamp.now(tz="UTC")) & empty].copy()


def delivery_backlog(rows, name, non_us):
    if name is not None:
        area = rows["目的仓国家"].fillna("").astype(str).str.strip().replace("", "国家未填写") if non_us else rows["区域"]
        rows = rows.loc[area.eq(name)]
    result = arrived_undelivered(rows).sort_values("ATA日期_dt", kind="stable")
    result["送柜进度"] = result["进口实际提箱时间_dt"].notna().map({True: "已提未送仓", False: "暂无提柜记录"})
    return result


def pending_numbers(rows):
    pending = arrived_undelivered(rows)
    country = pending["目的仓国家"].fillna("").astype(str).str.strip()
    area = pending["目的仓物流区域"].fillna("").astype(str).str.strip()
    pending["区域"] = (country.replace("", "国家未填写") + " · " + area.replace("", "区域未填写")).where(
        ~country.map(is_us_country), area.map(region))
    pending["箱号"] = pending["箱号"].fillna("").astype(str).str.upper().str.replace(r"\s+", "", regex=True)
    return pending[["区域", "箱号"]]


if module == "已到港未送达海柜导出":
    from datetime import datetime as export_clock
    from zoneinfo import ZoneInfo
    st.title(module)
    st.caption("按目的仓区域筛选全部历史记录。已有 ATA 且未登记实际送仓时间，包含已提柜在途海柜。")
    with db_connect(DB) as conn:
        rows = read_sql('SELECT "ATA日期","实际送仓时间","目的仓国家","目的仓物流区域","箱号" FROM containers', conn)
    pending = pending_numbers(rows)
    options = ["洛杉矶 LA/LB", "新泽西 NJ", "休斯顿 HOU", "萨凡纳 SAV", "芝加哥 CHI", "亚特兰大 ATL"]
    options += sorted(set(pending["区域"]) - set(options))
    chosen = st.multiselect("目的仓区域（可多选，留空为全球全部）", options)
    if chosen:
        pending = pending.loc[pending["区域"].isin(chosen)]
    valid = pending["箱号"].str.fullmatch("[A-Z0-9][A-Z0-9-]*", na=False) & ~pending["箱号"].isin(["NAN", "NULL", "NONE", "NAT"])
    if (~valid).any():
        st.warning(f"{(~valid).sum()} 条记录缺少箱号或格式异常，已跳过。")
    numbers = pending.loc[valid, ["箱号"]].drop_duplicates().sort_values("箱号")
    st.metric("去重后海柜数", len(numbers))
    if numbers.empty:
        st.info("当前范围没有可导出的海柜号码。")
    else:
        stamp = export_clock.now(ZoneInfo("America/New_York")).strftime("%m%d%Y_%H%M")
        st.download_button("下载海柜号码 CSV", numbers.to_csv(index=False, header=False, lineterminator="\r\n").encode("ascii"),
                           file_name=f"vevr_available_{stamp}.csv", mime="text/csv")
        st.caption("每行一个箱号，无表头。文件名使用清单生成时的美国东部时间。")
        st.dataframe(numbers, hide_index=True, use_container_width=True)
    st.stop()

if module == "海柜释放及可提状态监控中心":
    st.title(module)
    port_choice = st.radio("监控港口", ["休斯顿港 · HOU", "萨凡纳港 · SAV"], horizontal=True, key="yard_port")
    if port_choice == "萨凡纳港 · SAV":
        from savannah_release_monitor import show as show_sav_yard
        show_sav_yard(is_admin(user))
    else:
        from hou_yard import show
        show(show_title=False)
    st.stop()
if module == hou_page:
    from houston_evp import show
    from hou_ops import show as show_release_monitor
    view = st.radio("休斯顿港口功能", ["单柜查询", "海柜释放监控", "历史与费用取证", "提还柜核验", "预约监控", "船期与产能", "码头效率", "同步与接口验证"], horizontal=True)
    if view != "单柜查询":
        show_release_monitor(is_admin(user),view)
    else:
        show(is_admin(user))
    st.stop()
if module == gpa_page:
    import savannah_gpa
    if not hasattr(savannah_gpa, "previous_workdays"):
        reload(savannah_gpa)
    from savannah_release_monitor import show as show_sav_release
    sav_view = st.radio("萨凡纳港口功能", ["海柜查询", "海柜释放监控"], horizontal=True, key="sav_port_view")
    if sav_view == "海柜释放监控":
        show_sav_release(is_admin(user))
    else:
        savannah_gpa.show(is_admin(user))
    st.stop()
if module == "系统使用情况分析":
    system_usage.show(user, APP_NAME)
    st.stop()

def show_help_center(user, allowed_modules):
    st.title("帮助中心（系统使用指南）")
    from pathlib import Path
    import base64
    architecture = Path(__file__).resolve().parent / "assets" / "tms_architecture_v8.b64"
    if architecture.is_file():
        try:
            image_bytes = base64.b64decode(b"".join(architecture.read_bytes().split()), validate=True)
            st.image(image_bytes, caption="VEVOR TMS 8.0 系统应用功能架构图", use_container_width=True)
            st.download_button("查看或保存高清原图", image_bytes, file_name="tms_architecture_v8.png", mime="image/png")
        except (ValueError, OSError):
            st.warning("架构图暂不可用，请联系管理员。")
    else:
        st.info("架构图资源尚未部署。")
    st.caption(f"{APP_VERSION} · 从分析型系统向应用系统升级 · 操作指南")
    st.info("首次使用：登录 → 展开左侧菜单 → 选择有权限的模块 → 设置筛选条件 → 查看明细或导出（如页面支持）。")
    guides = [
        ("快速入门", None, "左侧菜单按业务分类。不同角色看到的菜单不同。切换页面后请核对国家、区域、供应商及日期筛选条件。不要共享账号或密码。"),
        ("港后运营工作台-美国", "港后运营工作台-美国", "选择美国区域及供应商，查看运营总览和我的待办。点击指标或待办查看货柜明细，优先处理超期及今日到期风险，再处理送仓、还空及信息核实。"),
        ("港后运营工作台-非美国", "港后运营工作台-非美国", "按目的仓国家选择业务范围，查看运营总览及待办，点击指标核实货柜明细。"),
        ("全球国际物流运营总览", "全球国际物流运营总览", "从全球业务总览了解各国家及区域的货柜情况；核对统计范围后再比较数据。"),
        ("港口与铁路到站动态监控中心", "arrival", "选择对应国家的到站监控菜单，设置ETA区间，查看到港/站趋势及船舶航次，提前评估运营压力。"),
        ("智能LFD预警-美国", "港后LFD智能预警管理", "查看超期、今日到期、未来1–3天及缺少LFD四类风险；按区域、拖车商及风险等级筛选，核实ETA、ATA、卸柜、提箱和LFD，导出CSV或复制催办文案发送。"),
        ("智能LFD预警-非美国", "港后LFD智能预警管理-非美国", "操作与美国相同，按目的仓国家汇总。当前统一按美东日期判断风险；需核实当地码头最新LFD。"),
        ("港后拖车商DO分配", "港后拖车商DO分配", "进入DO分配页面，核对排柜单号、区域及供应商，按页面提供的操作完成分配；提交前检查对象是否正确。"),
        ("美国码头拥堵监控", "美国码头拥堵监控", "查看 PNCT 官方闸口公告、历史繁忙程度和 PierTrucker 美国港区周转时间。"),
        ("美国萨凡纳船舶到港计划查询", "萨凡纳船舶到港计划", "查询 GPA 未来 28 天船期，按船名、航次和码头筛选并查看截收时间。"),
        ("美国休斯顿船舶到港计划查询", "休斯顿港口船舶访问计划", "查看 EVP 船期、活跃船舶、泊位与航司截收时间。"),
        ("海柜释放及可提状态监控中心","海柜释放及可提状态监控中心","切换休斯顿港和萨凡纳港，按航司、码头、放行状态及 LFD 筛选。"),
        ("美国休斯顿港口海柜查询", "休斯顿港口海柜查询", "批量检查放行和 LFD，追溯事件、闸口、预约、船期与费用证据。"),
        ("美国萨凡纳港口海柜查询", "萨凡纳港口海柜状态查询", "输入 1–50 个柜号查询 GPA 可提状态，或查看已有缓存。所有用户每小时共享一次港口查询。"),
        ("货柜详细信息查询", "货柜详细信息查询", "通过页面查询条件定位货柜，核对排柜单号及箱号，查看运输节点及时间记录。排柜单号为业务唯一标识。"),
        ("美国港后供应商计划与执行管理", "美国港后供应商计划与执行管理", "维护或导入年度区域分配计划及产能，选择月份区间比较计划占比、实际占比和差额；各区域计划占比合计应为100%。"),
        ("港后供应商绩效管理", "港后供应商绩效管理", "选择统计周期及供应商，查看提柜及时率、送仓准时率、送仓时效、提空及时率和还柜及时率；核对有效样本与无责剔除口径。"),
        ("端到端国际物流时效分析", "端到端国际物流时效分析", "查看区域、月度及季度时效，区分全程含/不含还空、港后送仓及还空时效，避免混用口径。"),
        ("商务与费用结算", "fees", "合同管理按页面维护线路及报价；异常费用审核为辅助判断，必须人工核对合同、事件及凭证，不会自动审批。账期结算仍为规划功能。"),
        ("港后供应商门户", "supplier", "供应商门户提供DO确认、可提状态、预约、运输、POD、还空及异常等菜单框架。当前门户业务接口及供应商数据隔离尚未启用，不应将占位页面视为可提交业务。"),
        ("海外仓门户", "warehouse", "海外仓门户提供接收产能、预约、电子签收、夜间甩柜及异常交付等菜单框架。当前门户业务功能及仓库数据隔离尚未启用。"),
        ("基础主数据管理", "master", "按授权维护国家与区域、港口码头、船司、清关行、海外仓及拖车行。先核对已有记录及别名，避免重复创建。"),
        ("系统管理", "admin", "管理员负责业务数据与KPI导入、用户及角色授权、数据库状态和备份。导入前核对模板、主键和数据范围。Neon数据库请使用其备份或导出功能，应用内SQLite快照不适用。"),
        ("常见问题与数据口径", None, "菜单缺失：联系管理员核对角色权限。数据为空：核对筛选范围和最新导入批次。LFD超期不等于已产生费用；已提柜或后续完成记录不纳入当前LFD风险清单。空白时间表示缺失记录，不代表事件未发生。催办文案需人工发送。遇到异常请提供菜单名称、筛选条件、排柜单号及脱敏截图给系统管理员。"),
    ]
    def visible(key):
        if key is None: return True
        if key == "arrival": return any(m.startswith("港口与铁路到站动态监控中心") for m in allowed_modules)
        if key == "supplier": return any(m.startswith("supplier:") for m in allowed_modules)
        if key == "warehouse": return any(m.startswith("warehouse:") for m in allowed_modules)
        if key == "fees": return bool(set(allowed_modules) & {"拖车行合同管理","拖车行异常费用管理","账期与费用结算管理"})
        if key == "master": return bool(set(allowed_modules) & {"全球国家与业务区域管理","全球港口与码头管理","船司管理","清关行管理","海外仓主数据管理","拖车行主数据管理"})
        if key == "admin": return user.get("role") in ("系统管理员","管理员")
        return key in allowed_modules
    query = st.text_input("搜索使用指南", placeholder="例如：LFD、DO、导入、送仓").strip().casefold()
    entries = [(title,body) for title,key,body in guides if visible(key) and (not query or query in (title+body).casefold())]
    st.caption("当前角色："+str(user.get("role",""))+" · "+str(len(entries))+" 项指南")
    for title,body in entries:
        with st.expander(title, expanded=bool(query) or title=="快速入门"):
            st.write(body)
    if not entries: st.info("没有匹配的指南，请尝试其他关键词。")
    st.download_button("下载当前可见使用指南", "\n\n".join(title+"\n"+body for title,body in entries).encode("utf-8-sig"), file_name="GTMS使用指南.txt", mime="text/plain")

if module == "帮助中心":
    show_help_center(user, allowed_modules)
    st.stop()

if module in supplier_modules:
    show_supplier_page(supplier_modules[module])
    st.stop()

if module in auth.WAREHOUSE_MODULES:
    if not (is_admin(user) or auth.canonical_role(user["role"]) == "海外仓运营人员"):
        st.error("当前账号无权访问海外仓工作台。")
        st.stop()
    selected = auth.WAREHOUSE_MODULES[module]
    st.title(auth.WAREHOUSE_GROUP)
    st.subheader(selected)
    st.caption(auth.WAREHOUSE_PAGES[selected])
    st.info("菜单框架已开放，业务功能及仓库数据隔离尚未启用，当前不读取或修改业务数据。")
    st.stop()

# External supplier accounts must never fall through to internal handlers.
if auth.is_supplier(user):
    st.error("当前账号无权访问内部运营功能。")
    st.stop()

if page == "国际物流服务商KPI数据导入":
    from kpi_import_page import show_monthly_supplier_import
    show_monthly_supplier_import(None, user, import_only=True)
    st.stop()

if page == "全球国家与业务区域管理":
    show_country_regions(user, DB)
    st.stop()

if page == "全球港口与码头管理":
    show_global_ports_terminals(user, DB)
    st.stop()

if page == "拖车行主数据管理":
    show_drayage_master(user, DB)
    st.stop()

if page == "海外仓主数据管理":
    show_warehouses(user, DB)
    st.stop()

if page == "清关行管理":
    show_customs_brokers(user, DB)
    st.stop()

if page == "船司管理":
    show_shipping_lines(user, DB)
    st.stop()

if page == "角色管理":
    manage_roles(user)
    st.stop()

if page == "拖车行合同管理":
    show_contract_rates(user, DB)
    st.stop()

if page in planned_modules:
    st.title(page)
    st.info(planned_modules[page])
    st.caption("当前为菜单占位页面，尚未接入数据库或启用编辑操作。")
    st.stop()

if page == "港前港后拖车供应商管理":
    show_drayage_suppliers(user)
    st.stop()

if page == "定时任务管理中心":
    from task_center import show as show_tasks
    show_tasks(user)
    st.stop()

if page == "数据库连接状态":
    show_database_status(user, DB)
    st.stop()

if page == "港口API账号管理":
    if not is_admin(user):
        st.error("仅系统管理员可访问港口API账号管理。")
        st.stop()
    st.title("港口API账号管理")
    st.caption("集中管理港口接口凭据；业务查询页面自动读取已保存的账号。")
    import houston_evp
    import savannah_gpa
    houston_evp._configure(st, True, settings=True)
    savannah_gpa.show_account_settings(True)
    st.stop()

if page == "数据库备份中心":
    if is_neon():
        st.info("当前使用 Neon PostgreSQL。此页面仅支持 SQLite 快照备份；请使用 Neon 的备份或导出功能。")
    else:
        show_database_backup(user)
    st.stop()

if page == "用户管理":
    manage_users(user)
    st.stop()

if page == "我的账号":
    change_own_password(user)
    st.stop()

# Allow first-time cloud imports before attempting to read the database.
if page == "业务主键质量检查":
    if not is_admin(user):
        st.error("仅管理员可查看数据质量检查。")
        st.stop()
    if not is_neon() and not os.path.exists(DB):
        st.info("尚无业务数据。")
        st.stop()
    raw = read_db("neon" if is_neon() else os.path.getmtime(DB))
    keys = raw["排柜单号"].fillna("").astype(str).str.strip()
    missing = keys.eq("")
    duplicated = keys.ne("") & keys.duplicated(keep=False)
    st.title("🔎 业务主键质量检查")
    st.caption("排柜单号是唯一业务标识；箱号允许重复。检查现有数据库，不修改原始记录。")
    a, b, c, d = st.columns(4)
    a.metric("原始记录行数", f"{len(raw):,}")
    b.metric("唯一有效排柜单号", f"{keys[keys.ne('')].nunique():,}")
    c.metric("排柜单号为空", f"{int(missing.sum()):,}")
    d.metric("涉及重复排柜单号的行数", f"{int(duplicated.sum()):,}")
    bad = raw.loc[missing | duplicated].copy()
    bad.insert(0, "异常类型", ["排柜单号为空" if v else "排柜单号重复"
                              for v in missing.loc[bad.index]])
    if bad.empty:
        st.success("当前数据库的排柜单号完整且唯一。")
    else:
        st.warning("存在业务主键异常。统计看板会按排柜单号只计一次，重复业务保留原始记录供核实。"
                   "同一排柜单号多行信息不一致时，暂按原始记录中最后一行展示，需核对后重新导入。")
        st.dataframe(bad, hide_index=True, use_container_width=True)
        st.download_button("导出异常记录 CSV", bad.to_csv(index=False).encode("utf-8-sig"),
                           file_name="排柜单号异常记录.csv", mime="text/csv", key="key_quality_export")
    box = raw["箱号"].fillna("").astype(str).str.strip()
    repeated_boxes = box.ne("") & box.duplicated(keep=False)
    st.caption(f"重复箱号涉及 {int(repeated_boxes.sum()):,} 行（允许，不作为业务主键异常）。")
    st.stop()

if page == "数据管理":
    if not is_admin(user):
        st.error("权限不足：仅管理员可访问数据管理及上传业务数据。")
        st.stop()
    st.subheader("业务数据管理")
    if is_neon():
        st.info("当前使用 Neon PostgreSQL。导入将替换海柜业务表，请先备份。")
    else:
        st.warning("当前使用 SQLite：Streamlit Cloud 实例本地文件不保证持久保存，重启或重新部署后可能丢失。请定期从「系统数据备份」下载备份。")
    if not is_neon() and not os.path.exists(DB):
        st.info("尚未导入业务数据。请先上传源文件。")
    else:
        with db_connect(DB) as conn:
            has_containers = conn.execute(
                ("SELECT 1 FROM information_schema.tables WHERE table_schema=\'public\' AND table_name=\'containers\'" if is_neon() else "SELECT 1 FROM sqlite_master WHERE type=\'table\' AND name=\'containers\'")
            ).fetchone()
            history = import_data.recent_imports(conn)
            if history:
                st.write("最近成功导入时间（美东）", history[0]["导入时间（美东）"])
                with st.expander("最近 20 次业务数据导入记录"):
                    st.dataframe(history, hide_index=True, use_container_width=True)
            else:
                st.caption("暂无成功导入时间记录，下次成功导入后开始显示。")
            if has_containers:
                st.metric("当前数据库记录数", conn.execute("SELECT COUNT(*) FROM containers").fetchone()[0])
            else:
                st.info("尚未导入业务数据。请先上传源文件。")
    uploaded = st.file_uploader("上传 HTML 表格导出格式的 .xls / .html 文件", type=["xls", "html", "htm"])
    if uploaded is not None and st.button("确认导入并替换当前数据库", type="primary"):
        with tempfile.NamedTemporaryFile(suffix=".xls", delete=False) as tmp:
            tmp.write(uploaded.getbuffer())
            path = tmp.name
        try:
            with st.spinner("正在导入并校验数据..."):
                load(path)
                read_db.clear()
            st.success("导入成功，报表已可使用。请在左侧切换到运营总览。")
            st.rerun()
        except Exception as exc:
            st.error(f"导入失败，原有数据库未被替换：{exc}")
        finally:
            os.unlink(path)
    st.stop()

CAPACITY_PAGE = "美国港后供应商计划与执行管理"
if page == CAPACITY_PAGE:
    with db_connect(DB) as conn:
        has_containers = conn.execute(
            ("SELECT 1 FROM information_schema.tables WHERE table_schema=\'public\' AND table_name=\'containers\'" if is_neon() else "SELECT 1 FROM sqlite_master WHERE type=\'table\' AND name=\'containers\'")
        ).fetchone()
    if has_containers:
        data = read_db("neon" if is_neon() else os.path.getmtime(DB))
        us_containers = data.loc[data["目的仓国家"].map(is_us_country)].copy()
        us_containers["区域"] = us_containers["目的仓物流区域"].fillna("").map(region)
    else:
        us_containers = pd.DataFrame(columns=["排柜单号", "区域", "港后拖车行"])
    if not hasattr(monthly_capacity, "show_warehouse_capacity"):
        reload(monthly_capacity)
    monthly_capacity.show_warehouse_capacity(DB, user, us_containers)
    st.stop()

if not is_neon():
    has_containers = False
    if os.path.exists(DB):
        with db_connect(DB) as conn:
            has_containers = conn.execute(
                ("SELECT 1 FROM information_schema.tables WHERE table_schema=\'public\' AND table_name=\'containers\'" if is_neon() else "SELECT 1 FROM sqlite_master WHERE type=\'table\' AND name=\'containers\'")
            ).fetchone()
    if not has_containers:
        st.warning("当前 SQLite 尚无业务数据库。请管理员进入「业务数据导入管理」上传原始业务数据。")
        st.stop()

df = read_db("neon" if is_neon() else os.path.getmtime(DB))
# All reporting uses 排柜单号 as the business key; 箱号 is allowed to repeat.
order_keys = df["排柜单号"].fillna("").astype(str).str.strip()
valid_orders = order_keys.ne("")
duplicate_orders = valid_orders & order_keys.duplicated(keep=False)
if (~valid_orders).any() or duplicate_orders.any():
    st.warning(f"业务主键质量提示：排柜单号为空 {int((~valid_orders).sum()):,} 行，"
               f"重复排柜单号涉及 {int(duplicate_orders.sum()):,} 行。"
               "统计按排柜单号去重；空主键记录不计入业务量。管理员可在「业务主键质量检查」查看明细。")
df = df.loc[valid_orders].copy()
df["排柜单号"] = order_keys.loc[df.index]
df = df.drop_duplicates(subset=["排柜单号"], keep="last").copy()
if page == "端到端国际物流时效分析":
    import transit_time
    from importlib import reload as reload_transit_module
    if getattr(transit_time, "TRANSIT_SCHEMA_VERSION", None) != "2026.12.13-diagnosis-7":
        reload_transit_module(transit_time)
    transit_time.show_transit_time(df, region, is_us_country, include_return=True)
    st.stop()
if page == "全球国际物流运营总览":
    from global_logistics_overview import show_global_logistics
    show_global_logistics(df)
    st.stop()
df["区域"] = df["目的仓物流区域"].fillna("").map(region)
for col in ["ETA日期", "ATA日期", "LFD", "进口实际提箱时间", "实际送仓时间", "实际还柜日期"]:
    df[col + "_dt"] = pd.to_datetime(df[col], errors="coerce", format="mixed")
if "目的港预计卸柜时间" not in df.columns:
    st.warning("当前数据库尚未保存目的港预计卸柜时间，请重新导入完整源表以启用 ETA 缺失补充。")
    df["目的港预计卸柜时间"] = ""
if "ETA（计算）" not in df and "ETA(计算)" not in df:
    st.warning("数据库尚未保存ETA（计算），请重新上传完整源表启用第三级日期兜底。")
df["统计日期_dt"] = df["ETA日期_dt"].fillna(pd.to_datetime(df["目的港预计卸柜时间"], errors="coerce", format="mixed")).fillna(pd.to_datetime(df.get("ETA（计算）", df.get("ETA(计算)", pd.Series("", index=df.index))), errors="coerce", format="mixed"))
# Container detail is a global historical lookup, independent of report filters.
if page == "货柜详情":
    q = df.copy()
    non_us = ~q["目的仓国家"].map(is_us_country)
    q.loc[non_us, "区域"] = (q.loc[non_us, "目的仓国家"].fillna("").astype(str).str.strip().replace("", "国家未填写")
        + " / " + q.loc[non_us, "目的仓物流区域"].fillna("区域未填写").astype(str))
    today = pd.Timestamp(date.today())
    lfd, pickup = q["LFD_dt"], q["进口实际提箱时间_dt"]
    q["风险"] = "正常/待核实"
    q.loc[lfd.isna(), "风险"] = "缺少LFD"
    q.loc[lfd.notna() & pickup.isna() & (lfd < today), "风险"] = "LFD已过/提箱待核实"
    q.loc[lfd.notna() & pickup.isna() & (lfd >= today) & (lfd < today + pd.Timedelta(days=3)), "风险"] = "LFD 3天内"
    q.loc[lfd.notna() & pickup.notna() & (pickup.dt.normalize() > lfd.dt.normalize()), "风险"] = "提箱晚于LFD"
    q.loc[lfd.notna() & pickup.notna() & (pickup.dt.normalize() <= lfd.dt.normalize()), "风险"] = "已按LFD提箱"
    q["柜号显示"] = q["箱号"].replace("", pd.NA).fillna(q["排柜单号"])
    
    if module == "货柜详细信息查询":
        import container_detail
        if getattr(container_detail, "DETAIL_SCHEMA_VERSION", 0) != 6:
            reload(container_detail)
        container_detail.show_container_detail(q, context=module, unified=True)
        st.stop()
    detail_all = q
if page in ("🧠 智能运营中心｜LFD预警与催办", "🧠 智能运营中心｜LFD预警与催办-非美国"):
    import intelligent_operations
    if getattr(intelligent_operations, "LFD_SCHEMA_VERSION", None) != 3:
        from importlib import reload as reload_lfd
        reload_lfd(intelligent_operations)
    non_us_lfd = module == "港后LFD智能预警管理-非美国"
    us_lfd_mask = df["目的仓国家"].map(is_us_country)
    intelligent_operations.show_intelligent_lfd(df.loc[~us_lfd_mask if non_us_lfd else us_lfd_mask].copy(), non_us=non_us_lfd)
    st.stop()
if page == "运营总览" and module == "港后运营工作台-美国":
    workbench_actual = capacity_execution(DB, df.loc[df["目的仓国家"].map(is_us_country)])
if page == "港后供应商KPI考核":
    show_monthly_supplier_entry(df, user)
    st.stop()
# Shared sidebar filters for operational reports. Always use post-port supplier field.
# The date range is inclusive; missing/invalid ETA is excluded only when a range is enabled.
from contextlib import nullcontext
arrival_monitor = page in ARRIVAL_PAGES
workbench_filter = module in ("港后运营工作台-美国", "港后运营工作台-非美国")
if page == "港后拖车商DO分配":
    st.title("港后拖车商DO分配")
do_filter = st.expander("筛选条件", expanded=False) if page == "港后拖车商DO分配" else None
with (nullcontext() if (arrival_monitor or workbench_filter) else do_filter if do_filter is not None else st.expander("筛选条件 · 运营数据", expanded=False)):
    # Keep a global option, but default to all US destinations.
    us_mask = df["目的仓国家"].map(is_us_country)
    country_names = df["目的仓国家"].fillna("").astype(str).str.strip()
    global_regions = sorted(set(df["区域"].dropna().tolist()))
    # Non-US areas retain their country so different countries are not conflated.
    df["运营区域选项"] = df["区域"]
    non_us = ~us_mask
    df.loc[non_us, "运营区域选项"] = (
        country_names.loc[non_us].replace("", "国家未填写")
        + " / " + df.loc[non_us, "目的仓物流区域"].fillna("区域未填写").astype(str)
    )
    ca_mask = country_names.str.casefold().isin(CANADA_COUNTRIES)
    country_scope = ARRIVAL_PAGES.get(page,"US")
    country_mask = country_names.str.casefold().isin(COUNTRY_ALIASES[country_scope])
    country_all = COUNTRY_LABELS[country_scope]+"所有区域"
    region_options = ["美国所有区域", "全球所有区域"] + sorted(
        set(df["运营区域选项"].dropna().tolist()) - {"美国所有区域", "全球所有区域"}
    )
    if country_scope == "EU":
        names = country_names.str.casefold().map(EU_ALIAS_TO_COUNTRY)
        choices = ["全部国家"] + sorted(names.loc[country_mask].dropna().unique())
        selected_country = "全部国家" if arrival_monitor else st.selectbox("目的仓国家", choices, key="arrival_eu_country")
        if selected_country != "全部国家":
            country_mask &= names.eq(selected_country)
    if module == "港后运营工作台-美国":
        region_options = ["美国所有区域"] + sorted(set(df.loc[us_mask,"运营区域选项"].dropna()) - {"美国所有区域"})
    elif module == "港后运营工作台-非美国":
        region_options = ["非美国所有国家"] + sorted(set(country_names.loc[~us_mask].replace("", "国家未填写")) - {"非美国所有国家"})
    elif page in ARRIVAL_PAGES:
        region_options = [country_all] + sorted(set(df.loc[country_mask, "运营区域选项"].dropna()) - {country_all})
    region_key = "gtms_filter_non_us_country" if module == "港后运营工作台-非美国" else "gtms_filter_region"
    if st.session_state.get(region_key) not in region_options:
        st.session_state[region_key] = region_options[0]
    selected_region = country_all if arrival_monitor else region_options[0] if workbench_filter else st.selectbox("目的仓国家" if module == "港后运营工作台-非美国" else "运营区域", region_options, key=region_key)
    if module == "港后运营工作台-非美国":
        scope = df.loc[~us_mask & (True if selected_region == "非美国所有国家" else country_names.replace("", "国家未填写").eq(selected_region))]
    elif module == "港后运营工作台-美国":
        scope = df.loc[us_mask & (True if selected_region == "美国所有区域" else df["运营区域选项"].eq(selected_region))]
    elif page in ARRIVAL_PAGES and selected_region == country_all:
        scope = df.loc[country_mask]
    elif selected_region == "美国所有区域":
        scope = df.loc[us_mask]
    elif selected_region == "加拿大所有区域":
        scope = df.loc[ca_mask]
    elif selected_region == "全球所有区域":
        scope = df
    else:
        scope = df.loc[df["运营区域选项"].eq(selected_region) & (country_mask if page in ARRIVAL_PAGES else True)]
    supplier_options = sorted(
        v for v in scope["港后拖车行"].fillna("").astype(str).str.strip().unique()
        if v and v.casefold() not in ("nan", "none", "null")
    )
    supplier_choices = ["美国所有拖车商" if selected_region == "美国所有区域" else "全部拖车商"] + supplier_options
    supplier_key = "gtms_filter_non_us_supplier" if module == "港后运营工作台-非美国" else "gtms_filter_supplier"
    if st.session_state.get(supplier_key) not in supplier_choices:
        st.session_state[supplier_key] = supplier_choices[0]
    selected_supplier = supplier_choices[0] if (arrival_monitor or workbench_filter) else st.selectbox("港后拖车商", supplier_choices, key=supplier_key)
    if module in ("港后运营工作台-美国", "港后运营工作台-非美国"):
        non_us_workbench = module.endswith("非美国")
        today_filter = date.today()
        eta_prefix = "gtms_non_us_workbench" if non_us_workbench else "gtms_us_workbench"
        default_range = ((today_filter.replace(day=1) - timedelta(days=1)).replace(day=1), (pd.Timestamp(today_filter) + pd.offsets.MonthEnd(0)).date())
        eta_enabled = True
        eta_range = default_range
    else:
        eta_enabled = True if arrival_monitor else st.checkbox("启用 ETA 范围筛选", value=True, key="gtms_filter_eta_enabled")
        eta_range = None
        if eta_enabled:
            today_filter = date.today()
            if page in ARRIVAL_PAGES:
                default_eta_range = default_arrival_eta_range(today_filter)
                eta_range_key = "gtms_arrival_eta_range_"+country_scope.lower()
            else:
                default_eta_range = (today_filter - timedelta(days=14), today_filter + timedelta(days=14))
                eta_range_key = "gtms_filter_eta_range"
            eta_range = default_eta_range if arrival_monitor else st.date_input("ETA范围（含起止日）", value=default_eta_range, key=eta_range_key)

if module in ("港后运营工作台-美国", "港后运营工作台-非美国"):
    overview_names = [None] + (sorted(scope["目的仓国家"].fillna("").astype(str).str.strip().replace("", "国家未填写").unique().tolist()) if non_us_workbench else ["新泽西 NJ", "萨凡纳 SAV", "洛杉矶 LA/LB", "休斯顿 HOU", "芝加哥 CHI", "亚特兰大 ATL"])
    nav_col, date_col = st.columns([7, 3], vertical_alignment="center")
    with nav_col:
        if page == "运营总览":
            overview_selected = st.radio("目的仓国家" if non_us_workbench else "运营区域视图", overview_names,
                format_func=lambda name: name or ("非美国总览" if non_us_workbench else "全美总览"),
                horizontal=True, label_visibility="collapsed", key="gtms_overview_country_v2" if non_us_workbench else "gtms_overview_region_v2")
            overview_region_index = overview_names.index(overview_selected)
    with date_col:
        eta_label_col, eta_input_col = st.columns([1, 3], vertical_alignment="center")
        eta_label_col.markdown("**ETA日期区间**")
        eta_range = eta_input_col.date_input("ETA日期区间", value=default_range,
                                  format="YYYY/MM/DD", key=eta_prefix+"_eta_month_v4_"+today_filter.strftime("%Y_%m"),
                                  label_visibility="collapsed")
if module in ("港后运营工作台-美国", "港后运营工作台-非美国"):
    import operations_cockpit
    if page in operations_cockpit.VIEWS:
        cockpit_scope = scope.copy()
        if selected_supplier not in ("美国所有拖车商", "全部拖车商"):
            cockpit_scope = cockpit_scope.loc[cockpit_scope["港后拖车行"].fillna("").astype(str).str.strip().eq(selected_supplier)]
        if eta_range is None or len(eta_range) != 2:
            st.info("请选择完整的 ETA 起止日期。")
            st.stop()
        cockpit_scope = cockpit_scope.loc[cockpit_scope["ETA日期_dt"].dt.date.between(*eta_range)].copy()
        operations_cockpit.show(cockpit_scope, page, module)
        st.stop()

if page == "货柜详情":
    # Standalone detail defaults to all countries; workbench entries retain their geographic scope.
    default_rows = detail_all.loc[detail_all.index.isin(scope.index)].copy() if module in ("港后运营工作台-美国", "港后运营工作台-非美国") else detail_all.copy()
    if selected_supplier not in ("美国所有拖车商", "全部拖车商"):
        default_rows = default_rows.loc[default_rows["港后拖车行"].fillna("").astype(str).str.strip().eq(selected_supplier)]
    period_label = "全部日期"
    if eta_enabled:
        if eta_range is None or len(eta_range) != 2:
            default_rows = default_rows.iloc[0:0]
            period_label = "请选择完整ETA日期范围"
        else:
            default_rows = default_rows.loc[default_rows["ETA日期_dt" if workbench_filter else "统计日期_dt"].dt.date.between(*eta_range)]
            period_label = f"{eta_range[0]:%Y/%m/%d} – {eta_range[1]:%Y/%m/%d}"
    import container_detail
    if getattr(container_detail, "DETAIL_SCHEMA_VERSION", 0) != 6:
        reload(container_detail)
    container_detail.show_container_detail(detail_all, default_rows=default_rows, period_label=period_label, context=module)
    st.stop()

# Apply geographic scope first, then supplier and inclusive ETA.
df = scope.copy()
if selected_supplier not in ("美国所有拖车商", "全部拖车商"):
    df = df[df["港后拖车行"].fillna("").astype(str).str.strip().eq(selected_supplier)].copy()
if page in ARRIVAL_PAGES:
    import inspect
    try:
        if not {"AU","MX","EU"}.issubset(getattr(arrival_workbench,"COUNTRY_NODES",{})):
            reload(arrival_workbench)
        supported = getattr(arrival_workbench,"COUNTRY_NODES",{"US":None,"CA":None})
        if country_scope not in supported:
            st.warning("国家监控模块尚未加载最新代码，请刷新页面后重试。")
        elif "country" in inspect.signature(arrival_workbench.show_arrival_workbench).parameters:
            arrival_workbench.show_arrival_workbench(df, eta_range=eta_range, eta_enabled=eta_enabled, country=country_scope)
        elif country_scope == "US":
            arrival_workbench.show_arrival_workbench(df, eta_range=eta_range, eta_enabled=eta_enabled)
        else:
            st.warning("国家监控模块尚未加载最新代码，请刷新页面后重试。")
    except ImportError:
        st.error("监控模块加载失败，请查看应用日志。其他功能不受此页面影响。")
    st.stop()

if eta_enabled:
    if eta_range is not None and len(eta_range) == 2:
        start_eta, end_eta = eta_range
        eta_field = "ETA日期_dt" if workbench_filter else "统计日期_dt"
        df = df[df[eta_field].dt.date.between(start_eta, end_eta)].copy()
    else:
        st.info("请选择完整的 ETA 起止日期。")
        st.stop()
if workbench_filter and eta_enabled:
    st.caption(f"当前记录：{len(df):,} 柜 · ETA日期：{start_eta:%Y/%m/%d} — {end_eta:%Y/%m/%d}（按排柜单号去重）")
else:
    st.caption(f"当前记录：{len(df):,} 柜")

if page == "港后拖车商DO分配":
    show_do_assignment(user, DB, df, filter_container=do_filter)
    st.stop()


if page == "全球港后运营总览":
    show_global_overview(df)
    st.stop()

# Existing US operations pages must not include newly imported non-US records.
if module == "港后运营工作台-非美国":
    df = df.loc[~df["目的仓国家"].map(is_us_country)].copy()
    df["区域"] = df["运营区域选项"]
else:
    df = df[df["目的仓国家"].map(is_us_country)].copy()

# Report on US post-port records with the explicit sidebar filters applied.
q = df.copy()

today = pd.Timestamp(date.today())
lfd, pickup = q["LFD_dt"], q["进口实际提箱时间_dt"]
q["风险"] = "正常/待核实"
q.loc[lfd.isna(), "风险"] = "缺少LFD"
q.loc[lfd.notna() & pickup.isna() & (lfd < today), "风险"] = "LFD已过/提箱待核实"
q.loc[lfd.notna() & pickup.isna() & (lfd >= today) & (lfd < today + pd.Timedelta(days=3)), "风险"] = "LFD 3天内"
q.loc[lfd.notna() & pickup.notna() & (pickup.dt.normalize() > lfd.dt.normalize()), "风险"] = "提箱晚于LFD"
q.loc[lfd.notna() & pickup.notna() & (pickup.dt.normalize() <= lfd.dt.normalize()), "风险"] = "已按LFD提箱"
q["柜号显示"] = q["箱号"].replace("", pd.NA).fillna(q["排柜单号"])

if page == "🧠 智能运营中心｜LFD预警与催办":
    show_intelligent_lfd(df)
elif page == "🧠 智能运营中心｜AI异常费用审核":
    show_ai_fee_review(df)
elif page == "全美港后供应商总览":
    if module == "港后运营工作台-非美国":
        import supplier_overview
        reload(supplier_overview)
        supplier_overview.show_supplier_overview(df, grid, non_us=True)
    else:
        show_supplier_overview(df, grid)
elif page == "运营总览":
    names = overview_names
    for i, name in enumerate(names):
        if i != overview_region_index:
            continue
        with st.container(key="compact_workbench"):
            if name is None:
                z = q
            elif non_us_workbench:
                z = q[q["目的仓国家"].fillna("").astype(str).str.strip().replace("", "国家未填写").eq(name)]
            else:
                z = q[q["区域"].eq(name)]
            st.subheader(name or ("非美国港后运营总览" if non_us_workbench else "美国港后运营总览"))
            code = next((code for code, label in CAPACITY_REGIONS.items() if label == name), None)
            if code and not non_us_workbench:
                with st.expander("本月供应商计划与执行", expanded=False):
                    show_workbench_capacity(DB, today.strftime("%Y-%m"), code, workbench_actual)
            arrived = z["ATA日期_dt"].dt.normalize().le(today)
            discharged = pd.to_datetime(z["目的港/站卸柜日期"], errors="coerce", format="mixed").dt.normalize().le(today)
            picked = z["进口实际提箱时间_dt"].notna()
            delivered = z["实际送仓时间_dt"].notna()
            returned = z["实际还柜日期_dt"].notna()
            metric_masks = [
                ("货柜记录", pd.Series(True, index=z.index)),
                ("已到港/站", arrived),
                ("已卸柜", discharged),
                ("LFD已过待核实", z["风险"].eq("LFD已过/提箱待核实")),
                ("已提柜", picked),
                ("已送仓", delivered),
                ("已还空", returned),
                ("LFD三天内", z["风险"].eq("LFD 3天内")),
                ("到港/站未记录提柜", arrived & ~picked),
            ]
            import non_us_clearance
            # Streamlit may keep an older clearance module in sys.modules after a deployment.
            if getattr(non_us_clearance, "CLEARANCE_SCHEMA_VERSION", None) != 4:
                try:
                    reload(non_us_clearance)
                except (ImportError, OSError, SyntaxError):
                    pass
            if getattr(non_us_clearance, "CLEARANCE_SCHEMA_VERSION", None) == 4:
                masks, missing_clearance = non_us_clearance.clearance_masks(z, discharged, non_us=non_us_workbench)
            else:
                st.warning("清关状态模块尚未更新，请稍后刷新，或通过 Manage app → Reboot app 重启服务。")
                masks, missing_clearance = (None, None), []
            metric_masks.extend(zip(("查验待放行", "卸柜待清关"), masks))
            selected_metric_key = f"overview_selected_metric_{module}_{i}"
            st.markdown("#### 01 · 港后运营总览")
            st.caption("颜色说明：🔴 超期/紧急风险 · 🟠 预警/待核实 · 🔵 正常运营/今日执行 · 🟢 已完成节点 · 灰色 无待办或无记录")
            metric_order = [0, 1, 2, 9, 10, 4, 5, 6, 3, 7, 8]
            if missing_clearance:
                st.warning("部分状态待补数据。请核对台账表头并重新导入：" + "、".join(missing_clearance))
            def render_overview_cards(indices):
                for col, metric_idx in zip(st.columns(len(indices)), indices):
                    label, mask = metric_masks[metric_idx]
                    if mask is None:
                        col.button(label + "\n\n待补数据", disabled=True, key=f"missing_{i}_{metric_idx}", use_container_width=True)
                        continue
                    count = int(mask.sum())
                    tone = {9: "critical", 10: "warning", 3: "critical", 7: "warning", 8: "warning", 4: "success", 5: "success", 6: "success"}.get(metric_idx, "normal")
                    with col:
                        if st.button(f"{label}\n\n**{count:,}**", key=f"overview_metric_{i}_{metric_idx}_{tone}",
                                     help=f"点击查看「{label}」的 {count:,} 条货柜记录",
                                     disabled=count == 0, use_container_width=True):
                            st.session_state[f"overview_todo_selected_{module}_{i}"] = None
                            st.session_state[selected_metric_key] = (
                                None if st.session_state.get(selected_metric_key) == metric_idx else metric_idx
                            )
            st.markdown("""
            <style>
            .st-key-port_metric_row [data-testid="stHorizontalBlock"] {
                flex-wrap: nowrap !important;
                overflow-x: auto;
                gap: 8px !important;
                padding-bottom: 4px;
            }
            .st-key-port_metric_row [data-testid="stHorizontalBlock"] > div {
                flex: 1 0 126px !important;
                min-width: 126px !important;
            }
            </style>
            """, unsafe_allow_html=True)
            with st.container(key="port_metric_row"):
                render_overview_cards(metric_order)
            selected_metric = st.session_state.get(selected_metric_key)
            if selected_metric is not None and 0 <= selected_metric < len(metric_masks) and metric_masks[selected_metric][1] is not None:
                detail_label, detail_mask = metric_masks[selected_metric]
                detail_rows = z.loc[detail_mask].copy()
                def render_metric_detail():
                    header_col, close_col = st.columns([5, 1])
                    unit = "条" if selected_metric in (9, 10) else "柜"
                    header_col.markdown(f"#### 📋 {detail_label} · {len(detail_rows):,} {unit}")
                    if close_col.button("收起明细", key=f"overview_metric_close_{i}"):
                        st.session_state[selected_metric_key] = None
                        st.rerun()
                    st.caption("明细受当前区域、拖车商及 ETA 范围筛选影响；缺少提柜记录不代表确认未提柜。")
                    if selected_metric in (9, 10):
                        if selected_metric == 9:
                            st.caption(f"共 {len(detail_rows)} 条排柜记录，涉及 {detail_rows['箱号'].nunique()} 个不同箱号。统计口径：进口查验类型非空，且进口查验完成日期、清关完成日期、DO发送日期中至少一项为空。")
                        else:
                            st.caption(f"共 {len(detail_rows)} 条排柜记录，涉及 {detail_rows['箱号'].nunique()} 个不同箱号。排除无箱号和已送仓记录。等待天数自卸柜日起算，查验等待天数自查验开始日起算。")
                        st.dataframe(non_us_clearance.clearance_detail(detail_rows, today, selected_metric == 9, non_us=non_us_workbench), hide_index=True, use_container_width=True, height=340)
                    else:
                        grid(detail_rows, key=f"metric_detail_{i}_{selected_metric}", height=280)
                with st.container(border=True, key=f"overview_inline_detail_{i}_render_metric_detail"):
                    render_metric_detail()
            st.markdown("#### 02 · 我的待办")
            import operations_cockpit
            from datetime import datetime
            from zoneinfo import ZoneInfo
            todo_today = pd.Timestamp(datetime.now(ZoneInfo("America/New_York")).date())
            todo = operations_cockpit.calculate(z, todo_today)
            todo_fields = operations_cockpit.RISKS
            todo_total = int(todo[todo_fields].any(axis=1).sum())
            st.caption(f"全部运营待办 · {todo_total:,} 柜（按台账记录去重）｜按当前国家/区域、拖车商及 ETA 筛选；暂未按个人责任人分配。")
            todo_groups = [
                ("紧急处理", ["LFD已超期", "LFD今日到期", "送仓超期", "还空超期"]),
                ("今日执行", ["今日应送未送", "今日应还未还", "可提未约仓"]),
                ("风险与信息核实", ["LFD未来3天", "缺少LFD", "卸柜待反馈"]),
            ]
            todo_key = f"overview_todo_selected_{module}_{i}"
            for group_idx, (col, (group_label, fields)) in enumerate(zip(st.columns(3), todo_groups)):
                with col:
                    with st.container(border=True, key=f"overview_todo_group_{i}_{group_idx}_{['urgent', 'execution', 'review'][group_idx]}"):
                        st.markdown(f"##### {group_label}")
                        for field_idx, field in enumerate(fields):
                            count = int(todo[field].sum())
                            tone = "critical" if group_idx == 0 else ("warning" if group_idx == 2 or field == "可提未约仓" else "execution")
                            if st.button(f"{field}  ·  **{count:,}**  ›", key=f"overview_todo_row_{i}_{group_idx}_{field_idx}_{tone}", use_container_width=True, disabled=count == 0):
                                st.session_state[selected_metric_key] = None
                                st.session_state[todo_key] = None if st.session_state.get(todo_key) == field else field
                                st.rerun()
            if st.button("查看全部待办", key=f"overview_todo_all_{i}", disabled=todo_total == 0):
                st.session_state[selected_metric_key] = None
                st.session_state[todo_key] = None if st.session_state.get(todo_key) == "全部待办" else "全部待办"
                st.rerun()
            todo_choice = st.session_state.get(todo_key)
            if todo_choice in ["全部待办"] + todo_fields:
                todo_mask = todo[todo_fields].any(axis=1) if todo_choice == "全部待办" else todo[todo_choice]
                def render_todo_detail():
                    todo_header, todo_close = st.columns([5, 1])
                    todo_header.markdown(f"##### {todo_choice} · {int(todo_mask.sum()):,} 柜")
                    if todo_close.button("收起待办明细", key=f"overview_todo_close_{i}"):
                        st.session_state[todo_key] = None
                        st.rerun()
                    todo_rows = todo.loc[todo_mask].copy()
                    if todo_choice == "LFD已超期":
                        todo_rows["超期天数"] = (todo_today - pd.to_datetime(todo_rows["LFD"], errors="coerce", format="mixed").dt.normalize()).dt.days
                        supplier_summary = (todo_rows.groupby("供应商", dropna=False)
                            .agg(超期柜量=("LFD已超期", "size"), 最大超期天数=("超期天数", "max"))
                            .reset_index().rename(columns={"供应商": "港后供应商"})
                            .sort_values(["超期柜量", "最大超期天数", "港后供应商"], ascending=[False, False, True]))
                        st.markdown("##### 按港后供应商汇总")
                        st.dataframe(supplier_summary, hide_index=True, use_container_width=True, height= min(180, 38 + 35 * len(supplier_summary)))
                        supplier_options = supplier_summary["港后供应商"].tolist()
                        supplier_choice = st.selectbox("查看港后供应商超期货柜", ["全部供应商"] + supplier_options, key=f"overview_todo_lfd_supplier_{i}")
                        if supplier_choice != "全部供应商":
                            todo_rows = todo_rows.loc[todo_rows["供应商"].eq(supplier_choice)]
                        todo_rows = todo_rows.sort_values(["供应商", "超期天数"], ascending=[True, False])
                        st.caption(f"当前明细 {len(todo_rows):,} 柜；LFD已过且缺少实际提柜记录，需核实。")
                    elif todo_choice == "LFD今日到期":
                        supplier_summary = (todo_rows.groupby("供应商", dropna=False)
                            .size().reset_index(name="今日到期柜量")
                            .rename(columns={"供应商": "港后供应商"})
                            .sort_values(["今日到期柜量", "港后供应商"], ascending=[False, True]))
                        st.markdown("##### 按港后供应商汇总")
                        st.dataframe(supplier_summary, hide_index=True, use_container_width=True, height= min(180, 38 + 35 * len(supplier_summary)))
                        supplier_options = supplier_summary["港后供应商"].tolist()
                        supplier_choice = st.selectbox("查看港后供应商今日到期货柜", ["全部供应商"] + supplier_options, key=f"overview_todo_lfd_today_supplier_{i}")
                        if supplier_choice != "全部供应商":
                            todo_rows = todo_rows.loc[todo_rows["供应商"].eq(supplier_choice)]
                        todo_rows = todo_rows.sort_values("供应商")
                        st.caption(f"当前明细 {len(todo_rows):,} 柜；LFD今日到期且缺少实际提柜记录，需核实。")
                    elif todo_choice in ["LFD未来3天", "缺少LFD"]:
                        count_label = "未来3天到期柜量" if todo_choice == "LFD未来3天" else "缺少LFD柜量"
                        supplier_summary = (todo_rows.groupby("供应商", dropna=False)
                            .size().reset_index(name=count_label)
                            .rename(columns={"供应商": "港后供应商"})
                            .sort_values([count_label, "港后供应商"], ascending=[False, True]))
                        st.markdown("##### 按港后供应商汇总")
                        st.dataframe(supplier_summary, hide_index=True, use_container_width=True, height= min(180, 38 + 35 * len(supplier_summary)))
                        supplier_choice = st.selectbox("查看港后供应商货柜明细", ["全部供应商"] + supplier_summary["港后供应商"].tolist(), key=f"overview_todo_lfd_other_{i}_{todo_choice}")
                        if supplier_choice != "全部供应商":
                            todo_rows = todo_rows.loc[todo_rows["供应商"].eq(supplier_choice)]
                        todo_rows["_lfd_sort"] = pd.to_datetime(todo_rows["LFD"], errors="coerce", format="mixed")
                        todo_rows = todo_rows.sort_values(["供应商", "_lfd_sort"], na_position="last")
                        st.caption(f"当前明细 {len(todo_rows):,} 柜；缺少节点记录需核实。")
                    elif todo_choice in ["今日应送未送", "今日应还未还", "可提未约仓"]:
                        count_label = todo_choice + "柜量"
                        supplier_summary = (todo_rows.groupby("供应商", dropna=False)
                            .size().reset_index(name=count_label)
                            .rename(columns={"供应商": "港后供应商"})
                            .sort_values([count_label, "港后供应商"], ascending=[False, True]))
                        st.markdown("##### 按港后供应商汇总")
                        st.dataframe(supplier_summary, hide_index=True, use_container_width=True, height= min(180, 38 + 35 * len(supplier_summary)))
                        supplier_choice = st.selectbox("查看港后供应商货柜明细", ["全部供应商"] + supplier_summary["港后供应商"].tolist(), key=f"overview_todo_execution_supplier_{i}_{todo_choice}")
                        if supplier_choice != "全部供应商":
                            todo_rows = todo_rows.loc[todo_rows["供应商"].eq(supplier_choice)]
                        todo_rows = todo_rows.sort_values("供应商", kind="stable")
                        st.caption(f"当前明细 {len(todo_rows):,} 柜；缺少节点记录需核实。")
                    elif todo_choice in ["送仓超期", "还空超期"]:
                        due_col = "预约日期" if todo_choice == "送仓超期" else "还空计划日期"
                        todo_rows["超期天数"] = (todo_today - todo_rows[due_col]).dt.days
                        warehouse_summary = (todo_rows.groupby("仓库", dropna=False)
                            .agg(超期柜量=("超期天数", "size"), 最大超期天数=("超期天数", "max"))
                            .reset_index().rename(columns={"仓库": "海外仓"})
                            .sort_values(["超期柜量", "最大超期天数", "海外仓"], ascending=[False, False, True]))
                        st.markdown("##### 按海外仓汇总")
                        st.dataframe(warehouse_summary, hide_index=True, use_container_width=True, height=min(180, 38 + 35 * len(warehouse_summary)))
                        warehouse_choice = st.selectbox("查看海外仓超期货柜", ["全部海外仓"] + warehouse_summary["海外仓"].tolist(), key=f"overview_todo_wh_{i}_{due_col}")
                        if warehouse_choice != "全部海外仓":
                            todo_rows = todo_rows.loc[todo_rows["仓库"].eq(warehouse_choice)]
                        todo_rows = todo_rows.sort_values(["仓库", "超期天数"], ascending=[True, False])
                        st.caption(f"当前明细 {len(todo_rows):,} 柜；按台账计划日期判断超期，缺少实际节点记录需核实。")
                    operations_cockpit.details(todo_rows, f"overview_todo_export_{i}", height=280)
                with st.container(border=True, key=f"overview_inline_detail_{i}_render_todo_detail"):
                    render_todo_detail()
            st.caption("各类待办可能重叠；缺少节点记录需核实。")
            backlog = delivery_backlog(scope, name, non_us_workbench)
            place = name or ("非美国全部国家" if non_us_workbench else "全美")
            st.markdown(f"#### 03 · 已到港未送仓货柜 · {place} · {len(backlog):,} 柜")
            if backlog.empty:
                st.info("当前区域没有已到港未送仓的货柜。")
            else:
                in_transit = int(backlog["进口实际提箱时间_dt"].notna().sum())
                st.caption(f"暂无提柜记录 {len(backlog)-in_transit:,} 柜 ｜ 已提未送仓 {in_transit:,} 柜 ｜ 含跨月记录，不受上方 ETA 日期限制，按实际到港时间从早到晚排列。")
                fields = ["箱号", "送柜进度", "ATA日期", "LFD", "进口实际提箱时间", "预计送仓时间",
                          "目的仓", "港后拖车行", "目的仓国家", "目的仓物流区域", "排柜单号",
                          "船公司", "实际船名", "实际航次", "ETA日期", "目的港/站卸柜日期", "实际还柜日期"]
                st.dataframe(backlog[[field for field in fields if field in backlog]],
                             hide_index=True, use_container_width=True, height=min(480, 42 + 35 * len(backlog)))



elif page == "货柜查询":
    term = st.text_input("搜索柜号 / 提单号 / 船名 / 排柜单号")
    if term:
        q = q[q[["箱号", "MB/L No.", "实际船名", "排柜单号"]].fillna("").astype(str)
              .apply(lambda s: s.str.contains(term, case=False, regex=False)).any(axis=1)]
    st.caption(f"符合条件 {len(q):,} 条")
    grid(q, key="container_search")
elif page == "LFD预警":
    st.title("🚨 非美国 LFD 风险监控中心" if module.endswith("非美国") else "🚨 全美 LFD 风险监控中心")
    st.caption("统计基于已上传业务数据，不代表实时码头状态；区域、港后供应商及 ETA 范围受左侧筛选控制。")
    st.info("「已过LFD待核实」表示 LFD 已过且尚无实际提箱时间记录，需人工确认；"
            "「历史超期提箱」表示记录的实际提箱日期晚于 LFD。两者分别统计，不重复计算。")
    alert = q.copy()
    alert["港后供应商"] = alert["港后拖车行"].fillna("").astype(str).str.strip()
    alert.loc[alert["港后供应商"].isin(["", "nan", "None"]), "港后供应商"] = "未分配/未记录"
    alert["超期天数"] = (today - alert["LFD_dt"].dt.normalize()).dt.days
    alert["历史提箱超期天数"] = (
        alert["进口实际提箱时间_dt"].dt.normalize() - alert["LFD_dt"].dt.normalize()
    ).dt.days
    active_overdue = alert["风险"].eq("LFD已过/提箱待核实")
    approaching = alert["风险"].eq("LFD 3天内")
    historical = alert["风险"].eq("提箱晚于LFD")
    no_lfd = alert["风险"].eq("缺少LFD")
    kpi_items = [
        ("已过LFD待核实", int(active_overdue.sum())),
        ("超期≥3天待核实", int((active_overdue & alert["超期天数"].ge(3)).sum())),
        ("LFD三天内", int(approaching.sum())),
        ("历史超期提箱", int(historical.sum())),
        ("缺少LFD", int(no_lfd.sum())),
    ]
    for col, (label, count) in zip(st.columns(5), kpi_items):
        col.metric(label, f"{count:,}")
    st.markdown("### 🗺️ 各区域 LFD 风险排名")
    region_totals = alert.groupby("区域").size().rename("总柜量")
    region_risks = pd.DataFrame(index=region_totals.index)
    region_risks["总柜量"] = region_totals
    for label, mask in [
        ("已过LFD待核实", active_overdue),
        ("超期≥3天", active_overdue & alert["超期天数"].ge(3)),
        ("超期≥7天", active_overdue & alert["超期天数"].ge(7)),
        ("LFD三天内", approaching),
        ("历史超期提箱", historical),
        ("缺少LFD", no_lfd),
    ]:
        region_risks[label] = alert.loc[mask].groupby("区域").size().reindex(
            region_risks.index, fill_value=0)
    region_risks["待核实超期占比(%)"] = (
        region_risks["已过LFD待核实"] / region_risks["总柜量"] * 100
    ).round(1)
    region_risks = region_risks.sort_values(
        ["已过LFD待核实", "超期≥7天"], ascending=False).reset_index()
    st.dataframe(region_risks, hide_index=True, use_container_width=True)
    if not region_risks.empty:
        st.bar_chart(region_risks.set_index("区域")[
            ["已过LFD待核实", "LFD三天内", "历史超期提箱"]],
            horizontal=True, height=max(280, len(region_risks) * 48))
    st.download_button("导出各区域LFD风险汇总 CSV",
        region_risks.to_csv(index=False).encode("utf-8-sig"),
        file_name=("非美国" if module.endswith("非美国") else "全美")+"区域LFD风险汇总.csv", mime="text/csv", key="lfd_region_export")

    st.markdown("### 🔎 区域及港后供应商风险追踪")
    r1, r2, r3 = st.columns([1.1, 1.4, 1.3])
    with r1:
        selected_lfd_region = st.selectbox("查看区域",
            ["全部区域"] + region_risks["区域"].tolist(), key="lfd_region_focus")
    scope = alert if selected_lfd_region == "全部区域" else alert[
        alert["区域"].eq(selected_lfd_region)]
    with r2:
        selected_lfd_vendor = st.selectbox("港后拖车商",
            ["全部供应商"] + sorted(scope["港后供应商"].unique().tolist()),
            key="lfd_vendor_focus")
    with r3:
        selected_lfd_status = st.selectbox("风险类别", [
            "已过LFD待核实", "LFD三天内", "历史超期提箱", "缺少LFD", "全部风险"
        ], key="lfd_status_focus")
    vendor_summary = pd.DataFrame(index=scope.groupby("港后供应商").size().index)
    vendor_summary["总柜量"] = scope.groupby("港后供应商").size()
    for label, risk_name in [
        ("已过LFD待核实", "LFD已过/提箱待核实"),
        ("LFD三天内", "LFD 3天内"),
        ("历史超期提箱", "提箱晚于LFD"),
        ("缺少LFD", "缺少LFD"),
    ]:
        vendor_summary[label] = scope.loc[scope["风险"].eq(risk_name)].groupby(
            "港后供应商").size().reindex(vendor_summary.index, fill_value=0)
    vendor_summary["超期≥3天"] = scope.loc[
        scope["风险"].eq("LFD已过/提箱待核实") & scope["超期天数"].ge(3)
    ].groupby("港后供应商").size().reindex(vendor_summary.index, fill_value=0)
    vendor_summary = vendor_summary.sort_values(
        ["已过LFD待核实", "LFD三天内"], ascending=False).reset_index()
    if selected_lfd_vendor != "全部供应商":
        vendor_summary = vendor_summary[
            vendor_summary["港后供应商"].eq(selected_lfd_vendor)]
    st.markdown("#### 港后供应商 LFD 风险汇总")
    st.dataframe(vendor_summary, hide_index=True, use_container_width=True)
    st.download_button("导出港后供应商风险汇总 CSV",
        vendor_summary.to_csv(index=False).encode("utf-8-sig"),
        file_name="港后供应商LFD风险汇总.csv", mime="text/csv", key="lfd_vendor_export")

    status_mapping = {
        "已过LFD待核实": ["LFD已过/提箱待核实"],
        "LFD三天内": ["LFD 3天内"],
        "历史超期提箱": ["提箱晚于LFD"],
        "缺少LFD": ["缺少LFD"],
        "全部风险": ["LFD已过/提箱待核实", "LFD 3天内", "提箱晚于LFD", "缺少LFD"],
    }
    details = scope[scope["风险"].isin(status_mapping[selected_lfd_status])].copy()
    if selected_lfd_vendor != "全部供应商":
        details = details[details["港后供应商"].eq(selected_lfd_vendor)]
    if selected_lfd_status == "已过LFD待核实":
        age = st.selectbox("超期程度", ["全部", "1–2天", "3–6天", "7天及以上"],
                           key="lfd_age_filter")
        if age == "1–2天":
            details = details[details["超期天数"].between(1, 2)]
        elif age == "3–6天":
            details = details[details["超期天数"].between(3, 6)]
        elif age == "7天及以上":
            details = details[details["超期天数"].ge(7)]
    details = details.sort_values("LFD_dt", na_position="last")
    st.markdown(f"#### 📋 风险货柜明细 · {len(details):,} 柜")
    if not details.empty:
        view_cols = ["柜号显示", "区域", "目的仓", "港后拖车行", "船公司",
                     "ETA日期", "ATA日期", "LFD", "超期天数",
                     "历史提箱超期天数", "进口实际提箱时间", "风险"]
        st.dataframe(details[view_cols].rename(columns={
            "柜号显示": "箱号/排柜单号", "超期天数": "距LFD已过天数",
            "历史提箱超期天数": "历史提箱超期天数"
        }), hide_index=True, use_container_width=True, height=480)
    else:
        st.success("当前筛选条件下无匹配风险货柜。")
    st.download_button("导出当前风险货柜 CSV",
        details.to_csv(index=False).encode("utf-8-sig"),
        file_name="LFD风险货柜明细.csv", mime="text/csv", key="lfd_detail_export")
elif page == "拖车商分析":
    st.subheader("港后拖车商业务量")
    s = q[q["港后拖车行"].fillna("").astype(str).str.strip().ne("")]
    st.bar_chart(s["港后拖车行"].value_counts().head(25))
    st.dataframe(pd.crosstab(s["港后拖车行"], s["区域"]), use_container_width=True)
else:
    st.warning("上传将替换本地数据库，请先备份 port_ops.db。")
    uploaded = st.file_uploader("上传 HTML 导出格式 .xls", type=["xls", "html", "htm"])
    if uploaded and st.button("确认导入并重建数据库", type="primary"):
        with tempfile.NamedTemporaryFile(suffix=".xls", delete=False) as tmp:
            tmp.write(uploaded.getbuffer())
            path = tmp.name
        try:
            with st.spinner("正在导入..."):
                load(path)
                read_db.clear()
            st.success("导入完成，请刷新页面")
        finally:
            os.unlink(path)
    st.write("数据库记录数", len(df))
