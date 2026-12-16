"""Houston read-only EVP operations. Times in America/Chicago."""
import json,re,time,os
from datetime import datetime,timedelta
from urllib.parse import urlencode
from urllib.request import Request
import pandas as pd
import houston_evp as api
from db_backend import connect,read_sql
CT=api.CT
ROOT=api.UNITS.split('/inventory')[0]
paths={'库存':'inventory/units','闸口':'road/gatetransactions','预约':'road/gateappointments','事件':'service/events','船期':'vessel/vesselvisits','船量':'vessel/vesselvisits/unitrecap','订舱':'orders/bookings'}
keys={'库存':'unitId','闸口':'ctrId','预约':'ctrId','事件':'appliedToNaturalKey','订舱':'nbr'}
fields={'库存':api.FIELDS+',scope.facility_id,timestamps.timeEcIn,lastFreeDay','闸口':'scope.facility_id,ctrId,subType,status,trkcoId,nbr,created,handled,changed,hadTrouble,tranFlexString07','事件':'appliedToNaturalKey,eventTypeId,created,changed,note','预约':'facility_id,state,id,ctrId,trkcoId,created'}
def now():return datetime.now(CT)
def stamp(v):
    if v is None or str(v).strip() in ('','未返回','未知'):return None
    try:
        if isinstance(v,str):v=re.sub(r' (CST|CDT)$','',v)
        t=pd.to_datetime(int(v),unit='ms',utc=True) if str(v).isdigit() and len(str(v))>=12 else pd.Timestamp(v)
        if pd.isna(t):return None
        return t.tz_convert(CT).tz_localize(None) if t.tzinfo else t
    except Exception:return None
