#!/usr/bin/env python3
"""Copy an Akademika manual PDF into the app's Experiments-tab format.

The text is copied from the PDF's own text layer (no retyping, no OCR), tables
become real tables, and every figure (diagram or photo) is cropped from the
page as a sharp WebP image. Whole-page images are never used.

Usage (needs PyMuPDF + Pillow, e.g. ~/anaconda3/bin/python3):
    python3 tools/import_manual_text.py bel-ada [more product ids...]
    python3 tools/import_manual_text.py --all
Options:
    --app-root PATH   AkademikaLearningApp folder (default: parent of this repo)
    --dry-run         analyse only, write nothing
"""
import argparse
import io
import json
import re
import sys
from pathlib import Path

import fitz  # PyMuPDF
from PIL import Image

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DEFAULT_APP_ROOT = REPO.parent
LIBRARY = REPO / 'manual_library'
MANIFEST = REPO / 'manual_library_manifest.json'

SKIP_IDS = {'vl-fpga-b', 'nl-csht', 'ai-ml-laboratory', 'rfl-rfgd'}

HEADER_FRAC = 0.062   # top band holding the running header
FOOTER_FRAC = 0.925   # bottom band holding logo + page number
RENDER_ZOOM = 2.2     # ~160 dpi for drawn (vector) figures: crisp on phones, small files
MAX_SIDE = 2400       # px, long side cap for a figure
WEBP_QUALITY = 72

SECTION_PATTERNS = [
    ('objective', r'OBJECTIVES?|AIMS?'),
    ('equipments', r'EQUIPMENTS?(\s+REQUIRED)?|APPARATUS(\s+REQUIRED)?|COMPONENTS\s+REQUIRED|REQUIREMENTS?'),
    ('theory', r'THEORY|INTRODUCTION|BASIC\s+THEORY'),
    ('procedure', r'(SET\s*UP\s*&\s*)?PROCEDURES?|SETUP\s+PROCEDURE|EXPERIMENTAL\s+PROCEDURE'),
    ('observation', r'OBSERVATIONS?(\s+TABLES?)?|CALCULATIONS?|READINGS?|TABULATIONS?'),
    ('result', r'RESULTS?'),
    ('conclusion', r'CONCLUSIONS?'),
    ('td.circuitDiagram', r'CIRCUIT\s+DIAGRAMS?|CONNECTION\s+DIAGRAMS?|SCHEMATIC(\s+DIAGRAM)?'),
    ('td.blockDiagram', r'BLOCK\s+DIAGRAMS?'),
    ('td.referenceSignal', r'(CAPTURED\s+|OUTPUT\s+|EXPECTED\s+)?WAVEFORMS?'),
]
FRONT_PATTERNS = [
    ('td.datasheet', r'TECHNICAL\s+SPECIFICATIONS?|SPECIFICATIONS?'),
    ('functionalBlock', r'FUNCTIONAL\s+BLOCK(\s+DIAGRAM)?|FRONT\s+PANEL(\s+DIAGRAM)?|PANEL\s+DESCRIPTION'),
    ('td.circuitDiagram', r'CIRCUIT\s+DIAGRAMS?'),
    ('skip', r'INDEX|CONTENTS|SAFETY\s+RULES|WARRANTY|CONDITIONS\s+AND\s+LIMITATIONS|INTRODUCTION|.*A\s+MESSAGE\s+FROM|OUR\s+MOTTO.*|COMPANY.S\s+MOTTO|IMPORTANT\s+INFORMATION|CHAPTER.*'),
]
EXPERIMENT_RE = re.compile(r'^\s*(?:EXPE?R?I?MENT|TUTORIAL|EXAMPLE|PRACTICAL)\s*(NO\.?|NUMBER|#)?[\s:.\-]*(\d+)[\s:.\-]*$', re.I)
NAME_RE = re.compile(r'^\s*(NAME|TITLE)\s*[:\-–]*\s*', re.I)
FIG_CAPTION_RE = re.compile(r'^\s*(FIG(URE)?|FIG\.)\s*[-.:]?\s*[\dA-Z]', re.I)

SUP = str.maketrans('0123456789+-=()nNixy', '⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿᴺⁱˣʸ')
SUB = str.maketrans('0123456789+-=()aeoxnmt', '₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₒₓₙₘₜ')
SYMBOL_MAP = {
    '': '•', '': '•', '': '•', '': '•', '': '•', '': '→',
    '': '→', '': '≥', '': '≤', '': '±', '': 'Ω', '': 'µ',
    '': 'π', '': '×', '': '÷', '': '∞', '': 'Δ', '': 'θ',
    '': 'λ', '': 'ω', '': 'φ', '': 'α', '': 'β', '': '°',
    '•': '•', '●': '•', '▪': '•', '➢': '•', '❖': '•', '§': '•',
}
BULLET_CHARS = '•▪●◦➢❖§-–*'


def clean(text):
    for k, v in SYMBOL_MAP.items():
        text = text.replace(k, v)
    text = re.sub(r'[-]', '', text)  # leftover private-use glyphs
    text = text.replace(' ', ' ').replace('\t', ' ')
    return text


def norm_heading(text):
    t = clean(text).strip()
    t = re.sub(r'[\s:;\-–_.=]+$', '', t)
    t = re.sub(r'^[\s\d.)]+(?=[A-Z])', '', t)  # "1. THEORY"
    return re.sub(r'\s+', ' ', t).upper()


def match_section(text, patterns):
    h = norm_heading(text)
    for key, pat in patterns:
        if re.fullmatch(pat, h, re.I):
            return key
    return None


