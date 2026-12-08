"""在 dify-api 容器内运行（由 dify_deploy.py 通过标准输入调用，不要直接运行）。

功能：
  import：导入或覆盖“入职材料补交助手”的草稿（与界面上“导入 DSL”相同的服务）。
  run：按“调试与预览”的方式运行若干段对话，输出每轮回答和经过的节点。

  dislikes：列出该应用所有被“踩”的回答（员工点踩或 HR 在日志中标注），供同步到改进清单。
  judge：用指定模型逐条评判（评测用），返回模型输出（去掉思考过程）。
  capture：运行对话时，额外返回指定节点的输出（如 code_ctx、classifier）。

标准输入是一个 JSON：
  {"yaml": ..., "app_name": ..., "conversations": [{"emp_id": ..., "turns": [...]}], "dislikes": true}
最后一行输出 RESULT_JSON:{"answers": [...], "dislikes": [...]}，供调用方解析。
"""

import json
import re
import sys
import time
import uuid

from app_factory import create_app

req = json.loads(sys.stdin.read())
_, app = create_app()

with app.app_context():
    from sqlalchemy import select, text
    from sqlalchemy.orm import Session

    from core.app.entities.app_invoke_entities import InvokeFrom
    from extensions.ext_application_services import application_services
    from extensions.ext_database import db
    from machinery.context import RequestContext
    from models.account import Account, TenantAccountJoin
    from models.model import App
    from services.app_generate_service import AppGenerateService
    from services.entities.dsl_entities import AppImportParams

    with Session(db.engine) as s:
        join = s.scalars(select(TenantAccountJoin).where(TenantAccountJoin.role == "owner")).first()
        tenant_id, account_id = join.tenant_id, join.account_id
        existing = s.scalars(select(App).where(App.tenant_id == tenant_id, App.name == req["app_name"])).first()
        app_id = existing.id if existing else None

    if req.get("yaml"):
        ctx = RequestContext(str(uuid.uuid4()), None, account_id, tenant_id)
        params = AppImportParams(mode="yaml-content", yaml_content=req["yaml"], app_id=app_id)
        result = application_services().apps.console.import_app(ctx, params)
        print(f"导入：{result.status}（{'覆盖已有应用' if app_id else '新建应用'}）app_id={result.app_id}")
        if result.error:
            print("  错误：", result.error)
            sys.exit(1)
        app_id = result.app_id

    if req.get("publish"):
        # 与 Dify 控制台“发布”按钮相同：把草稿发布为新版本，并让应用指向它
        from core.db.session_factory import session_factory
        from services.workflow_service import WorkflowService
        with session_factory.get_session_maker().begin() as ps:
            app_row = ps.get(App, app_id)
            account = ps.get(Account, account_id)
            wf = WorkflowService().publish_workflow(session=ps, app_model=app_row, account=account,
                                                    marked_name=req.get("publish_name", ""))
            app_row.workflow_id = wf.id
        print(f"已发布：版本 {wf.version}")

    answers, dislikes = [], []
    if req.get("dislikes"):
        with db.engine.connect() as c:
            for row in c.execute(text(
                    "select f.message_id, f.from_source, f.content, f.created_at, m.query, m.answer, m.inputs "
                    "from message_feedbacks f join messages m on m.id = f.message_id "
                    "where f.app_id = :a and f.rating = 'dislike' order by f.created_at"), {"a": app_id}):
                inputs = row.inputs if isinstance(row.inputs, dict) else json.loads(row.inputs or "{}")
                dislikes.append({"message_id": str(row.message_id), "from_source": row.from_source,
                                 "content": row.content or "", "created_at": row.created_at.isoformat(),
                                 "query": row.query, "answer": row.answer, "emp_id": inputs.get("emp_id", "")})

    for conv in req.get("conversations", []):
        conversation_id = None
        print(f"\n======== 工号 {conv['emp_id']} ========")
        for q in conv["turns"]:
            with Session(db.engine, expire_on_commit=False) as s:
                app_model = s.get(App, app_id)
                account = s.get(Account, account_id)
                account.set_tenant_id(tenant_id) if hasattr(account, "set_tenant_id") else None
                args = {"inputs": {"emp_id": conv["emp_id"]}, "query": q, "files": []}
                if conversation_id:
                    args["conversation_id"] = conversation_id
                t0 = time.time()
                try:
                    resp = AppGenerateService.generate(session=s, app_model=app_model, user=account, args=args,
                                                       invoke_from=InvokeFrom.DEBUGGER, streaming=False)
                except Exception as e:  # noqa: BLE001
                    print(f"\n【问】{q}\n【运行出错】{type(e).__name__}: {e}")
                    answers.append({"emp_id": conv["emp_id"], "query": q, "answer": "", "error": str(e)})
                    continue
                if not isinstance(resp, dict):
                    resp = dict(resp)
                conversation_id = resp.get("conversation_id") or conversation_id
                run_id = None
                if resp.get("message_id"):
                    with db.engine.connect() as c:
                        run_id = c.execute(text("select workflow_run_id from messages where id = :m"),
                                           {"m": resp["message_id"]}).scalar()
            elapsed = round(time.time() - t0, 1)
            path, captured = [], {}
            with db.engine.connect() as c:
                rows = c.execute(text(
                    "select node_id, title, status, error, outputs from workflow_node_executions "
                    "where workflow_run_id = :r order by index"), {"r": run_id}).fetchall() if run_id else []
                for node_id, title, status, error, outputs in rows:
                    path.append(title if status == "succeeded" else f"{title}[{status}: {error}]")
                    if node_id in req.get("capture", []):
                        try:
                            captured[node_id] = json.loads(outputs) if isinstance(outputs, str) else outputs
                        except Exception:  # noqa: BLE001
                            captured[node_id] = outputs
            print(f"\n【问】{q}\n【路径】{' → '.join(path)}\n【答】{resp.get('answer', resp)}")
            answers.append({"emp_id": conv["emp_id"], "query": q, "answer": resp.get("answer", ""),
                            "message_id": resp.get("message_id", ""), "path": path, "elapsed": elapsed,
                            "nodes": captured})

    judgments = []
    if req.get("judge"):
        from core.model_manager import ModelManager
        from core.plugin.impl.model_runtime_factory import create_plugin_provider_manager
        from graphon.model_runtime.entities.message_entities import SystemPromptMessage, UserPromptMessage
        from graphon.model_runtime.entities.model_entities import ModelType

        jd = req["judge"]
        mm = ModelManager(provider_manager=create_plugin_provider_manager(tenant_id=str(tenant_id),
                                                                          user_id=str(account_id)))
        mi = mm.get_model_instance(tenant_id=str(tenant_id), provider=jd["provider"], model_type=ModelType.LLM,
                                   model=jd["model"])
        for item in jd["items"]:
            out = ""
            for attempt in range(2):
                try:
                    r = mi.invoke_llm(prompt_messages=[SystemPromptMessage(content=item["system"]),
                                                       UserPromptMessage(content=item["user"])],
                                      model_parameters={"temperature": 0}, stream=False)
                    out = re.sub(r"<think>.*?</think>", "", str(r.message.content), flags=re.S).strip()
                    break
                except Exception as e:  # noqa: BLE001
                    out = f"ERROR: {e}"
            judgments.append({"id": item["id"], "output": out})
            print(f"评判 {item['id']} 完成")

    print("RESULT_JSON:" + json.dumps({"answers": answers, "dislikes": dislikes, "judgments": judgments},
                                      ensure_ascii=False))
