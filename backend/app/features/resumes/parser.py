"""Conservative local English resume rules. Unknowns remain null and text is retained."""
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit
import unicodedata
import json
import re
import phonenumbers
from .dates import RANGE, TOKEN, MONTH, parse_date, calculate_experience
from .models import Candidate, Contact, Education, Evidence, Experience, Skill, Warning, ExtractionDecision, DecisionOption, Project
from .layout import LayoutIndex, COORDINATES


@dataclass
class Line:
    text: str
    page: int
    number: int
    visual: dict | None = None

    def evidence(self, method):
        return Evidence(page=self.page, line=self.number, text=self.text, method=method,
            word_ids=self.visual['word_ids'] if self.visual else [],
            bbox=self.visual['bbox'] if self.visual else None,
            coordinate_system=COORDINATES if self.visual else None)


HEADINGS = {
    'summary': ('summary','professional summary','profile','professional profile','objective','career objective','about me'),
    'experience': ('experience','work experience','professional experience','employment','employment history','work history','career history','relevant experience'),
    'education': ('education','academic background','academic qualifications','educational qualifications'),
    'skills': ('skills','technical skills','core skills','key skills','core competencies','competencies','areas of expertise','skills and tools','technologies'),
    'certifications': ('certifications','certificates','licenses','licenses and certifications','professional certifications'),
    'projects': ('projects','personal projects','selected projects','academic projects','selected work'),
    'languages': ('languages','language skills'),
    'volunteering': ('volunteering','volunteer experience','community involvement'),
    'activities': ('activities','awards and activities','extracurricular activities'),
    'awards': ('awards','honors','honours','awards and honors','achievements'),
    'publications': ('publications','publication'),
    'research': ('research','research experience'),
    'leadership': ('leadership','leadership experience'),
    'references': ('references',),
    'contact': ('contact','contact information','personal information','personal details'),
}
HEADINGS['skills'] += ('key proficiencies','software skills')
HEADINGS['experience'] += ('professional it experience','additional work experience','additionl work experience','technical internship experience')
HEADER_MAP = {alias: key for key, aliases in HEADINGS.items() for alias in aliases}
TITLE = re.compile(r'\b(engineer|engineering intern|developer|manager|director|analyst|recruiter|specialist|consultant|executive|coordinator|architect|designer|scientist|accountant|administrator|nurse|officer|technician|intern|lead|president|founder|founding team member|trainee|cashier|cook|busser|secretary|scout|participant|athlete|instructor|advisor|representative|associate|partner|head|assistant|supervisor|sourcer)\b', re.I)
EMAIL = re.compile(r'(?<![\w.+-])[A-Z0-9.!#$%&\x27*+/=?^_`{|}~-]+@[A-Z0-9](?:[A-Z0-9.-]*[A-Z0-9])?\.[A-Z]{2,}(?![\w.-])', re.I)
LINK = re.compile(r'(?:(?:https?://|www\.)[^\s<>|]+|(?:linkedin\.com/|github\.com/)[^\s<>|]+)', re.I)
BULLET = re.compile(r'^\s*(?:[\u2022\u25cf\u25aa\u25e6*]|-\s)')
DEGREE = re.compile(r'\b(?:bachelor|master|doctor|ph\.?d|mba|b\.?sc|m\.?sc|b\.?s\.?|m\.?s\.?|b\.?a\.?|m\.?a\.?|b\.?tech|m\.?tech|associate|diploma|certificate)\b', re.I)
INSTITUTION = re.compile(r'\b(university|college|institute|school|academy|polytechnic|hochschule|universit[aä]t)\b', re.I)
US_STATES = 'Alabama Alaska Arizona Arkansas California Colorado Connecticut Delaware Florida Georgia Hawaii Idaho Illinois Indiana Iowa Kansas Kentucky Louisiana Maine Maryland Massachusetts Michigan Minnesota Mississippi Missouri Montana Nebraska Nevada Ohio Oklahoma Oregon Pennsylvania Tennessee Texas Utah Vermont Virginia Washington Wisconsin Wyoming'.split()
US_STATES += ['New Hampshire','New Jersey','New Mexico','New York','North Carolina','North Dakota','Rhode Island','South Carolina','South Dakota','West Virginia','District of Columbia']
US_CODES = 'AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC'.split()


def normalize_heading(text):
    return re.sub(r'\s+', ' ', text.lower().replace('&','and').strip(' :\t-\u2014'))


def heading_category(text):
    normalized=normalize_heading(text)
    if normalized in HEADER_MAP:
        return HEADER_MAP[normalized]
    # Controlled modifiers, not arbitrary sentences containing "experience".
    if re.fullmatch(r'(?:(?:additional|professional|relevant|related|previous|other|technical|it|industry|work|employment)\s+){1,4}experience',normalized):
        return 'experience'
    return None


def normalized_text(text):
    return unicodedata.normalize('NFKC', text).replace('\u200b', '').strip()


