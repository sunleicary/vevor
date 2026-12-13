import pandas as pd
import streamlit as st
from datetime import datetime
from zoneinfo import ZoneInfo

VIEWS = ["港后运营驾驶舱","今日运营待办","货柜全生命周期监控","未来14天运营压力预测","港后供应商运营分析","海外仓接收与送仓分析","LFD及异常费用风险"]
VERSION = 1

def calculate(df,today):
    d=df.copy()
    def raw(k):
        return d.get(k,pd.Series("",index=d.index,dtype=object))
    def dates(k):
        return pd.to_datetime(raw(k),errors="coerce",format="mixed").dt.normalize()
    def actual(k):
        x=dates(k)
        return x.where(x<=today)
    def names(k):
        return raw(k).fillna("").astype(str).str.strip().replace({"":"未填写","nan":"未填写","None":"未填写","null":"未填写"})
    eta=dates("统计日期_dt")
    ata=actual("ATA日期")
    unload=actual("目的港/站卸柜日期")
    avail=actual("可提柜时间")
    pick=actual("进口实际提箱时间")
    delivered=actual("实际送仓时间").fillna(actual("实际到海外仓日期"))
    returned=actual("实际还柜日期")
    booking=dates("约仓时间")
    due=dates("预计还柜时间")
    lfd=dates("LFD")
    valid=~names("是否退运").str.casefold().isin(["是","yes","true","1","退运"])
    active=valid & returned.isna()
    unpicked=active & pick.isna() & delivered.isna()
    d["阶段"]="到港状态待核实"
    d.loc[eta.ge(today),"阶段"]="预计到港/站"
    d.loc[ata.notna(),"阶段"]="已到港待卸柜"
    d.loc[unload.notna(),"阶段"]="已卸柜待确认可提"
    d.loc[avail.notna(),"阶段"]="已可提待约仓"
    d.loc[avail.notna() & booking.notna(),"阶段"]="已可提已约仓待提"
    d.loc[pick.notna(),"阶段"]="已提柜待送仓"
    d.loc[delivered.notna(),"阶段"]="已送仓待还空"
    d.loc[returned.notna(),"阶段"]="已还空"
    d.loc[~valid,"阶段"]="退运（排除）"
    d["未完结"]=active
    d["待提"]=unpicked & (ata.notna()|unload.notna()|avail.notna())
    d["待送"]=active & pick.notna() & delivered.isna()
    d["待还"]=active & delivered.notna()
    d["未来7天到港"]=unpicked & ata.isna() & unload.isna() & avail.isna() & eta.ge(today) & eta.lt(today+pd.Timedelta(days=7))
    d["LFD已超期"]=unpicked & lfd.lt(today)
    d["LFD今日到期"]=unpicked & lfd.eq(today)
    d["LFD未来3天"]=unpicked & lfd.gt(today) & lfd.le(today+pd.Timedelta(days=3))
    d["缺少LFD"]=d["待提"] & lfd.isna()
    d["可提未约仓"]=unpicked & avail.notna() & booking.isna()
    d["卸柜待反馈"]=unpicked & unload.notna() & avail.isna()
    d["送仓超期"]=active & delivered.isna() & booking.lt(today)
    d["还空超期"]=active & delivered.notna() & due.lt(today)
    d["今日计划送仓"]=valid & booking.eq(today)
    d["今日计划还空"]=valid & due.eq(today)
    d["今日实际提柜"]=valid & pick.eq(today)
    d["今日实际送仓"]=valid & delivered.eq(today)
    d["今日实际还空"]=valid & returned.eq(today)
    d["今日应送未送"]=d["今日计划送仓"] & active & delivered.isna()
    d["今日应还未还"]=d["今日计划还空"] & active
    d["今日送仓计划已完成"]=d["今日计划送仓"] & delivered.notna()
    d["今日还空计划已完成"]=d["今日计划还空"] & returned.notna()
    d["预测ETA"]=eta
    d["预约日期"]=booking
    d["还空计划日期"]=due
    d["供应商"]=names("港后拖车行")
    d["仓库"]=names("实际送货仓").where(names("实际送货仓").ne("未填写"),names("目的仓"))
    d["运营区域"]=names("运营区域选项")
    return d

RISKS=["LFD已超期","LFD今日到期","LFD未来3天","缺少LFD","可提未约仓","卸柜待反馈","送仓超期","还空超期","今日应送未送","今日应还未还"]
METRICS=["未完结","未来7天到港","待提","待送","待还","今日计划送仓","今日计划还空","今日实际提柜","今日实际送仓","今日实际还空"]

