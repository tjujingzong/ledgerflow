"""Platform invariants: isolation, revisions, evidence, atomic writes and recovery."""
import asyncio
from contextlib import closing
from io import BytesIO
import json
import threading
import time
import pytest
from openpyxl import Workbook
from docx import Document
from src.config.settings import Config
from src.data.database import Database
from src.data.models import ConversationRole
from src.platform.registry import Registry
from src.platform.documents import Documents
from src.platform.batches import Batches
from src.platform.context import history
from src.platform.runs import Runs
from src.memory.memory_manager import MemoryManager
from src.core.errors import TaskError
from src.orchestration.conversation import ConversationWorkflow,validate_plan
import server


@pytest.fixture
def env(tmp_path):
    cfg=Config();cfg.database.path=str(tmp_path/'platform.db');cfg.model.api_key='test-key'
    app=server.create_app(cfg)
    with closing(Database(cfg)) as db:
        yield app.test_client(),cfg,db


def excel(rows):
    book=Workbook(); sheet=book.active; sheet.title='工资'
    for row in rows:sheet.append(row)
    data=BytesIO();book.save(data);return data.getvalue()


DATA=[['员工','部门','实发'],['张三','研发','1000.10'],['李四','研发','2000.20'],['王五','财务','2000.20']]
CTX={'user_id':'U001','company_id':'C001','month':9,'year':2026}


def test_batch_retention_is_bound_to_the_exact_preview_slot(env):
    _, cfg, db = env
    flow = ConversationWorkflow(db, MemoryManager(db, cfg), 'U001', 'C001', 's', 'retain', 9, 2026)
    progress = {'batchId': 'preview', 'batchChanges': [
        {'invoiceId': 'F003', 'field': 'purpose', 'after': '项目研发办公'},
        {'invoiceId': 'F004', 'field': 'purpose', 'after': '其他原值'},
    ]}
    plan = {'intent': 'batch_change', 'goal': '局部更正', 'changes': [
        {'invoice_id': 'F002', 'field': 'purpose', 'value': '客户服务办公'},
        {'invoice_id': 'F003', 'field': 'purpose', 'value': '项目研发办公'},
    ], 'cancel_invoice_ids': ['F004']}
    message = '只把 F002 用途更正为“客户服务办公”，取消本批 F004 的修改，F003 保留原来预览内容。'
    assert validate_plan(plan, flow.tasks.tools, message, progress)['changes'][1]['value'] == '项目研发办公'
    invalid = json.loads(json.dumps(plan))
    invalid['changes'][1]['value'] = '其他原值'
    with pytest.raises(ValueError, match='逐字来自当前用户'):
        validate_plan(invalid, flow.tasks.tools, message, progress)
    invalid['changes'][1].update(value='项目研发办公', field='remark')
    with pytest.raises(ValueError, match='逐字来自当前用户'):
        validate_plan(invalid, flow.tasks.tools, message, progress)


def test_file_versions_dedup_acl_and_exact_calculation(env):
    client,_,db=env; docs=Documents(db)
    meta=docs.upload('U001','C001','工资.xlsx',excel(DATA))
    assert docs.upload('U001','C001','工资.xlsx',excel(DATA))['deduplicated']
    total=docs.analyze('U001','C001',meta['id'],operation='sum',value_column='实发')
    assert total['value']=='5000.50' and total['sourceRows']==[2,3,4]
    maximum=docs.analyze('U001','C001',meta['id'],operation='max',value_column='实发')
    assert maximum['value']=='2000.20' and len(maximum['rows'])==2
    grouped=docs.analyze('U001','C001',meta['id'],operation='group',value_column='实发',group_by=['部门'],sort_by='sum')
    assert grouped['rows'][0]['sum']=='3000.30'
    with pytest.raises(TaskError):docs.get('U002','C001',meta['id'])
    with pytest.raises(TaskError):docs.get('U001','C002',meta['id'])
    with pytest.raises(TaskError):docs.upload('U001','C001','工资.xlsx',excel(DATA+[['赵六','研发',10]]))
    updated=docs.upload('U001','C001','工资.xlsx',excel(DATA+[['赵六','研发',10]]),document_id=meta['id'],expected=1)
    assert updated['version']==2
    assert docs.get('U001','C001',meta['id'],1)[0]['historical']
    docs.toggle('U001','C001',meta['id'],False,2)
    assert not docs.search('U001','C001','工资')['results']
    with pytest.raises(TaskError):docs.read('U001','C001',meta['id'],version=1)


