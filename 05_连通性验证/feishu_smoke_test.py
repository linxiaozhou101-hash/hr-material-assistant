"""飞书多维表格开放接口连通性自检（不经过 Dify）。

用来先确认“应用凭证 + 表格权限”没问题，再去 Dify 里排查工作流。
只用 Python 标准库，不需要安装任何依赖。

用法：
  1. 复制 feishu.env.example 为 feishu.env，填入自己的值（feishu.env 只保存在本机）。
  2. python3 feishu_smoke_test.py            # 完整测试：取 token → 列出数据表 → 读 → 写 → 删
     python3 feishu_smoke_test.py --tables   # 只列出数据表，用来查 table_id

脚本不会打印 App Secret 和 token。写入的测试记录会在最后删除。
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = "https://open.feishu.cn/open-apis"

# 常见错误码的排查提示（以接口返回的 msg 为准）
HINTS = {
    10003: "参数错误：检查 FEISHU_APP_ID 是否填对",
    10014: "App Secret 不正确",
    99991663: "token 无效：重新获取 tenant_access_token",
    99991672: "应用缺少接口权限：在开发者后台开通多维表格权限，并创建版本、发布应用",
    91402: "找不到该多维表格：检查 BITABLE_APP_TOKEN；如果表格在知识库（wiki）里，URL 中的不是 app_token",
    91403: "无权访问：在多维表格右上角“…→ 添加文档应用”中加入你的应用，并给编辑权限",
    1254045: "字段名不存在：测试写入用的字段名与表格列名不一致",
    1254302: "权限不足：应用对这张表没有编辑权限",
}


def load_env() -> dict[str, str]:
    path = HERE / "feishu.env"
    if not path.exists():
        sys.exit("找不到 feishu.env：请先复制 feishu.env.example 为 feishu.env 并填写。")
    env = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    missing = [k for k in ("FEISHU_APP_ID", "FEISHU_APP_SECRET", "BITABLE_APP_TOKEN") if not env.get(k)]
    if missing:
        sys.exit(f"feishu.env 缺少：{', '.join(missing)}")
    return env


def call(method: str, path: str, token: str | None = None, body: dict | None = None) -> dict:
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read())
        except ValueError:
            return {"code": e.code, "msg": f"HTTP {e.code}"}
    except urllib.error.URLError as e:
        return {"code": -1, "msg": f"网络错误：{e.reason}"}


def plain(v) -> str:
    """多维表格的文本字段返回 [{"text": ..., "type": "text"}]，拼成纯文本。"""
    if isinstance(v, list):
        return "".join(x.get("text", "") if isinstance(x, dict) else str(x) for x in v)
    return str(v)


def step(name: str, resp: dict) -> bool:
    code = resp.get("code")
    if code == 0:
        print(f"  ✓ {name}")
        return True
    hint = HINTS.get(code, "")
    print(f"  ✗ {name}：code={code}，msg={resp.get('msg')}")
    if hint:
        print(f"    提示：{hint}")
    return False


def main():
    env = load_env()
    app = env["BITABLE_APP_TOKEN"]
    table = env.get("BITABLE_TABLE_ID", "")
    print("飞书多维表格连通性自检")

    r = call("POST", "/auth/v3/tenant_access_token/internal",
             body={"app_id": env["FEISHU_APP_ID"], "app_secret": env["FEISHU_APP_SECRET"]})
    if not step("1/5 获取 tenant_access_token", r):
        sys.exit(1)
    token = r["tenant_access_token"]

    r = call("GET", f"/bitable/v1/apps/{app}/tables?page_size=50", token)
    if not step("2/5 列出数据表", r):
        sys.exit(1)
    for t in r["data"].get("items", []):
        mark = "  ← BITABLE_TABLE_ID" if t["table_id"] == table else ""
        print(f"      {t['name']}：{t['table_id']}{mark}")
    if "--tables" in sys.argv:
        return
    if not table:
        sys.exit("  请把“员工档案”表的 table_id 填入 feishu.env 的 BITABLE_TABLE_ID 后重跑。")

    r = call("POST", f"/bitable/v1/apps/{app}/tables/{table}/records/search?page_size=3", token, body={})
    if not step("3/5 读取记录", r):
        sys.exit(1)
    items = r["data"].get("items", [])
    print(f"      共 {r['data'].get('total', len(items))} 条，前 {len(items)} 条的工号：",
          [plain(i["fields"].get("工号", "?")) for i in items])

    fields = {"工号": "TEST-连通性", "数据标记": "连通性测试，可删除"}
    r = call("POST", f"/bitable/v1/apps/{app}/tables/{table}/records", token, body={"fields": fields})
    if not step("4/5 写入测试记录", r):
        sys.exit(1)
    rid = r["data"]["record"]["record_id"]

    r = call("DELETE", f"/bitable/v1/apps/{app}/tables/{table}/records/{rid}", token)
    if not step("5/5 删除测试记录", r):
        print(f"    请到表格中手动删除工号为 TEST-连通性 的记录（record_id={rid}）")
        sys.exit(1)

    print("\n全部通过：凭证、表格权限、读写都没问题，可以去 Dify 导入工作流测试了。")


if __name__ == "__main__":
    main()
