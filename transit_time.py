import re
import pandas as pd
import streamlit as st
import altair as alt

TRANSIT_SCHEMA_VERSION = "2026.12.13-diagnosis-7"

REGIONS = ["洛杉矶 LA/LB", "新泽西 NJ", "萨凡纳 SAV", "休斯顿 HOU", "芝加哥 CHI", "亚特兰大 ATL"]
CHINA_PORT = re.compile(r"中国|上海|宁波|舟山|深圳|盐田|蛇口|青岛|天津|新港|厦门|广州|南沙|大连|福州|太仓|连云港|汕头|珠海|黄埔|上海港|shanghai|ningbo|zhoushan|shenzhen|yantian|shekou|qingdao|tianjin|xingang|xiamen|guangzhou|nansha|dalian|fuzhou|taicang|lianyungang|shantou|zhuhai|huangpu|china|^CN[ A-Z]{3,4}$", re.I)
METRICS = ["全程时效", "海运时效", "港铁衔接时效", "港后时效"]

def prepare(data, region_fn, us_fn):
    z = data.loc[data["目的仓国家"].map(us_fn)].copy()
    z["区域"] = z["目的仓物流区域"].fillna("").map(region_fn)
    unknown = int((~z["区域"].isin(REGIONS)).sum())
    z = z.loc[z["区域"].isin(REGIONS)].copy()
    origin = z["始发港口"].fillna("").astype(str).str.strip()
    z["中国起运港已识别"] = origin.map(lambda x: bool(CHINA_PORT.search(x)))
    for field in ["ATD日期", "实际送仓时间", "卸货港ATA日期", "ATA日期"]:
        z[field+"_dt"] = pd.to_datetime(z.get(field, pd.Series("", index=z.index)), errors="coerce", format="mixed", utc=True).dt.tz_localize(None)
    a, b, c, d = [z[f+"_dt"] for f in ["ATD日期", "实际送仓时间", "卸货港ATA日期", "ATA日期"]]
    rail = z["区域"].isin(REGIONS[-2:])
    z["全程时效"] = (b-a).dt.total_seconds()/86400
    z["海运时效"] = (c-a).dt.total_seconds()/86400
    z["港铁衔接时效"] = ((d-c).dt.total_seconds()/86400).where(rail)
    z["港后时效"] = (b-c.where(~rail,d)).dt.total_seconds()/86400
    z["数据状态"] = "有效"
    z.loc[a.isna() | b.isna(), "数据状态"] = "缺少实际出发或送仓时间"
    z.loc[z["全程时效"].lt(0), "数据状态"] = "时间倒置"
    if "是否退运" in z:
        returned = z["是否退运"].fillna("").astype(str).str.strip().str.lower().isin(["是","yes","true","1","y"])
        z.loc[returned, "数据状态"] = "退运"
    for m in METRICS:
        z[m] = z[m].where(z[m].ge(0))
    return z, unknown

def summary(z, metrics=METRICS):
    rows = []
    for name in REGIONS + ["美国合计"]:
        x = z if name == "美国合计" else z.loc[z["区域"].eq(name)]
        s = x["全程时效"]
        row = {"区域":name, "有效柜量":len(x), "平均全程时效":s.mean(), "中位数":s.median(), "P90":s.quantile(.9)}
        for m in metrics[1:]:
            row["平均"+m] = x[m].mean()
            row[m+"有效柜量"] = int(x[m].count())
        rows.append(row)
    return pd.DataFrame(rows)

def polished_trend(values):
    frame = values.rename_axis("期间").reset_index().melt(id_vars="期间", var_name="区域", value_name="平均天数").dropna(subset=["平均天数"])
    palette = ["#0071e3","#30a46c","#a78bfa","#e69b36","#36a6b9","#db718b","#1d1d1f"]
    order = list(values.columns)
    base = alt.Chart(frame).encode(
        x=alt.X("期间:O", title=None, sort=list(values.index), axis=alt.Axis(labelAngle=0, labelOverlap=True)),
        y=alt.Y("平均天数:Q", title="天", scale=alt.Scale(zero=True)),
        color=alt.Color("区域:N", scale=alt.Scale(domain=order, range=palette[:len(order)]), legend=alt.Legend(orient="bottom", title=None, columns=3)),
        tooltip=[alt.Tooltip("期间:O"),alt.Tooltip("区域:N"),alt.Tooltip("平均天数:Q",format=".1f")])
    chart = (base.mark_line(strokeWidth=2.2) + base.mark_circle(size=45)).properties(height=280)
    st.altair_chart(chart.configure_view(stroke=None).configure_axis(gridColor="#ececf0", domain=False, tickColor="#dedee4", labelColor="#6e6e73", titleColor="#6e6e73"), use_container_width=True, theme=None)

