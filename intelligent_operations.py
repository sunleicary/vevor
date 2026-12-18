"""VevorTMS 智能运营中心。当前为基于导入数据的规则辅助分析，不执行外部AI调用。"""
from datetime import date
import pandas as pd
import streamlit as st

def vendors(df):
    x=df.copy()
    x["港后拖车行"]=x["港后拖车行"].fillna("").astype(str).str.strip()
    return x[x["港后拖车行"].ne("") & ~x["港后拖车行"].isin(["nan","None"])]

def dt(df,col):
    return pd.to_datetime(df[col],errors="coerce") if col in df else pd.Series(pd.NaT,index=df.index)

def export(df,key,name):
    st.download_button("导出全部结果CSV",df.to_csv(index=False).encode("utf-8-sig"),file_name=name,mime="text/csv",key=key)

LFD_SCHEMA_VERSION = 3

def _lfd_detail(scope, labels, dimension, status):
    risk = scope[scope["预警"].isin(labels)]
    detail=scope if status=="全部待提柜" else risk if status=="全部风险" else risk[risk["预警"].eq(status)]
    detail=detail.assign(_priority=detail["预警"].map({v:i for i,v in enumerate(labels)})).sort_values(["_priority","距LFD天数"],na_position="last")
    time_fields = {"ETA": "ETA日期", "ATA": "ATA日期", "实际卸柜时间": "目的港/站卸柜日期", "进口实际提箱时间": "进口实际提箱时间"}
    for label, source in time_fields.items():
        detail[label] = detail[source] if source in detail else ""
    columns=[c for c in ["排柜单号","箱号",dimension,"港后拖车行","ETA","ATA","实际卸柜时间","进口实际提箱时间","LFD","距LFD天数","预警"] if c in detail]
    return detail[columns]


# Total, overdue, today, tomorrow, days 2–3, missing LFD.



# Highlight, tinted edge and ink for each translucent tile.
LFD_GLASS = [
    ("#70E2FF", "#4587FF", "#103E81"),
    ("#FF9DAD", "#FF507C", "#821536"),
    ("#FFDB70", "#FF9143", "#793100"),
    ("#E5A6FF", "#9268FF", "#482186"),
    ("#6AFFD6", "#20C2AC", "#004D49"),
    ("#C6D9F5", "#8B9FC4", "#2C405F"),
]


LFD_COLORS = [edge for _, edge, _ in LFD_GLASS]