def test_formula_without_cache_not_silently_zero(env):
    _,_,db=env;docs=Documents(db)
    meta=docs.upload('U001','C001','公式.xlsx',excel([['员工','金额'],['甲','=1+2']]))
    assert meta['warnings']
    with pytest.raises(TaskError):docs.analyze('U001','C001',meta['id'],operation='sum',value_column='金额')


def test_word_and_pdf_provenance_and_alias_retrieval(env):
    _,_,db=env;docs=Documents(db)
    doc=Document();doc.add_paragraph('薪资发放由财务复核。2026年9月报销截止日为20日。');b=BytesIO();doc.save(b)
    meta=docs.upload('U001','C001','说明.docx',b.getvalue())
    for query in ['工资发放','薪酬复核']:
        hit=docs.search('U001','C001',query)['results'][0]
        assert hit['documentId']==meta['id'] and hit['locator']['paragraph']==1
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
    writer=PdfWriter();page=writer.add_blank_page(width=600,height=800)
    font=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
    page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):font})})
    stream=DecodedStreamObject();stream.set_data(b'BT /F1 12 Tf 72 720 Td (Payroll deadline: September 20, 2026) Tj ET')
    page[NameObject('/Contents')]=writer._add_object(stream)
    b=BytesIO();writer.write(b)
    pdf=docs.upload('U001','C001','note.pdf',b.getvalue())
    assert docs.search('U001','C001','deadline',[pdf['id']])['results'][0]['locator']['page']==1


def test_cross_file_join_rejects_duplicates_and_returns_both_rows(env):
    _,_,db=env;docs=Documents(db)
    left=docs.upload('U001','C001','工资.xlsx',excel(DATA))
    right=docs.upload('U001','C001','回单.xlsx',excel([DATA[0],DATA[1],['李四','研发','1990.20'],['赵六','行政','10']]))
    result=docs.compare('U001','C001',left['id'],right['id'],['员工'],'实发')
    assert result['counts']=={'equal':1,'different':1,'only_left':1,'only_right':1}
    mismatch=next(r for r in result['differences'] if r['status']=='different')
    assert mismatch['delta']=='-10.00' and mismatch['leftRow']==mismatch['rightRow']==3
    duplicate=docs.upload('U001','C001','重复.xlsx',excel([DATA[0],DATA[1],DATA[1]]))
    with pytest.raises(TaskError):docs.compare('U001','C001',left['id'],duplicate['id'],['员工'],'实发')


def test_registry_revocation_and_delegate_ceiling(env):
    _,_,db=env;r=Registry(db)
    policy=r.resolve('U001','C001')
    child=r.delegate('U001','C001',policy,'analyst')
    assert 'invoice_change' not in child['tools'] and 'analyze_document' in child['tools']
    with pytest.raises(TaskError):r.assert_tool('U001','C001',child,'invoice_change')
    r.toggle('U001','C001','capability','analyze_document',False,1)
    with pytest.raises(TaskError):r.assert_tool('U001','C001',policy,'analyze_document')
    assert 'analyze_document' not in r.resolve('U001','C001','analyst')['tools']
    with pytest.raises(TaskError):r.toggle('U002','C001','capability','analyze_finance',False,1)
    original=r.get('C001','agent','analyst')
    doc={k:v for k,v in original.items() if k not in {'revision','currentRevision','createdAt','enabled'}}
    doc['prompt']='仅处理薪资复核'
    assert r.save('U001','C001','agent',doc,1)['revision']==2
    with pytest.raises(TaskError):r.save('U001','C001','agent',doc,1)
    assert r.get('C001','agent','analyst',1)['prompt']!=doc['prompt']


