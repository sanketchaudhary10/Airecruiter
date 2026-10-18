"""Synthetic fixtures only; tests never contact a network service."""
from datetime import date
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from docx import Document
from auth_helpers import authenticated_app
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
from app.features.resumes.api import create_app
from app.features.resumes.documents import extract, DocumentError, MAX_BYTES
from app.features.resumes.dates import RANGE, parse_date, calculate_experience, union_months
from app.features.resumes.models import Experience, ResumeRecord
from app.features.resumes.parser import parse
from app.features.resumes.service import ingest
from app.features.resumes.storage import LocalResumeStore


AS_OF=date(2026,10,12)
SAMPLE='Jordan Taylor\nSenior Backend Engineer\nAustin, TX, United States\njordan.taylor@example.com | +1 (202) 555-0123\nhttps://www.linkedin.com/in/example-jordan-taylor\n\nProfessional Summary\nBackend engineer with 6+ years of experience building Python services and cloud applications.\n\nTechnical Skills\nLanguages: Python, SQL, JavaScript\nFrameworks: FastAPI, Django\nCloud: AWS, Docker, PostgreSQL\n\nProfessional Experience\nSenior Backend Engineer | Example Cloud LLC | Austin, TX\nJanuary 2022 - Present\n- Built Python and FastAPI services on AWS.\n- Led a PostgreSQL migration and mentored three engineers.\n\nSoftware Engineer | Example Systems LLC | Austin, TX\nJune 2019 - December 2021\n- Developed Django services and REST APIs.\n\nEducation\nExample State University\nBachelor of Science in Computer Science\n2015 - 2019\n\nCertifications\nAWS Certified Developer - Associate, 2023\n\nProjects\nOpen-source sample task tracker built with Python and PostgreSQL.\n\nLanguages\nEnglish - fluent\nSpanish - conversational\n'.encode("utf-8")


def pdf_bytes(text=None, encrypted=False):
    writer=PdfWriter()
    page=writer.add_blank_page(width=612,height=792)
    if text:
        font=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
        page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):writer._add_object(font)})})
        commands=['BT /F1 11 Tf 40 750 Td 14 TL']
        for i,line in enumerate(text.splitlines()):
            line=line.replace('\\','\\\\').replace('(','\\(').replace(')','\\)')
            if i: commands.append('T*')
            commands.append('('+line+') Tj')
        commands.append('ET')
        stream=DecodedStreamObject(); stream.set_data('\n'.join(commands).encode('latin-1'))
        page[NameObject('/Contents')]=writer._add_object(stream)
    if encrypted: writer.encrypt('secret')
    output=BytesIO(); writer.write(output)
    return output.getvalue()


def role(start,end):
    return Experience(title='Engineer',company='Example',start_date=parse_date(start),end_date=parse_date(end),raw_text='synthetic')


class DateTests(unittest.TestCase):
    def test_stated_lower_bound_is_not_exact_experience(self):
        roles = [role('Jan 2020','Dec 2023')]
        _, warnings = calculate_experience(roles, AS_OF, stated=2, qualifier='at least')
        self.assertNotIn('experience_discrepancy', [w.code for w in warnings])
        _, warnings = calculate_experience(roles, AS_OF, stated=6, qualifier='at least')
        self.assertIn('experience_discrepancy', [w.code for w in warnings])

    def test_overlap_and_inclusive_months(self):
        result,_=calculate_experience([role('Jan 2020','Dec 2021'),role('Jan 2021','Dec 2022')],AS_OF)
        self.assertEqual(result.calculated_months,36)
        self.assertEqual(union_months([(0,12),(12,24),(8,15)]),24)

    def test_current_and_year_precision(self):
        result,_=calculate_experience([role('Jan 2026','Present')],AS_OF)
        self.assertEqual(result.calculated_months,10)
        result,warnings=calculate_experience([role('2020','2022')],AS_OF)
        self.assertIsNone(result.calculated_years)
        self.assertEqual((result.range_min_months,result.range_max_months),(14,36))
        self.assertFalse(result.is_complete)

    def test_invalid_and_future_dates(self):
        result,warnings=calculate_experience([role('Jan 2027','Present'),role('Jan 2022','Jan 2020')],AS_OF)
        self.assertEqual(result.excluded_roles,2)
        self.assertIsNone(result.calculated_years)
        result,_=calculate_experience([role('Jan 2026','Dec 2029')],AS_OF)
        self.assertEqual(result.calculated_months,10)

    def test_formats_and_no_education_in_total(self):
        for value in ['Jan 2020 - Present','01/2020 - 12/2021','2020-01 to 2021-12','2019\u20132022']:
            self.assertIsNotNone(RANGE.search(value))
        fields=parse(extract(SAMPLE,'resume.txt'),AS_OF)
        self.assertEqual(len(fields['experience']),2)
        self.assertEqual(fields['experience_total'].calculated_months,89)


