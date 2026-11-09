"""Safety and recovery invariants independent of provider wording."""
import json
import sqlite3
import pytest
from src.config.settings import Config
from src.data.database import Database
from src.data.importer import DataImporter
from src.knowledge.knowledge_base import KnowledgeBase
from src.memory.memory_manager import MemoryManager
from src.orchestration.conversation import ConversationWorkflow
from src.orchestration.task_service import TaskError
from src.core.context import fit_input,encoded


@pytest.fixture
def env(tmp_path):
    cfg=Config();cfg.database.path=str(tmp_path/'workflow.db')
    db=Database(cfg)
    DataImporter(db).import_from_excel(cfg.assets_dir/'02_示例数据.xlsx')
    KnowledgeBase(db).bootstrap()
    memory=MemoryManager(db,cfg)
    yield db,memory,cfg
    db.close()


def turn(env,intent,session='one',message='',user='U001',**slots):
    import uuid
    db,memory,_=env
    workflow=ConversationWorkflow(db,memory,user,'C001',session,uuid.uuid4().hex,9,2026)
    plan={'intent':intent,'goal':'补齐用途','queries':[],**slots}
    return workflow.apply(plan,message)


def preview(env,**slots):
    return turn(env,'change',invoice_id='F009',field='purpose',value=slots.pop('value','岗位培训'),**slots)


def test_cross_session_requires_presented_preview_and_grounded_consent(env):
    first=preview(env)
    assert not env[0].get_invoice('C001','F009').purpose
    rejected=turn(env,'confirm',authorization_quote='确认',message='继续')
    assert rejected['status']=='failed'
    restored=turn(env,'confirm',session='two',authorization_quote='确认',message='确认')
    assert restored['status']=='waiting_confirmation'
    assert not env[0].get_invoice('C001','F009').purpose
    saved=turn(env,'confirm',session='two',authorization_quote='确认',message='确认')
    assert saved['verifiedWrites']==[first['progress']['taskId']]
    assert env[0].get_invoice('C001','F009').purpose=='岗位培训'
    replay=turn(env,'confirm',session='two',authorization_quote='确认',message='确认')
    assert replay['alreadyCompleted']


def test_correction_invalidates_old_preview_and_only_one_active(env):
    a=preview(env);b=preview(env,value='九月培训')
    rows=env[0].conn.execute("SELECT document FROM business_tasks WHERE kind='purpose'").fetchall()
    statuses=[json.loads(r[0])['status'] for r in rows]
    assert statuses.count('waiting_confirmation')==1 and 'superseded' in statuses
    assert b['preview']['change']['after']=='九月培训'
    assert env[0].conn.execute("SELECT count(*) FROM memories WHERE memory_type='task_state' AND is_deleted=0").fetchone()[0]==1


def test_incomplete_correction_retires_previous_authorization(env):
    preview(env)
    missing=turn(env,'change',invoice_id='F009',field='purpose',value=None)
    assert missing['status']=='waiting_input' and not missing['progress'].get('taskId')
    confirmed=turn(env,'confirm',authorization_quote='确认',message='确认')
    assert confirmed['status']=='failed'
    assert not env[0].get_invoice('C001','F009').purpose


def test_restart_recovers_progress_priority_and_memory_scope(env):
    turn(env,'review',priority_invoice_id='F009')
    db,memory,cfg=env
    restarted=Database(cfg)
    try:
        restored=MemoryManager(restarted,cfg)
        assert restored.task('U001','C001')['priorityInvoiceId']=='F009'
        assert restored.task('U001','C002') is None
        assert restored.task('U002','C001') is None
    finally:restarted.close()


def test_stale_preview_is_rebuilt_without_committing(env):
    prepared=preview(env)
    env[0].update_invoice_purpose('C001','F009','并发输入')
    failed=turn(env,'confirm',authorization_quote='确认',message='确认')
    assert failed['status']=='failed' and '失效' in failed['errors'][0]
    resumed=turn(env,'resume')
    assert resumed['preview']['change']['before']=='并发输入'
    assert resumed['status']=='waiting_confirmation'
    assert env[0].get_invoice('C001','F009').purpose=='并发输入'


def test_transaction_failure_rolls_back_and_can_retry(env):
    preview(env)
    db=env[0]
    db.conn.execute("CREATE TRIGGER reject_save BEFORE UPDATE ON invoices BEGIN SELECT RAISE(ABORT,'injected failure'); END")
    db.conn.commit()
    failed=turn(env,'confirm',authorization_quote='确认',message='确认')
    assert failed['status']=='failed' and '回滚' in failed['errors'][0]
    assert not db.get_invoice('C001','F009').purpose
    db.conn.execute('DROP TRIGGER reject_save');db.conn.commit()
    assert turn(env,'confirm',authorization_quote='确认',message='确认')['verifiedWrites']


def test_memory_correction_delete_isolated_and_no_task_edit(env):
    first=turn(env,'remember',memory_content='先编号后金额',memory_type='preference')
    mid=first['savedMemories'][0]
    assert turn(env,'correct_memory',memory_id=mid,memory_content='先金额后编号')['status']=='completed'
    assert env[1].retrieve_memories('U001','C001')[0].content=='先金额后编号'
    assert not env[1].retrieve_memories('U002','C001')
    assert turn(env,'delete_memory',memory_id=mid)['status']=='completed'
    assert not env[1].retrieve_memories('U001','C001')


