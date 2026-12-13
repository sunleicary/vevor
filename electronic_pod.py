import hashlib
import secrets
from datetime import datetime, timezone, timedelta
import streamlit as st
from db_backend import connect

def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()

def init():
    with connect(None) as c:
        c.execute("""CREATE TABLE IF NOT EXISTS electronic_pod_v1 (
            token_hash TEXT PRIMARY KEY, order_no TEXT NOT NULL,
            container_no TEXT NOT NULL, supplier TEXT NOT NULL, warehouse TEXT NOT NULL,
            issued_by TEXT NOT NULL, expires_at TIMESTAMPTZ NOT NULL,
            submitted_at TIMESTAMPTZ, receiver TEXT, driver TEXT, status TEXT,
            remarks TEXT, photo BYTEA, photo_type TEXT, revoked BOOLEAN NOT NULL DEFAULT FALSE
        )""")

def admin_page(user):
    st.title("电子POD签收 / Electronic POD")
    init()
    order = st.text_input("排柜单号").strip()
    if order:
        with connect(None) as c:
            rows = c.execute('SELECT "排柜单号", "箱号", "港后拖车行", "目的仓" FROM containers WHERE "排柜单号"=? LIMIT 2', (order,)).fetchall()
        if len(rows) != 1:
            st.warning("未找到唯一任务")
        else:
            row = rows[0]
            st.write(dict(row))
            if st.button("生成司机专属签收链接"):
                token = secrets.token_urlsafe(32)
                with connect(None) as c:
                    c.execute("INSERT INTO electronic_pod_v1 (token_hash,order_no,container_no,supplier,warehouse,issued_by,expires_at) VALUES (?,?,?,?,?,?,?)",
                        (digest(token), order, str(row["箱号"] or ""), str(row["港后拖车行"] or ""), str(row["目的仓"] or ""), user["username"], datetime.now(timezone.utc)+timedelta(days=3)))
                st.session_state["pod_link"] = "https://vevorgtms.streamlit.app/?pod="+token
    if st.session_state.get("pod_link"):
        st.code(st.session_state["pod_link"], language=None)
    with connect(None) as c:
        records = c.execute("SELECT token_hash, order_no, container_no, supplier, warehouse, expires_at, submitted_at, receiver, driver, status, remarks, revoked FROM electronic_pod_v1 ORDER BY expires_at DESC LIMIT 100").fetchall()
    for r in records:
        with st.expander(f'{r["container_no"]} | {r["status"] or "Pending"}'):
            st.write({k:v for k,v in r.items() if k!="token_hash"})
            if r["submitted_at"]:
                with connect(None) as c:
                    photo = c.execute("SELECT photo, photo_type FROM electronic_pod_v1 WHERE token_hash=?", (r["token_hash"],)).fetchone()
                if photo and photo["photo"]:
                    st.download_button("下载现场照片", bytes(photo["photo"]), file_name="pod."+("png" if photo["photo_type"]=="image/png" else "jpg"), mime=photo["photo_type"], key="photo"+r["token_hash"])
            elif not r["revoked"] and st.button("撤销链接", key=r["token_hash"]):
                with connect(None) as c:
                    c.execute("UPDATE electronic_pod_v1 SET revoked=TRUE WHERE token_hash=? AND submitted_at IS NULL", (r["token_hash"],))
                st.rerun()

def driver_page(token):
    st.markdown("<style>[data-testid='stSidebar'],[data-testid='stSidebarCollapsedControl']{display:none!important}.block-container{max-width:560px;padding:1.5rem 1rem}</style>", unsafe_allow_html=True)
    st.title("Electronic POD")
    st.caption("Delivery confirmation / 送仓签收")
    if not isinstance(token,str) or len(token)!=43:
        st.error("Invalid link"); return
    init()
    key = digest(token)
    with connect(None) as c:
        r = c.execute("SELECT * FROM electronic_pod_v1 WHERE token_hash=? AND expires_at>NOW() AND NOT revoked", (key,)).fetchone()
    if not r:
        st.error("Invalid or expired link / 链接无效或过期"); return
    if r["submitted_at"]:
        st.success("Already submitted / 已提交"); return
    st.subheader(r["container_no"])
    st.write("Warehouse / 仓库:", r["warehouse"])
    st.write("Carrier / 拖车商:", r["supplier"])
    with st.form("pod_delivery"):
        driver = st.text_input("Driver name / 司机姓名", max_chars=100)
        status = st.radio("Delivery status / 交付状态", ["Received","Received with exceptions","Unattended drop"])
        receiver = st.text_input("Receiver typed signature / 收货人电子签名（输入姓名）", max_chars=100)
        remarks = st.text_area("Remarks / 异常或甩柜授权说明", max_chars=1000)
        photo = st.file_uploader("Delivery photo / 现场照片", type=["jpg","jpeg","png"])
        consent = st.checkbox("I confirm the information is accurate; the receiver personally entered their name if applicable. / 确认信息真实，适用时由收货人本人输入姓名。")
        submit = st.form_submit_button("Submit POD / 提交", use_container_width=True)
    if not submit: return
    if not driver.strip() or not consent or not photo or (status!="Unattended drop" and not receiver.strip()) or (status!="Received" and not remarks.strip()):
        st.error("Please complete required information / 请填写必填信息"); return
    data = photo.getvalue()
    if len(data)>2*1024*1024 or not (data.startswith(b"\xff\xd8\xff") or data.startswith(b"\x89PNG\r\n\x1a\n")):
        st.error("JPEG/PNG only, maximum 2 MB / 照片最大2MB"); return
    mime = "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"
    with connect(None) as c:
        changed = c.execute("UPDATE electronic_pod_v1 SET submitted_at=NOW(), receiver=?, driver=?, status=?, remarks=?, photo=?, photo_type=? WHERE token_hash=? AND submitted_at IS NULL AND NOT revoked AND expires_at>NOW()",
            (receiver.strip() if status!="Unattended drop" else "",driver.strip(),status,remarks.strip(),data,mime,key)).rowcount
    if changed:
        st.success("Submitted / 提交成功")
    else:
        st.error("Link expired or already used")