def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS hou_ops_log(
      id bigserial PRIMARY KEY, ref text, kind text, checked timestamptz DEFAULT now(), status text, payload text)""")
    db.execute("ALTER TABLE hou_ops_log ADD COLUMN IF NOT EXISTS observed timestamptz DEFAULT now()")
    db.execute("CREATE INDEX IF NOT EXISTS hou_ops_idx ON hou_ops_log(ref,kind,id DESC)")
def save(ref,k,status,data):
    with connect(None) as db:
        old=db.execute("SELECT id,status,payload FROM hou_ops_log WHERE ref=? AND kind=? ORDER BY id DESC LIMIT 1",(ref,k)).fetchone()
        if old and old[1]==status and json.loads(old[2])==data:
            db.execute('UPDATE hou_ops_log SET checked=now() WHERE id=?',(old[0],))
            return
        db.execute("INSERT INTO hou_ops_log(ref,kind,status,payload) VALUES(?,?,?,?)",(ref,k,status,json.dumps(data,ensure_ascii=False)))
def load():
    with connect(None) as db:
        schema(db)
        logs=read_sql("""SELECT id,ref,kind,checked,observed,status,payload FROM hou_ops_log
            WHERE checked>now()-interval '90 days' ORDER BY id DESC""",db)
    return logs.to_dict('records')
def ledger():
    with connect(None) as db:
        df=read_sql("""SELECT "排柜单号","箱号","实际船名","实际航次","港后拖车行","目的仓","ETA日期","ATA日期","进口实际提箱时间","实际送仓时间","实际还柜日期"
        FROM containers WHERE lower(trim("目的仓国家")) IN ('美国','us','usa','america','united states','united states of america')
        AND "目的仓物流区域" ~* '休斯顿|houston|德州|texas|HOU'""",db).fillna('')
    out={}
    for r in df.to_dict('records'):
        n=re.sub('[ -]','',str(r['箱号']).upper())
        d=stamp(r['ATA日期']) or stamp(r['ETA日期'])
        if not re.fullmatch('[A-Z]{4}[0-9]{7}',n) or not d or not r['排柜单号']:continue
        age=(now().date()-d.date()).days
        if -14<=age<=90 and (age<=30 or not r['实际还柜日期']):
            out[str(r['排柜单号'])+'|'+n]=dict(r,箱号=n)
    return out
class Client:
    def __init__(self):
        cred=api._load()
        if not cred:raise api.LookupFailure('请先配置休斯顿账号')
        self.token=api._authenticate(*cred)
        self.disabled=set()
    def query(self,k,value='',facility=''):
        if k in self.disabled:raise api.LookupFailure('本轮暂停该接口')
        params={'operator':'POHA'}
        if k=='船期':
            a,b=[(now().date()+timedelta(days=n)).isoformat()+'T00:00:00.000Z' for n in (-7,30)]
            params['predicate']=f'eta>={a} and eta<{b}'
        if facility:params['facility']=facility
        if k in keys:
            if not re.fullmatch('[A-Z0-9_-]{1,40}',value):raise ValueError('编号格式错误')
            params['predicate']=keys[k]+'='+value
            if k=='订舱':params['predicate']='subType=BOOK and '+params['predicate']
        if k=='船量':params['visitId']=value
        if k in fields and k!="预约":params['fields']=fields[k]
        rows=[]
        for _ in range(80 if k=="船期" else 20):
            time.sleep(.3)
            req=Request(ROOT+'/'+paths[k]+'?'+urlencode(params),headers={'Authorization':'Bearer '+self.token})
            try: obj=api.fetch(req,k,allow_list=True)
            except api.LookupFailure as exc:
                if 'HTTP 400' in str(exc) and 'fields' in params:
                    del params['fields']
                    obj=api.fetch(Request(ROOT+'/'+paths[k]+'?'+urlencode(params),headers={'Authorization':'Bearer '+self.token}),k,allow_list=True)
                else:
                    if '403' in str(exc):self.disabled.add(k)
                    raise
            batch=obj if isinstance(obj,list) else obj.get('content')
            if k=='船量' and batch is None and isinstance(obj,dict) and not obj.get('error'):batch=[obj]
            if not isinstance(batch,list) or any(not isinstance(v,dict) for v in batch):raise api.LookupFailure('响应结构异常')
            for v in batch:
                if k in keys and str(v.get(keys[k],'')).upper()!=value:raise api.LookupFailure('返回标识不匹配')
                if k in fields:
                    allowed={f.split('.')[0] for f in fields[k].split(',')}
                    if k=='预约':allowed.update(['appointmentDate','appointmentTime','slotStart','slotEnd','startTime','endTime','appointmentNbr','appointment-date','appointment-time','apptDate','apptTime','timeSlot'])
                    v={x:y for x,y in v.items() if x in allowed}
                rows.append(v)
            nxt=(obj.get('paging') or {}).get('next') if isinstance(obj,dict) else None
            if not nxt:return rows
            if nxt==params.get('next'):break
            params['next']=nxt
        raise api.LookupFailure('分页不完整')
def facility(v):return api.field(v,'scope.facility_id') or v.get('facility_id') or v.get('facility') or ''
def match(rows,r):
    start=stamp(r['ATA日期']) or stamp(r['ETA日期'])
    valid=[]
    for v in rows:
        if v.get('category')!='IMPRT':continue
        d=stamp(api.field(v,'timestamps.timeIn'))
        if not d or abs((d-start).days)>21:continue
        valid.append(v)
    return valid[0] if len(valid)==1 else {}
def last(logs):
    out={}
    for x in logs:out.setdefault((x['ref'],x['kind']),x)
    return out
def data(x):
    return json.loads(x['payload']) if x and x['status']=='成功' else []
def run(selected=None,force=False):
    src=ledger()
    prev=last(load())
    client=Client()
    tick=now().timestamp()
    def due(ref,k,minutes):
        old=prev.get((ref,k))
        return force or not old or int(tick//(minutes*60))>int(old['checked'].timestamp()//(minutes*60))
    def get(ref,k,value='',f=''):
        try:
            rows=client.query(k,value,f)
            if k=='船期':
                rows=[{a:v.get(a) for a in api.VISIT_FIELDS+['berths','lines'] if a in v} | {'facility':facility(v)} for v in rows if v.get('visitId')]
                for v in rows:
                    for key in ('berths','lines'):
                        if not isinstance(v.get(key),list):v[key]=[]
            save(ref,k,'成功' if rows else '无匹配',rows)
            return rows
        except api.LookupFailure as e:
            save(ref,k,str(e),[])
            if re.search('401|429',str(e)):raise
            return []
    if not selected and (not data(prev.get(('HOU','船期'))) or due('HOU','船期',240)):get('HOU','船期')
    def order(ref):
        x=prev.get((ref,'库存'))
        return x['checked'].timestamp() if x else 0
    start=time.monotonic()
    count=0
    queue=sorted(selected or src,key=lambda k:(order(k),not bool(src[k]['ATA日期'])))
    if os.getenv('GITHUB_EVENT_NAME')=='push':
        recent=sorted((k for k in src if src[k]['ATA日期']),key=lambda k:str(src[k]['ATA日期']),reverse=True)
        queue=[k for k in recent if not src[k]['进口实际提箱时间']][:2]+[k for k in recent if src[k]['进口实际提箱时间']][:2]
    for ref in queue:
        if time.monotonic()-start>2700 or (os.getenv("GITHUB_EVENT_NAME")=="push" and count>=4):break
        r=src[ref];n=r['箱号']
        if r['实际还柜日期'] and not force and os.getenv('GITHUB_EVENT_NAME')!='push':continue
        eta=stamp(r['ETA日期'])
        if not force and not r['ATA日期'] and eta and (eta.date()-now().date()).days>7:continue
        old=match(data(prev.get((ref,'库存'))),r)
        interval=480 if r['进口实际提箱时间'] else 240
        signal=prev.get((ref,'订阅'))
        previous_event=prev.get((ref,'事件'))
        changed=signal and (not previous_event or signal['checked']>previous_event['checked'])
        if due(ref,'预约',240) and not r['进口实际提箱时间']:get(ref,'预约',n)
        if not due(ref,'库存',interval):
            if changed or due(ref,'事件',1440):
                get(ref,'事件',n,facility(old))
            continue
        rows=get(ref,'库存',n);count+=1
        v=match(rows,r)
        f=facility(v) or facility(old)
        if not f and len(rows)==1:f=facility(rows[0])
        if f not in ('BPT','BCT','TBT'):f=''
        if rows or r['ATA日期'] or f in ('BPT','BCT','TBT'):
            get(ref,'闸口',n,f)
            if changed or due(ref,'事件',1440) or old!=v:get(ref,'事件',n,f)
    return count
def detail(ref,r,idx):
    def log(k):return idx.get((ref,k))
    x=log('库存')
    v=match(data(x),r)
    s=api.summary(v)
    arrival=stamp(api.field(v,'timestamps.timeIn'))
    out=stamp(api.field(v,'timestamps.timeOut'))
    cutoff=stamp(api.field(v,'ufvFlex.flexDate02') or v.get('lastFreeDay'))
    days=(cutoff.date()-now().date()).days if cutoff else None
    stale=not x or (now()-x['checked']).total_seconds()>(28800 if r['进口实际提箱时间'] else 14400)
    status=s['提柜判断'] if v and not stale else '待核实'
    gate=data(log('闸口'))
    verified={}
    for g in gate:
        t=stamp(g.get('handled'))
        if arrival and t and arrival<=t<=arrival+timedelta(days=90) and g.get('status')=='COMPLETE':
            verified.setdefault(g.get('subType'),[]).append(t)
    def single(k):
        return verified[k][0] if len(verified.get(k,[]))==1 else None
    di=single('DI')
    rm=single('RM')
    if not (rm and (out or di) and rm>=(out or di)):rm=None
    openbox=not (out or di or r['进口实际提箱时间'] or v.get('transitState')=='S70_DEPARTED')
    risk='已提' if not openbox else '待核实' if stale or days is None else '已超期' if days<0 else '今天到期' if days==0 else '明天到期' if days==1 else '关注' if days==2 else '正常'
    def diff(a,b):
        t=stamp(b)
        return round((a-t).total_seconds()/3600,1) if a and t else None
    return {'单号':r['排柜单号'],'柜号':r['箱号'],'供应商':r['港后拖车行'],'仓库':r['目的仓'],'码头':facility(v),'状态':status,
        '风险':risk,'码头LFD':str(cutoff.date()) if cutoff else None,'航司LFD覆盖值':s['航司 LFD'],'已付至':s['已付至'],
        '海关':s['海关'],'航司限制':s['航司 / 运费'],'Hold':s['Hold 原文'],'卸船':api.local(api.field(v,'timestamps.timeEcIn')),
        '出场':s['出场'],'重柜DI处理':di,'空柜RM处理':rm,'台账提柜':r['进口实际提箱时间'],'台账还空':r['实际还柜日期'],
        '提柜差异小时':diff(out,r['进口实际提箱时间']),'还空差异小时':diff(rm,r['实际还柜日期']),
        '预约查询':log('预约')['status'] if log('预约') else '未查','库存查询':('无法唯一匹配' if x and data(x) and not v else x['status'] if x else '未查'),
        '最近检查':str(x['checked'].astimezone(CT))[:19] if x else '', '监控编号':ref}
def timeline(ref,r,logs):
    events=[];previous=None
    for x in reversed(logs):
        if x['ref']!=ref or x['kind']!='库存':continue
        v=match(data(x),r)
        if not v:continue
        s=api.summary(v)
        current=(s['提柜判断'],s['Hold 原文'],s['港口 LFD'] if s['港口 LFD']!='未返回' else api.local(v.get('lastFreeDay'),True),s['航司 LFD'],s['已付至'],s['出场'])
        if current!=previous:
            events.append({'首次观测时间':str(x['observed'].astimezone(CT))[:19],'状态':current[0],'Hold':current[1],'LFD':current[2] if current[2]!='未返回' else api.local(v.get('lastFreeDay'),True),'航司覆盖值':current[3],'已付至':current[4],'出场':current[5]})
        previous=current
    return events
def show(admin,view):
    import streamlit as st
    st.subheader('休斯顿港后运营')
    st.caption('休斯顿当地时间 · 台账范围为到港前14天至到港后90天，已还柜保留30天。状态观测时间不代表实际放行时间。')
    src=ledger();logs=load();idx=last(logs)
    if admin:
        with st.expander('批量刷新台账海柜'):
            raw=st.text_area('柜号以空格、逗号或换行分隔，最多30单')
            if st.button('采集所选海柜'):
                nums=set(re.findall(r'\b[A-Z]{4}\d{7}\b',raw.upper()))
                selected=[k for k,r in src.items() if r['箱号'] in nums]
                if not selected or len(selected)>30 or nums-{src[k]['箱号'] for k in selected}:st.warning('请核对柜号与台账范围')
                else:
                    try:run(selected,True)
                    except api.LookupFailure as e:st.warning(str(e))
                    else:st.rerun()
    def table(rows):
        if len(rows):st.dataframe(pd.DataFrame(rows),hide_index=True,use_container_width=True)
        else:st.info('当前范围暂无记录')
    if view=='同步与接口验证':
        table([{'时间':x['checked'],'编号':x['ref'],'接口':x['kind'],'结果':x['status']} for x in logs[:150]])
        if not admin:return
        if st.button('验证库存、船期、历史、预约及闸口读取'):
            try:
                client=Client()
                sample=next((k for k in src if match(data(idx.get((k,'库存'))),src[k])),next(iter(src),None))
                if not sample:st.warning('未找到台账样本');return
                v=match(data(idx.get((sample,'库存'))),src[sample])
                checks=[]
                for key in ['库存','船期','历史事件','预约','闸口']:
                    key='事件' if key=='历史事件' else key
                    try:
                        a=time.monotonic()
                        res=client.query(key,src[sample]['箱号'],facility(v) if key in ['闸口','事件'] else '')
                        if key=='库存':v=match(res,src[sample])
                        checks.append({'接口':key,'结果':'成功' if res else '无匹配','行数':len(res),'耗时秒':round(time.monotonic()-a,2),'非空字段':','.join(k for k,val in (res or [{}])[0].items() if val is not None)})
                    except api.LookupFailure as e:
                        checks.append({'接口':key,'结果':str(e)})
                        if '429' in str(e):break
                table(checks)
            except api.LookupFailure as e:st.warning(str(e))
        with st.expander('WebSocket 事件订阅配置'):
            st.caption('生成指定柜号与车队的订阅草案。需港口授权并使用独立常驻服务，当前页面不提交订阅。')
            scac=st.text_input('授权车队 SCAC').strip().upper()
            if src and re.fullmatch('[A-Z]{2,4}',scac):
                from hou_stream import template
                number=st.selectbox('订阅柜号',sorted({r['箱号'] for r in src.values()}))
                st.download_button('下载订阅草案',json.dumps(template(number,scac),indent=2),'hou-subscription.json')
        k=st.selectbox('只读接口',list(paths))
        f=st.selectbox('码头',['BCT','BPT','TBT'])
        val=st.text_input('柜号、船舶访问编号或订舱号（船期可空）').strip().upper()
        if st.button('执行只读验证'):
            if k!='船期' and not re.fullmatch('[A-Z0-9_-]{1,40}',val):st.warning('请填写有效编号');return
            try:
                start=time.monotonic()
                rows=Client().query(k,val,f)
                st.success(f'请求成功 · {len(rows)} 条 · {time.monotonic()-start:.1f} 秒')
                if rows:
                    st.write('返回字段',list(rows[0]))
                    st.json(rows[:2],expanded=False)
            except api.LookupFailure as e:st.error(str(e))
        return
    if not src:st.info('暂无符合范围的休斯顿台账。');return
    supplier=st.multiselect('拖车供应商',sorted(set(str(r['港后拖车行']) for r in src.values())))
    if supplier:src={k:r for k,r in src.items() if str(r['港后拖车行']) in supplier}
    df=pd.DataFrame([detail(k,r,idx) for k,r in src.items()])
    if view=='海柜释放监控':
        for c,title,m in zip(st.columns(4),['可提未提','存在限制','两天内到期或超期','待核实'],[(df.状态=='可提（港口状态）')&(df.风险!='已提'),df.状态.str.contains('不可提'),df.风险.isin(['已超期','今天到期','明天到期','关注']),df.状态=='待核实']):
            c.metric(title,int(m.sum()))
        st.caption('航司覆盖值为空时仍需向船司核实。未见限制不能证明独立放行。待提柜超过4小时、已提待还空超过8小时未更新时，状态待核实。')
        changes={}
        for entry in logs:
            if entry['kind']=='库存' and entry['ref'] in src:changes.setdefault(entry['ref'],[]).append(entry)
        def action(ref):
            hist=timeline(ref,src[ref],changes.get(ref,[]))
            if not hist:return '核实港口记录'
            e=hist[-1]
            if e['状态']=='可提（港口状态）':
                hours=(now().replace(tzinfo=None)-stamp(e['首次观测时间'])).total_seconds()/3600
                if hours>=24:return '首次观测可提已超24小时，核实提柜'
                return '新增可提，跟进预约' if len(hist)>1 else '已可提，跟进预约'
            return '核实限制' if '不可提' in e['状态'] else '核对进度'
        df['运营待办']=[('已提，核实还空' if d['风险']=='已提' else '刷新或核实' if d['状态']=='待核实' else action(d['监控编号'])) for d in df.to_dict('records')]
        df.insert(2,'建议',df.pop('运营待办'))
        filt=st.multiselect('风险筛选',df.风险.unique())
        if filt:df=df[df.风险.isin(filt)]
        table(df.sort_values('码头LFD'))
        st.download_button('导出当前待办',df.to_csv(index=False).encode('utf-8-sig'),'HOU.csv')
    elif view=='提还柜核验':
        st.caption('DI / RM 采用唯一 COMPLETE 交易处理时间。港外还空需 EIR。差异为港口减台账，台账仅有日期时请按日核实。')
        table(df[['单号','柜号','供应商','出场','重柜DI处理','台账提柜','提柜差异小时','空柜RM处理','台账还空','还空差异小时']])
    elif view=='历史与费用取证':
        ref=st.selectbox('排柜单号及柜号',list(src))
        r=src[ref];d=detail(ref,r,idx)
        table([d])
        events=timeline(ref,r,logs)
        if len(events)>1 and events[-1]['LFD']!=events[-2]['LFD']:st.warning('港口 LFD 发生变化，核对最新免期。')
        table(events)
        ready=next((e for e in events if e['状态']=='可提（港口状态）'),None)
        if ready:st.info('首次观测可提 '+ready['首次观测时间'])
        start=stamp(r['ATA日期']);unload=stamp(d['卸船']);available=stamp(ready['首次观测时间']) if ready else None
        left=stamp(d['出场']);sent=stamp(r['实际送仓时间']);empty=stamp(d['空柜RM处理'])
        spans=[('到港至卸柜',start,unload),('卸柜至首次观测可提',unload,available),('首次观测可提至出场',available,left),('出场至送仓',left,sent),('送仓至还空处理',sent,empty),('到港至还空处理',start,empty)]
        table([{'环节':name,'小时':round((b-a).total_seconds()/3600,1) if a and b and b>=a else None} for name,a,b in spans])
        if d['风险'] in ('已超期','今天到期','明天到期'):st.error('核实最后免费日、限制解除及车队预约记录')
        if stamp(d['出场']) and stamp(d['码头LFD']) and stamp(d['出场']).date()>stamp(d['码头LFD']).date():st.warning('出场晚于当前码头 LFD，请核查历史变更、免期和账单')
        evidence={'台账':r,'核验':d,'状态变化':events}
        st.caption('以下原始记录可能跨航次，按时间、码头和交易编号核对。空跑、等待和滞费仍需结合预约凭证、EIR、合同与发票。')
        for k in ['事件','闸口','预约','库存']:
            x=idx.get((ref,k));evidence[k]=data(x)
            with st.expander(k+' · '+(x['status'] if x else '未查询')):st.json(evidence[k])
        st.download_button('下载核验证据',json.dumps(evidence,default=str,ensure_ascii=False,indent=2),r['箱号']+'.json')
    elif view=='预约监控':
        st.caption('按柜号返回可见预约，可能跨航次。未匹配不能证明无约。取消状态请结合预约号核实。')
        appointments=[]
        for ref in src:
            x=idx.get((ref,'预约'))
            for v in data(x) or [{}]:
                state=str(v.get('state','')).upper()
                day=stamp(v.get('appointmentDate') or v.get('apptDate') or v.get('appointment-date') or v.get('slotStart'))
                d=detail(ref,src[ref],idx)
                alert='已取消，核实改约' if 'CANCEL' in state else '核实预约'
                if day and d['码头LFD'] and str(day.date())>d['码头LFD']:alert='预约日期晚于LFD'
                elif day and day.date()<now().date() and d['风险']!='已提' and 'CANCEL' not in state:alert='已过预约日，核实出闸'
                elif v and day and 'CANCEL' not in state:alert='核实履约'
                appointments.append({'柜号':src[ref]['箱号'],'供应商':src[ref]['港后拖车行'],'提示':alert,'预约日':day,'状态':state,'预约号':str(v.get('id','')),'查询':x['status'] if x else '未查询','最近检查':str(x['checked']) if x else ''})
        table(appointments)
    elif view=='船期与产能':
        cap=st.number_input('每家车队每日模拟提柜能力（柜）',1,9999,10)
        ships=data(idx.get(('HOU','船期')))
        plan=[]
        norm=lambda s:re.sub('[^A-Z0-9]','',str(s or '').upper())
        for r in src.values():
            if r['进口实际提箱时间']:continue
            matches=[v for v in ships if norm(v.get('vesName')) and norm(v.get('ibVyg')) and norm(v['vesName'])==norm(r['实际船名']) and norm(v['ibVyg'])==norm(r['实际航次'])]
            v=matches[0] if len(matches)==1 else {}
            t=stamp(v.get('eta')) or stamp(r['ETA日期'])
            if t and 0<=(t.date()-now().date()).days<14:
                plan.append(dict(日期=str(t.date()),供应商=r['港后拖车行'],船名=r['实际船名'],航次=r['实际航次'],仓库=r['目的仓'],码头=facility(v),台账ETA=r['ETA日期'],港口ETA=api.local(v.get('eta')),访问编号=v.get('visitId')))
        if plan:
            for row in plan:
                planned=stamp(row['台账ETA']);updated=stamp(row['港口ETA'])
                row['ETA变化小时']=round((updated-planned).total_seconds()/3600,1) if updated and planned else None
            p=pd.DataFrame(plan);g=p.groupby(['日期','供应商']).size().reset_index(name='到港柜量')
            g['当日集中到港压力']=(g.到港柜量-cap).clip(lower=0)
            st.caption('以到港日模拟集中提柜压力，未匹配船期时沿用台账 ETA。')
            table(g)
        table(plan)
        if plan:
            forecast=pd.DataFrame(plan)
            for days in [7,14]:
                end=str(now().date()+timedelta(days=days-1))
                st.markdown(f'**未来 {days} 天 · 按仓库和拖车商**')
                table(forecast[forecast.日期<=end].groupby(['仓库','供应商']).size().reset_index(name='预计柜量'))
    else:
        st.caption('仅统计当前台账中可见的已完成交易。handled 与 created 的差值不能代表闸外等待时间。')
        g=[]
        for f in ['BCT','BPT','TBT']:
            part=df[df.码头==f]
            for days in [1,7,30]:
                floor=now().date()-timedelta(days=days-1)
                g.append({'码头':f,'近几天':days,**{c:sum(bool(stamp(t) and stamp(t).date()>=floor) for t in part[c]) for c in ['重柜DI处理','空柜RM处理']}})
        table(g)
        raw=[{'柜号':r['箱号'],'码头':facility(v),'类型':v.get('subType'),'状态':v.get('status'),'车队ID':v.get('trkcoId'),'处理时间':api.local(v.get('handled')),'OCR周转原值':v.get('tranFlexString07')} for ref,r in src.items() for v in data(idx.get((ref,'闸口')))]
        with st.expander('闸口交易及原始周转字段 · 含历史记录'):table(raw)
if __name__=='__main__':
    from db_backend import _pool,database_url
    try:
        print('Houston processed',run())
        with connect(None) as db:
            for row in db.execute("SELECT kind,status,count(*) FROM hou_ops_log WHERE checked>now()-interval '15 minutes' GROUP BY kind,status").fetchall():
                print('SUMMARY',row[0],row[1],row[2])
    finally:_pool(database_url()).close()
