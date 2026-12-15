"""PNCT daily notices and US regional turn times."""
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd

import re
from urllib.request import Request, urlopen
from urllib.parse import urljoin
from lxml import html

HOME = 'https://piertrucker.com/'
REGIONS = {
    'la': ('洛杉矶 / 长滩','la'),
    'seattle': ('西雅图 / 塔科马','seattle'),
    'oakland': ('奥克兰','oakland'),
    'ny': ('纽约 / 新泽西 / 波士顿','ny'),
    'empties?site=10&nodiff': ('萨凡纳','savannah'),
    'virginia': ('弗吉尼亚 / 巴尔的摩','virginia'),
    'sc': ('南卡罗来纳','sc'),
    'houston': ('休斯顿 / 新奥尔良','houston'),
}

def minutes(value):
    match=re.fullmatch(r'(?:(\d+)h\s*)?(?:(\d+)m)?',value.strip())
    if match and value.strip():
        result=int(match[1] or 0)*60+int(match[2] or 0)
        return result or None

def parse_home(raw):
    doc=html.fromstring(raw)
    for span in doc.xpath('//span[contains(@class,"d-none")]'):
        span.drop_tree()
    links={a.strip('/').lower() for a in doc.xpath('//a/@href')}
    stats={}
    for table in doc.xpath('//table'):
        headers=[e.text_content().strip() for e in table.xpath('.//th')]
        if headers[:8]!=['Turn Time','2h','24h','7d','30d','90d','Dwell Time','Turns']:
            continue
        for tr in table.xpath('.//tr'):
            cells=[e.text_content().strip() for e in tr.xpath('./td')]
            if len(cells)==8:
                stats[cells[0].lower()]=[minutes(v) for v in cells[1:6]]+[cells[6] or None,cells[7] or None]
    if not any(code in stats for _,code in REGIONS.values()):
        raise ValueError('无法识别首页周转表')
    return [(region,code.upper() if code in stats else '—',urljoin(HOME,path) if path in links else HOME,
             *stats.get(code,[None]*7)) for path,(region,code) in REGIONS.items() if path in links or code in stats]

def fetch_home():
    with urlopen(Request(HOME,headers={'User-Agent':'VevorGtms/1.0'}),timeout=10) as response:
        rows=parse_home(response.read().decode('utf-8'))
    return rows,datetime.now(ZoneInfo('America/New_York')).strftime('%Y-%m-%d %H:%M %Z')

def morning(st,user):
    first_screen=st.container()
    with st.expander("港区预警规则 · 仅影响本次查看"):
        a,b=st.columns(2)
        high=a.number_input("拥堵线（分钟，含）",2,1440,120)
        low=b.number_input("低位线（分钟，含）",1,high-1,min(90,high-1))
        st.caption("按近 2 小时港区周转时间判断，两条线之间显示关注。PNCT 闸口等级以官方公告为准。")


    from db_backend import connect
    from port_morning import ET,URL,LEVELS,schema,read,sync,parse_notice
    import auth,json
    now=datetime.now(ET)
    today=now.date().isoformat()
    with connect(None) as db:
        schema(db)
        # Verified official bulletin, independently archived before scheduler startup.
        first=parse_notice('<h3>December 14, 2026</h3><p>Gate Conditions : @ 6am - MODERATE</p>')
        db.execute("""INSERT INTO gtms_port_morning(source,day,stamp,payload,problem)
          VALUES(?,?,?,?,?) ON CONFLICT(source,day) DO UPDATE SET payload=excluded.payload,stamp=excluded.stamp,problem=excluded.problem WHERE gtms_port_morning.payload IS NULL""",
          ('PNCT',first['day'],'2026-12-14 官网人工核对',json.dumps(first),''))
        pn=read(db,'PNCT')
        area=read(db,'PierTrucker')
    st.caption("美国港区及 PNCT 官方公告每日 10:00（美东）同步 · 页面每 15 分钟检查数据库 · 采集时间与官方观测时间分别记录")
    manual=auth.is_admin(user) and st.button("补采今日公告及港区数据",disabled=now.hour<10)
    if manual:
        with st.spinner("补采今日数据"):
            sync(connect,lambda:fetch_home()[0],force=True)
        with connect(None) as db:
            pn=read(db,'PNCT')
            area=read(db,'PierTrucker')
    with first_screen:
        regional(st,area,today,high,low)
    st.subheader("PNCT 专项监控 · 纽瓦克港")
    st.markdown(f"[PNCT 官方每日运营公告]({URL})")
    if pn and pn[0][0]==today and pn[0][2]:
        _,stamp,item,_=pn[0]
        a,b,c=st.columns(3)
        a.metric("官方闸口繁忙程度",LEVELS[item['level']])
        b.metric("公告日期",item['day'])
        c.metric("观测时间 · 美东",item['time'])
        st.caption(item['original']+' · '+stamp)
    else:
        st.warning(pn[0][3] if pn and pn[0][0]==today else '今日尚无公告记录，请查看下方历史。')
    records=[{'日期':day,'观测时间':v['time'] if v else '—','繁忙程度':LEVELS[v['level']] if v else '未知',
              '官方原文':v['original'] if v else error,'采集记录':stamp} for day,stamp,v,error in pn]
    st.dataframe(pd.DataFrame(records),hide_index=True,use_container_width=True,height=215)
    st.caption('最近 90 条同步记录。官方等级反映观测时点的闸口状况。')
    from pnct_turns import panel
    panel(st,connect,auth.is_admin(user))


def regional(st,area,today,high,low):
    st.subheader("美国港区周转时间")
    if area and area[0][0]==today and area[0][2]:
        _,stamp,rows,_=area[0]
        st.caption(f'[PierTrucker 首页]({HOME}) · 采集于 {stamp} · 各时间窗口截至采集时，来源未注明生成时间。')
    else:
        st.warning(area[0][3] if area and area[0][0]==today else '今日尚未同步港区数据，暂停预警。')
        return
    result=[]
    for region,code,url,two,day,week,month,quarter,dwell,turns in rows:
        status=('⚪ 暂无2小时数据' if two is None else '🔴 拥堵预警' if two>=high else
                '🟠 关注' if two>low else '🟢 低位')
        result.append({'区域入口':region,'统计范围':code,'2小时信号':status,'2小时':two,'24小时':day,
                       '7天':week,'30天':month,'90天':quarter,'堆存时长':dwell,'Turns（平均每天趟数）':turns,'详情':url})
    flagged=[r['统计范围'] for r in result if r['2小时信号'].startswith('🔴')]
    if flagged:
        st.error('近 2 小时周转达到预警线 · '+'、'.join(flagged))
    st.dataframe(pd.DataFrame(result),hide_index=True,use_container_width=True,
                 column_config={'详情':st.column_config.LinkColumn('详情',display_text='查看')})
    st.caption('周转时间单位为分钟。统计范围沿用首页原始标签，区域入口可能覆盖多个港口。空值表示来源未提供，详情可能需要登录。港区信号仅供调度参考。')


def show(user):
    import streamlit as st
    st.title("美国码头拥堵监控")
    @st.fragment(run_every=900)
    def snapshots():
        morning(st,user)
    snapshots()

