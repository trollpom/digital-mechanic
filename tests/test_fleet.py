"""Fleet batch: latest record, isolated failures, bounded calls and explicit mechanic decisions."""
import asyncio
import copy
import json
import sys
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.domain import Catalog
from app.fleet import FleetReports, render_report
from app.main import create_app
from app.store import StoreConflict

ROOT=Path(__file__).resolve().parents[1]

@pytest.fixture
def product(tmp_path):
    sys.path.insert(0,str(ROOT/'input'/'_prepared'))
    from mock_ml.app import app as ml
    transport=httpx.ASGITransport(app=ml)
    seen=[]; active=0; peak=0
    async def upstream(request):
        nonlocal active,peak
        assert request.url.path=='/diagnose'
        seen.append(json.loads(request.content));active+=1;peak=max(peak,active)
        try:
            await asyncio.sleep(0.002)
            return await transport.handle_async_request(request)
        finally: active-=1
    settings=Settings(database_path=tmp_path/'app.sqlite3',mock_ml_url='http://ml.test')
    app=create_app(settings,mock_transport=httpx.MockTransport(upstream))
    with TestClient(app) as client:
        yield app,client,seen,lambda:peak


def test_all_50_vehicles_latest_records_and_download_are_complete(product):
    app,client,seen,peak=product
    result=client.post('/api/fleet/reports')
    assert result.status_code==200,result.text
    report=result.json();assert len(report['vehicles'])==50 and len(seen)==50
    assert 1<peak()<=5 and len({r['vehicle_id'] for r in seen})==50
    expected={v['vehicle_id']:max(v['sessions'],key=lambda r:datetime.fromisoformat(r['checked_at'].replace('Z','+00:00')))['session_id'] for v in app.state.catalog.vehicles}
    assert {row['vehicle_id']:row['session_id'] for row in seen}==expected
    assert report['summary']['total']==50 and report['summary']['pending']==50
    assert report['summary']['ready']==report['summary']['prohibited']==0
    assert all(row['decision']=='pending' for row in report['vehicles'])
    assert client.get('/api/fleet/reports').json()['reports'][0]['id']==report['id']
    download=client.get(f"/api/fleet/reports/{report['id']}/download")
    assert download.status_code==200 and 'attachment' in download.headers['content-disposition']
    assert all(row['vehicle_id'] in download.text for row in report['vehicles'])
    assert 'Решение об эксплуатации' in download.text


def test_decision_is_explicit_owned_strict_and_persists(product):
    app,client,_,_=product
    report=client.post('/api/fleet/reports').json();vehicle=report['vehicles'][0]['vehicle_id']
    url=f"/api/fleet/reports/{report['id']}/vehicles/{vehicle}"
    assert client.patch(url,json={'decision':'prohibited'},headers={'Sec-Fetch-Site':'cross-site'}).status_code==403
    assert client.patch(url,json={'decision':'made_up'}).status_code==422
    assert client.patch(url,json={'decision':'ready','anomaly_score':0}).status_code==422
    for decision in ['ready','next_service','prohibited','pending']:
        response=client.patch(url,json={'decision':decision})
        assert response.status_code==200,response.text
        row=next(r for r in response.json()['vehicles'] if r['vehicle_id']==vehicle)
        assert row['decision']==decision and row['decision_at']
        assert response.json()['summary'][decision]==(50 if decision=='pending' else 1)
    client.patch(url,json={'decision':'prohibited'})
    saved=client.get(f"/api/fleet/reports/{report['id']}").json()
    assert saved['vehicles'][0]['decision']=='prohibited'
    service=FleetReports(app.state.fleet_reports.settings,app.state.catalog,app.state.knowledge,None)
    owner=app.state.store.get_context(client.cookies.get('motormind_session')).browser_id
    assert service.get(owner,report['id'])['vehicles'][0]['decision']=='prohibited'
    with pytest.raises(StoreConflict):service.get('another-browser',report['id'])
    with pytest.raises(StoreConflict):service.update_decision(owner,report['id'],vehicle,[])
    with TestClient(app) as stranger:
        assert stranger.get(f"/api/fleet/reports/{report['id']}").status_code in (404,409)
        assert stranger.get('/api/fleet/reports').json()['reports']==[]


def test_one_broken_record_does_not_abort_other_vehicles(product):
    app,client,seen,_=product
    app.state.catalog.vehicles[0]['sessions'][0]['checked_at']='invalid'
    response=client.post('/api/fleet/reports')
    assert response.status_code==200
    report=response.json();assert len(report['vehicles'])==50 and len(seen)==49
    assert report['vehicles'][0]['status']=='unavailable'
    assert 'некорректно' in report['vehicles'][0]['reason']
    assert report['summary']['pending']==50


def test_bad_last_record_and_wrong_pair_are_not_roadworthy(product):
    app,client,_,_=product
    real=app.state.fleet_reports.client
    async def upstream(request):
        response=await real.post(str(request.url),content=request.content,headers={'Content-Type':'application/json'})
        data=response.json()
        if data['vehicle_id']==app.state.catalog.vehicles[0]['vehicle_id']:
            data['signal_quality']='bad'
        if data['vehicle_id']==app.state.catalog.vehicles[1]['vehicle_id']:
            data['session_id']='another-session'
        return httpx.Response(200,json=data)
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as fake:
            service=FleetReports(app.state.fleet_reports.settings,app.state.catalog,None,fake)
            return await service.run('test-isolated-owner')
    report=asyncio.run(run())
    assert report['vehicles'][0]['status']=='repeat'
    assert report['vehicles'][1]['status']=='unavailable'
    assert not any(row['decision']!='pending' for row in report['vehicles'])


def test_download_escapes_external_text():
    report={'created_at':'today','summary':{'total':1},'vehicles':[{'vehicle_id':'A','garage_no':'1','make':'M','model':None,'engine_model':'E','checked_at':None,'status':'attention','diagnosis':None,'reason':'<script>alert(1)</script>','recommendation':'inspect','decision_text':'pending','decision_at':None}]}
    html=render_report(report)
    assert '<script>' not in html and '&lt;script&gt;' in html