def _lfd_cards(scope, labels, dimension, suffix):
    key = "lfd_open" + suffix
    titles = ["已卸柜未提柜"] + labels
    def toggle(label):
        st.session_state[key] = None if st.session_state.get(key) == label else label

    selected = st.session_state.get(key)
    css = []
    for i, (column, title) in enumerate(zip(st.columns(6), titles)):
        count = len(scope) if i == 0 else int(scope["预警"].eq(title).sum())
        widget = f"lfd_tile{suffix}_{i}"
        color = LFD_COLORS[i] if count else "#64748B"
        active = selected == title and count > 0
        glow, edge, ink = LFD_GLASS[i if count else -1]
        ring = f"0 0 0 2px {color}99" if active else "0 0 0 1px #ffffff66"
        css.append(f"""
        .st-key-{widget} button {{
            min-height: 108px; border-radius: 23px !important;
            border: 1px solid #ffffffbf !important;
            background:
                radial-gradient(ellipse at 15% 0%, #ffffffbc, transparent 50%),
                radial-gradient(ellipse at 92% 110%, {edge}ac, transparent 68%),
                linear-gradient(135deg, {glow}9c, {edge}60 60%, {glow}90),
                #ffffffb8 !important;
            -webkit-backdrop-filter: blur(16px) saturate(145%);
            backdrop-filter: blur(16px) saturate(145%);
            box-shadow: inset 0 2px 2px #ffffffcc, inset 0 -2px 5px {color}13,
                        {ring}, 0 5px 13px -5px {color}44 !important;
            transition: transform .18s ease, filter .18s ease;
        }}
        .st-key-{widget} button:not(:disabled):hover {{
            transform: translateY(-2px); filter: saturate(1.2);
        }}
        .st-key-{widget} button:not(:disabled):active {{transform: scale(.98);}}
        .st-key-{widget} button:focus-visible {{outline: 2px solid {color}; outline-offset: 2px;}}
        .st-key-{widget} button:disabled {{opacity:.78; filter:saturate(.4);}}
        .st-key-{widget} button p {{margin:0; font-size:14px; font-weight:600; color:{ink} !important;}}
        .st-key-{widget} button strong {{
            display:block; margin-top:3px; font-size:30px; line-height:1.2;
            font-weight:700; font-variant-numeric:tabular-nums; color:{ink} !important;
        }}
        @media (prefers-reduced-motion: reduce) {{
            .st-key-{widget} button {{transition:none; transform:none !important;}}
        }}
        """)
        column.button(f"{title} **{count:,}**", key=widget, use_container_width=True,
                      disabled=not count, on_click=toggle, args=(title,))
    st.markdown("<style>" + "".join(css) + "</style>", unsafe_allow_html=True)
    if selected not in titles:
        return
    status = "全部待提柜" if selected == titles[0] else selected
    rows = _lfd_detail(scope, labels, dimension, status)
    if rows.empty:
        st.session_state[key] = None
        return
    with st.container(border=True):
        heading, download, close = st.columns([5, 2, 1], vertical_alignment="center")
        heading.markdown(f"#### {selected} · {len(rows):,} 柜")
        download.download_button("导出明细 CSV", rows.to_csv(index=False).encode("utf-8-sig"),
                                 file_name="LFD_" + selected.replace("/", "_") + ".csv",
                                 mime="text/csv", key="lfd_card_csv"+suffix, use_container_width=True)
        close.button("收起", key="lfd_close"+suffix, on_click=toggle, args=(selected,), use_container_width=True)
        st.dataframe(rows, hide_index=True, use_container_width=True, height=min(360, 40+36*len(rows)))


