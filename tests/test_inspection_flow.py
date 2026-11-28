"""Mechanic-selected causes produce only reviewed physical inspection questions."""
from pathlib import Path
import json
import sys
import httpx
import pytest
from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app
from app.research import build_database

ROOT=Path(__file__).resolve().parents[1]
PAIR={"vehicle_id":"O658MX98","session_id":"S-0061"}

class Planner:
    """API lifecycle fixture; source/parameter grounding is tested separately."""
    async def plan(self, engine, selected):
        return [{"id": f"step-{item['id']}", "cause_id": item['id'], "cause": item['label'],
                 "action": "Проверить зазор в приводе клапанов первого цилиндра",
                 "instruction": "На холодном двигателе: впуск 0,30–0,40 мм, выпуск 0,40–0,50 мм.",
                 "references": [{"manual": "536.3902150 РЭ", "pdf_page": 173, "url": "/api/manuals/yamz-536-re#page=173"}]} for item in selected]


class Web:
    def __init__(self): self.calls=0
    async def analyze(self, engine, diagnosis, official_context=None, excluded_causes=None):
        self.calls+=1
        assert excluded_causes
        return {"state":"hypotheses","engine_model":engine,"hypotheses":[{"cause":"Износ сопряжённых деталей","evidence":[{"source_id":"web_1","title":"Опыт ремонта","url":"https://example.org/repair","scope":"unknown","excerpt":"Износ сопряжённых деталей вызывает стук.","content_basis":"page"}]}],"sources":[],"caveats":[],"query":"symptoms","google_url":"","checked_at":None,"cached":False}

@pytest.fixture
def product(tmp_path):
    sys.path.insert(0,str(ROOT/'input'/'_prepared'))
    from mock_ml.app import app as ml
    from mock_toir.app import app as toir
    research=tmp_path/'research.sqlite3'
    build_database(ROOT/'data'/'research',research)
    traffic=[]
    transports={'ml.test':httpx.ASGITransport(app=ml),'toir.test':httpx.ASGITransport(app=toir)}
    async def upstream(request):
        traffic.append(request.url.path)
        return await transports[request.url.host].handle_async_request(request)
    web=Web()
    app=create_app(Settings(database_path=tmp_path/'application.sqlite3',research_path=research,mock_ml_url='http://ml.test',mock_toir_url='http://toir.test'),mock_transport=httpx.MockTransport(upstream),web_research=web,inspection_planner=Planner())
    with TestClient(app) as client:
        assert client.post('/api/context',json=PAIR).status_code==200
        yield app,client,web,traffic


def explain(client,pair=PAIR):
    response=client.post('/api/inspection/explain',json=pair)
    assert response.status_code==200,response.text
    return response.json()


def draft(client,ids):
    response=client.post('/api/inspection/draft',json={**PAIR,'choice_ids':ids})
    assert response.status_code==200,response.text
    return response.json()


def confirmation(value):
    return {**PAIR,'draft_id':value['id'],'version':value['version']}


def test_decode_does_not_search_web_and_options_have_manual_sources(product):
    _,client,web,traffic=product
    result=explain(client)
    assert result['causes'] and web.calls==0 and traffic==['/diagnose']
    assert all(item['origin']=='manual' and item['references'] and not item['evidence'] for item in result['causes'])
    assert all(ref['manual'].startswith('536.') for item in result['causes'] for ref in item['references'])


def test_manual_and_web_selection_become_only_physical_checks(product):
    _,client,web,traffic=product
    manual=explain(client)['causes'][0]
    response=client.post('/api/inspection/web',json=PAIR)
    assert response.status_code==200,response.text
    external=response.json()['causes'][0]
    value=draft(client,[manual['id'],external['id']])
    assert web.calls==1 and traffic==['/diagnose']
    assert len(value['operations'])==2 and len(value['selected_causes'])==2
    assert all('Проверить зазор' in text and '0,40–0,50 мм' in text for text in value['operations'])
    assert [step['cause'] for step in value['checklist']]==[manual['label'],external['label']]
    assert all(step['references'][0]['pdf_page']==173 for step in value['checklist'])
    assert value['spare_parts']==[] and value['references']
    assert value['selected_causes'][1]['evidence'][0]['url']=='https://example.org/repair'


def test_changed_selection_needs_new_version_and_confirm_only_sends_once(product):
    _,client,_,traffic=product
    options=explain(client)['causes']
    assert len(options)>=2
    first=draft(client,[options[0]['id']])
    second=draft(client,[options[1]['id']])
    assert second['id']==first['id'] and second['version']==first['version']+1
    assert client.post('/api/tickets/confirm',json=confirmation(first)).status_code==409
    receipt=client.post('/api/tickets/confirm',json=confirmation(second))
    assert receipt.status_code==200,receipt.text
    again=client.post('/api/tickets/confirm',json=confirmation(second))
    assert again.json()==receipt.json() and traffic.count('/tickets')==1


def test_redecoding_invalidates_old_choices_and_pending_confirmation(product):
    _,client,_,traffic=product
    old=explain(client)['causes'][0]
    value=draft(client,[old['id']])
    explain(client)
    assert client.post('/api/inspection/draft',json={**PAIR,'choice_ids':[old['id']]}).status_code==409
    assert client.post('/api/tickets/confirm',json=confirmation(value)).status_code==409
    assert '/tickets' not in traffic


def test_refreshing_web_invalidates_old_web_draft(product):
    _,client,_,traffic=product
    explain(client)
    external=client.post('/api/inspection/web',json=PAIR).json()['causes'][0]
    value=draft(client,[external['id']])
    assert client.post('/api/inspection/web',json=PAIR).status_code==200
    assert client.post('/api/tickets/confirm',json=confirmation(value)).status_code==409
    assert '/tickets' not in traffic


