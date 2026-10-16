"""Extract text without executing documents, following links, or calling services."""
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit
import re
import zipfile
from .models import Extraction, TextPage, Warning

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 30
MAX_TEXT = 1_000_000
SUPPORTED = {'.pdf', '.docx', '.txt'}


class DocumentError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def clean_text(text):
    # Preserve content and line order; never normalize away names or dates.
    return text.replace('\x00', '').replace('\r\n', '\n').replace('\r', '\n').replace('\u00a0', ' ')


def safe_link(value):
    return isinstance(value, str) and urlsplit(value).scheme.lower() in {'http', 'https', 'mailto', 'tel'}


def extract(data: bytes, filename: str, ocr=False):
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED:
        raise DocumentError('unsupported_format', 'Supported formats: PDF, DOCX and UTF-8/UTF-16 TXT. Convert legacy DOC files to DOCX.')
    if not data:
        raise DocumentError('empty_file', 'The file is empty.')
    if len(data) > MAX_BYTES:
        raise DocumentError('file_too_large', 'Resume exceeds the 10 MB limit.')
    try:
        if suffix == '.txt':
            encoding = 'utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
            text = data.decode(encoding)
            if '\x00' in text:
                raise DocumentError('invalid_text', 'TXT file appears to contain binary data.')
            result = Extraction(pages=[TextPage(page=1, text=clean_text(text), method='text')])
        elif suffix == '.docx':
            result = extract_docx(data)
        else:
            result = extract_pdf(data, ocr=ocr)
    except DocumentError:
        raise
    except UnicodeError:
        raise DocumentError('invalid_encoding', 'Save the text file using UTF-8 or UTF-16 encoding.') from None
    except Exception:
        raise DocumentError('unreadable_document', 'The file could not be read. It may be damaged or may not match its extension.') from None
    if sum(len(p.text) for p in result.pages) > MAX_TEXT:
        raise DocumentError('text_too_large', 'Extracted text exceeds the one-million-character limit.')
    if not any(p.text.strip() for p in result.pages) and not result.needs_ocr:
        result.warnings.append(Warning(code='no_text', message='No readable text was found.'))
    return result


def extract_docx(data):
    from docx import Document
    from docx.oxml.ns import qn
    with zipfile.ZipFile(BytesIO(data)) as archive:
        infos = archive.infolist()
        if len(infos) > 2000 or sum(x.file_size for x in infos) > 40 * 1024 * 1024:
            raise DocumentError('docx_too_large', 'DOCX uncompressed content exceeds the supported limit.')
        if 'word/document.xml' not in archive.namelist():
            raise DocumentError('invalid_docx', 'The file is not a Word DOCX document.')
    doc = Document(BytesIO(data))
    warnings = []
    def paragraphs(element):
        values = []
        for p in element.iter(qn('w:p')):
            parts = []
            for node in p.iter():
                if node is p:
                    continue
                parent_p = next((a for a in node.iterancestors() if a.tag == qn('w:p')), None)
                if parent_p is not p:
                    continue
                if node.tag == qn('w:t'):
                    parts.append(node.text or '')
                elif node.tag == qn('w:tab'):
                    parts.append(' | ')
                elif node.tag in (qn('w:br'), qn('w:cr')):
                    parts.append('\n')
            values.append(''.join(parts))
        return values
    text = []
    parts = []
    seen = set()
    for section in doc.sections:
        for header in (section.header, section.first_page_header, section.even_page_header):
            key = str(header.part.partname)
            if key not in seen:
                seen.add(key)
                text.extend(paragraphs(header._element))
                parts.append(header.part)
    text.extend(paragraphs(doc.element.body))
    parts.append(doc.part)
    for section in doc.sections:
        for footer in (section.footer, section.first_page_footer, section.even_page_footer):
            key = str(footer.part.partname)
            if key not in seen:
                seen.add(key)
                text.extend(paragraphs(footer._element))
                parts.append(footer.part)
    links = sorted({rel.target_ref for part in parts for rel in part.rels.values()
                    if rel.is_external and safe_link(rel.target_ref)})
    if doc.tables or list(doc.element.iter(qn('w:txbxContent'))):
        warnings.append(Warning(code='complex_layout', message='Tables/text boxes were read in document order. Review section and job boundaries.'))
    if list(doc.element.iter(qn('w:drawing'))):
        warnings.append(Warning(code='embedded_images', message='Text inside DOCX images is not extracted; export to PDF and use local OCR if needed.'))
    return Extraction(pages=[TextPage(page=1, text=clean_text('\n'.join(text)), method='docx_xml')],
                      links=links, warnings=warnings)


def extract_pdf(data, ocr=False):
    from pypdf import PdfReader
    if not data.lstrip().startswith(b'%PDF-'):
        raise DocumentError('invalid_pdf', 'The file does not have a PDF signature.')
    reader = PdfReader(BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(''):
        raise DocumentError('encrypted_pdf', 'Remove the PDF password before uploading.')
    if len(reader.pages) > MAX_PAGES:
        raise DocumentError('too_many_pages', f'Resumes are limited to {MAX_PAGES} pages.')
    result = Extraction()
    total = 0
    for index, page in enumerate(reader.pages):
        text = clean_text(page.extract_text(extraction_mode='layout', layout_mode_space_vertically=False) or '') if page.get('/Contents') else ''
        method = 'pdf_text'
        if sum(c.isalpha() for c in text) < 10:
            if ocr:
                text = ocr_page(data, index)
                method = 'tesseract_ocr'
                result.warnings.append(Warning(code='ocr_used', message=f'Page {index+1} used local OCR; review recognition accuracy.'))
            if sum(c.isalpha() for c in text) < 10:
                result.needs_ocr = True
                result.warnings.append(Warning(code='page_needs_ocr', message=f'Page {index+1} has little readable text. It may be scanned or blank.'))
        if re.search(r'\S {5,}\S', text):
            result.warnings.append(Warning(code='complex_layout', message=f'Page {index+1} has columns or wide spacing. Review reading order.'))
        total += len(text)
        if total > MAX_TEXT:
            raise DocumentError('text_too_large', 'Extracted PDF text exceeds the supported limit.')
        result.pages.append(TextPage(page=index+1, text=text, method=method))
        for annotation in page.get('/Annots') or []:
            item = annotation.get_object()
            action = item.get('/A')
            if action:
                uri = action.get_object().get('/URI')
                if safe_link(uri):
                    result.links.append(uri)
    result.links = sorted(set(result.links))
    from .layout import add_pdf_layout
    add_pdf_layout(data,result)
    return result


def ocr_page(data, index):
    try:
        import pypdfium2 as pdfium
        import pytesseract
    except ImportError:
        raise DocumentError('ocr_not_installed', 'Install requirements-resume-ocr.txt and the local Tesseract executable to use --ocr.') from None
    try:
        with pdfium.PdfDocument(data) as document:
            page = document[index]
            try:
                if page.get_width() * page.get_height() * 4 > 20_000_000:
                    raise DocumentError('ocr_page_too_large', 'Page is too large to render safely for OCR.')
                bitmap = page.render(scale=2)
                try:
                    image = bitmap.to_pil()
                    try:
                        return clean_text(pytesseract.image_to_string(image, lang='eng', timeout=30))
                    finally:
                        image.close()
                finally:
                    bitmap.close()
            finally:
                page.close()
    except DocumentError:
        raise
    except Exception:
        raise DocumentError('ocr_failed', 'Local OCR failed. Check that Tesseract and English language data are installed.') from None
