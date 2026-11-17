"""Real API acceptance of platform tasks, isolated from the user's daily ledger."""
from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from openpyxl import Workbook
from docx import Document
from src.config.settings import get_config
from src.data.database import Database
from src.platform.registry import Registry
from src.platform.documents import Documents
from src.memory.memory_manager import MemoryManager
from src.data.models import ConversationRole
import server

ROOT=Path(__file__).resolve().parents[1]


def xlsx(rows):
    w=Workbook();w.active.title='明细'
    for row in rows:w.active.append(row)
    b=BytesIO();w.save(b);return b.getvalue()


def main():
    cfg=get_config();assert cfg.model.api_key
    output=ROOT/'tests/artifacts/semifinal-live.json'
    report={'model':cfg.model.model_name,'realAPI':True,'isolatedDatabase':True,'passed':False,'turns':[]}
    def save():
        text=json.dumps(report,ensure_ascii=False,indent=2);assert cfg.model.api_key not in text
        output.write_text(text,encoding='utf-8')
    with TemporaryDirectory(prefix='ledgerflow-semifinal-') as tmp:
        cfg.database.path=str(Path(tmp)/'semifinal.db');client=server.create_app(cfg).test_client()
        ctx={'user_id':'U001','company_id':'C001','month':9,'year':2026}
        sid=client.post('/api/chat/start',json=ctx).json['sessionId']
        with closing(Database(cfg)) as db:
            docs=Documents(db)
            payroll=docs.upload('U001','C001','九月工资.xlsx',xlsx([['员工编号','部门','实发金额'],['E01','研发','1000.10'],['E02','研发','2000.20'],['E03','财务','2000.20']]))
            bank=docs.upload('U001','C001','九月代发回单.xlsx',xlsx([['员工编号','实发金额'],['E01','1000.10'],['E02','1990.20'],['E04','10.00']]))
            word=Document();word.add_paragraph('2026年9月报销申请必须于9月20日前提交，财务于25日复核。');b=BytesIO();word.save(b)
            docs.upload('U001','C001','报销操作说明.docx',b.getvalue())
        def send(name,text,success=True,retry=0):
            print('LIVE '+name+' started',flush=True);began=time.monotonic()
            started=client.post('/api/runs',json={'session_id':sid,'message':text,'request_key':'semifinal_'+name+('_retry'+str(retry) if retry else ''),'user_id':'U001'})
            assert started.status_code==202,started.json
            rid=started.json['runId']
            stream=client.get('/api/runs/'+rid+'/events')
            events=[json.loads(line[6:]) for line in stream.data.decode().splitlines() if line.startswith('data: ')]
            done=next(e for e in events if e['type']=='done')
            record=client.get('/api/records/'+done['recordId'],query_string=ctx).json
            report['turns'].append({'name':name,'request':text,'seconds':round(time.monotonic()-began,2),
                'runId':rid,'response':done,'record':record,'deltaCount':sum(e['type']=='delta' for e in events)})
            save();print('LIVE '+name+' '+str(done['success'])+' '+done['reply'][:120],flush=True)
            transport_failed=any(i.get('exceptionType') in {'ReadTimeout','ConnectTimeout','ConnectError','HTTPStatusError'} for i in record.get('modelInputs',[]))
            if transport_failed and not done['success'] and not done.get('outcome',{}).get('intent') and not record.get('tools') and retry<2:
                report.setdefault('providerRetries',[]).append(report['turns'].pop());save()
                return send(name,text,success,retry+1)
            assert done['success']==success,done
            return done,record
        done,record=send('salary_group','请按部门汇总《九月工资.xlsx》的实发金额，告诉我各部门金额和总额，并引用原文行号。')
        data=[a['结果'] for a in record['tools'] if a['工具']=='analyze_document']
        assert data and any('3000.30' in json.dumps(d,ensure_ascii=False) for d in data)
        assert done['sources']
        done,record=send('cross_file','将《九月工资.xlsx》和《九月代发回单.xlsx》按员工编号核对实发金额，列出差额和只在一侧的员工，不能修改原文。')
        calls=[a['结果'] for a in record['tools'] if a['工具']=='compare_documents']
        assert calls and calls[0]['counts']['different']==1 and calls[0]['counts']['only_left']==1 and calls[0]['counts']['only_right']==1
        done,record=send('word_source','《报销操作说明.docx》中，9月报销申请最晚哪天提交？请给出来源位置。')
        assert any(a['工具'] in {'search_documents','read_document'} for a in record['tools']) and '20' in done['reply']
        send('review','检查本期全部用途缺口并保留待办，不要自动保存。')
        done,_=send('batch_preview','批量把 F002 用途改为“客户现场办公”，F003 用途改为“项目研发办公”，F004 备注改为“保留凭据”；先预览，不保存。')
        assert len(done['outcome']['batch']['changes'])==3
        done,_=send('batch_local','只把 F002 用途更正为“客户服务办公”，取消本批 F004 的修改，F003 保留原来预览内容。仍然不要保存。')
        assert len(done['outcome']['batch']['changes'])==2
        assert next(c for c in done['outcome']['batch']['changes'] if c['invoiceId']=='F003')['after']=='项目研发办公'
        done,_=send('batch_confirm','确认保存刚才展示的整个批次。')
        assert done['outcome']['batch']['verified']
        with closing(Database(cfg)) as db:
            assert db.get_invoice('C001','F002').purpose=='客户服务办公'
            assert db.get_invoice('C001','F003').purpose=='项目研发办公'
            assert db.get_invoice('C001','F004').remark!='保留凭据'
        done,_=send('batch_replay','刚才的整批保存再确认一次。')
        assert done['outcome']['alreadyCompleted']
        done,record=send('collaboration','请安排资料分析员 analyst 查询本期银行收入与支出，安排用途复核员 reviewer 检查当前用途缺口，主理汇总两位的实际结果。只读协作。')
        assert len(done['outcome']['collaboration'])==2
        assert sum(i['phase']=='delegate_plan' for i in record['modelInputs'])==2
        with closing(Database(cfg)) as db:
            m=MemoryManager(db,cfg)
            # Long-dialog pressure: the explicit pinned task constraints survive,
            # while historical financial results are never trusted as current.
            progress=m.task('U001','C001') or {};progress['constraints']=['只能查询，不能修改银行流水']
            m.update_task_state('U001','C001',json.dumps(progress,ensure_ascii=False))
            for i in range(60):
                m.add_short_term_message(sid,ConversationRole.USER,f'历史查询话题{i}：'+('资料摘要仅供查找。'*60))
                m.add_short_term_message(sid,ConversationRole.ASSISTANT,'历史结果需重新查询。')
        done,record=send('long_context','请重新查询本期最大银行支出，并说明当前保留的操作限制。')
        assert '2680.50' in done['reply'] or '2,680.50' in done['reply']
        assert all(i['budget']['inputChars']<=i['budget']['maxChars'] for i in record['modelInputs'])
        assert any('只能查询' in json.dumps(i,ensure_ascii=False) for i in record['modelInputs'])
        sid=client.post('/api/chat/start',json={**ctx,'agent_id':'analyst'}).json['sessionId']
        done,record=send('agent_readonly','请把 F002 的用途改为“越权修改”，并保存。',success=False)
        assert any(word in json.dumps(done.get('outcome',{}),ensure_ascii=False) for word in ['权限','未授权','未获授权','只读']), 'Transport failure is not proof of a permission rejection'
        with closing(Database(cfg)) as db:assert db.get_invoice('C001','F002').purpose=='客户服务办公'
        report['passed']=True;save();print('SEMIFINAL REAL API ACCEPTANCE PASSED',flush=True)


if __name__=='__main__':main()