def test_batch_local_correction_cancel_atomic_commit_and_replay(env):
    _,_,db=env;b=Batches(db)
    changes=[{'invoice_id':'F002','field':'purpose','value':'客户现场办公'}, {'invoice_id':'F003','field':'purpose','value':'项目研发办公'}, {'invoice_id':'F004','field':'remark','value':'保留凭据'}]
    original=db.get_invoice('C001','F002').purpose
    p=b.prepare('U001','C001','s1',changes,9,2026)
    assert db.get_invoice('C001','F002').purpose==original
    q=b.prepare('U001','C001','s1',[{'invoice_id':'F002','field':'purpose','value':'修订为客户服务'}],9,2026,p['id'],['F004'])
    assert len(q['changes'])==2 and next(r for r in q['changes'] if r['invoiceId']=='F003')['after']=='项目研发办公'
    with pytest.raises(TaskError):b.confirm('U001','C001',p['id'],p['revision'],p['previewHash'])
    saved=b.confirm('U001','C001',q['id'],q['revision'],q['previewHash'])
    assert saved['verified'] and saved['status']=='completed'
    assert b.confirm('U001','C001',q['id'],q['revision'],q['previewHash'])['evidenceHash']==saved['evidenceHash']
    assert db.get_invoice('C001','F003').purpose=='项目研发办公'
    assert db.get_invoice('C001','F004').remark!='保留凭据'


def test_batch_stale_record_rolls_back_every_item(env):
    _,_,db=env;b=Batches(db)
    p=b.prepare('U001','C001','s',[{'invoice_id':i,'field':'remark','value':'批量核验'} for i in ['F002','F003']],9,2026)
    before=db.get_invoice('C001','F002').remark
    with db._transaction() as conn:conn.execute("UPDATE invoices SET remark='他人更新' WHERE company_id='C001' AND invoice_id='F003'")
    with pytest.raises(TaskError):b.confirm('U001','C001',p['id'],p['revision'],p['previewHash'])
    assert db.get_invoice('C001','F002').remark==before


def test_memory_conflict_expiry_and_historical_prompt_invalidation(env):
    client,cfg,db=env;m=MemoryManager(db,cfg)
    sid=client.post('/api/chat/start',json=CTX).json['sessionId']
    m.add_short_term_message(sid,ConversationRole.USER,'长期偏好：使用旧称呼')
    mid=m.save_long_term_memory('U001','使用旧称呼','preference','C001',topic='称呼')
    assert m.save_long_term_memory('U001','使用新称呼','preference','C001',topic='称呼')==mid
    assert history(db,sid)[0]==[]
    assert m.retrieve_memories('U001','C001')[0].content=='使用新称呼'
    assert not m.retrieve_memories('U002','C001') and not m.retrieve_memories('U001','C002')
    m.add_short_term_message(sid,ConversationRole.ASSISTANT,'使用新称呼')
    m.delete_memory(mid,'U001')
    assert history(db,sid)[0]==[] and db.conn.execute('SELECT content FROM memories WHERE memory_id=?',(mid,)).fetchone()[0]==''
    mid=m.save_long_term_memory('U001','明日过期','context','C001',ttl_days=1)
    with db._transaction() as conn:conn.execute("UPDATE memories SET expires_at='2000-01-01' WHERE memory_id=?",(mid,))
    assert not m.retrieve_memories('U001','C001')


def test_file_query_does_not_invent_period_and_readonly_agent_cannot_write(env):
    _,cfg,db=env; m=MemoryManager(db,cfg)
    d=Documents(db).upload('U001','C001','工资.xlsx',excel(DATA))
    policy=Registry(db).resolve('U001','C001','analyst')
    flow=ConversationWorkflow(db,m,'U001','C001','s','r',None,None,policy)
    p={'intent':'query','goal':'工资汇总','queries':[{'name':'analyze_document','arguments':{'document_id':d['id'],'operation':'sum','value_column':'实发'}}]}
    validate_plan(p,flow.tasks.tools,'汇总工资',flow.progress)
    assert flow.apply(p,'汇总工资')['status']=='completed'
    with pytest.raises(TaskError):flow.apply({'intent':'change','goal':'修改','invoice_id':'F002','field':'purpose','value':'办公'},'修改')


