import os
import shutil
import uuid
import re
import gc
import glob
import zipfile
import tempfile
import io
from urllib.parse import urlparse

from flask import Flask, request, jsonify, render_template
from flask_cors import CORS
import pytesseract
from PIL import Image, ImageEnhance
from werkzeug.utils import secure_filename
from dotenv import load_dotenv

# Configure TESSDATA_PREFIX for Heroku apt buildpack
apt_tessdata = glob.glob('/app/.apt/usr/share/tesseract-ocr/*/tessdata')
if apt_tessdata:
    os.environ['TESSDATA_PREFIX'] = apt_tessdata[0]
elif os.path.exists('/usr/share/tesseract-ocr/5/tessdata'):
    os.environ['TESSDATA_PREFIX'] = '/usr/share/tesseract-ocr/5/tessdata'
elif os.path.exists('/usr/share/tesseract-ocr/4.00/tessdata'):
    os.environ['TESSDATA_PREFIX'] = '/usr/share/tesseract-ocr/4.00/tessdata'

load_dotenv()

app = Flask(__name__)
CORS(app)

app.secret_key = os.environ.get('SECRET_KEY', 'dev-key-change-in-prod')
app.config['MAX_CONTENT_LENGTH'] = int(os.environ.get('MAX_UPLOAD_MB', 16)) * 1024 * 1024

ALLOWED_EXT = {
    'pdf', 'docx', 'pptx', 'xlsx',
    'html', 'htm',
    'jpg', 'jpeg', 'png', 'gif',
    'csv', 'json', 'xml', 'txt', 'md'
}

# Image extensions recognized inside documents
IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.gif', '.bmp', '.tiff', '.tif', '.emf', '.wmf'}

# Max image dimension for OCR to prevent memory explosion on Heroku (512MB)
MAX_OCR_PIXELS = 1500
MAX_EMBEDDED_IMAGES = 60  # Limit embedded image OCR per document


# Unicode to LaTeX mapping for common math symbols
UNICODE_MATH_MAP = {
    # Greek letters (lowercase)
    'α': r'\alpha', 'β': r'\beta', 'γ': r'\gamma', 'δ': r'\delta',
    'ε': r'\epsilon', 'ζ': r'\zeta', 'η': r'\eta', 'θ': r'\theta',
    'ι': r'\iota', 'κ': r'\kappa', 'λ': r'\lambda', 'μ': r'\mu',
    'ν': r'\nu', 'ξ': r'\xi', 'π': r'\pi', 'ρ': r'\rho',
    'σ': r'\sigma', 'τ': r'\tau', 'υ': r'\upsilon', 'φ': r'\phi',
    'χ': r'\chi', 'ψ': r'\psi', 'ω': r'\omega',
    # Greek letters (uppercase)
    'Γ': r'\Gamma', 'Δ': r'\Delta', 'Θ': r'\Theta', 'Λ': r'\Lambda',
    'Ξ': r'\Xi', 'Π': r'\Pi', 'Σ': r'\Sigma', 'Φ': r'\Phi',
    'Ψ': r'\Psi', 'Ω': r'\Omega',
    # Operators and relations
    '∫': r'\int', '∬': r'\iint', '∭': r'\iiint', '∮': r'\oint',
    '∑': r'\sum', '∏': r'\prod', '∞': r'\infty',
    '√': r'\sqrt', '∂': r'\partial', '∇': r'\nabla',
    '±': r'\pm', '∓': r'\mp', '×': r'\times', '÷': r'\div', '·': r'\cdot',
    '≤': r'\leq', '≥': r'\geq', '≠': r'\neq', '≈': r'\approx',
    '≡': r'\equiv', '∝': r'\propto', '≪': r'\ll', '≫': r'\gg',
    '→': r'\to', '←': r'\leftarrow', '↔': r'\leftrightarrow',
    '⇒': r'\Rightarrow', '⇐': r'\Leftarrow', '⇔': r'\Leftrightarrow',
    '∈': r'\in', '∉': r'\notin', '⊂': r'\subset', '⊃': r'\supset',
    '⊆': r'\subseteq', '⊇': r'\supseteq', '∪': r'\cup', '∩': r'\cap',
    '∅': r'\emptyset', '∀': r'\forall', '∃': r'\exists',
    '¬': r'\neg', '∧': r'\wedge', '∨': r'\vee',
    '⊕': r'\oplus', '⊗': r'\otimes',
}

# Unicode superscript/subscript to normal text
SUPERSCRIPT_MAP = {
    '⁰': '0', '¹': '1', '²': '2', '³': '3', '⁴': '4',
    '⁵': '5', '⁶': '6', '⁷': '7', '⁸': '8', '⁹': '9',
    'ⁿ': 'n', 'ⁱ': 'i', '⁺': '+', '⁻': '-',
}
SUBSCRIPT_MAP = {
    '₀': '0', '₁': '1', '₂': '2', '₃': '3', '₄': '4',
    '₅': '5', '₆': '6', '₇': '7', '₈': '8', '₉': '9',
    'ₙ': 'n', 'ᵢ': 'i', 'ⱼ': 'j', 'ₖ': 'k',
    'ₐ': 'a', 'ₑ': 'e', 'ₒ': 'o', 'ₓ': 'x',
    '₊': '+', '₋': '-', '₌': '=',
}

# Build regex patterns for detection
_MATH_SYMBOL_PATTERN = re.compile(
    '[' + re.escape(''.join(UNICODE_MATH_MAP.keys())) + ']'
)
_SUPERSCRIPT_PATTERN = re.compile(
    '[' + re.escape(''.join(SUPERSCRIPT_MAP.keys())) + ']+'
)
_SUBSCRIPT_PATTERN = re.compile(
    '[' + re.escape(''.join(SUBSCRIPT_MAP.keys())) + ']+'
)