def rect_overlap(a, b, pad=0):
    return not (a.x1 + pad < b.x0 or b.x1 + pad < a.x0 or a.y1 + pad < b.y0 or b.y1 + pad < a.y0)


def merge_rects(rects, pad):
    rects = [fitz.Rect(r) for r in rects]
    changed = True
    while changed:
        changed = False
        out = []
        while rects:
            r = rects.pop()
            i = 0
            while i < len(rects):
                if rect_overlap(r, rects[i], pad):
                    r |= rects.pop(i)
                    changed = True
                else:
                    i += 1
            out.append(r)
        rects = out
    return rects


class Line:
    __slots__ = ('text', 'rect', 'bold', 'size', 'bullet')

    def __init__(self, text, rect, bold, size):
        self.text, self.rect, self.bold, self.size = text, rect, bold, size
        self.bullet = False


def line_text(spans):
    """Join spans, turning raised small spans into superscripts and lowered into subscripts."""
    main = max(spans, key=lambda s: len(s['text'].strip()) * s['size'])
    base_size, base_y = main['size'], main['origin'][1]
    out = []
    for s in spans:
        t = clean(s['text'])
        if not t:
            continue
        small = s['size'] < base_size * 0.82 and t.strip()
        if small and (s['flags'] & 1 or s['origin'][1] < base_y - base_size * 0.15):
            core = t.strip()
            sup = core.translate(SUP)
            if all(c in '⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿᴺⁱˣʸ' for c in sup):
                out.append(sup)
            elif not re.search(r'[A-Za-z0-9]', core):
                out.append(t)
            else:
                out.append('^(' + core + ')')
        elif small and s['origin'][1] > base_y + base_size * 0.08:
            core = t.strip()
            sub = core.translate(SUB) if re.fullmatch(r'[0-9+\-=()]+', core) else core
            out.append(sub)
        else:
            out.append(t)
    return re.sub(r'(?<=\S) {2,}(?=\S)', ' ', ''.join(out))


