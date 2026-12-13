"""Shared VEVOR-inspired visual theme for Streamlit pages."""
import streamlit as st
import pandas as pd
from functools import wraps

CSS = '''<style>
:root {--gtms-bg:#f5f5f7;--gtms-ink:#1d1d1f;--gtms-blue:#0071e3;--gtms-muted:#6e6e73;--gtms-line:#e2e2e7}
.stApp {background:var(--gtms-bg);color:var(--gtms-ink);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
[data-testid="stMainBlockContainer"],.block-container {max-width:1800px;padding:1.6rem 2rem 2rem}
h1,h2,h3,h4,h5 {color:#1d1d1f;letter-spacing:-.025em;font-weight:650}
h1 {font-size:1.85rem} h2 {font-size:1.35rem} h3 {font-size:1.12rem}
[data-testid="stMain"] [data-testid="stVerticalBlock"] {gap:.85rem}
[data-testid="stCaptionContainer"] p {color:#6e6e73;font-size:.78rem}
[data-testid="stSidebar"] {background:#fafafc;border-right:1px solid #dedee3;color:#1d1d1f}
[data-testid="stSidebar"] [data-testid="stVerticalBlock"] {gap:.25rem}
[data-testid="stSidebar"] [data-testid="stExpander"] details {border:0;background:transparent}
[data-testid="stSidebar"] [data-testid="stExpander"] summary {border-radius:9px;padding:8px 10px;background:transparent}
[data-testid="stSidebar"] [data-testid="stExpander"] summary p {font-size:.86rem;font-weight:650;color:#3a3a40}
[data-testid="stSidebar"] [data-testid="stExpander"] summary:hover {background:#ededf2}
[data-testid="stSidebar"] [data-testid="stExpanderDetails"] {padding:.15rem .15rem .35rem .65rem}
[data-testid="stSidebar"] [class*="st-key-gtms_tree_"] button {width:100%;justify-content:flex-start;text-align:left;border:0;background:transparent;color:#45454b;min-height:34px;border-radius:8px;padding:6px 10px;box-shadow:none}
[data-testid="stSidebar"] [class*="st-key-gtms_tree_"] button p {text-align:left;width:100%;font-size:.82rem;line-height:1.4;color:inherit}
[data-testid="stSidebar"] [class*="st-key-gtms_tree_"] button:hover {background:#eaeaf0}
[data-testid="stSidebar"] [class*="st-key-gtms_tree_"] button[kind="primary"] {background:#e2efff;color:#005bbd;font-weight:650}
[data-testid="stSidebar"] [data-testid="stWidgetLabel"] p {color:#55555c;font-size:.8rem}
[data-testid="stMetric"] {background:#fff;border:1px solid #e5e5ea;border-radius:16px;padding:15px 16px;box-shadow:0 3px 12px #00000005}
[data-testid="stMetricLabel"] p {font-size:.78rem;color:#66666e;font-weight:500;white-space:normal}
[data-testid="stMetricValue"] {font-size:1.75rem;font-weight:650;letter-spacing:-.035em;color:#1d1d1f;font-variant-numeric:tabular-nums}
[data-testid="stVerticalBlockBorderWrapper"] > div[style*="border"],[data-testid="stVerticalBlock"][style*="border"] {background:white;border-radius:16px;border-color:#e5e5ea;box-shadow:0 3px 14px #00000005}
[data-testid="stDataFrame"] {border:1px solid #e1e1e6;border-radius:12px;overflow:hidden}
[data-testid="stTabs"] [data-baseweb="tab-list"] {gap:4px;border-bottom:1px solid #dedee4}
[data-testid="stTabs"] button[role="tab"] {color:#66666e;font-weight:550;padding:9px 13px;border-radius:8px 8px 0 0}
[data-testid="stTabs"] button[role="tab"][aria-selected="true"] {color:#0068d8;background:transparent}
.stButton button,[data-testid="stDownloadButton"] button,[data-testid="stFormSubmitButton"] button {border-radius:10px;min-height:34px;font-weight:550}
.stButton button[kind="primary"],[data-testid="stFormSubmitButton"] button[kind="primary"] {background:#0071e3;border-color:#0071e3;color:white}
[data-baseweb="input"],[data-baseweb="select"] > div {border-radius:10px}
.vevor-topbar {display:flex;align-items:center;gap:16px;flex-wrap:wrap;background:white;padding:16px 20px;border-radius:16px;border:1px solid #e5e5ea;margin-bottom:.5rem}
.vevor-logo,.vevor-sidebar-logo {font-weight:800;color:#f45b22;letter-spacing:-.055em;font-size:1.6rem}
.vevor-sidebar-logo {padding:6px 10px;margin-bottom:4px}
.vevor-sidebar-logo span {display:block;font-size:.72rem;color:#6e6e73;letter-spacing:0}
.vevor-divider {height:28px;width:1px;background:#dedee4}
.vevor-title {font-size:1.3rem;font-weight:650;color:#1d1d1f;flex:1}
.vevor-tag {font-size:.75rem;background:#e8f2ff;color:#005bbd;padding:6px 10px;border-radius:20px}
.vevor-subtitle,.gtms-kpi-label {font-size:.78rem;color:#6e6e73}
.gtms-filter-title {font-size:.85rem;font-weight:650;color:#1d1d1f;border-top:1px solid #dedee4;padding-top:10px}
div[class*="st-key-overview_metric_"]:not([class*="close"]) button {background:white;border:1px solid #e5e5ea;border-radius:14px;min-height:78px;width:100%;padding:8px;box-shadow:0 3px 12px #00000005}
div[class*="st-key-overview_metric_"]:not([class*="close"]) button p {font-size:.75rem;color:#6e6e73;white-space:normal;text-align:center}
div[class*="st-key-overview_metric_"] button p strong {display:inline-block;font-size:1.5rem;color:#1d1d1f;font-weight:650}
div[class*="st-key-overview_metric_"][class$="_3"] button strong {color:#c93434}
div[class*="st-key-overview_metric_"][class$="_7"] button strong {color:#9a6700}
[data-testid="stVegaLiteChart"],[data-testid="stPlotlyChart"] {background:white;border:1px solid #e5e5ea;border-radius:16px;padding:10px}
[data-testid="stToolbar"],[data-testid="stDecoration"] {display:none}
[data-testid="stHeader"] {background:transparent}
@media(max-width:900px){[data-testid="stMainBlockContainer"],.block-container{padding:3rem .9rem 1rem}h1{font-size:1.45rem}}

/* Apple Pro: high-contrast graphite navigation and crisp content. */
.stApp {background:#e9edf2;color:#17212e}
[data-testid="stSidebar"] {background:#192638!important;border-right:1px solid #34465e!important;color:#f3f6fb!important}
[data-testid="stSidebar"] [data-testid="stExpander"] summary {background:#25364b;border-radius:8px}
[data-testid="stSidebar"] [data-testid="stExpander"] summary p {color:#f4f7fc!important;font-weight:650}
[data-testid="stSidebar"] [data-testid="stExpander"] summary svg {color:#b8c9dd!important}
[data-testid="stSidebar"] [data-testid="stExpander"] summary:hover {background:#344b65}
[data-testid="stSidebar"] [data-testid="stExpanderDetails"] {border-left:1px solid #42546c}
[data-testid="stSidebar"] [class*="st-key-gtms_tree_"] button {color:#dbe5f2!important;background:transparent!important}
[data-testid="stSidebar"] [class*="st-key-gtms_tree_"] button:hover {background:#304762!important;color:#fff!important}
[data-testid="stSidebar"] [class*="st-key-gtms_tree_"] button[kind="primary"] {background:#075dbb!important;color:#fff!important;border-left:3px solid #79baff!important;font-weight:650}
[data-testid="stSidebar"] [class*="st-key-gtms_tree_"] button[kind="primary"]:hover {background:#084f9e!important}
[data-testid="stSidebar"] [class*="st-key-gtms_tree_"] button p {color:inherit!important}
[data-testid="stSidebar"] [data-testid="stCaptionContainer"] p,[data-testid="stSidebar"] [data-testid="stWidgetLabel"] p,[data-testid="stSidebar"] [data-testid="stCheckbox"] label p {color:#dbe5f2!important}
[data-testid="stSidebar"] [data-baseweb="select"] > div,[data-testid="stSidebar"] [data-baseweb="input"] {background:#fff!important;color:#17212e!important}
[data-testid="stSidebar"] [data-baseweb="select"] *,[data-testid="stSidebar"] [data-baseweb="input"] input {color:#17212e!important}
[data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"] svg {color:#dbe5f2!important}
[data-testid="stSidebar"] .vevor-sidebar-logo {color:#ff7945!important}
[data-testid="stSidebar"] .gtms-filter-title {color:#f3f6fb;border-color:#42546c}
[data-testid="stSidebar"] .st-key-logout_user button {background:#25364b;color:#f3f6fb;border:1px solid #62758d}
[data-testid="stSidebar"] hr {border-color:#42546c}
[data-testid="stMetric"],[data-testid="stVegaLiteChart"],[data-testid="stPlotlyChart"] {border-color:#cdd5df;box-shadow:0 3px 12px #17212e0b}
[data-testid="stMetricLabel"] p,.gtms-kpi-label {color:#465568}
[data-testid="stMetricValue"] {color:#102d50}
[data-testid="stCaptionContainer"] p {color:#505d6d}
[data-testid="stTabs"] button[role="tab"][aria-selected="true"] {color:#005bbd;font-weight:650}

/* Unified typography: shared semantic hierarchy across all business pages. */
.stApp {font-size:14px;line-height:1.55}
[data-testid="stMain"] h1 {font-size:24px!important;font-weight:650!important;line-height:1.35!important;letter-spacing:-.025em!important}
[data-testid="stMain"] h2 {font-size:20px!important;font-weight:600!important;line-height:1.4!important}
[data-testid="stMain"] h3 {font-size:17px!important;font-weight:600!important;line-height:1.45!important}
[data-testid="stMain"] h4,[data-testid="stMain"] h5,[data-testid="stMain"] h6 {font-size:15px!important;font-weight:600!important;line-height:1.5!important}
[data-testid="stMain"] [data-testid="stMarkdownContainer"] p,[data-testid="stMain"] [data-testid="stWidgetLabel"] p {font-size:14px;line-height:1.55}
[data-testid="stCaptionContainer"] p {font-size:12px!important;line-height:1.5!important}
[data-testid="stMetricLabel"] p {font-size:13px!important;font-weight:500!important;line-height:1.45!important}
[data-testid="stMetricValue"],[data-testid="stMetricValue"] > div {font-size:28px!important;font-weight:650!important;line-height:1.25!important;font-variant-numeric:tabular-nums}
[data-testid="stMetricDelta"] {font-size:12px!important}
[data-testid="stSidebar"] .vevor-sidebar-logo,.vevor-logo {font-size:26px!important;font-weight:800!important;line-height:1.2}
[data-testid="stSidebar"] [data-testid="stExpander"] summary p {font-size:14px!important;font-weight:650!important;line-height:1.45!important}
[data-testid="stSidebar"] [class*="st-key-gtms_tree_"] button p {font-size:13px!important;font-weight:500!important;line-height:1.45!important}
[data-testid="stSidebar"] [class*="st-key-gtms_tree_"] button[kind="primary"] p {font-weight:650!important}
[data-testid="stTabs"] button[role="tab"],[data-testid="stTabs"] button[role="tab"] p,.stButton button p,[data-testid="stDownloadButton"] button p,[data-testid="stFormSubmitButton"] button p {font-size:13px!important;font-weight:550!important;line-height:1.45!important}
[data-testid="stWidgetLabel"] p,[data-baseweb="input"] input,[data-baseweb="select"] {font-size:14px!important;line-height:1.5}
[data-testid="stMain"] table th,[data-testid="stMain"] table td {font-size:13px!important;line-height:1.5!important}
[data-testid="stVegaLiteChart"] svg text {font-size:12px}
.vevor-title {font-size:24px!important;font-weight:650!important;line-height:1.35}
.vevor-subtitle,.vevor-tag {font-size:12px!important}
.gtms-kpi-label {font-size:13px!important;line-height:1.45}
.gtms-filter-title {font-size:14px!important;font-weight:650!important}
div[class*="st-key-overview_metric_"]:not([class*="close"]) button p {font-size:13px!important;line-height:1.45!important}
div[class*="st-key-overview_metric_"] button p strong {font-size:28px!important;font-weight:650!important;line-height:1.25!important}
@media(max-width:900px){[data-testid="stMain"] h1,.vevor-title{font-size:22px!important}[data-testid="stMetricValue"],[data-testid="stMetricValue"] > div,div[class*="st-key-overview_metric_"] button p strong{font-size:24px!important}}

/* Account footer: order after page-specific filters, sticky within sidebar scroll. */
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] > [data-testid="stVerticalBlock"] {display:flex;flex-direction:column;min-height:calc(100dvh - 100px)}
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] > [data-testid="stVerticalBlock"] > :has(.st-key-gtms_account_footer),[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] > [data-testid="stVerticalBlock"] > .st-key-gtms_account_footer {order:999;margin-top:auto}
[data-testid="stSidebar"] .st-key-gtms_account_footer {background:#192638;border-top:1px solid #42546c;padding:12px 4px 8px;margin-top:12px}
.gtms-brand-suffix {font-size:18px;color:#f3f6fb;font-weight:650;letter-spacing:0}
[data-testid="stSidebar"] .vevor-sidebar-logo span {color:#b8c9dd;font-size:12px;line-height:1.5;margin-top:5px}
.gtms-account {display:flex;align-items:center;gap:10px;padding:2px 4px}
.gtms-avatar {width:38px;height:38px;flex:0 0 38px;border-radius:50%;background:#344e70;color:#fff;display:grid;place-items:center;font-size:17px;font-weight:650}
.gtms-account-text {min-width:0;display:flex;flex-direction:column;gap:2px;overflow-wrap:anywhere}
.gtms-account-text strong {color:#fff;font-size:14px;font-weight:650}
.gtms-account-text span {color:#b8c9dd;font-size:12px}
.gtms-version {display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;color:#b8c9dd;font-size:11px;padding:5px 4px}
.gtms-version span:last-child {display:flex;align-items:center;gap:5px}
.gtms-version i {display:inline-block;width:6px;height:6px;border-radius:50%;background:#91a9c6}
[data-testid="stSidebar"] .st-key-logout_user button {min-height:32px;background:transparent;border:1px solid #42546c;color:#dbe5f2;border-radius:8px}
[data-testid="stSidebar"] .st-key-logout_user button:hover {background:#304762;color:#fff}

/* Sidebar spacing and footer layout correction. */
[data-testid="stSidebarUserContent"] [data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] .vevor-sidebar-logo) {display:flex!important;flex-direction:column!important;gap:10px!important;min-height:calc(100dvh - 100px)}
[data-testid="stSidebarUserContent"] [data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] .vevor-sidebar-logo) > :has(.gtms-account) {order:999!important;margin-top:auto!important;flex-shrink:0!important}
[data-testid="stSidebar"] .st-key-gtms_account_footer {padding:16px 4px 10px!important;min-height:145px!important;flex-shrink:0!important}
[data-testid="stSidebar"] .st-key-gtms_account_footer [data-testid="stVerticalBlock"] {gap:10px!important;min-height:0!important}
[data-testid="stSidebar"] .gtms-account {min-height:48px!important;padding:4px!important;box-sizing:border-box;position:static!important}
[data-testid="stSidebar"] .gtms-account-text {line-height:1.5!important}
[data-testid="stSidebar"] .gtms-account-text span {display:block;line-height:18px!important}
[data-testid="stSidebar"] .st-key-logout_user button {min-height:36px!important;margin:0!important;position:static!important;transform:none!important}
[data-testid="stSidebar"] .gtms-filter-title {display:block!important;line-height:22px!important;padding:12px 0 8px!important;margin:8px 0 4px!important;min-height:42px;box-sizing:border-box}
[data-testid="stSidebar"] [data-testid="stWidgetLabel"] {margin-bottom:5px!important;min-height:20px!important}
[data-testid="stSidebar"] [data-testid="stWidgetLabel"] p {line-height:20px!important;font-size:13px!important}
[data-testid="stSidebar"] [data-testid="stCheckbox"] label p {line-height:20px!important;font-size:13px!important}
[data-testid="stSidebar"] [data-testid="stSelectbox"],[data-testid="stSidebar"] [data-testid="stDateInput"] {margin-bottom:6px!important}

/* Compact single-line account identity, separate from logout. */
[data-testid="stSidebar"] .gtms-account {display:flex!important;align-items:center!important;min-height:40px!important;padding:4px 0 10px!important;margin:0!important}
[data-testid="stSidebar"] .gtms-avatar {width:30px;height:30px;flex:0 0 30px;font-size:14px}
[data-testid="stSidebar"] .gtms-account-text {display:flex!important;flex-direction:row!important;align-items:center!important;flex-wrap:wrap;gap:6px!important;line-height:20px!important}
[data-testid="stSidebar"] .gtms-account-text strong {font-size:13px!important;line-height:20px!important}
[data-testid="stSidebar"] .gtms-account-text span {display:inline!important;font-size:12px!important;line-height:20px!important}
[data-testid="stSidebar"] .gtms-account-text span::before {content:"·";margin-right:6px;color:#91a9c6}
[data-testid="stSidebar"] .st-key-gtms_account_footer [data-testid="stMarkdownContainer"]:has(.gtms-account) {min-height:48px!important;display:flow-root!important}
[data-testid="stSidebar"] .st-key-logout_user {margin-top:8px!important}
[data-testid="stSidebar"] .st-key-gtms_account_footer {min-height:0!important}

/* Left-aligned navigation labels, including nested Streamlit button content. */
[data-testid="stSidebar"] [class*="st-key-gtms_tree_"] button {justify-content:flex-start!important;text-align:left!important;padding-left:12px!important}
[data-testid="stSidebar"] [class*="st-key-gtms_tree_"] button > div {justify-content:flex-start!important;align-items:flex-start!important;text-align:left!important;width:100%!important}
[data-testid="stSidebar"] [class*="st-key-gtms_tree_"] button p {text-align:left!important;width:100%!important;margin:0!important}
[data-testid="stSidebar"] [data-testid="stExpander"] summary {justify-content:flex-start!important;text-align:left!important}
[data-testid="stSidebar"] [data-testid="stExpander"] summary p {text-align:left!important}

/* Third-level navigation: inherit the graphite sidebar palette. */
[data-testid="stSidebar"] [class*="st-key-gtms_tree_us_child_"] button {background:transparent!important;color:#dbe5f2!important;border:0!important;border-left:3px solid transparent!important;border-radius:6px!important;padding:6px 8px 6px 24px!important;min-height:34px!important;box-shadow:none!important}
[data-testid="stSidebar"] [class*="st-key-gtms_tree_us_child_"] button p {color:inherit!important;font-weight:500!important;white-space:normal!important}
[data-testid="stSidebar"] [class*="st-key-gtms_tree_us_child_"] button:hover {background:#304762!important;color:#fff!important}
[data-testid="stSidebar"] [class*="st-key-gtms_tree_us_child_"] button[kind="primary"] {background:#304e69!important;color:#fff!important;border-left:3px solid #83b8e8!important}
[data-testid="stSidebar"] [class*="st-key-gtms_tree_us_child_"] button[kind="primary"] p {font-weight:650!important}
[data-testid="stSidebar"] [class*="st-key-gtms_tree_us_child_"] button[kind="primary"]:hover {background:#395b78!important}
[data-testid="stSidebar"] [class*="st-key-gtms_tree_us_child_"] button:focus-visible {outline:2px solid #83b8e8!important;outline-offset:-2px}

/* Overview cards: vertical label/value hierarchy and restrained risk accents. */
[data-testid="stMain"] div[class*="st-key-overview_metric_"]:not([class*="close"]) button {min-height:96px!important;padding:12px 16px!important;justify-content:flex-start!important;text-align:left!important}
[data-testid="stMain"] div[class*="st-key-overview_metric_"]:not([class*="close"]) button [data-testid="stMarkdownContainer"] {width:100%;text-align:left}
[data-testid="stMain"] div[class*="st-key-overview_metric_"]:not([class*="close"]) button p {display:block!important;text-align:left!important;line-height:1.5!important;margin:0!important;color:#475569!important}
[data-testid="stMain"] div[class*="st-key-overview_metric_"]:not([class*="close"]) button strong {display:block!important;margin-top:5px;color:#173b60!important;font-size:28px!important;font-variant-numeric:tabular-nums}
[data-testid="stMain"] div[class*="st-key-overview_metric_"][class$="_3"] button strong {color:#b91c1c!important}
[data-testid="stMain"] div[class*="st-key-overview_metric_"][class$="_7"] button strong {color:#b45309!important}
[data-testid="stMain"] div[class*="st-key-overview_metric_"]:not([class*="close"]) button:hover {border-color:#7895b2!important;background:#f8fafc!important}

/* Compact operations task center. */
[data-testid="stMain"] [class*="st-key-overview_todo_group_"] {background:#fff;border-radius:12px;min-height:250px;padding:8px}
[data-testid="stMain"] [class*="st-key-overview_todo_group_"] [data-testid="stVerticalBlock"] {gap:4px}
[data-testid="stMain"] [class*="st-key-overview_todo_group_"] h5 {padding:8px 10px;border-radius:6px;background:#eff6ff;color:#175a91}
[data-testid="stMain"] [class*="st-key-overview_todo_group_"][class$="_0"] h5 {background:#fff1f2;color:#b91c1c}
[data-testid="stMain"] [class*="st-key-overview_todo_group_"][class$="_2"] h5 {background:#fffbeb;color:#a16207}
[data-testid="stMain"] [class*="st-key-overview_todo_row_"] button {background:transparent;border:0;border-bottom:1px solid #edf1f5;border-radius:4px;justify-content:flex-start;text-align:left;min-height:36px;padding:6px 10px;color:#334155;box-shadow:none}
[data-testid="stMain"] [class*="st-key-overview_todo_row_"] button p {text-align:left;width:100%;color:inherit}
[data-testid="stMain"] [class*="st-key-overview_todo_row_"] button strong {font-size:17px;font-weight:700;color:#175a91}
[data-testid="stMain"] [class*="st-key-overview_todo_group_"][class$="_0"] button strong {color:#b91c1c}
[data-testid="stMain"] [class*="st-key-overview_todo_group_"][class$="_2"] button strong {color:#a16207}
[data-testid="stMain"] [class*="st-key-overview_todo_row_"] button:hover:not(:disabled) {background:#f1f5f9;color:#173b60}
[data-testid="stMain"] [class*="st-key-overview_todo_row_"] button:disabled {opacity:.65;color:#64748b}

/* 7.0 workbench semantic risk palette: explicit key tokens, independent of class order. */
[data-testid="stMain"] [class*="st-key-overview_metric_"] button {min-height:108px!important;padding:10px!important;border:1px solid #dbe4ee!important;border-top:3px solid #54799c!important;border-radius:10px!important;background:#f8fafc!important}
[data-testid="stMain"] [class*="st-key-overview_metric_"] button strong {font-size:26px!important}
[data-testid="stMain"] [class*="st-key-overview_metric_"][class*="_critical"] button:not(:disabled),[data-testid="stMain"] [class*="st-key-overview_todo_row_"][class*="_critical"] button:not(:disabled) {background:#fff1f2!important;border-color:#e8a1a8!important;color:#991b1b!important}
[data-testid="stMain"] [class*="st-key-overview_metric_"][class*="_warning"] button:not(:disabled),[data-testid="stMain"] [class*="st-key-overview_todo_row_"][class*="_warning"] button:not(:disabled) {background:#fffbeb!important;border-color:#e9c46a!important;color:#92400e!important}
[data-testid="stMain"] [class*="st-key-overview_metric_"][class*="_success"] button:not(:disabled) {background:#f0fdf4!important;border-color:#9ad4ad!important;color:#166534!important}
[data-testid="stMain"] [class*="st-key-overview_todo_row_"][class*="_execution"] button:not(:disabled) {background:#eff6ff!important;border-color:#b6d3f5!important;color:#1e40af!important}
[data-testid="stMain"] [class*="st-key-overview_metric_"] button:not(:disabled) p,[data-testid="stMain"] [class*="st-key-overview_metric_"] button:not(:disabled) strong,[data-testid="stMain"] [class*="st-key-overview_todo_row_"] button:not(:disabled) strong {color:inherit!important}
[data-testid="stMain"] [class*="st-key-overview_todo_row_"] button {border:1px solid #e2e8f0!important;border-radius:7px!important;min-height:42px!important;margin:2px 0!important}
[data-testid="stMain"] [class*="st-key-overview_metric_"] button:disabled,[data-testid="stMain"] [class*="st-key-overview_todo_row_"] button:disabled {background:#f1f5f9!important;border-color:#e2e8f0!important;color:#64748b!important;opacity:1!important}
[data-testid="stMain"] [class*="st-key-overview_metric_"] button:disabled strong,[data-testid="stMain"] [class*="st-key-overview_todo_row_"] button:disabled strong {color:#64748b!important}
[data-testid="stMain"] [class*="st-key-overview_todo_group_"][class*="_urgent"] h5 {background:#fff1f2!important;color:#991b1b!important}
[data-testid="stMain"] [class*="st-key-overview_todo_group_"][class*="_review"] h5 {background:#fffbeb!important;color:#92400e!important}
[data-testid="stMain"] [class*="st-key-overview_todo_group_"] {min-height:270px!important}
[data-testid="stMain"] [class*="st-key-overview_metric_"] button:not(:disabled):hover,[data-testid="stMain"] [class*="st-key-overview_todo_row_"] button:not(:disabled):hover {filter:brightness(.96);box-shadow:0 2px 5px #00000012!important}
[data-testid="stMain"] [class*="st-key-overview_metric_"] button:focus-visible,[data-testid="stMain"] [class*="st-key-overview_todo_row_"] button:focus-visible {outline:2px solid #2563eb!important;outline-offset:2px}

/* US one-screen dashboard only */
[data-testid="stMain"] .st-key-us_compact_workbench [data-testid="stVerticalBlock"] {gap:6px!important}
[data-testid="stMain"] .st-key-us_compact_workbench h3,[data-testid="stMain"] .st-key-us_compact_workbench h4 {padding:2px 0!important;margin:0!important;font-size:18px!important}
[data-testid="stMain"] .st-key-us_compact_workbench [class*="st-key-overview_metric_"] button {min-height:76px!important;padding:6px 8px!important}
[data-testid="stMain"] .st-key-us_compact_workbench [class*="st-key-overview_metric_"] button strong {font-size:23px!important;margin-top:2px!important}
[data-testid="stMain"] .st-key-us_compact_workbench [class*="st-key-overview_metric_"] button p {font-size:12px!important;line-height:1.25!important}
[data-testid="stMain"] .st-key-us_compact_workbench [class*="st-key-overview_todo_group_"] {min-height:0!important;padding:5px!important}
[data-testid="stMain"] .st-key-us_compact_workbench [class*="st-key-overview_todo_group_"] h5 {padding:5px 8px!important;margin:0!important;font-size:14px!important}
[data-testid="stMain"] .st-key-us_compact_workbench [class*="st-key-overview_todo_row_"] button {min-height:32px!important;padding:3px 8px!important;margin:0!important}
[data-testid="stMain"] .st-key-us_compact_workbench [class*="st-key-overview_todo_row_"] button strong {font-size:15px!important}
[data-testid="stMain"] .st-key-us_compact_workbench [data-testid="stCaptionContainer"] p {font-size:11px!important;line-height:1.3!important}
</style>'''