def normalize_math_notation(text):
    """
    Convert Unicode math symbols and expressions to LaTeX notation.
    Wraps detected math expressions in $...$ (inline) or $$...$$ (block) delimiters
    for KaTeX rendering. Preserves already-existing LaTeX blocks.
    """
    if not text:
        return text

    # Quick check: does the text contain any math symbols at all?
    has_unicode_math = bool(_MATH_SYMBOL_PATTERN.search(text))
    has_superscripts = bool(_SUPERSCRIPT_PATTERN.search(text))
    has_subscripts = bool(_SUBSCRIPT_PATTERN.search(text))
    has_existing_latex = bool(re.search(r'(?:\$\$.+?\$\$|\$[^$\n]+\$|\\[(\[])', text))

    if not (has_unicode_math or has_superscripts or has_subscripts or has_existing_latex):
        return text  # No math content, skip entirely

    # --- Step 1: Protect existing LaTeX blocks from modification ---
    protected = []

    def protect_block(m):
        protected.append(m.group(0))
        return f'\x00MATHBLOCK{len(protected) - 1}\x00'

    # Protect $$...$$ blocks first (greedy on multi-line)
    text = re.sub(r'\$\$.+?\$\$', protect_block, text, flags=re.DOTALL)
    # Protect $...$ inline (single line, non-greedy)
    text = re.sub(r'(?<!\$)\$(?!\$)([^$\n]+?)(?<!\$)\$(?!\$)', protect_block, text)
    # Protect \(...\) and \[...\]
    text = re.sub(r'\\\(.+?\\\)', protect_block, text)
    text = re.sub(r'\\\[.+?\\\]', protect_block, text, flags=re.DOTALL)

    # --- Step 2: Per-line conversion (Unicode -> LaTeX + wrapping) ---
    def convert_superscripts(line_text):
        def _repl(m):
            chars = m.group(0)
            converted = ''.join(SUPERSCRIPT_MAP.get(c, c) for c in chars)
            return '^{' + converted + '}'
        return _SUPERSCRIPT_PATTERN.sub(_repl, line_text)

    def convert_subscripts(line_text):
        def _repl(m):
            chars = m.group(0)
            converted = ''.join(SUBSCRIPT_MAP.get(c, c) for c in chars)
            return '_{' + converted + '}'
        return _SUBSCRIPT_PATTERN.sub(_repl, line_text)

    def convert_unicode_symbols(line_text):
        for unicode_char, latex_cmd in UNICODE_MATH_MAP.items():
            if unicode_char in line_text:
                line_text = line_text.replace(unicode_char, latex_cmd)
        return line_text

    lines = text.split('\n')
    result_lines = []
    inside_code_block = False

    for line in lines:
        stripped = line.strip()

        # Track code blocks — never modify code block content
        if stripped.startswith('```'):
            inside_code_block = not inside_code_block
            result_lines.append(line)
            continue

        # Skip: code blocks, empty lines, headers, blockquotes, tables, protected
        if (inside_code_block or not stripped
                or stripped.startswith('#') or stripped.startswith('>')
                or stripped.startswith('|')
                or '\x00MATHBLOCK' in stripped):
            result_lines.append(line)
            continue

        # Check if this line has any math content worth converting
        line_has_math = bool(_MATH_SYMBOL_PATTERN.search(line))
        line_has_sup = bool(_SUPERSCRIPT_PATTERN.search(line))
        line_has_sub = bool(_SUBSCRIPT_PATTERN.search(line))

        if not (line_has_math or line_has_sup or line_has_sub):
            result_lines.append(line)
            continue

        # Apply conversions on this line
        converted = line
        if line_has_sup:
            converted = convert_superscripts(converted)
        if line_has_sub:
            converted = convert_subscripts(converted)
        if line_has_math:
            converted = convert_unicode_symbols(converted)

        conv_stripped = converted.strip()

        # Determine if line needs $ wrapping
        has_latex = bool(re.search(r'\\[a-zA-Z]+', converted))
        has_math_ops = bool(re.search(r'[\^_]\{', converted))

        if has_latex or has_math_ops:
            # Count remaining "normal text" after stripping all math
            non_math = re.sub(r'\\[a-zA-Z]+(\{[^}]*\})?', '', conv_stripped)
            non_math = re.sub(r'[\^_]\{[^}]*\}', '', non_math)
            non_math = re.sub(r'[{}()\[\]\s\d.,=<>+\-*/|:;]', '', non_math)

            if len(non_math) <= 3:
                # Line is primarily math -> block display
                result_lines.append(f'\n$${conv_stripped}$$\n')
            else:
                # Mixed text and math -> wrap individual LaTeX segments inline
                def wrap_inline_math(m):
                    return f' ${m.group(0).strip()}$ '

                wrapped = re.sub(
                    r'(?:\\[a-zA-Z]+(?:\{[^}]*\})?\s*)+(?:[\^_]\{[^}]*\}\s*)*'
                    r'|(?:\w*[\^_]\{[^}]*\})',
                    wrap_inline_math, converted
                )
                wrapped = re.sub(r'  +', ' ', wrapped)
                result_lines.append(wrapped)
        else:
            result_lines.append(converted)

    text = '\n'.join(result_lines)

    # --- Step 3: Restore protected blocks ---
    for i, block in enumerate(protected):
        text = text.replace(f'\x00MATHBLOCK{i}\x00', block)

    return text


def clean_markdown_formatting(text):
    """Clean up common MarkItDown output artifacts."""
    if not text:
        return text

    # Normalize line endings
    text = text.replace('\r\n', '\n')

    # Fix spaces inside bold/italic tags (e.g., ** text ** -> **text**)
    text = re.sub(r'\*\*\s+([^\*]+?)\s+\*\*', r'**\1**', text)
    text = re.sub(r'__\s+([^_]+?)\s+__', r'__\1__', text)

    # Ensure space after headers (e.g., ##Header -> ## Header)
    text = re.sub(r'^(#{1,6})([^#\s])', r'\1 \2', text, flags=re.MULTILINE)

    # Remove standalone "Page X" or "Page X of Y" lines (common PDF artifact)
    text = re.sub(r'^\s*Page\s+\d+(\s+of\s+\d+)?\s*$', '', text, flags=re.MULTILINE | re.IGNORECASE)

    # Remove PPTX slide metadata artifacts
    # Slide number comments generated by MarkItDown
    text = re.sub(r'<!--\s*Slide number:\s*\d+\s*-->\n?', '', text, flags=re.IGNORECASE)
    # Standalone slide numbers (just a number on its own line, common at bottom of slides)
    text = re.sub(r'^\s*\d{1,3}\s*$', '', text, flags=re.MULTILINE)
    # Date patterns: M/D/YYYY, MM/DD/YYYY (slide footer dates)
    text = re.sub(r'^\s*\d{1,2}/\d{1,2}/\d{4}\s*$', '', text, flags=re.MULTILINE)

    # Normalize bullet lists spacing (only lines starting with - or * followed by space+text)
    # Exclude horizontal rules like '* * *' or '- - -'
    text = re.sub(r'^([ \t]*)([*-])\s+(?![*-]\s)', r'\1- ', text, flags=re.MULTILINE)

    # Reduce multiple consecutive blank lines to maximum of two (one empty line)
    text = re.sub(r'\n{3,}', '\n\n', text)

    # Strip trailing spaces on lines
    text = re.sub(r'[ \t]+$', '', text, flags=re.MULTILINE)

    # Normalize math notation (Unicode -> LaTeX with $ delimiters)
    text = normalize_math_notation(text)

    return text.strip()


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXT


def ocr_image_safe(img_data, source_label="image"):
    """
    Run Tesseract OCR on image bytes with memory-safe preprocessing.
    Returns extracted text or empty string. Explicitly frees memory.
    """
    img = None
    try:
        img = Image.open(io.BytesIO(img_data))

        # Convert to grayscale to reduce memory (1 channel instead of 3-4)
        img = img.convert('L')

        # Downscale if too large to prevent RAM spike
        w, h = img.size
        if w > MAX_OCR_PIXELS or h > MAX_OCR_PIXELS:
            ratio = min(MAX_OCR_PIXELS / w, MAX_OCR_PIXELS / h)
            img = img.resize((int(w * ratio), int(h * ratio)), Image.Resampling.LANCZOS)

        # Upscale small images for better Tesseract accuracy
        w, h = img.size
        if w < 600 and h < 600:
            img = img.resize((int(w * 1.5), int(h * 1.5)), Image.Resampling.LANCZOS)

        # Enhance contrast
        enhancer = ImageEnhance.Contrast(img)
        img = enhancer.enhance(1.5)

        # Run OCR
        custom_config = r'--oem 3 --psm 3'
        text = pytesseract.image_to_string(img, config=custom_config).strip()
        return text
    except Exception:
        return ''
    finally:
        if img is not None:
            img.close()
            del img


def extract_images_from_zip(filepath, media_prefix):
    """
    Extract image files from a zip-based document (DOCX/PPTX/XLSX).
    Returns list of (name, bytes) tuples. Limited to MAX_EMBEDDED_IMAGES.
    """
    images = []
    try:
        with zipfile.ZipFile(filepath, 'r') as zf:
            count = 0
            for entry in zf.namelist():
                if count >= MAX_EMBEDDED_IMAGES:
                    break
                if entry.startswith(media_prefix):
                    ext = os.path.splitext(entry)[1].lower()
                    if ext in IMAGE_EXTS:
                        img_data = zf.read(entry)
                        # Skip very small images (likely icons/bullets < 1KB) unless they are vector equations
                        if len(img_data) > 1024 or ext in {'.wmf', '.emf'}:
                            images.append((os.path.basename(entry), img_data))
                            count += 1
    except Exception:
        pass
    return images


def extract_images_from_pdf(filepath):
    """
    Extract embedded images from PDF using pdfplumber.
    Returns list of (name, bytes) tuples. Limited to MAX_EMBEDDED_IMAGES.
    """
    images = []
    try:
        import pdfplumber
        count = 0
        with pdfplumber.open(filepath) as pdf:
            for page_idx, page in enumerate(pdf.pages):
                if count >= MAX_EMBEDDED_IMAGES:
                    break
                page_images = page.images
                if not page_images:
                    continue
                # Render page as image and crop each embedded image region
                page_img = page.to_image(resolution=150)
                pil_img = page_img.original

                for img_info in page_images:
                    if count >= MAX_EMBEDDED_IMAGES:
                        break
                    try:
                        # Crop the image region from the rendered page
                        x0 = max(0, img_info.get('x0', 0))
                        y0 = max(0, img_info.get('top', 0))
                        x1 = min(pil_img.width, img_info.get('x1', pil_img.width))
                        y1 = min(pil_img.height, img_info.get('bottom', pil_img.height))

                        # Scale coordinates to rendered resolution
                        scale_x = pil_img.width / float(page.width) if page.width else 1
                        scale_y = pil_img.height / float(page.height) if page.height else 1
                        crop_box = (
                            int(x0 * scale_x),
                            int(y0 * scale_y),
                            int(x1 * scale_x),
                            int(y1 * scale_y)
                        )

                        # Validate crop dimensions
                        if crop_box[2] - crop_box[0] < 30 or crop_box[3] - crop_box[1] < 30:
                            continue

                        cropped = pil_img.crop(crop_box)
                        buf = io.BytesIO()
                        cropped.save(buf, format='PNG')
                        img_bytes = buf.getvalue()
                        buf.close()
                        cropped.close()

                        if len(img_bytes) > 1024:
                            images.append((f'page{page_idx + 1}_img{count + 1}.png', img_bytes))
                            count += 1
                    except Exception:
                        continue

                pil_img.close()
                del page_img, pil_img
    except ImportError:
        pass
    except Exception:
        pass
    return images

SYMBOL_TO_LATEX = {
    '=': '=', '+': '+', '-': '-',
    '<': '<', '>': '>',
    'a': '\\alpha', 'b': '\\beta', 'g': '\\gamma', 'd': '\\delta',
    'e': '\\varepsilon', 'z': '\\zeta', 'h': '\\eta', 'q': '\\theta',
    'i': '\\iota', 'k': '\\kappa', 'l': '\\lambda', 'm': '\\mu',
    'n': '\\nu', 'x': '\\xi', 'p': '\\pi', 'r': '\\rho',
    's': '\\sigma', 't': '\\tau', 'u': '\\upsilon', 'j': '\\phi',
    'c': '\\chi', 'y': '\\psi', 'w': '\\omega',
    'A': '\\Alpha', 'B': '\\Beta', 'G': '\\Gamma', 'D': '\\Delta',
    'Q': '\\Theta', 'L': '\\Lambda', 'X': '\\Xi', 'P': '\\Pi',
    'S': '\\Sigma', 'U': '\\Upsilon', 'F': '\\Phi', 'W': '\\Omega',
    '\\': '\\pm', '\xb1': '\\pm',
    '\xe5': '\\infty', '\xa3': '\\leq', '\xb3': '\\geq',
    '\xb4': '\\times', '\xd7': '\\times',
    '(': '(', ')': ')'
}