def page_items(page, logo_xrefs, running=frozenset()):
    """Return ordered items for one page: ('line', Line) / ('figure', Rect, caption) / ('table', rows, Rect)."""
    W, H = page.rect.width, page.rect.height
    top, bottom = H * HEADER_FRAC, H * FOOTER_FRAC

    def in_body(r):
        return r.y1 > top and r.y0 < bottom

    # tables
    tables = []
    all_drawings = page.get_drawings()
    try:
        found = page.find_tables()
        for t in found.tables:
            r = fitz.Rect(t.bbox)
            rows = []
            for row in t.rows:
                cells = []
                for cb in row.cells:
                    if cb is None:
                        cells.append('')
                        continue
                    parts = []
                    for blk in page.get_text('dict', clip=fitz.Rect(cb))['blocks']:
                        for l in blk.get('lines', []):
                            sp = [x for x in l['spans'] if x['text'].strip() and fitz.Rect(x['bbox']).intersects(fitz.Rect(cb))]
                            if sp:
                                parts.append(line_text(sp).strip())
                    cells.append(' '.join(parts).strip())
                rows.append(cells)
            rows = [row for row in rows if any(row)]
            cells = [c for row in rows for c in row]
            filled = sum(1 for c in cells if c) / max(1, len(cells))
            inside = sum(1 for d in all_drawings if r.contains(fitz.Rect(d['rect'])))
            if inside > 4 * t.row_count * t.col_count + 40:
                continue  # far more strokes than a grid needs: it's a drawing
            if t.col_count >= 2 and len(rows) >= 2 and filled >= 0.6 and in_body(r):
                tables.append((r, rows))
    except Exception:
        pass
    table_rects = [r for r, _ in tables]

    # raster images
    fig_rects = []
    rasters = []  # (rect, native px per pt)
    for info in page.get_image_info(xrefs=True):
        r = fitz.Rect(info['bbox']) & page.rect
        if info.get('xref') in logo_xrefs or not in_body(r) or r.is_empty:
            continue
        if r.width < 25 or r.height < 25:
            continue
        fig_rects.append(r)
        bbox = fitz.Rect(info['bbox'])
        rasters.append((r, max(info['width'] / max(bbox.width, 1), info['height'] / max(bbox.height, 1))))

    # text lines
    lines = []
    for b in page.get_text('dict', sort=True)['blocks']:
        if b['type'] != 0:
            continue
        for l in b['lines']:
            spans = [s for s in l['spans'] if s['text'].strip()]
            if not spans:
                continue
            r = fitz.Rect(l['bbox'])
            if not in_body(r):
                continue
            if l.get('dir', (1, 0)) != (1, 0) and abs(l['dir'][0]) < 0.9:
                # rotated text only appears inside diagrams
                fig_label = r
                lines.append(Line(None, fig_label, False, 0))
                continue
            text = line_text(spans)
            if running and (r.y0 < H * 0.14 or r.y1 > H * 0.86) and running_key(text) in running:
                continue
            bold = all(('Bold' in s['font'] or s['flags'] & 16) for s in spans)
            size = max(s['size'] for s in spans)
            lines.append(Line(text, r, bold, size))

    # vector drawings (diagrams drawn in the PDF): everything except underlines and table grids
    text_rects = [ln.rect for ln in lines if ln.text is not None]

    def is_underline(r):
        if r.height > 2.5:
            return False
        for t in text_rects:
            if t.y1 - 3 <= r.y0 <= t.y1 + 5:
                ov = min(r.x1, t.x1) - max(r.x0, t.x0)
                if ov > 0.5 * max(1, r.width):
                    return True
        return False

    draw_rects = []
    for d in all_drawings:
        r0 = fitz.Rect(d['rect'])
        if r0.width == 0 and r0.height == 0:
            continue
        fill, stroke = d.get('fill'), d.get('color')
        if d.get('type') == 'f' and fill and min(fill) > 0.93 and not stroke:
            continue  # invisible white box behind text (Word paragraph shading)
        # straight lines have zero thickness; give them some so unions keep them
        r = fitz.Rect(r0.x0 - 0.4, r0.y0 - 0.4, r0.x1 + 0.4, r0.y1 + 0.4)
        if not in_body(r) or any(fitz.Rect(t.x0 - 4, t.y0 - 4, t.x1 + 4, t.y1 + 4).contains(r) for t in table_rects):
            continue
        if is_underline(r0):
            continue
        draw_rects.append(r)
    for cl in merge_rects(draw_rects, pad=8):
        members = sum(1 for r in draw_rects if cl.contains(r))
        if members >= 3 and cl.width > 25 and cl.height > 18:
            fig_rects.append(cl)

    # grow figures over their labels (short, non-heading lines inside or right beside them)
    figs = merge_rects(fig_rects, pad=4)
    body_w = W * 0.5
    text_only = [l for l in lines if l.text is not None]

    def ends_paragraph(ln):
        for o in text_only:
            if o is ln:
                continue
            gap = ln.rect.y0 - o.rect.y1
            if -2 <= gap <= 6 and o.rect.width >= body_w and abs(o.rect.x0 - ln.rect.x0) < 40:
                return True
        return False

    def is_label(ln):
        if ln.text is None:
            return True
        t = ln.text.strip()
        if ends_paragraph(ln):
            return False
        if FIG_CAPTION_RE.match(t) or EXPERIMENT_RE.match(t) or match_section(t, SECTION_PATTERNS):
            return False
        return ln.rect.width < body_w and len(t) <= 40
    for _ in range(3):
        grown = []
        for f in figs:
            g = fitz.Rect(f)
            near = fitz.Rect(f.x0 - 14, f.y0 - 12, f.x1 + 14, f.y1 + 12)
            for ln in lines:
                if near.intersects(ln.rect) and is_label(ln):
                    g |= ln.rect
            grown.append(g)
        new = merge_rects(grown, pad=3)
        if len(new) == len(figs) and all(a == b for a, b in zip(new, figs)):
            break
        figs = new
    # caption rule: everything between the last body line and a "FIGURE-x" caption is one figure
    text_lines = [ln for ln in lines if ln.text is not None]
    for cap in [ln for ln in text_lines if FIG_CAPTION_RE.match(ln.text.strip())]:
        above = [ln for ln in text_lines if ln.rect.y1 <= cap.rect.y0 + 1 and ln is not cap]
        anchors = [ln for ln in above if not is_label(ln) and not FIG_CAPTION_RE.match(ln.text.strip())]
        anchors += [ln for ln in above if FIG_CAPTION_RE.match(ln.text.strip())]
        top_y = max([a.rect.y1 for a in anchors] + [r.y1 for r, _ in tables if r.y1 <= cap.rect.y0] + [top])
        span = fitz.Rect(0, top_y + 0.5, W, cap.rect.y0 - 0.5)
        if span.height < 15:
            continue
        inside_figs = [f for f in figs if f.intersects(span)]
        inside_lines = [ln for ln in lines if span.contains(fitz.Point((ln.rect.x0 + ln.rect.x1) / 2, (ln.rect.y0 + ln.rect.y1) / 2))]
        if not inside_figs and len(inside_lines) < 3:
            continue
        region = fitz.Rect(inside_figs[0] if inside_figs else inside_lines[0].rect)
        for f in inside_figs:
            region |= (f & fitz.Rect(0, span.y0, W, span.y1)) if not span.contains(f) and f.y0 < span.y0 else f
        for ln in inside_lines:
            region |= ln.rect
        for r in draw_rects:
            if span.contains(fitz.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)):
                region |= r
        region.y0 = max(region.y0, span.y0 - 1)
        region.y1 = min(region.y1, cap.rect.y0 - 1)
        figs = [f for f in figs if not f.intersects(span) or (f.y0 < span.y0 - 2 and f.y1 > span.y1 + 2)] + [region]
    figs = [f for f in figs if f.width > 30 and f.height > 20]
    tables = [(r, rows) for r, rows in tables
              if not any((r & f).get_area() > 0.5 * r.get_area() for f in figs)]
    table_rects = [r for r, _ in tables]

    items = []
    used = set()
    for f in figs:
        native = max([z for r, z in rasters if (r & f).get_area() > 0.25 * r.get_area()] + [0])
        items.append((f.y0, 'figure', (f, native)))
    for r, rows in tables:
        items.append((r.y0, 'table', (r, rows)))
    for i, ln in enumerate(lines):
        if ln.text is None:
            continue
        c = fitz.Point((ln.rect.x0 + ln.rect.x1) / 2, (ln.rect.y0 + ln.rect.y1) / 2)
        if any(fitz.Rect(f.x0 - 1, f.y0 - 1, f.x1 + 1, f.y1 + 1).contains(c) for f in figs):
            continue
        if any(t.contains(c) for t in table_rects):
            continue
        items.append((ln.rect.y0, 'line', ln))
    items.sort(key=lambda it: (round(it[0], 1), 0 if it[1] != 'line' else 1))
    return items


def running_key(text):
    return re.sub(r'\d+', '#', re.sub(r'\s+', ' ', clean(text))).strip().lower()


