"""把材料要求、提交记录、制度清单、改进清单 4 张表导入飞书多维表格，并按口径字典设置字段类型。

- 读取 05_连通性验证/feishu.env 中的应用凭证和 BITABLE_APP_TOKEN（不打印密钥）。
- 已存在同名数据表时跳过，不会重复导入，也不会删除或改动任何已有数据。
- 导入后回读记录数，与 CSV 行数核对。
- 另外只读检查“员工档案”表（BITABLE_TABLE_ID）的字段类型，给出调整建议。

用法：python3 scripts/import_to_feishu.py
"""

from __future__ import annotations

import csv
import datetime as dt
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "05_连通性验证"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import feishu_smoke_test as fs  # noqa: E402
from generate_data import (  # noqa: E402
    CATEGORIES, EMPLOYEE_TYPES, FEEDBACK_CHANNELS, FEEDBACK_STATUSES, FEEDBACK_TYPES, FIX_TARGETS,
    RETURN_REASONS, STATUSES, TABLES,
)

fs.HERE = ROOT / "05_连通性验证"

TEXT, NUMBER, SELECT, DATE = 1, 2, 3, 5
TYPE_NAME = {1: "文本", 2: "数字", 3: "单选", 4: "多选", 5: "日期", 7: "复选框", 11: "人员",
             15: "超链接", 17: "附件", 18: "单向关联", 20: "公式", 21: "双向关联"}
CST = dt.timezone(dt.timedelta(hours=8))


def select(options):
    return {"type": SELECT, "property": {"options": [{"name": o} for o in options]}}


DAY = {"type": DATE, "property": {"date_formatter": "yyyy/MM/dd", "auto_fill": False}}
MINUTE = {"type": DATE, "property": {"date_formatter": "yyyy/MM/dd HH:mm", "auto_fill": False}}

# 表名 -> (CSV 文件, [(字段名, 字段定义)])；第一个字段为索引列，必须是文本
SCHEMAS = {
    "材料要求": ("材料要求.csv", [
        ("要求编号", {"type": TEXT}),
        ("员工类型", select(EMPLOYEE_TYPES)),
        ("材料类别", select(CATEGORIES)),
        ("是否必交", select(["必交", "选交"])),
        ("材料要求说明", {"type": TEXT}),
        ("依据制度", {"type": TEXT}),
        ("依据条款", {"type": TEXT}),
        ("制度版本", {"type": TEXT}),
    ]),
    "提交记录": ("提交记录.csv", [
        ("记录号", {"type": TEXT}),
        ("工号", {"type": TEXT}),
        ("材料类别", select(CATEGORIES)),
        ("提交轮次", {"type": NUMBER, "property": {"formatter": "0"}}),
        ("状态", select(STATUSES)),
        ("上传时间", MINUTE),
        ("提交时间", MINUTE),
        ("审核人", {"type": TEXT}),
        ("审核时间", MINUTE),
        ("退回原因", select(RETURN_REASONS)),
        ("补交说明", {"type": TEXT}),
    ]),
    "制度清单": ("制度清单.csv", [
        ("文档编号", {"type": TEXT}),
        ("制度名", {"type": TEXT}),
        ("版本", {"type": TEXT}),
        ("生效日期", DAY),
        ("失效日期", DAY),
        ("负责人", {"type": TEXT}),
        ("发布状态", select(["草稿", "已发布", "已失效"])),
        ("是否入知识库", select(["是", "否"])),
        ("文件", {"type": TEXT}),
    ]),
    "改进清单": ("改进清单.csv", [
        ("反馈编号", {"type": TEXT}),
        ("反馈时间", MINUTE),
        ("反馈渠道", select(FEEDBACK_CHANNELS)),
        ("反馈人工号", {"type": TEXT}),
        ("原问题", {"type": TEXT}),
        ("AI回答", {"type": TEXT}),
        ("反馈内容", {"type": TEXT}),
        ("处理状态", select(FEEDBACK_STATUSES)),
        ("问题类型", select(FEEDBACK_TYPES)),
        ("修改对象", select(FIX_TARGETS)),
        ("负责人", {"type": TEXT}),
        ("处理说明", {"type": TEXT}),
        ("复测回答", {"type": TEXT}),
        ("复测时间", MINUTE),
        ("来源消息ID", {"type": TEXT}),
    ]),
}

