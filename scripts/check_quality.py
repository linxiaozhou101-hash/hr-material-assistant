"""按“口径字典与质量规则”检查 4 张业务表，并按口径计算看板指标。

用法：
  python3 scripts/check_quality.py            # 检查正式数据，并输出指标
  python3 scripts/check_quality.py --sample   # 检查“质量问题样例”，演示规则如何报错

规则编号与 03_口径与规则/口径字典与质量规则.md 一一对应。
发现问题时退出码为 1。
"""

from __future__ import annotations

import csv
import datetime as dt
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from generate_data import (  # noqa: E402
    CATEGORIES, EMPLOYEE_TYPES, RETURN_REASONS, STATUSES, TABLES, TODAY,
    add_workdays, deadline_for,
)

NEED_OPTIONS = ["必交", "选交"]
PUBLISH_OPTIONS = ["草稿", "已发布", "已失效"]
# AI 只能“建议”归类，HR 确认后才改数据
CATEGORY_SUGGESTIONS = {"毕业证": "学历学位证明", "学位证": "学历学位证明", "身份证": "身份证明",
                        "三方协议": "就业协议", "照片": "证件照", "学信网报告": "学历验证报告"}


def read(name: str) -> list[dict]:
    with (TABLES / name).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def parse_time(s: str):
    return dt.datetime.strptime(s, "%Y-%m-%d %H:%M") if s else None


class Report:
    def __init__(self):
        self.issues: list[tuple[str, str, str]] = []

    def add(self, rule: str, where: str, msg: str):
        self.issues.append((rule, where, msg))


def check(records_file: str) -> tuple[Report, list[dict], list[dict], list[dict]]:
    rep = Report()
    emps = read("员工档案.csv")
    reqs = read("材料要求.csv")
    recs = read(records_file)
    pols = read("制度清单.csv")

    # ---- 员工档案
    seen = set()
    for e in emps:
        w = f"员工档案 {e['工号'] or '(空工号)'}"
        if not e["工号"]:
            rep.add("R01", w, "工号为空")
        elif e["工号"] in seen:
            rep.add("R01", w, "工号重复")
        seen.add(e["工号"])
        if e["员工类型"] not in EMPLOYEE_TYPES:
            rep.add("R14", w, f"员工类型“{e['员工类型']}”不在下拉选项中")
        if not e["所属HR"]:
            rep.add("R14", w, "所属HR为空")
        try:
            dl = deadline_for(dt.date.fromisoformat(e["入职日期"]))
            if e["补交截止日"] != dl.isoformat():
                rep.add("R14", w, f"补交截止日应为 {dl}，表中为 {e['补交截止日']}")
        except ValueError:
            rep.add("R14", w, f"入职日期“{e['入职日期']}”格式错误")
    emp_by_id = {e["工号"]: e for e in emps if e["工号"]}

    # ---- 制度清单
    published = defaultdict(list)
    for p in pols:
        w = f"制度清单 {p['制度名']} {p['版本']}"
        if p["发布状态"] not in PUBLISH_OPTIONS:
            rep.add("R11", w, f"发布状态“{p['发布状态']}”不在下拉选项中")
        start = dt.date.fromisoformat(p["生效日期"]) if p["生效日期"] else None
        end = dt.date.fromisoformat(p["失效日期"]) if p["失效日期"] else None
        in_force = p["发布状态"] == "已发布" and start and start <= TODAY and (end is None or TODAY <= end)
        if (p["是否入知识库"] == "是") != bool(in_force):
            rep.add("R11", w, "只有“已发布且在有效期内”的制度可以入知识库")
        if p["发布状态"] == "已发布":
            published[p["文档编号"]].append(p["版本"])
    for doc, versions in published.items():
        if len(versions) > 1:
            rep.add("R11", f"制度清单 {doc}", f"同时有多个已发布版本：{versions}")
    published_pairs = {(p["制度名"], p["版本"]) for p in pols if p["发布状态"] == "已发布"}

    # ---- 材料要求
    req_index = {}
    for r in reqs:
        w = f"材料要求 {r['要求编号']}"
        if r["员工类型"] not in EMPLOYEE_TYPES or r["材料类别"] not in CATEGORIES or r["是否必交"] not in NEED_OPTIONS:
            rep.add("R13", w, "员工类型、材料类别或是否必交不在下拉选项中")
        key = (r["员工类型"], r["材料类别"])
        if key in req_index:
            rep.add("R13", w, f"与 {req_index[key]} 重复")
        req_index[key] = r["要求编号"]
        if (r["依据制度"], r["制度版本"]) not in published_pairs:
            rep.add("R12", w, f"依据的 {r['依据制度']} {r['制度版本']} 不是已发布版本")

    # ---- 提交记录
    seen_ids = set()
    rounds = defaultdict(list)
    now = dt.datetime.combine(TODAY, dt.time(23, 59))
    for r in recs:
        w = f"提交记录 {r['记录号']}"
        if r["记录号"] in seen_ids:
            rep.add("R08", w, "记录号重复")
        seen_ids.add(r["记录号"])

        if not r["工号"]:
            rep.add("R01", w, "工号为空")
        elif r["工号"] not in emp_by_id:
            rep.add("R02", w, f"工号 {r['工号']} 不在员工档案中")

        cat_ok = r["材料类别"] in CATEGORIES
        if not cat_ok:
            hint = CATEGORY_SUGGESTIONS.get(r["材料类别"])
            extra = f"；AI 建议归入“{hint}”，待 HR 确认" if hint else ""
            rep.add("R03", w, f"材料类别“{r['材料类别']}”不在下拉选项中{extra}")

        st = r["状态"]
        if st not in STATUSES:
            rep.add("R04", w, f"状态“{st}”不在下拉选项中")

        if st == "已退回":
            if not r["退回原因"]:
                rep.add("R05", w, "已退回但没有退回原因")
            elif r["退回原因"] not in RETURN_REASONS:
                rep.add("R05", w, f"退回原因“{r['退回原因']}”不在下拉选项中")
        elif r["退回原因"]:
            rep.add("R05", w, "非退回状态却填了退回原因")

        has = {k: bool(r[k]) for k in ("提交时间", "审核人", "审核时间")}
        expect = {
            "已上传": (False, False, False), "已提交": (True, False, False),
            "审核中": (True, True, False), "已核验": (True, True, True), "已退回": (True, True, True),
        }.get(st)
        if expect and (has["提交时间"], has["审核人"], has["审核时间"]) != expect:
            names = ("提交时间", "审核人", "审核时间")
            want = "、".join(f"{n}{'应有' if e else '应为空'}" for n, e in zip(names, expect)
                             if has[n] != e)
            rep.add("R06", w, f"状态“{st}”与字段不一致：{want}（状态不能跳转）")

        try:
            t = [parse_time(r[k]) for k in ("上传时间", "提交时间", "审核时间")]
            chain = [x for x in t if x]
            if chain != sorted(chain) or (chain and chain[-1] > now):
                rep.add("R07", w, "时间顺序应为 上传 ≤ 提交 ≤ 审核 ≤ 今天")
        except ValueError:
            rep.add("R07", w, "时间格式应为 YYYY-MM-DD HH:MM")

        emp = emp_by_id.get(r["工号"])
        if emp and cat_ok and (emp["员工类型"], r["材料类别"]) not in req_index:
            rep.add("R10", w, f"{emp['员工类型']}员工不适用材料“{r['材料类别']}”")

        if r["工号"] and cat_ok:
            rounds[(r["工号"], r["材料类别"])].append(r)

    for (emp_id, cat), rs in rounds.items():
        rs.sort(key=lambda x: int(x["提交轮次"]))
        nums = [int(x["提交轮次"]) for x in rs]
        w = f"提交记录 {emp_id}/{cat}"
        if nums != list(range(1, len(rs) + 1)):
            rep.add("R09", w, f"提交轮次应从 1 连续递增且不重复，实际为 {nums}")
        elif any(x["状态"] != "已退回" for x in rs[:-1]):
            rep.add("R09", w, "只有最新一轮可以不是“已退回”")

    return rep, emps, recs, reqs