def show_intelligent_lfd(df, non_us=False):
    dimension = "目的仓国家" if non_us else "区域"
    dimension_label = "国家" if non_us else "区域"
    title_col, filter_col = st.columns([5, 1], vertical_alignment="center")
    title_col.title("智能LFD预警-" + ("非美国" if non_us else "美国"))
    from datetime import datetime
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("America/New_York")).date()
    x = df.copy()
    if non_us:
        from arrival_europe_config import EU_ALIAS_TO_COUNTRY
        aliases = {**EU_ALIAS_TO_COUNTRY, **{k: "加拿大" for k in ("ca","can","canada","加拿大")}, **{k: "澳大利亚" for k in ("au","aus","australia","澳洲","澳大利亚")}, **{k: "墨西哥" for k in ("mx","mex","mexico","méxico","墨西哥")}}
        names = x["目的仓国家"].fillna("").astype(str).str.strip()
        x[dimension] = names.str.casefold().map(aliases).fillna(names.str.casefold()).replace("", "国家未填写")
    def parsed(col):
        return pd.to_datetime(x.get(col,pd.Series("",index=x.index)),errors="coerce",format="mixed").dt.normalize()
    if "LFD" not in x or "进口实际提箱时间" not in x:
        st.error("缺少LFD或实际提箱字段，无法诊断。")
        return
    names = x["港后拖车行"].fillna("").astype(str).str.strip()
    x = x.loc[~names.str.contains(r"测试|(?i:\btest\b)", regex=True)].copy()
    x[dimension] = x[dimension].fillna("未填写").astype(str)
    x["港后拖车行"] = names.loc[x.index].replace(
        r"(?i)^(nan|none|null)?$", "未分配/未记录", regex=True)
    directory = x[[dimension, "港后拖车行"]].drop_duplicates()
    lfd = parsed("LFD")
    completed = pd.concat([parsed(c).notna() for c in ["进口实际提箱时间","实际送仓时间","实际到海外仓日期","实际还柜日期"]],axis=1).any(axis=1)
    x = x.loc[~completed].copy()
    x["距LFD天数"] = (lfd.loc[x.index]-pd.Timestamp(today)).dt.days.astype("Int64")
    x["港后拖车行"] = x["港后拖车行"].fillna("").astype(str).str.strip()
    x.loc[x["港后拖车行"].str.casefold().isin(["","nan","none","null"]),"港后拖车行"] = "未分配/未记录"
    # Dashboard scope: discharged containers without a recorded pickup or later milestone.
    x[dimension] = x[dimension].fillna("未填写").astype(str)
    discharged = parsed("目的港/站卸柜日期").notna()
    x = x.loc[discharged].copy()
    days = x["距LFD天数"]
    labels = ["已超期/待核实","今日到期","明日到期","未来2–3天","缺少LFD"]
    x["预警"] = "正常"
    x.loc[days.isna(),"预警"] = labels[4]
    x.loc[days.lt(0).fillna(False),"预警"] = labels[0]
    x.loc[days.eq(0).fillna(False),"预警"] = labels[1]
    x.loc[days.eq(1).fillna(False),"预警"] = labels[2]
    x.loc[days.between(2,3).fillna(False),"预警"] = labels[3]
    regions = [] if non_us else ["新泽西 NJ","萨凡纳 SAV","洛杉矶 LA/LB","休斯顿 HOU","芝加哥 CHI","亚特兰大 ATL"]
    regions += sorted(set(directory[dimension])-set(regions))
    with filter_col.popover("筛选条件", use_container_width=True):
        a = b = c = st.container()
        suffix = "_non_us" if non_us else "_us"
        region = a.selectbox(dimension_label,["全部"]+regions,key="int_lfd_region_v2"+suffix)
        scope = x if region=="全部" else x[x[dimension].eq(region)]
        from arrival_workbench import default_arrival_eta_range
        period = c.date_input("ETA日期区间", value=default_arrival_eta_range(today), min_value=date(2000,1,1), max_value=date(2100,12,31), format="YYYY/MM/DD", key="int_lfd_eta"+suffix+today.strftime("_%Y_%m"))
        if len(period)!=2:
            st.info("请选择完整的ETA起止日期。")
            return
        eta = parsed("ETA日期").fillna(parsed("目的港预计卸柜时间")).fillna(parsed("ETA（计算）"))
        in_range = eta.between(*map(pd.Timestamp, period))
        vendors_here = directory if region == "全部" else directory.loc[directory[dimension].eq(region)]
        options = sorted(vendors_here["港后拖车行"].unique())
        counts = scope.loc[in_range, "港后拖车行"].value_counts()
        supplier = b.selectbox("港后拖车商", ["全部"] + options,
            format_func=lambda v: "全部供应商" if v == "全部" else f"{v}（{counts.get(v, 0):,}）",
            key="int_lfd_supplier_v3" + suffix + "_" + region)
        st.caption(f"列出所选{dimension_label}全部历史业务供应商，括号内为当前 ETA 范围内已卸柜待提记录数。")
        if supplier != "全部":
            scope = scope.loc[scope["港后拖车行"].eq(supplier)]
        missing_eta = int(eta.loc[scope.index].isna().sum())
        scope = scope.loc[in_range].copy()
        st.caption(f"ETA范围含起止日；缺少有效ETA的待提柜 {missing_eta} 柜未纳入当前统计。")
    st.subheader("LFD运营驾驶舱")
    st.caption(f"美东日期 {today:%Y-%m-%d} · {region} · {supplier} · 点击指标查看明细，再次点击收起")
    status_key = "int_lfd_dashboard_status" + suffix
    _lfd_cards(scope, labels, dimension, suffix)
    if supplier != "全部" and scope.empty:
        st.info(f"{supplier} 在所选{dimension_label}有业务记录，当前 ETA 范围内无已卸柜待提柜记录。")
        return
    risk = scope[scope["预警"].isin(labels)]
    summary = pd.crosstab(risk[dimension],risk["预警"]).reindex(index=regions if region=="全部" else [region],columns=labels,fill_value=0)
    summary["合计"] = summary.sum(axis=1)
    import altair as alt
    left,right=st.columns(2)
    with left:
        st.markdown("#### "+dimension_label+"LFD风险分布")
        chart_data=summary[labels[:4]].rename_axis(dimension).reset_index().melt(id_vars=dimension,var_name="风险",value_name="柜量")
        bars=alt.Chart(chart_data).mark_bar().encode(x=alt.X(dimension+":N",title=dimension_label),y=alt.Y("柜量:Q",stack="zero"),color=alt.Color("风险:N",scale=alt.Scale(domain=labels[:4],range=LFD_COLORS[1:5])),tooltip=[dimension,"风险","柜量"])
        numbers=bars.mark_text(dy=-2,fontWeight="bold").encode(color=alt.value("#101827"),y=alt.Y("柜量:Q",stack="center"),text=alt.Text("柜量:Q",format="d")).transform_filter(alt.datum["柜量"]>0)
        st.altair_chart(bars+numbers,use_container_width=True)
    with right:
        st.markdown("#### 未来7天LFD到期趋势")
        trend=pd.DataFrame({"日期":[str(pd.Timestamp(today).date()+pd.Timedelta(days=i)) for i in range(7)],"柜量":[int(scope["距LFD天数"].eq(i).sum()) for i in range(7)]})
        trend["时段"] = [labels[1], labels[2], labels[3], labels[3]] + ["未来4–6天"] * 3
        base = alt.Chart(trend).encode(x=alt.X("日期:N",sort=None), y="柜量:Q")
        bars = base.mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4).encode(
            color=alt.Color("时段:N", scale=alt.Scale(domain=labels[1:4]+["未来4–6天"],
                            range=LFD_COLORS[2:5]+[LFD_COLORS[0]]), legend=None),
            tooltip=["日期","时段","柜量"])
        st.altair_chart(bars+base.mark_text(dy=-8).encode(text="柜量:Q"),use_container_width=True)
    st.markdown("#### 各"+dimension_label+"LFD风险明细")
    st.dataframe(summary.rename_axis(dimension).reset_index(),hide_index=True,use_container_width=True)
    export(summary.rename_axis(dimension).reset_index(),"lfd_dashboard_summary","LFD风险汇总.csv")
    urgent=risk[risk["预警"].isin(labels[:4])]
    st.subheader("优先催办供应商")
    if not urgent.empty:
        suppliers=pd.crosstab([urgent[dimension],urgent["港后拖车行"]],urgent["预警"]).reindex(columns=labels[:4],fill_value=0)
        suppliers["合计"]=suppliers.sum(axis=1)
        st.dataframe(suppliers.sort_values(labels[:4],ascending=False).reset_index(),hide_index=True,use_container_width=True)
    else:
        st.caption("暂无明确到期风险供应商。")
    st.subheader("风险货柜与批量催办")
    status=st.selectbox("风险等级",["全部风险","全部待提柜"]+labels,key=status_key)
    detail = _lfd_detail(scope, labels, dimension, status)
    columns = list(detail.columns)
    st.caption("已记录实际提箱或后续完成节点的货柜不纳入当前风险清单，因此实际提箱时间通常为空。")
    st.dataframe(detail[columns],hide_index=True,use_container_width=True)
    export(detail[columns],"int_lfd_csv","智能LFD预警.csv")
    if supplier!="全部" and not detail.empty:
        lines=[f"{row.get('箱号','')} / {row.get('排柜单号','')} | LFD {row.get('LFD','')} | {row['预警']}" for _,row in detail.iterrows()]
        message=f"{supplier} 您好，请优先核实以下 {len(lines)} 柜的码头可提状态、最新LFD、提柜预约及预计提柜时间，并反馈异常原因：\\n"+"\\n".join(lines)
        st.text_area("批量催办内容（复制发送）",message,height=220,key="int_lfd_message_"+str(region)+str(supplier)+str(status)+str(today)+str(hash(message)))
    st.caption("超期指台账LFD早于美东今日且无已提柜或后续送仓/还空记录；需核实最新LFD及实际提柜，不能直接认定产生费用。催办内容不会自动发送。")

