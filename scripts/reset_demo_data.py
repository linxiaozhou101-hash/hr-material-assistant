"""把飞书“提交记录”表恢复成 02_业务表/提交记录.csv 的状态，用于演示或排练之后复位。

- 记录号不在 CSV 中的记录（演示中新增的）→ 删除；
- 记录号在 CSV 中、但字段被改过的记录 → 改回 CSV 中的值；
- CSV 中有、飞书中没有的记录 → 重新写入。
默认只列出差异，不做任何改动；加 --apply 才执行。只处理“提交记录”表。

用法：
  python3 scripts/reset_demo_data.py           # 只看差异
  python3 scripts/reset_demo_data.py --apply   # 执行复位
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "05_连通性验证"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dify_deploy  # noqa: E402
import feishu_smoke_test as fs  # noqa: E402
from import_to_feishu import SCHEMAS, to_value  # noqa: E402

FIELDS = dict(SCHEMAS["提交记录"][1])


def norm(v):
    if isinstance(v, list):
        return fs.plain(v)
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


def plan():
    """比对飞书与 CSV，返回 (删除, 改回, 补回, CSV 记录, 飞书记录, token, base)，不做任何改动。"""
    v = dify_deploy.env_values()
    token = fs.call("POST", "/auth/v3/tenant_access_token/internal",
                    body={"app_id": v["FEISHU_APP_ID"], "app_secret": v["FEISHU_APP_SECRET"]})["tenant_access_token"]
    base = f"/bitable/v1/apps/{v['BITABLE_APP_TOKEN']}/tables/{v['TABLE_RECORD']}/records"

    live, page = {}, ""
    while True:
        r = fs.call("POST", f"{base}/search?page_size=500{('&page_token=' + page) if page else ''}", token, body={})
        assert r.get("code") == 0, r
        for i in r["data"].get("items") or []:
            live.setdefault(fs.plain(i["fields"].get("记录号", "")), []).append(i)
        if not r["data"].get("has_more"):
            break
        page = r["data"]["page_token"]

    with (ROOT / "02_业务表/提交记录.csv").open(encoding="utf-8-sig") as f:
        want = {row["记录号"]: {k: to_value(x, FIELDS[k]) for k, x in row.items()} for row in csv.DictReader(f)}

    deletes, updates = [], []
    for no, items in live.items():
        keep = items[0] if no in want else None
        for i in items:
            if i is not keep:
                deletes.append((no, i))
        if keep:
            got = {k: norm(keep["fields"].get(k)) for k in FIELDS}
            diff = {k: want[no][k] for k in FIELDS if (got[k] or None) != want[no][k]}
            if diff:
                updates.append((no, keep["record_id"], diff))
    creates = [no for no in want if no not in live]
    return deletes, updates, creates, want, live, token, base


def main():
    apply = "--apply" in sys.argv
    deletes, updates, creates, want, live, token, base = plan()
    for no, i in deletes:
        print(f"  删除 {no or '(无记录号)'}：{fs.plain(i['fields'].get('工号', ''))} "
              f"{i['fields'].get('材料类别', '')} {i['fields'].get('状态', '')}")
    for no, _, diff in updates:
        print(f"  改回 {no}：{'、'.join(diff)}")
    for no in creates:
        print(f"  补回 {no}")
    print(f"飞书 {sum(len(x) for x in live.values())} 条 / CSV {len(want)} 条；"
          f"删除 {len(deletes)}，改回 {len(updates)}，补回 {len(creates)}")
    if not (deletes or updates or creates):
        print("已与 CSV 一致，无需复位。")
        return
    if not apply:
        print("以上为差异预览，没有做任何改动。确认后加 --apply 执行。")
        return
    for _, i in deletes:
        assert fs.call("DELETE", f"{base}/{i['record_id']}", token).get("code") == 0
    for _, rid, diff in updates:
        assert fs.call("POST", f"{base}/batch_update", token,
                       body={"records": [{"record_id": rid, "fields": diff}]}).get("code") == 0
    if creates:
        recs = [{"fields": {k: x for k, x in want[no].items() if x is not None}} for no in creates]
        assert fs.call("POST", f"{base}/batch_create", token, body={"records": recs}).get("code") == 0
    print("复位完成。可运行 python3 scripts/test_dify_nodes.py 确认状态查询结果 20/20。")


if __name__ == "__main__":
    main()
