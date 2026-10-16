"""CLI: python -m app.features.resumes parse <file-or-folder>"""
import argparse
from datetime import date
import json
from pathlib import Path
import sys
from .documents import MAX_BYTES, SUPPORTED, DocumentError
from .models import ResumeRecord
from .service import ingest
from .storage import LocalResumeStore, write_atomic


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    parse_cmd=commands.add_parser('parse',help='Parse one file or all supported files recursively in a folder.')
    parse_cmd.add_argument('path',type=Path)
    parse_cmd.add_argument('--data-dir',default='resume_data')
    parse_cmd.add_argument('--as-of',type=date.fromisoformat,default=None)
    parse_cmd.add_argument('--default-region',default='US',help='Phone-number region, not candidate location.')
    parse_cmd.add_argument('--ocr',action='store_true',help='Use optional local Tesseract for image-only PDF pages.')
    parse_cmd.add_argument('--reparse',action='store_true',help='Reparse duplicate content, preserving the previous JSON in history/.')
    listing=commands.add_parser('list',help='List locally stored records.')
    listing.add_argument('--data-dir',default='resume_data')
    listing.add_argument('--offset',type=int,default=0)
    listing.add_argument('--limit',type=int,default=50)
    export=commands.add_parser('export',help='Export portable id/document JSONL for later JSONB import.')
    export.add_argument('--data-dir',default='resume_data')
    export.add_argument('--out',type=Path,default=Path('resume_exports/resumes.jsonl'))
    schema=commands.add_parser('schema',help='Write the versioned JSON schema.')
    schema.add_argument('--out',type=Path,default=Path('resume_exports/resume.schema.json'))
    args=parser.parse_args()
    try:
        if args.command=='schema':
            write_atomic(args.out,json.dumps(ResumeRecord.model_json_schema(),indent=2).encode('utf-8'))
            print(f'Schema: {args.out.absolute()}')
            return 0
        store=LocalResumeStore(args.data_dir)
        if args.command=='export':
            count=store.export_jsonl(args.out)
            print(f'Exported {count} records to {args.out.absolute()}')
            return 0
        if args.command=='list':
            if args.offset<0 or not 1<=args.limit<=200:
                raise ValueError('Offset must be nonnegative and limit must be between 1 and 200.')
            print(json.dumps(store.list(args.offset,args.limit),indent=2,ensure_ascii=True))
            return 0
        if not args.path.exists():
            raise ValueError('Input path does not exist.')
        if args.path.is_dir():
            files=sorted(p for p in args.path.rglob('*') if p.is_file() and p.suffix.lower() in SUPPORTED
                         and not p.is_symlink() and not p.resolve().is_relative_to(store.root.resolve()))
            if not files:
                raise ValueError('No PDF, DOCX or TXT files were found in the folder.')
        else:
            files=[args.path]
        errors=0
        for path in files:
            try:
                with path.open('rb') as stream: data=stream.read(MAX_BYTES+1)
                record,created=ingest(data,path.name,store,as_of=args.as_of,default_region=args.default_region.upper(),ocr=args.ocr,reparse=args.reparse)
                print(json.dumps({'input':path.name,'id':record.id,'created':created,'status':record.parsing.status,
                    'record':str(store.documents/(record.id+'.json'))},ensure_ascii=True))
            except (OSError,ValueError) as exc:
                errors+=1
                print(json.dumps({'input':path.name,'error':getattr(exc,'code',type(exc).__name__),'message':str(exc)},ensure_ascii=True),file=sys.stderr)
        return 1 if errors else 0
    except (OSError,ValueError) as exc:
        print(f'Cannot continue: {exc}',file=sys.stderr)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
