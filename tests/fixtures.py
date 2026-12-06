"""Synthetic responses only: never registered as production workers."""
import hashlib
from consilium.models import Intake


def intake(key='fixture'):
    text='Synthetic brief: an offline event desk needs deduplication, deletion and an immutable audit. Retention requirements conflict; do not silently choose.'
    return Intake(request_id=key,prompt=text,goal='Design an event desk',scope='Architecture only',
                  exclusions='No implementation, personal data or paid services',deliverables='Questions and candidate',
                  constraints='Offline operation and append-only audit',criteria='Preserve conflict and unique requirements',
                  profile='architecture',origin={'client':'cli','conversation_ref':'synthetic-origin','delivery_capability':'pull'},
                  sources=[{'ref':'synthetic:brief','revision':'1','observed_at':'2026-01-01T00:00:00Z','classification':'synthetic','text':text,'sha256':hashlib.sha256(text.encode()).hexdigest()}])


class SyntheticWorkers:
    def __init__(self):self.calls=[];self.contexts=[]
    def call(self,author,c,cancelled,deadline):
        self.calls.append((author,c['stage']));self.contexts.append(c)
        stage=c['stage']
        if stage=='independent':
            questions=[{'code':'Q1','text':'How to deduplicate offline retries?','preliminary_answer':'Stable idempotency key'},
                       {'code':'Q2','text':'Delete records immediately?' if author=='codex' else 'Keep audit immutable?', 'preliminary_answer':'Conflicting retention rules require a decision'}]
            payload={'summary':'Synthetic proposal','questions':questions}
        elif stage=='crosswalk':
            payload={'groups':[{'origins':['codex:Q1','claude:Q1'],'rationale':'Equivalent retry question'},
                               {'origins':['codex:Q2'],'rationale':'Unique deletion concern'},
                               {'origins':['claude:Q2'],'rationale':'Unique audit concern'}], 'coverage_confirmed':True}
        elif stage=='coverage':payload={'covered_ids':[q['final_id'] for q in c['questions']],'coverage_confirmed':True,'objections':[]}
        elif stage=='answers':
            payload={'answers':[{'final_id':q['final_id'],'tag':'PROPOSAL' if n==0 else 'VERIFY','text':'Stable keys' if n==0 else 'Retention needs clarification',
                       'refs':['synthetic:brief'],'assumptions':['No target execution'],'verification_state':'proposed' if n==0 else 'unverified'} for n,q in enumerate(c['questions'])]}
        elif stage in ('review','debate1','debate2'):
            payload={'reviews':[{'final_id':q['final_id'],'target_hash':c['target_hash'],'verdict':'MERGED_OK' if n==0 else ('VERIFY' if author=='codex' else 'DISCUSS'),
                       'reason':'Unresolved retention conflict' if n else 'Compatible proposal','amendment':'Keep conflict explicit' if n else ''} for n,q in enumerate(c['questions'])]}
        else:
            payload={'candidate_hash':c['candidate_hash'],'verdict':'VERIFY','reason':'Retention unresolved','integration_plan':'Separate implementation approval',
                     'acceptance':'Replay offline retries and resolve retention','rollback':'Keep previous release','decisions_needed':['Resolve retention conflict']}
        return {'provider':author,'model':f'synthetic-{author}','identity_evidence':'synthetic_fixture','cli_version':'fixture-1','payload':payload,'duration_ms':1,'usage':{},'session_fresh':True}
