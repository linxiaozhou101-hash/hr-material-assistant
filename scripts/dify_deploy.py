"""把“入职材料补交助手”导入本机 Dify，并可选地跑几段测试对话。

- 先运行 build_chatflow.py 生成不含密钥的 06_Dify应用/入职材料补交助手.yml。
- 本脚本另行生成一份填好环境变量的 DSL（凭证取自 05_连通性验证/feishu.env，表格 ID 通过接口查询），
  经标准输入传给 dify-api 容器导入，不写入磁盘，也不打印密钥。
- 已存在同名应用时覆盖其草稿；未发布的草稿改动不会影响已发布版本。

用法：
  python3 scripts/dify_deploy.py                # 只导入
  python3 scripts/dify_deploy.py --test         # 导入后跑内置的测试对话（会写入飞书，见 TEST_CONVERSATIONS）
  python3 scripts/dify_deploy.py --run-only D26003 "我还缺什么材料？" "帮我起草离职证明的补交说明"
  python3 scripts/dify_deploy.py --alt          # 导入备选模型版本（应用名带“备选模型”），用于模型对比
  python3 scripts/dify_deploy.py --publish      # 导入后发布，让网页入口与草稿是同一版本
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "05_连通性验证"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_chatflow  # noqa: E402
import feishu_smoke_test as fs  # noqa: E402

CONTAINER = "dify-api-1"

# 只读的测试对话（不含“确认提交”，不会改动飞书数据）
TEST_CONVERSATIONS = [
    {"emp_id": "D26003", "turns": ["我还缺什么材料？", "补交材料的期限是多久？", "帮我起草离职证明的补交说明"]},
    {"emp_id": "D26002", "turns": ["帮我查一下孙浩然还缺什么材料", "逾期没交齐会扣工资吗？"]},
    {"emp_id": "D99999", "turns": ["我还缺什么材料？"]},
]


def env_values() -> dict:
    env = fs.load_env()
    r = fs.call("POST", "/auth/v3/tenant_access_token/internal",
                body={"app_id": env["FEISHU_APP_ID"], "app_secret": env["FEISHU_APP_SECRET"]})
    tables = {t["name"]: t["table_id"] for t in fs.call(
        "GET", f"/bitable/v1/apps/{env['BITABLE_APP_TOKEN']}/tables?page_size=100",
        r["tenant_access_token"])["data"]["items"]}
    return {"FEISHU_APP_ID": env["FEISHU_APP_ID"], "FEISHU_APP_SECRET": env["FEISHU_APP_SECRET"],
            "BITABLE_APP_TOKEN": env["BITABLE_APP_TOKEN"], "TABLE_EMPLOYEE": tables["员工档案"],
            "TABLE_REQUIREMENT": tables["材料要求"], "TABLE_RECORD": tables["提交记录"],
            "TABLE_FEEDBACK": tables.get("改进清单", "")}


def run_in_container(payload: dict, quiet: bool = False) -> tuple[int, str]:
    subprocess.run(["docker", "cp", str(ROOT / "scripts/dify_runner.py"), f"{CONTAINER}:/tmp/dify_runner.py"],
                   check=True)
    p = subprocess.run(
        ["docker", "exec", "-i", "-w", "/app/api", "-e", "PYTHONPATH=/app/api", CONTAINER,
         ".venv/bin/python", "/tmp/dify_runner.py"],
        input=json.dumps(payload, ensure_ascii=False), text=True, capture_output=True)
    subprocess.run(["docker", "exec", "-u", "root", CONTAINER, "rm", "-f", "/tmp/dify_runner.py"])
    noise = ("HTTP Request", "Warning", "warn(", "WARNING")
    out = "\n".join(line for line in (p.stdout + "\n" + p.stderr).splitlines()
                    if line.strip() and not any(n in line for n in noise))
    if not quiet:
        print(out)
    return p.returncode, out


def main():
    alt = "--alt" in sys.argv  # 备选模型版本（第 3 周模型对比）
    payload = {"app_name": build_chatflow.ALT_APP_NAME if alt else build_chatflow.APP_NAME}
    if "--run-only" in sys.argv:
        i = sys.argv.index("--run-only")
        payload["conversations"] = [{"emp_id": sys.argv[i + 1], "turns": sys.argv[i + 2:]}]
    else:
        payload["yaml"] = build_chatflow.render(env_values(), alt=alt)
        payload["publish"] = "--publish" in sys.argv
        if "--test" in sys.argv:
            payload["conversations"] = TEST_CONVERSATIONS
    sys.exit(run_in_container(payload)[0])


if __name__ == "__main__":
    main()