def test_input_budget_drops_whole_turns_and_keeps_current_task():
    system='已固定任务 F009，最新用途为岗位培训'
    history=[{'role':r,'content':'旧内容'*500} for _ in range(10) for r in ['user','assistant']]
    current={'role':'user','content':'继续处理'}
    rows,budget=fit_input(system,history+[current],[],1200)
    assert rows[-1]==current and budget['droppedMessages']>=20
    assert budget['inputChars']<=1200
    with pytest.raises(ValueError,match='预算'):
        fit_input(system,[{'role':'user','content':'超长'*3000}],[],1200)


@pytest.mark.parametrize('name',['query_invoice_amounts','query_bank_stats','query_all_amounts','check_purpose_compliance'])
def test_invalid_period_is_failed_not_zero(env,name):
    db=env[0]
    from src.tools.finance_tools import FinanceTools
    tools=FinanceTools(db,KnowledgeBase(db))
    assert not getattr(tools,name)(db.get_user('U001'),'C001',13,2026).success


def test_no_hidden_month_in_query_plan(env):
    flow=ConversationWorkflow(env[0],env[1],'U001','C001','none','run',None,None)
    result=flow.apply({'intent':'query','goal':'查询金额','queries':[]},'金额多少')
    assert result['status']=='waiting_input' and result['progress']['month'] is None


def test_unknown_rule_body_is_insufficient_not_mandatory(env):
    db=env[0]
    with db._transaction() as conn:
        conn.execute("UPDATE knowledge_rules SET content='试点规则，具体要求等待补充' WHERE rule_id='R002' AND version='2.0'")
    result=turn(env,'review')
    assert result['progress']['status']=='needs_rule'
    assert result['progress']['pendingInvoices']==[]


def test_complete_plan_validation_prevents_partial_execution(env):
    from src.orchestration.conversation import validate_plan
    from src.tools.finance_tools import FinanceTools
    from src.orchestration.task_service import TaskService
    db=env[0];tools=FinanceTools(db,KnowledgeBase(db))
    TaskService(db)
    with pytest.raises(ValueError,match='dataset'):
        validate_plan({'intent':'query','goal':'最大开销','queries':[{'name':'analyze_finance','arguments':{}}]},tools,'最大开销')
    with pytest.raises(ValueError,match='逐字'):
        validate_plan({'intent':'confirm','goal':'确认保存','authorization_quote':'确认</arg>'},tools,'确认')
    assert db.conn.execute('SELECT count(*) FROM business_tasks').fetchone()[0]==0


def test_provider_plan_repair_precedes_business_execution(env):
    import asyncio
    import uuid
    from src.core.agent_loop import CoreAgent
    from src.tools.finance_tools import FinanceTools
    db,memory,cfg=env
    cfg.model.api_key='isolated-test-credential'
    class Model:
        calls=0
        async def plan_turn(self,messages,tool):
            self.calls+=1
            return {'intent':'query','goal':'最大开销','queries':[{'name':'analyze_finance',
                'arguments':{} if self.calls==1 else {'dataset':'bank','operation':'rows','filters':[
                    {'field':'direction','op':'eq','value':'expense'}],'sort_by':'amount','order':'desc','limit':1}}]}
        async def stream_assistant_response(self,*args):
            yield {'type':'delta','text':'T008 2680.50'}
            yield {'type':'response','response':{'content':'T008 2680.50'}}
    sid=uuid.uuid4().hex;db.save_session(sid,'U001','C001')
    model=Model();agent=CoreAgent(db,KnowledgeBase(db),memory,FinanceTools(db,KnowledgeBase(db)),model,cfg)
    asyncio.run(agent.process(sid,'U001','C001','本期最大开销',9,2026))
    row=db.conn.execute('SELECT * FROM run_records WHERE record_id=?',(agent.record_id,)).fetchone()
    snapshots=json.loads(row['model_inputs'])
    assert model.calls==2 and len(snapshots)==3
    assert snapshots[0]['validationError'] and snapshots[-1]['phase']=='answer'
    assert cfg.model.api_key not in row['model_inputs']
    assert db.conn.execute("SELECT count(*) FROM business_tasks WHERE kind='query'").fetchone()[0]==1


def test_remark_completion_does_not_erase_purpose_gap(env):
    turn(env,'review',priority_invoice_id='F009')
    turn(env,'change',invoice_id='F009',field='remark',value='仅备注')
    result=turn(env,'confirm',authorization_quote='确认',message='确认')
    assert 'F009' in result['progress']['pendingInvoices']
    assert not result['progress'].get('field')
    assert result['progress']['goal']=='核验并补齐剩余发票用途'


def test_model_cannot_invent_a_purpose_or_omit_bank_scope(env):
    from src.orchestration.conversation import validate_plan
    from src.tools.finance_tools import FinanceTools
    db=env[0];tools=FinanceTools(db,KnowledgeBase(db))
    with pytest.raises(ValueError,match='不得'):
        validate_plan({'intent':'change','goal':'补用途','field':'purpose','invoice_id':'F009','value':'设备维修'},
                      tools,'先给这张补用途',{'invoiceId':'F009'})
    with pytest.raises(ValueError,match='收支'):
        validate_plan({'intent':'query','goal':'最大开销','queries':[{'name':'analyze_finance',
            'arguments':{'dataset':'bank','operation':'rows','sort_by':'amount','limit':1}}]},tools,'最大开销')
    assert not db.get_invoice('C001','F009').purpose


def test_resume_requeries_even_if_priority_was_completed_elsewhere(env):
    turn(env,'review',priority_invoice_id='F009')
    env[0].update_invoice_purpose('C001','F009','其他操作者已补录')
    resumed=turn(env,'resume',session='new')
    assert 'F009' not in resumed['progress']['pendingInvoices']
    assert not resumed['progress'].get('priorityInvoiceId')
    assert len(resumed['progress']['pendingInvoices'])==4
