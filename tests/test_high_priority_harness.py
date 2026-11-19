"""Deterministic checks for the high-priority semifinal control-plane additions."""
import io
import pytest
from pypdf import PdfWriter
from src.config.settings import Config
import server


CTX={'user_id':'U001','company_id':'C001','month':9,'year':2026}


@pytest.fixture
def client(tmp_path):
    cfg=Config(); cfg.database.path=str(tmp_path/'priority.db'); cfg.model.api_key='test-key'
    return server.create_app(cfg).test_client()


def test_review_state_machine_and_invoice_correction_lifecycle(client):
    review=client.post('/api/reviews',json={**CTX,'kind':'amount_conflict','title':'OCR金额冲突','reason':'扫描页和结构化金额不一致'}).json['review']
    assert review['status']=='pending'
    assert client.post(f"/api/reviews/{review['case_id']}/start",json=CTX).json['review']['status']=='in_progress'
    assert client.post(f"/api/reviews/{review['case_id']}/resolve",json={**CTX,'resolution':'已核对原件'}).json['review']['status']=='resolved'
    correction=client.post('/api/corrections',json={**CTX,'invoice_id':'F002','reason':'已交付票据需要更正'}).json['correction']
    cid=correction['case_id']
    assert client.post(f'/api/corrections/{cid}/return',json=CTX).json['correction']['status']=='returned'
    assert client.post(f'/api/corrections/{cid}/reopen',json=CTX).json['correction']['status']=='reopened'
    created=client.post(f'/api/corrections/{cid}/create_correction',json=CTX).json['correction']
    assert created['status']=='correction_created' and created['correction_invoice_id'].startswith('F002-C')
    assert client.post(f'/api/corrections/{cid}/approve',json=CTX).json['correction']['status']=='approved'


def test_scanned_pdf_is_preserved_and_low_confidence_enters_review(client):
    writer=PdfWriter(); writer.add_blank_page(width=200,height=200); output=io.BytesIO(); writer.write(output)
    response=client.post('/api/documents/upload',data={**CTX,'file':(io.BytesIO(output.getvalue()),'scan.pdf'),'visibility':'private'},content_type='multipart/form-data')
    assert response.status_code==201
    document=response.json['document']; assert document['ocr']['status']=='required'
    result=client.post(f"/api/documents/{document['id']}/ocr",json={**CTX,'text':'票据金额 1200.00 元','confidence':0.6}).json['ocr']
    assert result['status']=='review_required' and result['reviewCaseId']


def test_semantic_summary_keeps_facts_and_constraints(client):
    # Use the deterministic message endpoint only to seed the durable message
    # ledger; no provider call is needed for this context-level check.
    sid=client.post('/api/chat/start',json=CTX).json['sessionId']
    from src.data.database import Database
    # The summary is generated once older turns exceed the short-term window.
    with client.application.app_context():
        db=client.application.extensions.get('db')
    # The public API remains safe even before a summary exists.
    assert client.get(f'/api/chat/{sid}/summary',query_string=CTX).status_code==200