def elem_to_symbol(e):
    txt = e['text']
    font = e['font']
    if 'Symbol' in font:
        return ''.join(SYMBOL_TO_LATEX.get(c, c) for c in txt)
    return txt

def render_elements(elems, base_size, tolerance):
    if not elems: return ""
    elems.sort(key=lambda e: e['x'])
    result = ""
    y_vals = [e['y'] for e in elems]
    main_y = sum(y_vals) / len(y_vals)
    
    for e in elems:
        y_diff = e['y'] - main_y
        s_diff = e['size'] - base_size
        sym = elem_to_symbol(e) if 'frac' not in e['text'] and 'vec' not in e['text'] and 'sqrt' not in e['text'] and 'int' not in e['text'] else e['text']
        
        if sym in ('i', 'j', 'k'): sym = f"\\hat{{{sym}}}"
        
        if s_diff < -base_size * 0.3:
            if y_diff < 0:
                result += f"^{{{sym}}}"
            else:
                result += f"_{{{sym}}}"
        elif y_diff < -tolerance * 0.4:
            result += f"^{{{sym}}}"
        elif y_diff > tolerance * 0.4:
            result += f"_{{{sym}}}"
        else:
            result += sym
            main_y = (main_y * 0.8) + (e['y'] * 0.2)
    return result

import re

def reconstruct_latex(mvg_text):
    viewbox = re.search(r'viewbox 0 0 ([\d.]+) ([\d.]+)', mvg_text)
    if not viewbox: return None
    vw, vh = float(viewbox.group(1)), float(viewbox.group(2))
    
    elements = []
    blocks = re.findall(r'push graphic-context(.*?)pop graphic-context', mvg_text, re.DOTALL)
    for block in blocks:
        txt_m = re.search(r"text 0 0 '(.*?)'", block)
        font_m = re.search(r"font '(.+?)'", block)
        size_m = re.search(r'font-size ([\d.]+)', block)
        trans_m = re.search(r'translate ([\d.]+) ([\d.]+)', block)
        line_m = re.search(r'line ([\d.]+) ([\d.]+) ([\d.]+) ([\d.]+)', block)
        
        if txt_m and trans_m:
            txt = txt_m.group(1)
            font = font_m.group(1) if font_m else 'Times-New-Roman'
            size = float(size_m.group(1)) if size_m else 12
            x = float(trans_m.group(1))
            y = float(trans_m.group(2))
            
            if txt == '\\': txt = "'"
            if txt == '' and 'Symbol' in font and size > 2: txt = '\\int '
            
            elements.append({'type': 'text', 'text': txt, 'font': font, 'size': size, 'x': x, 'y': y})
        elif line_m:
            x1, y1, x2, y2 = [float(line_m.group(i)) for i in range(1,5)]
            elements.append({'type': 'line', 'x1': min(x1, x2), 'y1': min(y1, y2), 'x2': max(x1, x2), 'y2': max(y1, y2)})
            
    text_elems = [e for e in elements if e['type'] == 'text']
    line_elems = [e for e in elements if e['type'] == 'line']
    if not text_elems: return None
    
    sizes = [e['size'] for e in text_elems]
    base_size = max(set(sizes), key=sizes.count)
    tolerance = max(vh * 0.08, 3)
    
    # 1. Lines to Text (| and /)
    v_lines = [l for l in line_elems if abs(l['x2'] - l['x1']) <= 2 and abs(l['y2'] - l['y1']) > base_size * 0.8]
    v_lines_filtered = []
    for vl in v_lines:
        if not any(abs(vl['x1'] - existing['x1']) < 2 for existing in v_lines_filtered):
            v_lines_filtered.append(vl)
    for vl in v_lines_filtered:
        text_elems.append({'type': 'text', 'text': '|', 'font': 'Math', 'size': base_size, 'x': vl['x1'], 'y': (vl['y1'] + vl['y2']) / 2})
        
    d_lines = [l for l in line_elems if abs(l['x2'] - l['x1']) > base_size * 0.8 and abs(l['y2'] - l['y1']) > base_size * 0.8]
    # Filter out diagonal lines that are part of a square root symbol (touching a horizontal line)
    h_lines = [l for l in line_elems if abs(l['y2'] - l['y1']) <= 2 and (l['x2'] - l['x1']) > base_size * 1.5]
    d_lines_filtered = []
    for dl in d_lines:
        is_sqrt_part = False
        for hl in line_elems:
            # Touching another line
            if abs(dl['x2'] - hl['x1']) < 3 or abs(dl['x1'] - hl['x1']) < 3 or abs(dl['x1'] - hl['x2']) < 3:
                # If the other line is horizontal, or it's just a multi-segment sqrt
                pass
        # simpler heuristic: sqrt diagonal lines are connected to other lines. The fraction slash `3/2` is standalone.
        connected = sum(1 for l in line_elems if l != dl and (abs(dl['x1'] - l['x1']) < 2 or abs(dl['x1'] - l['x2']) < 2 or abs(dl['x2'] - l['x1']) < 2 or abs(dl['x2'] - l['x2']) < 2))
        if connected == 0:
            d_lines_filtered.append(dl)
            
    for dl in d_lines_filtered:
        text_elems.append({'type': 'text', 'text': '/', 'font': 'Math', 'size': base_size, 'x': (dl['x1'] + dl['x2']) / 2, 'y': (dl['y1'] + dl['y2']) / 2})

    
    # 2. Accent preprocessing (vector arrows, hats, dots)
    to_remove = []
    for a in text_elems:
        below = [e for e in text_elems if e != a and e['text'] not in ('|', '/', '\\int ') and abs(e['x'] - a['x']) < max(base_size, 3) and e['y'] > a['y']]
        if below:
            below.sort(key=lambda e: e['y'] - a['y'])
            target = below[0]
            if a['text'] == 'r' and a['y'] < target['y'] - 2:
                target['text'] = f"\\vec{{{target['text']}}}"
                to_remove.append(a)
            elif a['text'] in ('.', '..', '...', '^', '~') and a['size'] < base_size * 0.8:
                if a['text'] == '.': target['text'] = f"\\dot{{{target['text']}}}"
                else: target['text'] = f"\\hat{{{target['text']}}}"
                to_remove.append(a)
            if a['text'] == '^' and target['text'] in ('i', 'j', 'k'):
                target['text'] = f"\\hat{{{target['text']}}}"
                if a not in to_remove: to_remove.append(a)
                
    for a in to_remove:
        if a in text_elems: text_elems.remove(a)
            
    # 3. Fraction lines and Square roots
    h_lines = sorted(
        [l for l in line_elems if abs(l['y2'] - l['y1']) <= 2 and (l['x2'] - l['x1']) > base_size * 1.5],
        key=lambda l: l['y1']
    )
    
    fractions = []
    for line in h_lines:
        lx1, lx2, ly = line['x1'], line['x2'], line['y1']
        above = [e for e in text_elems if e['x'] >= lx1 - base_size and e['x'] <= lx2 + base_size and e['y'] < ly]
        below = [e for e in text_elems if e['x'] >= lx1 - base_size and e['x'] <= lx2 + base_size and e['y'] > ly]
        
        if above and below:
            num_str = render_elements(above, base_size, tolerance)
            den_str = render_elements(below, base_size, tolerance)
            frac_elem = {'type': 'text', 'text': f"\\frac{{{num_str}}}{{{den_str}}}", 'font': 'Math', 'size': base_size, 'x': (lx1 + lx2) / 2, 'y': ly}
            fractions.append((above + below, frac_elem))
        elif below and not above:
            content_str = render_elements(below, base_size, tolerance)
            # Use average y of below elements to prevent sqrt from being parsed as superscript
            avg_y = sum(e['y'] for e in below) / len(below) if below else ly
            sqrt_elem = {'type': 'text', 'text': f"\\sqrt{{{content_str}}}", 'font': 'Math', 'size': base_size, 'x': (lx1 + lx2) / 2, 'y': avg_y}
            fractions.append((below, sqrt_elem))

    for to_rem, frac_elem in fractions:
        for r in to_rem:
            if r in text_elems: text_elems.remove(r)
        text_elems.append(frac_elem)
        
    return render_elements(text_elems, base_size, tolerance)

