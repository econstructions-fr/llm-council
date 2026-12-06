"""Private Unix-socket API: socket DAC/SSH authenticates a single owner."""
import os
from pathlib import Path
import threading
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict
from .models import Intake
from .store import Store, Conflict
from .controller import Controller
from .workers import SocketWorkers

OWNER='local-owner'


def create_app(store=None, worker=None, static=None):
    app=FastAPI(title='Agent Consilium',docs_url=None,redoc_url=None,openapi_url=None)
    store=store or Store(os.environ.get('CONSILIUM_DB','/var/lib/agent-consilium/runs.sqlite'))
    controller=Controller(store,worker or SocketWorkers());lock=threading.Lock();active=set()

    @app.middleware('http')
    async def boundary(request:Request, call_next):
        if request.headers.get('host','').split(':')[0] not in ('localhost','127.0.0.1','testserver'):return JSONResponse({'detail':'invalid host'},status_code=403)
        if request.headers.get('origin') not in (None,'http://localhost:8765','http://127.0.0.1:8765'):return JSONResponse({'detail':'invalid origin'},status_code=403)
        if request.method not in ('GET','HEAD') and request.headers.get('x-consilium-client')!='1':return JSONResponse({'detail':'client header required'},status_code=403)
        response=await call_next(request)
        response.headers['Cache-Control']='no-store';response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Content-Security-Policy']="default-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        return response

    @app.exception_handler(Conflict)
    async def conflict(request,exc):return JSONResponse({'detail':str(exc)},status_code=409)

    @app.exception_handler(KeyError)
    async def missing(request,exc):return JSONResponse({'detail':'run not found'},status_code=404)

    def launch(run):
        with lock:
            if run in active:raise Conflict('already running')
            active.add(run)
        def execute():
            try:controller.execute(run,OWNER)
            finally:
                with lock:active.discard(run)
        threading.Thread(target=execute,daemon=True).start()

    @app.get('/health')
    def health():return {'status':'ok','service':'Agent Consilium','protocol':'ac-1','worker_readiness':'separate-preflight'}

    @app.get('/api/runs')
    def listing():return store.list(OWNER)

    @app.post('/api/runs',status_code=201)
    def start(intake:Intake):
        run=store.create(OWNER,intake)
        if store.read(run,OWNER)['state']=='CREATED':
            try:launch(run)
            except Conflict:pass
        return {'run_id':run}

    @app.get('/api/runs/{run}')
    def status(run:str):return store.read(run,OWNER)

    @app.post('/api/runs/{run}/cancel')
    def cancel(run:str):
        store.stop(run,OWNER);return store.read(run,OWNER)

    @app.post('/api/runs/{run}/pause')
    def pause(run:str):
        store.stop(run,OWNER,'PAUSED');return store.read(run,OWNER)

    @app.post('/api/runs/{run}/resume')
    def resume(run:str):
        if store.read(run,OWNER)['state'] in ('READY','CANCELLED'):raise Conflict('terminal run')
        launch(run);return {'run_id':run}

    @app.get('/api/runs/{run}/result')
    def result(run:str):
        if store.read(run,OWNER)['state']!='READY':raise HTTPException(409,'result is not ready')
        return store.artifact(run,OWNER,'result','controller')

    class Ack(BaseModel):
        model_config=ConfigDict(extra='forbid')
        origin:dict
        result_hash:str

    @app.post('/api/runs/{run}/ack')
    def ack(run:str,body:Ack):
        store.acknowledge(run,OWNER,body.origin,body.result_hash);return {'acknowledged':True}

    directory=Path(static) if static else Path(__file__).parent.parent/'frontend/dist'
    if directory.is_dir():
        app.mount('/assets',StaticFiles(directory=directory/'assets'),name='assets')
        @app.get('/')
        def panel():return FileResponse(directory/'index.html')
    return app