def reading_lines(page):
    """Separate a repeated sidebar only when aligned section headings support it.

    Keep original page/line coordinates; never apply column splitting from gaps alone.
    """
    rows = page.text.splitlines()
    anchors = []
    for i, row in enumerate(rows):
        for match in re.finditer(r'\S.*?(?=\s{4,}|$)', row):
            if match.start() > 40 and heading_category(match.group()):
                anchors.append((i, match.start()))
    for first, column in anchors:
        aligned = [(i,c) for i,c in anchors if abs(c-column)<=2]
        if len(aligned)<3:
            continue
        start = min(i for i,c in aligned)
        # A continuous whitespace gutter distinguishes columns from right-aligned dates.
        cut = min(c for i,c in aligned)-1
        if any(len(row)>cut and row[cut].strip() for row in rows[start:]):
            continue
        output = [(i+1,row) for i,row in enumerate(rows[:start])]
        output += [(i+1,rows[i][:cut]) for i in range(start,len(rows))]
        output += [(i+1,rows[i][cut:]) for i in range(start,len(rows))]
        return output, True
    return list(enumerate(rows,1)), False


def split_sections(pages, decisions=None):
    sections = {'header': []}
    current = 'header'
    for page in pages:
        layout=LayoutIndex(page)
        for number, raw in reading_lines(page)[0]:
            value = normalized_text(raw)
            # Repair whitespace inside date tokens, not arbitrary words/numbers.
            value = re.sub(rf'({MONTH})\s+\.\s*(?=(?:19|20)\d{{2}})', r'\1. ', value, flags=re.I)
            value = re.sub(rf'({MONTH}\.?\s+)((?:19|20))\s+(\d{{2}})(?!\d)', r'\1\2\3', value, flags=re.I)
            # PDF positioning can glue an employer's last word to a month name.
            value = re.sub(rf'(?<=[a-z])(?={MONTH}\s+(?:19|20)\d{{2}})', ' ', value)
            line = Line(value, page.page, number,layout.describe(raw))
            if re.fullmatch(r'(?:page\s*)?\d+(?:\s*(?:of|/)\s*\d+)?', value, re.I):
                continue
            heading = heading_category(value)
            # Visual cues support a textual category; bold company names alone
            # never become headings. Unknown heading-like blocks are quarantined.
            if not heading and current!='header' and line.visual and len(value.split())<=6 and not RANGE.search(value) and not BULLET.match(value):
                v=line.visual
                emphasized=v['bold'] or v['larger']
                separated=v['gap_above'] is not None and v['gap_above']>=max(3,v['body_size']*0.5)
                heading_shape=value.isupper() or v['larger']
                if emphasized and separated and heading_shape and not TITLE.search(value) and not INSTITUTION.search(value):
                    categories=set()
                    lower=value.casefold()
                    for token,category in [('career','experience'),('employment','experience'),('experience','experience'),
                            ('education','education'),('academic','education'),('skills','skills'),('expertise','skills'),
                            ('projects','projects'),('research','research'),('leadership','leadership')]:
                        if re.search(r'\b'+token+r'\b',lower): categories.add(category)
                    if 'research' in categories: categories.discard('experience')
                    if 'leadership' in categories: categories.discard('experience')
                    heading=next(iter(categories)) if len(categories)==1 else ('unclassified:'+normalize_heading(value) if categories else None)
                    if decisions is not None and heading:
                        decisions.append(ExtractionDecision(field=f'sections.page{page.page}.line{number}',
                            selected=heading,status='selected' if len(categories)==1 else 'review',
                            reason='Textual category plus font emphasis and vertical separation.' if len(categories)==1 else 'Heading-like block has no unique category; retained separately for review.',
                            alternatives=[DecisionOption(value=heading,score=3,signals=['font_emphasis','vertical_separation','heading_shape'],evidence=[line.evidence('visual_section_boundary')])]))
            previous=sections.get(current,[])
            if heading and value.islower() and previous and len(previous[-1].text)>80 and not previous[-1].text.endswith(('.',':','!','?')):
                # A wrapped sentence ending with "skills" is not a section heading.
                heading=None
            if not heading and ':' in value:
                prefix, tail = value.split(':', 1)
                heading = heading_category(prefix)
                if current == 'skills' and heading in ('languages','skills'):
                    heading = None
                if heading and not (current == 'skills' and heading == 'languages'):
                    current = heading
                    sections.setdefault(current, []).append(Line(tail.strip(),page.page,number,layout.describe(tail.strip())))
                    continue
            if heading:
                current = heading
                sections.setdefault(current, [])
            else:
                sections.setdefault(current, []).append(line)
    return sections


def find_location(text):
    explicit = re.search(r'\b(?:location|based in|address)\s*:\s*(.+)', text, re.I)
    if explicit:
        return re.split(r'\s[|\u2022]\s', explicit[1])[0].strip()
    for part in re.split(r'\s*[|\u2022]\s*', text):
        if '@' in part or 'http' in part.lower() or len(part) > 100:
            continue
        if part.strip().lower() in ('remote','united states','united kingdom','canada'):
            return part.strip()
        if ',' in part:
            tail = part.split(',',1)[1]
            if any(re.search(r'\b'+re.escape(state)+r'\b',tail,re.I) for state in US_STATES) or any(re.search(r'\b'+code+r'\b',tail) for code in US_CODES):
                return part.strip()
            if re.search(r'\b(United States|USA|US|United Kingdom|UK|Canada|India|Australia|Germany|France|Spain|Singapore|Ireland|Maharashtra)\b',tail,re.I):
                return part.strip()
    return None