def show_ai_fee_review(df):
    st.title("🧾 AI异常费用审核")
    st.caption("规则辅助审核原型，尚未连接AI模型、合同价格或费用数据库；不自动审批。")
    file=st.file_uploader("上传异常费用明细CSV或XLSX",type=["csv","xlsx"],key="int_fee_upload")
    if file is None:
        st.info("请提供：排柜单号、费用类型、费用金额；建议另有费用说明、凭证链接、港后拖车行。")
        return
    try:
        fees=pd.read_csv(file) if file.name.lower().endswith(".csv") else pd.read_excel(file)
    except Exception as exc:
        st.error(f"无法读取文件：{exc}");return
    required={"排柜单号","费用类型","费用金额"}
    if not required.issubset(fees.columns):
        st.error("缺少字段："+", ".join(sorted(required-set(fees.columns))));return
    fees=fees.copy()
    fees["费用金额"]=pd.to_numeric(fees["费用金额"],errors="coerce")
    def check(row):
        issues=[]
        if pd.isna(row["费用金额"]) or row["费用金额"]<0:issues.append("金额无效")
        for field in ["费用说明","凭证链接"]:
            value=row.get(field,"")
            if pd.isna(value) or not str(value).strip():issues.append("缺少"+field)
        return "；".join(issues) if issues else "待核对合同与实际事件"
    fees["审核提示"]=fees.apply(check,axis=1)
    st.metric("待核对记录",len(fees))
    st.dataframe(fees,hide_index=True,use_container_width=True)
    export(fees,"int_fee_csv","异常费用辅助审核.csv")
    st.warning("所有费用必须人工核对合同、事件与原始凭证；提示不代表批准或拒付。")