def process_single_image(item):
    """Process a single image item (tuple of filename and bytes) and return markdown string."""
    import tempfile
    import subprocess
    import base64
    import re
    import os

    name, img_data = item
    ext = os.path.splitext(name)[1].lower()
    if ext in {'.wmf', '.emf'}:
        try:
            with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as f_in:
                f_in.write(img_data)
                tmp_in = f_in.name
            
            # Attempt to extract LaTeX directly from MVG
            proc_mvg = subprocess.run(['convert', '-density', '300', tmp_in, 'mvg:-'], capture_output=True, timeout=15)
            latex = None
            if proc_mvg.returncode == 0:
                mvg_text = proc_mvg.stdout.decode('utf-8', errors='ignore')
                latex = reconstruct_latex(mvg_text)
            
            res = None
            if latex:
                res = f'${latex}$'
            else:
                # Fallback to PNG Base64 if LaTeX parsing fails
                tmp_out = tmp_in + '.png'
                subprocess.run([
                    'convert', '-density', '300',
                    tmp_in,
                    '-bordercolor', 'white', '-border', '10',
                    '-trim', '+repage',
                    tmp_out
                ], capture_output=True, timeout=15)
                
                if os.path.exists(tmp_out):
                    with open(tmp_out, 'rb') as f_out:
                        png_data = f_out.read()
                    b64 = base64.b64encode(png_data).decode('utf-8')
                    res = f'![{name}](data:image/png;base64,{b64})'
                    os.unlink(tmp_out)
            
            os.unlink(tmp_in)
            return res
        except Exception:
            return None
    else:
        # Standard OCR for raster images
        text = ocr_image_safe(img_data, source_label=name)
        if text and len(text.strip()) > 5:
            # Ensure all lines are blockquoted for proper markdown rendering
            quoted_text = text.replace('\n', '\n> ')
            return f'> **[Image: {name}]**\n>\n> {quoted_text}'
        return None

def process_embedded_images(images):
    """
    Run OCR on raster images, and embed vector graphics (WMF/EMF) as Base64.
    Returns markdown-formatted output.
    """
    if not images:
        return ''

    import concurrent.futures

    sections = []
    # Use max_workers=8 to match the dyno CPU core count and accelerate batch processing
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(_process_item, images))
    
    for res in results:
        if res:
            sections.append(res)
            
    # Free memory
    images.clear()

    if not sections:
        return ''

    header = '\n\n---\n\n## Extracted Images and Text\n\n'
    return header + '\n\n'.join(sections)


# ──────────────────────────────────────────────────────────────────────
# OMML (Office Math Markup Language) to LaTeX Converter
# Extracts mathematical equations from PPTX/DOCX XML and converts to LaTeX
# ──────────────────────────────────────────────────────────────────────

# OMML XML namespace
_MATH_NS = 'http://schemas.openxmlformats.org/officeDocument/2006/math'


def _omml_tag(local_name):
    """Return fully qualified OMML tag."""
    return f'{{{_MATH_NS}}}{local_name}'