def name_candidate(text):
    text = re.sub(r'^(?:name|full name)\s*:\s*','',text,flags=re.I)
    text = re.split(r'\s*[|\u2022]\s*',text)[0].strip()
    if re.search(r'\b(?:candidate|student|MBA|PhD|BSc|MSc)\b',text,re.I):
        return None
    if TITLE.search(text) or INSTITUTION.search(text) or normalize_heading(text) in HEADER_MAP:
        return None
    if any(x in text.lower() for x in ('resume','curriculum','contact','portfolio','phone','email','address')):
        return None
    text = re.sub(r'(?<=[A-Za-z])-\s+(?=[A-Z][a-z])', '-', text)
    words = text.split()
    if not 2 <= len(words) <= 5 or len(text)>70 or any(c.isdigit() for c in text) or any(c in text for c in '@/:,'):
        return None
    if not all(any(c.isalpha() for c in word) and all(c.isalpha() or c in "-'.\u2019" for c in word) for word in words):
        return None
    if all(word[0].isupper() or word.lower() in ('de','van','von','da','del','la','bin') for word in words):
        return ' '.join(words)
    return None


def contact_and_identity(sections, links, default_region):
    header = [l for key in ('header','contact') for l in sections.get(key,[]) if l.text]
    candidate = Candidate()
    evidence = {}
    warnings = []
    def add(path, line, method):
        evidence.setdefault(path, []).append(line.evidence(method))
    for line in header[:12]:
        if candidate.full_name is None and not find_location(line.text):
            found = name_candidate(line.text)
            if found:
                candidate.full_name = found
                add('candidate.full_name',line,'header_name_heuristic')
                warnings.append(Warning(code='name_inferred',message='Name was identified from the resume header; review it.',field='candidate.full_name'))
        if candidate.headline is None and TITLE.search(line.text) and not EMAIL.search(line.text) and len(line.text)<140:
            candidate.headline = ' | '.join(p.strip() for p in re.split(r'[|\u2022]',line.text) if not find_location(p))
            add('candidate.headline',line,'header_title')
        if candidate.location is None:
            location = find_location(re.split(r'\s{3,}',line.text)[0]) or find_location(line.text)
            if location:
                candidate.location = location
                add('candidate.location',line,'header_location_pattern')
    contact_lines = header + sections.get('summary',[])
    # Avoid harvesting referee/recruiter contacts from the rest of the document.
    for line in contact_lines:
        for email in EMAIL.findall(line.text):
            value = email.lower().strip('|').rstrip('.')
            # Icon fonts sometimes render as an extra letter next to an address.
            for target in links:
                address=unquote(target[7:].split('?')[0]).lower() if target.lower().startswith('mailto:') else ''
                if address and value.endswith(address) and value != address:
                    value=address
            if value not in candidate.contact.emails:
                candidate.contact.emails.append(value)
                add('candidate.contact.emails',line,'email_pattern')
        for match in phonenumbers.PhoneNumberMatcher(re.sub(r'(?<=\d)-[ \t]+(?=\d{4}\b)', '-', line.text), default_region, leniency=phonenumbers.Leniency.POSSIBLE):
            phone = phonenumbers.format_number(match.number,phonenumbers.PhoneNumberFormat.E164)
            if match.number.extension:
                phone += ' ext. ' + match.number.extension
            if phone not in candidate.contact.phones:
                candidate.contact.phones.append(phone)
                add('candidate.contact.phones',line,'phone_pattern_region_'+default_region)
    for line in header:
        link_text=re.sub(r'\s+(?=\.com\b)', '',line.text)
        link_text=re.sub(r'(linkedin\.com/in/\S+)\s+(?=[a-zA-Z0-9_-]+(?:\s*\||$))',r'\1',link_text)
        for link in LINK.findall(link_text):
            value = link.rstrip('.,;)')
            if not value.startswith(('http://','https://')):
                value = 'https://' + value
            value=canonical_link(value)
            if not usable_profile_link(value):
                warnings.append(Warning(code='incomplete_profile_link',message='A generic social-site URL was excluded from candidate profiles.',field='candidate.contact.links'))
                continue
            if value not in candidate.contact.links:
                candidate.contact.links.append(value)
                add('candidate.contact.links',line,'url_pattern')
    for link in links:
        # Only use hidden contact targets when candidate contact is otherwise missing.
        if link.lower().startswith('mailto:') and not candidate.contact.emails:
            value = unquote(link[7:].split('?')[0])
            if EMAIL.fullmatch(value):
                candidate.contact.emails.append(value.lower())
                evidence.setdefault('candidate.contact.emails',[]).append(Evidence(text=link,method='document_hyperlink_unassigned'))
                warnings.append(Warning(code='contact_link_review',message='Email came from a document hyperlink; confirm it belongs to the candidate.'))
        elif link.startswith(('http://','https://')):
            value=canonical_link(link)
            host=urlsplit(value).hostname or ''
            path=urlsplit(value).path.strip('/')
            is_profile=(host=='linkedin.com' and path.startswith('in/')) or (host=='github.com' and len(path.split('/'))==1)
            in_header=any(host in l.text.replace('www.','') and (not path or path in l.text) for l in header)
            if not usable_profile_link(value):
                warnings.append(Warning(code='incomplete_profile_link',message='An embedded social link has no profile identifier; retained only in document_links.',field='candidate.contact.links'))
                continue
            visible=[x for x in candidate.contact.links if urlsplit(x).hostname==host]
            if visible and value not in visible:
                warnings.append(Warning(code='profile_link_conflict',message='Visible and embedded profile URLs disagree; the embedded target was not selected.',field='candidate.contact.links'))
                continue
            if (is_profile or in_header) and value not in candidate.contact.links:
                candidate.contact.links.append(value)
                evidence.setdefault('candidate.contact.links',[]).append(Evidence(text=link,method='document_profile_link'))
    candidate.summary = '\n'.join(l.text for l in sections.get('summary',[]) if l.text) or None
    if candidate.summary:
        evidence['candidate.summary'] = [l.evidence('summary_section') for l in sections['summary'] if l.text]
    return candidate,evidence,warnings


