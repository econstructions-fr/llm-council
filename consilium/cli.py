import argparse
import json
from .models import Intake, encoded
from .store import Store
from .controller import Controller
from .workers import SocketWorkers


def main():
    parser=argparse.ArgumentParser(prog='consilium');parser.add_argument('--db',default='data/consilium.sqlite');parser.add_argument('--owner',default='local-owner')
    sub=parser.add_subparsers(dest='command',required=True);sub.add_parser('list');sub.add_parser('start').add_argument('intake');sub.add_parser('create').add_argument('intake')
    for name in ('status','cancel','pause','resume','result'):sub.add_parser(name).add_argument('run')
    derived=sub.add_parser('resynthesize');derived.add_argument('parent');derived.add_argument('request_id')
    recovery=sub.add_parser('reconcile-missing')
    recovery.add_argument('run');recovery.add_argument('stage');recovery.add_argument('author',choices=('codex','claude'))
    recovery.add_argument('--decision-id',required=True)
    for bound in ('fence','calls','attempt-fence'):
        recovery.add_argument('--expected-'+bound,type=int,required=True)
    recovery.add_argument('--extend-seconds',type=int,default=0)
    recovery.add_argument('--renewal-decision-id',help='New explicit owner repair instruction; one bounded renewal per ID')
    recovery.add_argument('--confirm-worker-stopped',action='store_true')
    recovery.add_argument('--confirm-no-receipt',action='store_true')
    args=parser.parse_args();store=Store(args.db)
    if args.command in ('create','start'):
        with open(args.intake) as f:intake=Intake.model_validate(json.load(f))
        run=store.create(args.owner,intake);state=store.read(run,args.owner)['state']
        result=Controller(store,SocketWorkers()).execute(run,args.owner) if args.command=='start' and state=='CREATED' else {'run_id':run,'state':state}
    elif args.command=='reconcile-missing':
        result=store.reconcile_missing(args.run,args.owner,decision_id=args.decision_id,
            stage=args.stage,author=args.author,expected_fence=args.expected_fence,
            expected_calls=args.expected_calls,expected_attempt_fence=args.expected_attempt_fence,
            worker_stopped=args.confirm_worker_stopped,no_receipt=args.confirm_no_receipt,
            extend_seconds=args.extend_seconds,renewal_decision_id=args.renewal_decision_id)
    elif args.command=='resynthesize':
        from .derive import resynthesize
        result={'run_id':resynthesize(store,args.parent,args.owner,args.request_id)}
    elif args.command=='list':result=store.list(args.owner)
    elif args.command=='status':result=store.read(args.run,args.owner)
    elif args.command in ('cancel','pause'):
        store.stop(args.run,args.owner,'CANCELLED' if args.command=='cancel' else 'PAUSED');result=store.read(args.run,args.owner)
    elif args.command=='resume':result=Controller(store,SocketWorkers()).execute(args.run,args.owner)
    else:
        row=store.read(args.run,args.owner);result=store.artifact(args.run,args.owner,'result','controller') if row['state']=='READY' else {'state':row['state'],'error':'NOT_READY'}
    print(encoded(result).decode())


if __name__=='__main__':main()
