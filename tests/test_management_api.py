"""Management endpoints must change the effective business behavior and scope."""
from contextlib import closing
import pytest
from src.config.settings import Config
from src.data.database import Database
import server


@pytest.fixture
def workspace(tmp_path):
    cfg=Config();cfg.database.path=str(tmp_path/'management.db')
    yield server.create_app(cfg).test_client(),cfg


CTX={'user_id':'U001','company_id':'C001','month':9,'year':2026}


def test_model_settings_persist_without_erasing_local_options_or_old_comments(workspace, tmp_path, monkeypatch):
    from src.config.settings import load_dotenv_file
    client, cfg = workspace
    cfg.project_root = tmp_path
    env_file = tmp_path / '.env'
    env_file.write_text('# previous provider\n# DEEPSEEK_API_KEY="previous-example"\n'
                        'LLM_ENABLE_THINKING=false\nDB_PATH="keep-this.db"\n', encoding='utf-8')
    secret = 'test-config-secret-12345678'
    response = client.post('/api/settings', json={**CTX, 'api_key': secret,
        'api_base': 'https://yxaihub.yunzhangfang.com/v1', 'model': 'qwen3.8-max', 'persist': True})
    assert response.status_code == 200 and secret not in response.get_data(as_text=True)
    text = env_file.read_text(encoding='utf-8')
    assert '# DEEPSEEK_API_KEY="previous-example"' in text
    assert 'LLM_ENABLE_THINKING=false' in text and 'DB_PATH="keep-this.db"' in text
    for key in ['LLM_API_KEY','LLM_API_BASE','LLM_MODEL','LLM_ENABLE_THINKING','DB_PATH']:
        monkeypatch.delenv(key, raising=False)
    values = load_dotenv_file(env_file)
    assert values['LLM_API_KEY'] == secret and values['LLM_MODEL'] == 'qwen3.8-max'


def test_rule_import_update_disable_changes_actual_compliance(workspace):
    client,_=workspace
    def check():return client.get('/api/compliance',query_string=CTX).json
    assert check()['violationCount']==5
    payload={**CTX,'id':'R002','name':'甲企业发票用途规则','version':'3.0','companies':['C001'],
        'effectiveDate':'2026-09-01','content':'单张发票金额大于或等于 2000.00 元时必须填写用途。备注不能代替用途。'}
    assert client.post('/api/rules',json=payload).status_code==201
    assert check()['violationCount']==0
    payload['content']='单张发票金额大于或等于 1000.00 元时必须填写用途。备注不能代替用途。'
    assert client.put('/api/rules/R002/3.0',json=payload).status_code==200
    assert check()['violationCount']==1
    assert client.patch('/api/rules/R002/3.0/status',json={**CTX,'enabled':False}).status_code==200
    assert check()['violationCount']==5
    assert client.patch('/api/rules/R002/3.0/status',json={**CTX,'enabled':True}).status_code==200
    assert check()['violationCount']==1


def test_unknown_rule_and_future_version_are_not_misapplied(workspace):
    client,_=workspace
    payload={**CTX,'id':'R002','name':'甲企业发票用途规则','version':'9.0','companies':['C001'],
        'effectiveDate':'2027-01-01','content':'试点，规则要求待补充。'}
    client.post('/api/rules',json=payload)
    assert client.get('/api/compliance',query_string=CTX).json['violationCount']==5
    payload['effectiveDate']='2026-09-01'
    client.put('/api/rules/R002/9.0',json=payload)
    data=client.get('/api/compliance',query_string=CTX).json
    assert data['warning'] and data['violationCount']==0 and '9.0' in data['sourceRule']


def test_rule_update_requires_write_in_every_affected_company(workspace):
    client,cfg=workspace
    with closing(Database(cfg)) as db:
        with db._transaction() as conn:
            conn.execute("DELETE FROM user_permissions WHERE user_id='U001' AND company_id='C002'")
    result=client.patch('/api/rules/R001/1.0/status',json={**CTX,'enabled':False})
    assert result.status_code==403


def test_memory_correction_and_workspace_task_share_durable_state(workspace):
    client,cfg=workspace
    mid=client.post('/api/memories',json={**CTX,'type':'preference','content':'先编号后金额'}).json['id']
    assert client.put('/api/memories/'+mid,json={**CTX,'content':'先金额后编号'}).json['success']
    assert client.put('/api/memories/'+mid,json={**CTX,'company_id':'C002','content':'不得更改'}).status_code==400
    task=client.post('/api/tasks',json={**CTX,'kind':'remark','request_key':'management_preview',
        'params':{'invoice_id':'F003','value':'备注回读','month':9,'year':2026}}).json['task']
    started=client.post('/api/chat/start',json=CTX).json
    assert started['progress']['taskId']==task['id']
    # A new chat has not yet presented this preview.
    assert client.post('/api/chat/'+started['sessionId']+'/approval',json={
        'user_id':'U001','task_id':task['id'],'action':'confirm'}).status_code==409
    saved=client.post('/api/tasks/'+task['id']+'/confirm',json={'user_id':'U001'}).json
    assert saved['task']['result']['verified']
    with closing(Database(cfg)) as db:assert db.get_invoice('C001','F003').remark=='备注回读'
    assert client.get('/api/records',query_string=CTX).json[0]['events']
    assert client.delete('/api/memories/'+mid+'?user_id=U001').json['success']