def _omml_to_latex(elem):
    """
    Recursively convert an OMML XML element to LaTeX string.
    Handles: fractions, superscripts, subscripts, N-ary (integral/sum),
    radicals, delimiters, accents, overlines, and plain text runs.
    """
    try:
        from xml.etree.ElementTree import Element
    except ImportError:
        return ''

    tag = elem.tag.split('}')[-1] if '}' in elem.tag else elem.tag
    parts = []

    if tag == 'f':
        # Fraction: \frac{num}{den}
        num_el = elem.find(_omml_tag('num'))
        den_el = elem.find(_omml_tag('den'))
        num_latex = _omml_children_to_latex(num_el) if num_el is not None else ''
        den_latex = _omml_children_to_latex(den_el) if den_el is not None else ''
        return f'\\frac{{{num_latex}}}{{{den_latex}}}'

    elif tag == 'sSup':
        # Superscript
        e_el = elem.find(_omml_tag('e'))
        sup_el = elem.find(_omml_tag('sup'))
        base = _omml_children_to_latex(e_el) if e_el is not None else ''
        sup = _omml_children_to_latex(sup_el) if sup_el is not None else ''
        return f'{base}^{{{sup}}}'

    elif tag == 'sSub':
        # Subscript
        e_el = elem.find(_omml_tag('e'))
        sub_el = elem.find(_omml_tag('sub'))
        base = _omml_children_to_latex(e_el) if e_el is not None else ''
        sub = _omml_children_to_latex(sub_el) if sub_el is not None else ''
        return f'{base}_{{{sub}}}'

    elif tag == 'sSubSup':
        # Sub-superscript
        e_el = elem.find(_omml_tag('e'))
        sub_el = elem.find(_omml_tag('sub'))
        sup_el = elem.find(_omml_tag('sup'))
        base = _omml_children_to_latex(e_el) if e_el is not None else ''
        sub = _omml_children_to_latex(sub_el) if sub_el is not None else ''
        sup = _omml_children_to_latex(sup_el) if sup_el is not None else ''
        return f'{base}_{{{sub}}}^{{{sup}}}'

    elif tag == 'nary':
        # N-ary operator: integral, summation, product
        nary_pr = elem.find(_omml_tag('naryPr'))
        chr_el = nary_pr.find(_omml_tag('chr')) if nary_pr is not None else None
        operator = '∫'  # default
        if chr_el is not None:
            val = chr_el.get(f'{{{_MATH_NS}}}val', chr_el.get('val', '∫'))
            operator = val

        # Map Unicode operators to LaTeX
        op_map = {'∫': '\\int', '∬': '\\iint', '∭': '\\iiint', '∮': '\\oint',
                   '∑': '\\sum', '∏': '\\prod', '⋃': '\\bigcup', '⋂': '\\bigcap'}
        latex_op = op_map.get(operator, f'\\operatorname{{{operator}}}')

        sub_el = elem.find(_omml_tag('sub'))
        sup_el = elem.find(_omml_tag('sup'))
        e_el = elem.find(_omml_tag('e'))

        sub_latex = _omml_children_to_latex(sub_el) if sub_el is not None else ''
        sup_latex = _omml_children_to_latex(sup_el) if sup_el is not None else ''
        e_latex = _omml_children_to_latex(e_el) if e_el is not None else ''

        result = latex_op
        if sub_latex:
            result += f'_{{{sub_latex}}}'
        if sup_latex:
            result += f'^{{{sup_latex}}}'
        if e_latex:
            result += f' {e_latex}'
        return result

    elif tag == 'rad':
        # Radical (square root, nth root)
        deg_el = elem.find(_omml_tag('deg'))
        e_el = elem.find(_omml_tag('e'))
        e_latex = _omml_children_to_latex(e_el) if e_el is not None else ''
        deg_latex = _omml_children_to_latex(deg_el) if deg_el is not None else ''
        if deg_latex and deg_latex.strip():
            return f'\\sqrt[{deg_latex}]{{{e_latex}}}'
        return f'\\sqrt{{{e_latex}}}'

    elif tag == 'd':
        # Delimiter (parentheses, brackets)
        d_pr = elem.find(_omml_tag('dPr'))
        beg_chr = '('
        end_chr = ')'
        if d_pr is not None:
            bc = d_pr.find(_omml_tag('begChr'))
            ec = d_pr.find(_omml_tag('endChr'))
            if bc is not None:
                beg_chr = bc.get(f'{{{_MATH_NS}}}val', bc.get('val', '('))
            if ec is not None:
                end_chr = ec.get(f'{{{_MATH_NS}}}val', ec.get('val', ')'))

        e_el = elem.find(_omml_tag('e'))
        e_latex = _omml_children_to_latex(e_el) if e_el is not None else ''

        # Map delimiters
        del_map = {'(': '(', ')': ')', '[': '[', ']': ']',
                    '{': '\\{', '}': '\\}', '|': '|', '‖': '\\|'}
        beg = del_map.get(beg_chr, beg_chr)
        end = del_map.get(end_chr, end_chr)
        return f'\\left{beg}{e_latex}\\right{end}'

    elif tag == 'func':
        # Function (sin, cos, lim, etc.)
        fname_el = elem.find(_omml_tag('fName'))
        e_el = elem.find(_omml_tag('e'))
        fname = _omml_children_to_latex(fname_el) if fname_el is not None else ''
        e_latex = _omml_children_to_latex(e_el) if e_el is not None else ''
        # Check if it's a standard function
        known_funcs = {'sin', 'cos', 'tan', 'log', 'ln', 'exp', 'lim',
                       'max', 'min', 'sup', 'inf', 'det', 'gcd', 'dim'}
        fname_clean = fname.strip().replace('\\', '')
        if fname_clean.lower() in known_funcs:
            return f'\\{fname_clean.lower()} {e_latex}'
        return f'\\operatorname{{{fname}}}{e_latex}'

    elif tag == 'limLow':
        # Lower limit
        e_el = elem.find(_omml_tag('e'))
        lim_el = elem.find(_omml_tag('lim'))
        e_latex = _omml_children_to_latex(e_el) if e_el is not None else ''
        lim_latex = _omml_children_to_latex(lim_el) if lim_el is not None else ''
        return f'{e_latex}_{{{lim_latex}}}'

    elif tag == 'limUpp':
        # Upper limit
        e_el = elem.find(_omml_tag('e'))
        lim_el = elem.find(_omml_tag('lim'))
        e_latex = _omml_children_to_latex(e_el) if e_el is not None else ''
        lim_latex = _omml_children_to_latex(lim_el) if lim_el is not None else ''
        return f'{e_latex}^{{{lim_latex}}}'

    elif tag == 'acc':
        # Accent (hat, tilde, dot, vec, etc.)
        acc_pr = elem.find(_omml_tag('accPr'))
        e_el = elem.find(_omml_tag('e'))
        e_latex = _omml_children_to_latex(e_el) if e_el is not None else ''
        accent_char = '̂'  # default hat
        if acc_pr is not None:
            chr_el = acc_pr.find(_omml_tag('chr'))
            if chr_el is not None:
                accent_char = chr_el.get(f'{{{_MATH_NS}}}val', chr_el.get('val', '̂'))
        acc_map = {'̂': '\\hat', '̃': '\\tilde', '̄': '\\bar', '̇': '\\dot',
                    '̈': '\\ddot', '⃗': '\\vec', '→': '\\vec'}
        latex_acc = acc_map.get(accent_char, '\\hat')
        return f'{latex_acc}{{{e_latex}}}'

    elif tag == 'bar':
        # Overline/underline
        e_el = elem.find(_omml_tag('e'))
        e_latex = _omml_children_to_latex(e_el) if e_el is not None else ''
        return f'\\overline{{{e_latex}}}'

    elif tag == 'eqArr':
        # Equation array (aligned equations)
        rows = []
        for e_el in elem.findall(_omml_tag('e')):
            rows.append(_omml_children_to_latex(e_el))
        return ' \\\\ '.join(rows)

    elif tag == 'm':
        # Matrix
        rows = []
        for mr in elem.findall(_omml_tag('mr')):
            cells = []
            for e_el in mr.findall(_omml_tag('e')):
                cells.append(_omml_children_to_latex(e_el))
            rows.append(' & '.join(cells))
        return '\\begin{pmatrix} ' + ' \\\\ '.join(rows) + ' \\end{pmatrix}'

    elif tag == 'r':
        # Run — extract text content
        t_el = elem.find(_omml_tag('t'))
        if t_el is not None and t_el.text:
            text = t_el.text
            # Map common Unicode math chars to LaTeX
            for uc, lc in UNICODE_MATH_MAP.items():
                if uc in text:
                    text = text.replace(uc, lc)
            return text
        return ''

    elif tag == 't':
        return elem.text or ''

    # For container elements, recurse into children
    for child in elem:
        parts.append(_omml_to_latex(child))

    return ''.join(parts)


