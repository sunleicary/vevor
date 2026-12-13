"""US destination-centric arrival monitoring; one ETA cohort for all views."""
from datetime import date
import pandas as pd
import streamlit as st

NODES = {
    "洛杉矶/长滩港": (33.75,-118.22,r"洛杉矶|长滩|los[ _-]*angeles|long[ _-]*beach|\bUSLAX\b|\bUSLGB\b|\bLAX\b|\bLGB\b"),
    "纽约/新泽西港": (40.68,-74.15,r"纽约|新泽西|new[ _-]*york|new[ _-]*jersey|newark|elizabeth|\bUSNYC\b|\bUSEWR\b|\bNYC\b"),
    "萨凡纳港": (32.13,-81.15,r"萨凡纳|savannah|\bUSSAV\b|\bSAV\b"),
    "休斯顿港": (29.73,-95.26,r"休斯顿|houston|\bUSHOU\b|\bHOU\b"),
    "芝加哥铁路站": (41.79,-87.72,r"芝加哥|chicago|\bUSCHI\b|\bCHI\b"),
    "亚特兰大铁路站": (33.75,-84.43,r"亚特兰大|atlanta|\bUSATL\b|\bATL\b"),
}

CANADA_NODES = {
    "温哥华港": (49.29,-123.11,r"温哥华|vancouver|\bCAVAN\b"),
    "鲁珀特王子港": (54.31,-130.32,r"鲁珀特|prince[ _-]*rupert|\bCAPRR\b"),
    "蒙特利尔港": (45.51,-73.55,r"蒙特利尔|montreal|montréal|\bCAMTR\b"),
    "哈利法克斯港": (44.65,-63.57,r"哈利法克斯|halifax|\bCAHAL\b"),
    "多伦多铁路站": (43.75,-79.4,r"多伦多|toronto|\bCATOR\b"),
    "卡尔加里铁路站": (51.04,-114.07,r"卡尔加里|calgary|\bCACAL\b"),
}
CANADA_COUNTRIES = {"加拿大","ca","can","canada"}
AU_NODES = {
    "悉尼港": (-33.96,151.21,r"悉尼|雪梨|sydney|botany|\bAUSYD\b|\bAUBTB\b"),
    "墨尔本港": (-37.83,144.91,r"墨尔本|melbourne|\bAUMEL\b"),
    "布里斯班港": (-27.38,153.17,r"布里斯班|brisbane|\bAUBNE\b"),
    "弗里曼特尔港": (-32.05,115.74,r"弗里曼特尔|fremantle|\bAUFRE\b"),
    "阿德莱德港": (-34.78,138.48,r"阿德莱德|adelaide|\bAUADL\b"),
    "达尔文港": (-12.48,130.88,r"达尔文|darwin|\bAUDRW\b"),
}
MX_NODES = {
    "曼萨尼约港": (19.06,-104.30,r"曼萨尼约|曼萨尼尤|manzanillo|\bMXZLO\b"),
    "拉萨罗卡德纳斯港": (17.94,-102.18,r"拉萨罗|l[aá]zaro[ _-]*c[aá]rdenas|\bMXLZC\b"),
    "韦拉克鲁斯港": (19.21,-96.14,r"韦拉克鲁斯|维拉克鲁斯|veracruz|\bMXVER\b"),
    "阿尔塔米拉港": (22.48,-97.87,r"阿尔塔米拉|altamira|\bMXATM\b"),
    "恩塞纳达港": (31.85,-116.63,r"恩塞纳达|ensenada|\bMXESE\b"),
    "墨西哥城铁路站": (19.43,-99.13,r"墨西哥城|mexico[ _-]*city|ciudad[ _-]*de[ _-]*m[eé]xico|\bMXMEX\b"),
    "蒙特雷铁路站": (25.69,-100.32,r"蒙特雷|monterrey|\bMXMTY\b"),
}
EU_NODES = {
    "费利克斯托港": (51.95,1.31,r"felixstowe|费利克斯托|GBFXT"),
    "南安普敦港": (50.9,-1.4,r"southampton|南安普敦|南安普顿|GBSOU"),
    "伦敦门户港": (51.51,0.48,r"london gateway|伦敦门户|GBLGP"),
    "利物浦港": (53.45,-3.02,r"liverpool|利物浦|GBLIV"),
    "鹿特丹港": (51.95,4.14,r"rotterdam|鹿特丹|NLRTM"),
    "安特卫普港": (51.27,4.32,r"antwerp|antwerpen|安特卫普|BEANR"),
    "汉堡港": (53.53,9.96,r"hamburg|汉堡|DEHAM"),
    "不来梅哈芬港": (53.55,8.57,r"bremerhaven|不来梅哈芬|DEBRV"),
    "勒阿弗尔港": (49.48,0.12,r"le havre|勒阿弗尔|FRLEH"),
    "马赛福斯港": (43.42,4.86,r"marseille|fos sur mer|马赛|FRMRS|FRFOS"),
    "格但斯克港": (54.4,18.68,r"gdansk|gdańsk|格但斯克|PLGDN"),
    "格丁尼亚港": (54.53,18.55,r"gdynia|格丁尼亚|PLGDY"),
    "热那亚港": (44.4,8.92,r"genoa|genova|热那亚|ITGOA"),
    "拉斯佩齐亚港": (44.1,9.84,r"la spezia|拉斯佩齐亚|ITSPE"),
    "的里雅斯特港": (45.63,13.77,r"trieste|的里雅斯特|ITTRS"),
    "巴塞罗那港": (41.35,2.16,r"barcelona|巴塞罗那|ESBCN"),
    "瓦伦西亚港": (39.44,-0.32,r"valencia|瓦伦西亚|ESVLC"),
    "阿尔赫西拉斯港": (36.13,-5.43,r"algeciras|阿尔赫西拉斯|ESALG"),
    "比雷埃夫斯港": (37.94,23.63,r"piraeus|比雷埃夫斯|GRPIR"),
    "布拉格铁路站": (50.08,14.43,r"prague|praha|布拉格|CZPRG"),
    "杜伊斯堡铁路站": (51.45,6.75,r"duisburg|杜伊斯堡|DEDUI"),
    "华沙铁路站": (52.23,21.01,r"warsaw|warszawa|华沙|PLWAW"),
}
COUNTRY_NODES = {"US":NODES,"CA":CANADA_NODES,"AU":AU_NODES,"MX":MX_NODES,"EU":EU_NODES}
COUNTRY_LABELS = {"US":"美国","CA":"加拿大","AU":"澳洲","MX":"墨西哥","EU":"欧洲与英国"}
COUNTRY_ALIASES = {"US":{"美国","us","usa","america","united states","united states of america"},"CA":CANADA_COUNTRIES,"AU":{"澳洲","澳大利亚","au","aus","australia"},"MX":{"墨西哥","mx","mex","mexico","méxico"}}
from arrival_europe_config import EU_ALIAS_TO_COUNTRY
COUNTRY_ALIASES["EU"] = set(EU_ALIAS_TO_COUNTRY)