def running_lines(doc):
    """Lines near the top/bottom edge that repeat on many pages (headers, footers, page numbers)."""
    from collections import Counter
    seen = Counter()
    for page in doc:
        H = page.rect.height
        keys = set()
        for b in page.get_text('dict')['blocks']:
            for l in b.get('lines', []):
                y0, y1 = l['bbox'][1], l['bbox'][3]
                if y0 < H * 0.14 or y1 > H * 0.86:
                    t = ''.join(s['text'] for s in l['spans']).strip()
                    if t:
                        keys.add(running_key(t))
        seen.update(keys)
    return frozenset(k for k, n in seen.items() if n >= max(3, len(doc) * 0.25))


def is_index_page(page):
    text = page.get_text()
    head = text[:400].upper()
    exp_lines = len(re.findall(r'^\s*EXPERIMENT\s*NO\.?\s*\d+', text, re.I | re.M))
    return bool(re.search(r'\b(INDEX|CONTENTS)\b', head) and exp_lines >= 2) or exp_lines >= 4


def heading_word(text):
    """Which kind of numbered heading a line is: EXPERIMENT, EXAMPLE, TUTORIAL or PRACTICAL."""
    w = text.strip().upper()
    for word in ('EXAMPLE', 'TUTORIAL', 'PRACTICAL'):
        if w.startswith(word):
            return word
    return 'EXPERIMENT'


def divider_page(page, running=frozenset()):
    """(number, title, word) for a divider page holding only an experiment number
    and, in newer manuals, a short title (e.g. "EXAMPLE NO:-1 / GLCD INTERFACE")."""
    H = page.rect.height
    body = fitz.Rect(0, H * HEADER_FRAC, page.rect.width, H * FOOTER_FRAC)
    parts = []
    for b in page.get_text('dict', clip=body)['blocks']:
        for l in b.get('lines', []):
            t = ''.join(s['text'] for s in l['spans']).strip()
            y0, y1 = l['bbox'][1], l['bbox'][3]
            if t and not ((y0 < H * 0.14 or y1 > H * 0.86) and running_key(t) in running):
                parts.append(t)
    text = re.sub(r'\s+', ' ', clean(' '.join(parts))).strip()
    m = re.fullmatch(r'((?:EXPERIMENT|TUTORIAL|EXAMPLE|PRACTICAL)\s*(?:NO\.?|NUMBER)?[\s:.\-]*(\d+))(?:[\s:.\-]+([A-Za-z][A-Za-z0-9 /&,()\-]{1,79}))?', text, re.I)
    if not m:
        return None
    return int(m.group(2)), (m.group(3) or '').strip(), heading_word(m.group(1))


def divider_number(page):
    d = divider_page(page)
    return d[0] if d else None