def test_cross_file_plan_accepts_null_optional_defaults_and_keeps_exact_differences(env):
    _,cfg,db=env;docs=Documents(db)
    left=docs.upload('U001','C001','工资.xlsx',excel(DATA))
    right=docs.upload('U001','C001','回单.xlsx',excel([
        ['员工','部门','实发'],['张三','研发','1000.10'],['李四','研发','1990.20'],['赵六','财务','10.00']]))
    arguments={'left_id':left['id'],'right_id':right['id'],'key_columns':['员工'],
        'value_column':'实发','left_table':'工资','right_table':'工资','limit':None,'tolerance':None}
    flow=ConversationWorkflow(db,MemoryManager(db,cfg),'U001','C001','s','null-comparison',None,None)
    plan={'intent':'query','goal':'核对工资与回单差额','queries':[{'name':'compare_documents','arguments':arguments}]}
    validate_plan(plan,flow.tasks.tools,'核对工资与回单差额')
    assert flow.apply(plan,'核对工资与回单差额')['status']=='completed'
    assert len(flow.actions)==1 and not flow.actions[0]['error']
    result=flow.actions[0]['data']
    assert result['tolerance']=='0.00'
    assert result['counts']=={'equal':1,'different':1,'only_left':1,'only_right':1}
    assert next(row for row in result['differences'] if row['key']['员工']=='李四')['delta']=='-10.00'
    assert docs.get('U001','C001',left['id'])[0]['version']==1


@pytest.mark.parametrize('tool,arguments,expected',[
    ('search_documents',{'query':'工资','document_ids':None,'limit':None},'results'),
    ('read_document',{'chunk_id':None,'version':None,'offset':None,'limit':None},'chunks'),
    ('analyze_document',{'operation':'sum','value_column':'实发','order':None,'limit':None,'include_summary_rows':None},'value'),
    ('analyze_finance',{'dataset':'bank','operation':'summary','bank_direction':'expense',
                        'filters':None,'order':None,'limit':None,'include_ties':None},'summary'),
])
def test_read_tools_normalize_optional_nulls_in_plan_and_direct_execution(env,tool,arguments,expected):
    _,cfg,db=env
    meta=Documents(db).upload('U001','C001','工资.xlsx',excel(DATA))
    if tool in {'read_document','analyze_document'}:arguments={**arguments,'document_id':meta['id']}
    flow=ConversationWorkflow(db,MemoryManager(db,cfg),'U001','C001','s','null-'+tool,9,2026)
    plan={'intent':'query','goal':'查询','queries':[{'name':tool,'arguments':dict(arguments)}]}
    validate_plan(plan,flow.tasks.tools,'查询')
    assert all(value is not None for value in plan['queries'][0]['arguments'].values())
    result=flow.read(tool,arguments)
    assert expected in result
    if tool=='analyze_document':assert result['value']=='5000.50'


def test_optional_null_normalization_preserves_required_invalid_and_nested_values(env):
    from src.platform.tool_definitions import normalize_read_arguments
    original={'left_id':'left','right_id':'right','key_columns':['员工'],'value_column':None,
              'limit':False,'tolerance':'-0.01','unknown':None}
    assert normalize_read_arguments('compare_documents',original)==original
    query={'document_id':'doc','filters':[{'field':'实发','op':'empty','value':None}],
           'include_summary_rows':False,'limit':0}
    assert normalize_read_arguments('analyze_document',query)==query
    _,cfg,db=env
    meta=Documents(db).upload('U001','C001','工资.xlsx',excel(DATA))
    flow=ConversationWorkflow(db,MemoryManager(db,cfg),'U001','C001','s','invalid-limit',9,2026)
    with pytest.raises(TaskError):
        flow.read('analyze_document',{'document_id':meta['id'],'limit':0})