def build_arrivals(frame, today, country="US"):
    nodes = COUNTRY_NODES[country]
    z=frame.copy()
    def txt(col):
        return z.get(col,pd.Series("",index=z.index)).fillna("").astype(str).str.strip()
    def dt(col):
        return pd.to_datetime(txt(col),errors="coerce",format="mixed").dt.normalize()
    z=z.loc[txt("目的仓国家").str.casefold().isin(COUNTRY_ALIASES[country])].copy()
    calc=dt("ETA（计算）").fillna(dt("ETA(计算)"))
    z["统计日期"]=dt("ETA日期").fillna(dt("目的港预计卸柜时间")).fillna(calc)
    z["日期来源"]="ETA日期"
    z.loc[dt("ETA日期").isna(),"日期来源"]="目的港预计卸柜时间"
    z.loc[dt("ETA日期").isna() & dt("目的港预计卸柜时间").isna(),"日期来源"]="ETA（计算）"
    z.loc[z["统计日期"].isna(),"日期来源"]="缺失"
    z["实际到港/站"]=dt("ATA日期")
    z["实际海运到港"]=dt("卸货港ATA日期")
    z["实际卸柜"]=dt("目的港/站卸柜日期")
    z["已到港/站"]=z["实际到港/站"].le(today)
    z["已卸柜"]=z["实际卸柜"].le(today)
    z["已提柜"]=dt("进口实际提箱时间").le(today)
    z["已送仓"]=dt("实际送仓时间").fillna(dt("实际到海外仓日期")).le(today)
    z["已还空"]=dt("实际还柜日期").le(today)
    z["逾期未记录到港"]=z["统计日期"].lt(today)&~z["已到港/站"]
    z["预计到港/站"]=z["统计日期"].ge(today)&~z["已到港/站"]
    z["缺少ETA且未记录到港"]=z["统计日期"].isna()&~z["已到港/站"]
    z["到港状态"]="已实际到港/站"
    z.loc[z["预计到港/站"],"到港状态"]="预计到港/站"
    z.loc[z["逾期未记录到港"],"到港状态"]="ETA已过，未记录到港"
    z.loc[z["缺少ETA且未记录到港"],"到港状态"]="缺少ETA"
    z["最终港/站"]="其他/待核实"
    dest=txt("目的地")
    hits=pd.DataFrame({name:dest.str.contains(pattern,case=False,regex=True) for name,(_,_,pattern) in nodes.items()},index=z.index)
    for name in nodes:
        z.loc[hits[name]&hits.sum(axis=1).eq(1),"最终港/站"]=name
    return z


