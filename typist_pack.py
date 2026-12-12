"""The "pack" a typist downloads from the filler and hands to Claude.

A pack is one ZIP file for ONE product. It holds only the experiments the typist typed (for example 2, 3 or 4
of them), plus their pictures. Nothing goes to GitHub from the filler: Claude adds packs to the app with
tools/import_typist_pack.py.

ZIP layout:
    pack.json                      product, typist, experiments (sections made of blocks)
    images/<expId>/<section>/...   the pictures used by image blocks
    READ ME.txt                    short note for whoever opens the ZIP
"""

from __future__ import annotations

import copy
import io
import json
import re
import zipfile
from datetime import datetime
from typing import Dict, List, Tuple

PACK_FORMAT = 'akademika-typist-pack'
PACK_VERSION = 1

# Section keys used by the app (src/services/experimentSectionOrder.js), in the order students see them.
APP_SECTION_ORDER = ['equipments', 'objective', 'theory', 'functionalBlock', 'procedure', 'observation', 'result', 'conclusion']
TECHNICAL_KEYS = ['datasheet', 'blockDiagram', 'circuitDiagram', 'referenceSignal']


def _blocks(value) -> List[Dict]:
    if isinstance(value, dict):
        value = value.get('blocks', [])
    return [block for block in value if isinstance(block, dict)] if isinstance(value, list) else []


def _image_list(block: Dict) -> List[str]:
    files = []
    for item in block.get('imageFiles') or []:
        if isinstance(item, str) and item:
            files.append(item)
        elif isinstance(item, dict) and item.get('imageFile'):
            files.append(item['imageFile'])
    if not files and block.get('imageFile'):
        files.append(block['imageFile'])
    return files


def _pack_image_path(image_file: str, manual_id: str) -> str:
    """Filler paths look like images/<manualId>/<exp>/<section>/x.webp; packs drop the manualId part."""
    prefix = f'images/{manual_id}/'
    if image_file.startswith(prefix):
        return 'images/' + image_file[len(prefix):]
    return image_file


def experiment_has_content(experiment: Dict) -> bool:
    sections = experiment.get('sections', {})
    if any(_blocks(sections.get(key)) for key in APP_SECTION_ORDER):
        return True
    return any(_blocks(sections.get('technicalData', {}).get(key)) for key in TECHNICAL_KEYS)


def pack_filename(manual: Dict, experiments: List[Dict]) -> str:
    numbers = []
    for experiment in experiments:
        match = re.search(r'\d+', str(experiment.get('experimentNumber') or experiment.get('id') or ''))
        numbers.append(match.group(0) if match else '?')
    span = f'Exp{numbers[0]}' if len(numbers) == 1 else f'Exp{"-".join(numbers)}' if len(numbers) <= 4 else f'Exp{numbers[0]}-to-{numbers[-1]}'
    product = re.sub(r'[^A-Za-z0-9-]+', '-', manual.get('productId') or 'product').strip('-')
    stamp = datetime.now().strftime('%Y-%m-%d_%H%M')
    return f'Akademika-pack_{product}_{span}_{stamp}.zip'