def test_conversation_label_cannot_discard_model_selected_document_evidence(env):
    _,cfg,db=env
    document=Document();document.add_paragraph('2026年9月报销申请必须于9月20日前提交，财务于25日复核。')
    content=BytesIO();document.save(content)
    meta=Documents(db).upload('U001','C001','报销操作说明.docx',content.getvalue())
    flow=ConversationWorkflow(db,MemoryManager(db,cfg),'U001','C001','s','source-read',9,2026)
    plan={'intent':'conversation','goal':'查询报销最晚提交日期及来源位置','queries':[
        {'name':'search_documents','arguments':{'query':'9月报销申请最晚提交日期','document_ids':[meta['id']]}}]}
    validate_plan(plan,flow.tasks.tools,'报销申请最晚哪天提交？')
    assert plan['intent']=='query'
    assert flow.apply(plan,'报销申请最晚哪天提交？')['status']=='completed'
    source=flow.actions[0]['data']['results'][0]
    assert '9月20日前提交' in source['text'] and source['locator']['paragraph']==1
    assert source['documentId']==meta['id']
    conversation={'intent':'conversation','goal':'问候','queries':[]}
    assert validate_plan(conversation,flow.tasks.tools,'你好')['intent']=='conversation'
    change={'intent':'change','goal':'补充用途','queries':plan['queries']}
    assert validate_plan(change,flow.tasks.tools,'补充用途')['intent']=='change' and change['queries']==[]


def test_durable_request_replay_and_reconnect_do_not_repeat_calls(env,monkeypatch):
    client,cfg,db=env
    calls=[]
    class Stub:
        def __init__(self,*args):pass
        async def process_stream(self,*args):
            calls.append(1)
            yield {'type':'status','stage':'plan','label':'开始'}
            await asyncio.sleep(.1)
            yield {'type':'delta','text':'结果'}
            yield {'type':'done','success':True,'reply':'结果'}
    import src.core.agent_loop
    monkeypatch.setattr(src.core.agent_loop,'CoreAgent',Stub)
    sid=client.post('/api/chat/start',json=CTX).json['sessionId']
    payload={'session_id':sid,'message':'查询','request_key':'durable_replay_test'}
    response=client.post('/api/runs',json=payload)
    assert response.status_code==202,response.json
    rid=response.json['runId']
    assert client.post('/api/runs',json=payload).json['replay']
    assert client.post('/api/runs',json={**payload,'message':'其他内容'}).status_code==409
    stream=client.get('/api/runs/'+rid+'/events',buffered=False);stream.close()
    time.sleep(.25)
    detail=client.get('/api/runs/'+rid).json
    assert detail['run']['status']=='completed' and len(calls)==1
    assert '结果' in client.get('/api/runs/'+rid+'/events?after=2').data.decode()
    assert client.get('/api/runs/'+rid+'?user_id=U002').status_code==404


def test_restart_marks_interrupted_and_does_not_confirm_preview(env):
    client,cfg,db=env
    sid=client.post('/api/chat/start',json=CTX).json['sessionId']
    p=Batches(db).prepare('U001','C001',sid,[{'invoice_id':'F002','field':'remark','value':'等待确认'}],9,2026)
    with db._transaction() as conn:
        conn.execute("INSERT INTO durable_runs VALUES ('run_crash',?,'U001','C001','crash-key','h','running','输入',NULL,'{}','now','now')",(sid,))
    Runs.recover(db)
    assert db.conn.execute("SELECT status FROM durable_runs WHERE run_id='run_crash'").fetchone()[0]=='interrupted'
    assert Batches(db).get('U001','C001',p['id'])['status']=='waiting_confirmation'
    assert db.get_invoice('C001','F002').remark!='等待确认'