class Builder:
    def __init__(self, product_id, out_dir, image_prefix='images', single_title=None):
        self.pid = product_id
        self.out_dir = out_dir
        self.image_prefix = image_prefix
        self.experiments = []
        self.front = {'td.datasheet': [], 'functionalBlock': [], 'td.circuitDiagram': []}
        self.cur_exp = None
        self.cur_key = 'skip'
        self.para = []          # pending paragraph lines
        self.para_last = None   # rect of last pending line
        self.fig_count = 0
        self.images_written = []
        self.awaiting_title = False
        self.exp_word = None      # EXPERIMENT / EXAMPLE ...: the word this manual numbers experiments with
        self.pending_caption_for = None
        self.pending_bullet = False
        self.right_edge = 550
        self.single = single_title is not None
        if self.single:
            self.start_experiment(1)
            self.cur_exp['title'] = single_title
            self.cur_key = 'theory'

    # ---- target lists
    def target(self, key=None):
        key = key or self.cur_key
        if key == 'skip':
            return None
        if self.cur_exp is None:
            return self.front.get(key)
        secs = self.cur_exp['sections']
        if key.startswith('td.'):
            return secs['technicalData'][key[3:]]
        return secs[key]

    def push(self, block, key=None):
        tgt = self.target(key)
        if tgt is None:
            return
        if block['type'] == 'text' and tgt and tgt[-1]['type'] == 'text':
            tgt[-1]['text'] += '\n\n' + block['text']
            return
        if block['type'] == 'table' and tgt and tgt[-1]['type'] == 'table' and \
                len(tgt[-1]['columns']) == len(block['columns']) and block.get('continued'):
            rows = block['rows']
            if rows and rows[0] == tgt[-1]['columns']:
                rows = rows[1:]  # header repeated on the new page
            tgt[-1]['rows'].extend(rows)
            return
        block.pop('continued', None)
        tgt.append(block)

    # ---- paragraphs
    def flush(self):
        if not self.para:
            return
        text = '\n'.join(self.para).strip()
        self.para, self.para_last = [], None
        if not text:
            return
        if self.awaiting_title and self.cur_exp is not None:
            if len(self.cur_exp['title']) + len(text) <= 220:
                self.cur_exp['title'] = (self.cur_exp['title'] + ' ' + text.replace('\n', ' ')).strip()
                return
            self.awaiting_title = False
            if self.cur_key == 'skip':
                self.cur_key = 'theory'
        self.push({'type': 'text', 'text': text})

    def add_line(self, ln):
        text = ln.text.strip()
        if not text:
            return
        is_bullet = text[0] in BULLET_CHARS and (len(text) == 1 or text[1] == ' ' or text[0] == '•')
        is_number = re.match(r'^(\d{1,2}|[a-z]|[ivx]{1,4})[.)]\s+\S', text)
        if self.pending_bullet:
            self.pending_bullet = False
            if not is_bullet and not is_number:
                text = '• ' + text
                is_bullet = True
        if is_bullet:
            body = text.lstrip(BULLET_CHARS).strip()
            if not body:
                self.pending_bullet = True
                return
            text = '- ' + body
        gap_break = False
        if self.para_last is not None:
            gap = ln.rect.y0 - self.para_last.y1
            gap_break = gap > max(ln.size, 10) * 0.75 or gap < -20
        if is_bullet or is_number or gap_break:
            if is_bullet or is_number:
                # list items stay together, each on its own line
                if gap_break and not (self.para and re.match(r'^(- |\d{1,2}[.)] |[a-z][.)] |[ivx]{1,4}[.)] )', self.para[-1])):
                    self.flush()
                self.para.append(text)
            else:
                self.flush()
                self.para.append(text)
        elif self.para:
            prev = self.para[-1]
            prev_full = self.para_last is not None and self.para_last.x1 >= self.right_edge - 45
            if prev.endswith('-') and not prev.endswith(' -') and re.match(r'[a-z]', text):
                self.para[-1] = prev[:-1] + text
            elif prev_full or re.match(r'^(- |\d{1,2}[.)] |[a-z][.)] )', prev):
                self.para[-1] = prev.rstrip() + ' ' + text
            else:
                self.para.append(text)
        else:
            self.para.append(text)
        self.para_last = ln.rect

    # ---- headings
    def heading(self, ln, page_no):
        """Return True if the line was consumed as a structural heading."""
        if not ln.bold:
            return False
        raw = ln.text.strip()
        if self.single:
            if len(raw) > 60:
                return False
            key = match_section(raw, FRONT_PATTERNS)
            if key is not None:
                self.flush()
                # in a guide the introduction is real content
                self.cur_key = 'theory' if key == 'skip' and norm_heading(raw) == 'INTRODUCTION' else key
                return True
            if self.cur_key == 'skip' and raw.upper() == raw and re.search('[A-Z]{3}', raw):
                self.flush()
                self.cur_key = 'theory'
            return False
        sub = re.match(r'^\s*EXPE?R?I?MENT\s*(?:NO\.?)?[\s:.\-]*(\d+)\.(\d+)[\s:.\-]*$', clean(raw), re.I)
        if sub and ln.size >= 13 and self.exp_word in (None, 'EXPERIMENT'):
            # "EXPERIMENT NO. 9.1": part 1 of experiment 9; later parts stay in its text as sub-headings
            num = int(sub.group(1))
            if self.cur_exp is not None and self.cur_exp['number'] == num:
                return False
            self.flush()
            self.exp_word = 'EXPERIMENT'
            self.start_experiment(num)
            self.awaiting_title = True
            return True
        m = EXPERIMENT_RE.match(clean(raw))
        if m and ln.size >= 13 and self.exp_word not in (None, heading_word(raw)):
            m = None  # e.g. "Example 3" worked inside an EXPERIMENT: content, not a new experiment
        if m and ln.size >= 13:
            self.exp_word = heading_word(raw)
            num = int(m.group(2))
            if self.cur_exp is not None and self.cur_exp['number'] == num:
                return True  # separator page then the real heading
            if self.cur_exp is not None and self.exp_is_empty():
                return True  # divider and page disagree (typo in the PDF): keep the divider's number
            if any(e['number'] == num for e in self.experiments):
                num = max(e['number'] for e in self.experiments) + 1  # repeated number: never drop content
            self.flush()
            self.start_experiment(num)
            self.awaiting_title = True
            return True
        name = NAME_RE.match(clean(raw))
        if name and self.cur_exp is not None and len(raw) < 120:
            self.flush()
            rest = clean(raw)[name.end():].strip()
            self.cur_exp['title'] = rest
            self.awaiting_title = True
            self.cur_key = 'skip'
            return True
        if len(raw) > 60:
            return False
        patterns = SECTION_PATTERNS if self.cur_exp is not None else FRONT_PATTERNS
        key = match_section(raw, patterns)
        if key is None and self.cur_exp is not None and re.fullmatch(r'CIRCUIT\s+DIAGRAMS?', norm_heading(raw)):
            key = 'td.circuitDiagram'
        if key is not None:
            self.flush()
            self.awaiting_title = False
            self.cur_key = key
            return True
        h = norm_heading(raw)
        if self.cur_key in ('equipments', 'objective') and h == clean(raw).strip().rstrip(':-– ').upper() \
                and len(h.split()) >= 2 and not raw.strip().startswith(('NOTE', 'Note')):
            # e.g. "ADJUSTMENT OF TRANSMITTER TUNED CIRCUITS:" after the equipment list
            self.flush()
            self.cur_key = 'procedure'
            return False  # keep the heading text itself
        return False

    def exp_is_empty(self):
        s = self.cur_exp['sections']
        return not self.cur_exp.get('orphans') and not any(
            v for k, v in s.items() if k != 'technicalData') and not any(s['technicalData'].values())

    def start_experiment(self, num):
        self.cur_exp = {
            'number': num,
            'title': '',
            'sections': {
                'objective': [], 'theory': [], 'functionalBlock': [], 'procedure': [], 'observation': [],
                'equipments': [], 'result': [], 'conclusion': [],
                'technicalData': {'datasheet': [], 'blockDiagram': [], 'circuitDiagram': [], 'referenceSignal': []},
            },
        }
        self.experiments.append(self.cur_exp)
        self.cur_key = 'skip'

    # ---- figures
    def figure(self, page, payload, dry):
        rect, native = payload
        orphan = self.cur_key == 'skip' and self.cur_exp is not None
        if self.cur_key == 'skip' and not self.awaiting_title and not orphan:
            return
        self.flush()
        self.awaiting_title = False
        self.fig_count += 1
        where = f'exp{self.cur_exp["number"]}' if self.cur_exp else 'general'
        rel = f'{self.image_prefix}/{where}/fig_{self.fig_count:03d}.webp'
        if not dry:
            clip = fitz.Rect(rect.x0 - 3, rect.y0 - 3, rect.x1 + 3, rect.y1 + 3) & page.rect
            zoom = max(RENDER_ZOOM, min(native, 4.0))  # keep pictures at their own resolution
            long_side = max(clip.width, clip.height) * zoom
            if long_side > MAX_SIDE:
                zoom *= MAX_SIDE / long_side
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip, alpha=False)
            img = Image.open(io.BytesIO(pix.tobytes('png'))).convert('RGB')
            dest = self.out_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            img.save(dest, 'WEBP', quality=WEBP_QUALITY, method=6)
            self.images_written.append(dest)
        block = {'type': 'image', 'imageFile': rel, 'imageFiles': [rel], 'caption': ''}
        if orphan:
            self.cur_exp.setdefault('orphans', []).append(block)
        else:
            self.push(block)
        self.pending_caption_for = block

    def table(self, rows, continued):
        self.flush()
        self.awaiting_title = False
        if not rows:
            return
        ncol = max(len(r) for r in rows)
        rows = [r + [''] * (ncol - len(r)) for r in rows]
        first = [c for c in rows[0] if c]
        second = rows[1] if len(rows) > 1 else []
        wordy = sum(1 for c in first if re.search(r'[A-Za-z]{3,}', c))
        sup_head = any(re.search(r'[⁰¹²³⁴⁵⁶⁷⁸⁹ⁿ]', c) for c in first) and not any(re.search(r'[⁰¹²³⁴⁵⁶⁷⁸⁹ⁿ]', c) for c in second)
        numeric_first = first and re.fullmatch(r'\d{1,3}[.)]?', first[0]) and len(second) and re.fullmatch(r'\d{1,3}[.)]?', second[0] or 'x')
        header_like = (not continued) and (wordy or sup_head) and not numeric_first
        if continued:
            # rows of a table that started on the previous page
            columns, body = [''] * ncol, rows
        else:
            columns, body = (rows[0], rows[1:]) if header_like and len(rows) > 1 else ([''] * ncol, rows)
        self.push({'type': 'table', 'columns': columns, 'rows': body, 'continued': continued})