def metrics(emps, recs, reqs) -> list[tuple[str, str, str]]:
    """按口径字典计算看板指标，返回（指标, 结果, 口径）。"""
    required = defaultdict(list)
    for r in reqs:
        if r["是否必交"] == "必交":
            required[r["员工类型"]].append(r["材料类别"])
    latest = {}
    for r in recs:
        k = (r["工号"], r["材料类别"])
        if k not in latest or int(r["提交轮次"]) > int(latest[k]["提交轮次"]):
            latest[k] = r

    complete = overdue = 0
    uploaded_only = 0
    for e in emps:
        items = [latest.get((e["工号"], c)) for c in required[e["员工类型"]]]
        if all(i and i["状态"] == "已核验" for i in items):
            complete += 1
        dl = dt.date.fromisoformat(e["补交截止日"])
        for i in items:
            missing = i is None or i["状态"] in ("已上传", "已退回")
            if not missing:
                continue
            item_dl = dl
            if i is not None and i["状态"] == "已退回":
                item_dl = max(dl, add_workdays(dt.date.fromisoformat(i["审核时间"][:10]), 5))
            if TODAY > item_dl:
                overdue += 1
                break
        uploaded_only += sum(1 for i in items if i and i["状态"] == "已上传")

    reviewed = [r for r in recs if r["状态"] in ("已核验", "已退回")]
    returned = [r for r in reviewed if r["状态"] == "已退回"]
    first = [r for r in reviewed if r["提交轮次"] == "1"]
    first_pass = [r for r in first if r["状态"] == "已核验"]
    pending = [r for r in recs if r["状态"] in ("已提交", "审核中")]
    n = len(emps)
    pct = lambda a, b: f"{a}/{b} = {a / b:.1%}" if b else "无分母"
    return [
        ("材料齐全率", pct(complete, n), "必交材料全部“已核验”的员工数 ÷ 员工总数"),
        ("逾期人数", str(overdue), "已过补交期限且仍有缺件的员工数"),
        ("退回率", pct(len(returned), len(reviewed)), "已退回的提交数 ÷ 已审核（已核验+已退回）的提交数"),
        ("一次通过率", pct(len(first_pass), len(first)), "第 1 轮即核验的提交数 ÷ 已审核的第 1 轮提交数"),
        ("待审核提交数", str(len(pending)), "状态为“已提交”或“审核中”的提交数"),
        ("已上传未提交项数", str(uploaded_only), "必交材料中最新状态为“已上传”的项数（容易被误当成已交）"),
    ]


def main():
    sample = "--sample" in sys.argv
    target = "质量问题样例_提交记录.csv" if sample else "提交记录.csv"
    rep, emps, recs, reqs = check(target)
    print(f"检查对象：员工档案、材料要求、制度清单、{target}")
    if rep.issues:
        print(f"发现 {len(rep.issues)} 个问题：")
        for rule, where, msg in sorted(rep.issues):
            print(f"  [{rule}] {where}：{msg}")
    else:
        print("未发现问题。")
    if not sample:
        print("\n看板指标（演示数据，按口径字典计算）：")
        for name, value, rule in metrics(emps, recs, reqs):
            print(f"  {name}：{value}    口径：{rule}")
    sys.exit(1 if rep.issues else 0)


if __name__ == "__main__":
    main()
