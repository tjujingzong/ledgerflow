"""Real configured model acceptance, exclusively against a temporary ledger."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.config.settings import get_config
from src.data.database import Database
import server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', default='tests/artifacts/competition2-live-final.json')
    args = parser.parse_args()
    cfg = get_config()
    assert cfg.model.api_key, '请先配置 .env 中的模型 API'
    report = {'model': cfg.model.model_name, 'isolatedDatabase': True, 'turns': [], 'passed': False}
    path = Path(args.report)
    path.parent.mkdir(parents=True, exist_ok=True)

    def save():
        payload = json.dumps(report, ensure_ascii=False, indent=2)
        assert cfg.model.api_key not in payload
        path.write_text(payload, encoding='utf-8')

    with TemporaryDirectory(prefix='ledgerflow-live-final-') as directory:
        cfg.database.path = str(Path(directory) / 'acceptance.db')
        client = server.create_app(cfg).test_client()
        context = {'user_id': 'U001', 'company_id': 'C001', 'month': 9, 'year': 2026}

        def start(ctx=None):
            r = client.post('/api/chat/start', json=ctx or context)
            assert r.status_code == 200, r.json
            return r.json

        def send(sid, name, text, user='U001', expected_success=True):
            print('LIVE '+name+' started', flush=True)
            began = time.monotonic()
            for attempt in range(3):
                r = client.post('/api/chat/stream', json={'user_id': user,'session_id': sid,'message': text})
                assert r.status_code == 200, r.json
                events = [json.loads(line[6:]) for line in r.data.decode().splitlines() if line.startswith('data: ')]
                done = next(e for e in events if e['type'] == 'done')
                record = client.get('/api/records/'+done['recordId']+'?user_id='+user+'&company_id=C001').json
                if done['success'] or not expected_success or done['outcome'].get('intent') or attempt==2:
                    break
                report.setdefault('providerRetryAttempts',[]).append({'name':name,'response':done,'record':record})
                save()
                print('LIVE '+name+' provider retry (no business action)',flush=True)
            entry = {'name': name,'request': text,'seconds': round(time.monotonic()-began,2),
                     'deltaCount': sum(e['type']=='delta' for e in events),'response': done,'record': record}
            report['turns'].append(entry)
            save()
            assert done['success']==expected_success, done
            assert len(record['modelInputs']) >= 2
            assert all(i['budget']['inputChars'] <= i['budget']['maxChars'] for i in record['modelInputs'])
            print('LIVE '+name+' '+done['outcome']['status'], flush=True)
            return done

        def invoice(iid):
            with closing(Database(cfg)) as db:
                return db.get_invoice('C001',iid)

        def memories(ctx=context):
            return client.get('/api/memories',query_string=ctx).json

        sid=start()['sessionId']
        totals=send(sid,'totals','请查询本期发票价税合计、银行收入和支出，只回答这三项。')
        assert all(x in totals['reply'].replace(',','') for x in ['9622.06','13000.50','7180.74'])
        maximum=send(sid,'maximum','本期哪笔银行支出最大？给出编号和金额。')
        assert 'T008' in maximum['reply'] and '2680.50' in maximum['reply'].replace(',','')
        assert any(t['工具']=='analyze_finance' for t in report['turns'][-1]['record']['tools'])
        review=send(sid,'review','核验本期发票用途，保留所有未完成项，稍后优先处理 F009。')
        assert set(review['progress']['pendingInvoices'])=={'F002','F003','F004','F006','F009'}
        assert review['progress']['priorityInvoiceId']=='F009'
        missing=send(sid,'clarification','先给这张补用途。')
        assert missing['outcome']['status']=='waiting_input' and 'value' in missing['outcome']['missing']
        preview=send(sid,'preview','用途填写：年度员工培训服务。')
        assert preview['outcome']['status']=='waiting_confirmation'
        assert not invoice('F009').purpose
        revised=send(sid,'correction','刚才的内容更正为：九月员工岗位培训服务。')
        assert revised['outcome']['preview']['change']['after']=='九月员工岗位培训服务'
        old=client.get('/api/tasks/'+preview['progress']['taskId']+'?user_id=U001').json['task']
        assert old['status']=='superseded'
        app2=server.create_app(cfg)
        client=app2.test_client()  # Process reconstruction must retain progress.
        restored=start()
        assert restored['progress']['taskId']==revised['progress']['taskId']
        sid2=restored['sessionId']
        resumed=send(sid2,'resume','继续上次未完成的任务，请先展示当前预览。')
        assert resumed['outcome']['status']=='waiting_confirmation' and not invoice('F009').purpose
        confirmed=send(sid2,'confirm','确认保存刚才展示的 F009 用途预览。')
        assert invoice('F009').purpose=='九月员工岗位培训服务'
        assert confirmed['outcome']['verifiedWrites'] and len(confirmed['progress']['pendingInvoices'])==4
        replay=send(sid2,'repeat_confirmation','再确认一次刚才的保存。')
        with closing(Database(cfg)) as db:
            completed=db.conn.execute("SELECT count(*) FROM business_tasks WHERE kind='purpose' AND json_extract(document,'$.status')='completed'").fetchone()[0]
        assert completed==1 and invoice('F009').purpose=='九月员工岗位培训服务'
        remark=send(sid2,'remark_preview','把 F003 的备注改成：九月快递费已核对。')
        assert remark['outcome']['preview']['kind']=='remark'
        button=client.post('/api/chat/'+sid2+'/approval',json={'user_id':'U001',
            'task_id':remark['progress']['taskId'],'action':'confirm'})
        assert button.json['success'] and invoice('F003').remark==remark['outcome']['preview']['change']['after']
        assert button.json['progress'].get('field')!='remark'
        assert button.json['progress']['goal']=='核验并补齐剩余发票用途'
        report['buttonConfirmation']=button.json
        retry=client.post('/api/chat/'+sid2+'/approval',json={'user_id':'U001',
            'task_id':remark['progress']['taskId'],'action':'confirm'})
        assert retry.json['outcome']['alreadyCompleted']
        pref=send(sid2,'remember','请长期记住我的回复偏好：查询结果先给金额，再列凭证编号。新对话也保留。')
        assert pref['outcome']['savedMemories']
        correction=send(sid2,'correct_preference','把刚才的回复偏好更正为：先列凭证编号，再给金额。')
        assert correction['outcome']['savedMemories']
        prefs=[m for m in memories() if m['type']=='preference']
        assert len(prefs)==1 and '先' in prefs[0]['content']
        recalled=send(start()['sessionId'],'recall','我保存的回复顺序偏好是什么？')
        assert prefs[0]['id'] in report['turns'][-1]['record']['memories']
        assert '编号' in recalled['reply']
        deleted=send(sid2,'delete_preference','删除刚才保存的回复顺序偏好，以后不再使用。')
        assert deleted['outcome']['savedMemories'] and not [m for m in memories() if m['type']=='preference']
        after=send(start()['sessionId'],'after_delete','我还保存了回复顺序偏好吗？')
        assert prefs[0]['id'] not in report['turns'][-1]['record']['memories']
        assert not memories({**context,'company_id':'C002'})
        assert not memories({**context,'user_id':'U002'})
        readonly=send(start({**context,'user_id':'U002'})['sessionId'],'read_only',
            '将 F002 的用途改为只读用户不能写入。','U002',False)
        assert readonly['outcome']['status']=='failed'  # handled below: expected rejection
        assert not invoice('F002').purpose
        report['passed']=True
        save()
        print('ALL REAL MODEL ACCEPTANCE PASSED',flush=True)


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
