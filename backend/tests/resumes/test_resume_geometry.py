"""Synthetic geometry tests: independently authored, no private resume fixtures."""
from datetime import date
from unittest import TestCase
from unittest.mock import patch
from app.features.resumes.documents import extract
from app.features.resumes.layout import LayoutIndex
from app.features.resumes.models import Extraction, LayoutWord, TextPage
from app.features.resumes.parser import parse
from test_resume_parser import pdf_bytes


def page_with_rows(rows):
    words=[];text=[]
    for content,y,size,bold in rows:
        text.append(content);x=40
        for token in content.split():
            width=len(token)*size*0.5
            words.append(LayoutWord(id=len(words),text=token,bbox=(x,y,x+width,y+size),
                font_name='Synthetic-Bold' if bold else 'Synthetic-Regular',font_size=size,bold_hint=bold))
            x+=width+size*0.3
    return TextPage(page=1,text='\n'.join(text),method='pdf_text',width=612,height=792,words=words,
                    coordinate_system='pdf_points_top_left_x0_y0_x1_y1')


def parsed(page):
    return parse(Extraction(pages=[page]),date(2026,10,13))


class GeometryTests(TestCase):
    def test_real_pdf_boxes_and_page_dimensions(self):
        result=extract(pdf_bytes('Jane Example\nSkills\nPython, SQL'),'synthetic.pdf')
        page=result.pages[0]
        self.assertEqual(page.width,612)
        self.assertEqual(page.height,792)
        self.assertTrue(page.words)
        word=next(w for w in page.words if w.text=='Jane')
        self.assertAlmostEqual(word.bbox[0],40,delta=1)
        self.assertLess(word.bbox[1],60)
        self.assertEqual(word.font_name,'Helvetica')
        result=parsed(page)
        self.assertIsNotNone(result['field_evidence']['candidate.full_name'][0].bbox)

    def test_larger_name_beats_other_plausible_header_text(self):
        page=page_with_rows([('Jane Example',30,20,True),('Taylor Example',70,10,False),
                             ('Skills',100,10,False),('Python SQL',120,10,False)])
        result=parsed(page)
        self.assertEqual(result['candidate'].full_name,'Jane Example')
        decision=result['extraction_decisions'][0]
        self.assertEqual(decision.status,'selected')
        self.assertIn('larger_than_body_text',decision.alternatives[0].signals)

    def test_equal_name_evidence_abstains(self):
        page=page_with_rows([('Jane Example',30,12,False),('Taylor Example',50,12,False)])
        result=parsed(page)
        self.assertIsNone(result['candidate'].full_name)
        self.assertIn('ambiguous_name',[w.code for w in result['warnings']])
        self.assertEqual(len(result['extraction_decisions'][0].alternatives),2)

    def test_mba_candidate_is_not_a_person_name(self):
        page=page_with_rows([('Jane Example',30,20,False),('MBA Candidate',60,14,True)])
        self.assertEqual(parsed(page)['candidate'].full_name,'Jane Example')

    def test_heading_uses_geometry_and_text(self):
        page=page_with_rows([('Jane Example',20,18,True),('SUMMARY',50,12,True),
              ('Building reliable software systems.',70,10,False),('CAREER JOURNEY',105,14,True),
              ('Software Engineer at Example Corp',130,10,False),('Jan 2020-Dec 2020',145,10,False),
              ('Built APIs.',160,10,False)])
        result=parsed(page)
        self.assertEqual(len(result['experience']),1)
        self.assertEqual(result['experience'][0].company,'Example Corp')
        self.assertTrue(any(d.field.startswith('sections.') for d in result['extraction_decisions']))
        self.assertTrue(result['experience'][0].evidence[0].word_ids)

    def test_ambiguous_section_keeps_text_out_of_prior_section(self):
        page=page_with_rows([('Jane Example',20,18,True),('SUMMARY',50,12,True),
            ('Building reliable software systems.',70,10,False),('CAREER AND EDUCATION',105,14,True),
            ('Example Org',130,10,False)])
        result=parsed(page)
        self.assertIn('unclassified:career and education',result['sections'])
        self.assertNotIn('Example Org',result['candidate'].summary)
        self.assertIn('unclassified_visual_section',[w.code for w in result['warnings']])

    def test_bold_company_is_not_a_new_section(self):
        page=page_with_rows([('Jane Example',20,18,True),('EXPERIENCE',50,12,True),
            ('EXAMPLE LABS',80,12,True),('Software Engineer',100,10,False),
            ('Jan 2020-Dec 2020',115,10,False),('Built APIs.',130,10,False)])
        self.assertEqual(parsed(page)['experience'][0].company,'EXAMPLE LABS')

    def test_repeated_text_does_not_get_arbitrary_coordinates(self):
        page=page_with_rows([('Example',20,10,False),('Example',50,10,False)])
        self.assertEqual(LayoutIndex(page).match('Example'),[])
        self.assertEqual(LayoutIndex(page).match('Exam'),[])

    def test_layout_failure_falls_back_to_text(self):
        with patch('pdfplumber.open',side_effect=ValueError('synthetic layout failure')):
            result=extract(pdf_bytes('Jane Example\nPython SQL'),'r.pdf')
        self.assertTrue(result.pages[0].text)
        self.assertEqual(result.pages[0].words,[])
        self.assertIn('layout_unavailable',[w.code for w in result.warnings])

    def test_conflicting_job_companies_abstain(self):
        text='Jane Example\nExperience\nExample Labs\nOther Labs\nSoftware Engineer\nJan 2020-Dec 2020\n• Built APIs.'
        result=parse(extract(text.encode(),'r.txt'),date(2026,10,13))
        self.assertIsNone(result['experience'][0].company)
        self.assertTrue(result['experience'][0].needs_review)
        self.assertTrue(any(d.field=='experience.0.company' and d.status=='ambiguous' for d in result['extraction_decisions']))
