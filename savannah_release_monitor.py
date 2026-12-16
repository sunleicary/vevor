"""Savannah release monitoring, sharing GPA's existing hourly quota and cache."""
import json, os
from datetime import datetime, timezone
import pandas as pd
from db_backend import connect, read_sql
import savannah_gpa as api

def ledger():
    with connect(None) as db:
        df=read_sql("""SELECT * FROM containers WHERE "目的仓物流区域" ~* '萨凡纳|萨瓦纳|savannah|SAV'
                     AND coalesce(trim("进口实际提箱时间"::text),'')='' """,db)
    def col(k):
        return df[k].fillna('').astype(str) if k in df else pd.Series('',index=df.index)
    region=col('目的仓物流区域').str.contains(r'萨凡纳|萨瓦纳|savannah|\bSAV\b',case=False,regex=True)
    country=col('目的仓国家').str.strip().str.lower().isin(['美国','us','usa','america','united states','united states of america'])
    arrived=pd.to_datetime(col('ATA日期'),errors='coerce',utc=True,format='mixed').le(pd.Timestamp.now(tz='UTC'))
    picked=col('进口实际提箱时间').str.strip().ne('')
    numbers=col('箱号').str.upper().str.replace(r'[ -]','',regex=True)
    mask=region & country & arrived & ~picked & numbers.str.fullmatch(r'[A-Z]{4}[0-9]{7}')
    selected=df.loc[mask].fillna('').astype(str).assign(number=numbers[mask],arrival=arrived[mask])
    return selected.sort_values('arrival').drop_duplicates('number',keep='last').set_index('number').to_dict('index')


def pending(ids, records, now):
    oldest=datetime.min.replace(tzinfo=timezone.utc)
    def checked(n):
        return records.get(n,(None,None))[1] or oldest
    return sorted((n for n in ids if (now-checked(n)).total_seconds()>=28800),key=checked)


def sync():
    sealed=api.initialize()
    ids=list(ledger())
    after,records=api.cached(ids)
    due=pending(ids,records,datetime.now(timezone.utc))
    print(f"监控 {len(ids)}，待更新 {len(due)}")
    from collections import Counter
    print("缓存结果",dict(Counter(api.describe(row) if row else "未匹配" for row,_ in records.values())))
    if not due or after:
        if after:
            print("共享额度下次开放",after)
        return
    creds=json.loads(api.box().decrypt(sealed.encode())) if sealed else [
        os.getenv("GPA_USERNAME") or "vevor",os.getenv("GPA_PASSWORD"),os.getenv("GPA_CLIENT_SECRET")]
    snapshots(records)
    batch=due[:50]
    api.request_units(batch,api.token(creds))
    saved=api.cached(batch)[1]
    snapshots(saved)
    print('明确可提判断',sum(api.describe(row or {}) in ('可提','不可提') for row,_ in saved.values()))
    print(f"已更新 {len(batch)}，剩余 {len(due)-len(batch)}")


