"""Read PNCT Truck Turn Time / Out in an isolated, same-origin session."""
import os
import re
from collections import Counter
from datetime import datetime,timedelta
from urllib.request import build_opener,HTTPCookieProcessor,HTTPRedirectHandler,Request
from urllib.parse import urljoin,urlsplit,urlencode
from urllib.error import HTTPError
from lxml import html
from port_morning import ET

PAGE='https://piertrucker.com/Place/NJPNCT'

class Problem(Exception):
    pass

def safe(url):
    u=urlsplit(url)
    if u.scheme!='https' or u.netloc.lower()!='piertrucker.com':
        raise Problem('网站跳转地址变化，已停止')
    return url

class LocalRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        return super().redirect_request(req,fp,code,msg,headers,safe(newurl))

def fetch(email,password):
    if not email or not password:
        raise Problem('未配置 PierTrucker 账号密钥')
    client=build_opener(LocalRedirect(),HTTPCookieProcessor())
    def read(url,form=None):
        req=Request(safe(url),urlencode(form).encode() if form else None,
                    headers={'User-Agent':'VevorGtms/1.0','Accept-Language':'en-US'})
        with client.open(req,timeout=18) as r:
            return safe(r.geturl()),html.fromstring(r.read().decode('utf8','replace'))
    url,doc=read(PAGE)
    def has_turns(page):
        try:
            return bool(parse(page,datetime.now(ET))[0])
        except Problem:
            return False
    if has_turns(doc):
        return doc
    forms=doc.xpath('//form[.//input[@type="password"]]')
    if forms:
        f=forms[0]
        action=safe(urljoin(url,f.get('action') or url))
        if urlsplit(action).path.lower().rstrip('/') not in ('/login','/account/login') or f.xpath('.//*[contains(@class,"captcha")]'):
            raise Problem('登录流程变化或需要人工验证')
        fields={i.get('name'):i.get('value','') for i in f.xpath('.//input[@name and @type="hidden"]')}
        for kind,val in [('email',email),('password',password),('submit',None)]:
            inputs=f.xpath('.//input[@type=$kind and @name]',kind=kind)
            if len(inputs)!=1:
                raise Problem('登录表单变化')
            fields[inputs[0].get('name')]=val if val is not None else inputs[0].get('value','Log in')
        url,doc=read(action,fields)
        if has_turns(doc):
            return doc
        if doc.xpath('//input[@type="password"]'):
            message=' '.join(doc.xpath('//*[contains(@class,"validation-summary-errors") or contains(@class,"field-validation-error")]//text()')).lower()
            if 'invalid login' in message or 'incorrect password' in message:
                raise Problem('网站明确拒绝登录，请核对注册邮箱及密码')
            raise Problem('登录未通过，请核对账号或人工验证')
        if urlsplit(url).path.lower().rstrip('/')!='/place/njpnct':
            url,doc=read(PAGE)
    if not has_turns(doc) and doc.xpath('//input[@type="password"]'):
        raise Problem('未获得码头访问权限')
    return doc

def parse(doc,now):
    if not re.search(r'Port Newark Container Terminal|\bPNCT\b',doc.text_content(),re.I):
        raise Problem('未确认 PNCT 码头')
    counts=Counter()
    skipped=0
    for table in doc.xpath('//table'):
        rows=table.xpath('./tr|./thead/tr|./tbody/tr')
        active=False
        for row in rows:
            cells=[' '.join(c.text_content().split()) for c in row.xpath('./th|./td')]
            if len(cells)<2:
                continue
            if [s.lower() for s in cells[:2]]==['truck turn time','out']:
                active=True
                continue
            if not active:
                continue
            dur=re.fullmatch(r'(?:(\d+)\s*h(?:r|rs)?\s*)?(?:(\d+)\s*m(?:in)?)?',cells[0],re.I)
            out=re.fullmatch(r'(?:(Mon|Tue|Wed|Thu|Fri|Sat|Sun|Yesterday|Today)\s+)?(\d{1,2}:\d\d)\s*([AP]M)',cells[1],re.I)
            if not dur or not out:
                skipped+=1
                continue
            mins=int(dur[1] or 0)*60+int(dur[2] or 0)
            try:
                t=datetime.strptime(out[2]+out[3],'%I:%M%p').time()
            except ValueError:
                skipped+=1
                continue
            label=(out[1] or 'Today').title()
            ago=0 if label=='Today' else 1 if label=='Yesterday' else (now.weekday()-['Mon','Tue','Wed','Thu','Fri','Sat','Sun'].index(label))%7
            if mins<=0 or (not ago and t>now.time()):
                skipped+=1
                continue
            counts[((now.date()-timedelta(days=ago)).isoformat(),t.strftime('%H:%M'),mins,cells[1])]+=1
        if active:
            break
    if not counts:
        raise Problem('未找到可核实的出闸记录，请核对页面结构、时间或权限')
    return counts,skipped

