"""Context integrity and isolation of internet opinions from the ticket agent."""
import json
import sys
from pathlib import Path
import httpx
import pytest
from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app

ROOT = Path(__file__).resolve().parents[1]
PAIR = {"vehicle_id":"O658MX98", "session_id":"S-0061"}

class Opinions:
    def __init__(self):
        self.calls = []
        self.during_search = None

    async def analyze(self, engine, diagnosis, official_context=None):
        self.calls.append((engine, diagnosis, official_context))
        if self.during_search:
            self.during_search()
        return {"engine_model":engine, "state":"hypotheses", "hypotheses":[{"cause":"ALT_OPINION_MARKER", "evidence":[]}], "sources":[], "caveats":[], "query":"engine symptoms", "google_url":"", "checked_at":None, "cached":False}

@pytest.fixture
def product(tmp_path):
    sys.path.insert(0,str(ROOT/'input'/'_prepared'))
    from mock_ml.app import app as ml
    traffic=[]
    async def upstream(request):
        traffic.append(request.url.path)
        assert request.url.host == 'ml.test'
        return await httpx.ASGITransport(app=ml).handle_async_request(request)
    opinions=Opinions()
    settings=Settings(database_path=tmp_path/'application.sqlite3',research_path=tmp_path/'absent.sqlite3',mock_ml_url='http://ml.test')
    app=create_app(settings,mock_transport=httpx.MockTransport(upstream),web_research=opinions)
    with TestClient(app) as client:
        yield app,client,opinions,traffic


def select_and_diagnose(client):
    assert client.post('/api/context',json=PAIR).status_code==200
    assert client.post('/api/diagnose',json=PAIR).status_code==200


def test_web_opinions_use_server_context_and_do_not_change_agent_history_or_tickets(product):
    app,client,opinions,traffic=product
    select_and_diagnose(client)
    before=app.state.store.get_context(client.cookies.get('motormind_session'))
    response=client.post('/api/research/web',json=PAIR)
    assert response.status_code==200
    result=response.json()
    assert result['vehicle_id']==PAIR['vehicle_id'] and result['engine_model']=='ЯМЗ-536'
    assert opinions.calls[0][0]=='ЯМЗ-536' and opinions.calls[0][1]['anomaly_type']=='F01'
    assert opinions.calls[0][2]
    after=app.state.store.get_context(client.cookies.get('motormind_session'))
    assert before.history==after.history and 'ALT_OPINION_MARKER' not in json.dumps(after.history)
    assert traffic==['/diagnose']
    assert client.get('/api/vehicles/O658MX98/tickets').json()['tickets']==[]


def test_web_search_requires_a_server_diagnosis(product):
    _,client,opinions,_=product
    assert client.post('/api/context',json=PAIR).status_code==200
    assert client.post('/api/research/web',json=PAIR).status_code==409
    assert opinions.calls==[]


@pytest.mark.parametrize('extra',[{'engine_model':'ЗМЗ-40905.10'},{'diagnosis':{'status':'anomaly'}},{'url':'https://example.org'}])
def test_client_cannot_supply_engine_diagnosis_or_url(product,extra):
    _,client,opinions,_=product
    select_and_diagnose(client)
    assert client.post('/api/research/web',json={**PAIR,**extra}).status_code==422
    assert opinions.calls==[]


def test_cross_origin_and_stale_pair_are_rejected(product):
    _,client,opinions,_=product
    select_and_diagnose(client)
    assert client.post('/api/research/web',json=PAIR,headers={'Sec-Fetch-Site':'cross-site'}).status_code==403
    assert client.post('/api/research/web',json={**PAIR,'session_id':'S-0062'}).status_code==409
    client.cookies.clear()
    assert client.post('/api/research/web',json=PAIR).status_code==409
    assert opinions.calls==[]


@pytest.mark.parametrize('change',['context','diagnosis'])
def test_context_or_diagnosis_change_while_searching_invalidates_result(product,change):
    app,client,opinions,_=product
    select_and_diagnose(client)
    before=app.state.store.get_context(client.cookies.get('motormind_session'))
    if change=='context':
        opinions.during_search=lambda: app.state.store.select_context(before.browser_id,'O658MX98','S-0062')
    else:
        opinions.during_search=lambda: app.state.store.set_diagnosis(before,before.diagnosis.model_copy(update={'description':'Изменённая запись'}))
    response=client.post('/api/research/web',json=PAIR)
    assert response.status_code==409
    assert 'ALT_OPINION_MARKER' not in response.text