def usable_profile_link(value):
    parts=urlsplit(value)
    host=(parts.hostname or '').removeprefix('www.')
    path=parts.path.strip('/')
    if host=='github.com': return bool(path) and len(path.split('/'))==1
    if host=='linkedin.com': return bool(path) and path not in ('in','pub','company','login','signup')
    return True


def canonical_link(value):
    parts=urlsplit(value)
    host=(parts.hostname or '').lower().removeprefix('www.')
    return urlunsplit((parts.scheme.lower(),host,parts.path.rstrip('/'),parts.query,''))


def choose_name(sections,candidate,evidence,warnings,decisions):
    """Rank plausible header names; ambiguous alternatives are not auto-selected.

    Integer rule weights are explanations, not calibrated probabilities.
    """
    options={}
    for line in sections.get('header',[])[:12]:
        name=name_candidate(line.text)
        if not name or find_location(line.text): continue
        signals=['name_text_pattern'];score=2
        if line.visual:
            if line.visual['larger']: score+=2;signals.append('larger_than_body_text')
            if line.visual['bold']: score+=1;signals.append('bold_font_hint')
        option=DecisionOption(value=name,score=score,signals=signals,evidence=[line.evidence('name_text_and_layout')])
        if name not in options or score>options[name].score: options[name]=option
    if not options: return
    ranked=sorted(options.values(),key=lambda option:option.score,reverse=True)
    ambiguous=len(ranked)>1 and ranked[0].score-ranked[1].score<2
    if ambiguous:
        candidate.full_name=None
        evidence.pop('candidate.full_name',None)
        warnings.append(Warning(code='ambiguous_name',message='Multiple plausible header names have similar evidence. No name was selected.',field='candidate.full_name'))
    else:
        candidate.full_name=ranked[0].value
        evidence['candidate.full_name']=ranked[0].evidence
    decisions.append(ExtractionDecision(field='candidate.full_name',selected=candidate.full_name,
        status='ambiguous' if ambiguous else 'selected',
        reason='Rule scores are too close to select safely.' if ambiguous else 'Selected from header text patterns and available font evidence; still unverified.',
        alternatives=ranked))