def render_europe_map(summary):
    """Offline schematic of Europe and the UK; not a geographic boundary dataset."""
    import html
    import math
    # Simplified hand-drawn coastlines in lon/lat; no external basemap.
    outlines = [
        [(-9.5,36.9),(-9.3,43),(-8,43.8),(-1.5,43.4),(-1.8,46.2),(-4.8,48.5),(-1.6,49.7),(2,51.1),(4.5,53.4),(8.5,54.9),(8.1,57.6),(10.6,57.8),(12.6,55.4),(14.2,54.2),(19,54.9),(21,56.1),(24,57.5),(28,59.5),(31,60),(32,55),(34,50),(30,46),(28,44),(28,41.9),(25,40.8),(24,38),(22,36),(21,39),(19,41),(18,43),(15,45.7),(13,45.6),(12,44),(16,41),(18,40),(16,39),(15,38),(13,41),(10,44),(7.5,43.5),(4,43),(3,42.5),(0,40.5),(-0.4,38),(-5.5,36),(-9.5,36.9)],
        [(5,58),(5,61),(9,63),(12,66),(18,69),(25,71),(31,70),(29,65),(25,60),(22,60),(19,64),(17,61),(18,58),(14,55.5),(12,57),(11,60),(8,58)],
        [(-5.7,50),(-3,50.2),(1.4,51.2),(0.5,53),(-1,55),(-2,57),(-3,58.7),(-5.6,58.5),(-6,56),(-4.5,54.8),(-5.2,52),(-5.7,50)],
        [(-10.5,51.5),(-9.8,54.4),(-7.5,55.4),(-5.5,54.6),(-6,52),(-8,51.4)],
        [(8.1,41.3),(9.7,41.2),(9.5,39),(8.3,39)],[(8.5,43),(9.5,42.8),(9.4,41.4),(8.6,41.5)],
        [(12.4,38),(15.5,38.2),(14.8,36.7)],[(23.3,35.6),(26.3,35.5),(25.5,35)],
        [(-24.5,63.5),(-23,66),(-17,66.5),(-13.5,65),(-16,63.5),(-21,63.2)],
    ]
    def project(lon, lat):
        return 35+(lon+25)*13.0, 25+(72-lat)*14.0
    land = []
    for polygon in outlines:
        coords = [project(lon,lat) for lon,lat in polygon]
        land.append('<polygon points="'+' '.join(f"{x:.1f},{y:.1f}" for x,y in coords)+'" fill="#dce6ed" stroke="#9eb1c2" stroke-width="1.2"/>')
    active = [name for name in EU_NODES if int(summary.loc[name,"总柜量"]) > 0]
    show_zero = st.checkbox("显示零柜量节点", value=False, key="eu_map_zero_nodes")
    names = list(EU_NODES) if show_zero else active
    dots = []
    for name in names:
        lat,lon,_ = EU_NODES[name]
        x,y = project(lon,lat)
        total = int(summary.loc[name,"总柜量"])
        arrived = int(summary.loc[name,"已到港/站"])
        overdue = int(summary.loc[name,"逾期未记录到港"])
        color = ("#2877b8" if name.endswith("铁路站") else "#d97736") if total else "#929da7"
        radius = min(12, 4+math.sqrt(total)*0.5)
        detail = html.escape(f"{name} | 总柜量 {total} | 已到 {arrived} | 未记录到港 {total-arrived} | ETA已过 {overdue}")
        dots.append(f'<g><title>{detail}</title><circle cx="{x:.1f}" cy="{y:.1f}" r="{radius:.1f}" fill="{color}" stroke="white" stroke-width="1.5"/><text x="{x:.1f}" y="{y-radius-3:.1f}" text-anchor="middle" font-size="11" font-weight="700" fill="#20364a" stroke="#f7fafc" stroke-width="2.5" paint-order="stroke">{html.escape(name)} {total:,}</text></g>')
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 825 565" width="100%" role="img" aria-label="欧洲与英国静态地理示意图" style="display:block;background:#f1f6fa;border:1px solid #d8e3ec;border-radius:8px">'+''.join(land)+''.join(dots)+'</svg>'
    st.markdown(svg, unsafe_allow_html=True)
    st.caption("欧洲与英国静态示意图（非精确国界） · 橙色：海运港口 · 蓝色：铁路站 · 灰色：零柜量节点。悬停查看节点柜量。")
    unknown = int(summary.loc["其他/待核实","总柜量"])
    st.caption(f"未识别目的地：{unknown:,} 柜（不绘制，仍计入总量）。")
    with st.expander("港口与铁路节点统计表"):
        st.dataframe(summary.reset_index(),hide_index=True,use_container_width=True)