# 员工档案的建议类型（该表由用户手动导入，这里只检查不修改）
EMPLOYEE_SCHEMA = {"工号": TEXT, "姓名": TEXT, "员工类型": SELECT, "部门": SELECT,
                   "入职日期": DATE, "补交截止日": DATE, "所属HR": SELECT, "数据标记": TEXT}


def to_value(raw: str, spec: dict):
    if raw == "":
        return None
    t = spec["type"]
    if t == NUMBER:
        return int(raw)
    if t == DATE:
        fmt = "%Y-%m-%d %H:%M" if " " in raw else "%Y-%m-%d"
        return int(dt.datetime.strptime(raw, fmt).replace(tzinfo=CST).timestamp() * 1000)
    return raw


def field_def(name: str, spec: dict) -> dict:
    d = {"field_name": name, "type": spec["type"]}
    if "property" in spec:
        d["property"] = spec["property"]
    return d


def main():
    env = fs.load_env()
    app = env["BITABLE_APP_TOKEN"]
    r = fs.call("POST", "/auth/v3/tenant_access_token/internal",
                body={"app_id": env["FEISHU_APP_ID"], "app_secret": env["FEISHU_APP_SECRET"]})
    if not fs.step("获取 token", r):
        sys.exit(1)
    token = r["tenant_access_token"]

    r = fs.call("GET", f"/bitable/v1/apps/{app}/tables?page_size=100", token)
    if not fs.step("列出已有数据表", r):
        sys.exit(1)
    existing = {t["name"]: t["table_id"] for t in r["data"].get("items", [])}

    ok_all = True
    for name, (csv_name, fields) in SCHEMAS.items():
        print(f"\n【{name}】")
        with (TABLES / csv_name).open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        if name in existing:
            print(f"  - 已存在同名数据表（{existing[name]}），跳过。如需重新导入，请先在飞书中删除该表。")
            table_id = existing[name]
        else:
            body = {"table": {"name": name, "default_view_name": "全部记录",
                              "fields": [field_def(n, s) for n, s in fields]}}
            r = fs.call("POST", f"/bitable/v1/apps/{app}/tables", token, body=body)
            if not fs.step(f"创建数据表（{len(fields)} 个字段）", r):
                ok_all = False
                continue
            table_id = r["data"]["table_id"]
            spec = dict(fields)
            records = []
            for row in rows:
                vals = {k: to_value(v, spec[k]) for k, v in row.items()}
                records.append({"fields": {k: v for k, v in vals.items() if v is not None}})
            for i in range(0, len(records), 200):
                r = fs.call("POST", f"/bitable/v1/apps/{app}/tables/{table_id}/records/batch_create",
                            token, body={"records": records[i:i + 200]})
                if not fs.step(f"写入第 {i + 1}–{i + len(records[i:i + 200])} 行", r):
                    ok_all = False
                    break

        r = fs.call("POST", f"/bitable/v1/apps/{app}/tables/{table_id}/records/search?page_size=1",
                    token, body={})
        if fs.step("回读记录数", r):
            total = r["data"].get("total")
            same = total == len(rows)
            ok_all = ok_all and same
            print(f"    飞书 {total} 条 / CSV {len(rows)} 行 {'✓ 一致' if same else '✗ 不一致'}")

    emp_table = env.get("BITABLE_TABLE_ID")
    if emp_table:
        print("\n【员工档案】字段类型检查（只读）")
        r = fs.call("GET", f"/bitable/v1/apps/{app}/tables/{emp_table}/fields?page_size=100", token)
        if fs.step("读取字段", r):
            actual = {f["field_name"]: f["type"] for f in r["data"].get("items", [])}
            for fname, want in EMPLOYEE_SCHEMA.items():
                got = actual.get(fname)
                if got is None:
                    print(f"    ✗ {fname}：表中没有这一列")
                elif got == want:
                    print(f"    ✓ {fname}：{TYPE_NAME.get(got, got)}")
                else:
                    print(f"    △ {fname}：现在是{TYPE_NAME.get(got, got)}，建议改为{TYPE_NAME[want]}")

    print("\n导入完成。" if ok_all else "\n有步骤未通过，请按上面的提示处理。")
    sys.exit(0 if ok_all else 1)


if __name__ == "__main__":
    main()
