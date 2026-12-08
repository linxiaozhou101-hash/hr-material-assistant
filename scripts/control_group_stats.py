"""汇总对照任务：按“传统 / 助手”两种方式计算一次通过率、用时和提问次数。

读取 04_评测/对照任务/对照任务记录表.csv（计时员填写），只统计已填写首次审核结果的行。
样本很小，输出只描述“在演示条件下”的结果。

用法：python3 scripts/control_group_stats.py
"""

from __future__ import annotations

import csv
import datetime as dt
import statistics
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHEET = ROOT / "04_评测/对照任务/对照任务记录表.csv"


def minutes(start: str, end: str) -> float | None:
    try:
        t0, t1 = (dt.datetime.strptime(x.strip(), "%H:%M:%S") for x in (start, end))
    except ValueError:
        return None
    return round((t1 - t0).total_seconds() / 60, 1)


def main():
    with SHEET.open(encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if r["首次审核结果"].strip()]
    if not rows:
        print("记录表中还没有填写审核结果。按 04_评测/对照任务/对照任务说明.md 完成任务后再运行。")
        return
    print(f"已完成 {len(rows)} 次任务（演示条件下，样本很小）\n")
    for mode in ("传统", "助手"):
        rs = [r for r in rows if r["方式"] == mode]
        if not rs:
            continue
        passed = sum(r["首次审核结果"] == "通过" for r in rs)
        times = [m for r in rs if (m := minutes(r["开始时间"], r["提交时间"])) is not None]
        asks = [int(r["提问次数"]) for r in rs if r["提问次数"].strip().isdigit()]
        subs = [int(r["提交次数"]) for r in rs if r["提交次数"].strip().isdigit()]
        reasons = Counter(r["首次退回原因"] for r in rs if r["首次审核结果"] == "退回")
        print(f"【{mode}方式】{len(rs)} 次")
        print(f"  一次通过率：{passed}/{len(rs)} = {passed / len(rs):.0%}")
        if times:
            print(f"  单件处理时长（提问到提交完成）：中位数 {statistics.median(times)} 分钟，"
                  f"范围 {min(times)}–{max(times)} 分钟")
        if asks:
            print(f"  平均提问次数：{statistics.mean(asks):.1f}")
        if subs:
            print(f"  平均提交次数（直到通过）：{statistics.mean(subs):.1f}")
        if reasons:
            print("  首次退回原因：" + "；".join(f"{k} {v}" for k, v in reasons.most_common()))
        print()
    by_task = {}
    for r in rows:
        by_task.setdefault(int(r["任务号"]), {})[r["方式"]] = r["首次审核结果"]
    print("逐题对比（任务号：传统 / 助手）：")
    for t in sorted(by_task):
        print(f"  {t:>2}：{by_task[t].get('传统', '—')} / {by_task[t].get('助手', '—')}")


if __name__ == "__main__":
    main()
