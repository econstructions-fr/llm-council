"""Owner-scoped resynthesis child: preserve sealed research, request new verdicts."""
from .models import Intake, digest
from .protocol import Protocol, AUTHORS, SCHEMAS
from .store import Conflict


def resynthesize(store, parent, owner, request_id):
    original=store.read(parent,owner)
    if original['state']!='READY':raise Conflict('resynthesis requires a finalized parent')
    source=Protocol(store,parent,owner);items=[]
    for stage in ('independent','crosswalk','questions','coverage','answers','review','debate1','debate2'):
        authors=AUTHORS if stage in SCHEMAS else ('controller',)
        for author in authors:
            body=store.artifact(parent,owner,stage,author)
            if body is None:continue
            if stage in SCHEMAS:source.validate(stage,author,body)
            items.append((stage,author,body))
    intake=Intake.model_validate(original['intake'])
    intake.request_id=request_id;intake.parent_run=parent
    intake.contamination='Resynthesis of finalized parent; earlier independent stages are reused with provenance, not repeated.'
    intake=Intake.model_validate(intake.model_dump())
    child=store.create(owner,intake)
    if store.artifact(child,owner,'parent_feedback','controller'):return child
    token,fence=store.claim(child,owner)
    try:
        imported=[]
        store.put(child,token,fence,'snapshot','controller',{'prompt_hash':digest(intake.prompt),
                  'source_hash':digest([s.model_dump() for s in intake.sources]),'policy':'ac-1',
                  'contamination':intake.contamination,'budget':intake.max_calls})
        for stage,author,body in items:
            h=store.put(child,token,fence,stage,author,body)
            imported.append({'stage':stage,'author':author,'hash':h})
        # Revalidate imported author output against the identical immutable prompt/source/catalogue.
        p=Protocol(store,child,owner)
        for item in imported:
            if item['stage'] in SCHEMAS:p.validate(item['stage'],item['author'],p.get(item['stage'],item['author']))
        store.put(child,token,fence,'parent_feedback','controller',{
            'parent_run':parent,'parent_result_hash':digest(store.artifact(parent,owner,'result','controller')),
            'author_verdicts':Protocol(store,parent,owner).pair('verdict'),
            'reused_artifacts':imported,'new_independent_pass':False})
        store.advance(child,token,fence,'SYNTHESIS')
    finally:store.release(child,token,fence)
    return child
