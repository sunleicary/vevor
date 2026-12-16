import gzip,json,re,time
from datetime import datetime,timedelta
from urllib.request import Request
from urllib.parse import urlencode
import houston_evp as api
from db_backend import connect
TITLE='海柜释放及可提状态监控中心'

def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS hou_yard_runs(
      id bigserial PRIMARY KEY, started timestamptz DEFAULT now(), finished timestamptz,
      state text, pages integer DEFAULT 0, total integer DEFAULT 0, payload bytea)""")

def normalize(v):
    f=lambda key:api.field(v,key)
    n=v.get('unitId')
    fac=f('scope.facility_id')
    if not n or not fac or v.get('category')!='IMPRT' or v.get('transitState')!='S40_YARD':
        raise ValueError('响应与在场进口筛选不一致')
    hold=str(f('impediments.impedimentRoad') or '').strip()
    stop=f('stopFlags.stoppedRoad')
    status='受限' if stop is True else '可提' if stop is False and not hold and not f('timestamps.timeOut') else '待核实'
    def flag(pattern):
        return '有限制' if re.search(pattern,hold,re.I) else '未见限制' if stop is False and not hold else '待核实'
    return [n,fac,v.get('line') or '未知','已卸柜' if f('timestamps.timeEcIn') else '在场待核实',
            flag(r'FREIGHT|\bLINE\b|CARRIER'),flag(r'CUSTOMS|\bCBP\b'),status,
            api.local(f('ufvFlex.flexDate02') or v.get('lastFreeDay'),True),
            f('routing.truckingCompanyId') or '',hold,api.local(f('timestamps.timeEcIn')),api.local(f('timestamps.timeIn'))]

def sync():
    with connect(None) as db:
        init(db)
        rid=db.execute("INSERT INTO hou_yard_runs(state) VALUES('运行中') RETURNING id").fetchone()[0]
    rows={};seen=set()
    try:
        creds=api._load()
        if not creds:raise api.LookupFailure('请配置休斯顿港账号')
        token=api._authenticate(*creds)
        params=dict(operator='POHA',predicate='category=IMPRT and transitState=S40_YARD',
          fields='unitId,scope.facility_id,line,category,transitState,stopFlags.stoppedRoad,impediments.impedimentRoad,ufvFlex.flexDate02,lastFreeDay,routing.truckingCompanyId,timestamps.timeEcIn,timestamps.timeIn,timestamps.timeOut')
        for page in range(1,5001):
            req=Request(api.UNITS+'?'+urlencode(params),headers={'Authorization':'Bearer '+token})
            obj=api.fetch(req,'库存')
            batch=obj.get('content')
            if not isinstance(batch,list):raise ValueError('未返回列表')
            for v in batch:
                row=normalize(v)
                rows[tuple(row[:2])]=row
            if page==1 or page%25==0:
                print('progress',page,len(rows),flush=True)
                with connect(None) as db:db.execute('UPDATE hou_yard_runs SET pages=?,total=? WHERE id=?',(page,len(rows),rid))
            cursor=(obj.get('paging') or {}).get('next')
            if not cursor:break
            if cursor in seen:raise ValueError('分页循环')
            seen.add(cursor)
            params['next']=cursor
            time.sleep(.25)
        else:raise ValueError('分页超限')
        if not rows:raise ValueError('未返回在场进口柜，请核查授权')
        blob=gzip.compress(json.dumps(list(rows.values()),ensure_ascii=False).encode())
        with connect(None) as db:
            db.execute("UPDATE hou_yard_runs SET finished=now(),state='完成',pages=?,total=?,payload=? WHERE id=?",(page,len(rows),blob,rid))
            db.execute("UPDATE hou_yard_runs SET payload=NULL WHERE payload IS NOT NULL AND id NOT IN (SELECT id FROM hou_yard_runs WHERE payload IS NOT NULL ORDER BY id DESC LIMIT 3)")
        with connect(None) as db:
            saved=db.execute("SELECT payload FROM hou_yard_runs WHERE id=?",(rid,)).fetchone()[0]
            if len(json.loads(gzip.decompress(bytes(saved))))!=len(rows):raise ValueError('回读不一致')
        print('verified',page,len(rows),sum(r[6]=='可提' for r in rows.values()),sorted(set(r[1] for r in rows.values())))
    except Exception as e:
        msg=str(e)[:120] if isinstance(e,(api.LookupFailure,ValueError)) else type(e).__name__
        with connect(None) as db:db.execute('UPDATE hou_yard_runs SET finished=now(),state=? WHERE id=?',('失败 '+msg,rid))
        raise SystemExit(msg)

if __name__=='__main__':
    from db_backend import _pool,database_url
    try:sync()
    finally:_pool(database_url()).close()

def show(show_title=True):
    import streamlit as st
    import pandas as pd
    from hou_ops import ledger,stamp
    if show_title:
        st.title(TITLE)
    st.caption('休斯顿港 · 每 8 小时采集授权范围内在场进口柜 · 时间按休斯顿当地显示')
    st.button('刷新数据库视图')
    with connect(None) as db:
        init(db)
        runs=db.execute('SELECT started,finished,state,pages,total FROM hou_yard_runs ORDER BY id DESC LIMIT 10').fetchall()
        snapshots=db.execute('SELECT finished,payload FROM hou_yard_runs WHERE payload IS NOT NULL ORDER BY id DESC LIMIT 2').fetchall()
    if runs:
        r=runs[0]
        if r[2]!='完成':st.warning(f'最近任务 · {r[2]} · 已读 {r[3]} 页，{r[4]} 柜。下方仅展示完整快照。')
    with st.expander('同步记录'):
        st.dataframe(pd.DataFrame([dict(r) for r in runs]),hide_index=True)
    if not snapshots:
        st.info('等待首轮完整同步，当前尚不能判断可提数量。')
        return
    now=datetime.now(api.CT)
    end=snapshots[0][0].astimezone(api.CT)
    st.caption('最近完整同步 '+end.strftime('%Y-%m-%d %H:%M %Z'))
    if now-end>timedelta(hours=8):st.warning('数据已超过 8 小时，请核对港口最新状态。')
    columns=['柜号','码头','航司','已卸柜','航司放行','海关放行','港口可提','LFD','港口车队ID','限制原文','卸船时间','进场时间']
    def unpack(r):return json.loads(gzip.decompress(bytes(r[1])))
    df=pd.DataFrame(unpack(snapshots[0]),columns=columns)
    before={(r[0],r[1],r[11]):r[6] for r in unpack(snapshots[1])} if len(snapshots)>1 else {}
    vendors={}
    for item in ledger().values():
        if not item['实际还柜日期'] and item['港后拖车行']:
            vendors.setdefault(item['箱号'],[]).append(item)
    def truck(r):
        d=stamp(r['进场时间'].split(' ')[0])
        matches=[]
        for item in vendors.get(r['柜号'],[]):
            a=stamp(item['ATA日期']) or stamp(item['ETA日期'])
            if a and d and abs((a-d).days)<=21:matches.append(item['港后拖车行'])
        return matches[0] if len(matches)==1 else r['港口车队ID'] or '未匹配'
    df.insert(8,'拖车商',df.apply(truck,axis=1))
    def risk(d):
        x=stamp(d)
        if not x:return '缺失'
        days=(x.date()-now.date()).days
        return '已超期' if days<0 else '今日到期' if days==0 else '明日到期' if days==1 else '两天后及以上'
    df.insert(8,'LFD风险',df.LFD.map(risk))
    df['变化']=['转可提' if r[6]=='可提' and before.get((r[0],r[1],r[11]))=='受限' else '' for r in df[columns].values.tolist()]
    for col,title,n in zip(st.columns(5),['在场进口柜','港口可提','受限','受限转可提','今天及以前到期'],[len(df),sum(df.港口可提=='可提'),sum(df.港口可提=='受限'),sum(df.变化=='转可提'),sum(df.LFD风险.isin(['已超期','今日到期']))]):
        col.metric(title,int(n))
    status=st.radio('港口可提',['可提','全部','受限','待核实','转可提'],horizontal=True)
    if status!='全部':df=df[df['变化' if status=='转可提' else '港口可提']==status]
    a,b,c=st.columns(3)
    for i,k in enumerate(['航司','码头','拖车商','已卸柜','航司放行','海关放行','LFD风险']):
        vals=(a,b,c)[i%3].multiselect(k,sorted(df[k].unique()),key='hou_yard_'+k)
        if vals:df=df[df[k].isin(vals)]
    q=st.text_input('柜号搜索').strip().upper()
    if q:df=df[df.柜号.str.contains(q,regex=False)]
    st.caption('可提依据为在场进口柜且公路限制明确为无。未见限制不能证明独立放行。LFD 为码头口径。拖车商优先匹配唯一的同期台账，否则展示港口车队编号。')
    st.write(f'筛选结果 · {len(df):,} 柜')
    st.dataframe(df.sort_values(['LFD','柜号']),use_container_width=True,hide_index=True,height=490)
    st.download_button('导出筛选结果',df.to_csv(index=False).encode('utf-8-sig'),'Houston-release.csv')