def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS gtms_pnct_turns(
      local_day TEXT, out_time TEXT, minutes INTEGER, occurrence INTEGER, raw_out TEXT, captured TEXT,
      PRIMARY KEY(local_day,out_time,minutes,occurrence))""")
    db.execute("""CREATE TABLE IF NOT EXISTS gtms_pnct_fetch(
      local_day TEXT PRIMARY KEY, stamp TEXT, result TEXT)""")

    db.execute("""CREATE TABLE IF NOT EXISTS gtms_pnct_turn_runs(
      run_key TEXT PRIMARY KEY, stamp TEXT NOT NULL, result TEXT NOT NULL, samples INTEGER NOT NULL)""")

def collect(connect,email=None,password=None,run_key=None):
    from uuid import uuid4
    run_key=run_key or str(uuid4())
    now=datetime.now(ET)
    stamp=now.strftime('%Y-%m-%d %H:%M %Z')
    counts={}
    try:
        doc=fetch(email or os.getenv('PIERTRUCKER_USERNAME'),password or os.getenv('PIERTRUCKER_PASSWORD'))
        now=datetime.now(ET)
        counts,skipped=parse(doc,now)
        result=f'读取 {sum(counts.values())} 条，跳过 {skipped} 条'
    except Problem as ex:
        result=str(ex)
    except HTTPError as ex:
        result=f'访问失败 HTTP {ex.code}'
    except Exception as ex:
        result='采集失败 '+type(ex).__name__
    with connect(None) as db:
        schema(db)
        db.execute("INSERT INTO gtms_pnct_turn_runs VALUES(?,?,?,?)",
                   (run_key,stamp,result,sum(counts.values())))
        for (day,t,m,raw),n in counts.items():
            for i in range(n):
                db.execute("""INSERT INTO gtms_pnct_turns VALUES(?,?,?,?,?,?)
                    ON CONFLICT DO NOTHING""",(day,t,m,i,raw,stamp))
        db.execute("""INSERT INTO gtms_pnct_fetch VALUES(?,?,?) ON CONFLICT(local_day)
            DO UPDATE SET stamp=excluded.stamp,result=excluded.result""",(now.date().isoformat(),stamp,result))
    return result

def panel(st,connect,admin):
    import pandas as pd
    st.markdown('#### PNCT 卡车周转时间 · [PierTrucker](https://piertrucker.com/Place/NJPNCT)')
    st.caption('每 4 小时自动同步一次（美东时间 00:00、04:00、08:00、12:00、16:00、20:00），重复样本不重复计入。')
    if admin and st.button('立即同步 PNCT 周转记录'):
        def secret(k):
            try:
                return os.getenv(k) or st.secrets.get(k)
            except (FileNotFoundError,KeyError):
                return None
        with st.spinner('正在读取 PNCT 出闸记录'):
            collect(connect,secret('PIERTRUCKER_USERNAME'),secret('PIERTRUCKER_PASSWORD'))
    today=datetime.now(ET).date()
    with connect(None) as db:
        schema(db)
        run=db.execute('SELECT stamp,result FROM gtms_pnct_fetch ORDER BY local_day DESC LIMIT 1').fetchone()
        rows=db.execute("""SELECT local_day,out_time,minutes,raw_out FROM gtms_pnct_turns
            WHERE local_day>=? ORDER BY local_day DESC,out_time DESC""",((today-timedelta(days=29)).isoformat(),)).fetchall()
    if run:
        st.caption(f'最近同步尝试 · {run[0]} · {run[1]}')
    if not rows:
        st.info('近 30 天暂无周转样本。请确认定时任务已配置 PierTrucker 密钥。')
        return
    df=pd.DataFrame([tuple(r[i] for i in range(4)) for r in rows],columns=['日期','出闸时间','周转分钟','原始时间'])
    latest=df.iloc[0,0]
    st.caption('最近样本日 '+latest+' · 按美东时间推算页面中的日期。同一分钟、同一时长按单次页面最大出现次数去重。仅统计页面可见样本，未覆盖全天。')
    if latest!=today.isoformat():
        st.warning('今日暂无新样本，以下为历史数据。')
    values=df[df.日期==latest].周转分钟
    for col,title,value in zip(st.columns(4),['样本数','平均分钟','中位分钟','超过 120 分钟'],
        [len(values),round(values.mean(),1),values.median(),f'{(values>120).mean():.1%}']):
        col.metric(title,value)
    days=st.radio('趋势范围',[7,30],format_func=lambda d:f'近 {d} 天',horizontal=True)
    part=df[df.日期>=(today-timedelta(days=days-1)).isoformat()]
    if part.日期.nunique()>1:
        chart=part.groupby('日期').周转分钟.agg(['mean','median'])
        chart.columns=['平均分钟','中位分钟']
        chart.index=pd.to_datetime(chart.index)
        st.line_chart(chart.asfreq('D'))
    else:
        st.caption('所选范围内不足两个样本日，暂不绘制趋势。')
    with st.expander('出闸明细'):
        st.dataframe(part,hide_index=True,use_container_width=True)

if __name__=='__main__':
    from uuid import uuid4
    from db_backend import connect,_pool,database_url
    key=str(uuid4())
    try:
        status=collect(connect,run_key=key)
        with connect(None) as db:
            entry=db.execute("SELECT result,samples FROM gtms_pnct_turn_runs WHERE run_key=?",(key,)).fetchone()
            if not entry or entry[0]!=status:
                raise RuntimeError("PNCT sync log verification failed")
            print("PNCT run verified",entry[1],status)
            print("本轮新增",db.execute("SELECT count(*) FROM gtms_pnct_turns WHERE captured=(SELECT stamp FROM gtms_pnct_turn_runs WHERE run_key=?)",(key,)).fetchone()[0])
            if not entry[1]:
                print("::warning::PNCT 无新增可用采集结果，请检查同步状态")
    finally:
        _pool(database_url()).close()
