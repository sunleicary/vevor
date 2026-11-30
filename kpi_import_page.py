from contextlib import closing
from datetime import datetime
import hashlib
import pandas as pd
import streamlit as st
from auth import is_admin
from monthly_supplier_entry import connect
import kpi_archive as archive

def show_monthly_supplier_import(df,user,import_only=False):
    st.title("国际物流服务商 KPI 数据导入")
    if not is_admin(user):
        st.error("仅系统管理员可导入。")
        return
    st.caption("完整归档原始 Excel 和所有工作表；不筛选、不去重、不判责。公式及格式保存在原始文件中，行数据保存 Excel 缓存值。")
    with closing(connect()) as conn:
        archive.ensure(conn)
        history=pd.read_sql_query("SELECT f.id,f.month,f.source_file,f.imported_at,f.row_count,CASE WHEN a.file_id=f.id THEN '当前' ELSE '历史' END AS status FROM kpi_import_files f LEFT JOIN kpi_import_active a ON a.file_id=f.id ORDER BY f.id DESC",conn)
        months=archive.batches(conn)["month"].tolist()
        month=st.text_input("归档月份（YYYY-MM）",datetime.now().strftime("%Y-%m"))
        upload=st.file_uploader("上传完整 KPI Excel",type=["xlsx"])
        confirmed=st.checkbox("确认将该月当前分析批次切换为此文件（保留历史）") if month in months else True
        if upload is not None:
            payload=upload.getvalue()
            if st.button("校验并预览"):
                try:
                    datetime.strptime(month,"%Y-%m")
                    st.session_state["archive_preview"]=(hashlib.sha256(payload).hexdigest(),month,archive.inspect(payload))
                except Exception as exc:
                    st.session_state.pop("archive_preview",None)
                    st.error(str(exc))
            meta=st.session_state.get("archive_preview")
            valid=bool(meta and meta[:2]==(hashlib.sha256(payload).hexdigest(),month))
            if valid:
                st.dataframe(meta[2],hide_index=True)
            if st.button("保存完整原始工作簿",disabled=not valid or not confirmed,type="primary"):
                try:
                    with st.spinner("正在归档全部工作表并核对行数..."):
                        file_id,total=archive.save(conn,payload,upload.name,month,confirmed and month in months)
                    st.session_state["archive_result"]=f"归档成功：批次 {file_id}，{total:,} 行（含表头及空行）"
                    st.rerun()
                except Exception as exc:
                    st.error(f"导入失败：{exc}")
        if st.session_state.get("archive_result"):
            st.success(st.session_state.pop("archive_result"))
        st.subheader("原始文件归档历史")
        st.dataframe(history,hide_index=True)
        if not history.empty:
            file_id=st.selectbox("查看归档批次",history["id"].tolist())
            st.dataframe(pd.read_sql_query("SELECT name,state,row_count,column_count FROM kpi_import_sheets WHERE file_id=? ORDER BY sheet_no",conn,params=(file_id,)),hide_index=True)
            if st.button("准备原始文件下载"):
                row=conn.execute("SELECT source_file,workbook FROM kpi_import_files WHERE id=?",(file_id,)).fetchone()
                st.download_button("下载原始 Excel",row[1],file_name=row[0])
        st.caption("SQLite 云端磁盘可能随实例重建丢失，请及时备份 supplier_kpi.db。")