def parse_skills(sections):
    vocabulary = json.loads(Path(__file__).with_name('skills.json').read_text(encoding='utf-8'))
    lines = [l for key,values in sections.items() if key in ('skills','experience','summary','projects','header') for l in values if l.text]
    result = {}
    for category, skills in vocabulary.items():
        for name, aliases in skills.items():
            pattern = re.compile(r'(?<![\w+#])(?:'+'|'.join(re.escape(a) for a in aliases)+r')(?![\w+#])',re.I)
            hits = []
            for line in lines:
                match = pattern.search(re.sub(r'(?<=\w)\s+-\s*(?=\w)', '-', line.text))
                if match and not re.search(r'\b(?:no|without|not|lack of)\s+(?:\w+\s+){0,2}$',line.text[:match.start()],re.I):
                    hits.append(line.evidence('skill_vocabulary_mention'))
            if hits:
                result[name.casefold()] = Skill(name=name,category=category,evidence=hits[:5])
    # Join wrapped skill lines, then split only outside parentheses. Preserve
    # evidence for each contributing source line rather than inventing proficiency.
    groups=[]
    for line in sections.get('skills',[]):
        if not line.text: continue
        if ':' in line.text or not groups or ':' not in groups[-1][0].text:
            groups.append([line])
        else:
            groups[-1].append(line)
    aliases={alias.casefold():name for group in vocabulary.values() for name,values in group.items() for alias in [name,*values]}
    for group in groups:
        value=''
        for n,l in enumerate(group):
            fragment=l.text.split(':',1)[-1] if n==0 else l.text
            # Preserve wrapped phrases; labelled subcategories start separate groups.
            separator=' '
            value += (separator if value else '')+fragment
        # Wide spacing within sidebar skill lists separates cells.
        value=re.sub(r'(?<=\w)\s+-\s*(?=\w)', '-',value)
        value=re.sub(r'\s{3,}', ' | ',value)
        depth=0;items=[];part=''
        for char in value:
            if char=='(': depth+=1
            if char==')': depth=max(0,depth-1)
            if char in ',;|•' and depth==0:
                items.append(part);part=''
            else: part+=char
        items.append(part)
        for item in items:
            item=re.sub(r'\s+',' ',item).strip(' -*\t.').removeprefix('and ')
            if not item or len(item)>100 or len(item.split())>12: continue
            # Common combined lists; do not split CI/CD or C#/.NET accidentally.
            pieces=re.split(r'\s+and\s+',item) if ' and ' in item else [item]
            for item in pieces:
                key=item.casefold()
                base=re.sub(r'\s*\(.*\)$','',item).strip().casefold()
                known=aliases.get(key) or aliases.get(base)
                if known:
                    if known.casefold() not in result:
                        category=next(c for c,v in vocabulary.items() if known in v)
                        result[known.casefold()]=Skill(name=known,category=category,evidence=[l.evidence('skills_section') for l in group])
                elif '/' in item and all(p.casefold() in aliases for p in item.split('/')):
                    for token in item.split('/'):
                        known=aliases[token.casefold()]
                        if known.casefold() not in result:
                            result[known.casefold()]=Skill(name=known,category='technical',evidence=[l.evidence('skills_section') for l in group])
                else:
                    result.setdefault(key,Skill(name=item,category='explicit_resume_list',evidence=[l.evidence('skills_section') for l in group]))
    return sorted(result.values(),key=lambda s:s.name.casefold())


def identify_job(lines):
    title = company = location = None
    for line in lines:
        text = re.sub(r'\b(?:Summers?|Winters?|Springs?|Autumns?|Falls?)\s+(?='+TOKEN+r')', '', line.text, flags=re.I)
        text = RANGE.sub('',text).strip(' |,;-\u2013\u2014')
        if not text or BULLET.match(text):
            continue
        explicit = re.match(r'(title|role|company|employer|location)\s*:\s*(.+)',text,re.I)
        if explicit:
            key,value=explicit[1].lower(),explicit[2].strip()
            if key in ('title','role'): title=value
            elif key in ('company','employer'): company=value
            else: location=value
            continue
        # Employer, role, city/state (or a pipe before location).
        employer_role = re.match(r'^([^|]+?),\s*([^,|]+)(?:,\s*|\s*\|\s*)(.+)$', text)
        if employer_role and TITLE.search(employer_role[2]) and find_location(employer_role[3].strip(' ,')):
            text = ' | '.join([employer_role[1], employer_role[2], employer_role[3].strip(' ,')])
        # Role, employer, city/state: preserve commas in the location.
        first_parts=text.split(', ',1)
        if len(first_parts)==2 and TITLE.search(first_parts[0]) and not re.search(r'\b(?:Inc|LLC|Ltd|Corp)\b',first_parts[0],re.I):
            employer_parts=first_parts[1].split(', ',1)
            if len(employer_parts)==2 and find_location(employer_parts[1]):
                text=' | '.join([first_parts[0],*employer_parts])
        # Comma before a role is a boundary; commas inside employer names are not.
        comma_parts=text.rsplit(', ',1)
        if len(comma_parts)==2 and TITLE.search(comma_parts[1]) and not find_location(comma_parts[1]):
            text=' | '.join(comma_parts)
        parts = [p.strip(' –—-') for p in re.split(r'\s{3,}|\s+at\s+|\s*@\s*|\s*\|\s*|\s+[\u2013\u2014-]\s+',text) if p.strip()]
        for part in parts:
            located = find_location(part)
            if located and location is None:
                location=located
            elif TITLE.search(part) and title is None and not re.search(r'\b(?:Inc\.?|Ltd\.?|LLC|Corp\.?|Limited)\b',part,re.I):
                title=part
            elif company is None and len(part)<120 and len(part.split())<=12 and (not part.endswith('.') or re.search(r'\b(?:Inc|Ltd|Co|Corp)\.$',part,re.I)):
                company=part
    return title,company,location


def header_line(line):
    text=re.sub(r'\s+',' ',line.text).strip()
    if not text or BULLET.match(text) or len(text)>145:
        return False
    if text.endswith('.') and not re.search(r'\b(?:Inc|Ltd|Co|Corp)\.$',text,re.I):
        return False
    # Do not turn wrapped achievements into employers.
    if re.match(r'(?i)^(built|developed|managed|led|engineered|designed|implemented|delivered|utilized|collaborated|automated|improved|reduced|increased)\b',text):
        return False
    return True


