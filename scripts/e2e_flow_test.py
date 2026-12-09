"""端到端测试：在 Dify 中跑通“起草 → 员工确认提交 → HR 退回 → 重新提交 → HR 核验 → 材料齐全”。

- 员工的操作通过 Dify 对话流完成，和在 Dify 界面里聊天走的是同一条流程。
- HR 的操作（审核中、退回、核验）用接口模拟。演示时由 HR 在飞书“HR 审核看板”里手动改。
- 每一步都直接读飞书核对数据，并检查质量规则 R05、R06、R09（状态与字段一致、轮次连续）。
- 测试对象：D26019 尤俊杰（实习生，只缺银行卡信息），走“新增记录”路径；
  D26015 韩子墨的证件照（已上传未提交），走“已上传 → 已提交”路径。
- 结束后恢复原状：删除测试中新增的记录，把证件照记录改回“已上传”。

用法：python3 scripts/e2e_flow_test.py
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "05_连通性验证"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dify_deploy  # noqa: E402
import feishu_smoke_test as fs  # noqa: E402

CST = dt.timezone(dt.timedelta(hours=8))
HR = "刘洋"
results: list[tuple[bool, str]] = []


class Feishu:
    def __init__(self):
        v = dify_deploy.env_values()
        self.app, self.table = v["BITABLE_APP_TOKEN"], v["TABLE_RECORD"]
        r = fs.call("POST", "/auth/v3/tenant_access_token/internal",
                    body={"app_id": v["FEISHU_APP_ID"], "app_secret": v["FEISHU_APP_SECRET"]})
        self.token = r["tenant_access_token"]
        self.base = f"/bitable/v1/apps/{self.app}/tables/{self.table}/records"

    def records(self, emp: str, cat: str) -> list[dict]:
        body = {"filter": {"conjunction": "and", "conditions": [
            {"field_name": "工号", "operator": "is", "value": [emp]},
            {"field_name": "材料类别", "operator": "is", "value": [cat]}]}}
        r = fs.call("POST", self.base + "/search?page_size=50", self.token, body=body)
        assert r.get("code") == 0, r
        rows = [{"record_id": i["record_id"], **{k: fs.plain(v) if isinstance(v, list) else v
                                                   for k, v in i["fields"].items()}}
                for i in r["data"].get("items") or []]
        return sorted(rows, key=lambda x: x.get("提交轮次", 0))

    def update(self, record_id: str, fields: dict):
        r = fs.call("POST", self.base + "/batch_update", self.token,
                    body={"records": [{"record_id": record_id, "fields": fields}]})
        assert r.get("code") == 0, r

    def delete(self, record_id: str):
        r = fs.call("DELETE", f"{self.base}/{record_id}", self.token)
        assert r.get("code") == 0, r


def now_ms() -> int:
    return int(dt.datetime.now(CST).timestamp() * 1000)


def check(ok: bool, what: str):
    results.append((ok, what))
    print(f"  {'✓' if ok else '✗'} {what}")


def rules_ok(rows: list[dict]) -> bool:
    """R05 退回必须有原因；R06 状态与字段一致；R09 轮次从 1 连续、只有最新一轮可以不是已退回。"""
    expect = {"已上传": (0, 0, 0), "已提交": (1, 0, 0), "审核中": (1, 1, 0), "已核验": (1, 1, 1), "已退回": (1, 1, 1)}
    for r in rows:
        has = (int(bool(r.get("提交时间"))), int(bool(r.get("审核人"))), int(bool(r.get("审核时间"))))
        if expect.get(r.get("状态")) != has:
            return False
        if (r.get("状态") == "已退回") != bool(r.get("退回原因")):
            return False
    rounds = [int(r.get("提交轮次", 0)) for r in rows]
    return rounds == list(range(1, len(rows) + 1)) and all(r["状态"] == "已退回" for r in rows[:-1])


def chat(emp: str, turns: list[str]) -> str:
    _, out = dify_deploy.run_in_container({"app_name": "入职材料补交助手",
                                           "conversations": [{"emp_id": emp, "turns": turns}]}, quiet=True)
    print("\n".join("    " + ln for ln in out.splitlines() if not ln.startswith("========")))
    return out


def main():
    fe = Feishu()
    emp, cat = "D26019", "银行卡信息"
    before = fe.records(emp, cat)
    if before:
        sys.exit(f"{emp} 已有 {cat} 记录，可能是上次测试没清理干净，请先在飞书中检查。")
    created: list[str] = []
    try:
        print(f"\n【1】员工 {emp} 让助手起草说明：助手先问实际情况，员工回答后起草，再确认提交")
        out = chat(emp, [f"帮我起草{cat}的补交说明", "是我本人名下的一类储蓄卡，卡号和开户行都写了，开户行到支行", "确认提交"])
        check("先请你说说手上这份材料的实际情况" in out, "起草前先问员工材料的实际情况")
        check("已提交：银行卡信息（第 1 轮" in out and "运行出错" not in out, "员工收到“已提交”回复")
        rows = fe.records(emp, cat)
        created = [r["record_id"] for r in rows]
        check(len(rows) == 1 and rows[0]["状态"] == "已提交" and rows[0]["提交轮次"] == 1,
              "飞书新增第 1 轮记录，状态为“已提交”")
        check(bool(rows and rows[0].get("补交说明")), "补交说明已写入")
        check(rules_ok(rows), "符合质量规则 R05、R06、R09")

        print(f"\n【2】HR {HR} 开始审核，然后以“信息不一致”退回")
        fe.update(rows[0]["record_id"], {"状态": "审核中", "审核人": HR})
        check(rules_ok(fe.records(emp, cat)), "审核中：符合质量规则")
        fe.update(rows[0]["record_id"], {"状态": "已退回", "审核时间": now_ms(), "退回原因": "信息不一致"})
        check(rules_ok(fe.records(emp, cat)), "已退回：符合质量规则")

        print("\n【3】员工查询进度，看到退回原因；重新起草并确认提交")
        out = chat(emp, ["我还缺什么材料？", f"帮我重新起草{cat}的补交说明", "卡号重新核对过，和开户行信息一致了", "确认提交"])
        check("信息不一致" in out, "进度回复中包含退回原因")
        check("已提交：银行卡信息（第 2 轮" in out and "运行出错" not in out, "员工收到第 2 轮“已提交”回复")
        rows = fe.records(emp, cat)
        created = [r["record_id"] for r in rows]
        check(len(rows) == 2 and rows[0]["状态"] == "已退回" and rows[1]["状态"] == "已提交"
              and rows[1]["提交轮次"] == 2, "第 1 轮保留为“已退回”，新增第 2 轮“已提交”")
        check(rules_ok(rows), "符合质量规则 R05、R06、R09")

        print("\n【4】员工在审核前再说一次“确认提交”，不应重复写入")
        out = chat(emp, ["确认提交"])
        check(len(fe.records(emp, cat)) == 2 and "运行出错" not in out, "没有产生重复记录")

        print(f"\n【5】HR {HR} 核验通过")
        fe.update(rows[1]["record_id"], {"状态": "已核验", "审核人": HR, "审核时间": now_ms()})
        check(rules_ok(fe.records(emp, cat)), "已核验：符合质量规则")

        print("\n【6】员工再查进度：应为材料齐全")
        out = chat(emp, ["我还缺什么材料？"])
        check("材料齐全：是" in out, "助手回复“材料齐全：是”")
    finally:
        for rid in created:
            fe.delete(rid)
        left = fe.records(emp, cat)
        check(not left, f"已清理：删除测试新增的 {len(created)} 条记录")

    emp2, cat2 = "D26015", "证件照"
    orig = fe.records(emp2, cat2)
    print(f"\n【7】{emp2} 的{cat2}“已上传未提交”：起草并确认提交")
    try:
        out = chat(emp2, [f"帮我起草{cat2}的补交说明", "都符合", "确认提交"])
        check("已提交：证件照（第 1 轮" in out and "运行出错" not in out, "员工收到“已提交”回复")
        rows = fe.records(emp2, cat2)
        check(len(rows) == 1 and rows[0]["状态"] == "已提交" and rows[0]["record_id"] == orig[0]["record_id"],
              "原记录由“已上传”改为“已提交”，没有新增记录")
        check(rules_ok(rows), "符合质量规则 R05、R06、R09")
    finally:
        fe.update(orig[0]["record_id"], {"状态": "已上传", "提交时间": None, "补交说明": orig[0].get("补交说明", "")})
        r = fe.records(emp2, cat2)[0]
        check(r["状态"] == "已上传" and not r.get("提交时间"), "已恢复为“已上传”")

    passed = sum(ok for ok, _ in results)
    print(f"\n通过 {passed}/{len(results)}")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
