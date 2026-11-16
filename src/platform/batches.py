"""Selective, revision-bound batch previews with atomic verification and commit."""
import json
import uuid
from src.core.errors import TaskError
from src.platform.registry import Registry, dumps, stamp
from src.orchestration.task_service import TaskService, digest


class Batches:
    def __init__(self, db):
        self.db = db
        self.tasks = TaskService(db)

    def get(self, user, company, identifier):
        self.tasks.authorize(user,company)
        row=self.db.conn.execute('SELECT document FROM batch_previews WHERE id=? AND user_id=? AND company_id=?',(identifier,user,company)).fetchone()
        if not row:
            raise TaskError('批次不存在或无权访问。',404)
        return json.loads(row[0])

    def save(self, value):
        self.db.conn.execute('INSERT INTO batch_previews VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status,document=excluded.document',
            (value['id'],value['userId'],value['companyId'],value['status'],dumps(value)))

    def prepare(self, user, company, session, changes, month, year, previous=None, cancel_ids=None, policy=None):
        self.tasks.authorize(user,company,True)
        if type(month) is not int or type(year) is not int or not 1<=month<=12 or not 2000<=year<=2100:
            raise TaskError('批量变更需要明确账期。')
        if not isinstance(changes,list) or len(changes)>20 or not isinstance(cancel_ids or [],list):
            raise TaskError('每批最多20项变更。')
        old=self.get(user,company,previous) if previous else None
        if old and old['status']!='waiting_confirmation':
            raise TaskError('此批次已结束，请新建批次。',409)
        merged={(c['invoiceId'],c['field']):c for c in old['changes']} if old else {}
        for identifier in cancel_ids or []:
            if identifier not in {key[0] for key in merged}:
                raise TaskError('取消目标不在当前批次：'+str(identifier))
            merged={key:value for key,value in merged.items() if key[0]!=identifier}
        for change in changes:
            if not isinstance(change,dict) or set(change)-{'invoice_id','field','value'}:
                raise TaskError('变更项格式无效。')
            identifier, field, value=change.get('invoice_id'),change.get('field'),change.get('value')
            if field not in {'purpose','remark'} or not isinstance(value,str) or not 1<=len(value.strip())<=500:
                raise TaskError('每项需要发票编号、用途/备注字段和1–500字符明确内容。')
            invoice=self.db.get_invoice(company,identifier)
            if not invoice or invoice.invoice_date.month!=month or invoice.invoice_date.year!=year:
                raise TaskError('发票不属于当前企业和账期：'+str(identifier),404)
            merged[(identifier,field)]={'invoiceId':identifier,'field':field,'before':getattr(invoice,field) or '',
                'after':value.strip(),'beforeHash':digest(invoice.to_dict())}
        if len(merged)>20:
            raise TaskError('每批最多20项。')
        value={'id':old['id'] if old else 'batch_'+uuid.uuid4().hex,'userId':user,'companyId':company,
            'revision':old['revision']+1 if old else 1,'status':'waiting_confirmation' if merged else 'cancelled',
            'sourceSession':session,'month':month,'year':year,'changes':list(merged.values()),
            'rules':self.tasks.rules(company,month,year),'createdAt':stamp(), 'verified':False}
        if policy:
            value['authority']={'agentId':policy['agent']['id'],'fingerprint':policy['fingerprint']}
        value['previewHash']=digest({k:v for k,v in value.items() if k not in {'createdAt','verified'}})
        with self.tasks.transaction():
            if not old and merged and self.db.conn.execute("SELECT 1 FROM batch_previews WHERE user_id=? AND company_id=? AND status='waiting_confirmation'",(user,company)).fetchone():
                raise TaskError('当前企业已有待确认批次，请先恢复、修订或取消，避免覆盖未完成项目。',409)
            if old and self.get(user,company,old['id'])['revision']!=old['revision']:
                raise TaskError('批次已更新，请刷新。',409)
            self.save(value)
            Registry(self.db).audit(user,company,'batch_preview',value['id'],{'revision':value['revision'],'changes':value['changes'],'cancelled':cancel_ids or []})
        return value

    def confirm(self, user, company, identifier, revision, preview_hash):
        with self.tasks.transaction():
            value=self.get(user,company,identifier)
            self.tasks.authorize(user,company,True)
            if value['revision']!=revision or value['previewHash']!=preview_hash:
                raise TaskError('授权对应的批次预览已更新，未保存。',409)
            if value['status']=='completed':
                return value
            if value['status']!='waiting_confirmation':
                raise TaskError('批次当前不可确认。',409)
            authority=value.get('authority')
            if authority:
                policy=Registry(self.db).resolve(user,company,authority['agentId'])
                if 'invoice_change' not in policy['tools'] or policy['fingerprint']!=authority['fingerprint']:
                    raise TaskError('批次对应的Agent或能力版本已变化，未保存，请重新预览。',409)
            if self.tasks.rules(company,value['month'],value['year'])!=value['rules']:
                raise TaskError('规则已变化，批次需重新预览。',409)
            for change in value['changes']:
                invoice=self.db.get_invoice(company,change['invoiceId'])
                if not invoice or digest(invoice.to_dict())!=change['beforeHash']:
                    raise TaskError('发票已变化，整批未保存，请重新预览：'+change['invoiceId'],409)
            for change in value['changes']:
                self.db.conn.execute(f'UPDATE invoices SET {change["field"]}=?,updated_at=CURRENT_TIMESTAMP WHERE company_id=? AND invoice_id=?',
                    (change['after'],company,change['invoiceId']))
            results=[]
            for change in value['changes']:
                invoice=self.db.get_invoice(company,change['invoiceId'])
                if getattr(invoice,change['field'])!=change['after']:
                    raise TaskError('批量保存回读失败，整批已回滚。',500)
                results.append({'invoiceId':change['invoiceId'],'field':change['field'],'value':getattr(invoice,change['field'])})
            value.update(status='completed',verified=True,results=results,completedAt=stamp())
            value['evidenceHash']=digest({'results':results,'previewHash':preview_hash,'rules':value['rules']})
            self.save(value)
            Registry(self.db).audit(user,company,'batch_commit',identifier,{'revision':revision,'evidenceHash':value['evidenceHash'],'results':results})
        return value

    def cancel(self,user,company,identifier):
        with self.tasks.transaction():
            value=self.get(user,company,identifier)
            self.tasks.authorize(user,company,True)
            if value['status']!='waiting_confirmation':
                raise TaskError('批次当前不可取消。',409)
            value['status']='cancelled';self.save(value)
            Registry(self.db).audit(user,company,'batch_cancel',identifier,{'revision':value['revision']})
        return value
