"""VevorTms scheduled jobs. GitHub owns the clock and per-job concurrency."""
import os
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo('America/New_York')
UTC = timezone.utc
ROOT = 'https://github.com/sunleicary/vevor/actions/'
# name, script, timezone, default first hour, minute, supported intervals
JOBS = {
    'port-morning': ('美国港区周转及 PNCT 公告','port_morning.py',ET,10,0,(24,)),
    'pnct-turns': ('PNCT 卡车周转','pnct_turns.py',UTC,5,0,(72,)),
    'hou-sync': ('休斯顿综合运营','hou_ops.py',UTC,0,7,(4,8,12,24)),
    'hou-yard': ('休斯顿海柜释放','hou_yard.py',UTC,0,0,(8,24)),
    'sav-yard': ('萨凡纳海柜释放检查','savannah_release_monitor.py',UTC,0,17,(1,2,4,8,12,24)),
}


def slot(key, instant, interval, forward=False):
    _,_,zone,start,minute,_ = JOBS[key]
    t = instant.astimezone(zone)
    today = t.replace(hour=start,minute=minute,second=0,microsecond=0)
    if key == "pnct-turns":
        today = datetime(2026, 12, 18, 5, tzinfo=UTC)
    index = (t-today)//timedelta(hours=interval)
    return (today+timedelta(hours=(index+int(forward))*interval)).astimezone(ET)


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS gtms_job_config (
        job text PRIMARY KEY, enabled boolean NOT NULL, hours integer NOT NULL,
        changed timestamptz DEFAULT now(), actor text)""")
    db.execute("""CREATE TABLE IF NOT EXISTS gtms_job_runs (
        id bigserial PRIMARY KEY, job text NOT NULL, started timestamptz DEFAULT now(),
        finished timestamptz, trigger_kind text, result text, detail text, run_id text)""")
    db.execute("CREATE INDEX IF NOT EXISTS gtms_job_recent ON gtms_job_runs(job,id DESC)")


def config(db,key):
    row=db.execute("SELECT enabled,hours FROM gtms_job_config WHERE job=?",(key,)).fetchone()
    if key == "pnct-turns":
        return (row[0] if row else True, JOBS[key][-1][0])
    return (row[0],row[1]) if row else (True,JOBS[key][-1][0])


def eligible(key,event,instant,enabled,hours):
    if event!='schedule':
        return True
    if key == "pnct-turns":
        return enabled and slot(key,instant,24)==slot(key,instant,JOBS[key][-1][0])
    return enabled and slot(key,instant,JOBS[key][-1][0])==slot(key,instant,hours)


def outcome(key,log,code):
    import re
    if code:
        return '失败',f'退出码 {code}，请查看执行日志'
    if key=='pnct-turns':
        n=re.search(r'PNCT run verified (\d+)',log)
        added=re.search(r'本轮新增 (\d+)',log)
        if not n or not int(n[1]):
            return '预警','未采到有效样本，请核对登录与数据源'
        return '完成',f"读取 {n[1]} 条，新增 {added[1] if added else '未知'} 条"
    if key=='port-morning':
        if '::warning::' in log:
            return '预警','PNCT 当日公告待核实'
        return '完成','、'.join(k for k in ('PNCT','PierTrucker') if k in log)+' 已保存' if 'saved' in log else '已有当日记录'
    if key=='hou-yard':
        m=re.search(r'verified (\d+) (\d+) (\d+)',log)
        if not m:
            return '预警','无回读统计'
        return ('完成' if int(m[2]) else '预警'),f'{m[1]} 页，在场 {m[2]} 柜，可提 {m[3]} 柜'
    if key=='sav-yard':
        m=re.search(r'已更新 (\d+)，剩余 (\d+)',log)
        if not m:
            return '未请求','共享额度冷却中' if '共享额度下次开放' in log else '暂无到期海柜'
        hit=re.search(r'明确可提判断 (\d+)',log)
        return ('完成' if hit and int(hit[1]) else '预警'),f"更新 {m[1]} 柜，明确可提或不可提 {hit[1] if hit else '未知'} 柜，剩余 {m[2]} 柜"
    n=re.search(r'Houston processed (\d+)',log)
    rows=re.findall(r'^SUMMARY \S+ (.+) (\d+)$',log,re.M)
    success=sum(int(v) for k,v in rows if k=='成功')
    missing=sum(int(v) for k,v in rows if k=='无匹配')
    errors=sum(int(v) for k,v in rows if k not in ('成功','无匹配'))
    return ('预警' if errors or (rows and not success) else '完成'),f"库存查询 {n[1] if n else '未知'} 柜，近15分钟成功 {success}，无匹配 {missing}，异常 {errors}"


def run(key):
    import subprocess
    from db_backend import connect
    event=os.getenv('GITHUB_EVENT_NAME','manual')
    with connect(None) as db:
        schema(db)
        if not eligible(key,event,datetime.now(UTC),*config(db,key)):
            print('Scheduled slot disabled by task center')
            return 0
        rid=db.execute("""INSERT INTO gtms_job_runs(job,trigger_kind,result,run_id)
            VALUES(?,?,'执行中',?) RETURNING id""",(key,event,os.getenv('GITHUB_RUN_ID',''))).fetchone()[0]
    result,detail='失败','启动或执行异常'
    try:
        proc=subprocess.run([sys.executable,JOBS[key][1]],stdout=subprocess.PIPE,
                            encoding='utf8',errors='replace')
        print(proc.stdout)
        result,detail=outcome(key,proc.stdout,proc.returncode)
        print(result,detail)
        return proc.returncode
    finally:
        with connect(None) as db:
            db.execute('UPDATE gtms_job_runs SET finished=now(),result=?,detail=? WHERE id=?',
                       (result,detail,rid))


def fmt(t):
    return t.astimezone(ET).strftime('%m-%d %H:%M %Z') if t else '—'


def show(user):
    import streamlit as st
    from auth import is_admin
    from db_backend import connect
    if not is_admin(user):
        st.error('仅系统管理员可访问。')
        return
    st.title('定时任务管理中心')
    st.caption('VevorTms · 美东时间 · 计划时间按 GitHub Actions 配置换算，实际启动可能延迟。')
    st.button('刷新运行记录')
    now=datetime.now(UTC)
    rows=[]
    logs={}
    with connect(None) as db:
        schema(db)
        for key,(name,script,zone,start,minute,options) in JOBS.items():
            enabled,hours=config(db,key)
            history=db.execute("""SELECT started,finished,result,detail,trigger_kind,run_id
                FROM gtms_job_runs WHERE job=? ORDER BY id DESC LIMIT 100""",(key,)).fetchall()
            logs[key]=(enabled,hours,history)
            last=history[0] if history else None
            state=last[2] if last else '暂无记录'
            if last and not last[1] and now-last[0]>timedelta(hours=1):
                state='执行超时'
            scheduled=next((r for r in history if r[4]=='schedule'),None)
            if enabled and scheduled and now-scheduled[0]>timedelta(hours=hours+1):
                state='调度逾期'
            if not enabled:
                state='已暂停'
            rows.append({'任务':name,'状态':state,'周期':f'{hours} 小时','最近启动':fmt(last[0]) if last else '—',
                         '下次计划':fmt(slot(key,now,hours,True)) if enabled else '—',
                         '最近结果':last[3] if last else '等待首次执行'})
    for c,label,value in zip(st.columns(4),['后台任务','已启用','需关注','暂无记录'],
            [len(rows),sum(v[0] for v in logs.values()),sum(x['状态'] in ('失败','预警','执行超时','调度逾期') for x in rows),sum(not v[2] for v in logs.values())]):
        c.metric(label,value)
    st.dataframe(rows,hide_index=True,use_container_width=True)
    st.caption('运行记录从管理中心上线后开始。未请求表示本轮未调用港口接口。萨凡纳按小时检查，单柜目标每 8 小时更新，每批最多 50 柜。')
    key=st.selectbox('管理任务',list(JOBS),format_func=lambda k:JOBS[k][0])
    name,script,zone,start,minute,options=JOBS[key]
    enabled,hours,history=logs[key]
    st.caption(f'{script} · 基础调度时区 {zone} · 仅调整自动执行，手动执行和文件变更触发不受影响。')
    with st.form('schedule_'+key):
        a,b=st.columns(2)
        on=a.toggle('启用定时采集',value=enabled)
        interval=b.selectbox('自动执行间隔（小时）',options,index=options.index(hours),disabled=len(options)==1)
        save=st.form_submit_button('保存设置')
    if save:
        with connect(None) as db:
            db.execute("""INSERT INTO gtms_job_config(job,enabled,hours,actor) VALUES(?,?,?,?)
                ON CONFLICT(job) DO UPDATE SET enabled=excluded.enabled,hours=excluded.hours,
                actor=excluded.actor,changed=now()""",(key,on,interval,str(user.get('username','admin'))))
        st.rerun()
    st.caption('调整间隔后，基础工作流仍按原时间启动，不符合计划的轮次会跳过采集。手动执行请在 GitHub 选择 Run workflow。')
    st.link_button('前往 GitHub 手动执行或查看日志 ↗',ROOT+'workflows/'+key+'.yml')
    st.subheader('最近 100 次执行')
    if history:
        st.dataframe([{'开始':fmt(r[0]),'结束':fmt(r[1]),'触发':{'schedule':'定时','push':'文件变更','workflow_dispatch':'手动'}.get(r[4],r[4]),
                       '状态':r[2],'结果':r[3],'日志':ROOT+'runs/'+r[5] if r[5] else None} for r in history],
                     column_config={'日志':st.column_config.LinkColumn('日志',display_text='查看')},
                     hide_index=True,use_container_width=True)
    else:
        st.info('尚无本任务的运行记录。')


if __name__=='__main__':
    from db_backend import _pool,database_url
    try:
        sys.exit(run(sys.argv[1]))
    finally:
        _pool(database_url()).close()