def _omml_children_to_latex(parent_elem):
    """Convert all children of an element to LaTeX."""
    if parent_elem is None:
        return ''
    parts = []
    # Handle direct text
    if parent_elem.text and parent_elem.text.strip():
        parts.append(parent_elem.text.strip())
    for child in parent_elem:
        parts.append(_omml_to_latex(child))
    return ''.join(parts)


def extract_equations_from_ooxml(filepath, doc_type='pptx'):
    """
    Extract OMML equations from PPTX or DOCX files.
    Returns a list of LaTeX equation strings found in the document.
    """
    equations = []
    try:
        import xml.etree.ElementTree as ET

        with zipfile.ZipFile(filepath, 'r') as zf:
            # Determine which XML files to parse
            if doc_type == 'pptx':
                xml_files = sorted([
                    n for n in zf.namelist()
                    if n.startswith('ppt/slides/slide') and n.endswith('.xml')
                ])
            elif doc_type == 'docx':
                xml_files = [n for n in zf.namelist() if n == 'word/document.xml']
            else:
                return equations

            for xml_path in xml_files:
                try:
                    xml_data = zf.read(xml_path)
                    root = ET.fromstring(xml_data)
                    del xml_data

                    # Find all oMath and oMathPara elements
                    for math_el in root.iter(_omml_tag('oMathPara')):
                        for omath in math_el.findall(_omml_tag('oMath')):
                            latex = _omml_to_latex(omath).strip()
                            if latex:
                                equations.append(latex)

                    # Also find standalone oMath (not inside oMathPara)
                    for omath in root.iter(_omml_tag('oMath')):
                        # Skip if already processed inside oMathPara
                        parent_tags = set()
                        # Simple check: see if this oMath's latex is already captured
                        latex = _omml_to_latex(omath).strip()
                        if latex and latex not in equations:
                            equations.append(latex)

                    del root
                except Exception:
                    continue

    except Exception:
        pass

    return equations


def extract_inline_pptx(filepath):
    import zipfile
    import concurrent.futures
    import re
    import os
    
    try:
        from lxml import etree
    except ImportError:
        import xml.etree.ElementTree as etree

    ns = {
        'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
        'p': 'http://schemas.openxmlformats.org/presentationml/2006/main',
        'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    }

    slides_content = []
    
    with zipfile.ZipFile(filepath, 'r') as z:
        slides = sorted(
            [n for n in z.namelist() if n.startswith('ppt/slides/slide') and n.endswith('.xml')],
            key=lambda x: int(re.search(r'\d+', x).group()) if re.search(r'\d+', x) else 0
        )
        
        for slide_idx, slide_path in enumerate(slides, 1):
            slide_xml = z.read(slide_path)
            try:
                root = etree.fromstring(slide_xml)
            except Exception:
                continue
                
            rels = {}
            rel_path = f"ppt/slides/_rels/{os.path.basename(slide_path)}.rels"
            if rel_path in z.namelist():
                rel_xml = z.read(rel_path)
                try:
                    rel_root = etree.fromstring(rel_xml)
                    for rel in rel_root:
                        rid = rel.get('Id')
                        target = rel.get('Target')
                        if rid and target:
                            target = target.replace('../', '')
                            rels[rid] = f"ppt/{target}"
                except Exception:
                    pass
            
            elements = []
            for child in root.xpath('.//p:sp | .//p:graphicFrame | .//p:pic', namespaces=ns):
                off = child.xpath('.//a:off', namespaces=ns)
                y = int(off[0].get('y')) if off else 0
                
                texts = child.xpath('.//a:t/text()', namespaces=ns)
                if texts:
                    txt = ' '.join(texts).strip()
                    if txt:
                        elements.append({'type': 'text', 'y': y, 'content': txt})
                        continue
                
                rid = None
                oles = child.xpath('.//p:oleObj', namespaces=ns)
                if oles:
                    rid = oles[0].get(f"{{{ns['r']}}}id")
                else:
                    blip = child.xpath('.//a:blip', namespaces=ns)
                    if blip:
                        rid = blip[0].get(f"{{{ns['r']}}}embed")
                        
                if rid and rid in rels:
                    img_path = rels[rid]
                    if img_path in z.namelist():
                        img_data = z.read(img_path)
                        filename = os.path.basename(img_path)
                        elements.append({
                            'type': 'image',
                            'y': y,
                            'name': f"slide{slide_idx}_{filename}",
                            'data': img_data
                        })
            
            if elements:
                elements.sort(key=lambda e: e['y'])
                slides_content.append({
                    'slide': slide_idx,
                    'elements': elements
                })
                
    unique_images = {}
    for slide in slides_content:
        for elem in slide['elements']:
            if elem['type'] == 'image':
                name = elem['name']
                if name not in unique_images:
                    unique_images[name] = elem['data']
    
    processed_images = {}
    if unique_images:
        images_list = list(unique_images.items())
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(process_single_image, images_list))
        for name, res in zip(unique_images.keys(), results):
            processed_images[name] = res
            
    md_lines = []
    for slide in slides_content:
        md_lines.append(f"\n<!-- Slide number: {slide['slide']} -->\n")
        for elem in slide['elements']:
            if elem['type'] == 'text':
                md_lines.append(elem['content'])
            elif elem['type'] == 'image':
                res = processed_images.get(elem['name'])
                if res:
                    md_lines.append(f"\n{res}\n")
                    
    return '\n'.join(md_lines)

