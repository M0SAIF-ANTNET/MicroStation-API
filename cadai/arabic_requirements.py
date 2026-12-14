"""Coordinate-based Egyptian Arabic drawing clauses. No model or translation."""
import re

NUM = r'[+-]?\d+(?:\.\d+)?'
POINT = rf'\(\s*({NUM})\s*[,،]\s*({NUM})\s*\)'
POINT_LIST = rf'{POINT}(?:\s*(?:[،,]\s*)?و\s*{POINT})*'
SIZE = rf'({NUM})\s*[x×]\s*({NUM})'
HEIGHT = rf'ب?ارتفاع\s*({NUM})'
LABEL = r'["“]([^"”]{1,200})["”]'
AR = re.compile(r'[\u0600-\u06ff]')
DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹', '01234567890123456789')


def parse(text, add):
    # Mask matched spans at their original offsets. Quoted content is kept
    # exactly as typed, and never interpreted as geometry.
    work = text
    def take(pattern, handler):
        nonlocal work
        for match in re.finditer(pattern, work, re.I):
            handler(match)
            work = work[:match.start()] + ' ' * (match.end() - match.start()) + work[match.end():]

    heights = list(re.finditer(HEIGHT, work))
    common = heights[-1] if len(heights) == 1 and re.search(r'\)\s*ب?ارتفاع\s*' + NUM + r'\s*$', work) else None
    def label(m):
        value, height, x, y = m.groups()
        size = height or (common.group(1) if common else None)
        add('text', {'value': value, 'height': float(size) if size else None, 'x': float(x), 'y': float(y)})
    take(rf'{LABEL}\s*(?:{HEIGHT}\s*)?(?:عند|في)\s*{POINT}', label)
    if common and not re.search(r'["“]', work):
        a,b = common.span()
        work = work[:a] + ' ' * (b-a) + work[b:]

    def line(m):
        a,b,c,d = map(float,m.groups())
        add('line',dict(x1=a,y1=b,x2=c,y2=d))
    segments = []
    def grounded_line(m):
        segments.append(tuple(map(float, m.groups())))
        line(m)
    take(rf'من\s*{POINT}\s*(?:إلى|الى|لـ|ل|→)\s*{POINT}', grounded_line)

    def rect(w,h,x,y):
        add('rectangle',dict(x=float(x),y=float(y),width=float(w),height=float(h)))
    def rects(m):
        w,h = m.group(1,2)
        for x,y in re.findall(POINT, m.group(0)):
            rect(w,h,x,y)
    take(rf'{SIZE}\s*(?:مم\s*)?(?:في|عند)\s*{POINT_LIST}', rects)
    take(rf'(?:في|عند)\s*{POINT}\s*(?:مقاس|بحجم|أبعاد)\s*{SIZE}',
         lambda m: rect(m[3],m[4],m[1],m[2]))

    def circles(m):
        centres = [[float(x),float(y)] for x,y in re.findall(POINT,m[0])]
        for rad in re.findall(rf'\br\s*=?\s*({NUM})',m[0],re.I):
            add('circles',dict(radius=float(rad),count=len(centres),centres=centres))
    take(rf'\br\s*=?\s*{NUM}(?:\s+و\s*r\s*=?\s*{NUM})*\s*(?:في|عند)\s*{POINT_LIST}', circles)

    # An earthing symbol may name a reference point before the explicitly
    # drawn bars, but the reference must actually describe their position.
    def ground_anchor(m):
        x,y = map(float,m.groups())
        if not segments or not all((a+c)/2 == x and b == d and b < y for a,b,c,d in segments):
            add('unparsed', {'remaining': 'ground symbol anchor does not match its horizontal bars'})
    take(rf'رمز الأرض تحت\s*{POINT}\s*:', ground_anchor)

    # Structural leftovers are not decoration. Name the item and refuse to
    # turn a partly parsed request into a falsely complete drawing. Arabic
    # prose labels such as a busbar rating or equipment reference may remain.
    if re.search(r'[()"“”]|\b(?:r\s*\d+|ارتفاع)\b|\d\s*[x×]\s*\d|(?:قوس|بيضاوي|تهشير|مجسم)', work, re.I):
        add('unparsed', {'remaining': ' '.join(work.split())})
