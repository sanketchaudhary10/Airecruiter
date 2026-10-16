"""Anonymized regression cases; never put uploaded candidate data here."""
from datetime import date
import unittest
from app.features.resumes.documents import extract
from app.features.resumes.models import Extraction, TextPage
from app.features.resumes.parser import parse

AS_OF = date(2026, 10, 12)


def fields(text, links=()):
    extracted = extract(text.encode('utf-8'), 'synthetic.txt')
    extracted.links = list(links)
    return parse(extracted, AS_OF)


class LayoutRegressionTests(unittest.TestCase):
    def test_skill_category_boundaries_and_expected_education(self):
        result=fields("Alex Example\nEducation\nExample University    Expected May 2020\n"
            "Bachelor of Science in Computer Science (GPA: 4.00 / 4.00)    Raleigh, NC\n"
            "• Relevant Coursework: Algorithms (C++), Linear\nAlgebra (Python)\n"
            "Technical Skills\nLanguages: Rust, Dart\nTechnologies: React.js, Flask,\n"
            "Jinja2, Firebase\nConcepts: Agile Methodology\n")
        names=[s.name for s in result['skills']]
        for name in ('Dart','React','Jinja2','Firebase','Agile'): self.assertIn(name,names)
        self.assertNotIn('Dart React.js',names)
        self.assertNotIn('Agile Methodology',names)
        education=result['education'][0]
        self.assertEqual(education.end_date.value,'2020-05')
        self.assertTrue(education.end_date_expected)
        self.assertEqual(education.field_of_study,'Computer Science')
        self.assertEqual(education.coursework,['Relevant Coursework: Algorithms (C++), Linear Algebra (Python)'])

    def test_links_reject_generic_targets_and_flag_conflicts(self):
        result=fields('Alex Example\nlinkedin.com/alex-example | github.com/alex-example',
            ['https://github.com/','https://www.linkedin.com/in/'])
        self.assertEqual(result['candidate'].contact.links,
            ['https://linkedin.com/alex-example','https://github.com/alex-example'])
        self.assertIn('incomplete_profile_link',[w.code for w in result['warnings']])
        conflict=fields('Alex Example\ngithub.com/alex-example',['https://github.com/another-example'])
        self.assertEqual(conflict['candidate'].contact.links,['https://github.com/alex-example'])
        self.assertIn('profile_link_conflict',[w.code for w in conflict['warnings']])

    def test_projects_and_wrapped_bullets(self):
        result=fields('Alex Example\nExperience\nExample Co | Engineer    Jan 2022-May 2023\n'
            '• Built a service that\nreduced latency.\n• Added tests.\nProjects\n'
            'Example App | Python, Flask\n• Built an app with\na database.\n'
            'Other App | Rust, Dart\n• Added search.\n')
        self.assertEqual(result['experience'][0].description,['Built a service that reduced latency.','Added tests.'])
        self.assertEqual(len(result['project_records']),2)
        self.assertEqual(result['project_records'][0].technologies,['Python','Flask'])
        self.assertEqual(result['project_records'][0].description,['Built an app with a database.'])

    def test_placeholder_and_phone_warnings(self):
        result=fields('First Last\n123-456-7891')
        codes=[w.code for w in result['warnings']]
        self.assertIn('template_placeholder',codes)
        self.assertIn('phone_validation',codes)

    def test_seasonal_jobs_and_activities_are_not_continuous_employment(self):
        result=fields("Alex R. Example-  Smith\n(814) 897-    5555\nEDUCATION\n"
            "Example University, Erie, PA    Graduation: May 2025\n"
            "Bachelor of Science in   Computer Science\n"
            "Other University, Erie, PA    Aug      . 2022-May 2023\n"
            "TECHNICAL INTERNSHIP EXPERIENCE\n"
            "Example Systems, Intern, Erie, PA,    Summers 2023- 2025\n"
            "• Repaired systems.\nAWARDS AND ACTIVITIES\n"
            "Community Team, Project Manager | Erie, PA    June 2021-June 20   22\n"
            "• Managed an event.\nADDITIONL WORK EXPERIENCE\n"
            "Example Painting, Contractor's Assistant | Erie, PA    Summers 2021-2022\n"
            "SOFTWARE SKILLS\nC++, MATLAB")
        self.assertEqual(result['candidate'].full_name,'Alex R. Example-Smith')
        self.assertEqual(result['candidate'].contact.phones,['+18148975555'])
        self.assertEqual(len(result['experience']),2)
        self.assertEqual(result['experience'][0].company,'Example Systems')
        self.assertEqual(result['experience'][0].title,'Intern')
        self.assertEqual(result['experience'][1].company,'Example Painting')
        self.assertTrue(all(r.is_seasonal and r.date_context for r in result['experience']))
        self.assertEqual(len(result['activities']),1)
        self.assertEqual(result['activities'][0].end_date.value,'2022-06')
        self.assertIsNone(result['experience_total'].calculated_months)
        self.assertIsNone(result['experience_total'].range_max_months)
        self.assertEqual(result['experience_total'].excluded_roles,2)
        self.assertEqual(result['education'][0].field_of_study,'Computer Science')
        self.assertEqual(result['education'][1].start_date.value,'2022-08')

    def test_specialized_sections_and_graduation_only_date(self):
        result=fields('Alex A.     Example\nEducation\nExample College    Graduation: May 2025\n'
            'Bachelor of Science in Information Systems    GPA 3.35\n'
            'PROFESSIONAL IT EXPERIENCE\nExample Transport | Erie, PA    August 2024-Present\n'
            'Document Wizard\n• Built document workflows.\nRESEARCH EXPERIENCE\n'
            'Undergraduate Research Assistant | Example CollegeAugust 2023-December 2023\n'
            '• Developed research games.\nLEADERSHIP EXPERIENCE\n'
            'Student Club, Secretary    May 2024-Present\n• Arranged events.\n'
            'TECHNICAL SKILLS\nLanguages: SQL, C++\nADDITIONAL WORK EXPERIENCE\n'
            'Concession Cashier, Example Cinema, Erie, PA    January 2021-May 2021\n'
            'Prep Cook, Example Restaurant, Erie, PA    August 2020-December 2020\n'
            'Busser, Example Restaurant, Erie, PA    January 2020-May 2020')
        self.assertEqual(result['candidate'].full_name,'Alex A. Example')
        self.assertEqual(len(result['experience']),4)
        self.assertIsNone(result['experience'][0].title)
        self.assertEqual(result['experience'][0].description[0],'Document Wizard')
        self.assertEqual(result['experience'][1].company,'Example Cinema')
        self.assertEqual(result['experience'][2].title,'Prep Cook')
        self.assertEqual(result['experience'][3].location,'Erie, PA')
        self.assertEqual(result['experience_total'].calculated_months,42)
        self.assertEqual(len(result['research_experience']),1)
        self.assertEqual(result['research_experience'][0].company,'Example College')
        self.assertEqual(len(result['leadership_experience']),1)
        self.assertEqual(result['leadership_experience'][0].title,'Secretary')
        education=result['education'][0]
        self.assertIsNone(education.start_date)
        self.assertEqual(education.end_date.value,'2025-05')
        self.assertNotIn('Example Transport',education.raw_text)
        self.assertIn('experience.0.title',result['missing_fields'])

    def test_wrapped_lowercase_heading_word_stays_in_description(self):
        text='Jane Example\nResearch Experience\nResearch Assistant | Example University    Jan 2020-Dec 2020\n'
        text+='• Designed exercises to develop abilities in engineering and visualization through practical spatial reasoning\nskills\n'
        result=fields(text)
        self.assertTrue(result['research_experience'][0].description[-1].endswith('reasoning skills'))

    def test_company_before_title_date(self):
        result = fields('Jane Example\nExperience\nExample Labs' + ' '*80 + 'Austin, TX\n'
                        'Data Analyst Intern' + ' '*40 + 'May 2025 - Aug 2025\n• Built reports.\n'
                        'Other Labs' + ' '*80 + 'Mumbai, India\n'
                        'Software Intern' + ' '*40 + 'Feb 2023 - Apr 2023\n• Tested systems.')
        self.assertEqual([(r.title,r.company) for r in result['experience']],
                         [('Data Analyst Intern','Example Labs'),('Software Intern','Other Labs')])
        self.assertEqual(result['experience_total'].calculated_months,7)
        self.assertTrue(result['experience_total'].is_complete)
        self.assertNotIn('Other Labs',' '.join(result['experience'][0].description))

    def test_title_below_company_date_and_company_below_title_date(self):
        for text in ['Example Labs    Jul 2024 - Present\nFounding Engineer    Mumbai, India',
                     'Founding Engineer    Jul 2024 - Present\nExample Labs    Mumbai, India']:
            result=fields('Jane Example\nExperience\n'+text+'\n• Built services.')
            role=result['experience'][0]
            self.assertEqual((role.title,role.company,role.location),('Founding Engineer','Example Labs','Mumbai, India'))
            self.assertEqual(role.description,['Built services.'])

    def test_comma_separated_company_and_title(self):
        result=fields('Jane Example\nExperience\nExample, Inc., Lead Software Engineer    Jan 2020 - Dec 2020\n• Built APIs.')
        self.assertEqual(result['experience'][0].company,'Example, Inc.')
        self.assertEqual(result['experience'][0].title,'Lead Software Engineer')

    def test_contacts_separators_icons_and_link_ownership(self):
        result=fields('Jane Example\nAustin, TX |jane@example.com|+1 202-555-0123|linkedin.com/in/jane\n',
                      ['https://www.linkedin.com/in/jane/','https://example.edu','https://github.com/jane/project'])
        self.assertEqual(result['candidate'].contact.emails,['jane@example.com'])
        self.assertEqual(result['candidate'].contact.links,['https://linkedin.com/in/jane'])
        self.assertIn('https://example.edu',result['document_links'])
        result=fields('Jane Example\nBjane@example.com',['mailto:jane@example.com'])
        self.assertEqual(result['candidate'].contact.emails,['jane@example.com'])

    def test_skill_subcategories_wrapping_and_deduplication(self):
        result=fields('Jane Example\nTechnical Skills\nLanguages: Python, Kotlin.\n'
                      'Backend: RESTful APIs, PowerBI, Prompt\nengineering, Scikit     -learn, Git (Version Control, CI/CD)\n'
                      'Education\nExample University\nMaster of Computer Science')
        names=[s.name for s in result['skills']]
        for expected in ['Python','Kotlin','REST APIs','Power BI','Prompt Engineering','Scikit-learn','Git','CI/CD']:
            self.assertIn(expected,names)
        for incorrect in ['Kotlin.','RESTful APIs','PowerBI','Scikit','learn','engineering','CI/CD)']:
            self.assertNotIn(incorrect,names)
        self.assertNotIn('languages',result['sections'])

    def test_education_both_orders_and_inline_fields(self):
        cases=['Example University, Raleigh, NC     Aug 2024 - May 2026\nMaster of Computer Science     GPA: 3.5/4.0',
               'Master of Computer Science     Aug 2024 - May 2026\nExample University, Raleigh, NC     GPA:- 3.5/4.0',
               'Example University, Master of Computer Science, GPA 3.5/4.0     Aug 2024 - May 2026']
        for text in cases:
            record=fields('Jane Example\nEducation\n'+text)['education'][0]
            self.assertEqual(record.institution,'Example University')
            self.assertEqual(record.field_of_study,'Computer Science')
            self.assertEqual(record.grade,'3.5/4.0')
            self.assertEqual(record.start_date.value,'2024-08')
            self.assertEqual(record.end_date.value,'2026-05')

    def test_nested_missing_fields_and_no_location_inference(self):
        result=fields('Jane Example\nExperience\nData Analyst Intern     Jan 2020 - Feb 2020\n• Built APIs.\nEducation\nExample University, Boston, MA')
        self.assertIn('experience.0.company',result['missing_fields'])
        self.assertIn('education.0.degree',result['missing_fields'])
        self.assertIsNone(result['candidate'].location)

    def test_two_columns_do_not_count_volunteering(self):
        left=['SUMMARY','Engineer with experience.','EDUCATION','Example University',
              'Master of Computer Science','EXPERIENCE','Software Engineer',
              'Example Corp    Jan 2020 - Dec 2020','• Built APIs.']
        right=['VOLUNTEERING','Coordinator','Charity    Jan 2010 - Present',
               'SKILLS','Python','LANGUAGES','English','PROJECTS','An app']
        text='Jane Example\n'+'\n'.join(a.ljust(90)+b for a,b in zip(left,right))
        result=fields(text)
        self.assertEqual(len(result['experience']),1)
        self.assertEqual(result['experience_total'].calculated_months,12)
        self.assertIn('columns_reordered',[w.code for w in result['warnings']])
        self.assertEqual(result['experience'][0].company,'Example Corp')

    def test_stated_years_building_preserved_separately(self):
        result=fields('Jane Example\nSummary\nSoftware engineer with 5+ years building products.')
        self.assertEqual(result['experience_total'].stated_years,5)
        self.assertIsNone(result['experience_total'].calculated_years)

    def test_sidebar_skill_rows_do_not_merge(self):
        result=fields('Jane Example\nSkills\nBusiness Development     SEO\nCRM     Power BI')
        names=[s.name for s in result['skills']]
        self.assertIn('Business Development',names)
        self.assertNotIn('SEO CRM',names)


if __name__=='__main__': unittest.main()