def build_pack(manual: Dict, image_files: Dict[str, bytes], typist: str, note: str, experiment_ids: List[str]) -> Tuple[str, bytes, List[str]]:
    """Return (filename, zip bytes, problems). Problems are things the typist must fix first."""
    manual_id = manual.get('manualId') or manual.get('productId') or 'manual'
    chosen = [copy.deepcopy(exp) for exp in manual.get('experiments', []) if exp.get('id') in experiment_ids]
    problems = []
    if not typist.strip():
        problems.append('Type your name at the top of the left menu.')
    if not chosen:
        problems.append('Tick at least one experiment to put in the pack.')

    files: Dict[str, bytes] = {}
    for experiment in chosen:
        label = experiment.get('experimentNumber') or experiment.get('id')
        if not str(experiment.get('title') or '').strip():
            problems.append(f'{label}: the experiment title is empty.')
        if not experiment_has_content(experiment):
            problems.append(f'{label}: nothing has been typed in any section yet.')
        sections = experiment.setdefault('sections', {})
        sections.pop('references', None)
        groups = [(key, sections.get(key)) for key in APP_SECTION_ORDER]
        groups += [(f'technicalData/{key}', sections.get('technicalData', {}).get(key)) for key in TECHNICAL_KEYS]
        for where, value in groups:
            for block in _blocks(value):
                if block.get('type') in ('text', 'note') and not str(block.get('text') or '').strip():
                    problems.append(f'{label} / {where}: an empty {block["type"]} block (type something or delete it).')
                if block.get('type') == 'table' and not str(block.get('tableData') or '').strip():
                    problems.append(f'{label} / {where}: an empty table block (fill it or delete it).')
                if block.get('type') != 'image':
                    continue
                images = _image_list(block)
                if not images:
                    problems.append(f'{label} / {where}: an image block with no picture (upload one or delete it).')
                packed = []
                for image_file in images:
                    content = image_files.get(image_file)
                    if content is None:
                        problems.append(f'{label} / {where}: picture {image_file.rsplit("/", 1)[-1]} is missing; upload it again.')
                        continue
                    path = _pack_image_path(image_file, manual_id)
                    files[path] = content
                    packed.append(path)
                block['imageFiles'] = packed
                block['imageFile'] = packed[0] if packed else ''

    payload = {
        'packFormat': PACK_FORMAT,
        'packVersion': PACK_VERSION,
        'createdAt': datetime.now().isoformat(timespec='seconds'),
        'typist': typist.strip(),
        'note': note.strip(),
        'productId': manual.get('productId', ''),
        'manualId': manual_id,
        'productName': manual.get('productName', ''),
        'categoryId': manual.get('categoryId', ''),
        'categoryName': manual.get('categoryName', ''),
        'sourcePdf': manual.get('referencePdf', ''),
        'experiments': chosen,
    }
    readme = (
        'Akademika experiment pack\n\n'
        f'Product: {payload["productName"]} ({payload["productId"]})\n'
        f'Typed by: {payload["typist"]}\n'
        f'Experiments: {", ".join((e.get("experimentNumber") or e.get("id")) + " - " + (e.get("title") or "") for e in chosen)}\n\n'
        'Do not unzip or change this file. Give it as it is to Claude, who adds it to the app.\n'
        'To keep working on it later, open the filler and use "Continue a saved pack".\n'
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('pack.json', json.dumps(payload, indent=2, ensure_ascii=False))
        archive.writestr('READ ME.txt', readme)
        for path, content in sorted(files.items()):
            archive.writestr(path, content)
    return pack_filename(manual, chosen or [{'id': 'none'}]), buffer.getvalue(), problems


def read_pack(zip_bytes: bytes) -> Tuple[Dict, Dict[str, bytes]]:
    """Open a pack. Returns (pack.json contents, {image path: bytes}). Raises ValueError if it is not a pack."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile as exc:
        raise ValueError('This is not a pack ZIP file.') from exc
    with archive:
        if 'pack.json' not in archive.namelist():
            raise ValueError('This ZIP has no pack.json, so it was not made with "Download pack".')
        payload = json.loads(archive.read('pack.json').decode('utf-8'))
        if payload.get('packFormat') != PACK_FORMAT:
            raise ValueError('pack.json is not an Akademika experiment pack.')
        images = {}
        for name in archive.namelist():
            if name.startswith('images/') and not name.endswith('/'):
                if '..' in name.split('/') or name.startswith('/'):
                    raise ValueError(f'Unsafe file name in pack: {name}')
                images[name] = archive.read(name)
    return payload, images


def manual_from_pack(manual: Dict, payload: Dict, images: Dict[str, bytes]) -> Dict[str, bytes]:
    """Put a pack's experiments into an empty filler manual. Returns the pictures under the filler's own
    paths (images/<manualId>/<exp>/...), which is what the editor expects."""
    manual_id = manual.get('manualId') or payload.get('manualId') or 'manual'
    manual['referencePdf'] = payload.get('sourcePdf', '')
    remapped = {}
    for experiment in payload.get('experiments', []):
        manual.setdefault('experiments', []).append(experiment)
        sections = experiment.get('sections', {})
        groups = [sections.get(key) for key in APP_SECTION_ORDER]
        groups += [sections.get('technicalData', {}).get(key) for key in TECHNICAL_KEYS]
        for value in groups:
            for block in _blocks(value):
                if block.get('type') != 'image':
                    continue
                new_items = []
                for item in _image_list(block):
                    new_path = f'images/{manual_id}/' + item[len('images/'):] if item.startswith('images/') else item
                    if item in images:
                        remapped[new_path] = images[item]
                    new_items.append(new_path)
                block['imageFiles'] = new_items
                block['imageFile'] = new_items[0] if new_items else ''
    manual['experiments'].sort(key=lambda exp: int(exp.get('displayOrder') or 0))
    return remapped


# --- Fix an existing experiment ---------------------------------------------------------------------------
# app_manuals/<productId>/ is a copy of the app's current manuals (tools/sync_app_manuals.py).
from pathlib import Path as _Path

APP_MANUALS = _Path(__file__).resolve().parent / 'app_manuals'


def _cell(value) -> str:
    return str(value if value is not None else '').replace('\n', ' ').replace('|', '\\|').strip()


def table_to_text(columns, rows) -> str:
    width = max([len(columns)] + [len(row) for row in rows] + [1])
    columns = list(columns) if columns else [f'Column {i + 1}' for i in range(width)]
    columns += [''] * (width - len(columns))
    lines = ['| ' + ' | '.join(_cell(c) for c in columns) + ' |', '| ' + ' | '.join(['---'] * width) + ' |']
    for row in rows:
        row = list(row) + [''] * (width - len(row))
        lines.append('| ' + ' | '.join(_cell(c) for c in row) + ' |')
    return '\n'.join(lines)


def app_experiments(product_id: str) -> List[Dict]:
    """[{id, experimentNumber, title}] of the experiments the app has for this product."""
    path = APP_MANUALS / product_id / 'manualContent.json'
    if not path.exists():
        return []
    manual = json.loads(path.read_text(encoding='utf-8'))['manuals'].get(product_id, {})
    return [{'id': e['id'], 'experimentNumber': e.get('experimentNumber', ''), 'title': e.get('title', ''),
             'displayOrder': e.get('displayOrder')} for e in manual.get('experiments', [])]


def app_experiment_for_editing(product_id: str, experiment_id: str) -> Tuple[Dict, Dict[str, bytes]]:
    """The app's experiment in the filler's own format, plus its pictures under filler paths."""
    folder = APP_MANUALS / product_id
    manual = json.loads((folder / 'manualContent.json').read_text(encoding='utf-8'))['manuals'][product_id]
    source = next(e for e in manual['experiments'] if e['id'] == experiment_id)
    number = int(re.search(r'\d+', experiment_id).group(0))
    sections = {key: [] for key in APP_SECTION_ORDER}
    sections['technicalData'] = {key: [] for key in TECHNICAL_KEYS}
    images: Dict[str, bytes] = {}
    groups = [(key, source['sections'].get(key), sections[key], False) for key in APP_SECTION_ORDER]
    groups += [(key, (source['sections'].get('technicalData') or {}).get(key), sections['technicalData'][key], True) for key in TECHNICAL_KEYS]
    for key, blocks, out, technical in groups:
        for block in _blocks(blocks):
            kind = block.get('type')
            order = len(out) + 1
            new = {'id': f'{key}_{order:03d}', 'type': kind, 'order': order}
            if kind in ('text', 'note'):
                new['text'] = block.get('text') or block.get('note') or ''
            elif kind == 'table':
                if block.get('columns') or block.get('rows'):
                    new['tableData'] = table_to_text(block.get('columns') or [], block.get('rows') or [])
                else:
                    new['tableData'] = block.get('tableData') or ''
            elif kind == 'image':
                files = []
                for path in _image_list(block):
                    file_path = folder / path
                    if not file_path.exists():
                        continue
                    sub = f'technicalData/{key}' if technical else key
                    filler_path = f'images/{product_id}/{experiment_id}/{sub}/{_Path(path).name}'
                    images[filler_path] = file_path.read_bytes()
                    files.append(filler_path)
                new['imageFiles'] = files
                new['imageFile'] = files[0] if files else ''
                new['caption'] = block.get('caption', '')
            else:
                continue
            out.append(new)
    experiment = {
        'id': f'exp{number}',
        'experimentNumber': f'Experiment {number}',
        'title': source.get('title', ''),
        'displayOrder': number,
        'sections': sections,
        'fixOfAppVersion': True,
    }
    return experiment, images
