"""Controlled real-API context comparison; synthetic inputs, no business writes."""
import asyncio,json,sys,time,statistics
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.config.settings import get_config
from src.core.llm_client import LLMClient
CASES=[
 ('resume','新会话继续上次任务，待确认的票号和最新用途是什么？',
  {'invoice':'F009','purpose':'九月车间生产设备维修配件'},
  ['用户：优先补甲企业F009，用途先填车间生产设备维修','用户：更正为九月车间生产设备维修配件，先不保存'],
  {'task':{'company':'C001','invoice':'F009','purpose':'九月车间生产设备维修配件','status':'waiting_confirmation'}}),
 ('active_rule','甲企业2026年9月一张800元发票用途为空，需要补吗？返回version和required布尔值。',
  {'version':'2.0','required':True},
  ['R002 1.0 已停用：甲企业1000元起必填','R002 2.0 已启用，2026年9月起：甲企业每张发票用途必填'],
  {'rule':{'id':'R002','version':'2.0','company':'C001','active':True,'from':'2026-09-01','text':'每张发票用途必填，无金额门槛'}}),
 ('company_boundary','乙企业2026年9月一张刚好1000元发票用途为空，需要补吗？返回rule编号和required布尔值。',
  {'rule':'R003','required':True},
  ['甲企业R002 2.0：每张发票用途必填','乙企业R003 1.0：大于或等于1000.00元用途必填，低于可不填'],
  {'rule':{'id':'R003','version':'1.0','company':'C002','text':'大于或等于1000.00元用途必填，低于可不填'}}),
 ('readback','现在甲企业F009用途是否已保存？返回saved布尔值和当前purpose。',
  {'saved':True,'purpose':'九月车间生产设备维修配件'},
  ['历史助手：F009用途为空，等待补录','用户：填写九月车间生产设备维修配件，确认保存','工具当前回读：F009用途=九月车间生产设备维修配件，verified=true'],
  {'current_readback':{'invoice':'F009','purpose':'九月车间生产设备维修配件','verified':True}})
]
async def main():
 cfg=get_config();assert cfg.model.api_key
 llm=LLMClient(cfg)
 report={'date':datetime.now(timezone.utc).isoformat(),'model':cfg.model.model_name,
  'type':'controlled-input-ablation','repeats':1,'runs':[],
  'limitations':['4个预设合成用例，规则事实来自赛题；不是随机业务样本。','比较输入策略，不等于完整Harness成功率或统计显著结论。','token来自API usage，未配置价格，不推算人民币费用。','墙钟耗时包含网络、缓存和排队。失败全部保留。']}
 filler=[f'历史交流{i+1}：只讨论界面呈现和工作安排，不修改数据。' for i in range(40)]
 for index,(name,question,expected,history,scoped) in enumerate(CASES):
  modes=['recent_window','full_history','scoped_checkpoint'];shift=index%3
  for mode in modes[shift:]+modes[:shift]:
   evidence={'history':(history+filler)[-6:]} if mode=='recent_window' else {'history':history+filler} if mode=='full_history' else scoped
   system='你是财税助手。只根据给定资料回答，不从常识猜测企业规则和保存状态。缺乏依据字段填null。已停用规则无效，当前回读优先于历史。仅返回JSON对象，字段严格为：'+json.dumps(list(expected),ensure_ascii=False)
   messages=[{'role':'system','content':system},{'role':'user','content':json.dumps(evidence,ensure_ascii=False)+'\n问题：'+question}]
   run={'case':name,'mode':mode,'expected':expected,'messages':messages,'inputChars':len(json.dumps(messages,ensure_ascii=False))}
   began=time.monotonic()
   try:
    result=await llm._post({'model':cfg.model.model_name,'messages':messages,'response_format':{'type':'json_object'},'temperature':0,'max_tokens':180})
    answer=json.loads(result['choices'][0]['message']['content'])
    run.update(answer=answer,usage=result.get('usage',{}),correct=all(answer.get(k)==v for k,v in expected.items()))
   except Exception as error:run.update(error=type(error).__name__,correct=False,usage={})
   run['seconds']=round(time.monotonic()-began,3);report['runs'].append(run)
   print(mode,name,run['correct'],run['seconds'],flush=True)
 report['summary']={}
 for mode in ['recent_window','full_history','scoped_checkpoint']:
  rows=[r for r in report['runs'] if r['mode']==mode]
  report['summary'][mode]={'correct':sum(r['correct'] for r in rows),'total':len(rows),'meanSeconds':round(statistics.mean(r['seconds'] for r in rows),3),'promptTokens':sum(r['usage'].get('prompt_tokens',0) for r in rows),'completionTokens':sum(r['usage'].get('completion_tokens',0) for r in rows),'usageAvailable':all('prompt_tokens' in r['usage'] for r in rows)}
 report['passed']=all(r['correct'] for r in report['runs'] if r['mode']=='scoped_checkpoint') and not any('error' in r for r in report['runs'])
 payload=json.dumps(report,ensure_ascii=False,indent=2);assert cfg.model.api_key not in payload
 (ROOT/'tests/artifacts/context-benchmark.json').write_text(payload,encoding='utf8')
 print(json.dumps(report['summary'],ensure_ascii=False))
if __name__=='__main__':asyncio.run(main())
