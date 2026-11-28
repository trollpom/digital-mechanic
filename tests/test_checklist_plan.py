"""Exact sources, numeric bounds, engine scope and missing procedures for checklists."""
import asyncio
import copy
import json
from pathlib import Path

import pytest

from app.checklist import InspectionPlanner, validated_steps
from app.deepseek import ModelReply
from app.knowledge import KnowledgeBase
from app.store import StoreConflict

ROOT = Path(__file__).resolve().parents[1]
CAUSE = {"id": "selected-cause", "label": "Увеличен тепловой зазор в приводе клапанов", "check": "Измерить зазор", "origin": "manual"}
QUOTE = "Проверить или отрегулировать зазор в приводе клапанов первого цилиндра."
PARAMETERS = "Регулировку тепловых зазоров в клапанном механизме проводить на холодном двигателе или не ранее, чем через один час после его остановки в соответствии с порядком работы цилиндров 1-5-3-6-2-4. Нумерация цилиндров начинается от вентилятора. Величины зазоров между чашкой коромысла и торцом траверсы клапанов должны быть:  для впускных клапанов: 0,30 – 0,40 мм,  для выпускных клапанов: 0,40 – 0,50 мм."

@pytest.fixture
def knowledge():
    return KnowledgeBase(ROOT/'runtime'/'knowledge.sqlite3', ROOT/'input'/'manuals')

def candidates(knowledge):
    results = knowledge.search('ЯМЗ-536', 'тепловой зазор клапанов проверка регулировка', limit=24)
    return {s['id']: s for s in results}

def proposed():
    return [{"kind": "check", "subject": "зазор в приводе клапанов первого цилиндра", "source_id": "yamz-536-re:175:1", "quote": QUOTE,
             "parameters": [{"source_id": "yamz-536-re:173:1", "quote": PARAMETERS}]}]

def test_procedure_retains_ranges_conditions_and_exact_physical_sources(knowledge):
    steps = validated_steps(knowledge, 'ЯМЗ-536', CAUSE, candidates(knowledge), proposed())
    assert len(steps)==1
    assert 'один час' in steps[0]['instruction']
    assert '0,30 – 0,40 мм' in steps[0]['instruction'] and '0,40 – 0,50 мм' in steps[0]['instruction']
    assert [r['pdf_page'] for r in steps[0]['references']]==[175,173]
    assert all('#page=' in r['url'] for r in steps[0]['references'])

@pytest.mark.parametrize('change', ['number', 'unit', 'subject', 'foreign_engine', 'fabricated_page', 'description_only'])
def test_unsupported_work_or_numeric_parameter_is_rejected(knowledge, change):
    value=copy.deepcopy(proposed());engine='ЯМЗ-536'
    if change=='number': value[0]['parameters'][0]['quote']=PARAMETERS.replace('0,50', '0,80')
    if change=='unit': value[0]['parameters'][0]['quote']=PARAMETERS.replace('мм', 'см')
    if change=='subject': value[0]['subject']='уровень охлаждающей жидкости'
    if change=='foreign_engine': engine='ЯМЗ-236М2'
    if change=='fabricated_page': value[0]['source_id']='yamz-536-re:999:1'
    if change=='description_only': value[0]['quote']='Тепловые зазоры в клапанном механизме необходимы для герметичной посадки клапана на седло при тепловом расширении деталей привода клапанов во время работы двигателя.'
    assert validated_steps(knowledge,engine,CAUSE,candidates(knowledge),value)==[]

def test_incomplete_numeric_value_cannot_match_a_longer_value(knowledge):
    value=proposed();value[0]['parameters'][0]['quote']=PARAMETERS.replace('0,50 мм.', '0,5')
    assert validated_steps(knowledge,'ЯМЗ-536',CAUSE,candidates(knowledge),value)==[]

class Provider:
    def __init__(self, steps): self.steps=steps;self.calls=0
    async def complete(self, messages, tools):
        self.calls+=1
        return ModelReply({'content':json.dumps({'steps':self.steps},ensure_ascii=False)}, {})

def test_no_applicable_procedure_blocks_entire_partial_plan(knowledge):
    provider=Provider([]);planner=InspectionPlanner(knowledge,provider)
    with pytest.raises(StoreConflict, match='не найдена подтверждённая процедура'):
        asyncio.run(planner.plan('ЯМЗ-536',[{**CAUSE,'label':'Неизвестная причина'}]))
    assert provider.calls==2

def test_missing_model_does_not_fill_invented_generic_work(knowledge):
    with pytest.raises(StoreConflict):
        asyncio.run(InspectionPlanner(knowledge).plan('ЯМЗ-536',[{**CAUSE,'label':'Неизвестная причина'}]))


@pytest.mark.parametrize('field,value', [('kind', []), ('source_id', []), ('subject', {}), ('parameters', [None])])
def test_malformed_model_fields_cannot_crash_plan_validation(knowledge, field, value):
    request=proposed();request[0][field]=value
    assert validated_steps(knowledge,'ЯМЗ-536',CAUSE,candidates(knowledge),request)==[]


def test_model_only_selects_blocks_and_cannot_supply_numeric_text(knowledge):
    planner=InspectionPlanner(knowledge)
    sources=planner._sources('ЯМЗ-536',CAUSE)
    key=next(iter(sources))
    expanded=planner._expand_plan([{'kind':'check','source_id':key,'subject':'зазор','quote':'выдумано 999 мм','parameters':[]}],sources)
    assert expanded[0]['quote']==sources[key]['text']
    assert planner._expand_plan([{'source_id':'invented','parameters':[]}],sources)==[]


def test_audited_valve_procedure_is_complete_without_model(knowledge):
    steps=asyncio.run(InspectionPlanner(knowledge).plan('ЯМЗ-536',[CAUSE]))
    assert len(steps)==6
    assert 'момент затяжки' in steps[1]['action'] and 'зазоры впускных' in steps[3]['action']
    text=' '.join(s['instruction'] for s in steps)
    assert all(value in text for value in ['один час','0,30','0,50','73,54','50-55','верхней мертвой точки','120','герметичности'])
    assert all(s['references'] and s['cause_id']==CAUSE['id'] for s in steps)
    assert InspectionPlanner(knowledge)._audited_valve_plan('ЗМЗ-40905.10',CAUSE)==[]


def test_audited_procedure_keeps_different_engine_parameters(knowledge):
    steps=asyncio.run(InspectionPlanner(knowledge).plan('ЯМЗ-236М2',[CAUSE]))
    text=' '.join(s['instruction'] for s in steps)
    assert len(steps)==5 and '120 - 150 Н·м' in text and '0,25 - 0,30 мм' in text
    assert '0,20-0,40 мм' in text and '15 минут' in text
    assert '73,54' not in text and all(r['manual']=='236.01.01 РК' for s in steps for r in s['references'])
