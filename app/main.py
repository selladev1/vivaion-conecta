"""Vivaion Conecta: demo-only ASGI application, isolated from academic accounts."""
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import threading
import time
from collections import OrderedDict, deque
import math
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ConfigDict, field_validator
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.gzip import GZipMiddleware
from .ai import LocalInterpreter
from .search import search_catalog, public_profile
from .storage import Repository
from .taxonomy import TOPICS, PROFESSIONS, AUDIENCES, interpret_rules, privacy_violation

ROOT=Path(__file__).resolve().parent.parent
_STAGING_RELEASE_IDENTITY_PATH=Path('/etc/vivaion-staging/release-identities/vivaion-conecta.json')
_RELEASE_IDENTITY_FIELDS=frozenset({'project_id','release_id','commit_sha','artifact_sha256','project_manifest_sha256'})
_HEX40=re.compile(r'^[0-9a-f]{40}$')
_HEX64=re.compile(r'^[0-9a-f]{64}$')

def load_release_identity(path, *, require_staging=False):
    """Read a bounded immutable sidecar without following links or accepting races."""
    if not path:
        return None
    identity_path=Path(path)
    try:
        if require_staging:
            if identity_path != _STAGING_RELEASE_IDENTITY_PATH:
                raise ValueError
            for directory in (Path('/etc'),
                              Path('/etc/vivaion-staging'),
                              identity_path.parent):
                info=directory.lstat()
                if (not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or
                        info.st_mode & 0o022):
                    raise ValueError
        info=identity_path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_size>4096 or info.st_nlink!=1 or
                (require_staging and (info.st_uid!=0 or info.st_mode & 0o022))):
            raise ValueError
        fd=os.open(identity_path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        try:
            opened=os.fstat(fd)
            if (not stat.S_ISREG(opened.st_mode) or
                    (opened.st_dev,opened.st_ino)!=(info.st_dev,info.st_ino) or
                    opened.st_size>4096 or opened.st_nlink!=1 or
                    (require_staging and (opened.st_uid!=0 or opened.st_mode & 0o022))):
                raise ValueError
            raw=os.read(fd,4097)
        finally:
            os.close(fd)
        if len(raw)>4096:
            raise ValueError
        value=json.loads(raw)
    except (OSError,UnicodeError,ValueError,TypeError):
        raise RuntimeError('RELEASE_IDENTITY_PATH must name a valid immutable release identity') from None
    if (not isinstance(value,dict) or set(value)!=_RELEASE_IDENTITY_FIELDS or
            value.get('project_id')!='vivaion-conecta' or
            not isinstance(value.get('release_id'),str) or not _HEX64.fullmatch(value['release_id']) or
            not isinstance(value.get('commit_sha'),str) or not _HEX40.fullmatch(value['commit_sha']) or
            not isinstance(value.get('artifact_sha256'),str) or not _HEX64.fullmatch(value['artifact_sha256']) or
            not isinstance(value.get('project_manifest_sha256'),str) or not _HEX64.fullmatch(value['project_manifest_sha256'])):
        raise RuntimeError('RELEASE_IDENTITY_PATH has an invalid release identity')
    return value

class StrictModel(BaseModel):
    model_config=ConfigDict(extra='forbid')

class SearchInput(StrictModel):
    query:str=Field(default='',max_length=600)
    profession:str=Field(default='',max_length=20)
    city:str=Field(default='',max_length=80)
    mode:Literal['','online','presencial']=''
    audience:str=Field(default='',max_length=20)
    topics:list[str]=Field(default_factory=list,max_length=5)
    page:int=Field(default=1,ge=1,le=10000)
    page_size:int=Field(default=12,ge=1,le=24)
    accepting:bool=False
    # One page-level privacy choice, never an approval for a suggested topic.
    allow_ai:bool=False
    ai_opt_out:bool=False
    @field_validator('query')
    @classmethod
    def no_pii(cls,v):
        if privacy_violation(v): raise ValueError('Use apenas uma queixa ficticia, sem documentos, telefones ou e-mail')
        return v.strip()
    @field_validator('profession')
    @classmethod
    def known_profession(cls,v):
        if v and v not in PROFESSIONS: raise ValueError('Unknown profession')
        return v
    @field_validator('audience')
    @classmethod
    def known_audience(cls,v):
        if v and v not in AUDIENCES: raise ValueError('Unknown audience')
        return v
    @field_validator('topics')
    @classmethod
    def known_topics(cls,v):
        if any(t not in TOPICS for t in v): raise ValueError('Unknown topic')
        return list(dict.fromkeys(v))

class InterpretInput(StrictModel):
    query:str=Field(min_length=2,max_length=600)
    consent:bool=False
    @field_validator('query')
    @classmethod
    def no_pii(cls,v): return SearchInput.no_pii(v)

class DemoLogin(StrictModel):
    user_id:str=Field(pattern=r'^demo-\d{3}$')

class ProfileUpdate(StrictModel):
    headline:str=Field(min_length=3,max_length=120)
    bio:str=Field(min_length=20,max_length=1000)
    topics:list[str]=Field(min_length=1,max_length=5)
    accepting:bool
    @field_validator('headline','bio',mode='before')
    @classmethod
    def safe_demo_text(cls,v):
        if not isinstance(v,str): raise ValueError('Text required')
        if privacy_violation(v): raise ValueError('Real contact or document data is not accepted in the demo')
        return v.strip()
    @field_validator('topics')
    @classmethod
    def valid_topics(cls,v): return SearchInput.known_topics(v)

class RateLimiter:
    def __init__(self):
        self.salt=secrets.token_bytes(32)
        self.buckets=OrderedDict()
        self.lock=threading.Lock()
    def allow(self,client,route,limit):
        key=hmac.new(self.salt,(client+'|'+route).encode(),hashlib.sha256).digest()
        now=time.monotonic()
        with self.lock:
            # Touch order tracks the most recently used bucket, bounding memory.
            while self.buckets:
                old_key,old_values=next(iter(self.buckets.items()))
                if old_values and old_values[-1]>now-60: break
                self.buckets.pop(old_key)
            if key not in self.buckets and len(self.buckets)>=2048: return False
            values=self.buckets.setdefault(key,deque())
            self.buckets.move_to_end(key)
            while values and values[0]<=now-60: values.popleft()
            if len(values)>=limit: return False
            values.append(now)
            return True

class GuardMiddleware(BaseHTTPMiddleware):
    def __init__(self,app,origins,secure,limiter):
        super().__init__(app)
        self.origins=origins
        self.secure=secure
        self.limiter=limiter
    async def dispatch(self,request,call_next):
        if request.method in ('POST','PUT','PATCH','DELETE'):
            if request.headers.get('origin') not in self.origins:
                return JSONResponse({'detail':'Origem nao autorizada'},403,headers={'Cache-Control':'no-store'})
            if request.headers.get('x-conecta-request')!='demo':
                return JSONResponse({'detail':'Cabecalho de requisicao ausente'},403)
            if request.headers.get('content-type','').split(';')[0]!='application/json':
                return JSONResponse({'detail':'Use application/json'},415)
            total=0
            chunks=[]
            async for chunk in request.stream():
                total+=len(chunk)
                if total>16384:
                    return JSONResponse({'detail':'Corpo muito grande'},413)
                chunks.append(chunk)
            request._body=b''.join(chunks)
        if request.url.path.startswith('/api/'):
            client=request.client.host if request.client else 'unknown'
            group='ai' if request.url.path=='/api/interpret' else 'login' if request.url.path=='/api/demo/session' else 'api'
            limit={'ai':6,'login':15,'api':180}[group]
            if not self.limiter.allow(client,group,limit):
                return JSONResponse({'detail':'Muitas solicitacoes. Tente novamente em um minuto.'},429,headers={'Retry-After':'60','Cache-Control':'no-store'})
        response=await call_next(request)
        response.headers['X-Robots-Tag']='noindex, nofollow, noarchive'
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['X-Frame-Options']='DENY'
        response.headers['Permissions-Policy']='camera=(), microphone=(), geolocation=()'
        response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; font-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; object-src 'none'"
        if request.url.path.startswith('/assets/'):
            response.headers['Cache-Control']='private, max-age=3600, must-revalidate'
        else:
            response.headers['Cache-Control']='no-store'
        if self.secure: response.headers['Strict-Transport-Security']='max-age=86400'
        return response

def create_app(db_path=None,environment=None,ai_enabled=None,access_token=None,release_identity_path=None):
    env=environment or os.getenv('APP_ENV','development')
    if env not in ('development','test','staging'):
        raise RuntimeError('Demo is not approved for production; APP_ENV must be development, test or staging')
    origin_list=[o.strip().rstrip('/') for o in os.getenv('APP_ORIGINS','http://127.0.0.1:8080,http://localhost:8080').split(',') if o.strip()]
    identity_path=release_identity_path if release_identity_path is not None else os.getenv('RELEASE_IDENTITY_PATH','') or (_STAGING_RELEASE_IDENTITY_PATH if env=='staging' else '')
    identity=load_release_identity(identity_path,require_staging=(env=='staging' and release_identity_path is None))
    if env=='staging' and (not origin_list or any(urlparse(o).scheme!='https' or not urlparse(o).netloc or urlparse(o).path not in ('','/') for o in origin_list) or identity is None):
        raise RuntimeError('Staging requires exact HTTPS APP_ORIGINS and RELEASE_IDENTITY_PATH')
    repository=Repository(db_path or os.getenv('DATABASE_PATH',str(ROOT/'var'/'conecta-demo.sqlite3')))
    ai_timeout=float(os.getenv('OLLAMA_TIMEOUT_SECONDS','14.0'))
    if not math.isfinite(ai_timeout) or ai_timeout<1 or ai_timeout>18:
        raise RuntimeError('OLLAMA_TIMEOUT_SECONDS must be between 1 and 18')
    ai=LocalInterpreter(enabled=ai_enabled if ai_enabled is not None else os.getenv('OLLAMA_ENABLED','false').lower()=='true',url=os.getenv('OLLAMA_URL','http://127.0.0.1:11434'),model=os.getenv('OLLAMA_MODEL','qwen2.5:1.5b'),timeout=ai_timeout)
    app=FastAPI(title='Vivaion Conecta - demo',docs_url=None,redoc_url=None,openapi_url=None)
    app.state.repository=repository
    app.state.ai=ai
    app.state.release_identity=identity
    app.state.limiter=RateLimiter()
    app.state.searches=0
    app.add_middleware(GZipMiddleware,minimum_size=800)
    app.add_middleware(GuardMiddleware,origins=set(origin_list),secure=env=='staging',limiter=app.state.limiter)

    # Pydantic's default error response echoes supplied input. Do not echo health text.
    from fastapi.exceptions import RequestValidationError
    @app.exception_handler(RequestValidationError)
    async def validation_error(request,exc):
        return JSONResponse({'detail':'Confira os campos. Use somente dados ficticios e nao informe documentos, telefones ou e-mail.'},422)

    def session(request):
        value=request.cookies.get('conecta_session','')
        found=repository.session_get(hashlib.sha256(value.encode()).hexdigest()) if value else None
        if not found: raise HTTPException(401,'Entre em uma conta de demonstracao')
        return found
    def csrf_session(request):
        data=session(request)
        if not hmac.compare_digest(data['csrf'],request.headers.get('x-csrf-token','')):
            raise HTTPException(403,'Token CSRF invalido')
        return data

    @app.get('/healthz')
    def health(): return {'status':'ok','mode':'demo','profiles':len(repository.catalog())}

    @app.get('/api/release-version')
    def release_version():
        if identity is None:
            raise HTTPException(404,'Release identity is not installed')
        return dict(identity)

    @app.get('/api/catalog')
    def catalog():
        return {'professions':PROFESSIONS,'audiences':AUDIENCES,'topics':{k:{'label':v['label'],'professions':v['professions']} for k,v in TOPICS.items()},'cities':sorted({p['city']+' / '+p['state'] for p in repository.catalog()}),'demo':True,'ai_enabled':ai.enabled,'count':len(repository.catalog())}

    @app.post('/api/search')
    async def search(data:SearchInput):
        app.state.searches+=1
        values=data.model_dump()
        # Automatic local fallback only after deterministic rules miss. Keep accepting the
        # legacy field from existing clients, but no per-search toggle is required.
        values.pop('allow_ai',None)
        ai_opt_out=values.pop('ai_opt_out')
        interpretation=interpret_rules(data.query)
        # Deterministic evidence always wins. The local model is only a bounded fallback
        # for an otherwise unclear free-text search, never for manual filters or safety text.
        if (data.query and not ai_opt_out and not data.topics and not data.profession
                and interpretation['source']!='safety_notice'
                and not interpretation['topics'] and not interpretation['professions']):
            interpretation=await ai.interpret(data.query,True)
        return search_catalog(repository.catalog(),interpretation=interpretation,**values)

    @app.post('/api/interpret')
    async def interpret(data:InterpretInput):
        return await ai.interpret(data.query,data.consent)

    @app.get('/api/professionals/{profile_id}')
    def get_profile(profile_id:str):
        profile=repository.get(profile_id)
        if not profile: raise HTTPException(404,'Perfil nao encontrado')
        return public_profile(profile)

    @app.get('/api/demo/accounts')
    def demo_accounts():
        return {'accounts':[{'id':p['id'],'name':p['name'],'profession':p['profession'],'email':p['email']} for p in repository.catalog()]}

    @app.post('/api/demo/session')
    def demo_login(data:DemoLogin,response:Response):
        profile=repository.get(data.user_id)
        if not profile or not profile['is_demo']: raise HTTPException(404,'Conta de demonstracao nao encontrada')
        raw=secrets.token_urlsafe(32)
        csrf=secrets.token_urlsafe(32)
        repository.session_create(hashlib.sha256(raw.encode()).hexdigest(),data.user_id,csrf)
        response.set_cookie('conecta_session',raw,max_age=3600,httponly=True,secure=env=='staging',samesite='strict',path='/')
        return {'profile':public_profile(profile),'csrf':csrf,'demo':True}

    @app.get('/api/session')
    def current_session(request:Request):
        current=session(request)
        return {'profile':public_profile(repository.get(current['user_id'])),'csrf':current['csrf'],'demo':True}

    @app.patch('/api/me/profile')
    def update_profile(data:ProfileUpdate,request:Request):
        current=csrf_session(request)
        profile=repository.get(current['user_id'])
        if any(profile['profession'] not in TOPICS[t]['professions'] for t in data.topics):
            raise HTTPException(422,'Selecione temas compativeis com a profissao do perfil de teste')
        result=repository.update(current['user_id'],data.model_dump())
        return {'profile':public_profile(result)}

    @app.post('/api/logout')
    def logout(request:Request,response:Response):
        csrf_session(request)
        raw=request.cookies.get('conecta_session','')
        repository.session_delete(hashlib.sha256(raw.encode()).hexdigest())
        response.delete_cookie('conecta_session',path='/',httponly=True,secure=env=='staging',samesite='strict')
        return {'ok':True}

    app.mount('/assets',StaticFiles(directory=ROOT/'public'/'assets'),name='assets')
    @app.get('/robots.txt')
    def robots(): return Response('User-agent: *\nDisallow: /\n',media_type='text/plain')
    @app.get('/')
    def index(): return FileResponse(ROOT/'public'/'index.html')
    return app
