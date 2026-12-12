"""Add typist packs (made with "Download pack" in the filler) to the app.

    cd ~/AkademikaLearningApp
    python3 Akademika-json-creater/tools/import_typist_pack.py ~/Downloads/Akademika-pack_*.zip           # look first
    python3 Akademika-json-creater/tools/import_typist_pack.py ~/Downloads/Akademika-pack_*.zip --apply   # then write
    npm run content:prepare

Without --apply nothing is written; it only says what would change.
Each experiment in a pack goes into src/content/manuals/<productId>/manualContent.json by its number:
a new number is added, an existing number is REPLACED (the old one is kept in backups/typist-packs/).
"""

from __future__ import annotations

import argparse
import io
import json
import re
import shutil
import sys
import zipfile
from datetime import datetime
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
APP = HERE.parent.parent
sys.path.insert(0, str(HERE.parent))
from typist_pack import APP_SECTION_ORDER, TECHNICAL_KEYS, read_pack  # noqa: E402

MANUALS = APP / 'src' / 'content' / 'manuals'
INDEX = APP / 'src' / 'content' / 'manualIndex.json'
PRODUCTS_JS = APP / 'src' / 'data' / 'products.js'
BACKUPS = APP / 'backups' / 'typist-packs'


def app_products():
    text = PRODUCTS_JS.read_text(encoding='utf-8')
    return {pid: (cid, name) for pid, cid, name in re.findall(r"makeProduct\('([^']+)',\s*'([^']+)',\s*'((?:[^'\\]|\\.)*)'\)", text)}


def parse_table(text: str):
    """'| a | b |' lines (what the filler makes) -> (columns, rows). None if it is not a table."""
    lines = [line.strip() for line in str(text or '').splitlines() if line.strip()]
    if not lines or not all(line.startswith('|') for line in lines):
        return None
    cells = [[cell.strip().replace('\\|', '|') for cell in re.split(r'(?<!\\)\|', line.strip('|'))] for line in lines]
    cells = [row for row in cells if not all(re.fullmatch(r':?-{2,}:?', cell) for cell in row if cell)]
    if not cells:
        return None
    columns, rows = cells[0], cells[1:]
    width = len(columns)
    rows = [(row + [''] * width)[:width] for row in rows]
    return columns, rows


def to_webp(content: bytes) -> bytes:
    with Image.open(io.BytesIO(content)) as image:
        if image.format == 'WEBP':
            return content
        image = image.convert('RGBA' if image.mode in ('RGBA', 'LA', 'P') else 'RGB')
        out = io.BytesIO()
        image.save(out, 'WEBP', quality=90, method=6)
        return out.getvalue()


def convert_experiment(experiment, number, images, written):
    """Pack experiment -> app experiment. Fills `written` with {app image path: bytes}."""
    exp_id = f'exp{number}'
    result = {
        'id': exp_id,
        'experimentNumber': f'Experiment {number}',
        'title': str(experiment.get('title') or '').strip(),
        'displayOrder': number,
        'sections': {key: [] for key in APP_SECTION_ORDER},
    }
    result['sections']['technicalData'] = {key: [] for key in TECHNICAL_KEYS}
    sections = experiment.get('sections', {})
    groups = [(key, sections.get(key), result['sections'][key]) for key in APP_SECTION_ORDER]
    groups += [(key, sections.get('technicalData', {}).get(key), result['sections']['technicalData'][key]) for key in TECHNICAL_KEYS]
    figure = 0
    for key, value, out in groups:
        blocks = value.get('blocks', []) if isinstance(value, dict) else value or []
        for block in blocks:
            kind = block.get('type')
            order = len(out) + 1
            new = {'id': f'{key}_{order:03d}', 'type': kind, 'order': order}
            if kind in ('text', 'note'):
                text = str(block.get('text') or '').strip()
                if not text:
                    continue
                new['text'] = text
            elif kind == 'table':
                parsed = parse_table(block.get('tableData'))
                if parsed:
                    new['columns'], new['rows'] = parsed
                elif str(block.get('tableData') or '').strip():
                    new['tableData'] = block['tableData'].strip()
                else:
                    continue
            elif kind == 'image':
                files = []
                for item in block.get('imageFiles') or [block.get('imageFile')]:
                    path = item.get('imageFile') if isinstance(item, dict) else item
                    if not path or path not in images:
                        raise ValueError(f'picture {path} is missing from the pack')
                    figure += 1
                    app_path = f'images/{exp_id}/typed_{figure:03d}.webp'
                    written[app_path] = to_webp(images[path])
                    files.append(app_path)
                if not files:
                    continue
                new['imageFile'] = files[0]
                new['imageFiles'] = files
                new['caption'] = str(block.get('caption') or '').strip()
            else:
                raise ValueError(f'unknown block type {kind!r}')
            out.append(new)
    return result