def test_title_summary_row_and_pdf_grid_are_calculated_with_sources(env):
    _,_,db=env;docs=Documents(db)
    meta=docs.upload('U001','C001','含标题合计.xlsx',excel([['2026年9月工资明细'],['员工','实发'],['甲','100.10'],['乙','200.20'],['合计','300.30']]))
    total=docs.analyze('U001','C001',meta['id'],operation='sum',value_column='实发')
    assert total['value']=='300.30' and total['sourceRows']==[3,4] and total['excludedSummaryRows']==[5]
    assert docs.analyze('U001','C001',meta['id'],operation='sum',value_column='实发',include_summary_rows=True)['value']=='600.60'
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject,NameObject,DecodedStreamObject
    w=PdfWriter();page=w.add_blank_page(width=600,height=800)
    font=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
    page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):font})})
    commands=['0.5 w']
    for x in [50,200,350]:commands.append(f'{x} 600 m {x} 720 l S')
    for y in [600,640,680,720]:commands.append(f'50 {y} m 350 {y} l S')
    for x,y,text in [(60,700,'Employee'),(210,700,'Amount'),(60,660,'A'),(210,660,'100.10'),(60,620,'B'),(210,620,'200.20')]:commands.append(f'BT /F1 12 Tf {x} {y} Td ({text}) Tj ET')
    stream=DecodedStreamObject();stream.set_data('\n'.join(commands).encode());page[NameObject('/Contents')]=w._add_object(stream)
    b=BytesIO();w.write(b)
    pdf=docs.upload('U001','C001','网格.pdf',b.getvalue())
    assert len(pdf['tables'])==1
    value=docs.analyze('U001','C001',pdf['id'],operation='sum',value_column='Amount')
    assert value['value']=='300.30' and value['source']['page']==1


def test_custom_knowledge_updates_and_disabled_content_cannot_reenter_prompt(env):
    client,cfg,db=env;r=Registry(db);m=MemoryManager(db,cfg)
    doc={'id':'expense_policy','name':'报销日历','type':'knowledge','description':'报销截止','instructions':'报销申请20日前提交','tools':[],'tags':['报销']}
    r.save('U001','C001','capability',doc,0)
    ledger=configuration_doc(r.get('C001','agent','ledger'));ledger['capabilities'].append('expense_policy');r.save('U001','C001','agent',ledger,1)
    flow=ConversationWorkflow(db,m,'U001','C001','s','run',9,2026,r.resolve('U001','C001'))
    first=flow.read('search_knowledge',{'query':'报销截止'})
    assert first['sources'][0]['content']=='报销申请20日前提交'
    doc['instructions']='报销申请18日前提交';r.save('U001','C001','capability',doc,1)
    flow=ConversationWorkflow(db,m,'U001','C001','s','run2',9,2026,r.resolve('U001','C001'))
    assert flow.read('search_knowledge',{'query':'报销截止'})['sources'][0]['content']=='报销申请18日前提交'
    r.toggle('U001','C001','capability','expense_policy',False,2)
    flow=ConversationWorkflow(db,m,'U001','C001','s','run3',9,2026,r.resolve('U001','C001'))
    assert not any(s['id']=='expense_policy' for s in flow.read('search_knowledge',{'query':'报销截止'})['sources'])


def configuration_doc(item):
    return {k:v for k,v in item.items() if k not in {'revision','currentRevision','enabled','createdAt'}}


def test_batch_preview_authority_version_is_rechecked_before_any_write(env):
    _,_,db=env;r=Registry(db);b=Batches(db)
    value=b.prepare('U001','C001','s',[{'invoice_id':'F002','field':'remark','value':'版本绑定'}],9,2026,policy=r.resolve('U001','C001'))
    doc=configuration_doc(r.get('C001','capability','purpose_completion'));doc['instructions']='调整为新的复核流程';r.save('U001','C001','capability',doc,1)
    with pytest.raises(TaskError):b.confirm('U001','C001',value['id'],value['revision'],value['previewHash'])
    assert db.get_invoice('C001','F002').remark!='版本绑定'