def finish_blocks(blocks, prefix):
    blocks[:] = [b for b in blocks if not (b['type'] == 'text' and re.fullmatch(r'[\d\s.\-]*', b['text']))]
    for i, b in enumerate(blocks, 1):
        b['id'] = f'{prefix}_{i:03d}'
        b['order'] = i
        if b['type'] == 'table' and not any(b['columns']):
            b['columns'] = []
        # stable key order
        ordered = {k: b[k] for k in ('id', 'type', 'order') if k in b}
        ordered.update({k: v for k, v in b.items() if k not in ordered})
        blocks[i - 1] = ordered
    return blocks


def convert(product_id, pdf_path, out_root, meta, dry=False, single=False):
    out_dir = out_root / 'src' / 'content' / 'manuals' / product_id
    doc = fitz.open(pdf_path)

    # logo/header images repeat on most pages
    from collections import Counter
    xref_pages = Counter()
    for page in doc:
        for x in {i['xref'] for i in page.get_image_info(xrefs=True)}:
            xref_pages[x] += 1
    logo_xrefs = {x for x, n in xref_pages.items() if n >= max(3, len(doc) * 0.3)}

    if not dry and out_dir.exists():
        for old in (out_dir / 'images').rglob('*') if (out_dir / 'images').exists() else []:
            if old.is_file():
                old.unlink()
    running = running_lines(doc)
    b = Builder(product_id, out_dir, single_title='User Manual' if single else None)
    last_was_table_end = False
    for pno, page in enumerate(doc):
        if is_index_page(page):
            continue
        if b.awaiting_title and b.cur_exp is not None and b.cur_exp['title'] and not b.single:
            b.flush()
            b.awaiting_title = False
        div = divider_page(page, running)
        if div is not None and b.exp_word not in (None, div[2]):
            div = None
        items = None
        if div is not None and not b.single:
            divider, div_title, b.exp_word = div
            items = page_items(page, logo_xrefs, running)
            has_figures = any(kind != 'line' for _, kind, _ in items)
            b.flush()
            b.awaiting_title = False
            if b.cur_exp is None or b.cur_exp['number'] != divider:
                b.start_experiment(divider)
                b.awaiting_title = True
            if div_title and not has_figures:
                b.cur_exp['divider_title'] = div_title  # used only if the pages give no title
            if has_figures:
                # the divider page also shows a setup figure: keep it at the start of the experiment
                waiting = b.awaiting_title
                for _, kind, payload in items:
                    if kind == 'figure':
                        b.cur_key = 'skip'
                        b.figure(page, payload, dry)
                    elif kind == 'table':
                        b.cur_exp.setdefault('orphans', []).append(
                            {'type': 'table', 'columns': [], 'rows': payload[1]})
                    elif b.pending_caption_for is not None and payload.text and len(payload.text.strip()) < 150 \
                            and not EXPERIMENT_RE.match(clean(payload.text.strip())):
                        b.pending_caption_for['caption'] = payload.text.strip()
                        b.pending_caption_for = None
                b.pending_caption_for = None
                b.cur_key = 'skip'
                b.awaiting_title = waiting
            continue
        if items is None:
            items = page_items(page, logo_xrefs, running)
        xs = sorted(p.rect.x1 for _, k, p in items if k == 'line')
        if xs:
            b.right_edge = xs[int(len(xs) * 0.9) - 1 if len(xs) > 1 else 0]
        first_item = True
        for y, kind, payload in items:
            if kind == 'line':
                ln = payload
                if b.pending_caption_for is not None and FIG_CAPTION_RE.match(ln.text):
                    b.pending_caption_for['caption'] = ln.text.strip()
                    b.pending_caption_for = None
                    continue
                b.pending_caption_for = None
                if b.heading(ln, pno + 1):
                    first_item = False
                    continue
                if b.awaiting_title and b.cur_exp is not None and not b.cur_exp['title']:
                    b.add_line(ln)
                else:
                    if b.awaiting_title:
                        # title already captured from NAME line; further lines continue it until a heading
                        b.add_line(ln)
                    elif b.cur_key != 'skip':
                        b.add_line(ln)
                last_was_table_end = False
            elif kind == 'figure':
                b.figure(page, payload, dry)
                last_was_table_end = False
            elif kind == 'table':
                r, rows = payload
                continued = bool(first_item)
                if b.cur_key != 'skip' or b.awaiting_title:
                    b.table(rows, continued)
                last_was_table_end = True
            first_item = False
        b.flush()
        # a table at the very bottom of a page may continue on the next page
        if items and items[-1][1] != 'table':
            last_was_table_end = False

    if not b.experiments and not single:
        return convert(product_id, pdf_path, out_root, meta, dry, single=True)

    # assemble
    front_dat = b.front['td.datasheet']
    front_fb = b.front['functionalBlock']
    front_cd = b.front['td.circuitDiagram']
    experiments = []
    for e in sorted(b.experiments, key=lambda x: x['number']):
        if any(x['id'] == f'exp{e["number"]}' for x in experiments):
            continue
        s = e['sections']
        orphans = e.pop('orphans', [])
        if orphans:
            home = 'procedure' if s['procedure'] else 'theory' if s['theory'] else 'procedure'
            s[home] = orphans + s[home]
        if not s['functionalBlock'] and front_fb:
            s['functionalBlock'] = json.loads(json.dumps(front_fb))
        td = s['technicalData']
        if not td['datasheet'] and front_dat:
            td['datasheet'] = json.loads(json.dumps(front_dat))
        if not td['circuitDiagram'] and front_cd:
            td['circuitDiagram'] = json.loads(json.dumps(front_cd))
        for k, v in list(s.items()):
            if k == 'technicalData':
                for tk, tv in v.items():
                    finish_blocks(tv, tk)
            else:
                finish_blocks(v, k)
        title = re.sub(r'\s+', ' ', e['title']).strip(' :-–')
        # an experiment heading (even misspelt, e.g. "EXPEIMENT NO.3") is not a name
        title = re.sub(r'^(EXP\w*|TUTORIAL|EXAMPLE|PRACTICAL)\s*(NO|NUMBER)?[\s.:\-]*\d+[\s.:\-]*', '', title, flags=re.I).strip()
        title = re.split(r'\s+(?:AIMS?|OBJECTIVES?)\s*[:\-–]', title)[0]  # heading ran into the aim
        title = re.split(r'(?<=[.)])\s+\d+\.\d+\s+[A-Z]{3}', title)[0]   # ...then a "5.1 SECTION" heading
        title = re.sub(r'(?<=[A-Z])(CHARACTERI[SZ]ATION)\b', r' \1', title).strip(' :-–')
        if not re.search(r'[A-Za-z]{3}', title):
            title = e.get('divider_title', '')
        if not title:
            first = next((b['text'] for b in s['objective'] if b['type'] == 'text'), '')
            first = next((re.sub(r'^(- |\d+[.)]\s*)', '', ln).strip() for ln in first.split('\n')
                          if re.search(r'[A-Za-z]{3}', ln)), '')
            first = re.split(r'(?<=[a-z0-9)])\.\s', first)[0].strip(' .')
            if first:
                title = first if len(first) <= 120 else first[:117].rsplit(' ', 1)[0] + '…'
        experiments.append({
            'id': f'exp{e["number"]}',
            'experimentNumber': f'Experiment {e["number"]}',
            'title': title or f'Experiment {e["number"]}',
            'displayOrder': e['number'],
            'sections': s,
        })

    manual = {
        'manualId': product_id,
        'productId': product_id,
        'categoryId': meta.get('categoryId', ''),
        'productName': meta.get('productName', product_id),
        'categoryName': meta.get('categoryName', ''),
        'contentMode': 'blocks',
        'source': {'pdf': str(Path(pdf_path).relative_to(REPO)), 'importedBy': 'tools/import_manual_text.py'},
        'experiments': experiments,
    }
    if not dry:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / 'manualContent.json').write_text(
            json.dumps({'manuals': {product_id: manual}}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        old_pdf = out_dir / 'manual.pdf'
        if old_pdf.exists():
            old_pdf.unlink()
        # figures of a skipped duplicate experiment are written but never used: drop them
        used = set(re.findall(r'"(images/[^"]+)"', json.dumps(experiments, ensure_ascii=False)))
        for p in list(b.images_written):
            if p.relative_to(out_dir).as_posix() not in used:
                p.unlink()
                b.images_written.remove(p)
    size = sum(p.stat().st_size for p in b.images_written)
    return manual, len(b.images_written), size


def convert_parts(product_id, parts, out_root, meta, dry=False):
    """One product whose kit comes with several manuals (e.g. RFL-RFT boards A, M and C):
    import each PDF, then join their experiments in order as exp1..N, titles prefixed with the
    part's label. The first part's experiments keep their numbers."""
    import shutil
    import tempfile
    out_dir = out_root / 'src' / 'content' / 'manuals' / product_id
    experiments, images, sources = [], [], []
    with tempfile.TemporaryDirectory() as tmp:
        for i, part in enumerate(parts):
            part_root = Path(tmp) / f'part{i}'
            manual, _, _ = convert(product_id, LIBRARY / part['pdf'], part_root, meta, dry)
            sources.append({'label': part['label'], 'pdf': manual['source']['pdf']})
            slug = re.sub(r'[^a-z0-9]+', '-', part['label'].lower()).strip('-')
            part_dir = part_root / 'src' / 'content' / 'manuals' / product_id
            for e in manual['experiments']:
                num = len(experiments) + 1
                old_prefix = f'images/{e["id"]}/'
                moves = {}

                def relink(value):
                    if isinstance(value, dict):
                        return {k: relink(v) for k, v in value.items()}
                    if isinstance(value, list):
                        return [relink(v) for v in value]
                    if isinstance(value, str) and value.startswith('images/'):
                        if value.startswith(old_prefix):
                            new = f'images/exp{num}/' + value[len(old_prefix):]
                        elif value.startswith('images/general/'):
                            new = f'images/general-{slug}/' + value[len('images/general/'):]
                        else:
                            new = value
                        moves[value] = new
                        return new
                    return value

                experiments.append({
                    'id': f'exp{num}',
                    'experimentNumber': f'Experiment {num}',
                    'title': f'{part["label"]}: {e["title"]}',
                    'displayOrder': num,
                    'sections': relink(e['sections']),
                })
                images += [(part_dir / old, new) for old, new in moves.items()]
        if not dry:
            if (out_dir / 'images').exists():
                shutil.rmtree(out_dir / 'images')
            done = set()
            for src, new in images:
                if new in done:
                    continue
                done.add(new)
                dest = out_dir / new
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dest)
    manual = {
        'manualId': product_id,
        'productId': product_id,
        'categoryId': meta.get('categoryId', ''),
        'productName': meta.get('productName', product_id),
        'categoryName': meta.get('categoryName', ''),
        'contentMode': 'blocks',
        'source': {'pdf': sources[0]['pdf'], 'parts': sources, 'importedBy': 'tools/import_manual_text.py'},
        'experiments': experiments,
    }
    size = 0
    if not dry:
        (out_dir / 'manualContent.json').write_text(
            json.dumps({'manuals': {product_id: manual}}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        size = sum(p.stat().st_size for p in (out_dir / 'images').rglob('*') if p.is_file())
    return manual, len({new for _, new in images}), size


def catalog_meta(app_root):
    """Product and category names from src/data/products.js (the app's own list)."""
    src = (app_root / 'src/data/products.js').read_text()
    cats = dict(re.findall(r"\{\s*id:\s*'([^']+)',\s*name:\s*'([^']+)'\s*\}", src))
    meta = {}
    for pid, cat, name in re.findall(r"makeProduct\(\s*'([^']+)',\s*'([^']+)',\s*'((?:[^'\\]|\\.)*)'", src):
        meta[pid] = {'productName': name.replace("\\'", "'"), 'categoryId': cat, 'categoryName': cats.get(cat, '')}
    return meta


def update_index(app_root, manual, exp_count):
    path = app_root / 'src/content/manualIndex.json'
    idx = json.loads(path.read_text())
    entries = [m for m in idx['manuals'] if m['manualId'] != manual['manualId']]
    entries.append({
        'manualId': manual['manualId'],
        'productId': manual['productId'],
        'categoryId': manual['categoryId'],
        'productName': manual['productName'],
        'categoryName': manual['categoryName'],
        'path': f'src/content/manuals/{manual["manualId"]}/manualContent.json',
        'experimentCount': exp_count,
    })
    idx['manuals'] = sorted(entries, key=lambda m: m['manualId'])
    path.write_text(json.dumps(idx, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('ids', nargs='*')
    ap.add_argument('--all', action='store_true')
    ap.add_argument('--app-root', default=str(DEFAULT_APP_ROOT))
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--out', help='write manuals/index here instead of the app (for checking)')
    args = ap.parse_args()
    app_root = Path(args.app_root)
    manifest = json.loads(MANIFEST.read_text())['manuals']
    meta = catalog_meta(app_root)
    out_root = Path(args.out) if args.out else app_root
    if args.out:
        idx = out_root / 'src/content/manualIndex.json'
        if not idx.exists():
            idx.parent.mkdir(parents=True, exist_ok=True)
            idx.write_text((app_root / 'src/content/manualIndex.json').read_text())
    ids = [k for k in manifest if k not in SKIP_IDS and k in meta] if args.all else args.ids
    if not ids:
        ap.error('give product ids or --all')
    for pid in ids:
        if pid not in manifest:
            print(f'{pid}: not in manual_library_manifest.json', file=sys.stderr)
            continue
        if pid not in meta:
            print(f'{pid}: not a product in catalogIndex.json, skipped', file=sys.stderr)
            continue
        if isinstance(manifest[pid], list):
            manual, nimg, size = convert_parts(pid, manifest[pid], out_root, meta[pid], args.dry_run)
        else:
            manual, nimg, size = convert(pid, LIBRARY / manifest[pid], out_root, meta[pid], args.dry_run)
        exps = manual['experiments']
        empty = [e['id'] for e in exps if not any(e['sections'][k] for k in ('objective', 'theory', 'procedure'))]
        print(f'{pid}: {len(exps)} experiments, {nimg} figures, {size / 1e6:.1f} MB images'
              + (f', CHECK (empty): {", ".join(empty)}' if empty else ''))
        if not args.dry_run:
            update_index(out_root, manual, len(exps))


if __name__ == '__main__':
    main()