def parse_experience(lines, decisions=None, field_prefix='experience'):
    matches=[(i,RANGE.search(line.text)) for i,line in enumerate(lines) if not BULLET.match(line.text) and RANGE.search(line.text)]
    roles=[]
    starts=[]
    for pos,(i,match) in enumerate(matches):
        prefix=lines[i].text[:match.start()].strip(' |,;-\u2013\u2014')
        start=i
        prefix_title,prefix_company,_=identify_job([Line(prefix,0,0)])
        if not (prefix_title and prefix_company):
            floor=matches[pos-1][0]+1 if pos else 0
            for j in range(i-1,max(floor-1,i-4),-1):
                value=lines[j].text
                if not header_line(lines[j]):
                    break
                if j<i-1 and prefix_title:
                    break
                start=j
        starts.append(start)
    for pos,(i,match) in enumerate(matches):
        start=starts[pos]
        end=starts[pos+1] if pos+1<len(starts) else len(lines)
        header_end=i+1
        # Company/date -> title, or title/date -> company, then bullets.
        for j in range(i+1,min(end,i+3)):
            if not header_line(lines[j]):
                break
            known_title,known_company,_=identify_job(lines[start:header_end])
            next_title,next_company,_=identify_job([lines[j]])
            if not ((known_title is None and next_title) or (known_company is None and next_company)):
                break
            header_end=j+1
        header=lines[start:header_end]
        title,company,location=identify_job(header)
        for key,column in [('title',0),('company',1)]:
            choices={}
            for source in header:
                value=identify_job([source])[column]
                if value:
                    choices.setdefault(value,[]).append(source.evidence('job_header_candidate'))
            if len(choices)>1:
                if key=='title': title=None
                else: company=None
                if decisions is not None:
                    decisions.append(ExtractionDecision(field=f'{field_prefix}.{pos}.{key}',status='ambiguous',
                        reason='Multiple different values fit this job header; manual selection is required.',
                        alternatives=[DecisionOption(value=value,score=1,signals=['job_header_text'],evidence=items) for value,items in choices.items()]))
        seasonal = re.search(r'\b(Summers?|Winters?|Springs?|Autumns?|Falls?)\s*$', lines[i].text[:match.start()], re.I)
        role=Experience(date_context=(seasonal[1]+' '+match.group()) if seasonal else None, is_seasonal=bool(seasonal), title=title,company=company,location=location,
            start_date=parse_date(match['start']),end_date=parse_date(match['end']),
            is_current=match['end'].lower() in ('present','current','now','ongoing'),
            description=join_bullets(lines[header_end:end]),
            raw_text='\n'.join(l.text for l in lines[start:end]),
            evidence=[l.evidence('work_section_date_block') for l in header if l.text],
            needs_review=bool(seasonal) or not bool(title and company) or any(TITLE.search(l.text) and not BULLET.match(l.text)
                             and len(l.text)<100 and not l.text.endswith('.') for l in lines[header_end:end]))
        roles.append(role)
    if matches and starts[0]>0 and any(l.text for l in lines[:starts[0]]):
        prefix=lines[:starts[0]]
        title,company,location=identify_job([l for l in prefix if l.text][:3])
        roles.insert(0,Experience(title=title,company=company,location=location,
            raw_text='\n'.join(l.text for l in prefix),evidence=[l.evidence('unassigned_work_prefix') for l in prefix if l.text],
            needs_review=True))
    # Undated blocks are still retained, with no made-up interval.
    if not matches and any(l.text for l in lines):
        blocks=[]; block=[]
        for line in [*lines,Line('',0,0)]:
            if not line.text:
                if block: blocks.append(block); block=[]
            else: block.append(line)
        for block in blocks:
            title,company,location=identify_job(block[:3])
            roles.append(Experience(title=title,company=company,location=location,raw_text='\n'.join(l.text for l in block),
                description=[l.text for l in block[2:]],evidence=[l.evidence('undated_work_block') for l in block],needs_review=True))
    return roles


def join_bullets(lines):
    result=[]
    active=False
    for line in lines:
        text=line.text.strip()
        if not text:
            active=False
            continue
        if BULLET.match(text):
            result.append(BULLET.sub('',text).strip())
            active=True
        elif active and result:
            result[-1]+=' '+text
        else:
            result.append(text)
    return result


def parse_projects(lines):
    projects=[]
    header=None
    body=[]
    def finish():
        if header is None: return
        parts=header.text.split('|',1)
        projects.append(Project(name=parts[0].strip(),
            technologies=[x.strip() for x in parts[1].split(',') if x.strip()] if len(parts)>1 else [],
            description=join_bullets(body),raw_text='\n'.join(x.text for x in [header,*body]),
            evidence=[x.evidence('project_section') for x in [header,*body]],
            needs_review=not bool(body)))
    for line in lines:
        if not line.text: continue
        is_header=not BULLET.match(line.text) and ('|' in line.text or header is None or
            (len(line.text)<100 and (line.text.endswith('Project') or bool(line.visual and line.visual.get('bold')))))
        if is_header:
            finish();header=line;body=[]
        else: body.append(line)
    finish()
    return projects


