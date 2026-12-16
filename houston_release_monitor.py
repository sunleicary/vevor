"""Houston release monitoring; read-only port requests, separate snapshots."""
import json
import re
from datetime import datetime, timezone
import pandas as pd
from db_backend import connect, read_sql
import houston_evp as api

def candidates():
    with connect(None) as db:
        df=read_sql('SELECT * FROM containers',db)
    def col(k):
        return df[k].fillna('').astype(str) if k in df else pd.Series('',index=df.index)
    region=col('目的仓物流区域').str.contains('休斯顿|houston|德州|texas|\\bHOU\\b',case=False,regex=True)
    country=col('目的仓国家').str.strip().str.lower().isin(['美国','us','usa','america','united states','united states of america'])
    arrived=pd.to_datetime(col('ATA日期'),errors='coerce',utc=True,format='mixed').le(pd.Timestamp.now(tz='UTC'))
    picked=col('进口实际提箱时间').str.strip().ne('')
    numbers=col('箱号').str.upper().str.replace(r'[ -]','',regex=True)
    return sorted(set(numbers[region & country & arrived & ~picked & numbers.str.fullmatch(r'[A-Z]{4}[0-9]{7}')]))

def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS gtms_hou_release_history(
      number text NOT NULL, checked timestamptz NOT NULL, payload text NOT NULL,
      PRIMARY KEY(number,checked))""")

def latest():
    with connect(None) as db:
        schema(db)
        return {r['number']:(r['checked'],json.loads(r['payload'])) for r in db.execute(
          'SELECT DISTINCT ON (number) number,checked,payload FROM gtms_hou_release_history ORDER BY number,checked DESC').fetchall()}

def collect(credentials, limit=30):
    previous=latest()
    now=datetime.now(timezone.utc)
    due=[n for n in candidates() if n not in previous or (now-previous[n][0]).total_seconds()>=7200]
    due.sort(key=lambda n:previous[n][0] if n in previous else datetime.min.replace(tzinfo=timezone.utc))
    count=0
    for n in due[:limit]:
        rows,paging=api.lookup(n,*credentials)
        if len(rows)==1 and not paging:
            info=api.summary(rows[0])
        else:
            info={'提柜判断':'待核实','Hold 原文':'无唯一匹配或存在分页'}
        old=previous.get(n)
        info['新可提']=bool(old and old[1].get('提柜判断')=='不可提 · 存在限制' and info['提柜判断']=='可提（港口状态）')
        with connect(None) as db:
            schema(db)
            db.execute('INSERT INTO gtms_hou_release_history(number,checked,payload) VALUES(?,?,?) ON CONFLICT DO NOTHING',(n,datetime.now(timezone.utc),json.dumps(info,ensure_ascii=False)))
        count+=1
    return count

def show(admin):
    import streamlit as st
    st.subheader('海柜释放监控 · 休斯顿')
    st.caption('仅监控美国休斯顿运营区域已到港且台账未提柜的货柜；港口未见限制不等于正式放行。')
    try:
        numbers=candidates()
        if admin and st.button('采集待更新海柜（最多30柜）'):
            credentials=api._configure(st,admin)
            if credentials:
                try:
                    st.success(f'本轮完成 {collect(credentials)} 柜采集')
                except api.LookupFailure as exc:
                    st.warning(str(exc))
        records=latest()
        data=[]
        for n in numbers:
            stamp,info=records.get(n,(None,{}))
            fresh=stamp and (datetime.now(timezone.utc)-stamp).total_seconds()<7200
            data.append({'柜号':n,'采集时间':stamp.astimezone(api.CT).isoformat() if stamp else '未采集',
              '数据时效':'有效' if fresh else '待更新','综合状态':info.get('提柜判断','未知') if fresh else '待核实',
              '海关':info.get('海关','未知'),'航司':info.get('航司 / 运费','未知'),
              '码头公路限制':info.get('公路提柜限制','未知'),'港口LFD':info.get('港口 LFD','未知'),
              '航司LFD':info.get('航司 LFD','未知'),'Hold':info.get('Hold 原文','未知'),
              '新可提':bool(fresh and info.get('新可提'))})
        st.metric('待提柜监控范围',len(numbers))
        st.dataframe(data,hide_index=True,use_container_width=True)
        st.caption('过期数据仅供参考；可提仍需核实预约。当前为手动采集，独立定时任务尚未启用。')
    except Exception:
        st.error('释放监控读取或采集失败，请检查数据库及港口接口配置。')

if __name__=='__main__':
    credentials=api._load()
    if not credentials:
        raise SystemExit('Houston credentials unavailable')
    print('Collected:',collect(credentials))
