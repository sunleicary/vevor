import pandas as pd

CLEARANCE_SCHEMA_VERSION = 4

ALIASES = {k:(k,) for k in ("进口查验类型","是否进口查验","进口查验跟进状态","进口查验开始日期","进口查验完成日期","实际送仓时间","目的港/站卸柜日期")}
ALIASES["进口查验跟进状态"] = ("进口查验跟进状态", "进口查验状态", "查验状态")
ALIASES.update({"清关完成时间": ("清关完成时间","清关完成日期"), "DO发送时间": ("DO发送时间","DO发送日期","发送DO时间","发送DO日期")})


def header_map(columns):
    keys = {"".join(c.split()).upper(): c for c in columns}
    return {field: next((keys[k] for k in names if k in keys), None)
            for field, names in ALIASES.items()}


def clean(series):
    return series.fillna("").astype(str).str.strip().replace(
        ["-", "--", "/", "nan", "None", "NULL", "NaT", "N/A"], "")


def clearance_masks(frame, discharged, non_us=False):
    common = ["箱号", "目的港/站卸柜日期", "实际送仓时间", "清关完成时间", "进口查验类型"]
    exam_dates = ["进口查验完成日期", "清关完成时间", "DO发送时间"]
    exam_keys = ["进口查验类型"] + exam_dates
    normal_keys = ["是否进口查验", "进口查验开始日期"]
    required = list(dict.fromkeys(common + exam_keys + normal_keys))
    missing = [k for k in required if k not in frame
               or (len(frame) and frame[k].isna().all() and k not in exam_keys)]
    # Pending inspection: populated type and at least one of the three milestones missing.
    exam = None
    if all(k in frame for k in exam_keys):
        incomplete = pd.concat([clean(frame[k]).eq("") for k in exam_dates], axis=1).any(axis=1)
        exam = clean(frame["进口查验类型"]).ne("") & incomplete
    if any(k in missing for k in common):
        return (exam, None), missing
    pending = (discharged & clean(frame["箱号"]).ne("") &
               clean(frame["实际送仓时间"]).eq("") & clean(frame["清关完成时间"]).eq(""))
    inspection = clean(frame["进口查验类型"]).ne("") if non_us else clean(frame["进口查验类型"]).isin(["开箱查验", "扫描查验"])
    normal = None
    if not any(k in missing for k in normal_keys):
        normal = (pending & ~inspection & clean(frame["进口查验开始日期"]).eq("") &
                  ~clean(frame["是否进口查验"]).str.upper().isin(["Y", "YES", "是", "1", "TRUE"]))
        if exam is not None:
            normal &= ~exam
    return (exam, normal), missing


def clearance_detail(rows, today, exam, non_us=False):
    out = rows.copy()
    def dates(key):
        values = out[key] if key in out else pd.Series(pd.NaT, index=out.index, dtype="datetime64[ns]")
        return pd.to_datetime(values, errors="coerce", format="mixed").dt.normalize()
    out["卸柜后等待天数"] = (today - dates("目的港/站卸柜日期")).dt.days
    out["LFD剩余天数"] = (dates("LFD") - today).dt.days.astype("Int64")
    fields = ["排柜单号","箱号","目的仓国家","目的仓","卸柜后等待天数","LFD","LFD剩余天数"]
    if exam:
        started = clean(out["进口查验开始日期"]).ne("") if "进口查验开始日期" in out else pd.Series(False,index=out.index)
        out["查验阶段"] = started.map({True:"查验中",False:"待开始"})
        if "进口查验开始日期" not in out or out["进口查验开始日期"].isna().all():
            out["查验阶段"] = "待核实"
            out["进口查验开始日期"] = ""
        out["查验等待天数"] = (today - dates("进口查验开始日期")).dt.days.astype("Int64")
        fields += ["查验阶段","查验等待天数"]
        if non_us:
            status_key = next((key for key in ALIASES["进口查验跟进状态"] if key in out), None)
            if status_key is not None:
                out["进口查验跟进状态"] = out[status_key]
                out["查验阶段"] = clean(out[status_key]).replace("", "待核实")
        if "进口查验完成日期" in out:
            completed = clean(out["进口查验完成日期"]).ne("")
            out.loc[completed, "查验阶段"] = "已记录查验完成"
            out.loc[completed, "查验等待天数"] = (dates("进口查验完成日期") - dates("进口查验开始日期")).dt.days.astype("Int64")
    fields += ["进口查验类型","是否进口查验","进口查验跟进状态","进口查验开始日期","进口查验完成日期",
               "清关完成时间","DO发送时间","清关行","港后拖车行","卸货港","船公司","ETA日期","ATA日期",
               "目的港/站卸柜日期","进口实际提箱时间","实际送仓时间"]
    return out.reindex(columns=fields).sort_values("卸柜后等待天数", ascending=False, kind="stable")