def details(d,key,height=400):
    cols=[c for c in ["排柜单号","箱号","运营区域","供应商","仓库","阶段","预测ETA","LFD","可提柜时间","进口实际提箱时间","预约日期","实际送仓时间","还空计划日期","实际还柜日期"] if c in d]
    st.dataframe(d[cols],hide_index=True,use_container_width=True,height=400)
    st.download_button("导出明细 CSV",d[cols].to_csv(index=False).encode("utf-8-sig"),"operations.csv",key=key)

def cards(d,fields):
    for start in range(0,len(fields),4):
        for col,f in zip(st.columns(4),fields[start:start+4]):
            col.metric(f,f"{int(d[f].sum()):,}")

def show(df,view,context):
    today=pd.Timestamp(datetime.now(ZoneInfo("America/New_York")).date())
    st.title(view)
    st.caption(f"运营日：{today.date()}（美东统一报表日） · 全量业务，不受ETA范围限制 · 台账缓存最长2小时")
    d=calculate(df,today)
    selected=st.multiselect("海外仓（空选为全部）",sorted(d["仓库"].unique()),key="cockpit_wh_"+context)
    if selected:
        d=d.loc[d["仓库"].isin(selected)]
    st.caption("未完结包含历史缺少还空记录的业务；缺失节点不代表实际未完成。风险指标可能重叠。")
    if view==VIEWS[0]:
        cards(d,METRICS)
        st.subheader("风险与待办")
        cards(d,RISKS)
        st.subheader("区域执行情况")
        st.dataframe(d.groupby("运营区域")[["未完结","待提","待送","待还","LFD已超期","LFD今日到期"]].sum(),use_container_width=True)
    elif view in (VIEWS[1],VIEWS[6]):
        cards(d,RISKS)
        st.info("费用仅为风险提示，不代表已发生费用；预计还柜时间不是经核实的免费用箱截止日。")
    elif view==VIEWS[2]:
        counts=d["阶段"].value_counts().rename("柜量")
        st.bar_chart(counts)
        stage=st.selectbox("查看阶段明细",["全部"]+counts.index.tolist(),key="stage_"+context)
        details(d if stage=="全部" else d.loc[d["阶段"].eq(stage)],"stage_export_"+context)
        st.info("POD、DO确认及正式预约状态待接入，当前按台账节点判断阶段。")
        return
    elif view==VIEWS[3]:
        days=pd.date_range(today,periods=14)
        future=d.loc[d["阶段"].isin(["预计到港/站","到港状态待核实"])]
        valid=d.loc[d["阶段"].ne("退运（排除）")]
        forecast=pd.DataFrame({"预计到港/站":future.groupby("预测ETA").size().reindex(days,fill_value=0),"台账预约送仓":valid.groupby("预约日期").size().reindex(days,fill_value=0),"台账计划还空":valid.groupby("还空计划日期").size().reindex(days,fill_value=0)})
        st.line_chart(forecast)
        st.dataframe(forecast,use_container_width=True)
        st.info("每日拖车与仓库产能待接入，暂不计算产能缺口；ETA不等于可提量。")
        day=st.selectbox("预计到港日期",days.tolist(),key="forecast_"+context)
        details(future.loc[future["预测ETA"].eq(day)],"forecast_export_"+context)
        return
    elif view in (VIEWS[4],VIEWS[5]):
        group="供应商" if view==VIEWS[4] else "仓库"
        cols=["未完结","待提","待送","待还","今日计划送仓","今日送仓计划已完成","今日实际送仓","今日计划还空","今日还空计划已完成","LFD已超期"]
        summary=d.groupby(group)[cols].sum()
        summary["今日送仓计划完成率"]=summary["今日送仓计划已完成"].div(summary["今日计划送仓"].replace(0,float("nan")))*100
        st.dataframe(summary,column_config={"今日送仓计划完成率":st.column_config.NumberColumn(format="%.1f%%")},use_container_width=True)
        st.info("每日产能、DO响应、POD及提柜计划待接入；送仓计划依据台账约仓时间。")
        choice=st.selectbox("查看明细",["全部"]+summary.index.tolist(),key="group_"+context)
        details(d if choice=="全部" else d.loc[d[group].eq(choice)],"group_export_"+context)
        return
    st.info("今日计划提柜、DO确认、电子POD、正式预约状态及每日产能：待接入。")
    fields=RISKS if view!=VIEWS[0] else METRICS+RISKS
    choice=st.selectbox("指标明细",fields,key="metric_"+context)
    details(d.loc[d[choice]],"metric_export_"+context)