def experiment_number(experiment):
    match = re.search(r'\d+', str(experiment.get('experimentNumber') or experiment.get('id') or ''))
    return int(match.group(0)) if match else int(experiment.get('displayOrder') or 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('packs', nargs='+', type=Path)
    parser.add_argument('--apply', action='store_true', help='write the changes (without it: only report)')
    args = parser.parse_args()

    products = app_products()
    index = json.loads(INDEX.read_text(encoding='utf-8'))
    stamp = datetime.now().strftime('%Y-%m-%d_%H%M%S')
    failed = False

    for pack_path in args.packs:
        print(f'\n=== {pack_path.name}')
        try:
            payload, images = read_pack(pack_path.read_bytes())
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            print(f'  NOT A PACK: {exc}')
            failed = True
            continue
        product_id = payload.get('productId', '')
        if product_id not in products:
            print(f'  Unknown product "{product_id}" (not in src/data/products.js). Skipped.')
            failed = True
            continue
        category_id, product_name = products[product_id]
        print(f'  Product: {product_name} ({product_id})   typed by: {payload.get("typist") or "?"}   on {payload.get("createdAt", "?")}')
        if payload.get('note'):
            print(f'  Typist note: {payload["note"]}')

        manual_dir = MANUALS / product_id
        content_path = manual_dir / 'manualContent.json'
        if content_path.exists():
            content = json.loads(content_path.read_text(encoding='utf-8'))
            manual = content['manuals'][product_id]
        else:
            manual = {
                'manualId': product_id, 'productId': product_id, 'categoryId': category_id,
                'productName': product_name, 'categoryName': payload.get('categoryName', ''),
                'contentMode': 'blocks', 'experiments': [],
            }
            content = {'manuals': {product_id: manual}}
            print('  This product has no manual in the app yet: a new one will be made.')
        if manual.get('contentMode') != 'blocks':
            print(f'  The app manual for {product_id} is in "{manual.get("contentMode")}" mode, not typed blocks. Skipped.')
            failed = True
            continue

        written, replaced, new_experiments = {}, [], []
        try:
            for experiment in payload.get('experiments', []):
                number = experiment_number(experiment)
                if number <= 0:
                    raise ValueError(f'experiment {experiment.get("experimentNumber")!r} has no number')
                converted = convert_experiment(experiment, number, images, written)
                old = next((e for e in manual['experiments'] if e.get('id') == converted['id']), None)
                counts = {}
                for key in APP_SECTION_ORDER:
                    if converted['sections'][key]:
                        counts[key] = len(converted['sections'][key])
                tech = sum(len(v) for v in converted['sections']['technicalData'].values())
                summary = ', '.join(f'{k} {v}' for k, v in counts.items()) + (f', technicalData {tech}' if tech else '')
                if old:
                    print(f'  REPLACE Experiment {number}: "{old.get("title")}"  ->  "{converted["title"]}"   [{summary}]')
                    replaced.append(converted['id'])
                else:
                    print(f'  ADD     Experiment {number}: "{converted["title"]}"   [{summary}]')
                new_experiments.append(converted)
        except ValueError as exc:
            print(f'  PROBLEM: {exc}. Nothing from this pack was added.')
            failed = True
            continue
        print(f'  Pictures: {len(written)}')

        if not args.apply:
            continue

        backup = BACKUPS / stamp / product_id
        if content_path.exists():
            backup.mkdir(parents=True, exist_ok=True)
            shutil.copy2(content_path, backup / 'manualContent.json')
        for exp_id in replaced:
            old_images = manual_dir / 'images' / exp_id
            if old_images.exists():
                backup.mkdir(parents=True, exist_ok=True)
                shutil.move(str(old_images), str(backup / 'images' / exp_id))
        ids = {e['id'] for e in new_experiments}
        manual['experiments'] = [e for e in manual['experiments'] if e.get('id') not in ids] + new_experiments
        manual['experiments'].sort(key=lambda e: int(e.get('displayOrder') or 0))
        manual.setdefault('typistPacks', []).append({
            'file': pack_path.name, 'typist': payload.get('typist', ''), 'createdAt': payload.get('createdAt', ''),
            'importedAt': datetime.now().isoformat(timespec='seconds'), 'experiments': sorted(ids),
        })
        for rel, data in written.items():
            target = manual_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        manual_dir.mkdir(parents=True, exist_ok=True)
        content_path.write_text(json.dumps(content, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')

        entry = next((e for e in index['manuals'] if e.get('manualId') == product_id), None)
        if entry is None:
            entry = {'manualId': product_id, 'productId': product_id, 'categoryId': category_id,
                     'productName': manual['productName'], 'categoryName': manual['categoryName'],
                     'path': f'src/content/manuals/{product_id}/manualContent.json'}
            index['manuals'].append(entry)
            index['manuals'].sort(key=lambda e: e['manualId'])
        entry['experimentCount'] = len(manual['experiments'])
        INDEX.write_text(json.dumps(index, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        print(f'  Written. Backup of the old version: {backup.relative_to(APP) if backup.exists() else "(none needed)"}')

    if not args.apply:
        print('\nNothing written (look-only). Add --apply to write, then run: npm run content:prepare')
    else:
        print('\nDone. Now run: npm run content:prepare')
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
