"""A local document collection: one validated JSON document per resume upload."""
from contextlib import contextmanager
from pathlib import Path
import json
import os
import tempfile
import uuid
from typing import Protocol, ContextManager
from .models import ResumeRecord


class ResumeStore(Protocol):
    """Implement this boundary for a future database/object-storage adapter."""
    def for_owner(self, owner_id: uuid.UUID) -> 'ResumeStore': ...
    def lock(self, record_id: str) -> ContextManager: ...
    def get(self, record_id: str) -> ResumeRecord | None: ...
    def save(self, record: ResumeRecord, original: bytes) -> None: ...
    def archive(self, record: ResumeRecord) -> None: ...
    def list(self, offset: int = 0, limit: int = 50) -> dict: ...


class StoreBusy(ValueError):
    pass


def write_atomic(path: Path, content: bytes):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.write-',dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd,'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary,path)
    finally:
        if temporary.exists(): temporary.unlink()


def valid_id(value):
    try:
        if str(uuid.UUID(value)) != value:
            raise ValueError
    except (ValueError,TypeError,AttributeError):
        raise ValueError('Invalid resume ID.') from None
    return value


class LocalResumeStore:
    def __init__(self, root='resume_data'):
        self.root=Path(root).absolute()
        self.documents=self.root/'resumes'
        self.originals=self.root/'originals'

    def for_owner(self, owner_id: uuid.UUID) -> 'LocalResumeStore':
        """API namespace only; never fall back to the unassigned legacy collection."""
        if not isinstance(owner_id, uuid.UUID):
            raise ValueError('A verified recruiter UUID is required.')
        return LocalResumeStore(self.root / str(owner_id))

    @contextmanager
    def lock(self, record_id):
        valid_id(record_id)
        path=self.root/'locks'/(record_id+'.lock')
        path.parent.mkdir(parents=True,exist_ok=True)
        try:
            fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        except FileExistsError:
            raise StoreBusy('This resume is already being processed, or a stale lock needs review.') from None
        os.close(fd)
        try:
            yield
        finally:
            path.unlink()

    def get(self, record_id):
        path=self.documents/(valid_id(record_id)+'.json')
        if not path.is_file(): return None
        return ResumeRecord.model_validate_json(path.read_text(encoding='utf-8'))

    def archive(self, record: ResumeRecord):
        write_atomic(self.root/'history'/record.id/(uuid.uuid4().hex+'.json'),record.model_dump_json(indent=2).encode('utf-8'))

    def save(self, record: ResumeRecord, original: bytes):
        valid_id(record.id)
        # Original name is metadata only, never a path component.
        suffix='.'+record.source.format
        original_path=self.originals/(record.id+suffix)
        record.source.stored_path=''
        # POC policy: retain extracted JSON, never an original PDF. Existing
        # non-PDF storage and future object-storage references remain intact.
        if record.source.format != 'pdf':
            record.source.stored_path=f'originals/{record.id}{suffix}'
            write_atomic(original_path,original)
        write_atomic(self.documents/(record.id+'.json'),record.model_dump_json(indent=2).encode('utf-8'))

    def list(self, offset=0, limit=50):
        paths=sorted(self.documents.glob('*.json'))
        records=[]
        for path in paths[offset:offset+limit]:
            record=self.get(path.stem)
            records.append({'id':record.id,'filename':record.source.filename,
                'full_name':record.candidate.full_name,'status':record.parsing.status,
                'created_at':record.parsing.created_at,'missing_fields':record.parsing.missing_fields})
        return {'total':len(paths),'items':records,'offset':offset,'limit':limit}

    def export_jsonl(self, destination):
        destination=Path(destination).absolute()
        # Do not let an export overwrite the document collection or an original.
        if self.root == destination or self.root in destination.parents:
            raise ValueError('Export outside the data directory, for example resume_exports/resumes.jsonl.')
        lines=[]
        for path in sorted(self.documents.glob('*.json')):
            record=self.get(path.stem)
            lines.append(json.dumps({'id':record.id,'document':record.model_dump(mode='json')},ensure_ascii=False))
        write_atomic(destination,('\n'.join(lines)+ ('\n' if lines else '')).encode('utf-8'))
        return len(lines)