def show_supplier_pickup_performance(df):
    x=vendors(df)
    if x.empty:
        st.info("暂无港后供应商数据。");return
    regions=sorted(x["区域"].dropna().unique())
    with st.expander("筛选条件", expanded=False):
        region=st.selectbox("区域",["全部"]+list(regions),key="int_capacity_region")
        if region!="全部":x=x[x["区域"].eq(region)]
        period=st.date_input("ETA区间",(date.today()-pd.Timedelta(days=30),date.today()+pd.Timedelta(days=60)),key="int_capacity_eta")
    if isinstance(period,(tuple,list)) and len(period)==2:
        eta=dt(x,"ETA日期")
        x=x[eta.between(pd.Timestamp(period[0]),pd.Timestamp(period[1])+pd.Timedelta(days=1)-pd.Timedelta(seconds=1))]
    x=x.copy()
    pickup=dt(x,"进口实际提箱时间").dt.normalize()
    lfd=dt(x,"LFD").dt.normalize()
    x["已提柜"]=pickup.notna()
    x["及时提柜"]=pickup.notna() & lfd.notna() & pickup.le(lfd)
    summary=x.groupby("港后拖车行").agg(分配柜量=("港后拖车行","size"),已提柜=("已提柜","sum"),及时提柜=("及时提柜","sum")).reset_index()
    summary["提柜及时率(%)"]=(summary["及时提柜"]/summary["已提柜"].replace(0,float("nan"))*100).round(1)
    st.caption("及时率=有LFD且按时提柜数/已提柜数；缺失LFD的记录需补充。")
    st.dataframe(summary,hide_index=True,use_container_width=True)
    if not summary.empty:st.bar_chart(summary.set_index("港后拖车行")["分配柜量"])