def render_schematic(summary, country="US"):
    """Static geographic image background and live overlay cards; no map service."""
    if country == "EU":
        render_europe_map(summary)
        return
    if country in ("AU", "MX"):
        st.dataframe(summary[["总柜量","已到港/站","未记录实际到港/站"]].reset_index(),hide_index=True,use_container_width=True)
        st.caption("按目的地识别港/站；未匹配或多重匹配归入其他/待核实。")
        return
    import html
    outline = "M38,24 L370,24 L380,28 L412,34 L451,32 L494,49 L508,62 L526,89 L515,107 L565,98 L568,89 L590,89 L614,72 L654,72 L681,43 L699,47 L699,64 L708,74 L671,88 L662,104 L672,112 L625,123 L613,145 L606,139 L600,165 L603,185 L596,194 L563,210 L536,235 L536,252 L551,289 L547,310 L538,310 L518,277 L520,269 L508,253 L491,256 L475,247 L437,250 L439,262 L421,262 L393,255 L376,258 L346,278 L343,292 L346,302 L324,296 L300,259 L282,255 L275,264 L265,261 L252,244 L234,231 L213,231 L213,236 L180,236 L135,219 L107,222 L90,204 L65,197 L19,128 L21,108 L18,99 L25,66 L16,34 L35,36 L41,47 L44,44 Z"
    positions = {
        "洛杉矶/长滩港": ("2%", "46%", False),
        "纽约/新泽西港": ("77%", "7%", False),
        "萨凡纳港": ("77%", "67%", False),
        "休斯顿港": ("29%", "71%", False),
        "芝加哥铁路站": ("48%", "7%", True),
        "亚特兰大铁路站": ("54%", "43%", True),
    }
    if country == "CA":
        # Natural Earth 1:110m public-domain country geometry, projected to EPSG:3347 and simplified.
        outline = "M207,236 L201,220 L195,213 L197,184 L206,175 L206,140 L196,140 L193,123 L241,74 L246,86 L270,90 L271,99 L277,96 L274,102 L294,115 L291,122 L307,131 L317,123 L328,133 L339,128 L343,138 L349,125 L343,117 L347,104 L368,138 L371,118 L382,122 L385,137 L373,142 L350,176 L344,199 L353,213 L395,224 L411,251 L414,240 L406,226 L417,209 L405,195 L401,169 L415,165 L432,170 L446,187 L451,168 L473,190 L496,192 L512,203 L501,226 L474,239 L461,272 L483,244 L495,263 L503,264 L510,259 L511,249 L518,254 L495,285 L498,270 L485,276 L477,264 L469,264 L463,286 L446,291 L408,325 L405,297 L372,278 L280,264 L207,236 Z M385,173 L383,168 L388,167 Z M375,84 L354,82 L347,64 L360,76 L377,76 Z M515,208 L517,221 L533,216 L545,231 L536,227 L534,236 L514,242 L511,217 Z M373,148 L393,161 L383,159 L376,168 L370,165 Z M380,101 L410,104 L418,111 L415,116 L438,121 L439,136 L424,132 L441,148 L442,153 L428,150 L441,159 L407,150 L396,153 L409,144 L407,127 L387,114 L372,117 L359,109 L362,92 L367,89 L368,99 L375,89 Z M349,87 L358,89 L349,103 L346,96 Z M301,59 L311,53 L316,54 L312,61 Z M185,183 L192,182 L186,195 Z M335,46 L342,51 L342,58 L334,53 Z M203,238 L194,231 L191,211 L200,221 Z M291,69 L306,83 L282,93 L280,84 Z M325,63 L327,78 L315,79 L317,74 L307,69 L314,62 L323,73 Z M323,92 L332,116 L327,125 L318,120 L298,119 L292,106 L305,107 L293,101 L299,98 L292,93 L306,85 L305,89 L316,91 L317,101 Z M331,98 L337,88 L343,90 L339,108 Z M343,67 L343,80 L339,81 L336,69 Z M350,38 L354,33 L360,40 L359,56 L353,56 Z M355,28 L372,15 L385,17 L375,70 L359,70 L361,59 L366,61 L361,41 L368,38 L360,39 Z M339,116 L343,127 L334,121 Z M483,238 L491,236 L498,238 L489,239 Z M496,261 L498,259 L506,256 L504,261 Z"
        positions = {
            "鲁珀特王子港": ("1%", "9%", False),
            "温哥华港": ("1%", "61%", False),
            "卡尔加里铁路站": ("25%", "40%", True),
            "多伦多铁路站": ("49%", "66%", True),
            "蒙特利尔港": ("55%", "13%", False),
            "哈利法克斯港": ("78%", "46%", False),
        }
    country_label = COUNTRY_LABELS[country]
    cards=[]
    for name,(left,top,rail) in positions.items():
        total=int(summary.loc[name,"总柜量"])
        arrived=int(summary.loc[name,"已到港/站"])
        cards.append(
            f'<div class="gtms-map-card" style="left:{left};top:{top};border-top-color:{"#2877b8" if rail else "#d97736"}">'
            f'<div class="gtms-map-name">{html.escape(name)}</div>'
            f'<div>总柜量 <b>{total:,}</b></div>'
            f'<div class="gtms-map-arrived">已到 <b>{arrived:,}</b></div>'
            f'<div class="gtms-map-transit">在途 <b>{total-arrived:,}</b></div></div>'
        )
    map_transform = "translate(-125 -10) scale(1.35 1.02)" if country == "CA" else "translate(0 8)"
    svg=f'<svg viewBox="0 0 730 340" preserveAspectRatio="xMidYMid meet" role="img" aria-label="{country_label}地理背景" xmlns="http://www.w3.org/2000/svg"><defs><linearGradient id="gtmsLand" x1="0" x2="0" y1="0" y2="1"><stop stop-color="#e4ebf0"/><stop offset="1" stop-color="#d2dee8"/></linearGradient></defs><path d="{outline}" fill="url(#gtmsLand)" stroke="#a3b6c6" stroke-width="1.4" transform="{map_transform}"/></svg>'
    st.markdown(
        '<style>'
        '.gtms-static-map{position:relative;width:100%;height:340px;overflow:hidden;border:1px solid #d8e3ec;border-radius:8px;background:linear-gradient(155deg,#f8fbfd,#edf4f9)}'
        '.gtms-static-map svg{position:absolute;inset:0;width:100%;height:100%}'
        '.gtms-map-card{position:absolute;box-sizing:border-box;width:21%;padding:7px 9px;border:1px solid #d7e1e9;border-top:3px solid;background:rgba(255,255,255,.96);border-radius:6px;box-shadow:0 2px 8px rgba(27,54,77,.09);font-size:14px;line-height:1.35;color:#34485d}'
        '.gtms-map-name{font-weight:700;color:#17365a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}'
        '.gtms-map-card>div:not(:first-child){display:flex;justify-content:space-between;gap:4px}'
        '.gtms-map-arrived{color:#16814b}.gtms-map-transit{color:#b66b1f}'
        '</style><div class="gtms-static-map">'+svg+''.join(cards)+'</div>',
        unsafe_allow_html=True,
    )
    st.caption(("加拿大真实地理轮廓 · Natural Earth 公共领域地理数据（低分辨率）" if country == "CA" else "静态美国地理示意图") + " · 数字来自当前筛选数据 · 橙色为海运港口，蓝色为铁路站场。")



def show_vessel_schedule(rows, today):
    st.subheader("船舶到港与铁路到站计划")
    st.caption("按目的仓物流区域统计，沿用左侧ETA、区域及港后拖车商筛选；不受上方最终港/站下钻影响。海运到港日期可能在统计窗口之外。")
    v=rows.copy()
    def clean(field):
        return v.get(field,pd.Series("",index=v.index)).fillna("").astype(str).str.strip().replace("", "未记录")
    for field in ["目的仓物流区域","卸货港","船公司","实际船名","实际航次"]:
        v[field]=clean(field)
    regions=v["目的仓物流区域"]
    selected=st.selectbox("目的地海外仓区域",["全部海外仓区域"]+sorted(regions.unique().tolist()),key="vessel_warehouse_region")
    if selected!="全部海外仓区域":
        v=v.loc[regions.eq(selected)].copy()
    rail=v["目的仓物流区域"].str.contains(r"芝加哥|亚特兰大|chicago|atlanta",case=False,regex=True)
    date_fields=["卸货港ETA日期","卸货港ATA日期","目的港预计卸柜时间","目的港/站卸柜日期"]
    for field in date_fields:
        parsed=pd.to_datetime(v.get(field,pd.Series("",index=v.index)),errors="coerce",format="mixed").dt.normalize()
        v[field]=parsed.dt.strftime("%Y-%m-%d").fillna("未记录")
        if field in date_fields[2:]:
            v.loc[~rail,field]="不适用"
    v["海运到港状态"]="未记录实际到港"
    v.loc[pd.to_datetime(v["卸货港ATA日期"],errors="coerce").le(today),"海运到港状态"]="已实际到港"
    keys=["目的仓物流区域","船公司","实际船名","实际航次","卸货港"]+date_fields+["海运到港状态"]
    schedule=v.groupby(keys,dropna=False)["排柜单号"].nunique().reset_index(name="柜量")
    schedule["_sort"]=pd.to_datetime(schedule["卸货港ETA日期"],errors="coerce")
    schedule["_actual_sort"]=pd.to_datetime(schedule["卸货港ATA日期"],errors="coerce")
    schedule=schedule.sort_values(["目的仓物流区域","_sort","_actual_sort","船公司","实际船名","实际航次"],na_position="last").drop(columns=["_sort","_actual_sort"])
    st.metric("当前海外仓区域业务柜量",f"{v['排柜单号'].nunique():,}")
    st.caption("同一船名、航次、卸货港及日期组合汇总；日期不同则分行，避免用单一日期覆盖不同货柜。缺少船名、航次或港口的记录保留为未记录。")
    st.dataframe(schedule,hide_index=True,use_container_width=True)
    st.download_button("下载船舶到港与铁路到站计划 CSV",schedule.to_csv(index=False).encode("utf-8-sig"),"vessel_arrival_schedule.csv","text/csv")
    with st.expander("查看船舶对应货柜明细"):
        fields=["排柜单号","箱号"]+keys+["目的地","港后拖车行","统计日期"]
        st.dataframe(v[[k for k in fields if k in v]],hide_index=True,use_container_width=True)
        st.download_button("下载船舶货柜明细 CSV",v[[k for k in fields if k in v]].to_csv(index=False).encode("utf-8-sig"),"vessel_container_details.csv","text/csv")

