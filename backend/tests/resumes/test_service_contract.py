"""Application contract tests: statelessness, persistence, compactness, CORS."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from auth_helpers import authenticated_app, TEST_OWNER
from fastapi.testclient import TestClient
from app.features.resumes.api import create_app
from app.features.resumes.service import parse_document, ingest
from app.features.resumes.contracts import candidate_document
from app.features.resumes.storage import LocalResumeStore
from test_resume_parser import SAMPLE, AS_OF


class ServiceContractTests(unittest.TestCase):
    def test_direct_parse_without_network_or_storage(self):
        with patch('socket.socket',side_effect=AssertionError('No network')):
            record=parse_document(SAMPLE,'resume.txt',as_of=AS_OF)
        self.assertEqual(record.source.stored_path,'')
        result=candidate_document(record).model_dump()
        self.assertEqual(result['candidate']['full_name'],'Jordan Taylor')
        for key in ('pages','raw_text','sections','field_evidence','extraction_decisions'):
            self.assertNotIn(key,result)
        self.assertNotIn('evidence',result['skills'][0])
        self.assertNotIn('raw_text',result['experience'][0])
        self.assertTrue(record.skills[0].evidence)

    def test_application_end_to_end_and_local_ui(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)/'data'
            client=TestClient(authenticated_app(create_app(root)))
            files={'file':('resume.txt',SAMPLE,'text/plain')}
            response=client.post('/api/v1/parse',files=files)
            self.assertEqual(response.status_code,200,response.text)
            self.assertFalse(root.exists())
            self.assertFalse(response.json()['persisted'])
            self.assertIsNone(response.json()['diagnostics_url'])
            saved=client.post('/api/v1/parse?persist=true',files=files)
            self.assertEqual(saved.status_code,201,saved.text)
            rid=saved.json()['document']['id']
            self.assertEqual(client.get('/api/v1/resumes/'+rid).json(),saved.json()['document'])
            self.assertIn('pages',client.get(saved.json()['diagnostics_url']).json())
            self.assertEqual(client.get('/api/v1/resumes').json()['total'],1)
            self.assertEqual(client.post('/api/v1/parse?persist=true',files=files).status_code,200)
            self.assertEqual(client.post('/api/v1/parse?persist=true&reparse=true',files=files).status_code,200)
            self.assertEqual(len(list((root/str(TEST_OWNER)/'history'/rid).glob('*.json'))),1)
            self.assertEqual(client.get('/').status_code,200)
            self.assertEqual(client.get('/docs').status_code,200)
            self.assertIn('CandidateDocument',client.get('/openapi.json').json()['components']['schemas'])
            self.assertEqual(client.get('/api/v1/schema').status_code,200)

    def test_errors_and_explicit_cors(self):
        with tempfile.TemporaryDirectory() as directory:
            client=TestClient(authenticated_app(create_app(directory,allowed_origins=['http://localhost:3000'])))
            response=client.post('/api/v1/parse',files={'file':('resume.exe',b'bad')})
            self.assertEqual(response.status_code,422)
            self.assertEqual(response.json()['detail']['code'],'unsupported_format')
            self.assertEqual(client.post('/api/v1/parse?reparse=true',files={'file':('r.txt',SAMPLE)}).status_code,422)
            self.assertEqual(client.get('/api/v1/resumes/not-a-uuid').status_code,400)
            self.assertEqual(client.get('/api/v1/resumes/00000000-0000-0000-0000-000000000000').status_code,404)
            headers={'Origin':'http://localhost:3000','Access-Control-Request-Method':'POST'}
            self.assertEqual(client.options('/api/v1/parse',headers=headers).headers['access-control-allow-origin'],headers['Origin'])
            headers['Origin']='http://untrusted.example'
            self.assertNotIn('access-control-allow-origin',client.options('/api/v1/parse',headers=headers).headers)

    def test_storage_can_be_injected_and_duplicates_are_validated(self):
        with tempfile.TemporaryDirectory() as directory:
            store=LocalResumeStore(directory)
            app=create_app(store=store)
            self.assertIs(app.state.store,store)
            ingest(SAMPLE,'resume.txt',store)
            with self.assertRaises(ValueError): ingest(SAMPLE,'resume.exe',store)
            with self.assertRaises(ValueError): ingest(SAMPLE,'resume.txt',store,default_region='XX')
