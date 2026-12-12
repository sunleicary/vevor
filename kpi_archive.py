"""Lossless workbook archive; business projections are read-only."""
import json
import hashlib
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from io import BytesIO
from openpyxl import load_workbook

from db_backend import is_neon, read_sql

def ensure(conn):
    if is_neon():
        # Schema already provisioned by Neon migration.
        return
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("""CREATE TABLE IF NOT EXISTS kpi_import_files(
        id INTEGER PRIMARY KEY, month TEXT NOT NULL, source_file TEXT NOT NULL,
        sha256 TEXT NOT NULL, imported_at TEXT NOT NULL, workbook BLOB NOT NULL,
        row_count INTEGER NOT NULL DEFAULT 0, UNIQUE(month,sha256))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS kpi_import_sheets(
        file_id INTEGER NOT NULL REFERENCES kpi_import_files(id), sheet_no INTEGER NOT NULL,
        name TEXT NOT NULL, state TEXT NOT NULL, row_count INTEGER NOT NULL,
        column_count INTEGER NOT NULL, PRIMARY KEY(file_id,sheet_no))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS kpi_import_rows(
        file_id INTEGER NOT NULL, sheet_no INTEGER NOT NULL, source_row INTEGER NOT NULL,
        payload TEXT NOT NULL, PRIMARY KEY(file_id,sheet_no,source_row),
        FOREIGN KEY(file_id,sheet_no) REFERENCES kpi_import_sheets(file_id,sheet_no))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS kpi_import_active(
        month TEXT PRIMARY KEY, file_id INTEGER NOT NULL REFERENCES kpi_import_files(id))""")
    conn.commit()

def encode(v):
    if v is None or isinstance(v,(str,int,float,bool)):
        return v
    if hasattr(v,"isoformat"):
        return {"type":type(v).__name__,"value":v.isoformat()}
    return {"type":type(v).__name__,"value":str(v)}

def inspect(payload):
    book=load_workbook(BytesIO(payload),read_only=True,data_only=True)
    try:
        return [{"工作表":s.title,"行数（含表头）":s.max_row,"列数":s.max_column,"状态":s.sheet_state} for s in book.worksheets]
    finally:
        book.close()

def save(conn,payload,filename,month,replace=False):
    ensure(conn)
    digest=hashlib.sha256(payload).hexdigest()
    book=load_workbook(BytesIO(payload),read_only=True,data_only=True)
    try:
        with conn:
            if is_neon():
                conn.execute("SELECT pg_advisory_xact_lock(hashtext(?))", ("kpi_archive:"+month,))
            else:
                conn.execute("BEGIN IMMEDIATE")
            active=conn.execute("SELECT file_id FROM kpi_import_active WHERE month=?",(month,)).fetchone()
            legacy=conn.execute("SELECT 1 FROM kpi_batches_v2 WHERE month=?",(month,)).fetchone()
            if (active or legacy) and not replace:
                raise ValueError("该月已有数据，请确认切换当前批次。")
            prior=conn.execute("SELECT id,row_count FROM kpi_import_files WHERE month=? AND sha256=?",(month,digest)).fetchone()
            if prior:
                file_id,total=prior[0],prior[1]
            else:
                sql="INSERT INTO kpi_import_files(month,source_file,sha256,imported_at,workbook) VALUES(?,?,?,?,?)"
                cur=conn.execute(sql + (" RETURNING id" if is_neon() else ""), (month,filename,digest,datetime.now(timezone.utc).isoformat(),payload))
                file_id=cur.fetchone()[0] if is_neon() else cur.lastrowid
                total=0
                for no,ws in enumerate(book.worksheets,1):
                    conn.execute("INSERT INTO kpi_import_sheets VALUES(?,?,?,?,?,?)",(file_id,no,ws.title,ws.sheet_state,0,ws.max_column or 0))
                    count=0
                    width=ws.max_column or 0
                    batch=[]
                    for n,values in enumerate(ws.iter_rows(values_only=True),1):
                        count=n
                        width=max(width,len(values))
                        batch.append((file_id,no,n,json.dumps([encode(v) for v in values],ensure_ascii=False,allow_nan=False)))
                        if len(batch)>=500:
                            conn.executemany("INSERT INTO kpi_import_rows VALUES(?,?,?,?)",batch)
                            batch.clear()
                    if batch:
                        conn.executemany("INSERT INTO kpi_import_rows VALUES(?,?,?,?)",batch)
                    actual=conn.execute("SELECT COUNT(*) FROM kpi_import_rows WHERE file_id=? AND sheet_no=?",(file_id,no)).fetchone()[0]
                    if actual!=count:
                        raise RuntimeError("工作表行数校验失败")
                    conn.execute("UPDATE kpi_import_sheets SET row_count=?,column_count=? WHERE file_id=? AND sheet_no=?",(count,width,file_id,no))
                    total+=count
                conn.execute("UPDATE kpi_import_files SET row_count=? WHERE id=?",(total,file_id))
            conn.execute("INSERT INTO kpi_import_active VALUES(?,?) ON CONFLICT(month) DO UPDATE SET file_id=excluded.file_id",(month,file_id))
        return file_id,total
    finally:
        book.close()

def batches(conn):
    ensure(conn)
    import pandas as pd
    return read_sql("""SELECT f.month,f.source_file,f.imported_at,f.row_count FROM kpi_import_active a JOIN kpi_import_files f ON f.id=a.file_id
        UNION ALL SELECT month,source_file,imported_at,row_count FROM kpi_batches_v2 WHERE month NOT IN (SELECT month FROM kpi_import_active)
        ORDER BY month DESC""",conn)

def business_rows(conn,month,metrics):
    import pandas as pd
    active=conn.execute("SELECT file_id FROM kpi_import_active WHERE month=?",(month,)).fetchone()
    if not active:
        return read_sql("SELECT metric,source_row,payload FROM kpi_raw_rows_v2 WHERE month=? AND metric!='台账' ORDER BY metric,source_row",conn,params=(month,))
    result=[]
    for metric in metrics:
        sheet=conn.execute("SELECT sheet_no FROM kpi_import_sheets WHERE file_id=? AND name=?",(active[0],metric)).fetchone()
        if not sheet:
            continue
        headers=None
        for row in conn.execute("SELECT source_row,payload FROM kpi_import_rows WHERE file_id=? AND sheet_no=? AND source_row>=2 ORDER BY source_row",(active[0],sheet[0])):
            values=json.loads(row[1])
            def value(v):
                return "" if v is None else str(v.get("value","") if isinstance(v,dict) else v)
            if row[0]==2:
                headers=[value(v).strip() or f"未命名列_{i+1}" for i,v in enumerate(values)]
                continue
            if headers is None or not any(value(v).strip() for v in values):
                continue
            data={h:value(v) for h,v in zip(headers,values)}
            result.append((metric,row[0],json.dumps(data,ensure_ascii=False)))
    return pd.DataFrame(result,columns=["metric","source_row","payload"])