def polished_bars(series, color, unit):
    frame=series.rename_axis("区域").reset_index(name="数值").dropna(subset=["数值"])
    base=alt.Chart(frame).encode(x=alt.X("区域:N",sort=list(series.index),title=None,axis=alt.Axis(labelAngle=-25)),y=alt.Y("数值:Q",title=unit,scale=alt.Scale(zero=True)),tooltip=["区域:N",alt.Tooltip("数值:Q",format=",.0f" if unit=="柜" else ".1f")])
    bars=base.mark_bar(color=color,cornerRadiusTopLeft=5,cornerRadiusTopRight=5,size=26)
    labels=base.mark_text(dy=-8,color="#3a3a40",fontSize=11).encode(text=alt.Text("数值:Q",format=",.0f" if unit=="柜" else ".1f"))
    st.altair_chart((bars+labels).properties(height=230).configure_view(stroke=None).configure_axis(gridColor="#ececf0",domain=False,labelColor="#6e6e73"),use_container_width=True,theme=None)

def show_postport_diagnosis(period):
    st.subheader("港后送仓瓶颈诊断")
    st.caption("按实际送仓日期划分自然季度，独立于上方月份范围及月份口径；沿用起运港及高级业务筛选，不要求已还空。")
    x = period.copy()
    if "是否退运" in x:
        x = x.loc[~x["是否退运"].fillna("").astype(str).str.strip().str.lower().isin(["是","yes","true","1","y"])].copy()
    arrival = x["卸货港ATA日期_dt"].where(~x["区域"].isin(REGIONS[-2:]), x["ATA日期_dt"])
    delivery = x["实际送仓时间_dt"]
    def parse(field):
        return pd.to_datetime(x.get(field,pd.Series("",index=x.index)),errors="coerce",format="mixed",utc=True).dt.tz_localize(None)
    discharge = parse("目的港/站卸柜日期")
    pickup = parse("进口实际提箱时间")
    stages = ["到港站至卸柜","卸柜至提柜","提柜至送仓"]
    x["港后送仓天数"] = (delivery-arrival).dt.total_seconds()/86400
    x = x.loc[x["港后送仓天数"].ge(0) & x["实际送仓时间_dt"].dt.year.between(2000,pd.Timestamp.now(tz="America/New_York").year) & arrival.dt.year.between(2000,pd.Timestamp.now(tz="America/New_York").year)].copy()
    x["诊断季度"] = x["实际送仓时间_dt"].dt.to_period("Q").astype(str)
    quarters = sorted(x["诊断季度"].unique(), reverse=True)
    if not quarters:
        st.info("当前业务筛选范围无有效送仓季度。")
        return
    quarter_col, target_col = st.columns(2)
    quarter = quarter_col.selectbox("诊断季度", quarters, key="postport_diagnosis_quarter")
    x = x.loc[x["诊断季度"].eq(quarter)].copy()
    st.caption(f"诊断范围：{quarter} · 按实际送仓日期 · 仅统计本季度货柜；尚未结束的季度为截至当前台账的累计数据。")
    for name, a, b in zip(stages,[arrival,discharge,pickup],[discharge,pickup,delivery]):
        x[name] = (b-a).dt.total_seconds()/86400
    complete = x.loc[x[stages].ge(0).all(axis=1)].copy()
    st.caption(f"港后送仓有效样本 {len(x):,}；完整且顺序有效的分段样本 {len(complete):,}；缺失或倒置 {len(x)-len(complete):,}。分段不直接认定责任。")
    if x.empty:
        st.info("当前筛选无有效港后送仓记录。")
        return
    benchmark = target_col.number_input("港后送仓目标（天，分析假设）",min_value=0.0,value=5.0,step=0.5,key="postport_diagnosis_target")
    st.markdown(f"### {quarter} 核心结论 · 美国大盘拖累归因")
    total = len(x)
    overall = x["港后送仓天数"].mean()
    attribution = x.groupby("区域")["港后送仓天数"].agg(柜量="count",平均天数="mean")
    attribution["柜量占比"] = attribution["柜量"]/total
    attribution["大盘净影响天数"] = attribution["柜量占比"]*(attribution["平均天数"]-benchmark)
    attribution = attribution.sort_values("大盘净影响天数",ascending=False)
    dragging = attribution.loc[attribution["大盘净影响天数"].gt(0)]
    st.caption("归因基准为可调整目标；净影响 = 柜量占比 ×（平均时效 − 目标）。各区域净影响之和等于美国平均时效减目标；负值表示抵消拖累。")
    k1,k2,k3,k4 = st.columns(4)
    k1.metric("港后送仓均值",f"{overall:.2f} 天",delta=f"{overall-benchmark:+.2f} 天 vs 目标",delta_color="inverse")
    k2.metric("有效柜量",f"{total:,}")
    k3.metric("目标时效",f"{benchmark:.1f} 天")
    k4.metric("拖累区域",len(dragging))
    if dragging.empty:
        st.success("当前筛选范围没有平均时效高于目标的区域。")
    else:
        st.error("主要拖累区域："+ "、".join(dragging.index))
    def impact_style(frame):
        return frame.style.format({"平均天数":"{:.2f}","大盘净影响天数":"{:+.2f}","柜量占比":"{:.1%}"},na_rep="—").map(lambda v: "color: #b91c1c; font-weight: 600" if v>0 else "color: #15803d" if v<0 else "",subset=["大盘净影响天数"])
    st.markdown("**区域贡献排名**")
    st.dataframe(impact_style(attribution),use_container_width=True,height=250)
    if "港后拖车行" in x:
        suppliers = x.assign(供应商=x["港后拖车行"].fillna("未记录").astype(str).str.strip().replace("","未记录")).groupby(["区域","供应商"])["港后送仓天数"].agg(柜量="count",平均天数="mean")
        suppliers["大盘净影响天数"] = suppliers["柜量"]/total*(suppliers["平均天数"]-benchmark)
        suppliers = suppliers.sort_values("大盘净影响天数",ascending=False)
        st.markdown("**重点区域 · 主要拖累供应商**")
        top = suppliers.reset_index()
        top = top.loc[top["区域"].isin(dragging.index) & top["大盘净影响天数"].gt(0)].groupby("区域",sort=False).head(5)
        st.dataframe(impact_style(top),hide_index=True,use_container_width=True,height=min(320,38+35*len(top)))
        with st.expander("查看区域及供应商完整净影响排名"):
            st.dataframe(attribution.round(3),use_container_width=True)
            st.dataframe(suppliers.round(3),use_container_width=True)
    else:
        st.warning("缺少港后拖车行字段，无法归因至供应商。")
    st.caption("供应商归因是业务组合的统计贡献，不等于责任认定；未记录供应商单独列示。")
    stats = x.groupby("区域")["港后送仓天数"].agg(有效柜量="count",平均天数="mean",中位数="median",P90=lambda s:s.quantile(.9))
    stage_means = complete.groupby("区域")[stages].mean()
    stats = stats.join(stage_means).join(complete.groupby("区域").size().rename("完整分段柜量"))
    stats["完整分段柜量"] = stats["完整分段柜量"].fillna(0).astype(int)
    stats["分段覆盖率(%)"] = stats["完整分段柜量"]/stats["有效柜量"]*100
    with st.expander("分段时效及数据覆盖率"):
        st.dataframe(stats.round(2),use_container_width=True)
        if not stage_means.empty:
            chart = stage_means.reset_index().melt(id_vars="区域",var_name="环节",value_name="天数")
            st.altair_chart(alt.Chart(chart).mark_bar().encode(x=alt.X("区域:N",title=None),y=alt.Y("天数:Q",stack="zero"),color="环节:N",tooltip=["区域","环节","天数"]).properties(height=220),use_container_width=True)
    selected = [st.selectbox("下钻诊断区域",list(dragging.index)+[r for r in REGIONS if r not in dragging.index],key="postport_diagnosis_region_single")]
    advice = {"到港站至卸柜":"核查码头卸船/铁路卸柜计划及实际卸柜反馈。","卸柜至提柜":"核查放行、Available、Hold、预约及拖车产能；结合LFD优先提柜。","提柜至送仓":"核查仓库预约、接收产能、堆场停留及运输调度。"}
    for region in selected:
        q = x.loc[x["区域"].eq(region)].copy()
        c = complete.loc[complete["区域"].eq(region)]
        st.markdown("#### "+region)
        if q.empty:
            st.info("无有效样本。")
            continue
        q["超目标柜天"] = (q["港后送仓天数"]-benchmark).clip(lower=0)
        st.write(f"平均 {q['港后送仓天数'].mean():.2f} 天；超过目标 {int(q['超目标柜天'].gt(0).sum())} 柜；超目标累计 {q['超目标柜天'].sum():.1f} 柜·天（非可保证节省）。")
        if not c.empty:
            bottleneck = c[stages].mean().idxmax()
            st.warning(f"完整样本中耗时最长环节：{bottleneck}，平均 {c[bottleneck].mean():.2f} 天。{advice[bottleneck]}")
        else:
            st.info("缺少完整分段节点，无法判断瓶颈。")
        for field in ["港后拖车行","实际送货仓","船公司","卸货港"]:
            if field not in q: continue
            grouped = q.groupby(q[field].fillna("未记录").astype(str).replace("","未记录")).agg(柜量=("港后送仓天数","size"),平均天数=("港后送仓天数","mean"),P90=("港后送仓天数",lambda s:s.quantile(.9)),超目标柜天=("超目标柜天","sum")).sort_values("超目标柜天",ascending=False)
            with st.expander(field+" · 超目标贡献排名",expanded=False):
                st.dataframe(grouped.round(2),use_container_width=True)
        fields = ["排柜单号","箱号","港后拖车行","实际送货仓","卸货港ATA日期","ATA日期","目的港/站卸柜日期","进口实际提箱时间","实际送仓时间","港后送仓天数"]+stages+["超目标柜天"]
        detail = q.sort_values("超目标柜天",ascending=False)[[f for f in fields if f in q]]
        with st.expander("异常货柜明细"):
            st.dataframe(detail.round(2),hide_index=True,use_container_width=True)
            st.download_button("导出诊断明细",detail.to_csv(index=False).encode("utf-8-sig"),"postport_diagnosis.csv","text/csv",key="diagnosis_"+region)