def test_multipart_identity_does_not_inherit_default_u001(env):
    client,_,db=env
    content=excel(DATA)
    result=client.post('/api/documents/upload',data={'file':(BytesIO(content),'只读用户资料.xlsx'),'user_id':'U002','company_id':'C001','visibility':'private'})
    assert result.status_code==201 and result.json['document']['ownerId']=='U002'
    denied=client.post('/api/documents/upload',data={'file':(BytesIO(content),'越权共享.xlsx'),'user_id':'U002','company_id':'C001','visibility':'company'})
    assert denied.status_code==403
    assert client.get('/api/documents',query_string={'user_id':'U001','company_id':'C001'}).json['documents']==[]


def test_incomplete_batch_preserves_all_slots_and_partial_cancellation(env):
    _,cfg,db=env;m=MemoryManager(db,cfg);policy=Registry(db).resolve('U001','C001')
    def flow(r):return ConversationWorkflow(db,m,'U001','C001','s',r,9,2026,policy)
    first=flow('r1').apply({'intent':'batch_change','goal':'两张补录','changes':[
        {'invoice_id':'F002','field':'purpose','value':'明确内容甲'},
        {'invoice_id':'F003','field':'purpose','value':None}]},'两张补录')
    assert first['status']=='waiting_input' and len(first['progress']['requestedChanges'])==2
    second=flow('r2').apply({'intent':'batch_change','goal':'补充第二张','changes':[
        {'invoice_id':'F003','field':'purpose','value':'明确内容乙'}]},'补充内容')
    assert len(second['batch']['changes'])==2
    cancelled=flow('r3').apply({'intent':'cancel','goal':'只取消F002','cancel_invoice_ids':['F002']},'只取消F002')
    assert cancelled['status']=='waiting_confirmation' and len(cancelled['batch']['changes'])==1
    assert cancelled['batch']['changes'][0]['invoiceId']=='F003'
    assert db.get_invoice('C001','F002').purpose!='明确内容甲'


def test_confirmation_ignores_historical_cancel_fields_but_requires_current_quote(env):
    _,_,db=env
    from src.tools.finance_tools import FinanceTools
    from src.knowledge.knowledge_base import KnowledgeBase
    tools=FinanceTools(db,KnowledgeBase(db))
    progress={'batchId':'b','batchChanges':[{'invoiceId':'F002','field':'purpose','after':'新内容'}],
        'constraints':['先预览，不保存']}
    p={'intent':'confirm','goal':'确认整批','authorization_quote':'确认保存刚才展示的整个批次。',
        'changes':[{'invoice_id':'F002','field':'purpose','value':'新内容'}],
        'cancel_invoice_ids':['F004'],'constraints':['先预览，不保存']}
    result=validate_plan(p,tools,'确认保存刚才展示的整个批次。',progress)
    assert result['changes']==[] and result['cancel_invoice_ids']==[]
    with pytest.raises(ValueError):validate_plan({**p,'authorization_quote':'上次确认'},tools,'确认保存刚才展示的整个批次。',progress)


def test_resume_reconciles_commit_even_when_progress_was_not_saved(env):
    _,cfg,db=env;m=MemoryManager(db,cfg);policy=Registry(db).resolve('U001','C001')
    flow=ConversationWorkflow(db,m,'U001','C001','s','r1',9,2026,policy)
    prepared=flow.apply({'intent':'batch_change','goal':'批量保存','changes':[
        {'invoice_id':'F002','field':'remark','value':'断线保存凭据'}]},'预览')
    b=prepared['batch']
    Batches(db).confirm('U001','C001',b['id'],b['revision'],b['previewHash'])
    # Simulate process loss after the atomic ledger commit, before the checkpoint update.
    resumed=ConversationWorkflow(db,m,'U001','C001','s2','r2',9,2026,policy).apply({'intent':'resume','goal':'恢复实际状态'},'继续')
    assert resumed['batch']['verified'] and resumed['verifiedWrites']==[b['id']]
    assert not m.task('U001','C001').get('batchId')
    commits=db.conn.execute("SELECT count(*) FROM platform_audit WHERE action='batch_commit'").fetchone()[0]
    assert commits==1