@pytest.mark.parametrize('bad_ids',[[],['invented'],['same','same']])
def test_empty_or_forged_choice_ids_do_not_create_ticket(product,bad_ids):
    _,client,_,traffic=product
    explain(client)
    assert client.post('/api/inspection/draft',json={**PAIR,'choice_ids':bad_ids}).status_code in (409,422)
    assert '/tickets' not in traffic


def test_choices_from_another_browser_are_not_accepted(product):
    _,client,_,traffic=product
    old=explain(client)['causes'][0]
    client.cookies.clear()
    assert client.post('/api/context',json=PAIR).status_code==200
    explain(client)
    assert client.post('/api/inspection/draft',json={**PAIR,'choice_ids':[old['id']]}).status_code==409
    assert '/tickets' not in traffic


@pytest.mark.parametrize('session',['S-0060','S-0062'])
def test_normal_and_bad_recording_have_no_selectable_causes_or_web_requests(product,session):
    _,client,web,traffic=product
    pair={**PAIR,'session_id':session}
    assert client.post('/api/context',json=pair).status_code==200
    assert explain(client,pair)['causes']==[]
    assert client.post('/api/inspection/web',json=pair).status_code==409
    assert web.calls==0 and '/tickets' not in traffic


def test_changed_diagnosis_and_cross_origin_cannot_submit_old_choice(product):
    app,client,_,traffic=product
    option=explain(client)['causes'][0]
    value=draft(client,[option['id']])
    assert client.post('/api/inspection/draft',json={**PAIR,'choice_ids':[option['id']]},headers={'Sec-Fetch-Site':'cross-site'}).status_code==403
    context=app.state.store.get_context(client.cookies.get('motormind_session'))
    app.state.store.set_diagnosis(context,context.diagnosis.model_copy(update={'description':'Другая запись'}))
    assert client.post('/api/tickets/confirm',json=confirmation(value)).status_code==409
    assert '/tickets' not in traffic


def test_checklist_is_linked_to_reviewed_draft_and_completed_marks_persist(product):
    app,client,_,traffic=product
    option=explain(client)['causes'][0]
    value=draft(client,[option['id']])
    url=f"/api/checklists/{value['id']}"
    detail=client.get(url).json()
    assert detail['state']=='ready' and detail['steps'][0]['completed'] is False
    step=detail['steps'][0]['id']
    update=f"{url}/steps/{step}"
    assert client.patch(update,json={'version':value['version'],'completed':True}).status_code==409
    assert client.post('/api/tickets/confirm',json=confirmation(value)).status_code==200
    result=client.patch(update,json={'version':value['version'],'completed':True})
    assert result.status_code==200,result.text
    assert result.json()['steps'][0]['completed'] is True
    assert client.get(url).json()['steps'][0]['completed'] is True
    assert client.get('/api/checklists').json()['checklists'][0]['ticket_id']
    assert client.patch(update,json={'version':value['version'],'completed':False},headers={'Sec-Fetch-Site':'cross-site'}).status_code==403
    assert client.patch(update,json={'version':value['version'],'completed':'true'}).status_code==422
    assert client.patch(update,json={'version':value['version'],'completed':True,'instruction':'forged'}).status_code==422
    with TestClient(app) as stranger:
        assert stranger.get(url).status_code in (404,409)
        assert stranger.get('/api/checklists').json()['checklists']==[]
        assert stranger.patch(update,json={'version':value['version'],'completed':False}).status_code in (404,409)


def test_new_draft_version_cannot_use_previous_checklist_links(product):
    _,client,_,_=product
    choices=explain(client)['causes']
    first=draft(client,[choices[0]['id']])
    second=draft(client,[choices[1]['id']])
    assert second['version']==first['version']+1
    url=f"/api/checklists/{first['id']}"
    assert client.get(url,params={'version':first['version']}).status_code==409
    assert client.patch(f"{url}/steps/{first['checklist'][0]['id']}",json={'version':first['version'],'completed':True}).status_code==409
    assert all(not item['completed'] for item in client.get(url).json()['steps'])


def test_real_manual_procedure_is_the_same_in_ticket_and_checklist(product):
    from app.checklist import InspectionPlanner
    app,client,_,traffic=product
    app.state.inspection_planner=InspectionPlanner(app.state.knowledge)
    options=explain(client)['causes']
    option=next(item for item in options if 'зазор' in item['label'])
    value=draft(client,[option['id']])
    assert len(value['checklist'])==6 and len(value['operations'])==6
    assert '73,54 ± 4,9 Н•м' in ' '.join(value['operations'])
    assert '50-55 Н•м' in ' '.join(value['operations'])
    for operation,step in zip(value['operations'],value['checklist']):
        assert step['action'] in operation and step['instruction'] in operation
    assert client.post('/api/tickets/confirm',json=confirmation(value)).status_code==200
    assert traffic.count('/tickets')==1


def test_selection_refresh_during_planning_blocks_stale_plan(product):
    app,client,_,_=product
    choice=explain(client)['causes'][0]
    class ChangedPlanner(Planner):
        async def plan(self,engine,selected):
            context=app.state.store.get_context(client.cookies.get('motormind_session'))
            app.state.store.save_inspection_batch(context,'manual',selected,[],reset=True)
            return await super().plan(engine,selected)
    app.state.inspection_planner=ChangedPlanner()
    response=client.post('/api/inspection/draft',json={**PAIR,'choice_ids':[choice['id']]})
    assert response.status_code==409 and 'причин изменился' in response.json()['detail']
    assert client.get('/api/checklists').json()['checklists']==[]
