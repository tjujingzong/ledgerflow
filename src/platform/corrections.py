"""Invoice correction workflow with explicit original/correction linkage."""
import json
import uuid
from src.core.errors import TaskError
from src.platform.registry import stamp, dumps, Registry


class Corrections:
    TRANSITIONS = {
        'return': ('returned', '退回原单'),
        'reopen': ('reopened', '重新打开'),
        'create_correction': ('correction_created', '新建更正单'),
        'approve': ('approved', '批准更正'),
        'reject': ('rejected', '驳回更正'),
    }

    def __init__(self, db):
        self.db=db

    def _get(self,user,company,case_id):
        row=self.db.conn.execute('SELECT * FROM invoice_correction_cases WHERE case_id=? AND user_id=? AND company_id=?',(case_id,user,company)).fetchone()
        if not row: raise TaskError('更正任务不存在或无权访问。',404)
        value=dict(row); value['payload']=json.loads(value['payload'] or '{}')
        return value

    def list(self,user,company):
        return [self._get(user,company,row['case_id']) for row in self.db.conn.execute('SELECT case_id FROM invoice_correction_cases WHERE user_id=? AND company_id=? ORDER BY updated_at DESC LIMIT 100',(user,company))]

    def create(self,user,company,invoice_id,reason,month=None,year=None):
        invoice=self.db.get_invoice(company,invoice_id)
        if not invoice: raise TaskError('原发票不存在。',404)
        if not isinstance(reason,str) or not 1<=len(reason.strip())<=1000: raise TaskError('请填写1–1000字符的更正原因。')
        case_id='corr_'+uuid.uuid4().hex[:12]; now=stamp()
        payload={'original':invoice.to_dict(),'reason':reason.strip()}
        self.db.conn.execute('''INSERT INTO invoice_correction_cases
            (case_id,user_id,company_id,original_invoice_id,correction_invoice_id,status,reason,payload,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)''',(case_id,user,company,invoice_id,None,'open',reason.strip(),dumps(payload),now,now))
        self.db.conn.execute('INSERT INTO invoice_correction_events(case_id,action,actor_id,before_state,after_state,details,created_at) VALUES (?,?,?,?,?,?,?)',
            (case_id,'open',user,None,'open',dumps({'invoiceId':invoice_id,'reason':reason.strip()}),now))
        self.db.conn.commit(); Registry(self.db).audit(user,company,'invoice_correction_open',case_id,payload)
        return self._get(user,company,case_id)

    def action(self,user,company,case_id,action,resolution=''):
        if action not in self.TRANSITIONS: raise TaskError('不支持的更正动作。')
        value=self._get(user,company,case_id)
        if value['status'] in {'approved','rejected'} and action not in {'reopen'}: raise TaskError('已结束的更正任务需先重新打开。',409)
        new_status,label=self.TRANSITIONS[action]; now=stamp(); correction_id=value['correction_invoice_id']
        with self.db._transaction() as conn:
            if action=='create_correction':
                inv=self.db.get_invoice(company,value['original_invoice_id'])
                if not inv: raise TaskError('原单已不存在，无法新建更正单。',404)
                correction_id=f"{inv.invoice_id}-C{uuid.uuid4().hex[:4].upper()}"
                conn.execute('''INSERT INTO invoices(company_id,invoice_id,invoice_date,seller_name,project_name,amount,purpose,remark,lifecycle_status,correction_of)
                    VALUES (?,?,?,?,?,?,?,?,?,?)''',(company,correction_id,inv.invoice_date.isoformat(),inv.seller_name,inv.project_name,float(inv.amount),inv.purpose,inv.remark,'correction',inv.invoice_id))
            conn.execute('UPDATE invoice_correction_cases SET status=?,correction_invoice_id=?,updated_at=?,resolved_by=?,resolution=? WHERE case_id=?',
                         (new_status,correction_id,now,user,str(resolution or label)[:2000],case_id))
            conn.execute('INSERT INTO invoice_correction_events(case_id,action,actor_id,before_state,after_state,details,created_at) VALUES (?,?,?,?,?,?,?)',
                         (case_id,action,user,value['status'],new_status,dumps({'correctionInvoiceId':correction_id,'resolution':resolution}),now))
            Registry(self.db).audit(user,company,'invoice_correction_'+action,case_id,{'before':value['status'],'after':new_status,'originalInvoiceId':value['original_invoice_id'],'correctionInvoiceId':correction_id})
        return self._get(user,company,case_id)