def build_vessel_alerts(rows, today, tolerance=1):
    keys=["船公司","实际船名","实际航次","卸货港"]
    v=rows.copy()
    for k in keys:
        v[k]=v.get(k,pd.Series("",index=v.index)).fillna("").astype(str).str.strip().str.upper()
    valid=v[keys].apply(lambda c: ~c.isin(["","NAN","NONE","未记录","-"])).all(axis=1)
    missing_identity=int((~valid).sum())
    v=v.loc[valid].copy()
    v["_eta"]=pd.to_datetime(v.get("卸货港ETA日期",pd.Series("",index=v.index)),errors="coerce",format="mixed").dt.normalize()
    v["_ata"]=pd.to_datetime(v.get("卸货港ATA日期",pd.Series("",index=v.index)),errors="coerce",format="mixed").dt.normalize()
    result=[]
    for identity,g in v.groupby(keys):
        etas=g["_eta"].dropna().unique()
        atas=g.loc[g["_ata"].le(today),"_ata"].dropna().unique()
        eta=pd.Timestamp(etas[0]) if len(etas)==1 else pd.NaT
        ata=pd.Timestamp(atas[0]) if len(atas)==1 else pd.NaT
        days=None
        if len(etas)!=1 or len(atas)>1 or g["_ata"].gt(today).any():
            status="数据待核实"
        else:
            days=( (ata if pd.notna(ata) else today)-eta).days
            status=("延误到港" if days>tolerance else "正常到港") if pd.notna(ata) else ("逾期未确认到港" if days>tolerance else "计划到港")
        result.append(dict(zip(keys,identity)) | {"计划到港ETA":eta,"实际到港ATA":ata,"到港偏差天数":days,"涉及柜量":g["排柜单号"].nunique(),"船舶状态":status})
    return pd.DataFrame(result,columns=keys+["计划到港ETA","实际到港ATA","到港偏差天数","涉及柜量","船舶状态"]),missing_identity


def vessel_port_groups(vessels, country="US"):
    port_groups=[
        ("洛杉矶/长滩港",NODES["洛杉矶/长滩港"][2]),
        ("纽约/新泽西港",NODES["纽约/新泽西港"][2]),
        ("萨凡纳港",NODES["萨凡纳港"][2]),
        ("休斯顿港",NODES["休斯顿港"][2]),
    ]
    if country != "US":
        port_groups = [(name, values[2]) for name, values in COUNTRY_NODES[country].items() if name.endswith("港")]
    port_names=vessels["卸货港"].fillna("").astype(str)
    assigned=pd.Series(False,index=vessels.index)
    groups=[]
    for name,pattern in port_groups:
        mask=port_names.str.contains(pattern,case=False,regex=True)&~assigned
        groups.append((name,mask))
        assigned |= mask
    groups.append(("其他卸货港",~assigned))
    return groups


def build_carrier_share(rows):
    carriers = rows.get("船公司", pd.Series("", index=rows.index, dtype="object"))
    carriers = carriers.fillna("").astype(str).str.strip().str.upper()
    missing = carriers.isin(["", "NAN", "NONE", "NULL", "N/A", "-", "未记录"])
    share = carriers.mask(missing, "未记录").value_counts().rename_axis("航司").reset_index(name="柜量")
    share["占比"] = share["柜量"].div(len(rows)) * 100
    return share.sort_values(["柜量", "航司"], ascending=[False, True]).reset_index(drop=True)


def default_arrival_eta_range(today):
    today = pd.Timestamp(today)
    return (
        today.replace(day=1).date(),
        (today + pd.offsets.MonthEnd(0)).date(),
    )