class ParsingTests(unittest.TestCase):
    def test_uppercase_company_and_company_suffix(self):
        for company in ['EXAMPLE CLOUD LLC', 'Example Cloud Inc.']:
            text = f'Jane Doe\nExperience\nSoftware Engineer\n{company}\nJan 2020 - Dec 2021\nBuilt APIs.'
            fields = parse(extract(text.encode(), 'r.txt'), AS_OF)
            self.assertEqual(fields['experience'][0].company, company)
            self.assertEqual(fields['experience_total'].calculated_months, 24)

    def test_text_fields_evidence_and_no_network(self):
        with patch('socket.socket',side_effect=AssertionError('Network forbidden')):
            fields=parse(extract(SAMPLE,'resume.txt'),AS_OF)
        self.assertEqual(fields['candidate'].full_name,'Jordan Taylor')
        self.assertEqual(fields['candidate'].contact.emails,['jordan.taylor@example.com'])
        self.assertEqual(fields['candidate'].contact.phones,['+12025550123'])
        self.assertEqual(fields['candidate'].location,'Austin, TX, United States')
        self.assertEqual(fields['experience'][0].company,'Example Cloud LLC')
        self.assertEqual(fields['experience'][0].title,'Senior Backend Engineer')
        self.assertEqual(fields['education'][0].institution,'Example State University')
        self.assertIn('Python',[s.name for s in fields['skills']])
        self.assertEqual(fields['experience_total'].stated_years,6)
        self.assertTrue(fields['field_evidence']['candidate.full_name'][0].line)

    def test_skills_boundaries_unicode_and_unknown(self):
        text='Jos\u00e9 Rivera\nEngineer\nSummary\nNo Python experience. JavaScript developer.\nSkills\nC++, SQL, CustomTool\n'
        fields=parse(extract(text.encode(),'r.txt'),AS_OF)
        skills=[s.name for s in fields['skills']]
        self.assertEqual(fields['candidate'].full_name,'Jos\u00e9 Rivera')
        self.assertIn('JavaScript',skills)
        self.assertNotIn('Java',skills)
        self.assertNotIn('Python',skills)
        self.assertIn('CustomTool',skills)
        self.assertIsNone(fields['candidate'].location)

    def test_undated_roles_and_missing_contact(self):
        fields=parse(extract(b'Jane Doe\nExperience\nSoftware Engineer at Example Corp\nBuilt APIs.','r.txt'),AS_OF)
        self.assertEqual(len(fields['experience']),1)
        self.assertEqual(fields['experience'][0].company,'Example Corp')
        self.assertIsNone(fields['experience_total'].calculated_years)
        self.assertEqual(fields['candidate'].contact.emails,[])

    def test_reference_contacts_not_candidate_contacts(self):
        fields=parse(extract(b'Jane Doe\nReferences\nRef Person\nref@example.com\n+1 (202) 555-0123','r.txt'),AS_OF)
        self.assertEqual(fields['candidate'].contact.emails,[])
        self.assertEqual(fields['candidate'].contact.phones,[])


