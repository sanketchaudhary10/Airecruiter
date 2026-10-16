"""Independent geometry evidence layer; text extraction remains the fallback.

Coordinates are PDF points, origin top-left. They are text bounds supplied by
pdfplumber, not OCR boxes or certainty estimates. No OpenResume code is used.
"""
from collections import Counter
from io import BytesIO
from math import isfinite
from statistics import median
import re
import unicodedata
from .models import LayoutWord, Warning

COORDINATES = 'pdf_points_top_left_x0_y0_x1_y1'
MAX_WORDS = 100_000


def compact(text):
    return re.sub(r'\s+', '',unicodedata.normalize('NFKC',text).replace('\u200b',''))


def add_pdf_layout(data, extraction):
    """Optional evidence must never make otherwise-readable text disappear."""
    try:
        import pdfplumber
    except ImportError:
        extraction.warnings.append(Warning(code='layout_unavailable',message='Install current requirements-resume.txt for PDF coordinates; text-only parsing was used.'))
        return
    try:
        count=0
        with pdfplumber.open(BytesIO(data),password='') as document:
            for saved,page in zip(extraction.pages,document.pages):
                if saved.method!='pdf_text': continue
                words=[]
                for item in page.extract_words(x_tolerance=1.5,y_tolerance=3,
                        extra_attrs=['fontname','size'],use_text_flow=False):
                    count+=1
                    if count>MAX_WORDS: raise ValueError('Layout word limit exceeded')
                    bounds=(item['x0'],item['top'],item['x1'],item['bottom'])
                    if not all(isfinite(v) for v in (*bounds,item['size'])): continue
                    if bounds[2]<bounds[0] or bounds[3]<bounds[1]: continue
                    font=item.get('fontname','')
                    words.append(LayoutWord(id=len(words),text=item['text'],bbox=tuple(round(x,3) for x in bounds),
                        font_name=font,font_size=round(item['size'],3),
                        bold_hint=bool(re.search(r'bold|black|demi',font,re.I)),upright=item.get('upright',True)))
                saved.width=float(page.width);saved.height=float(page.height)
                saved.words=words;saved.coordinate_system=COORDINATES
                page.close()
    except Exception:
        # All-or-nothing metadata prevents partial evidence being mistaken for complete.
        for saved in extraction.pages:
            saved.words=[];saved.width=saved.height=None;saved.coordinate_system=None
        extraction.warnings.append(Warning(code='layout_unavailable',message='PDF layout evidence could not be read within supported limits; text-only parsing was used.'))


class LayoutIndex:
    def __init__(self,page):
        self.page=page
        self.rows=[]
        for word in sorted((w for w in page.words if w.upright),key=lambda w:(w.bbox[1],w.bbox[0])):
            center=(word.bbox[1]+word.bbox[3])/2
            row=next((r for r in reversed(self.rows[-3:]) if abs(r['center']-center)<=max(2,min(word.font_size, r['size'])*0.35)),None)
            if row is None:
                row={'center':center,'size':word.font_size,'words':[]};self.rows.append(row)
            row['words'].append(word)
        for row in self.rows:
            row['words'].sort(key=lambda w:w.bbox[0])
            row['text']=''.join(compact(w.text) for w in row['words'])
        sizes=Counter(round(w.font_size,1) for w in page.words if w.text.strip())
        self.body_size=sizes.most_common(1)[0][0] if sizes else 0

    def match(self,text):
        """Only attach coordinates for a unique contiguous text match on this page."""
        key=compact(text)
        if not key: return []
        matches=[]
        for row in self.rows:
            start=row['text'].find(key)
            if start<0: continue
            if row['text'].find(key,start+1)>=0: return []
            boundaries={0};offset=0
            for word in row['words']:
                offset+=len(compact(word.text));boundaries.add(offset)
            if start not in boundaries or start+len(key) not in boundaries:
                continue
            position=0;selected=[]
            for word in row['words']:
                end=position+len(compact(word.text))
                if position<start+len(key) and end>start: selected.append(word)
                position=end
            matches.append(selected)
        return matches[0] if len(matches)==1 else []

    def describe(self,text):
        words=self.match(text)
        if not words: return None
        bbox=(min(w.bbox[0] for w in words),min(w.bbox[1] for w in words),
              max(w.bbox[2] for w in words),max(w.bbox[3] for w in words))
        size=median(w.font_size for w in words)
        bold=sum(len(w.text) for w in words if w.bold_hint)/max(1,sum(len(w.text) for w in words))>=0.7
        # Nearest preceding text overlapping this horizontal region, not the other column.
        prior=[w.bbox[3] for w in self.page.words if w.bbox[3]<=bbox[1]+0.5 and
               w.bbox[2]>bbox[0] and w.bbox[0]<bbox[2] and w.id not in {x.id for x in words}]
        gap=max(0,bbox[1]-max(prior)) if prior else None
        return {'word_ids':[w.id for w in words],'bbox':bbox,'font_size':size,
                'bold':bold,'larger':bool(self.body_size and size>=self.body_size+1),
                'gap_above':gap,'body_size':self.body_size}
