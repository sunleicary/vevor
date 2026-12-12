import ast
import json
import os
import re
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "regression-results"
OUT.mkdir(exist_ok=True)
URL = "https://vevortms.streamlit.app/"
def literal(path, name):
    for node in ast.walk(ast.parse((ROOT / path).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise RuntimeError("Missing menu configuration: " + name)

def settled(page):
    main = page.get_by_test_id("stMain")
    main.wait_for(state="visible", timeout=120000)
    page.wait_for_timeout(1000)
    page.wait_for_function("""() => {
      const s = document.querySelector('[data-testid="stStatusWidget"]');
      const b = document.querySelector('[data-testid="stMain"]');
      return b && b.innerText.trim().length > 0 && (!s || !/running|stop|正在运行/i.test(s.innerText)) &&
        !Array.from(document.querySelectorAll('[data-testid="stSpinner"]')).some(e => e.getClientRects().length);
    }""", timeout=120000)
    page.wait_for_timeout(800)

def inspect(page):
    main = page.get_by_test_id("stMain")
    errors = []
    for el in main.locator('[data-testid="stException"], [data-testid="stAlert"]').all():
        if not el.is_visible():
            continue
        t = el.inner_text()
        if el.get_attribute("data-testid") == "stException" or el.locator('[data-testid="stAlertContentError"], [data-baseweb="notification"][kind="negative"]').count() or re.search(r"Traceback|SyntaxError|ProgrammingError|OperationalError|psycopg|无法读取数据库|加载失败|查询失败|连接失败|权限不足|无权访问|数据库.*错误", t, re.I):
            errors.append(t[:500])
    body = main.inner_text()
    if errors:
        return "FAIL", " | ".join(errors)
    if "当前为菜单占位页面" in body or "此页面仅支持 SQLite 快照备份" in body:
        return "LIMITED", "已知占位或不支持的功能"
    return "PASS", ""

def run():
    username = os.environ.get("TMS_TEST_USERNAME")
    password = os.environ.get("TMS_TEST_PASSWORD")
    if not username or not password:
        raise RuntimeError("Configure TMS_TEST_USERNAME and TMS_TEST_PASSWORD in Actions Secrets")
    menus = literal("auth.py", "MODULES")
    aliases = literal("app.py", "short_labels")
    views = literal("app.py", "workbench_views")
    results = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width":1440,"height":1000})
        page.set_default_timeout(30000)
        stage = "open"
        try:
            response = page.goto(URL, wait_until="domcontentloaded", timeout=120000)
            print("Initial HTTP status:", response.status if response else "unknown", flush=True)
            stage = "wait for login form"
            deadline = time.monotonic() + 300
            form = page.get_by_test_id("stForm").filter(has=page.locator('input[type="password"]'))
            while time.monotonic() < deadline:
                if form.count() and form.first.is_visible():
                    break
                wake = page.get_by_role("button", name=re.compile(r"wake|yes, get this app back|唤醒", re.I))
                if wake.count() and wake.first.is_visible():
                    wake.first.click(timeout=10000)
                    print("Requested Streamlit wake-up", flush=True)
                if page.get_by_test_id("stException").count():
                    raise RuntimeError("Streamlit exception before login")
                page.wait_for_timeout(3000)
            else:
                raise RuntimeError("Login form unavailable after 300 seconds")
            stage = "fill login form"
            form = form.first
            form.locator('input[type="text"]').first.fill(username)
            form.locator('input[type="password"]').first.fill(password)
            stage = "submit login"
            form.get_by_role("button", name="登录工作台", exact=True).click()
            sidebar = page.get_by_test_id("stSidebar")
            sidebar.get_by_text("运营监控", exact=False).first.wait_for(timeout=120000)
            settled(page)
        except Exception:
            # Structural diagnostics only: never dump DOM, input values, URLs with
            # query strings, or authenticated business data into public logs.
            diagnostic = {"stage": stage, "frames": len(page.frames)}
            try:
                diagnostic.update(page.evaluate("""() => ({
                    password_inputs: document.querySelectorAll('input[type=password]').length,
                    text_inputs: document.querySelectorAll('input[type=text]').length,
                    forms: document.querySelectorAll('[data-testid=stForm]').length,
                    exceptions: document.querySelectorAll('[data-testid=stException]').length,
                    alerts: document.querySelectorAll('[data-testid=stAlert]').length,
                    streamlit_app: !!document.querySelector('[data-testid=stAppViewContainer]'),
                    wake_prompt: /wake|get this app back|app is sleeping/i.test(document.body.innerText),
                    access_prompt: /sign in|request access|you do not have access/i.test(document.body.innerText),
                    connection_prompt: /connection error|unable to connect|disconnected/i.test(document.body.innerText)
                })"""))
            except Exception:
                pass
            print("Login diagnostics:", json.dumps(diagnostic), flush=True)
            (OUT / "login-diagnostics.json").write_text(json.dumps(diagnostic, indent=2), encoding="utf-8")
            if os.environ.get("TMS_TEST_SCREENSHOTS") == "true":
                try:
                    page.locator("input").evaluate_all("(els) => els.forEach(e => e.value = '')")
                    page.screenshot(path=str(OUT / "login-failure.png"), mask=[page.locator("input")])
                except Exception:
                    pass
            raise RuntimeError("Login failed at stage: " + stage + "; see login-diagnostics.json") from None
        def check(name, action):
            start = time.monotonic()
            try:
                action()
                settled(page)
                status, detail = inspect(page)
            except Exception as exc:
                status, detail = "FAIL", str(exc)[:500]
            results.append({"page":name,"status":status,"seconds":round(time.monotonic()-start,2),"detail":detail})
            # Screenshots can contain confidential production data; opt in explicitly.
            if status == "FAIL" and os.environ.get("TMS_TEST_SCREENSHOTS") == "true":
                try:
                    page.screenshot(path=str(OUT / f"failure-{len(results):02d}.png"))
                except Exception:
                    pass
            print(f"{status}: {name} ({results[-1]['seconds']}s)", flush=True)
        for idx, (group, items) in enumerate(menus.items(),1):
            for item in items:
                def navigate():
                    exp = sidebar.get_by_test_id("stExpander").filter(has=page.locator("summary").get_by_text(f"{idx:02d} {group}", exact=True))
                    summary = exp.locator("summary")
                    label = aliases.get(item,item)
                    button = exp.get_by_role("button", name=re.compile(r"^(?:▏\\s*)?" + re.escape(label) + "$"))
                    if not button.is_visible():
                        summary.click()
                    button.click()
                    page.wait_for_timeout(500)
                    exp.get_by_role("button",name=re.compile(r"^▏\\s*" + re.escape(label) + "$")).wait_for(timeout=120000)
                check(item, navigate)
                if item == "港后运营工作台-美国" and results[-1]["status"] != "FAIL":
                    for view in views:
                        def select_view():
                            combo = sidebar.get_by_test_id("stSelectbox").filter(has_text="工作台视图").get_by_role("combobox")
                            combo.click()
                            page.get_by_role("option",name=view,exact=True).click()
                            page.wait_for_timeout(800)
                        check(item+" / "+view, select_view)
        browser.close()
    (OUT / "report.json").write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf-8")
    counts = {s:sum(r["status"]==s for r in results) for s in ("PASS","FAIL","LIMITED")}
    lines = ["# VevorTMS regression", "", str(counts), "", "| Page | Status | Seconds |", "|---|---|---:|"]
    lines += [f"| {r['page']} | {r['status']} | {r['seconds']} |" for r in results]
    report = "\n".join(lines)
    (OUT / "report.md").write_text(report,encoding="utf-8")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"],"a",encoding="utf-8") as f:
            f.write(report+"\n")
    return 1 if counts["FAIL"] else 0

if __name__ == "__main__":
    raise SystemExit(run())
