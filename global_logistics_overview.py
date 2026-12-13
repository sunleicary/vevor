import pandas as pd
import streamlit as st
from datetime import date

def summarize(df, year, cutoff, start_date=None, end_date=None):
    d = df.copy()
    def col(name):
        return d.get(name, pd.Series("", index=d.index))
    def dt(name):
        return pd.to_datetime(col(name), errors="coerce", format="mixed")
    if "ETDDATE" not in d or "ATD日期" not in d or "目的仓国家" not in d:
        raise ValueError("数据库缺少 ETDDATE、ATD日期或目的仓国家，请重新导入完整数据。")
    d = d.loc[dt("ETDDATE").dt.year.eq(year) & ~col("是否退运").fillna("").astype(str).str.strip().isin(["是","Yes","YES","1"])].copy()
    if start_date is not None and end_date is not None:
        d = d.loc[dt("ETDDATE").ge(pd.Timestamp(start_date)) & dt("ETDDATE").lt(pd.Timestamp(end_date)+pd.Timedelta(days=1))].copy()
    end = pd.Timestamp(cutoff) + pd.Timedelta(days=1)
    def occurred(name):
        return dt(name).lt(end)
    arrived = occurred("ATA日期") | occurred("卸货港ATA日期") | occurred("实际送仓时间")
    departed = occurred("ATD日期")
    d["运输状态"] = "待发运"
    d.loc[departed, "运输状态"] = "运输途中"
    d.loc[arrived, "运输状态"] = "已到港或到仓"
    aliases = {"AMERICA":"美国","USA":"美国","UNITED STATES":"美国","CANADA":"加拿大","CZECH REPUBLIC":"捷克","FRANCE":"法国","POLAND":"波兰","ITALY":"意大利","SPAIN":"西班牙","AUSTRALIA":"澳大利亚","UNITED KINGDOM":"英国","MEXICO":"墨西哥","CHINA":"中国"}
    d["国家"] = col("目的仓国家").fillna("").astype(str).str.strip().str.upper().replace(aliases).replace("", "未填写")
    states = ["已到港或到仓","运输途中","待发运"]
    summary = pd.crosstab(d["国家"], d["运输状态"]).reindex(columns=states, fill_value=0)
    summary.insert(0,"计划总柜量",summary.sum(axis=1))
    return d, summary.sort_values("计划总柜量",ascending=False)