def show_arrival_workbench(frame, eta_range=None, eta_enabled=True, country="US"):
    nodes = COUNTRY_NODES[country]
    country_label = COUNTRY_LABELS[country]
    today=pd.Timestamp(date.today())
    header, date_col = st.columns([3, 2], vertical_alignment="center")
    header.markdown("""<style>
[data-testid="stMain"]:has(.arrival-page-title) {font-size:14px}
[data-testid="stMain"]:has(.arrival-page-title) :is(h1,h2,h3,h4,h5,h6,p,label,button,[role="tab"],[data-baseweb="select"],[data-baseweb="select"] span,[data-testid="stMetricValue"],[data-testid="stMetricValue"] div,[data-testid="stMetricLabel"] p,[data-testid="stCaptionContainer"] p) {font-size:14px!important;line-height:1.5!important}
[data-testid="stMain"]:has(.arrival-page-title) .arrival-page-title {font-size:20px!important;font-weight:700;line-height:1.45;color:inherit;margin:0 0 4px}
[data-testid="stMain"]:has(.arrival-page-title) [data-testid="stMetricValue"] {font-weight:700!important;min-height:22px!important}
[data-testid="stMain"]:has(.arrival-page-title) [data-testid="stMetricLabel"] {min-height:22px!important}
[data-testid="stMain"]:has(.arrival-page-title) [data-testid="stMetric"] {padding:8px 10px!important;border-radius:6px!important}
[data-testid="stMain"]:has(.arrival-page-title) [data-testid="stVerticalBlock"] {gap:.5rem!important}
[data-testid="stMain"]:has(.arrival-page-title) [data-testid="stTabs"] button {padding:6px 12px!important}
[data-testid="stMain"]:has(.arrival-page-title) [data-testid="stCaptionContainer"] p {opacity:.85}
</style><div class="arrival-page-title">港口与铁路到站动态监控中心</div>""".replace("监控中心</div>", "监控中心-"+country_label+"</div>"),unsafe_allow_html=True)
    if eta_enabled:
        with date_col:
            eta_range = st.date_input("ETA日期区间", value=default_arrival_eta_range(today), min_value=date(2000, 1, 1), max_value=date(2100, 12, 31), format="YYYY/MM/DD", key="arrival_eta_month_v3_"+country.lower()+"_"+today.strftime("%Y_%m"))
    all_rows=build_arrivals(frame,today,country)
    if eta_enabled:
        if eta_range is None:
            eta_range = default_arrival_eta_range(today)
        if len(eta_range)!=2:
            st.info("请选择完整的 ETA 起止日期。")
            return
        start,end=map(pd.Timestamp,eta_range)
        z=all_rows[all_rows["统计日期"].between(start,end)].copy()
    else:
        z=all_rows.copy()
        valid=z["统计日期"].dropna()
        start,end=(valid.min(),valid.max()) if not valid.empty else (today,today)
    st.caption(f"ETA统计窗口：{start.date()} 至 {end.date()}（含起止日）" if eta_enabled else "ETA不限（含缺失日期记录）")
    flags=["已到港/站","预计到港/站","逾期未记录到港","缺少ETA且未记录到港","已卸柜","已提柜","已送仓","已还空"]
    labels=list(nodes)+["其他/待核实"]
    summary=z.groupby("最终港/站").agg(总柜量=("排柜单号","size"),**{k:(k,"sum") for k in flags}).reindex(labels,fill_value=0)
    missing=all_rows[all_rows["缺少ETA且未记录到港"]].copy()
    summary["未记录实际到港/站"]=summary["总柜量"]-summary["已到港/站"]
    if eta_enabled:
        summary["缺少ETA（窗口外单列）"]=missing.groupby("最终港/站").size().reindex(labels,fill_value=0)
        summary=summary.drop(columns="缺少ETA且未记录到港")
    arrived=int(z["已到港/站"].sum())
    vessels,missing_identity=build_vessel_alerts(z,today)
    vessel_risk=vessels[vessels["船舶状态"].isin(["延误到港","逾期未确认到港"])]
    cols=st.columns(5)
    for c,(name,val) in zip(cols,[(country_label+"总柜量",f"{len(z):,}"),("已到港/站",f"{arrived:,}"),("在途柜量",f"{len(z)-arrived:,}"),("船舶异常航次",f"{len(vessel_risk):,}"),("ETA已过待核实",f"{int(z['逾期未记录到港'].sum()):,}")]):
        c.metric(name,val,help="按船司、船名、航次、卸货港去重；海运ATA或当前日期超过卸货港ETA一天。缺失或冲突日期单列待核实。" if name=="船舶异常航次" else None)
    if country == "EU":
        st.subheader("欧洲与英国各国柜量")
        country_rows = z.assign(国家=z["目的仓国家"].fillna("").astype(str).str.strip().str.casefold().map(EU_ALIAS_TO_COUNTRY))
        country_summary = country_rows.groupby("国家").agg(总柜量=("排柜单号","size"),已到港站=("已到港/站","sum")).reset_index()
        country_summary["未记录实际到港/站"] = country_summary["总柜量"] - country_summary["已到港站"]
        st.dataframe(country_summary.sort_values("总柜量",ascending=False),hide_index=True,use_container_width=True)
    groups = vessel_port_groups(vessels,country)
    left,right=st.columns([2,1])
    with left:
        with st.container(border=True):
            st.markdown(f"#### {country_label}港口与铁路站场")
            render_schematic(summary,country)
    with right:
        with st.container(border=True):
            st.markdown(f"#### {country_label}港口船舶到港监控")
            confirmed=vessels["实际到港ATA"].notna() & vessels["船舶状态"].ne("数据待核实")
            pending=vessels["船舶状态"].isin(["计划到港","逾期未确认到港"])
            total=len(vessels)
            done=int(confirmed.sum())
            waiting=int(pending.sum())
            for c,(label,value) in zip(st.columns(3),[("总航次",total),("已到港",done),("待到港",waiting)]):
                c.metric(label,f"{value:,}")
            regional=[]
            for name,mask in groups:
                n=int(mask.sum())
                d=int((mask&confirmed).sum())
                w=int((mask&pending).sum())
                abnormal=int((mask & vessels["船舶状态"].isin(["延误到港","逾期未确认到港"])).sum())
                regional.append({"港口区域":name.replace("港","") if name!="其他卸货港" else "其他港口","总航次":n,"已到":d,"待到":w,"待核实":n-d-w,"异常":abnormal})
            regional.append({"港口区域":"合计","总航次":total,"已到":done,"待到":waiting,"待核实":total-done-waiting,"异常":len(vessel_risk)})
            region_table=pd.DataFrame(regional)
            styled=region_table.style.set_properties(subset=["已到"],**{"color":"#15803d"}).set_properties(subset=["待到"],**{"color":"#b7791f"}).set_properties(subset=["异常"],**{"color":"#ba3c43"})
            st.dataframe(styled,hide_index=True,use_container_width=True,height=248)
            st.caption(f"按海运卸货港及挂靠航次统计；缺少船舶识别字段 {missing_identity} 柜。详情见「船舶与航次」。")
    with st.expander("节点统计与日期口径"):
        st.dataframe(summary.reset_index(),hide_index=True,use_container_width=True)
        st.caption("在途含ETA已过但未记录到达的货柜；启用ETA筛选时，缺少ETA记录不计入地图总量。")
    region_options = {
        "🇺🇸 全美总览": None,
        "🗽 新泽西 NJ": "纽约/新泽西港",
        "🛳️ 萨凡纳 SAV": "萨凡纳港",
        "⚓ 洛杉矶 LA/LB": "洛杉矶/长滩港",
        "🚛 休斯顿 HOU": "休斯顿港",
        "🚆 芝加哥 CHI": "芝加哥铁路站",
        "🏭 亚特兰大 ATL": "亚特兰大铁路站",
    }
    if country != "US":
        region_options = {country_label+"总览": None, **{name: name for name in nodes}, "其他/待核实":"其他/待核实"}
    st.markdown("""
<style>
.st-key-arrival_analysis_region [role="radiogroup"] {
    flex-wrap: wrap;
    gap: .5rem;
    border-bottom: 1px solid rgba(128,128,128,.25);
}
.st-key-arrival_analysis_region [role="radiogroup"] label {
    margin: 0;
    padding: .45rem .35rem;
    border-bottom: 2px solid transparent;
}
.st-key-arrival_analysis_region [role="radiogroup"] label:has(input:checked) {
    color: #d93242;
    border-bottom-color: #d93242;
}
.st-key-arrival_analysis_region label:has(input:checked) p {color: #d93242}
</style>
""", unsafe_allow_html=True)
    region = st.radio(
        "分析区域", list(region_options), horizontal=True,
        label_visibility="collapsed", key="arrival_analysis_region" if country == "US" else "arrival_analysis_region_"+country.lower(),
    )
    node = region_options[region]
    carrier_rows = z
    if node is not None:
        carrier_rows = z.loc[z["最终港/站"].eq(node)]
        vessels, missing_identity = build_vessel_alerts(carrier_rows, today)
        vessel_risk = vessels[vessels["船舶状态"].isin(["延误到港", "逾期未确认到港"])]
        groups = vessel_port_groups(vessels,country)
        confirmed = vessels["实际到港ATA"].notna() & vessels["船舶状态"].ne("数据待核实")
        pending = vessels["船舶状态"].isin(["计划到港", "逾期未确认到港"])
    tab_plan, tab_vessel, tab_actual, tab_risk, tab_carrier = st.tabs(
        ["每日到港计划", "船舶与航次", "实际到港趋势", "异常监控", "航司占比"]
    )
    with tab_plan:
        st.markdown("#### 每日港口船舶到港计划")
        st.caption("区域取货柜「目的仓物流区域」，具体港口取「卸货港」；国家总览按实际目的区域分别展示。航班号使用「实际航次」。")
        destination_rows = carrier_rows.copy()
        destination_rows["目的仓物流区域"] = destination_rows.get(
            "目的仓物流区域", pd.Series("", index=destination_rows.index)
        ).fillna("").astype(str).str.strip().replace("", "未记录")
        region_vessels = []
        for destination_region, region_rows in destination_rows.groupby("目的仓物流区域"):
            calls, _ = build_vessel_alerts(region_rows, today)
            if not calls.empty:
                calls["区域"] = destination_region
                region_vessels.append(calls)
        planned = (
            pd.concat(region_vessels, ignore_index=True)
            if region_vessels else pd.DataFrame(columns=list(vessels.columns) + ["区域"])
        )
        planned = planned.loc[planned["计划到港ETA"].notna()].copy()
        if planned.empty:
            st.info("当前范围无有效船舶计划日期。")
        else:
            planned["已实际到港"] = (
                planned["实际到港ATA"].notna()
                & planned["实际到港ATA"].le(today)
                & planned["船舶状态"].ne("数据待核实")
            )
            # One vessel call = carrier + vessel + voyage + discharge port.
            # build_vessel_alerts already de-duplicates these identifiers.
            daily_port = (
                planned.groupby(["计划到港ETA", "区域", "卸货港"], dropna=False)
                .agg(计划到港船舶=("船舶状态", "size"), 实际已到港船舶=("已实际到港", "sum"))
                .reset_index()
                .sort_values(["计划到港ETA", "区域", "卸货港"])
            )
            daily = (
                daily_port.groupby("计划到港ETA", as_index=False)
                [["计划到港船舶", "实际已到港船舶"]].sum()
            )
            c1, c2, c3 = st.columns(3)
            c1.metric("计划到港航次", f"{len(planned):,}")
            c2.metric("实际已到港航次", f"{int(planned['已实际到港'].sum()):,}")
            c3.metric("涉及卸货港", f"{planned['卸货港'].nunique():,}")
            st.markdown("**每日到港统计（按具体卸货港）**")
            daily_port_display = daily_port.copy()
            daily_port_display["计划到港ETA日期"] = daily_port_display.pop("计划到港ETA").dt.strftime("%Y-%m-%d")
            daily_port_display = daily_port_display.rename(columns={"卸货港": "具体港口名称"})
            daily_port_display = daily_port_display[["计划到港ETA日期", "区域", "具体港口名称", "计划到港船舶", "实际已到港船舶"]]
            st.dataframe(daily_port_display, hide_index=True, use_container_width=True)
            st.markdown("**船舶到港明细**")
            details = planned.sort_values(["计划到港ETA", "区域", "卸货港", "船公司", "实际船名", "实际航次"]).reset_index(drop=True)
            details_display = pd.DataFrame({
                "序号": range(1, len(details) + 1),
                "计划ETA到港日期": details["计划到港ETA"].dt.strftime("%Y-%m-%d"),
                "区域": details["区域"].to_numpy(),
                "具体港口名称": details["卸货港"].to_numpy(),
                "航司": details["船公司"].to_numpy(),
                "航班号": details["实际航次"].to_numpy(),
            })
            st.dataframe(details_display, hide_index=True, use_container_width=True)
            st.download_button("下载每日到港计划明细 CSV", details_display.to_csv(index=False).encode("utf-8-sig"), "daily_vessel_arrival_plan.csv", "text/csv", key="daily_arrival_plan_csv")
            st.download_button("下载每日港口到港统计 CSV", daily_port_display.to_csv(index=False).encode("utf-8-sig"), "daily_port_arrival_summary.csv", "text/csv", key="daily_port_arrival_csv")
            st.caption("同一航次发往多个目的区域时分别计入各区域，跨区域合计不是全国去重航次数。实际已到港按海运「卸货港ATA日期」确认，且不晚于今天；日期冲突的航次不计入实际已到港。计划日期使用「卸货港ETA日期」。同一船舶在不同卸货港挂靠分别计数。")
    with tab_vessel:
        st.markdown("#### 单日集中到港监控")
        concentrated=[]
        for name,mask in groups:
            # Other ports are not one geographic port: count each separately.
            subset=vessels.loc[mask & pending & vessels["计划到港ETA"].ge(today)]
            if name=="其他卸货港":
                daily=subset.groupby(["计划到港ETA","卸货港"]).size()
                entries=[(day,port,int(n)) for (day,port),n in daily.items()]
            else:
                daily=subset.groupby("计划到港ETA").size()
                entries=[(day,name,int(n)) for day,n in daily.items()]
            for day,port,n in entries:
                if n>=2:
                    concentrated.append({"预计到港日期":day.strftime("%Y-%m-%d"),"港口区域":port,"预计航次":n,"集中到港预警":"红色预警" if n>=3 else "黄色预警"})
        if concentrated:
            alerts=pd.DataFrame(concentrated).sort_values(["预计到港日期","预计航次","港口区域"],ascending=[True,False,True]).reset_index(drop=True)
            styled=alerts.style.map(lambda v:"color:#ba3c43;font-weight:600" if v=="红色预警" else "color:#b7791f;font-weight:600",subset=["集中到港预警"])
            st.dataframe(styled,hide_index=True,use_container_width=True)
        else:
            st.success("当前统计周期内无单日多船集中到港预警")
        st.caption("按当前ETA筛选货柜范围、海运卸货港及卸货港ETA统计未确认到港的未来航次；单日2航次黄色，3航次及以上红色。日期待核实及已过原计划ETA的航次见异常监控。")
    with tab_actual:
        st.markdown("#### 船舶实际到港趋势")
        actual=vessels.loc[confirmed].groupby("实际到港ATA").size().rename("实际到港航次")
        if not actual.empty:
            st.bar_chart(actual,height=240)
            st.dataframe(actual.reset_index(),hide_index=True,use_container_width=True)
        else:
            st.info("当前范围无已确认到港航次。")
    with tab_risk:
        st.markdown("#### 船舶到港异常航次")
        st.caption(f"异常 {len(vessel_risk)} 航次 · 涉及 {int(vessel_risk['涉及柜量'].sum())} 柜 · 日期待核实 {int(vessels['船舶状态'].eq('数据待核实').sum())} 航次 · 缺少船舶识别字段 {missing_identity} 柜")
        st.dataframe(vessel_risk,hide_index=True,use_container_width=True)
        with st.expander("全部船舶到港状态（含数据待核实）"):
            st.dataframe(vessels,hide_index=True,use_container_width=True)
        st.download_button("下载异常航次 CSV",vessel_risk.to_csv(index=False).encode("utf-8-sig"),"vessel_alerts.csv","text/csv")
    with st.expander("货柜查询与明细"):
        query = st.text_input("搜索柜号或排柜单号",key="arrival_container_query_"+country).strip()
        detail = carrier_rows.copy()
        if query:
            match = pd.Series(False,index=detail.index)
            for col in ("排柜单号","柜号","海柜号","集装箱号"):
                if col in detail:
                    match |= detail[col].fillna("").astype(str).str.contains(query,case=False,regex=False)
            detail = detail.loc[match]
        cols = [c for c in ("排柜单号","柜号","海柜号","集装箱号","目的仓国家","目的仓物流区域","目的地","最终港/站","卸货港","船公司","实际船名","实际航次","港后拖车行","统计日期","实际到港/站","到港状态") if c in detail]
        st.dataframe(detail[cols],hide_index=True,use_container_width=True)
        st.download_button("下载货柜明细 CSV",detail[cols].to_csv(index=False).encode("utf-8-sig"),f"arrival_{country}.csv","text/csv",key="arrival_detail_"+country)
    with tab_carrier:
        if carrier_rows.empty:
            st.info("当前筛选范围内无货柜记录。")
        else:
            carrier_share = build_carrier_share(carrier_rows)
            st.caption(f"统计范围共 {len(carrier_rows):,} 柜。按货柜记录的「船公司」统计，未记录航司的货柜也计入总柜量。")
            st.dataframe(
                carrier_share,
                hide_index=True,
                use_container_width=True,
                column_config={
                    "占比": st.column_config.ProgressColumn(
                        "占比", min_value=0, max_value=100, format="%.1f%%"
                    ),
                },
            )
