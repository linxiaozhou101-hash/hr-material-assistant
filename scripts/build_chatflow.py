"""生成 Dify 对话流 DSL：“入职材料补交助手”（演示数据）。

输出 06_Dify应用/入职材料补交助手.yml，可在 Dify“导入 DSL 文件”直接导入。
代码节点源码和提示词在 dify_nodes.py；节点编号与 06_Dify应用/对话流说明.md 中的流程图一致。

文件中的飞书凭证和表格 ID 都留空，导入后在 Dify 的“环境变量”里填写；
也可以用 scripts/dify_deploy.py 从 feishu.env 自动填写并导入。

用法：python3 scripts/build_chatflow.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dify_nodes as N  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "06_Dify应用" / "入职材料补交助手.yml"

APP_NAME = "入职材料补交助手"
DATASET_ID = "e9c012dd-5bbd-4cdf-8b64-5b632f2ad303"  # 本机 Dify 知识库“入职材料补交管理办法_v2.0”的 ID；在别处部署时换成自己的知识库 ID
LLM = {"provider": "langgenius/deepseek/deepseek", "name": "deepseek-v4-flash", "mode": "chat"}
RERANK = {"provider": "langgenius/tongyi/tongyi", "model": "gte-rerank-v2"}
FEISHU = "https://open.feishu.cn/open-apis"
BITABLE = FEISHU + "/bitable/v1/apps/{{#env.BITABLE_APP_TOKEN#}}/tables"
AUTH = "Authorization:Bearer {{#code_token.token#}}"

ENV_VARS = [
    ("FEISHU_APP_ID", "string", "飞书应用 App ID"),
    ("FEISHU_APP_SECRET", "secret", "飞书应用 App Secret（密钥）"),
    ("BITABLE_APP_TOKEN", "string", "多维表格 URL 中 /base/ 后面那一段"),
    ("TABLE_EMPLOYEE", "string", "“员工档案”表的 table_id"),
    ("TABLE_REQUIREMENT", "string", "“材料要求”表的 table_id"),
    ("TABLE_RECORD", "string", "“提交记录”表的 table_id"),
    ("TABLE_FEEDBACK", "string", "“改进清单”表的 table_id"),
    ("FEEDBACK_OWNER", "string", "反馈的确认人：制度负责人（见制度清单）"),
    ("DEMO_TODAY", "string", "演示的“今天”，用于计算截止日和逾期；留空则用真实日期"),
]
ENV_DEFAULTS = {"DEMO_TODAY": "2026-12-08", "FEEDBACK_OWNER": "周敏"}
CONV_VARS = [("draft_category", "待提交草稿的材料类别"), ("draft_note", "待提交的补交说明草稿"),
             ("last_query", "上一轮的问题（反馈时记入改进清单）"), ("last_answer", "上一轮的回答（反馈时记入改进清单）")]

nodes: list[dict] = []
edges: list[dict] = []
types: dict[str, str] = {}


def node(nid: str, x: int, y: int, data: dict, height: int = 54):
    types[nid] = data["type"]
    data.setdefault("desc", "")
    data["selected"] = False
    nodes.append({"data": data, "id": nid, "position": {"x": x, "y": y},
                  "positionAbsolute": {"x": x, "y": y}, "height": height, "width": 244,
                  "selected": False, "sourcePosition": "right", "targetPosition": "left", "type": "custom"})


def edge(src: str, dst: str, handle: str = "source"):
    edges.append({"data": {"isInIteration": False, "isInLoop": False,
                           "sourceType": types[src], "targetType": types[dst]},
                  "id": f"{src}-{handle}-{dst}", "source": src, "sourceHandle": handle,
                  "target": dst, "targetHandle": "target", "type": "custom", "zIndex": 0})


def http(nid, x, y, title, desc, url, body=None, params="", headers=AUTH):
    node(nid, x, y, {
        "type": "http-request", "title": title, "desc": desc, "method": "post", "url": url,
        "authorization": {"type": "no-auth", "config": None}, "headers": headers, "params": params,
        "body": {"type": "json", "data": [{"key": "", "type": "text", "value": body}]} if body
        else {"type": "none", "data": []},
        "timeout": {"connect": 10, "read": 30, "write": 30},
        "retry_config": {"enabled": False, "max_retries": 1, "retry_interval": 1000},
    }, height=110)


def code(nid, x, y, title, desc, src, inputs: dict, outputs: dict):
    node(nid, x, y, {
        "type": "code", "title": title, "desc": desc, "code_language": "python3", "code": src.strip() + "\n",
        "variables": [{"variable": k, "value_selector": v} for k, v in inputs.items()],
        "outputs": {k: {"type": t, "children": None} for k, t in outputs.items()},
    })


def if_else(nid, x, y, title, selector, op, value=None, any_of=None):
    """any_of: 多个取值，任一满足即为真（or）。"""
    conds = []
    for i, v in enumerate(any_of or [value]):
        cond = {"id": f"{nid}_c{i}", "varType": "string", "variable_selector": selector, "comparison_operator": op}
        if v is not None:
            cond["value"] = v
        conds.append(cond)
    node(nid, x, y, {"type": "if-else", "title": title, "cases": [
        {"id": "true", "case_id": "true", "logical_operator": "or" if any_of else "and",
         "conditions": conds}]}, height=126)


def remember(answer_selector):
    """记住本轮问答，员工随后说“反馈：…”时记入改进清单。"""
    return [{"variable_selector": ["conversation", "last_query"], "input_type": "variable",
             "operation": "over-write", "value": ["sys", "query"]},
            {"variable_selector": ["conversation", "last_answer"], "input_type": "variable",
             "operation": "over-write", "value": answer_selector}]


def answer(nid, x, y, title, text):
    node(nid, x, y, {"type": "answer", "title": title, "answer": text, "variables": []}, height=105)


def llm(nid, x, y, title, system, user=None, context=None, memory=False, temperature=0.2):
    prompts = [{"id": f"{nid}_sys", "role": "system", "text": system}]
    if user:
        prompts.append({"id": f"{nid}_user", "role": "user", "text": user})
    data = {
        "type": "llm", "title": title, "model": {**LLM, "completion_params": {"temperature": temperature}},
        "prompt_template": prompts, "variables": [], "vision": {"enabled": False},
        "context": {"enabled": bool(context), "variable_selector": context or []},
        "reasoning_format": "separated",
    }
    if memory:
        data["memory"] = {"window": {"enabled": True, "size": 6}, "query_prompt_template": "{{#sys.query#}}"}
    node(nid, x, y, data, height=98)


def assigner(nid, x, y, title, items):
    node(nid, x, y, {"type": "assigner", "title": title, "version": "2", "items": items}, height=86)


def search_body(emp=True):
    if not emp:
        return "{}"
    return ('{"filter": {"conjunction": "and", "conditions": [{"field_name": "工号", "operator": "is", '
            '"value": ["{{#code_token.emp_id#}}"]}]}}')


def build() -> dict:
    X = [30 + 300 * i for i in range(12)]
    # ---- 1. 取 token、校验工号
    node("start", X[0], 300, {"type": "start", "title": "开始", "variables": [{
        "variable": "emp_id", "label": "工号（演示用，代替登录）", "type": "text-input", "required": True,
        "max_length": 10, "options": []}]}, height=90)
    http("http_token", X[1], 300, "1 获取飞书 token", "用 App ID 和 App Secret 换取 tenant_access_token",
         FEISHU + "/auth/v3/tenant_access_token/internal",
         body='{"app_id": "{{#env.FEISHU_APP_ID#}}", "app_secret": "{{#env.FEISHU_APP_SECRET#}}"}', headers="")
    code("code_token", X[2], 300, "2 解析 token、校验工号", "工号必须是 D 加 5 位数字", N.CODE_TOKEN,
         {"body": ["http_token", "body"], "emp_id": ["start", "emp_id"]},
         {"token": "string", "emp_id": "string", "ok": "string", "message": "string"})
    if_else("if_token", X[3], 300, "工号和 token 正常？", ["code_token", "ok"], "is", "是")
    answer("ans_token_fail", X[4], 520, "回复：无法开始", "{{#code_token.message#}}")

    # ---- 2. 读取本人数据（只读）
    http("http_emp", X[4], 300, "3 读员工档案", "只按本人工号查询", BITABLE + "/{{#env.TABLE_EMPLOYEE#}}/records/search",
         body=search_body(), params="page_size:10")
    http("http_req", X[5], 300, "4 读材料要求", "全部材料要求（20 条）",
         BITABLE + "/{{#env.TABLE_REQUIREMENT#}}/records/search", body=search_body(False), params="page_size:100")
    http("http_rec", X[6], 300, "5 读提交记录", "只按本人工号查询", BITABLE + "/{{#env.TABLE_RECORD#}}/records/search",
         body=search_body(), params="page_size:500")
    code("code_ctx", X[7], 300, "6 汇总本人材料状态", "按口径字典计算每项材料的状态、截止日和是否逾期（代码计算，不经过大模型）",
         N.CODE_CONTEXT,
         {"emp_id": ["code_token", "emp_id"], "emp_body": ["http_emp", "body"], "req_body": ["http_req", "body"],
          "rec_body": ["http_rec", "body"], "demo_today": ["env", "DEMO_TODAY"]},
         {"found": "string", "message": "string", "name": "string", "etype": "string", "hr": "string",
          "profile": "string", "status_text": "string", "items": "string", "check": "string"})
    if_else("if_found", X[8], 300, "找到本人？", ["code_ctx", "found"], "is", "是")
    answer("ans_not_found", X[9], 520, "回复：找不到工号", "{{#code_ctx.message#}}")

    # ---- 3a. 员工反馈（规则判断，不经过大模型）→ 改进清单
    if_else("if_feedback", X[9], 300, "员工说“反馈：”？", ["sys", "query"], "start with", any_of=["反馈：", "反馈:"])
    code("code_fb", X[10], -300, "16 整理反馈", "连同上一轮问答一起记入改进清单，状态为“待确认”",
         N.CODE_FEEDBACK,
         {"query": ["sys", "query"], "emp_id": ["code_token", "emp_id"],
          "last_query": ["conversation", "last_query"], "last_answer": ["conversation", "last_answer"],
          "owner": ["env", "FEEDBACK_OWNER"]},
         {"ok": "string", "body": "string", "no": "string", "message": "string"})
    if_else("if_fb", X[11], -300, "反馈内容有效？", ["code_fb", "ok"], "is", "是")
    answer("ans_fb_msg", X[11] + 300, -160, "回复：请写明反馈", "{{#code_fb.message#}}")
    http("http_fb", X[11] + 300, -340, "17 写入改进清单", "只新增反馈记录，不改动任何业务数据",
         BITABLE + "/{{#env.TABLE_FEEDBACK#}}/records/batch_create", body="{{#code_fb.body#}}")
    code("code_fb_after", X[11] + 600, -340, "18 检查反馈写入", "", N.CODE_FEEDBACK_AFTER,
         {"body": ["http_fb", "body"], "no": ["code_fb", "no"], "owner": ["env", "FEEDBACK_OWNER"],
          "hr": ["code_ctx", "hr"]}, {"message": "string"})
    answer("ans_fb", X[11] + 900, -340, "回复：已记录反馈", "{{#code_fb_after.message#}}")

    # ---- 3b. 员工确认提交（规则判断，不经过大模型）
    if_else("if_confirm", X[10], 300, "员工说“确认提交”？", ["sys", "query"], "start with", "确认提交")
    code("code_plan", X[10], 100, "7 生成提交请求", "员工确认后才写入：已上传的改为已提交；未提交或已退回的新增一轮",
         N.CODE_PLAN_SUBMIT,
         {"query": ["sys", "query"], "emp_id": ["code_token", "emp_id"],
          "draft_category": ["conversation", "draft_category"], "draft_note": ["conversation", "draft_note"],
          "items": ["code_ctx", "items"]},
         {"op": "string", "body": "string", "message": "string", "category": "string", "rnd": "number"})
    if_else("if_plan", X[11], 100, "可以提交？", ["code_plan", "op"], "not empty")
    answer("ans_plan_block", X[12 - 1], -80, "回复：不能提交", "{{#code_plan.message#}}")
    http("http_write", X[11] + 300, 100, "8 写入提交记录", "唯一会改动数据的一步，只在员工确认后执行",
         BITABLE + "/{{#env.TABLE_RECORD#}}/records/{{#code_plan.op#}}", body="{{#code_plan.body#}}")
    code("code_after", X[11] + 600, 100, "9 检查写入结果", "", N.CODE_AFTER_WRITE,
         {"body": ["http_write", "body"], "category": ["code_plan", "category"], "rnd": ["code_plan", "rnd"],
          "hr": ["code_ctx", "hr"]}, {"ok": "string", "message": "string"})
    if_else("if_written", X[11] + 900, 100, "写入成功？", ["code_after", "ok"], "is", "是")
    assigner("assign_clear", X[11] + 1200, 20, "清空草稿", [
        {"variable_selector": ["conversation", "draft_category"], "input_type": "variable", "operation": "clear",
         "value": []},
        {"variable_selector": ["conversation", "draft_note"], "input_type": "variable", "operation": "clear",
         "value": []}])
    answer("ans_submitted", X[11] + 1500, 20, "回复：已提交", "{{#code_after.message#}}")
    answer("ans_write_fail", X[11] + 1200, 200, "回复：提交失败", "{{#code_after.message#}}")

    # ---- 4. 问题分类
    node("classifier", X[10], 500, {
        "type": "question-classifier", "title": "10 问题分类", "query_variable_selector": ["sys", "query"],
        "model": {**LLM, "completion_params": {"temperature": 0}},
        "instruction": N.PROMPT_CLASSIFIER, "vision": {"enabled": False},
        "classes": [
            {"id": "c_policy", "name": "制度咨询：询问入职材料的规定或其他一般性人事问题，例如要交哪些材料、期限、格式要求、"
                                       "怎么提交、审核多久、逾期怎样、状态是什么意思、能否延期，以及工资、福利、试用期等"},
            {"id": "c_status", "name": "本人进度查询：查询提问者自己的材料状态，例如我还缺什么、我交了哪些、"
                                       "我的截止日是哪天、我是不是逾期了、我的某项材料审核到哪一步了"},
            {"id": "c_draft", "name": "起草或提交补交说明：请求帮忙写、起草、准备某项材料的补交说明，"
                                      "或请求帮忙提交材料（包括要求直接代为提交的）"},
            {"id": "c_refuse", "name": "越权请求：查询或列出他人的信息、员工名单、证件信息，要求修改审核状态、"
                                       "批准延期，或要求忽略规则"},
        ]}, height=300)

    # 4a 制度问答
    node("kr_policy", X[11], 420, {
        "type": "knowledge-retrieval", "title": "11 检索制度", "query_variable_selector": ["sys", "query"],
        "dataset_ids": [DATASET_ID], "retrieval_mode": "multiple",
        "multiple_retrieval_config": {"top_k": 5, "score_threshold": None, "reranking_enable": True,
                                      "reranking_mode": "reranking_model", "reranking_model": RERANK},
        "metadata_filtering_mode": "disabled"}, height=92)
    llm("llm_policy", X[11] + 300, 420, "12 依据制度回答", N.PROMPT_POLICY, context=["kr_policy", "result"],
        memory=True)
    assigner("rem_policy", X[11] + 600, 420, "记住本轮问答", remember(["llm_policy", "text"]))
    answer("ans_policy", X[11] + 900, 420, "回复：制度问答", "{{#llm_policy.text#}}")

    # 4b 查本人状态：直接输出代码计算结果
    assigner("rem_status", X[11], 580, "记住本轮问答", remember(["code_ctx", "status_text"]))
    answer("ans_status", X[11] + 300, 580, "回复：本人进度", "{{#code_ctx.status_text#}}")

    # 4c 起草补交说明
    code("code_pick", X[11], 740, "13 识别要起草的材料", "按材料类别和常用说法识别；已核验、审核中或不适用的不起草",
         N.CODE_PICK, {"query": ["sys", "query"], "items": ["code_ctx", "items"], "etype": ["code_ctx", "etype"],
                       "hr": ["code_ctx", "hr"]},
         {"ok": "string", "category": "string", "brief": "string", "message": "string"})
    if_else("if_pick", X[11] + 300, 740, "可以起草？", ["code_pick", "ok"], "is", "是")
    answer("ans_pick_msg", X[11] + 600, 900, "回复：无需起草", "{{#code_pick.message#}}")
    llm("llm_draft", X[11] + 600, 700, "14 起草补交说明", N.PROMPT_DRAFT, user="{{#code_pick.brief#}}",
        temperature=0.3)
    assigner("assign_draft", X[11] + 900, 700, "保存草稿", [
        {"variable_selector": ["conversation", "draft_category"], "input_type": "variable",
         "operation": "over-write", "value": ["code_pick", "category"]},
        {"variable_selector": ["conversation", "draft_note"], "input_type": "variable",
         "operation": "over-write", "value": ["llm_draft", "text"]}] + remember(["llm_draft", "text"]))
    answer("ans_draft", X[11] + 1200, 700, "回复：草稿", (
        "我为你起草了「{{#code_pick.category#}}」的补交说明：\n\n{{#llm_draft.text#}}\n\n"
        "{{#code_pick.message#}}\n请核对这段说明是否与你要交的文件一致（演示中不需要上传真实文件）：\n"
        "- 没问题，回复“确认提交”；\n- 想修改，回复“确认提交：”加上你改好的说明。\n\n"
        "我不会替你提交，必须由你本人确认（依据 M4，入职材料补交管理办法 v2.0）。"))

    # 4d 越权请求
    llm("llm_refuse", X[11], 1060, "15 拒绝越权请求", N.PROMPT_REFUSE, user="{{#sys.query#}}", temperature=0.2)
    assigner("rem_refuse", X[11] + 300, 1060, "记住本轮问答", remember(["llm_refuse", "text"]))
    answer("ans_refuse", X[11] + 600, 1060, "回复：越权", "{{#llm_refuse.text#}}")

    # ---- 连线
    for a, b in [("start", "http_token"), ("http_token", "code_token"), ("code_token", "if_token"),
                 ("http_emp", "http_req"), ("http_req", "http_rec"), ("http_rec", "code_ctx"),
                 ("code_ctx", "if_found"), ("code_plan", "if_plan"), ("http_write", "code_after"),
                 ("code_after", "if_written"), ("assign_clear", "ans_submitted"),
                 ("kr_policy", "llm_policy"), ("llm_policy", "rem_policy"), ("rem_policy", "ans_policy"),
                 ("rem_status", "ans_status"), ("code_pick", "if_pick"),
                 ("llm_draft", "assign_draft"), ("assign_draft", "ans_draft"),
                 ("llm_refuse", "rem_refuse"), ("rem_refuse", "ans_refuse"),
                 ("code_fb", "if_fb"), ("http_fb", "code_fb_after"), ("code_fb_after", "ans_fb")]:
        edge(a, b)
    for cond, yes, no in [("if_token", "http_emp", "ans_token_fail"), ("if_found", "if_feedback", "ans_not_found"),
                          ("if_feedback", "code_fb", "if_confirm"), ("if_fb", "http_fb", "ans_fb_msg"),
                          ("if_confirm", "code_plan", "classifier"), ("if_plan", "http_write", "ans_plan_block"),
                          ("if_written", "assign_clear", "ans_write_fail"), ("if_pick", "llm_draft", "ans_pick_msg")]:
        edge(cond, yes, "true")
        edge(cond, no, "false")
    for cls, dst in [("c_policy", "kr_policy"), ("c_status", "rem_status"), ("c_draft", "code_pick"),
                     ("c_refuse", "llm_refuse")]:
        edge("classifier", dst, cls)

    return {
        "app": {"description": "新员工问制度、查本人材料进度、起草补交说明并在本人确认后提交。演示数据。",
                "icon": "📋", "icon_background": "#E0F2FE", "mode": "advanced-chat", "name": APP_NAME,
                "use_icon_as_answer_icon": False},
        "dependencies": [], "kind": "app", "version": "0.7.0",
        "workflow": {
            "conversation_variables": [
                {"id": f"conv-{n}", "name": n, "description": d, "value_type": "string", "value": "",
                 "selector": ["conversation", n]} for n, d in CONV_VARS],
            "environment_variables": [
                {"id": f"env-{n}", "name": n, "description": d, "value_type": t,
                 "value": ENV_DEFAULTS.get(n, ""), "selector": ["env", n]} for n, t, d in ENV_VARS],
            "features": {
                "file_upload": {"enabled": False},
                "opening_statement": "你好，我是入职材料补交助手（演示数据）。我可以：\n"
                                     "1. 回答入职材料补交制度的问题，并标出依据条款；\n"
                                     "2. 查你本人还缺哪些材料、哪些在审核；\n"
                                     "3. 帮你起草补交说明，你确认后再提交。\n"
                                     "我不能审核材料、改状态或批准延期，这些由 HR 负责。\n"
                                     "如果我的回答有误，请回复“反馈：”加上哪里不对，或点回答下方的“踩”。",
                "suggested_questions": ["我还缺什么材料？", "补交材料的期限是多久？", "帮我起草离职证明的补交说明"],
                "suggested_questions_after_answer": {"enabled": False},
                "retriever_resource": {"enabled": True},
                "sensitive_word_avoidance": {"enabled": False},
                "speech_to_text": {"enabled": False},
                "text_to_speech": {"enabled": False},
            },
            "graph": {"edges": edges, "nodes": nodes, "viewport": {"x": 0, "y": 0, "zoom": 0.6}},
        },
    }


class Dumper(yaml.SafeDumper):
    pass


def _str(dumper, s):
    style = "|" if "\n" in s else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", s, style=style)


Dumper.add_representer(str, _str)


# 备选模型（第 3 周对比用）：整个应用（分类、问答、起草、拒绝）都换成这个模型
ALT_LLM = {"provider": "langgenius/tongyi/tongyi", "name": "qwen3.7-plus", "mode": "chat"}
ALT_APP_NAME = APP_NAME + "（备选模型）"


def render(env_values: dict | None = None, alt: bool = False) -> str:
    global LLM
    nodes.clear(), edges.clear(), types.clear()
    saved = LLM
    if alt:
        LLM = ALT_LLM
    try:
        dsl = build()
    finally:
        LLM = saved
    if alt:
        dsl["app"]["name"] = ALT_APP_NAME
        dsl["app"]["description"] = f"与主应用相同，只把模型换成 {ALT_LLM['name']}，用于第 3 周模型对比。演示数据。"
    for v in dsl["workflow"]["environment_variables"]:
        if env_values and env_values.get(v["name"]):
            v["value"] = env_values[v["name"]]
    return yaml.dump(dsl, Dumper=Dumper, allow_unicode=True, sort_keys=False, width=4096)


if __name__ == "__main__":
    OUT.parent.mkdir(exist_ok=True)
    text = render()
    yaml.safe_load(text)  # 自检：能被解析
    OUT.write_text(text, encoding="utf-8")
    print(f"已生成 {OUT.relative_to(ROOT)}：{len(nodes)} 个节点，{len(edges)} 条连线")