def show_global_logistics(df):
    title_col, filter_col = st.columns([5, 1], vertical_alignment="center")
    title_col.title("全球物流指挥中心 V2.0")
    st.html("""<style>
    .st-key-global_command_kpis [data-testid="stMetricValue"] {font-size:1.45rem!important;line-height:1.15!important}
    .st-key-global_command_kpis [data-testid="stMetricLabel"] p {font-size:12px!important}
    .st-key-global_command_kpis [data-testid="stMetric"] {padding:0!important;gap:2px!important}
    .st-key-global_command_filters {max-width:900px}
    .st-key-global_command_filters [data-testid="stWidgetLabel"] p {font-size:12px!important;font-weight:550}
    .st-key-global_command_filters [data-baseweb="input"] {min-height:34px!important;border-radius:8px!important}
    .st-key-global_command_filters input {font-size:13px!important;font-variant-numeric:tabular-nums;padding-top:5px!important;padding-bottom:5px!important}
    .st-key-global_command_filters [data-testid="stNumberInput"] button {min-height:34px!important}
    </style>""")
    with filter_col.popover("筛选条件", use_container_width=True):
        a, b = st.columns([1, 2.15], vertical_alignment="bottom")
        year = a.number_input("发运年度", min_value=2000, max_value=2100, value=2026, step=1, help="按计划发运年度（ETDDATE）筛选")
        period = b.date_input("计划发运日期范围", value=(date(year,1,1),date(year,12,31)), min_value=date(year,1,1),max_value=date(year,12,31),key=f"global_period_{year}",format="YYYY/MM/DD",help="按 ETDDATE 统计，包含起止日期")
    from datetime import datetime
    from zoneinfo import ZoneInfo
    cutoff = datetime.now(ZoneInfo("America/New_York")).date()
    if not isinstance(period,(tuple,list)) or len(period)!=2:
        st.info("请选择完整的起止日期"); return
    try:
        d,s = summarize(df,year,cutoff,*period)
    except ValueError as e:
        st.error(str(e)); return
    if d.empty:
        st.info("当前年度没有符合条件的记录"); return
    missing = [c for c in ["ATA日期","卸货港ATA日期","实际送仓时间","是否退运"] if c not in df]
    if missing:
        st.warning("数据库缺少字段："+ "、".join(missing)+"；统计可能偏差，请重新导入完整数据。")
    colors = ["#64748b", "#15966b", "#3989d8", "#b7791f"]
    kpi_html = "".join(
        f'<div class="gtms-command-kpi"><span class="gtms-command-dot" style="background:{color}"></span><span class="gtms-command-label">{k}</span><strong style="color:{color}">{int(s[k].sum()):,}</strong></div>'
        for k, color in zip(s.columns, colors)
    )
    st.html("""<style>
    .gtms-command-strip{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));padding:8px 0;border-bottom:1px solid rgba(128,128,128,.22);gap:0}
    .gtms-command-kpi{display:flex;align-items:center;justify-content:center;gap:9px;padding:3px 12px;white-space:nowrap;font-variant-numeric:tabular-nums}
    .gtms-command-kpi+.gtms-command-kpi{border-left:1px solid rgba(128,128,128,.22)}
    .gtms-command-dot{width:7px;height:7px;border-radius:50%;flex:none}
    .gtms-command-label{font-size:13px;opacity:.85}
    .gtms-command-kpi strong{font-size:22px;line-height:1.15;letter-spacing:-.5px}
    @media(max-width:850px){.gtms-command-strip{grid-template-columns:repeat(2,minmax(0,1fr));row-gap:8px}.gtms-command-kpi:nth-child(3){border-left:0}}
    </style><div class="gtms-command-strip">"""+kpi_html+"</div>")
    show_global_map(s)
    st.caption("按目的仓国家及排柜单号统计；柜量非TEU。实际到港或送仓优先于实际离港；待发运仅表示缺少实际发运证据。")
    st.subheader("各国海柜运输状态")
    import altair as alt
    s = s.sort_values("计划总柜量", ascending=False, kind="stable")
    states_order = ["已到港或到仓","运输途中","待发运"]
    chart_data = s.reset_index().melt(id_vars=["国家","计划总柜量"], value_vars=states_order, var_name="运输状态", value_name="柜量")
    chart_data["状态顺序"] = chart_data["运输状态"].map({v:i for i,v in enumerate(states_order)})
    chart = alt.Chart(chart_data).mark_bar().encode(
        y=alt.Y("国家:N", sort=s.index.tolist(), title=None),
        x=alt.X("柜量:Q", stack="zero", title="海柜数量"),
        color=alt.Color("运输状态:N", scale=alt.Scale(domain=states_order, range=["#15966b","#3989d8","#d69a29"]), legend=alt.Legend(title=None)),
        order=alt.Order("状态顺序:Q", sort="ascending"),
        tooltip=["国家:N","运输状态:N",alt.Tooltip("柜量:Q",format=",d"),alt.Tooltip("计划总柜量:Q",format=",d")]
    ).properties(height=max(280, len(s)*32))
    st.altair_chart(chart,use_container_width=True)
    s["全球占比%"] = (100*s["计划总柜量"]/s["计划总柜量"].sum()).round(2)
    st.dataframe(s,use_container_width=True)
    st.download_button("下载国家汇总 CSV",s.to_csv().encode("utf-8-sig"),"global_logistics_summary.csv","text/csv")
    show_control_tower(d, cutoff, year)
    st.subheader("货柜明细")
    countries = st.multiselect("目的国家",s.index.tolist())
    states = st.multiselect("运输状态",["已到港或到仓","运输途中","待发运"])
    if countries: d=d[d["国家"].isin(countries)]
    if states: d=d[d["运输状态"].isin(states)]
    fields = ["排柜单号","箱号","国家","运输状态","始发港口","卸货港","船公司","ETDDATE","ATD日期","ATA日期","卸货港ATA日期","实际送仓时间"]
    st.dataframe(d[[c for c in fields if c in d]],hide_index=True,use_container_width=True)


