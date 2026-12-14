import pandas as pd
import streamlit as st
from datetime import datetime
from zoneinfo import ZoneInfo
from operations_cockpit import calculate, details

VIEWS = ["全美物流网络数字孪生","区域运营数字孪生","海外仓作业数字孪生","海柜全生命周期数字孪生","运营预测与产能模拟"]
NODES = {"洛杉矶 LA/LB":(33.75,-118.22),"新泽西 NJ":(40.68,-74.14),"休斯顿 HOU":(29.73,-95.02),"萨凡纳 SAV":(32.13,-81.15),"芝加哥 CHI":(41.83,-87.73),"亚特兰大 ATL":(33.75,-84.39)}
FIELDS = ["未完结","待提","待送","待还","今日计划送仓","今日实际送仓","LFD已超期","LFD今日到期","LFD未来3天"]

def show(df, view):
    today = pd.Timestamp(datetime.now(ZoneInfo("America/New_York")).date())
    d = calculate(df.assign(运营区域选项=df["区域"]), today)
    d = d.loc[d["阶段"].ne("退运（排除）")].copy()
    d["LFD风险"] = d[["LFD已超期","LFD今日到期","LFD未来3天"]].any(axis=1)
    st.title("美国港后物流数字孪生中心")
    st.subheader(view)
    st.caption(f"{today.date()} 美东报表日 · 台账数据（缓存最长2小时），非实时GPS或码头状态。缺少实际节点须核实。")
    area = st.selectbox("运营区域", ["全部"]+list(NODES)+["其他区域"], key="twin_area")
    if area != "全部":
        d = d.loc[d["运营区域"].eq(area)]
    if view == VIEWS[2]:
        wh = st.selectbox("海外仓", ["全部"]+sorted(d["仓库"].unique()), key="twin_wh")
        if wh != "全部":
            d = d.loc[d["仓库"].eq(wh)]
    for col, field in zip(st.columns(5), ["未完结","待提","待送","待还","LFD风险"]):
        col.metric(field, int(d[field].sum()))
    if view == VIEWS[0]:
        summary = d.groupby("运营区域")[FIELDS+["LFD风险"]].sum()
        st.dataframe(summary, use_container_width=True)
        points = []
        for name,(lat,lon) in NODES.items():
            if name in summary.index:
                points.append({"lat":lat,"lon":lon,"size":max(1000,int(summary.loc[name,"未完结"])*1000)})
        if points:
            st.map(pd.DataFrame(points),size="size",color="#F97316")
        st.caption("地图为区域代表点，不是车辆或仓库实际坐标。CHI/ATL铁路来源分别为LA/LB与SAV。")
        st.dataframe(d.groupby(["运营区域","仓库"])[FIELDS].sum(),use_container_width=True)
    elif view == VIEWS[1]:
        st.dataframe(d.groupby(["运营区域","供应商","仓库"])[FIELDS].sum(),use_container_width=True)
        st.bar_chart(d.groupby("供应商")[["待提","待送","待还"]].sum())
    elif view == VIEWS[2]:
        st.dataframe(d.groupby("仓库")[FIELDS].sum(),use_container_width=True)
        st.bar_chart(d.groupby("仓库")[["今日计划送仓","今日实际送仓","待还"]].sum())
        st.info("卸柜、月台、实际接收产能及POD状态尚未接入，不以送仓记录推断卸柜完成。")
    elif view == VIEWS[3]:
        term = st.text_input("排柜单号或箱号")
        if not term:
            st.info("输入排柜单号或箱号查询全生命周期。")
            return
        mask = d["排柜单号"].astype(str).str.contains(term,case=False,regex=False)
        if "箱号" in d:
            mask |= d["箱号"].astype(str).str.contains(term,case=False,regex=False)
        matches = d.loc[mask]
        if matches.empty:
            st.warning("无匹配货柜")
            return
        order = st.selectbox("排柜单号",matches["排柜单号"].tolist())
        row = matches.loc[matches["排柜单号"].eq(order)].iloc[0]
        st.write("当前阶段："+row["阶段"])
        for field in ["ATD日期","ATA日期","目的港/站卸柜日期","可提柜时间","进口实际提箱时间","实际送仓时间","实际还柜日期","LFD"]:
            value = row.get(field)
            st.write(field, "— 未记录" if pd.isna(value) or not str(value).strip() else str(value))
        details(matches.loc[matches["排柜单号"].eq(order)],"twin_single")
        return
    else:
        days = pd.date_range(today,periods=14)
        future = d.loc[d["阶段"].isin(["预计到港/站","到港状态待核实"])]
        demand = future.groupby("预测ETA").size().reindex(days,fill_value=0)
        capacity = st.number_input("假设每日处理产能（柜）",min_value=0,value=100,step=1)
        backlog = []
        for n in demand:
            backlog.append(max(0,(backlog[-1] if backlog else 0)+int(n)-capacity))
        forecast = pd.DataFrame({"预计到港/站":demand,"假设产能":capacity,"模拟积压":backlog})
        st.line_chart(forecast)
        st.dataframe(forecast,use_container_width=True)
        st.caption("情景模拟：初始积压为0，ETA即需求，未考虑释放、预约及运输约束；非真实承诺产能。")
        details(future.loc[future["预测ETA"].isin(days)],"twin_forecast")
        return
    stage = st.selectbox("阶段下钻",["全部"]+sorted(d["阶段"].unique()),key="twin_stage")
    details(d if stage=="全部" else d.loc[d["阶段"].eq(stage)],"twin_detail")