def education_coursework(lines):
    collected=[]
    active=False
    for line in lines:
        if re.search(r'\b(?:relevant\s+)?coursework\s*:',line.text,re.I):
            collected.append(line);active=True
        elif active and line.text and not BULLET.match(line.text) and not DEGREE.match(line.text) and not INSTITUTION.search(line.text) and not RANGE.search(line.text) and ':' not in line.text:
            collected.append(line)
        else:
            active=False
    return join_bullets(collected)


def parse_education(lines):
    # Both institution-first and degree-first resumes are common. A new dated
    # heading starts another block, not the university line beneath that degree.
    blocks=[]; block=[]
    for line in lines:
        text=line.text
        if not text:
            continue
        dated=bool(RANGE.search(text))
        degree=bool(DEGREE.match(text) or re.match(r"B\.E\.\s",text,re.I))
        institution=bool(INSTITUTION.search(text))
        existing_date=any(RANGE.search(x.text) for x in block)
        existing_degree=any(DEGREE.match(x.text) or re.match(r"B\.E\.\s",x.text,re.I) for x in block)
        existing_institution=any(INSTITUTION.search(x.text) for x in block)
        if block and ((dated and existing_date and (degree or institution)) or
                      (degree and existing_degree and not BULLET.match(text)) or
                      (institution and existing_institution and not existing_date and not degree and not BULLET.match(text))):
            blocks.append(block);block=[]
        block.append(line)
    if block: blocks.append(block)
    results=[]
    grade_pattern=re.compile(r"\b(?:C?GPA|Grade)\s*[:\-]*\s*([0-9]+(?:\.[0-9]+)?(?:\s*/\s*[0-9]+(?:\.[0-9]+)?)?)",re.I)
    graduation_pattern=re.compile(rf'\b(?:(?:expected\s+)?graduation|expected(?:\s+graduation)?|graduated)\s*:?\s*({TOKEN})',re.I)
    for block in blocks:
        degree = institution = field = location = grade = None
        start=end=None
        expected=False
        for line in block:
            if BULLET.match(line.text) or re.match(r'(?i)^coursework',line.text):
                continue
            dates=RANGE.search(line.text)
            if dates and start is None:
                start=parse_date(dates['start']);end=parse_date(dates['end'])
            graduation=graduation_pattern.search(line.text)
            if graduation and end is None:
                end=parse_date(graduation[1])
                expected=bool(re.search(r'\bexpected\b',graduation[0],re.I))
            gm=grade_pattern.search(line.text)
            if gm: grade=gm[1]
            if grade is None and any(re.search(r'\bGrade\s*:',x.text,re.I) for x in block):
                ratio=re.search(r'(\d+(?:\.\d+)?\s*/\s*\d+(?:\.\d+)?)\s*$',line.text)
                if ratio: grade=ratio[1]
            clean=RANGE.sub('',line.text)
            clean=graduation_pattern.sub('',clean)
            clean=re.sub(r'\(\s*\)', '', grade_pattern.sub('',clean)).strip(' .|')
            # On a single line, separate an institution from a following degree.
            clean=re.sub(r",\s*(?=(?:Master|Bachelor|Doctor|MBA|B\.E\.)\b)",' | ',clean,flags=re.I)
            # A wide gap after 'in' can be PDF word positioning within a degree.
            clean=re.sub(r'\bin\s{3,}(?=\S)', 'in ', clean)
            parts=re.split(r'\s*\|\s*|\s{3,}',clean)
            for part in parts:
                part=part.strip(' .|,')
                if not part: continue
                if DEGREE.match(part) or re.match(r'B\.E\.\s',part,re.I):
                    if degree is None:
                        degree=part
                        fm=re.search(r"^(?:Bachelor|Master|Doctor)(?:['’]s)?\s+(?:of|in)\s+(.+)",part,re.I)
                        if fm:
                            field=fm[1]
                            field=re.sub(r'^(?:Science|Arts|Engineering)\s+in\s+','',field,flags=re.I)
                            if re.match(r'^(?:Engineering|Science|Arts),',field,re.I): field=field.split(',',1)[1].strip()
                            field=re.sub(r'^(?:Engineering|Science|Arts)\s*\([^)]*\)\s*-\s*','',field,flags=re.I)
                        elif re.match(r'B\.E\.\s',part,re.I):
                            field=re.sub(r'^B\.E\.\s*','',part,flags=re.I)
                        if field:
                            field=re.split(r',?\s+(?:with\b|Minor:)',field,flags=re.I)[0].rstrip(' .,')
                elif INSTITUTION.search(part) and institution is None:
                    institution=part
                    if ' – ' in institution or ' - ' in institution:
                        left,right=re.split(r'\s+[–-]\s+',institution,maxsplit=1)
                        if find_location(right): institution,location=left,right
                    if location is None and ',' in institution:
                        left,right=institution.split(',',1)
                        if not INSTITUTION.search(right):
                            institution=left.strip();location=right.strip()
                elif find_location(part):
                    location=find_location(part)
        if not degree and not institution:
            continue
        results.append(Education(degree=degree,institution=institution,field_of_study=field,
            location=location,start_date=start,end_date=end,grade=grade,end_date_expected=expected,
            coursework=education_coursework(block),
            raw_text='\n'.join(l.text for l in block),evidence=[l.evidence('education_section') for l in block]))
    return results