def show_control_tower(d, cutoff, year):
    import pydeck as pdk
    d = d.copy()
    end = pd.Timestamp(cutoff) + pd.Timedelta(days=1)
    def dt(c):
        return pd.to_datetime(d.get(c,pd.Series("",index=d.index)),errors="coerce",format="mixed")
    def occurred(*cols):
        return pd.concat([dt(c).lt(end) for c in cols],axis=1).any(axis=1)
    def labels(c):
        return d.get(c,pd.Series("",index=d.index)).fillna("").astype(str).str.strip().replace("","未记录")
    tabs=st.tabs(["全链路","月度趋势","始发港","船公司","到港预测"])
    with tabs[0]:
        milestones=[("已提空箱",["出口实际提箱日期"]),("已装柜",["装柜完成时间"]),("已进港",["进港时间"]),("海运途中",["ATD日期"]),("已到卸货港",["卸货港ATA日期"]),("已到目的港/站",["ATA日期","目的港/站卸柜日期"]),("港后运输",["进口实际提箱时间"]),("已送仓",["实际送仓时间","实际到海外仓日期","到仓时间-海外仓"]),("已提空柜",["实际提空柜日期-车队","实际提空柜日期-海外仓"]),("已还空",["实际还柜日期"])]
        d["全链路阶段"]="待提箱/无实际节点"
        for stage,cols in milestones:
            d.loc[occurred(*cols),"全链路阶段"]=stage
        stages=["待提箱/无实际节点"]+[m[0] for m in milestones]
        table=pd.crosstab(d["国家"],d["全链路阶段"]).reindex(columns=stages,fill_value=0)
        st.bar_chart(table.sum().rename("柜量"))
        st.dataframe(table,use_container_width=True)
        st.caption("按截止日已记录的最靠后实际节点互斥归类；缺少铁路专属事件时不推断铁路在途。")
        missing=[c for _,cols in milestones for c in cols if c not in d]
        if missing: st.warning("缺失节点字段，需重新导入："+ "、".join(missing))
    with tabs[1]:
        countries=st.multiselect("月度趋势国家",sorted(d["国家"].unique()),key="tower_month_country")
        mask=d["国家"].isin(countries) if countries else pd.Series(True,index=d.index)
        plan=dt("ETDDATE"); actual=dt("ATD日期")
        monthly=pd.DataFrame({"计划发运":plan[mask & plan.dt.year.eq(year)].dt.month.value_counts(),"实际发运":actual[mask & actual.dt.year.eq(year) & actual.lt(end)].dt.month.value_counts()}).reindex(range(1,13)).fillna(0).astype(int)
        monthly.index=[f"{year}-{m:02d}" for m in monthly.index]
        st.line_chart(monthly); st.dataframe(monthly)
        st.caption("同一计划年度货柜队列；跨年度实际发运不计入本年度月度实际量。")
    for tab,field in [(tabs[2],"始发港口"),(tabs[3],"船公司")]:
        with tab:
            if field not in d: st.warning("缺少"+field+"，请重新导入完整源表")
            t=pd.crosstab(labels(field),d["运输状态"]).reindex(columns=["已到港或到仓","运输途中","待发运"],fill_value=0)
            t.insert(0,"总柜量",t.sum(axis=1))
            t["占比%"]=(100*t["总柜量"]/max(1,len(d))).round(2)
            t=t.sort_values("总柜量",ascending=False)
            st.bar_chart(t["总柜量"].head(15),horizontal=True)
            st.dataframe(t,use_container_width=True)
            st.download_button("导出"+field,t.to_csv().encode("utf-8-sig"),field+".csv",key="tower_"+field)
    with tabs[4]:
        eta=dt("ETA日期").fillna(dt("目的港预计卸柜时间")).fillna(dt("ETA（计算）")).fillna(dt("ETA(计算)"))
        pending=~occurred("ATA日期","目的港/站卸柜日期","实际送仓时间","实际到海外仓日期","实际还柜日期")
        start=pd.Timestamp(cutoff).normalize()+pd.Timedelta(days=1)
        forecast=pd.DataFrame(index=sorted(d["国家"].unique()))
        for n in [7,14,30]:
            forecast[f"未来{n}天"]=d.loc[pending & eta.ge(start) & eta.lt(start+pd.Timedelta(days=n))].groupby("国家").size()
        forecast["已逾期未确认到达"]=d.loc[pending & eta.lt(start)].groupby("国家").size()
        forecast["无ETA"]=d.loc[pending & eta.isna()].groupby("国家").size()
        forecast=forecast.fillna(0).astype(int)
        st.dataframe(forecast,use_container_width=True)
        st.bar_chart(forecast[["未来7天","未来14天","未来30天"]],stack=False)
        st.caption("累计窗口，不可相加；按目的港/站ETA计划预测，包含尚未发运货柜，并非实时船舶预测。")
        st.download_button("导出到港预测",forecast.to_csv().encode("utf-8-sig"),"arrival_forecast.csv")


