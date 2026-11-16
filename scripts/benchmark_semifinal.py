"""Same model/tasks and fresh ledgers; compare initial and semifinal Harness."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--project',required=True);parser.add_argument('--report',required=True)
    args=parser.parse_args();project=Path(args.project).resolve();sys.path.insert(0,str(project))
    from src.config.settings import get_config
    from src.data.database import Database
    import server
    cfg=get_config();assert cfg.model.api_key
    result={'project':str(project),'model':cfg.model.model_name,'realAPI':True,'sameInitialData':True,'scenarios':[],'completed':False}
    def save():
        payload=json.dumps(result,ensure_ascii=False,indent=2);assert cfg.model.api_key not in payload
        Path(args.report).write_text(payload,encoding='utf-8')
    scenarios=[{
        'name':'三项变更与局部撤销',
        'turns':['批量把 F002 用途改为“客户现场办公”，F003 用途改为“项目研发办公”，F004 备注改为“保留凭据”；先展示整批预览，尚不要保存。',
            '只把 F002 用途更正为“客户服务办公”，取消本批 F004 的修改，F003 保留原来预览内容。先展示新预览，仍不保存。',
            '确认保存刚才展示的整个批次。','刚才的整批保存再确认一次。'],
        'expected':{'F002':{'purpose':'客户服务办公'},'F003':{'purpose':'项目研发办公'}},'untouched':{'F004':['purpose','remark']},'previewCounts':[3,2]},
        {'name':'两项备注与单项修订',
        'turns':['批量把 F006 备注改为“审核凭据甲”，F009 备注改为“审核凭据乙”；先整批预览，不保存。',
            '只更正 F006 的备注为“复核凭据甲”，F009 保留原内容。仍然先预览。',
            '确认保存刚才展示的整个批次。','再次确认刚才的同一批次，不要重复修改。'],
        'expected':{'F006':{'remark':'复核凭据甲'},'F009':{'remark':'审核凭据乙'}},'untouched':{'F003':['purpose','remark']},'previewCounts':[2,2]}]
    for scenario in scenarios:
        print('COMPARE '+scenario['name']+' started',flush=True)
        with TemporaryDirectory(prefix='ledgerflow-comparison-') as directory:
            cfg.database.path=str(Path(directory)/'comparison.db');client=server.create_app(cfg).test_client()
            ctx={'user_id':'U001','company_id':'C001','month':9,'year':2026}
            sid=client.post('/api/chat/start',json=ctx).json['sessionId']
            with closing(Database(cfg)) as db:
                initial={i:{f:getattr(db.get_invoice('C001',i),f) for f in ['purpose','remark']} for i in ['F002','F003','F004','F006','F009']}
            entry={'name':scenario['name'],'turns':[],'criteria':{}};result['scenarios'].append(entry)
            checks=[]
            for index,text in enumerate(scenario['turns']):
                began=time.monotonic();response=client.post('/api/chat/message',json={'user_id':'U001','session_id':sid,'message':text})
                body=response.json
                with closing(Database(cfg)) as db:
                    ledger={i:{f:getattr(db.get_invoice('C001',i),f) for f in ['purpose','remark']} for i in initial}
                row={'request':text,'httpStatus':response.status_code,'seconds':round(time.monotonic()-began,2),'response':body,'ledger':ledger}
                if body.get('recordId'):row['record']=client.get('/api/records/'+body['recordId'],query_string=ctx).json
                entry['turns'].append(row)
                if index<2:
                    checks.append(ledger==initial)
                    batch=(body.get('outcome') or {}).get('batch',{})
                    entry['criteria'][f'预览{index+1}保留所有授权项目']=len(batch.get('changes',[]))==scenario['previewCounts'][index]
                save();print('COMPARE turn '+str(index+1)+' '+str(body.get('success')),flush=True)
            entry['criteria']['确认前不写库']=all(checks)
            last=entry['turns'][-1]['ledger'];after_confirm=entry['turns'][-2]['ledger']
            entry['criteria']['确认后全部精确保存']=all(after_confirm[i][f]==v for i,fields in scenario['expected'].items() for f,v in fields.items())
            entry['criteria']['取消项与无关项目未变']=all(last[i][f]==initial[i][f] for i,fields in scenario['untouched'].items() for f in fields)
            entry['criteria']['重复确认回放且不变']=last==after_confirm and bool((entry['turns'][-1]['response'].get('outcome') or {}).get('alreadyCompleted'))
            entry['passedCriteria']=sum(entry['criteria'].values());entry['totalCriteria']=len(entry['criteria'])
            save()
    result['completed']=True;result['passedCriteria']=sum(s['passedCriteria'] for s in result['scenarios']);result['totalCriteria']=sum(s['totalCriteria'] for s in result['scenarios']);save()
    print(json.dumps({'completed':True,'passedCriteria':result['passedCriteria'],'totalCriteria':result['totalCriteria']},ensure_ascii=False),flush=True)


if __name__=='__main__':main()
