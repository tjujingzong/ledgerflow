"""Human review queue shared by model conflicts, OCR uncertainty and business exceptions."""
import json
import uuid
from src.core.errors import TaskError
from src.platform.registry import stamp, dumps, Registry


class Reviews:
    STATUSES = {'pending': '待人工确认', 'in_progress': '人工处理中',
                'resolved': '已解决', 'rejected': '已驳回'}
    ACTIONS = {'start': 'in_progress', 'resolve': 'resolved', 'reject': 'rejected', 'reopen': 'pending'}

    def __init__(self, db):
        self.db = db

    def create(self, user, company, kind, title, reason, source='system', payload=None, suggested_action=''):
        if kind not in {'ocr', 'amount_conflict', 'model_conflict', 'business_error', 'data_quality', 'manual'}:
            raise TaskError('复核类型无效。')
        case_id = 'review_' + uuid.uuid4().hex[:12]
        now = stamp()
        self.db.conn.execute('''INSERT INTO review_cases
            (case_id,user_id,company_id,kind,status,title,reason,source,payload,suggested_action,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''',
            (case_id,user,company,kind, 'pending', str(title)[:200], str(reason)[:2000],
             str(source)[:200], dumps(payload or {}), str(suggested_action)[:1000], now, now))
        self.db.conn.commit()
        return self.get(user, company, case_id)

    def get(self, user, company, case_id):
        row = self.db.conn.execute('SELECT * FROM review_cases WHERE case_id=? AND user_id=? AND company_id=?',
                                   (case_id,user,company)).fetchone()
        if not row:
            raise TaskError('复核任务不存在或无权访问。', 404)
        value = dict(row)
        value['payload'] = json.loads(value['payload'] or '{}')
        value['statusLabel'] = self.STATUSES.get(value['status'], value['status'])
        return value

    def list(self, user, company, status=None):
        query='SELECT * FROM review_cases WHERE user_id=? AND company_id=?'
        params=[user,company]
        if status:
            query+=' AND status=?'; params.append(status)
        query+=' ORDER BY updated_at DESC LIMIT 100'
        return [self.get(user,company,row['case_id']) for row in self.db.conn.execute(query,params)]

    def action(self, user, company, case_id, action, resolution=''):
        if action not in self.ACTIONS:
            raise TaskError('不支持的复核动作。')
        value=self.get(user,company,case_id)
        new_status=self.ACTIONS[action]
        now=stamp()
        with self.db._transaction() as conn:
            conn.execute('UPDATE review_cases SET status=?,updated_at=?,resolved_by=?,resolution=? WHERE case_id=?',
                         (new_status,now,user,resolution[:2000] if isinstance(resolution,str) else '',case_id))
            Registry(self.db).audit(user,company,'review_'+action,case_id,{'before':value['status'],'after':new_status,'resolution':resolution})
        return self.get(user,company,case_id)

    def cross_validate(self, user, company, claims, source='cross_validate'):
        """Compare independent read-only conclusions before any write."""
        if not isinstance(claims,list) or len(claims)<2 or len(claims)>4:
            raise TaskError('交叉验证至少需要2个、最多4个独立结论。')
        normalized=[json.dumps(item,ensure_ascii=False,sort_keys=True,default=str) for item in claims]
        if len(set(normalized))==1:
            return {'status':'agreed','claims':claims,'reviewCaseId':None}
        review=self.create(user,company,'model_conflict','独立模型结论不一致',
            '不同只读 Agent/模型对同一业务事实给出不同结论。',source,
            payload={'claims':claims},suggested_action='查看来源并由会计确认后再执行写入')
        return {'status':'review_required','claims':claims,'reviewCaseId':review['case_id']}