def show_global_map(summary):
    import pydeck as pdk
    from pydeck.types import String
    st.markdown("**全球海柜运输分布地图**")
    cols=["计划总柜量","已到港或到仓","运输途中","待发运"]
    total=int(summary["计划总柜量"].sum())
    grouped=summary[cols].copy()
    coords={"美国":(-98,36),"加拿大":(-106,60),"捷克":(15.5,49.8),"法国":(2,46.5),"波兰":(19,52),"意大利":(12,42),"西班牙":(-4,40),"英国":(-2,54),"德国":(10,51),"荷兰":(5.3,52.1),"比利时":(4.7,50.8),"葡萄牙":(-8,39.5),"瑞士":(8,47),"奥地利":(14,47.5),"瑞典":(16,62),"挪威":(10,63),"芬兰":(26,64),"丹麦":(10,56),"爱尔兰":(-8,53),"希腊":(22,39),"澳大利亚":(134,-25),"墨西哥":(-102,18),"中国":(104,35)}
    offsets={"美国":[-15,0],"加拿大":[-15,-20],"墨西哥":[-15,35],"法国":[-12,8],"英国":[-12,-18],"西班牙":[-12,24],"捷克":[12,10],"波兰":[12,-18],"意大利":[12,30],"中国":[12,-15],"澳大利亚":[-15,10]}
    points=[]
    for country,row in grouped.iterrows():
        if country not in coords: continue
        n,done,transit,waiting=(int(row[c]) for c in cols)
        share=100*n/max(1,total)
        label=f"{country} {share:.2f}%"
        detail=f"{label}\n总柜量 {n:,}\n已运达 {done:,}\n运输途中 {transit:,}\n计划待发 {waiting:,}"
        offset=offsets.get(country,[10,0])
        points.append(dict(country=country,position=list(coords[country]),origin=[121.5,31.2],label=label,detail=detail,count=n,radius=5,offset=offset,anchor="end" if offset[0]<0 else "start"))
    if points:
        # Use literal strings for static TextLayer properties; pydeck treats bare string arrays as expressions.
        layers=[
            pdk.Layer("ArcLayer",[p for p in points if p["country"]!="中国"],get_source_position="origin",get_target_position="position",get_width=1,get_source_color=[230,150,50,100],get_target_color=[40,130,220,100]),
            pdk.Layer("ScatterplotLayer",points,get_position="position",get_radius="radius",radius_units="pixels",get_fill_color=[30,100,180,220],pickable=True),
            pdk.Layer("TextLayer",points,get_position="position",get_text="label",get_size=12,size_units="pixels",get_color=[20,35,55,255],get_text_anchor="anchor",get_alignment_baseline=String("center"),get_pixel_offset="offset",background=True,get_background_color=[255,255,255,245],background_padding=[4,3],font_settings={"sdf":False},character_set=String("auto"),font_family=String("Arial, Microsoft YaHei, PingFang SC, sans-serif"),pickable=True)
        ]
        st.pydeck_chart(pdk.Deck(layers=layers,initial_view_state=pdk.ViewState(latitude=25,longitude=10,zoom=1.15),map_style="https://basemaps.cartocdn.com/gl/positron-gl-style/style.json",tooltip={"text":"{detail}"}),height=410)
    # One horizontal row, with accessible native scrolling on narrow screens.
    from html import escape
    cards=[]
    for country,row in grouped.sort_values("计划总柜量",ascending=False).iterrows():
        n=int(row["计划总柜量"])
        done=int(row["已到港或到仓"])
        transit=int(row["运输途中"])
        waiting=int(row["待发运"])
        share=100*n/max(1,total)
        widths=[100*v/max(1,n) for v in (done,transit,waiting)]
        cards.append(f"""<article class="gtms-country-card">
          <div class="gtms-country-head"><strong>{escape(str(country))}</strong><span>{share:.2f}%</span></div>
          <div class="gtms-country-total">{n:,}<small> 柜</small></div>
          <div class="gtms-country-line"><span>已运达</span><b class="gtms-done">{done:,}</b></div>
          <div class="gtms-country-line"><span>运输途中</span><b class="gtms-transit">{transit:,}</b></div>
          <div class="gtms-country-line"><span>计划待发</span><b class="gtms-waiting">{waiting:,}</b></div>
          <div class="gtms-country-progress" aria-label="运输状态占比"><i style="width:{widths[0]:.4f}%;background:#15966b"></i><i style="width:{widths[1]:.4f}%;background:#3989d8"></i><i style="width:{widths[2]:.4f}%;background:#d69a29"></i></div>
        </article>""")
    st.html("""<style>
    .gtms-country-strip{display:flex;flex-wrap:nowrap;gap:12px;overflow-x:auto;padding:4px 2px 14px;scroll-snap-type:x proximity;scrollbar-width:thin}
    .gtms-country-card{box-sizing:border-box;flex:1 0 174px;min-width:174px;padding:14px;border:1px solid rgba(128,128,128,.30);border-radius:12px;background:rgba(128,128,128,.045);scroll-snap-align:start;font-variant-numeric:tabular-nums}
    .gtms-country-head,.gtms-country-line{display:flex;justify-content:space-between;align-items:center;gap:8px;white-space:nowrap}
    .gtms-country-head{font-size:15px}.gtms-country-head span{font-size:12px;font-weight:650;color:#3989d8}
    .gtms-country-total{font-size:27px;font-weight:700;letter-spacing:-.6px;margin:8px 0 10px;line-height:1.2}
    .gtms-country-total small{font-size:12px;font-weight:400;opacity:.7}
    .gtms-country-line{font-size:12px;line-height:1.9}.gtms-country-line span{opacity:.8}
    .gtms-done{color:#15966b}.gtms-transit{color:#3989d8}.gtms-waiting{color:#d69a29}
    .gtms-country-progress{display:flex;height:5px;border-radius:5px;overflow:hidden;background:rgba(128,128,128,.15);margin-top:10px}
    .gtms-country-progress i{display:block;height:100%}
    </style><section class="gtms-country-strip" tabindex="0" aria-label="各国家运营数据，横向滚动">"""+"".join(cards)+"</section>")
    unmapped=grouped.loc[~grouped.index.isin(coords)]
    if not unmapped.empty:
        st.warning("尚未配置地图坐标："+ "、".join(unmapped.index))
