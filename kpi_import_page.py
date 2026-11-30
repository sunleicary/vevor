from monthly_supplier_entry import connect, parse_workbook, SHEETS, KPI_TABLES
from db_backend import read_sql, is_neon
from auth import is_admin
from datetime import datetime, timezone
import hashlib
import json
import pandas as pd
import streamlit as st

def show_monthly_supplier_import(df, user, import_only=False):
    st.title("国际物流服务商 KPI 数据导入" if import_only else "港后供应商 KPI 考核｜全球原始数据核对")
    st.caption("仅展示五项供应商考核指标；如工作簿包含台账，导入时仍保留其原始数据。送仓时效排除排柜单号为空的记录。")
    try:
        with connect() as conn:
            batches = read_sql("SELECT * FROM kpi_batches_v2 ORDER BY month DESC", conn)
    except Exception as exc:
        st.error(f"无法读取数据库：{exc}")
        return
    if import_only and not is_admin(user):
        st.error("仅系统管理员可导入。")
        return
    if is_admin(user):
        with st.expander("统一导入 KPI 文件", expanded=batches.empty):
            uploaded = st.file_uploader("上传完整 KPI 工作簿", type=["xlsx"], key="kpi_global_upload")
            choices = [f"{y}-{m:02d}" for y in range(2024, 2036) for m in range(1,13)]
            now = datetime.now()
            default = f"{now.year}-{now.month:02d}"
            month = st.selectbox("考核月份", choices,
                                 index=choices.index(default) if default in choices else 0,
                                 key="kpi_global_month")
            existing = month in batches["month"].tolist()
            if existing:
                st.warning("该月已有数据，重新导入将覆盖该月。")
            confirmed = st.checkbox("确认覆盖该月原始记录", key="kpi_replace_confirm") if existing else True
            if uploaded is not None and st.button("校验并预览", key="kpi_preview"):
                try:
                    with st.spinner("正在校验工作簿..."):
                        preview_rows, preview_counts = parse_workbook(uploaded.getvalue(), month)
                    st.session_state["kpi_preview_meta"] = (hashlib.sha256(uploaded.getvalue()).hexdigest(), month, preview_counts)
                    del preview_rows
                except Exception as exc:
                    st.session_state.pop("kpi_preview_meta", None)
                    st.error(f"校验失败：{exc}")
            meta = st.session_state.get("kpi_preview_meta")
            valid_preview = uploaded is not None and meta is not None and meta[:2] == (hashlib.sha256(uploaded.getvalue()).hexdigest(), month)
            if valid_preview:
                st.dataframe(pd.DataFrame([{"工作表":k,"可导入记录数":v} for k,v in meta[2].items()]),hide_index=True,use_container_width=True)
            if st.button("导入并保存全部原始记录", disabled=not valid_preview or not confirmed, type="primary"):
                try:
                    rows, counts = parse_workbook(uploaded.getvalue(), month)
                    timestamp = datetime.now(timezone.utc).isoformat()
                    with connect() as conn:
                        conn.execute("DELETE FROM kpi_raw_rows_v2 WHERE month=?", (month,))
                        conn.execute("DELETE FROM kpi_batches_v2 WHERE month=?", (month,))
                        conn.executemany("""INSERT INTO kpi_raw_rows_v2
                            (month,metric,source_row,payload,source_file,imported_at)
                            VALUES (?,?,?,?,?,?)""",
                            [(m,s,n,p,uploaded.name,timestamp) for m,s,n,p in rows])
                        conn.execute("""INSERT INTO kpi_batches_v2
                            (month,source_file,imported_at,row_count) VALUES (?,?,?,?)""",
                            (month,uploaded.name,timestamp,len(rows)))
                        if is_neon():
                            # Keep the six materialized KPI tables consistent with the legacy raw table.
                            for metric, table in KPI_TABLES.items():
                                conn.execute(f"DELETE FROM {table} WHERE month=?", (month,))
                            for metric, table in KPI_TABLES.items():
                                subset = []
                                for m, sheet, source_row, payload in rows:
                                    if sheet != metric:
                                        continue
                                    data = json.loads(payload)
                                    subset.append((m, source_row,
                                                   str(data.get("排柜单号", "")).strip(),
                                                   str(data.get("港后拖车行", "")).strip(),
                                                   payload, uploaded.name, timestamp))
                                conn.executemany(
                                    f"""INSERT INTO {table}
                                    (month,source_row,order_no,supplier,payload,source_file,imported_at)
                                    VALUES (?,?,?,?,?::jsonb,?,?)""", subset)
                        conn.commit()
                    st.success(f"已保存 {len(rows):,} 条原始明细。")
                    st.dataframe(pd.DataFrame([{"指标":k,"导入记录数":counts.get(k,0)} for k in SHEETS]),
                                 hide_index=True,use_container_width=True)
                    st.rerun()
                except Exception as exc:
                    st.error(f"导入失败，原有数据保持不变：{exc}")
            st.caption("再次导入相同考核月份将覆盖该月原始记录；不会修改 Excel 中的原始考核结果。")
    if import_only:
        st.subheader("已导入月份与来源记录")
        st.dataframe(batches, hide_index=True, use_container_width=True)
        st.caption("当前使用 SQLite；云端实例重启可能丢失本地数据库，请及时备份 supplier_kpi.db。")
        return
