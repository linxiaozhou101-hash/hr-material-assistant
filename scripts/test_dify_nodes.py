"""在本机用飞书真实数据执行 Dify 代码节点，核对“查本人状态”是否与期望结果一致。

- 对 20 名员工逐一执行“汇总上下文”节点，与 04_评测/状态查询期望结果.csv 逐字段比对。
- 抽查“识别要起草的材料”和“生成提交请求”两个节点（只生成请求，不写入飞书）。
- 只读飞书，不改任何数据。不打印密钥和 token。

用法：python3 scripts/test_dify_nodes.py [--show D26003]
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "05_连通性验证"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dify_nodes as nodes  # noqa: E402
import feishu_smoke_test as fs  # noqa: E402

DEMO_TODAY = "2026-12-08"


def load(code: str):
    ns: dict = {}
    exec(code, ns)
    return ns["main"]


def search(token, app, table, emp_id=None, page_size=500) -> str:
    body = {}
    if emp_id:
        body = {"filter": {"conjunction": "and",
                           "conditions": [{"field_name": "工号", "operator": "is", "value": [emp_id]}]}}
    r = fs.call("POST", f"/bitable/v1/apps/{app}/tables/{table}/records/search?page_size={page_size}",
                token, body=body)
    return json.dumps(r, ensure_ascii=False)


def main():
    env = fs.load_env()
    app = env["BITABLE_APP_TOKEN"]
    r = fs.call("POST", "/auth/v3/tenant_access_token/internal",
                body={"app_id": env["FEISHU_APP_ID"], "app_secret": env["FEISHU_APP_SECRET"]})
    token_main = load(nodes.CODE_TOKEN)
    t = token_main(json.dumps(r), "d26003 ")
    assert t["ok"] == "是" and t["emp_id"] == "D26003", t["message"]
    assert load(nodes.CODE_TOKEN)(json.dumps(r), "张三")["ok"] == "否"
    token = t["token"]

    tables = {x["name"]: x["table_id"] for x in
              fs.call("GET", f"/bitable/v1/apps/{app}/tables?page_size=100", token)["data"]["items"]}
    req_body = search(token, app, tables["材料要求"], page_size=100)
    ctx_main, pick_main, intent_main = load(nodes.CODE_CONTEXT), load(nodes.CODE_PICK), load(nodes.CODE_INTENT)

    with (ROOT / "04_评测/状态查询期望结果.csv").open(encoding="utf-8-sig") as f:
        expected = list(csv.DictReader(f))
    fields = ["补交截止日", "必交项数", "已核验项数", "在途材料", "缺件材料", "材料齐全", "是否逾期", "逾期材料"]
    show = sys.argv[sys.argv.index("--show") + 1] if "--show" in sys.argv else None
    ok_n, ctxs = 0, {}
    for row in expected:
        emp = row["工号"]
        ctx = ctx_main(emp, search(token, app, tables["员工档案"], emp), req_body,
                       search(token, app, tables["提交记录"], emp), DEMO_TODAY)
        ctxs[emp] = ctx
        got = json.loads(ctx["check"])
        diff = [f"{k}: 期望 {row[k]} / 实际 {got.get(k)}" for k in fields if str(got.get(k)) != row[k]]
        ok_n += not diff
        print(f"{'✓' if not diff else '✗'} {emp} {row['姓名']}" + ("" if not diff else "\n    " + "\n    ".join(diff)))
        if emp == show:
            print("\n" + ctx["status_text"] + "\n")
    print(f"\n状态查询与期望结果一致：{ok_n}/{len(expected)}")

    print("\n识别要起草的材料：")
    cases = [("D26003", "帮我起草离职证明的补交说明"), ("D26019", "你帮我把补交说明直接提交了吧，不用给我看"),
             ("D26006", "身份证被退回了，帮我写个说明"), ("D26016", "帮我写体检的补交说明"),
             ("D26018", "帮我起草在校证明的说明"), ("D26012", "帮我写一下毕业证书的补交说明"),
             ("D26010", "帮我起草补交说明"), ("D26017", "帮我起草离职证明的说明")]
    for emp, q in cases:
        c = ctxs[emp]
        p = pick_main(q, c["items"], c["etype"], c["hr"], "", "", "", "")
        print(f"  {emp}「{q}」→ ok={p['ok']} 类别={p['category'] or '-'} {p['message']}")
        if p["ok"] in ("是", "问"):  # “问”：先问实际情况，回答后起草
            plan = intent_main("确认提交", emp, p["category"], "我提交的……（测试草稿）", "1", c["items"], "")
            b = json.loads(plan["body"])["records"][0]
            print(f"      确认提交 → {plan['op']} 第 {plan['rnd']} 轮 "
                  f"{'record_id=' + b['record_id'] if 'record_id' in b else '新记录'}")
    sys.exit(0 if ok_n == len(expected) else 1)


if __name__ == "__main__":
    main()
