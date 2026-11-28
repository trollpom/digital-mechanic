"""Repair recommendations keep factual procedures, historical ownership and ticket safety."""
import asyncio
import copy
from io import BytesIO
from pathlib import Path
import sys

import httpx
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from app.config import Settings
from app.domain import Diagnosis
from app.knowledge import KnowledgeBase
from app.main import create_app
from app.repair import RepairPlanner
from app.repair_pdf import render_repair_pdf

ROOT=Path(__file__).resolve().parents[1]
PAIR={'vehicle_id':'O727CA198','session_id':'S-0051'}
CAUSE={'id':'head-case','label':'Повреждение прокладки головки цилиндров','check':'Проверить герметичность','origin':'manual','references':[],'evidence':[]}

@pytest.fixture
def knowledge():return KnowledgeBase(ROOT/'runtime/knowledge.sqlite3',ROOT/'input/manuals')

@pytest.mark.parametrize('engine,expected,foreign',[
    ('ЯМЗ-536','100±10','75,5'),('ЯМЗ-236М2','240 до 260','100±10'),
    ('ЗМЗ-5234.10','75,5…80,4','100±10'),('ЗМЗ-40905.10','50 Н·м','100±10'),('ЗМЗ-40904.10','50 Н·м','100±10')])
def test_head_repair_is_detailed_and_keeps_engine_specific_torque(knowledge,engine,expected,foreign):
    plan=RepairPlanner(knowledge).head_plan(engine,CAUSE)
    assert len(plan['stages'])==9 and plan['general_sources']
    actions=' '.join(a for s in plan['stages'] for a in s['actions'])
    assert all(value in actions for value in ['прокладк','трещин','плоскостност','первопричин'])
    refs=[r for s in plan['stages'] for r in s['procedures']]
    text=' '.join(r['excerpt'] for r in refs)
    assert expected in text and foreign not in text
    assert all(knowledge.validate_reference(engine,r['manual'],r['pdf_page']) for r in refs)
    if engine=='ЯМЗ-536':
        assert '180º±5º' in text and '90º±5º' in text and '7,84' not in text


def test_no_factory_data_does_not_erase_conditional_repair_stages(knowledge):
    class Missing:
        def fragment(self,*args):return None
    plan=RepairPlanner(Missing()).head_plan('ЯМЗ-536',CAUSE)
    assert len(plan['stages'])==9 and all(s['actions'] for s in plan['stages'])
    assert not any(s['procedures'] for s in plan['stages'])
    assert all(s['gaps'] for s in plan['stages'] if s['code'] in ('remove','inspect','assemble','restore'))

@pytest.fixture
def product(tmp_path):
    sys.path.insert(0,str(ROOT/'input/_prepared'))
    from mock_ml.app import app as ml
    from mock_toir.app import app as toir
    traffic=[]
    transports={'ml.test':httpx.ASGITransport(app=ml),'toir.test':httpx.ASGITransport(app=toir)}
    async def upstream(request):
        traffic.append(request.url.path)
        return await transports[request.url.host].handle_async_request(request)
    app=create_app(Settings(database_path=tmp_path/'app.sqlite3',mock_ml_url='http://ml.test',mock_toir_url='http://toir.test'),mock_transport=httpx.MockTransport(upstream))
    with TestClient(app) as client:
        assert client.post('/api/context',json=PAIR).status_code==200
        assert client.post('/api/inspection/explain',json=PAIR).status_code==200
        context=app.state.store.get_context(client.cookies.get('motormind_session'))
        batch=app.state.store.save_inspection_batch(context,'manual',[CAUSE],[],reset=True)
        yield app,client,traffic,batch['options'][0]


def create_report(client,cause):
    response=client.post('/api/repair/reports',json={**PAIR,'choice_ids':[cause['id']]})
    assert response.status_code==200,response.text
    return response.json()


def test_report_and_pdf_never_create_or_change_a_defect_ticket(product):
    app,client,traffic,cause=product
    report=create_report(client,cause)
    assert report['engine_model']=='ЯМЗ-536' and report['plans'][0]['kind']=='head_sealing'
    with app.state.store.connection() as db:assert db.execute('SELECT count(*) FROM drafts').fetchone()[0]==0
    response=client.get('/api/repair/reports/'+report['id']+'/pdf')
    assert response.status_code==200 and response.headers['content-type']=='application/pdf'
    assert response.content.startswith(b'%PDF-') and 'attachment' in response.headers['content-disposition']
    reader=PdfReader(BytesIO(response.content))
    text=' '.join((page.extract_text() or '') for page in reader.pages[:7])
    assert 'Рекомендации по ремонту' in text and '100±10' in text
    assert len(reader.pages)>4 and reader.outline
    assert '/tickets' not in traffic
    assert client.get('/api/repair/reports/'+report['id']).json()==report
    with TestClient(app) as stranger:
        assert stranger.get('/api/repair/reports/'+report['id']+'/pdf').status_code in (404,409)


def test_wrong_or_stale_selection_and_cross_origin_are_rejected(product):
    app,client,traffic,cause=product
    body={**PAIR,'choice_ids':[cause['id']]}
    assert client.post('/api/repair/reports',json=body,headers={'Sec-Fetch-Site':'cross-site'}).status_code==403
    assert client.post('/api/repair/reports',json={**body,'choice_ids':['invented']}).status_code==409
    context=app.state.store.get_context(client.cookies.get('motormind_session'))
    app.state.store.save_inspection_batch(context,'manual',[CAUSE],[],reset=True)
    assert client.post('/api/repair/reports',json=body).status_code==409
    assert '/tickets' not in traffic


@pytest.mark.parametrize('session',['S-0060','S-0062'])
def test_normal_and_bad_recording_cannot_prepare_repair(product,session):
    app,client,traffic,cause=product
    pair={'vehicle_id':'O658MX98','session_id':session}
    assert client.post('/api/context',json=pair).status_code==200
    assert client.post('/api/inspection/explain',json=pair).status_code==200
    assert client.post('/api/repair/reports',json={**pair,'choice_ids':[cause['id']]}).status_code==409
    assert '/tickets' not in traffic


def test_context_refresh_during_planning_does_not_save_stale_report(product):
    app,client,traffic,cause=product
    class Changed:
        async def plan(self,engine,diagnosis,selected):
            context=app.state.store.get_context(client.cookies.get('motormind_session'))
            app.state.store.save_inspection_batch(context,'manual',[CAUSE],[],reset=True)
            return []
    app.state.repair_planner=Changed()
    assert client.post('/api/repair/reports',json={**PAIR,'choice_ids':[cause['id']]}).status_code==409
    with app.state.store.connection() as db:assert db.execute('SELECT count(*) FROM repair_reports').fetchone()[0]==0


def test_model_cannot_inject_a_numeric_parameter_or_a_foreign_source(knowledge):
    from app.deepseek import ModelReply
    class Provider:
        async def complete(self,messages,tools):
            return ModelReply({'tool_calls':[{'function':{'name':'repair_procedures','arguments':'{"stages":[{"code":"assemble","source_ids":["foreign-engine:999"],"torque":"999 Нм"}]}'}}]}, {})
    planner=RepairPlanner(knowledge,Provider())
    result=asyncio.run(planner.generic_plan('ЯМЗ-536',{'label':'Неисправность генератора','check':'Проверить генератор'}))
    assert not any(stage['procedures'] for stage in result['stages'])
    assert '999' not in str(result)
