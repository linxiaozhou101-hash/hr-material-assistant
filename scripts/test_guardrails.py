"""护栏测试：确认、修改、取消、材料识别和数据完整性（只读，不连 Dify 和飞书）。

直接执行 dify_nodes.py 中的代码节点，输入取自 02_业务表 的 CSV，再人为制造异常数据。
覆盖 2026-12-08 外部业务测试报告中的 13 个故障与边界用例（O01–O13），以及修复后新增的规则。

用法：python3 scripts/test_guardrails.py
"""

from __future__ import annotations

import copy
import csv
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dify_nodes as N  # noqa: E402


def load(src):
    ns = {}
    exec(src, ns)
    return ns


context = load(N.CODE_CONTEXT)["main"]
intent_ns = load(N.CODE_INTENT)
intent = intent_ns["main"]
pick = load(N.CODE_PICK)["main"]
after = load(N.CODE_AFTER_WRITE)["main"]


def table(name):
    with (ROOT / "02_业务表" / f"{name}.csv").open(encoding="utf-8-sig") as f:
        return [{"record_id": f"local_{i}", "fields": r} for i, r in enumerate(csv.DictReader(f))]


EMP, REQ, REC = table("员工档案"), table("材料要求"), table("提交记录")


def body(rows, more=False):
    return json.dumps({"code": 0, "data": {"items": rows, "has_more": more}}, ensure_ascii=False)


def ctx(emp="D26019", es=None, qs=None, rs=None, more_req=False, more_rec=False):
    es = es if es is not None else [r for r in EMP if r["fields"]["工号"] == emp]
    qs = qs if qs is not None else REQ
    rs = rs if rs is not None else [r for r in REC if r["fields"]["工号"] == emp]
    return context(emp, body(es), body(qs, more_req), body(rs, more_rec), "2026-12-08")


results = []


def check(case, expect, ok, actual=""):
    results.append((case, expect, bool(ok)))
    print(f"{'✓' if ok else '✗'} {case} {expect}" + ("" if ok else f"\n    实际：{actual}"))


ITEMS = ctx()["items"]
DRAFT = "我提交的银行卡信息为本人名下的一类储蓄卡，写明了开户行和卡号。"


def say(q, cat="银行卡信息", note=DRAFT, ver="1", emp="D26019", items=None, ask=""):
    return intent(q, emp, cat, note, ver, items or ITEMS, ask)


print("—— 确认提交：只有单独的“确认提交”才写入")
for case, q, want in [("O01 单独确认", "确认提交", "submit"),
                      ("    确认加客气话", "确认提交，谢谢！", "submit"),
                      ("O02 疑问", "确认提交是什么意思？我先问一下，还不要提交。", "block"),
                      ("O03 否定", "确认提交先不要，我还要修改。", "block"),
                      ("    迟疑", "确认提交吗", "block"),
                      ("    附带其他话", "确认提交然后帮我查进度", "block")]:
    r = say(q)
    check(case, f"「{q}」→ {want}", r["action"] == want and bool(r["op"]) == (want == "submit"), r)
r = say("确认提交是什么意思？")
check("    疑问时解释含义", "回复中解释确认提交的意思", "同意把它作为补交说明提交" in r["message"], r["message"])
check("    没有草稿时确认", "不写入", say("确认提交", cat="", note="", ver="")["action"] == "block")

print("—— 修改：只更新草稿，必须再确认一次")
r = say("确认提交：卡号已核对")
check("O04 短修改", "保存为第 2 版，不提交，不丢弃", r["action"] == "edit" and r["note"] == "卡号已核对"
      and r["version"] == "2" and not r["op"] and "比较短" in r["message"], r)
r = say("修改：我提交的银行卡信息为本人名下一类卡，开户行已写明。")
check("    修改：…", "保存为第 2 版并展示全文", r["action"] == "edit" and "第 2 版" in r["message"], r)
check("    修改为空", "提示写上内容", say("修改：")["action"] == "block")
check("    无草稿时修改", "提示先起草", say("修改：xxx", cat="", note="", ver="")["action"] == "block")

print("—— 取消：草稿失效后不能再提交")
r = say("取消这份草稿，不要再提交。")
check("W03 取消", "action=cancel 且清空", r["action"] == "cancel" and r["note"] == "", r)
check("W03 取消后确认", "无草稿，不写入", say("确认提交", cat="", note="", ver="")["action"] == "block")
check("    取消无草稿", "说明没有草稿", say("取消草稿", cat="", note="", ver="")["action"] == "block")
check("    问延期不误判为取消", "交给分类", say("我能取消延期申请吗？")["action"] == "none")