def show_transit_time(data, region_fn, us_fn, include_return=False):
    metrics = METRICS + (["送仓至还空时效", "港后完整作业时效", "全生命周期时效"] if include_return else [])
    main_metric = "全生命周期时效" if include_return else "全程时效"
    if include_return:
        title_col, filter_col = st.columns([5, 1], vertical_alignment="center")
        title_col.title("端到端国际物流时效分析")
    else:
        st.title("美国全链路运输时效分析")
    st.caption("美国六区 · 时效单位：天")
    required = {"排柜单号","目的仓国家","目的仓物流区域","始发港口","ATD日期","实际送仓时间"}
    if include_return:
        required.add("实际还柜日期")
    if not required.issubset(data.columns):
        st.warning("缺少字段："+ "、".join(sorted(required-set(data.columns))))
        return
    z, unknown = prepare(data, region_fn, us_fn)
    if include_return:
        returned = pd.to_datetime(z["实际还柜日期"], errors="coerce", format="mixed", utc=True).dt.tz_localize(None)
        z["实际还柜日期_dt"] = returned
        departure = z["ATD日期_dt"]
        delivery = z["实际送仓时间_dt"]
        arrival = z["卸货港ATA日期_dt"].where(~z["区域"].isin(REGIONS[-2:]), z["ATA日期_dt"])
        z["送仓至还空时效"] = (returned-delivery).dt.total_seconds()/86400
        z["港后完整作业时效"] = (returned-arrival).dt.total_seconds()/86400
        z["全生命周期时效"] = (returned-departure).dt.total_seconds()/86400
        # Date-only return records cannot establish intraday ordering.
        date_only = z["实际还柜日期"].fillna("").astype(str).str.strip().str.fullmatch(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}(?: 00:00:00)?")
        same_day = date_only & returned.dt.normalize().eq(delivery.dt.normalize())
        z.loc[same_day, "送仓至还空时效"] = 0.0
        z.loc[z["数据状态"].eq("有效") & returned.isna(), "数据状态"] = "缺少实际还柜日期"
        z.loc[z["数据状态"].eq("有效") & (z["送仓至还空时效"].lt(0) | z["全生命周期时效"].lt(0)), "数据状态"] = "还柜时间倒置"
        for m in metrics[4:]:
            z[m] = z[m].where(z[m].ge(0))

    filters = (filter_col.popover("筛选条件", use_container_width=True)
               if include_return else st.expander("筛选条件", expanded=False))
    with filters:
        st.caption(f"六区业务记录 {len(z):,}；美国其他或未识别区域 {unknown:,}（不纳入六区合计）。")
        st.caption("统计说明：其他报表按实际节点计算；含还空版本使用已送仓且已还空样本，同日日期型还柜按0天计。瓶颈诊断独立按送仓季度统计。")
        scope = st.radio("起运港范围", ["已识别中国起运港","全部起运港（含未识别）"], horizontal=True)
        st.caption(f"未识别为中国起运港：{int((~z['中国起运港已识别']).sum()):,} 柜。识别基于始发港口名称及常见中国港口代码。")
        if scope == "已识别中国起运港":
            z = z.loc[z["中国起运港已识别"]].copy()
        basis_options = ["实际送仓月份","实际还柜月份","ATD出发月份"] if include_return else ["实际送仓月份","ATD出发月份"]
        basis = st.radio("统计月份口径", basis_options, horizontal=True, key="transit_basis_"+str(include_return))
        field = {"实际还柜月份":"实际还柜日期_dt","实际送仓月份":"实际送仓时间_dt","ATD出发月份":"ATD日期_dt"}[basis]
        z["月份"] = z[field].dt.strftime("%Y-%m")
        reasonable = z[field].dt.year.between(2000, pd.Timestamp.now(tz="America/New_York").year)
        st.caption(f"异常年份记录（2000年前或未来年份）：{int((z[field].notna() & ~reasonable).sum()):,}，不纳入月份选项。")
        z["月份"] = z["月份"].where(reasonable)
        months = sorted(z["月份"].dropna().unique())
        if not months:
            st.info("当前范围无可统计日期，请检查台账或起运港识别范围。")
            return
        a,b = (st, st) if include_return else st.columns(2)
        start = a.selectbox("开始月份",months,index=max(0,len(months)-12),key="transit_start_clean_v6")
        end = b.selectbox("结束月份",months,index=len(months)-1,key="transit_end_clean_v6")
        if start > end:
            st.warning("开始月份不得晚于结束月份。")
            return
        st.markdown("**高级筛选**")
        filter_cols = [st, st] if include_return else st.columns(2)
        for i, f in enumerate(["始发港口","船公司","港后拖车行","实际送货仓"]):
            if f in z:
                options = sorted(z[f].dropna().astype(str).unique())
                chosen = filter_cols[i % 2].multiselect(f, [v for v in options if v.strip()], key="transit_"+str(include_return)+f)
                if chosen:
                    z = z.loc[z[f].astype(str).isin(chosen)]
        period = z.loc[z["月份"].between(start,end)].copy()
        valid = period.loc[period["数据状态"].eq("有效")].copy()
        st.caption(f"当前筛选范围日期缺失（无法归月）：{int(z['月份'].isna().sum()):,} 柜；期间无效或未完成：{len(period)-len(valid):,} 柜。")
        overview_cards = st.container()
        overview_cards.markdown("#### 核心运营指标")
        overview_cards.caption(f"{start} — {end}  |  {basis}  |  美国六区")
        cards = [("有效柜量", f"{len(valid):,}", "柜"),
                 ("全程时效（不含还空）", valid["全程时效"].mean(), "天")]
        if include_return:
            cards += [("全程时效（含还空）", valid[main_metric].mean(), "天")]
        cards += [("港后送仓时效", valid["港后时效"].mean(), "天")]
        if include_return:
            cards += [("港后全程（含还空）", valid["港后完整作业时效"].mean(), "天")]
        cards += [("有效记录占比", f"{len(valid)/len(period):.1%}" if len(period) else "—", "期间记录")]
        for col, (label, value, unit) in zip(overview_cards.columns(len(cards)), cards):
            with col:
                with st.container(border=True):
                    st.metric(label, value if isinstance(value,str) else (f"{value:.1f}" if pd.notna(value) else "—"))
                    st.caption(unit)
    tabs = st.tabs(["港后瓶颈诊断","区域总览","月度分析","季度分析","分段时效","线路分析","货柜明细"])
    report = summary(valid, metrics)
    if include_return:
        for i, name in enumerate(REGIONS + ["美国合计"]):
            sample = valid if name == "美国合计" else valid.loc[valid["区域"].eq(name)]
            report.loc[i, "全生命周期中位数"] = sample[main_metric].median()
            report.loc[i, "全生命周期P90"] = sample[main_metric].quantile(.9)
    month_index = pd.period_range(start,end,freq="M").astype(str)
    monthly = valid.pivot_table(index="月份",columns="区域",values=main_metric,aggfunc="mean").reindex(index=month_index,columns=REGIONS)
    monthly["美国合计"] = valid.groupby("月份")[main_metric].mean()
    counts = valid.groupby(["月份","区域"]).size().unstack().reindex(index=month_index,columns=REGIONS).fillna(0).astype(int)
    counts["美国合计"] = counts.sum(axis=1)
    monthly.index.name = counts.index.name = "月份"
    with tabs[1]:
        st.markdown("#### 美国六区运营表现")
        left,right=st.columns(2)
        regional=report.loc[report["区域"].isin(REGIONS)].set_index("区域")
        with left:
            with st.container(border=True):
                st.markdown("**各区域有效柜量（柜）**")
                polished_bars(regional["有效柜量"], "#0071e3", "柜")
        with right:
            with st.container(border=True):
                st.markdown("**各区域平均港后送仓时效（天）**")
                polished_bars(regional["平均港后时效"], "#30a46c", "天")
        st.markdown("#### 区域时效汇总")
        if include_return:
            columns = {
                "区域": "区域",
                "有效柜量": "有效柜量",
                "平均全程时效": "平均全程时效（不含还空）",
                "平均全生命周期时效": "平均全程时效（含还空）",
                "平均港后完整作业时效": "平均港后完整作业时效（含还空）",
                "平均港后时效": "平均港后送仓时效",
            }
            st.caption("时效单位：天；有效柜量为已送仓且已还空的有效货柜数，各分段仅使用对应时间有效的记录。")
            st.dataframe(report[list(columns)].rename(columns=columns).round(1),hide_index=True,use_container_width=True)
        else:
            st.dataframe(report.iloc[:,:5].round(1),hide_index=True,use_container_width=True)
    with tabs[2]:
        st.caption("沿用当前月份口径及筛选条件；仅统计已完成送仓及还空的有效货柜（含还空版本）。时效单位：天。")
        sections = [("端到端全程时效分析（不含还空）", "全程时效", "实际送仓时间 − ATD日期", "delivery")]
        if include_return:
            sections.append(("端到端全程时效分析（含还空）", "全生命周期时效", "实际还柜日期 − ATD日期", "lifecycle"))
        sections.append(("港后送仓时效分析", "港后时效", "实际送仓时间 − 美国卸货港ATA（海港区域）或铁路站ATA（CHI/ATL）", "postport"))
        if include_return:
            sections += [("港后全程时效分析（含还空）", "港后完整作业时效", "实际还柜日期 − 港口/铁路站ATA", "postport_return"),
                         ("港后还空时效分析", "送仓至还空时效", "实际还柜日期 − 实际送仓时间", "return")]
        metric_choice = st.selectbox("月度分析指标",[s[0] for s in sections],key="transit_month_metric")
        for title, metric, formula, slug in [s for s in sections if s[0]==metric_choice]:
            st.subheader(title)
            st.caption(formula)
            values = valid.pivot_table(index="月份",columns="区域",values=metric,aggfunc="mean").reindex(index=month_index,columns=REGIONS)
            values["美国合计"] = valid.groupby("月份")[metric].mean()
            samples = valid.groupby(["月份","区域"])[metric].count().unstack().reindex(index=month_index,columns=REGIONS).fillna(0).astype(int)
            samples["美国合计"] = samples.sum(axis=1)
            values.index.name = samples.index.name = "月份"
            if values.notna().any().any():
                polished_trend(values)
            st.dataframe(values.round(1),use_container_width=True)
            with st.expander("查看有效柜量"):
                st.dataframe(samples,use_container_width=True)
            st.download_button("导出"+title+" CSV",values.round(1).to_csv().encode("utf-8-sig"),slug+"_monthly.csv","text/csv",key="transit_monthly_"+slug+str(include_return))
    with tabs[3]:
        st.subheader("美国六区港后时效季度汇总")
        st.caption("美国合计为六区有效货柜逐柜加权平均（天/柜），不是六区平均值相加；累计时效另列为柜·天。沿用当前统计月份口径和筛选条件，季度按自然季度汇总，仅包含所选月份。")
        qdata = valid.copy()
        qdata["季度"] = pd.PeriodIndex(qdata["月份"], freq="M").asfreq("Q").astype(str)
        quarter_index = pd.period_range(start, end, freq="M").asfreq("Q").unique().astype(str)
        quarter_metrics = [("港后送仓时效", "港后时效", "postport")]
        if include_return:
            quarter_metrics += [("港后全程时效（含还空）", "港后完整作业时效", "postport_return"), ("港后还空时效", "送仓至还空时效", "return")]
        quarter_choice = st.selectbox("季度分析指标",[s[0] for s in quarter_metrics],key="transit_quarter_metric")
        for title, metric, slug in [s for s in quarter_metrics if s[0]==quarter_choice]:
            st.subheader(title)
            grouped = qdata.groupby("季度")[metric]
            values = qdata.pivot_table(index="季度", columns="区域", values=metric, aggfunc="mean").reindex(index=quarter_index, columns=REGIONS)
            values["美国合计（平均天数）"] = grouped.mean()
            values["美国合计（有效柜量）"] = grouped.count().reindex(quarter_index, fill_value=0).astype(int)
            values["美国合计（累计柜·天）"] = grouped.sum(min_count=1)
            values.index.name = "季度"
            trend = values[REGIONS+["美国合计（平均天数）"]]
            if trend.notna().any().any():
                polished_trend(trend)
            st.dataframe(values.round(1), use_container_width=True)
            st.download_button("导出"+title+"季度"+"汇总 CSV", values.round(1).to_csv().encode("utf-8-sig"), slug+"_"+"quarterly"+"_summary.csv", "text/csv", key="transit_summary_"+slug+"季度"+str(include_return))
    with tabs[4]:
        st.caption("分段仅统计对应实际时间有效的已送仓柜；各段样本量可能不同。铁路到站使用ATA日期。")
        st.dataframe(report.drop(columns=["平均全程时效","中位数","P90"]).round(1),hide_index=True,use_container_width=True)
    with tabs[5]:
        fields = ["始发港口","区域"] + (["卸货港"] if "卸货港" in valid else [])
        routes = valid.groupby(fields,dropna=False)[main_metric].agg(["count","mean","median"]).reset_index().rename(columns={"count":"有效柜量","mean":"平均时效","median":"中位数"})
        st.dataframe(routes.round(1),hide_index=True,use_container_width=True)
    with tabs[6]:
        region = st.selectbox("明细区域",["全部区域"]+REGIONS)
        status = st.selectbox("明细状态",["有效","全部期间记录","无效或未完成"])
        detail = period if status == "全部期间记录" else (valid if status == "有效" else period.loc[~period["数据状态"].eq("有效")])
        if region != "全部区域":
            detail = detail.loc[detail["区域"].eq(region)]
        fields = ["排柜单号","箱号","区域","始发港口","卸货港","船公司","港后拖车行","实际送货仓","ATD日期","卸货港ATA日期","ATA日期","实际送仓时间","月份","数据状态"]+(["实际还柜日期"] if include_return else [])+metrics
        st.dataframe(detail[[f for f in fields if f in detail]].round(1),hide_index=True,use_container_width=True)
        st.download_button("导出货柜明细 CSV",detail.to_csv(index=False).encode("utf-8-sig"),"transit_return_detail.csv" if include_return else "transit_detail.csv","text/csv")
    with tabs[0]:
        show_postport_diagnosis(period)
    tabs[2].download_button("导出月度平均时效 CSV",monthly.round(1).to_csv().encode("utf-8-sig"),"transit_return_monthly.csv" if include_return else "transit_monthly.csv","text/csv")
