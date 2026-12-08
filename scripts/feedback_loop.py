"""反馈改进闭环：员工或 HR 标记错误回答 → 改进清单 → 负责人确认并修改 → 用原问题复测 → 负责人关闭。

改进清单在飞书多维表格中，处理状态的流转为：
  待确认 →（负责人）待修改 / 不予采纳 →（负责人改完知识库、提示词或口径）待复测
        →（本脚本 retest 重新提问，填入复测回答）→（负责人核对）已关闭，或改回待修改

反馈有两个入口：
  1. 员工在对话中回复“反馈：……”，Dify 直接写入改进清单（渠道：对话中反馈）；
  2. 员工点“踩”，或 HR 在 Dify“日志与标注”中点“踩”，由本脚本 sync 同步（渠道：员工点踩 / HR日志标注）。

用法：
  python3 scripts/feedback_loop.py sync     # 把 Dify 中被踩的回答同步到改进清单（按来源消息ID去重）
  python3 scripts/feedback_loop.py retest   # 对“待复测”的反馈用原问题重新提问，写入复测回答和复测时间
  python3 scripts/feedback_loop.py report   # 汇总改进清单，并检查规则 R15、R16

本脚本只新增反馈、填写复测结果，不改处理状态：确认、采纳和关闭都由负责人在飞书中操作。
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "05_连通性验证"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_chatflow  # noqa: E402
import dify_deploy  # noqa: E402
import feishu_smoke_test as fs  # noqa: E402
from generate_data import FEEDBACK_CHANNELS, FEEDBACK_STATUSES, FEEDBACK_TYPES, FIX_TARGETS  # noqa: E402

CST = dt.timezone(dt.timedelta(hours=8))
CHANNEL = {"user": "员工点踩", "admin": "HR日志标注"}


class Sheet:
    def __init__(self):
        v = dify_deploy.env_values()
        self.app = v["BITABLE_APP_TOKEN"]
        r = fs.call("POST", "/auth/v3/tenant_access_token/internal",
                    body={"app_id": v["FEISHU_APP_ID"], "app_secret": v["FEISHU_APP_SECRET"]})
        self.token = r["tenant_access_token"]
        tables = {t["name"]: t["table_id"] for t in fs.call(
            "GET", f"/bitable/v1/apps/{self.app}/tables?page_size=100", self.token)["data"]["items"]}
        if "改进清单" not in tables:
            sys.exit("飞书中还没有“改进清单”表，请先运行 python3 scripts/import_to_feishu.py")
        self.base = f"/bitable/v1/apps/{self.app}/tables/{tables['改进清单']}/records"
        self.policy_base = f"/bitable/v1/apps/{self.app}/tables/{tables['制度清单']}/records"

    def _search(self, base: str) -> list[dict]:
        rows, page = [], ""
        while True:
            r = fs.call("POST", f"{base}/search?page_size=500{('&page_token=' + page) if page else ''}",
                        self.token, body={})
            assert r.get("code") == 0, r
            for i in r["data"].get("items") or []:
                rows.append({"record_id": i["record_id"],
                             **{k: fs.plain(x) if isinstance(x, list) else x for k, x in i["fields"].items()}})
            if not r["data"].get("has_more"):
                return rows
            page = r["data"]["page_token"]

    def feedback(self) -> list[dict]:
        return sorted(self._search(self.base), key=lambda x: x.get("反馈时间", 0))

    def owner(self) -> str:
        """反馈的负责人 = 已发布制度的负责人（制度清单）。"""
        for p in self._search(self.policy_base):
            if p.get("发布状态") == "已发布":
                return p.get("负责人", "")
        return ""

    def create(self, fields_list: list[dict]):
        r = fs.call("POST", self.base + "/batch_create", self.token,
                    body={"records": [{"fields": f} for f in fields_list]})
        assert r.get("code") == 0, r

    def update(self, record_id: str, fields: dict):
        r = fs.call("POST", self.base + "/batch_update", self.token,
                    body={"records": [{"record_id": record_id, "fields": fields}]})
        assert r.get("code") == 0, r


def ask_dify(payload: dict) -> dict:
    payload = {"app_name": build_chatflow.APP_NAME, **payload}
    _, out = dify_deploy.run_in_container(payload, quiet=True)
    line = next((ln for ln in out.splitlines() if ln.startswith("RESULT_JSON:")), None)
    if line is None:
        sys.exit("运行 Dify 失败：\n" + out[-2000:])
    return json.loads(line[len("RESULT_JSON:"):])


def ms(t: dt.datetime) -> int:
    return int(t.timestamp() * 1000)


def fmt(v) -> str:
    return dt.datetime.fromtimestamp(v / 1000, CST).strftime("%Y-%m-%d %H:%M") if isinstance(v, (int, float)) else ""


def sync(sheet: Sheet):
    dislikes = ask_dify({"dislikes": True})["dislikes"]
    have = {r.get("来源消息ID") for r in sheet.feedback()}
    owner = sheet.owner()
    new = []
    for d in dislikes:
        if d["message_id"] in have:
            continue
        t = dt.datetime.fromisoformat(d["created_at"]).replace(tzinfo=dt.timezone.utc)  # Dify 存的是 UTC
        new.append({
            "反馈编号": "F" + t.astimezone(CST).strftime("%y%m%d%H%M%S") + f"-{len(new) + 1}",
            "反馈时间": ms(t), "反馈渠道": CHANNEL.get(d["from_source"], "员工点踩"),
            "反馈人工号": d["emp_id"], "原问题": d["query"][:500], "AI回答": d["answer"][:3000],
            "反馈内容": d["content"] or "（点踩，未填写原因）", "处理状态": "待确认", "负责人": owner,
            "来源消息ID": d["message_id"],
        })
    if new:
        sheet.create(new)
    print(f"Dify 中被踩的回答 {len(dislikes)} 条，已在改进清单 {len(dislikes) - len(new)} 条，本次新增 {len(new)} 条。")
    for f in new:
        print(f"  + {f['反馈编号']} [{f['反馈渠道']}] {f['反馈人工号']}：{f['原问题'][:40]}")


def retest(sheet: Sheet):
    todo = [r for r in sheet.feedback() if r.get("处理状态") == "待复测"]
    if not todo:
        print("没有“待复测”的反馈。负责人改完后，把处理状态改为“待复测”，再运行本命令。")
        return
    res = ask_dify({"conversations": [{"emp_id": r.get("反馈人工号") or "D26001", "turns": [r["原问题"]]}
                                      for r in todo]})["answers"]
    kb_changed = False
    for r, a in zip(todo, res):
        new_answer = a.get("answer") or f"（运行出错：{a.get('error', '')}）"
        sheet.update(r["record_id"], {"复测回答": new_answer[:3000], "复测时间": ms(dt.datetime.now(CST))})
        kb_changed |= r.get("修改对象") == "知识库"
        print(f"\n■ {r['反馈编号']}（{r.get('问题类型', '')}，改了{r.get('修改对象', '')}）")
        print(f"  原问题：{r['原问题']}")
        print(f"  反馈：{r.get('反馈内容', '')}")
        print(f"  修改前：{r.get('AI回答', '')[:300]}")
        print(f"  修改后：{new_answer[:300]}")
    print(f"\n已为 {len(todo)} 条反馈写入复测回答。请负责人核对：问题解决的改为“已关闭”，没解决的改回“待修改”。")
    if kb_changed:
        print("本轮改动了知识库，请再跑一遍检索评测，确认其他题没有变差：\n"
              "  bash scripts/run_retrieval_eval.sh 反馈修正后")


def check(rows: list[dict]) -> list[str]:
    issues, seen = [], set()
    for r in rows:
        w = r.get("反馈编号") or "(无编号)"
        if w in seen:
            issues.append(f"[R15] {w}：反馈编号重复")
        seen.add(w)
        st = r.get("处理状态")
        for k, opts in (("反馈渠道", FEEDBACK_CHANNELS), ("处理状态", FEEDBACK_STATUSES),
                        ("问题类型", FEEDBACK_TYPES), ("修改对象", FIX_TARGETS)):
            if r.get(k) and r[k] not in opts:
                issues.append(f"[R15] {w}：{k}“{r[k]}”不在下拉选项中")
        if not st or not r.get("原问题") or not r.get("负责人"):
            issues.append(f"[R15] {w}：处理状态、原问题、负责人必填")
        if st in ("待修改", "待复测", "已关闭"):
            miss = [k for k in ("问题类型", "修改对象", "处理说明") if not r.get(k)]
            if miss:
                issues.append(f"[R15] {w}：负责人确认后（{st}）须填写{'、'.join(miss)}")
        if st == "不予采纳" and not r.get("处理说明"):
            issues.append(f"[R15] {w}：不予采纳须在处理说明中写明理由")
        if st == "已关闭":
            if not r.get("复测回答"):
                issues.append(f"[R16] {w}：已关闭但没有复测回答，须先复测再关闭")
            elif (r.get("复测时间") or 0) < (r.get("反馈时间") or 0):
                issues.append(f"[R16] {w}：复测时间早于反馈时间")
    return issues


def report(sheet: Sheet):
    rows = sheet.feedback()
    print(f"改进清单共 {len(rows)} 条")
    for k in ("处理状态", "反馈渠道", "问题类型", "修改对象"):
        c = Counter(r.get(k) or "（未填）" for r in rows)
        print(f"  按{k}：" + "；".join(f"{a} {n}" for a, n in c.most_common()))
    for r in rows:
        print(f"  {r.get('反馈编号')} {fmt(r.get('反馈时间'))} [{r.get('处理状态')}] {r.get('反馈人工号', '')}："
              f"{r.get('原问题', '')[:30]} → {r.get('反馈内容', '')[:30]}")
    issues = check(rows)
    print("\n规则检查（R15、R16）：" + ("未发现问题。" if not issues else f"发现 {len(issues)} 个问题"))
    for i in issues:
        print("  " + i)
    sys.exit(1 if issues else 0)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd not in ("sync", "retest", "report"):
        sys.exit(__doc__)
    sheet = Sheet()
    {"sync": sync, "retest": retest, "report": report}[cmd](sheet)


if __name__ == "__main__":
    main()