def _numbered_display(renderer):
    @wraps(renderer)
    def display(data=None, *args, **kwargs):
        # Display-only; do not mutate source frames or selectable row positions.
        if isinstance(data, pd.DataFrame) and not isinstance(data.columns, pd.MultiIndex):
            data = data.copy()
            if kwargs.get("hide_index") is not True and not isinstance(data.index, pd.RangeIndex):
                index_frame = data.index.to_frame(index=False)
                index_frame.columns = [str(n) if n is not None else f"索引{i+1}" for i,n in enumerate(data.index.names)]
                for col in reversed(index_frame.columns.tolist()):
                    if col not in data.columns:
                        data.insert(0,col,index_frame[col].to_numpy())
            if "序号" not in data.columns:
                data.insert(0, "序号", pd.RangeIndex(1, len(data)+1).astype("int64"))
            data = data.reset_index(drop=True)
            if renderer.__name__ == "dataframe":
                kwargs["hide_index"] = True
                config = dict(kwargs.get("column_config") or {})
                config["序号"] = st.column_config.NumberColumn("序号", format="%d", width="small")
                kwargs["column_config"] = config
                if kwargs.get("column_order") is not None:
                    kwargs["column_order"] = ["序号"] + [c for c in kwargs["column_order"] if c != "序号"]
            elif renderer.__name__ == "table":
                data = data.style.hide(axis="index")
        return renderer(data, *args, **kwargs)
    display._gtms_numbered = True
    return display

def apply_theme():
    # Shared presentation layer; editable data_editor is intentionally untouched.
    for name in ("dataframe", "table"):
        renderer = getattr(st, name)
        if not getattr(renderer, "_gtms_numbered", False):
            setattr(st, name, _numbered_display(renderer))
    st.markdown(CSS, unsafe_allow_html=True)