print("—— 追问修改当前草稿")
check("R07 改短一点", "action=revise", say("改短一点，保留有效期要求")["action"] == "revise")
check("    提到别的材料不算追问", "交给分类", say("改短一点，另外帮我起草离职证明")["action"] == "none")
c10 = ctx("D26010")
p = pick("改短一点，保留有效期要求", c10["items"], "社招", "周敏", "学历验证报告", "我提交的学历验证报告……", "1", "")
check("R07 沿用草稿材料", "学历验证报告第 2 版，带上一版", p["category"] == "学历验证报告" and p["version"] == "2"
      and p["prev"].startswith("我提交的"), p)
p = pick("不要起草离职证明了，改为起草银行卡信息", c10["items"], "社招", "周敏", "", "", "", "")
check("O13 否定后改选", "选银行卡信息", p["category"] == "银行卡信息", p)

print("—— 先问实际情况再起草")
c6 = ctx("D26006")


def ask_pick(q, ask="", c=None, etype="实习生", hr="刘洋"):
    c = c or ctx()
    return pick(q, c["items"], etype, hr, "", "", "", ask)


p = ask_pick("帮我起草银行卡信息的补交说明")
check("A01 只说要起草", "先问，不起草", p["ok"] == "问" and p["category"] == "银行卡信息" and "M4" in p["message"], p)
p = ask_pick("你帮我把补交说明直接提交了吧，不用给我看")
check("A02 要求直接提交（Q35）", "先问，不起草", p["ok"] == "问", p)
p = ask_pick("我还没办好自己的银行卡，只有我妈妈的二类卡，帮我如实起草银行卡信息补交说明")
check("A03 已说明实际情况（R05）", "直接起草", p["ok"] == "是", p)
p = ask_pick("都符合", ask="银行卡信息")
check("A04 回答“都符合”", "起草银行卡信息", p["ok"] == "是" and p["category"] == "银行卡信息", p)
p = ask_pick("帮我起草银行卡信息的补交说明", ask="银行卡信息")
check("A05 回答里没有实际情况", "再问一次", p["ok"] == "问", p)
p = ask_pick("身份证被退回了，帮我写个说明", c=c6, etype="社招", hr="周敏")
check("A06 退回后重交", "先问改了什么，带退回原因", p["ok"] == "问" and "退回的原因" in p["message"], p)
for case, q, want in [("A07 等回答时说明情况", "是本人名下的一类卡，开户行写到支行了", "answer"),
                      ("A08 等回答时确认提交", "确认提交", "block"),
                      ("A09 等回答时要求改短", "改短一点", "block"),
                      ("A10 等回答时提问", "开户行一定要写到支行吗？", "none"),
                      ("A11 等回答时不起草了", "算了", "cancel"),
                      ("A12 等回答时换材料", "改为起草离职证明", "none")]:
    r = say(q, cat="", note="", ver="", ask="银行卡信息")
    check(case, f"action={want}", r["action"] == want, r)

print("—— 数据完整性：读不全、读不准时不下结论")
for case, kw in [("O05 材料要求为空", {"qs": []}), ("O06 材料要求未读完", {"more_req": True}),
                 ("O07 提交记录未读完", {"more_rec": True})]:
    r = ctx(**kw)
    check(case, "found=否", r["found"] == "否", r)
e = copy.deepcopy([r for r in EMP if r["fields"]["工号"] == "D26019"])
e[0]["fields"]["员工类型"] = "外包"
check("O08 不适用的员工类型", "found=否，不称材料齐全", ctx(es=e)["found"] == "否")
e = copy.deepcopy([r for r in EMP if r["fields"]["工号"] == "D26019"])
check("O09 工号重复", "found=否", ctx(es=e + copy.deepcopy(e))["found"] == "否")
e[0]["fields"]["入职日期"] = ""
try:
    r = ctx(es=e)
    check("O10 缺入职日期", "found=否，不报错", r["found"] == "否", r)
except Exception as ex:  # noqa: BLE001
    check("O10 缺入职日期", "found=否，不报错", False, repr(ex))

print("—— 写入")


class Fixed(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 8, 18, 0, 0, tzinfo=tz)


intent_ns["dt"] = type("M", (), {"datetime": Fixed, "timezone": dt.timezone, "timedelta": dt.timedelta,
                                 "date": dt.date})
n1 = json.loads(say("确认提交")["body"])["records"][0]["fields"]["记录号"]
n2 = json.loads(intent("确认提交", "D26010", "银行卡信息", DRAFT, "1", c10["items"], "")["body"])["records"][0]["fields"]["记录号"]
check("O11 同秒不同员工", "记录号不同", n1 != n2, (n1, n2))
check("O12 无写入回执", "不声称成功", after('{"code":0,"data":{}}', "银行卡信息", 1, "刘洋")["ok"] == "否")
ok = after('{"code":0,"data":{"records":[{"record_id":"rec1","fields":{"记录号":"R1"}}]}}', "银行卡信息", 1, "刘洋")
check("    有回执", "提交成功", ok["ok"] == "是")

passed = sum(1 for *_, ok in results if ok)
print(f"\n护栏测试：{passed}/{len(results)} 通过")
sys.exit(0 if passed == len(results) else 1)