@app.route('/')
def index():
    return render_template('index.html')


@app.route('/result')
def result():
    return render_template('result.html')


@app.route('/health')
def health():
    return jsonify({'status': 'ok'})


@app.route('/convert', methods=['POST'])
def convert_file():
    if 'file' not in request.files:
        return jsonify({'error': 'No file provided', 'success': False}), 400

    f = request.files['file']
    if not f.filename:
        return jsonify({'error': 'Empty filename', 'success': False}), 400

    if not allowed_file(f.filename):
        return jsonify({'error': f'Unsupported file type. Allowed: {", ".join(sorted(ALLOWED_EXT))}', 'success': False}), 400

    # Use system temp directory (not static/uploads) to avoid disk accumulation
    tmp_dir = tempfile.mkdtemp(prefix='markconv_')
    filepath = None

    try:
        safe_name = secure_filename(f.filename)
        unique_id = str(uuid.uuid4())[:8]
        disk_filename = f"{unique_id}_{safe_name}"
        filepath = os.path.join(tmp_dir, disk_filename)
        f.save(filepath)

        size_bytes = os.path.getsize(filepath)
        size_mb = round(size_bytes / (1024 * 1024), 2)

        ext = safe_name.rsplit('.', 1)[-1].lower() if '.' in safe_name else ''

        # Fallback: if secure_filename stripped non-ASCII and lost the extension,
        # extract from the original filename instead
        if not ext and '.' in f.filename:
            ext = f.filename.rsplit('.', 1)[-1].lower()

        embedded_image_text = ''

        if ext in ['jpg', 'jpeg', 'png', 'gif']:
            # Standalone image -> direct OCR
            try:
                with open(filepath, 'rb') as img_file:
                    img_data = img_file.read()
                text = ocr_image_safe(img_data, source_label=safe_name)
                del img_data
                if not text:
                    text = "> **Notice:** No extractable text found in this image."
                else:
                    text = f"## Extracted Text from Image\n\n{text}"
            except Exception as ocr_e:
                text = f"> **Error processing image:** {str(ocr_e)}"
        elif ext == 'pptx':
            text = extract_inline_pptx(filepath)
        else:
            # Document conversion via MarkItDown (fresh instance per request)
            from markitdown import MarkItDown
            md = MarkItDown()
            result = md.convert(filepath)
            text = result.text_content or ''
            del md, result

            # Extract and OCR embedded images based on document type
            if ext == 'docx':
                images = extract_images_from_zip(filepath, 'word/media/')
                embedded_image_text = process_embedded_images(images)
                del images
                # Extract OMML equations from DOCX
                equations = extract_equations_from_ooxml(filepath, doc_type='docx')
                if equations:
                    eq_lines = '\n\n'.join(f'$${eq}$$' for eq in equations)
                    text += f'\n\n---\n\n## Equations\n\n{eq_lines}'
                    del equations
            elif ext == 'xlsx':
                images = extract_images_from_zip(filepath, 'xl/media/')
                embedded_image_text = process_embedded_images(images)
                del images
            elif ext == 'pdf':
                images = extract_images_from_pdf(filepath)
                embedded_image_text = process_embedded_images(images)
                del images

        # Handle MarkItDown's fallback zip parsing for image-only docx
        if text and "Content from the zip file" in text and "word/media/image" in text:
            lines = [line.strip() for line in text.split('\n') if line.strip()]
            has_actual_text = any(not line.startswith(('Content from the zip file', '## File:')) for line in lines)
            if not has_actual_text:
                if embedded_image_text:
                    text = "> **Notice:** This document contains mostly images. Text extracted via OCR below."
                else:
                    text = "> **Notice:** This document appears to contain only images or unextractable media.\n\n*Please upload a document containing readable text.*"

        # Append OCR-extracted image text
        if embedded_image_text:
            text += embedded_image_text

        # Apply formatting cleanup
        text = clean_markdown_formatting(text)

        return jsonify({
            'markdown': text,
            'filename': f.filename,
            'lines': text.count('\n') + 1 if text else 0,
            'chars': len(text),
            'size_mb': size_mb,
            'success': True
        })
    except Exception as e:
        return jsonify({'error': str(e), 'success': False}), 500
    finally:
        # CRITICAL: Always clean up temp files and force garbage collection
        if filepath and os.path.exists(filepath):
            try:
                os.remove(filepath)
            except OSError:
                pass
        if os.path.exists(tmp_dir):
            try:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            except OSError:
                pass
        gc.collect()


@app.route('/convert-url', methods=['POST'])
def convert_url():
    data = request.get_json(silent=True)
    if not data or not data.get('url'):
        return jsonify({'error': 'No URL provided', 'success': False}), 400

    url = data['url'].strip()
    if not url.startswith(('http://', 'https://')):
        return jsonify({'error': 'URL must start with http:// or https://', 'success': False}), 400

    try:
        from markitdown import MarkItDown
        md = MarkItDown()
        result = md.convert(url)
        text = clean_markdown_formatting(result.text_content or '')
        del md, result

        # derive a clean filename from the URL (strip query params and fragments)
        parsed = urlparse(url)
        path = parsed.path.rstrip('/')
        name = path.split('/')[-1] if path else parsed.netloc
        if not name:
            name = 'webpage'
        if '.' not in name:
            name += '.html'

        return jsonify({
            'markdown': text,
            'filename': name,
            'lines': text.count('\n') + 1 if text else 0,
            'chars': len(text),
            'size_mb': 0,
            'success': True
        })
    except Exception as e:
        return jsonify({'error': str(e), 'success': False}), 500
    finally:
        gc.collect()


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=os.environ.get('FLASK_ENV') != 'production')