def parse(extraction, as_of: date, default_region='US'):
    decisions=[]
    sections=split_sections(extraction.pages,decisions)
    candidate,evidence,warnings=contact_and_identity(sections,extraction.links,default_region)
    choose_name(sections,candidate,evidence,warnings,decisions)
    for decision in decisions:
        if decision.status=='review':
            warnings.append(Warning(code='unclassified_visual_section',message=decision.reason,field=decision.field))
    warnings = [*extraction.warnings,*warnings]
    if any(reading_lines(p)[1] for p in extraction.pages):
        warnings.append(Warning(code='columns_reordered',message='Aligned sidebar headings were used to read columns separately. Verify the reading order.'))
    work_lines=sections.get('experience',[])
    roles=parse_experience(work_lines,decisions)
    if not work_lines:
        warnings.append(Warning(code='no_work_section',message='No recognized work-history section. Original text remains available.',field='experience'))
    if any(r.needs_review for r in roles):
        warnings.append(Warning(code='job_boundary_review',message='Some job titles, companies or date boundaries need review.',field='experience'))
    stated=[]
    for key in ('header','summary'):
        for line in sections.get(key,[]):
            for match in re.finditer(r'\b(?:(over|more than|at least|approximately)\s+)?(\d+(?:\.\d+)?)\s*(\+)?\s*(?:years?|yrs?)\s+(?:(?:of|professional|work|industry|total)\s+){0,3}(?:experience|building|working|developing)\b',line.text,re.I):
                stated.append((float(match[2]),match[1] or ('at least' if match[3] else 'stated'),line))
    stated_value=stated[0][0] if stated else None
    if len({x[0] for x in stated})>1:
        warnings.append(Warning(code='conflicting_stated_experience',message='Multiple different experience totals are stated; no single total was selected.'))
        stated_value=None
    if stated:
        evidence['experience_total.stated_years']=[x[2].evidence('stated_experience_pattern') for x in stated]
    total,date_warnings=calculate_experience(roles,as_of,stated_value,stated[0][1] if stated_value is not None else None)
    warnings.extend(date_warnings)
    skills=parse_skills(sections)
    missing=[]
    education=parse_education(sections.get('education',[]))
    research=parse_experience(sections.get('research',[]),decisions,'research_experience')
    leadership=parse_experience(sections.get('leadership',[]),decisions,'leadership_experience')
    activities=parse_experience(sections.get('activities',[]),decisions,'activities')
    for section,items in [('activities',activities),('experience',roles),('research_experience',research),('leadership_experience',leadership)]:
        for index,role in enumerate(items):
            for key in ('title','company','start_date','end_date'):
                if getattr(role,key) is None: missing.append(f'{section}.{index}.{key}')
    for index,entry in enumerate(education):
        for key in ('institution','degree','field_of_study'):
            if getattr(entry,key) is None: missing.append(f'education.{index}.{key}')
    for key,value in [('candidate.full_name',candidate.full_name),('candidate.contact.emails',candidate.contact.emails),
                      ('candidate.contact.phones',candidate.contact.phones),('candidate.location',candidate.location),
                      ('experience',roles),('skills',skills)]:
        if not value: missing.append(key)
    if candidate.full_name and candidate.full_name.lower() in ('first last','first name last name','your name'):
        warnings.append(Warning(code='template_placeholder',message='The name appears to be a template placeholder; confirm candidate identity.',field='candidate.full_name'))
    for phone in candidate.contact.phones:
        try:
            valid=phonenumbers.is_valid_number(phonenumbers.parse(phone,default_region))
        except phonenumbers.NumberParseException:
            valid=False
        if not valid:
            warnings.append(Warning(code='phone_validation',message='A phone-like value was extracted but fails numbering-plan validation; confirm it before use.',field='candidate.contact.phones'))
    for index,entry in enumerate(education):
        if entry.end_date is None:
            missing.append(f'education.{index}.end_date')
            warnings.append(Warning(code='education_date_missing',message='No supported graduation/end date was extracted; inspect the education text.',field=f'education.{index}.end_date'))
    project_records=parse_projects(sections.get('projects',[]))
    if any(p.needs_review for p in project_records):
        warnings.append(Warning(code='project_boundary_review',message='Some project headings have no associated description; inspect project boundaries.',field='project_records'))
    warnings.append(Warning(code='local_rule_parser',message='Local rules identify explicit text and common layouts. Extracted values are not verified facts; inspect unfamiliar layouts.'))
    return dict(candidate=candidate,experience=roles,experience_total=total,skills=skills,
        education=education,activities=activities,research_experience=research,leadership_experience=leadership,extraction_decisions=decisions,
        project_records=project_records,
        document_links=sorted(set(extraction.links)),
        certifications=[l.text for l in sections.get('certifications',[]) if l.text],
        projects=[l.text for l in sections.get('projects',[]) if l.text],
        languages=[l.text for l in sections.get('languages',[]) if l.text],
        sections={key:[l.text for l in values] for key,values in sections.items()},field_evidence=evidence,
        warnings=warnings,missing_fields=missing)