def snapshots(records):
    with connect(None) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS gtms_sav_release_history(
            number text NOT NULL, checked timestamptz NOT NULL, payload text NOT NULL,
            PRIMARY KEY(number,checked))""")
        for n,(row,stamp) in records.items():
            if row and stamp:
                db.execute('INSERT INTO gtms_sav_release_history(number,checked,payload) VALUES(?,?,?) ON CONFLICT DO NOTHING',
                           (n,stamp,json.dumps(row,ensure_ascii=False)))
        rows=db.execute("""SELECT number,checked,payload FROM (
            SELECT number,checked,payload,row_number() OVER(PARTITION BY number ORDER BY checked DESC) AS rn
            FROM gtms_sav_release_history WHERE number=ANY(?)) t WHERE rn<=2 ORDER BY checked DESC""",(list(records),)).fetchall()
    history={}
    for r in rows:
        history.setdefault(r['number'],[]).append((r['checked'],json.loads(r['payload'])))
    return history

def show(admin):
    import streamlit as st
    st.subheader('海柜释放监控 · 萨凡纳')
    st.caption('已到港、台账未提柜；共享 GPA 每小时一次、最多50柜的查询额度。GPA 不提供港口或航司 LFD。')
    try:
        creds=api.load_credentials(st)
        items=ledger()
        ids=list(items)
        if not ids:
            st.info('萨凡纳台账暂无已到港且未提柜的海柜。')
            return
        after,records=api.cached(ids)
        now=datetime.now(timezone.utc)
        due=pending(ids,records,now)
        snapshots(records)
        if after:
            st.info('下次可请求港口时间：'+after.astimezone(api.ET).strftime('%m/%d %H:%M:%S %Z'))
        if admin and st.button('采集待更新海柜（最多50柜）',disabled=bool(after or not creds or not due)):
            try:
                with st.spinner('正在批量查询 GPA…'):
                    with api.diagnostics(st,admin) as trace:
                        api.request_units(due[:50],api.token(creds,trace),trace)
                st.success('本轮已请求 '+str(len(due[:50]))+' 柜')
                after,records=api.cached(ids)
            except api.LookupFailure as exc:
                st.warning(str(exc))
        history=snapshots(records)
        data=[]
        for n in ids:
            row,stamp=records.get(n,({},None))
            row=row or {}
            fresh=bool(stamp and (datetime.now(timezone.utc)-stamp).total_seconds()<28800)
            status=api.describe(row) if row else ('未匹配' if stamp else '未采集')
            h=history.get(n,[])
            new=bool(fresh and len(h)>1 and api.describe(h[1][1])=='不可提' and status=='可提')
            item=items[n]
            discharged=row.get('discharged')
            if discharged in (None,'') and item.get('目的港/站卸柜日期'):
                discharged='是（台账）'
            elif isinstance(discharged,str) and pd.notna(pd.to_datetime(discharged,errors='coerce')):
                discharged='是'
            data.append({'柜号':n,'航司':api.display(row.get('lineId') or item.get('船公司')),
                '码头':api.display(row.get('terminal') or row.get('facilityId') or item.get('目的港码头') or item.get('卸货码头')),
                '已卸柜':api.display(discharged),'港口可提':status if fresh else '待核实',
                'LFD（台账）':str(item.get('LFD') or '—')[:10],'拖车商':item.get('港后拖车行') or '—',
                '最近查询结果':status,
                '航司放行':api.display(row.get('lineStatus')),'海关放行':api.display(row.get('customsStatus')),
                '其他扣留':api.display(row.get('hasOtherHolds')),'保税转运':api.display(row.get('inbondStatus')),
                '新可提':new,'采集时间':stamp.astimezone(api.ET).strftime('%m/%d %H:%M:%S %Z') if stamp else '未采集'})
        a,b,c=st.columns(3)
        a.metric('待提柜监控范围',len(ids))
        b.metric('当前可提',sum(x['港口可提']=='可提' for x in data))
        c.metric('新可提',sum(x['新可提'] for x in data))
        overdue=len(pending(ids,records,datetime.now(timezone.utc)))
        if overdue:
            st.warning(f'{overdue} 柜未采集或已超过 8 小时，放行字段仅供参考。')
        st.caption('每柜目标每 8 小时更新，超量按最早采集时间排队。仅覆盖 SAV 台账待提柜。航司、码头缺失时取台账，拖车商及 LFD 来自台账。— 表示未知。')
        df=pd.DataFrame(data)
        cols=st.columns(4)
        for i,key in enumerate(['航司','码头','拖车商','已卸柜','航司放行','海关放行','港口可提','LFD（台账）']):
            chosen=cols[i%4].multiselect(key,sorted(df[key].unique()),key='sav_release_'+key)
            if chosen:
                df=df[df[key].isin(chosen)]
        query=st.text_input('柜号搜索',key='sav_release_search').strip().upper()
        df=df[df['柜号'].str.contains(query,regex=False)].sort_values('LFD（台账）')
        st.caption(f'筛选结果 {len(df)} 柜')
        st.dataframe(df,hide_index=True,use_container_width=True)
        st.download_button('导出筛选结果',df.to_csv(index=False).encode('utf-8-sig'),'sav_release.csv','text/csv')
    except Exception:
        st.error('释放监控读取失败，请检查数据库和 GPA 接口配置。')


if __name__=='__main__':
    from db_backend import _pool, database_url
    try:
        sync()
    finally:
        if _pool.cache_info().currsize:
            _pool(database_url()).close()