class DocumentTests(unittest.TestCase):
    def test_pdf_text(self):
        data=pdf_bytes('Jordan Taylor\njordan@example.com\nSkills\nPython, AWS')
        result=extract(data,'r.pdf')
        self.assertIn('Jordan Taylor',result.pages[0].text)
        self.assertFalse(result.needs_ocr)

    def test_scan_encrypted_invalid_and_size(self):
        self.assertTrue(extract(pdf_bytes(),'scan.pdf').needs_ocr)
        with self.assertRaises(DocumentError) as err: extract(pdf_bytes(encrypted=True),'r.pdf')
        self.assertEqual(err.exception.code,'encrypted_pdf')
        for data,name in [(b'bad','r.pdf'),(b'bad','r.docx'),(b'doc','r.doc'),(b'a'*(MAX_BYTES+1),'r.txt')]:
            with self.assertRaises(DocumentError): extract(data,name)

    def test_docx_headers_tables_and_hyperlink(self):
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        from docx.opc.constants import RELATIONSHIP_TYPE as RT
        doc=Document(); doc.sections[0].header.paragraphs[0].text='Jordan Taylor'
        doc.add_paragraph('Contact')
        table=doc.add_table(rows=1,cols=2)
        table.cell(0,0).text='jordan@example.com'; table.cell(0,1).text='Austin, TX'
        para=doc.add_paragraph()
        link=OxmlElement('w:hyperlink'); link.set(qn('r:id'),doc.part.relate_to('https://example.com/jordan',RT.HYPERLINK,is_external=True))
        run=OxmlElement('w:r'); text=OxmlElement('w:t'); text.text='Portfolio';run.append(text);link.append(run);para._p.append(link)
        doc.add_paragraph('Skills');doc.add_paragraph('Python, SQL')
        stream=BytesIO();doc.save(stream)
        result=extract(stream.getvalue(),'r.docx')
        self.assertIn('jordan@example.com',result.pages[0].text)
        self.assertIn('Portfolio',result.pages[0].text)
        self.assertIn('https://example.com/jordan',result.links)
        fields=parse(result,AS_OF)
        self.assertEqual(fields['candidate'].full_name,'Jordan Taylor')


class StoreAndApiTests(unittest.TestCase):
    def test_idempotency_reparse_history_and_export(self):
        with tempfile.TemporaryDirectory() as directory:
            store=LocalResumeStore(Path(directory)/'data')
            with patch('socket.socket',side_effect=AssertionError('No network')):
                record,created=ingest(SAMPLE,'../../resume.txt',store,as_of=AS_OF)
                self.assertTrue(created)
                same,created=ingest(SAMPLE,'renamed.txt',store,as_of=AS_OF)
                self.assertFalse(created);self.assertEqual(record.id,same.id)
                ingest(SAMPLE,'resume.txt',store,as_of=AS_OF,reparse=True)
            self.assertEqual(record.source.filename,'resume.txt')
            self.assertEqual(len(list((store.root/'history'/record.id).glob('*.json'))),1)
            self.assertEqual(store.list()['total'],1)
            self.assertEqual(store.get(record.id).source.sha256,record.source.sha256)
            export=Path(directory)/'export.jsonl'
            self.assertEqual(store.export_jsonl(export),1)
            self.assertEqual(json.loads(export.read_text(encoding='utf-8'))['document']['id'],record.id)
            with self.assertRaises(ValueError): store.get('../../x')

    def test_upload_get_list_and_invalid_file(self):
        with tempfile.TemporaryDirectory() as directory:
            client=TestClient(authenticated_app(create_app(directory)))
            self.assertEqual(client.get('/').status_code,200)
            self.assertIn('Upload',client.get('/').text)
            self.assertEqual(client.get('/health').json()['mode'],'local_only')
            self.assertEqual(client.post('/resumes',content=b'',headers={'content-length':str(MAX_BYTES+128*1024+1)}).status_code,413)
            response=client.post('/resumes',files={'file':('resume.txt',SAMPLE,'text/plain')})
            self.assertEqual(response.status_code,201,response.text)
            record=ResumeRecord.model_validate(response.json())
            self.assertEqual(client.get('/resumes/'+record.id).status_code,200)
            self.assertEqual(client.get('/resumes').json()['total'],1)
            self.assertEqual(client.post('/resumes',files={'file':('resume.txt',SAMPLE)}).status_code,200)
            self.assertEqual(client.post('/resumes',files={'file':('resume.exe',b'bad')}).status_code,422)
            self.assertEqual(client.get('/schema').status_code,200)
            self.assertEqual(client.get('/resumes/not-a-uuid').status_code,400)


if __name__=='__main__': unittest.main()
