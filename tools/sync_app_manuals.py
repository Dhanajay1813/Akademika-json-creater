"""Copy the app's current experiments (text, tables, pictures) into app_manuals/ so the filler can offer
"Fix an existing experiment". Run after adding packs to the app, then push the filler so typists see the
latest version:

    python3 Akademika-json-creater/tools/sync_app_manuals.py
"""
import json
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
SOURCE = HERE.parent / 'src' / 'content' / 'manuals'
INDEX = HERE.parent / 'src' / 'content' / 'manualIndex.json'
TARGET = HERE / 'app_manuals'


def main():
    ids = [entry['manualId'] for entry in json.loads(INDEX.read_text(encoding='utf-8'))['manuals']]
    copied = 0
    for manual_id in ids:
        source = SOURCE / manual_id
        target = TARGET / manual_id
        if not (source / 'manualContent.json').exists():
            continue
        content = json.loads((source / 'manualContent.json').read_text(encoding='utf-8'))
        manual = content['manuals'][manual_id]
        if manual.get('contentMode') != 'blocks':
            continue
        wanted = set()
        for experiment in manual.get('experiments', []):
            sections = experiment.get('sections', {})
            groups = [v for k, v in sections.items() if k != 'technicalData']
            groups += list((sections.get('technicalData') or {}).values())
            for blocks in groups:
                for block in blocks if isinstance(blocks, list) else []:
                    for item in block.get('imageFiles') or [block.get('imageFile')]:
                        path = item.get('imageFile') if isinstance(item, dict) else item
                        if path:
                            wanted.add(path)
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        shutil.copy2(source / 'manualContent.json', target / 'manualContent.json')
        for path in sorted(wanted):
            if (source / path).exists():
                (target / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source / path, target / path)
        copied += 1
    for old in TARGET.iterdir():
        if old.is_dir() and old.name not in ids:
            shutil.rmtree(old)
    print(f'Copied {copied} manuals into {TARGET.name}/')


if __name__ == '__main__':
    main()
