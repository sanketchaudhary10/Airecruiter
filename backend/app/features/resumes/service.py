"""Storage-independent parse orchestration. No network clients or API keys."""
from datetime import date, datetime, timezone
from hashlib import sha256
from pathlib import PureWindowsPath
import uuid
from . import PARSER_VERSION, SCHEMA_VERSION
from .documents import extract, MAX_BYTES, DocumentError, SUPPORTED
from .models import ResumeRecord, Source, ParseMetadata
from .parser import parse
from .storage import ResumeStore


def validate_input(data, filename, default_region):
    from phonenumbers import SUPPORTED_REGIONS
    if default_region not in SUPPORTED_REGIONS:
        raise ValueError('Use a supported two-letter phone country code, such as US.')
    filename=PureWindowsPath(filename.replace('/', '\\')).name
    if not filename or '\x00' in filename:
        raise DocumentError('invalid_filename','A valid filename is required.')
    suffix=PureWindowsPath(filename).suffix.lower()
    if suffix not in SUPPORTED:
        raise DocumentError('unsupported_format','Supported formats are PDF, DOCX and TXT.')
    if not data or len(data)>MAX_BYTES:
        raise DocumentError('invalid_size','Resume must contain between 1 byte and 10 MB.')
    return filename,suffix


def parse_document(data: bytes, filename: str, *, as_of=None, default_region='US', ocr=False):
    """Parse without HTTP or persistence. The caller owns storage and access control."""
    filename,suffix=validate_input(data,filename,default_region)
    checksum=sha256(data).hexdigest()
    record_id=str(uuid.uuid5(uuid.NAMESPACE_URL,'resume-sha256:'+checksum))
    as_of=as_of or date.today()
    extraction=extract(data,filename,ocr=ocr)
    fields=parse(extraction,as_of,default_region)
    warnings=fields.pop('warnings')
    missing=fields.pop('missing_fields')
    status='needs_ocr' if extraction.needs_ocr else 'needs_review' if missing or warnings else 'parsed'
    record=ResumeRecord(id=record_id,schema_version=SCHEMA_VERSION,
        source=Source(filename=filename,sha256=checksum,size_bytes=len(data),format=suffix[1:],
                      stored_path=f'originals/{record_id}{suffix}'),
        raw_text='\n\n'.join(p.text for p in extraction.pages),pages=extraction.pages,
        parsing=ParseMetadata(parser_version=PARSER_VERSION,status=status,
                              created_at=datetime.now(timezone.utc).isoformat(),warnings=warnings,missing_fields=missing),
        **fields)
    record.source.stored_path=''
    return record


def ingest(data: bytes, filename: str, store: ResumeStore, *, as_of=None,
           default_region='US', ocr=False, reparse=False):
    filename,_=validate_input(data,filename,default_region)
    record_id=str(uuid.uuid5(uuid.NAMESPACE_URL,'resume-sha256:'+sha256(data).hexdigest()))
    with store.lock(record_id):
        existing=store.get(record_id)
        if existing and not reparse:
            return existing,False
        record=parse_document(data,filename,as_of=as_of,default_region=default_region,ocr=ocr)
        if existing:
            store.archive(existing)
        store.save(record,data)
        return record,existing is None
