"""Month-precision date parsing and interval union; no fabricated exact dates."""
from datetime import date
import re
from .models import PartialDate, ExperienceTotal, Warning

MONTHS = {name: index for index, name in enumerate(
    ('jan','feb','mar','apr','may','jun','jul','aug','sep','oct','nov','dec'), 1)}
MONTH = r'(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)'
TOKEN = rf'(?:{MONTH}\.?\s+(?:19|20)\d{{2}}|(?:0?[1-9]|1[0-2])[/.-](?:19|20)\d{{2}}|(?:19|20)\d{{2}}-(?:0[1-9]|1[0-2])|(?:19|20)\d{{2}}|Present|Current|Now|Ongoing)'
RANGE = re.compile(rf'(?<!\w)(?P<start>{TOKEN})\s*(?:[-\u2013\u2014]|\bto\b|\bthrough\b)\s*(?P<end>{TOKEN})(?![\w/.-])', re.I)


def parse_date(text):
    raw = text.strip()
    if raw.lower() in ('present','current','now','ongoing'):
        return PartialDate(raw=raw, precision='present')
    if re.fullmatch(r'(19|20)\d{2}', raw):
        return PartialDate(raw=raw, value=raw, precision='year')
    match = re.fullmatch(r'((?:19|20)\d{2})-(0[1-9]|1[0-2])', raw)
    if match:
        return PartialDate(raw=raw, value=raw, precision='month')
    match = re.fullmatch(r'(\d{1,2})[/.-]((?:19|20)\d{2})', raw)
    if match:
        return PartialDate(raw=raw, value=f'{match[2]}-{int(match[1]):02}', precision='month')
    match = re.fullmatch(r'([A-Za-z]+)\.?\s+((?:19|20)\d{2})', raw)
    if match and match[1][:3].lower() in MONTHS:
        return PartialDate(raw=raw, value=f'{match[2]}-{MONTHS[match[1][:3].lower()]:02}', precision='month')
    return PartialDate(raw=raw)


def bounds(value, as_of):
    if value.precision == 'present':
        return as_of.year*12 + as_of.month-1, as_of.year*12 + as_of.month-1
    if value.precision == 'month':
        year, month = map(int, value.value.split('-'))
        return year*12+month-1, year*12+month-1
    if value.precision == 'year':
        year = int(value.value)
        return year*12, year*12+11
    raise ValueError('Unknown date')


def union_months(intervals):
    merged = []
    for start, end in sorted(intervals):
        if start >= end:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return sum(end-start for start,end in merged)


def calculate_experience(roles, as_of: date, stated=None, qualifier=None):
    result = ExperienceTotal(as_of=as_of.isoformat(), stated_years=stated, stated_qualifier=qualifier)
    warnings = []
    lower, upper = [], []
    current = as_of.year*12 + as_of.month-1
    ambiguous = False
    for i, role in enumerate(roles):
        if role.is_seasonal:
            result.excluded_roles += 1
            warnings.append(Warning(code="seasonal_dates", message="Seasonal employment is preserved but excluded from totals because actual working months are unknown.", field=f"experience.{i}"))
            continue
        if not role.start_date or not role.end_date or role.start_date.precision in ('unknown','present') or role.end_date.precision == 'unknown':
            result.excluded_roles += 1
            continue
        sl, sh = bounds(role.start_date, as_of)
        el, eh = bounds(role.end_date, as_of)
        if sl > current or eh < sl:
            result.excluded_roles += 1
            warnings.append(Warning(code='invalid_job_dates', message='A future-only or reversed work interval was excluded.', field=f'experience.{i}'))
            continue
        if role.end_date.precision != 'present' and eh > current:
            warnings.append(Warning(code='future_end_date', message='Experience was capped at the calculation date.', field=f'experience.{i}'))
        eh = min(eh, current)
        el = min(el, current)
        sh = min(sh, current)
        result.included_roles += 1
        ambiguous |= role.start_date.precision == 'year' or role.end_date.precision == 'year'
        # Half-open intervals, inclusive start/end calendar months.
        lower.append((sh, max(sh, el+1)))
        upper.append((sl, eh+1))
    if result.included_roles:
        result.range_min_months = union_months(lower)
        result.range_max_months = union_months(upper)
        if not ambiguous:
            result.calculated_months = result.range_max_months
            result.calculated_years = round(result.calculated_months/12, 2)
    result.is_complete = bool(roles) and result.excluded_roles == 0 and not ambiguous and not any(r.needs_review for r in roles)
    if ambiguous:
        warnings.append(Warning(code='year_only_dates', message='Year-only work dates allow a range of experience, not an exact total.', field='experience_total'))
    if result.excluded_roles:
        warnings.append(Warning(code='undated_experience', message='Some roles lack usable continuous date intervals; the calculated total is incomplete.', field='experience_total'))
    discrepancy = False
    if stated is not None and result.calculated_years is not None:
        difference = stated - result.calculated_years
        is_lower_bound = (qualifier or '').lower() in ('at least', 'over', 'more than')
        discrepancy = difference > 1 if is_lower_bound else abs(difference) > 1
    if discrepancy:
        warnings.append(Warning(code='experience_discrepancy', message='Stated experience differs from dated work history by more than one year.', field='experience_total'))
    return result, warnings
