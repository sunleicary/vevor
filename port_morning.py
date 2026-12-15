"""Daily Eastern-time snapshots. Never use regional figures as PNCT measurements."""
import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo
from urllib.request import urlopen, Request
from urllib.error import HTTPError
from lxml import html

ET=ZoneInfo("America/New_York")
URL="https://www.pnct.net/DailyUpdate"
LEVELS={"LIGHT":"轻度","NORMAL":"正常","MODERATE":"中等繁忙","HEAVY":"繁忙","VERY HEAVY":"非常繁忙","CLOSED":"关闭","CONGESTED":"拥堵","BUSY":"繁忙","CLEAR":"畅通"}

def parse_notice(raw):
    root=html.fromstring(raw)
    for node in root.xpath('//script|//style'):
        node.drop_tree()
    text=' '.join(' '.join(root.itertext()).split())
    gate=re.search(r'Gate Conditions?\s*[:：-]?\s*(?:@|at)?\s*(?:(\d{1,2}(?::\d\d)?\s*[ap]\.?m\.?)\s*[-–—:]?\s*)?(VERY HEAVY|LIGHT|NORMAL|MODERATE|HEAVY|CLOSED|CONGESTED|BUSY|CLEAR)\b',text,re.I)
    if not gate:
        raise ValueError("公告未识别到闸口等级")
    dates=re.findall(r'[A-Za-z]+ \d{1,2},? 20\d\d',text[:gate.start()])
    if not dates:
        raise ValueError("公告无日期")
    day=datetime.strptime(dates[-1].replace(',',''),'%B %d %Y').date().isoformat()
    return dict(day=day,time=gate[1] or '未标明',level=gate[2].upper(),original=gate[0],url=URL)

def notice():
    from pathlib import Path
    archive=Path(__file__).with_name('pnct_daily.txt')
    if archive.exists():
        entry=parse_notice(archive.read_text(encoding='utf-8'))
        if entry['day']==datetime.now(ET).date().isoformat():
            return entry
    with urlopen(Request(URL,headers={'User-Agent':'VevorGtms/1.0'}),timeout=15) as response:
        return parse_notice(response.read().decode('utf8','replace'))

def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS gtms_port_morning(
       source TEXT NOT NULL, day TEXT NOT NULL, stamp TEXT NOT NULL, payload TEXT,
       problem TEXT NOT NULL, PRIMARY KEY(source,day))""")

def record(db,source,day,stamp,value,error=''):
    db.execute("""INSERT INTO gtms_port_morning(source,day,stamp,payload,problem) VALUES(?,?,?,?,?)
      ON CONFLICT(source,day) DO UPDATE SET stamp=excluded.stamp,payload=excluded.payload,
      problem=excluded.problem WHERE excluded.payload IS NOT NULL OR gtms_port_morning.payload IS NULL""",
      (source,day,stamp,json.dumps(value,ensure_ascii=False) if value is not None else None,error))

def read(db,source):
    records=[]
    for row in db.execute("SELECT day,stamp,payload,problem FROM gtms_port_morning WHERE source=? ORDER BY day DESC LIMIT 90",(source,)).fetchall():
        d,s,p,e=(row[i] for i in range(4))
        try:
            value=json.loads(p) if p else None
            if value is not None:
                if source=='PNCT':
                    if not isinstance(value,dict) or value.get('day')!=d or value.get('level') not in LEVELS or not all(isinstance(value.get(k),str) for k in ('time','original')):
                        raise ValueError
                elif not isinstance(value,list) or not all(isinstance(r,list) and len(r)==10 and (r[3] is None or isinstance(r[3],int)) for r in value):
                    raise ValueError
        except (TypeError,ValueError):
            value,e=None,'数据格式异常，请重新采集'
        records.append((d,s,value,e))
    return records

def sync(connect,home,pnct=notice,*,notice_only=False,force=False):
    now=datetime.now(ET)
    day=now.date().isoformat()
    stamp=now.strftime('%Y-%m-%d %H:%M %Z')
    failed=[]
    with connect(None) as db:
        schema(db)
    for source,fetch in [('PNCT',pnct),('PierTrucker',home)]:
        if notice_only and source!='PNCT':
            continue
        if not force:
            with connect(None) as db:
                if any(d==day and v for d,_,v,_ in read(db,source)):
                    continue
        problem=''
        value=None
        try:
            value=fetch()
            if source=='PNCT' and value['day']!=day:
                problem='官网公告日期为 '+value['day']+'，未取得当日公告'
                value=None
        except HTTPError as exc:
            problem='来源返回 HTTP '+str(exc.code)
        except Exception as exc:
            problem='读取或解析失败 '+type(exc).__name__
        with connect(None) as db:
            record(db,source,day,stamp,value,problem)
        print(source,day,problem or 'saved')
        if problem:
            failed.append(source)
    return failed

if __name__=='__main__':
    from db_backend import connect,_pool,database_url
    from terminal_congestion import fetch_home
    try:
        import os
        event=os.getenv('GITHUB_EVENT_NAME')
        failed=sync(connect,lambda:fetch_home()[0],notice_only=event=='push',force=event=='workflow_dispatch')
    finally:
        _pool(database_url()).close()
    if failed:
        if "PierTrucker" in failed:
            raise SystemExit(1)
        print("::warning::PNCT daily notice pending official verification")

