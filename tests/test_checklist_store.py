"""Checklist persistence, migration and version isolation independent of active vehicle."""
from pathlib import Path
import pytest
from app.domain import Diagnosis, TicketRequest
from app.store import Store, StoreConflict


def fixture_store(tmp_path):
    path=tmp_path/'app.sqlite3';store=Store(path)
    context=store.select_context(None,'O658MX98','S-0061')
    diagnosis=Diagnosis(vehicle_id=context.vehicle_id,session_id=context.session_id,status='anomaly',anomaly_type='F01',anomaly_title='Клапанный механизм',anomaly_score=.8,confidence=.9,signal_quality='good',description='стук',model_version='test')
    store.set_diagnosis(context,diagnosis);context=store.get_context(context.browser_id)
    payload=TicketRequest(vehicle_id=context.vehicle_id,session_id=context.session_id,anomaly_type='F01',conclusion='Причина требует проверки',urgency='medium',operations=['Проверить зазоры'],spare_parts=[],references=[{'manual':'536.3902150 РЭ','pdf_page':173}])
    plan=[{'id':'step1','cause_id':'cause1','cause':'Зазор','action':'Проверить зазор','instruction':'Точная инструкция','references':[{'manual':'536.3902150 РЭ','pdf_page':173}]}]
    return path,store,context,payload,plan


def test_marks_survive_reopen_and_vehicle_change(tmp_path):
    path,store,context,payload,plan=fixture_store(tmp_path)
    draft=store.save_draft(context,payload,'причина',checklist=plan)
    with pytest.raises(StoreConflict):store.set_checklist_step(context.browser_id,draft.id,1,'step1',True)
    sending=store.claim_send(context,draft.id,1,5);store.finish_send(sending,'created','TEST-FIXTURE-1')
    store.set_checklist_step(context.browser_id,draft.id,1,'step1',True)
    reopened=Store(path)
    reopened.select_context(context.browser_id,'OTHER','OTHER-SESSION')
    assert reopened.get_checklist(context.browser_id,draft.id)['steps'][0]['completed'] is True
    assert reopened.list_checklists(context.browser_id)[0]['ticket_id']=='TEST-FIXTURE-1'
    assert reopened.set_checklist_step(context.browser_id,draft.id,1,'step1',False)['steps'][0]['completed'] is False
    with pytest.raises(StoreConflict):reopened.get_checklist('stranger',draft.id)
    with pytest.raises(StoreConflict):reopened.set_checklist_step('stranger',draft.id,1,'step1',True)
    with pytest.raises(StoreConflict):reopened.set_checklist_step(context.browser_id,draft.id,1,'unknown',True)


def test_new_plan_version_does_not_accept_old_links(tmp_path):
    _,store,context,payload,plan=fixture_store(tmp_path)
    draft=store.save_draft(context,payload,'причина',checklist=plan)
    updated=store.save_draft(context,payload,'причина',checklist=[{**plan[0],'instruction':'Изменённая инструкция'}])
    assert updated.id==draft.id and updated.version==2
    with pytest.raises(StoreConflict):store.get_checklist(context.browser_id,draft.id,1)
    with pytest.raises(StoreConflict):store.set_checklist_step(context.browser_id,draft.id,1,'step1',True)
    assert not store.get_checklist(context.browser_id,draft.id,2)['steps'][0]['completed']


def test_additive_migration_preserves_existing_draft(tmp_path):
    path,store,context,payload,_=fixture_store(tmp_path)
    draft=store.save_draft(context,payload,'причина')
    with store.connection() as db:
        db.execute('ALTER TABLE drafts DROP COLUMN selected_causes')
        db.execute('ALTER TABLE drafts DROP COLUMN checklist')
    migrated=Store(path)
    saved=migrated.get_draft(context,draft.id,1)
    assert saved.payload==payload and saved.selected_causes==[] and saved.checklist==[]
    assert migrated.list_checklists(context.browser_id)==[]
