"""Platform controls exposed through the same workbench and identity boundary."""
import io
import json
from flask import g, jsonify, request, send_file
from src.core.errors import TaskError
from src.platform.registry import Registry
from src.platform.documents import Documents
from src.platform.runs import Runs
from src.platform.batches import Batches
from src.platform.reviews import Reviews
from src.platform.corrections import Corrections


def register(app, cfg, context, identity, session, acquire, llm_factory):
    runs = Runs(cfg, session, identity, acquire, llm_factory)

    @app.after_request
    def invalidate_changed_material(response):
        if response.status_code<300 and request.method in {'POST','PATCH','PUT','DELETE'} and request.path.startswith(('/api/platform/','/api/rules','/api/documents/')) and hasattr(g,'db'):
            from src.platform.context import invalidate_company
            body=request.form if request.path=='/api/documents/upload' else (request.get_json(silent=True) or {})
            company=body.get('company_id') or request.args.get('company_id','C001')
            with g.db._transaction():
                invalidate_company(g.db,company)
        return response

    @app.get('/api/platform')
    def platform_catalog():
        user, company, *_ = context()
        registry = Registry(g.db)
        return jsonify(agents=registry.list(company, 'agent'), capabilities=registry.list(company, 'capability'),
                       effectiveScope='新配置在下一轮生效；启停和权限在每次执行前重新校验；已有预览仍需确认。')

    @app.get('/api/reviews')
    def review_list():
        user, company, *_ = context()
        return jsonify(reviews=Reviews(g.db).list(user, company, request.args.get('status')))

    @app.post('/api/reviews')
    def review_create():
        user, company, *_ = context(write=True)
        body=request.get_json() or {}
        value=Reviews(g.db).create(user,company,body.get('kind','manual'),body.get('title','人工复核'),body.get('reason',''),body.get('source','user'),body.get('payload'),body.get('suggested_action',''))
        return jsonify(success=True,review=value),201

    @app.post('/api/reviews/<case_id>/<action>')
    def review_action(case_id, action):
        user, company, *_ = context(write=True)
        body=request.get_json() or {}
        return jsonify(success=True,review=Reviews(g.db).action(user,company,case_id,action,body.get('resolution','')))

    @app.post('/api/reviews/cross-validate')
    def review_cross_validate():
        user, company, *_ = context(write=True)
        body=request.get_json() or {}
        return jsonify(success=True,validation=Reviews(g.db).cross_validate(user,company,body.get('claims',[]),body.get('source','cross_validate')))

    @app.get('/api/corrections')
    def correction_list():
        user, company, *_ = context()
        return jsonify(corrections=Corrections(g.db).list(user, company))

    @app.post('/api/corrections')
    def correction_create():
        user, company, month, year, _ = context(write=True)
        body=request.get_json() or {}
        value=Corrections(g.db).create(user,company,body.get('invoice_id'),body.get('reason',''),body.get('month',month),body.get('year',year))
        return jsonify(success=True,correction=value),201

    @app.post('/api/corrections/<case_id>/<action>')
    def correction_action(case_id, action):
        user, company, *_ = context(write=True)
        body=request.get_json() or {}
        return jsonify(success=True,correction=Corrections(g.db).action(user,company,case_id,action,body.get('resolution','')))

    @app.post('/api/batches/preview')
    def batch_preview():
        user, company, month, year, _ = context(write=True)
        body=request.get_json()
        service=Batches(g.db)
        value=service.prepare(user,company,body.get('session_id',''),body.get('changes',[]),body.get('month',month),body.get('year',year),body.get('batch_id'),body.get('cancel_invoice_ids',[]))
        return jsonify(success=True,batch=value)

    @app.get('/api/batches')
    def batch_list():
        user, company, *_ = context()
        rows=g.db.conn.execute('SELECT document FROM batch_previews WHERE user_id=? AND company_id=? ORDER BY rowid DESC LIMIT 50',(user,company)).fetchall()
        return jsonify(batches=[json.loads(r[0]) for r in rows])

    @app.post('/api/batches/<identifier>/confirm')
    def batch_confirm(identifier):
        user, company, *_ = context(write=True)
        body=request.get_json()
        value=Batches(g.db).confirm(user,company,identifier,body.get('revision'),body.get('preview_hash'))
        return jsonify(success=True,batch=value)

    @app.post('/api/batches/<identifier>/cancel')
    def batch_cancel(identifier):
        user, company, *_ = context(write=True)
        value=Batches(g.db).cancel(user,company,identifier)
        return jsonify(success=True,batch=value)

    @app.post('/api/platform/<kind>')
    def platform_save(kind):
        user, company, *_ = context(write=True)
        body = request.get_json()
        result = Registry(g.db).save(user, company, kind, body.get('document'), body.get('expected_revision'))
        return jsonify(success=True, document=result), 201

    @app.patch('/api/platform/<kind>/<key>')
    def platform_toggle(kind, key):
        user, company, *_ = context(write=True)
        if kind not in {'agent','capability'}:
            raise TaskError('配置类型无效。')
        body = request.get_json()
        return jsonify(success=True, document=Registry(g.db).toggle(user, company, kind, key, body.get('enabled'), body.get('expected_revision')))

    @app.get('/api/platform/<kind>/<key>/history')
    def platform_history(kind, key):
        _, company, *_ = context()
        return jsonify(versions=Registry(g.db).history(company, kind, key))

    @app.get('/api/platform/audit')
    def platform_audit():
        user, company, *_ = context()
        rows = g.db.conn.execute('SELECT * FROM platform_audit WHERE company_id=? AND user_id=? ORDER BY id DESC LIMIT 100', (company,user)).fetchall()
        return jsonify(events=[dict(r) | {'details':json.loads(r['details'])} for r in rows])

    @app.get('/api/documents')
    def document_list():
        user, company, *_ = context()
        return jsonify(documents=Documents(g.db).list(user, company))

    @app.post('/api/documents/upload')
    def document_upload():
        user, company, *_ = context()
        file = request.files.get('file')
        if not file:
            raise TaskError('请选择Excel、CSV、Word或文字型PDF文件。')
        try:
            expected = int(request.form['expected_version']) if request.form.get('expected_version') else None
        except ValueError:
            raise TaskError('文件版本无效。')
        result = Documents(g.db).upload(user, company, file.filename, file.read(20*1024*1024+1),
            request.form.get('visibility','private'), request.form.get('document_id') or None, expected)
        return jsonify(success=True, document=result), 201

    @app.post('/api/documents/<identifier>/ocr')
    def document_ocr(identifier):
        user, company, *_ = context(write=True)
        return jsonify(success=True, ocr=Documents(g.db).run_ocr(user,company,identifier,request.get_json(silent=True) or {}))

    @app.get('/api/documents/<identifier>')
    def document_read(identifier):
        user, company, *_ = context()
        try:
            version = int(request.args['version']) if request.args.get('version') else None
            offset = int(request.args.get('offset',0))
        except ValueError:
            raise TaskError('原文分页或版本无效。')
        return jsonify(Documents(g.db).read(user,company,identifier,request.args.get('chunk_id'),version,offset))

    @app.get('/api/documents/<identifier>/download')
    def document_download(identifier):
        user, company, *_ = context()
        meta, _, content = Documents(g.db).get(user, company, identifier)
        return send_file(io.BytesIO(content), download_name=meta['name'], as_attachment=True)

    @app.get('/api/documents/<identifier>/schema')
    def document_schema(identifier):
        user, company, *_ = context()
        return jsonify(Documents(g.db).schema(user, company, identifier, request.args.get('table_id')))

    @app.patch('/api/documents/<identifier>')
    def document_toggle(identifier):
        user, company, *_ = context()
        body = request.get_json()
        return jsonify(success=True, document=Documents(g.db).toggle(user,company,identifier,body.get('enabled'),body.get('expected_version')))

    @app.get('/api/chat/sessions')
    def sessions():
        user, company, *_ = context()
        rows = g.db.conn.execute('''SELECT s.*,COALESCE(a.agent_id,'ledger') AS agent_id,
            (SELECT content FROM conversation_messages m WHERE m.session_id=s.session_id AND role='user' ORDER BY id LIMIT 1) AS title
            FROM sessions s LEFT JOIN session_agents a ON a.session_id=s.session_id
            WHERE user_id=? AND current_company=? ORDER BY s.last_active DESC LIMIT 50''', (user,company)).fetchall()
        return jsonify(sessions=[dict(r) for r in rows])

    @app.put('/api/chat/<sid>/configuration')
    def session_configuration(sid):
        scope = session(sid)
        body = request.get_json()
        agent = body.get('agent_id','ledger')
        policy = Registry(g.db).resolve(scope['user_id'],scope['current_company'],agent)
        attachments = body.get('attachments',[])
        if not isinstance(attachments,list) or len(attachments)>20:
            raise TaskError('至多关联20个文件。')
        for identifier in attachments:
            Documents(g.db).get(scope['user_id'],scope['current_company'],identifier)
        with g.db._transaction() as conn:
            conn.execute('INSERT INTO session_agents VALUES (?,?,?) ON CONFLICT(session_id) DO UPDATE SET agent_id=excluded.agent_id,attachments=excluded.attachments',
                         (sid,agent,json.dumps(attachments)))
        return jsonify(success=True, policy=policy)

    @app.post('/api/runs')
    def run_start():
        rid, replay = runs.start()
        return jsonify(success=True, runId=rid, replay=replay), 202

    @app.get('/api/runs')
    def run_list():
        user, company, *_ = context()
        rows=g.db.conn.execute('SELECT run_id,session_id,status,input,created_at,updated_at FROM durable_runs WHERE user_id=? AND company_id=? ORDER BY created_at DESC LIMIT 50',(user,company)).fetchall()
        return jsonify(runs=[dict(r) for r in rows])

    @app.get('/api/runs/<rid>')
    def run_detail(rid):
        row = runs.get(g.db,rid,identity())
        row['result'] = json.loads(row['result']) if row['result'] else None
        row['agent_snapshot'] = json.loads(row['agent_snapshot'])
        metrics=g.db.conn.execute('SELECT metrics,started_at,completed_at FROM run_metrics WHERE run_id=?',(rid,)).fetchone()
        row['metrics'] = json.loads(metrics['metrics'] or '{}') if metrics else {}
        if metrics:
            row['started_at'],row['completed_at']=metrics['started_at'],metrics['completed_at']
        return jsonify(run=row, events=runs.events(g.db,rid))

    @app.get('/api/runs/<rid>/events')
    def run_events(rid):
        try:
            after=int(request.args.get('after',request.headers.get('Last-Event-ID',0)))
        except ValueError:
            raise TaskError('事件游标无效。')
        return runs.stream(rid,after)

    return runs
