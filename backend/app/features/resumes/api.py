"""Resume API with authenticated recruitment operations and public static metadata."""
import os
from datetime import date
from pathlib import Path
from fastapi import FastAPI, APIRouter, Depends, Request, File, UploadFile, Query, HTTPException
from fastapi.responses import JSONResponse, HTMLResponse
from fastapi.concurrency import run_in_threadpool
from . import PARSER_VERSION
from .documents import MAX_BYTES, DocumentError
from .models import ResumeRecord
from .service import ingest, parse_document
from .contracts import CandidateDocument, ParseResponse, candidate_document
from .storage import LocalResumeStore, StoreBusy
from .upload import MemoryUploadRoute
from app.core.auth import Recruiter, get_current_recruiter
from app.core.cors import configure_cors


async def check_body_size(request: Request):
    length=request.headers.get('content-length')
    if length:
        try:
            size=int(length)
        except ValueError:
            raise HTTPException(400,'Invalid Content-Length.') from None
        if size<0:
            raise HTTPException(400,'Invalid Content-Length.')
        if size>MAX_BYTES+128*1024:
            raise HTTPException(413,'Upload exceeds the supported request size.')


def create_router(data_dir=None, *, store=None, ui_path='/resumes/ui'):
    router=APIRouter(tags=['resumes'],dependencies=[Depends(check_body_size)],route_class=MemoryUploadRoute)
    protected=APIRouter(dependencies=[Depends(get_current_recruiter)],route_class=MemoryUploadRoute)
    store=store if store is not None else LocalResumeStore(data_dir or os.environ.get('RESUME_DATA_DIR','resume_data'))
    @router.get(ui_path,response_class=HTMLResponse,include_in_schema=False)
    def home():
        return Path(__file__).with_name('upload.html').read_text(encoding='utf-8')

    @router.get('/resumes/health')
    def health():
        return {'status':'ok','parser_version':PARSER_VERSION,'mode':'local_only'}

    @protected.post('/resumes',response_model=ResumeRecord,status_code=201)
    async def upload(recruiter: Recruiter, file: UploadFile=File(...),default_region: str=Query('US',min_length=2,max_length=2),
                     ocr: bool=False,reparse: bool=False):
        try:
            data=await file.read(MAX_BYTES+1)
            if len(data)>MAX_BYTES:
                raise HTTPException(413,'Resume exceeds 10 MB.')
            record,created=await run_in_threadpool(ingest,data,file.filename or '',store.for_owner(recruiter.id),
                         default_region=default_region.upper(),ocr=ocr,reparse=reparse)
            return JSONResponse(status_code=201 if created else 200,content=record.model_dump(mode='json'))
        except StoreBusy as exc:
            raise HTTPException(409,str(exc)) from None
        except DocumentError as exc:
            raise HTTPException(422,{'code':exc.code,'message':str(exc)}) from None
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from None
        finally:
            await file.close()

    @protected.get('/resumes')
    def list_resumes(recruiter: Recruiter, offset: int=Query(0,ge=0),limit: int=Query(50,ge=1,le=200)):
        return store.for_owner(recruiter.id).list(offset,limit)

    @protected.get('/resumes/{resume_id}',response_model=ResumeRecord)
    def get_resume(resume_id: str, recruiter: Recruiter):
        try:
            record=store.for_owner(recruiter.id).get(resume_id)
        except ValueError:
            raise HTTPException(400,'Invalid resume ID.') from None
        if record is None:
            raise HTTPException(404,'Resume not found.')
        return record

    @router.get('/schema')
    def schema():
        return ResumeRecord.model_json_schema()

    @protected.post('/api/v1/parse',response_model=ParseResponse)
    async def parse_upload(recruiter: Recruiter, file: UploadFile=File(...), persist: bool=False,
                           reparse: bool=False, ocr: bool=False,
                           default_region: str=Query('US',min_length=2,max_length=2),
                           as_of: date | None=None):
        """Parse one file. Stateless by default; persistence is explicitly optional."""
        try:
            if reparse and not persist:
                raise HTTPException(422,{'code':'invalid_options','message':'reparse requires persist=true.'})
            data=await file.read(MAX_BYTES+1)
            if len(data)>MAX_BYTES:
                raise HTTPException(413,{'code':'file_too_large','message':'Resume exceeds 10 MB.'})
            options=dict(as_of=as_of,default_region=default_region.upper(),ocr=ocr)
            if persist:
                record,created=await run_in_threadpool(ingest,data,file.filename or '',store.for_owner(recruiter.id),reparse=reparse,**options)
            else:
                record=await run_in_threadpool(parse_document,data,file.filename or '',**options)
                created=False
            result=ParseResponse(persisted=persist,created=created,document=candidate_document(record),
                diagnostics_url=f'/api/v1/resumes/{record.id}/diagnostics' if persist else None)
            return JSONResponse(status_code=201 if created else 200,content=result.model_dump(mode='json'))
        except StoreBusy as exc:
            raise HTTPException(409,{'code':'store_busy','message':str(exc)}) from None
        except DocumentError as exc:
            raise HTTPException(422,{'code':exc.code,'message':str(exc)}) from None
        except ValueError as exc:
            raise HTTPException(422,{'code':'invalid_input','message':str(exc)}) from None
        finally:
            await file.close()

    @protected.get('/api/v1/resumes')
    def application_list(recruiter: Recruiter, offset: int=Query(0,ge=0),limit: int=Query(50,ge=1,le=200)):
        return store.for_owner(recruiter.id).list(offset,limit)

    @protected.get('/api/v1/resumes/{resume_id}',response_model=CandidateDocument)
    def application_record(resume_id: str, recruiter: Recruiter):
        return candidate_document(get_resume(resume_id, recruiter))

    @protected.get('/api/v1/resumes/{resume_id}/diagnostics',response_model=ResumeRecord)
    def diagnostics(resume_id: str, recruiter: Recruiter):
        return get_resume(resume_id, recruiter)

    @router.get('/api/v1/schema')
    def application_schema():
        return CandidateDocument.model_json_schema()

    router.include_router(protected)
    return router


def create_app(data_dir=None, *, store=None, allowed_origins=None):
    """Standalone local testing app; shared backend imports create_router instead."""
    app=FastAPI(title='Local Resume Parser',version=PARSER_VERSION,redoc_url=None)
    store=store if store is not None else LocalResumeStore(data_dir or os.environ.get('RESUME_DATA_DIR','resume_data'))
    app.state.store=store
    configure_cors(app, allowed_origins)
    app.include_router(create_router(store=store,ui_path='/'))
    @app.get('/health')
    def health():
        return {'status':'ok','parser_version':PARSER_VERSION,'mode':'local_only'}
    return app


app=create_app()
