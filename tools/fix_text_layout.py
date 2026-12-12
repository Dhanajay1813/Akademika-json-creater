"""Tidy imported manual text so numbered points read normally.

1. A number alone on its line is joined to the sentence below it:   "1.\\nMake the ..."  ->  "1. Make the ..."
2. A point number stuck at the end of the line above is moved down:  "... 500mA. 2)\\nDual DC"  ->  "... 500mA.\\n2) Dual DC"
3. BEL-COT: the manual's contents list that ended up in every Technical Data > Datasheet is removed
   (the trainer's feature list after it stays).

    cd ~/AkademikaLearningApp
    python3 Akademika-json-creater/tools/fix_text_layout.py            # look first
    python3 Akademika-json-creater/tools/fix_text_layout.py --apply    # write (backup in backups/text-layout/)
    npm run content:prepare
"""
import argparse
import json
import re
import shutil
from datetime import datetime
from pathlib import Path

APP = Path(__file__).resolve().parent.parent.parent
MANUALS = APP / 'src' / 'content' / 'manuals'

ALONE = re.compile(r'^\s*((?:\d{1,2}|[a-zA-Z]|[ivxIVX]{1,4})\s*[.)])\s*$')
TAIL = re.compile(r'^(.*[.:;])\s+(\d{1,2}\))\s*$')
TOC_LINE = re.compile(r'\bEXP\.?\s*\d+')


def fix_text(text):
    lines = text.split('\n')
    # 2. move "2)" from the end of a line to the start of the next one
    for i in range(len(lines) - 1):
        match = TAIL.match(lines[i])
        balanced = match and match.group(1).count('(') == match.group(1).count(')')
        if balanced and lines[i + 1].strip() and not ALONE.match(lines[i + 1]):
            lines[i] = match.group(1)
            lines[i + 1] = f'{match.group(2)} {lines[i + 1].lstrip()}'
    # 1. join a lone number with the next line
    out = []
    i = 0
    while i < len(lines):
        match = ALONE.match(lines[i])
        if match and i + 1 < len(lines) and lines[i + 1].strip() and not ALONE.match(lines[i + 1]):
            marker = re.sub(r'\s+', '', match.group(1))
            out.append(f'{marker} {lines[i + 1].strip()}')
            i += 2
            continue
        out.append(lines[i])
        i += 1
    return '\n'.join(out)


def strip_contents_list(text):
    """BEL-COT datasheet: drop everything before the first '1)' point when it is the contents list."""
    if len(TOC_LINE.findall(text)) < 4:
        return text
    match = re.search(r'^1\)', text, re.M)
    return text[match.start():] if match else text


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    stamp = datetime.now().strftime('%Y-%m-%d_%H%M%S')
    total_blocks = total_manuals = 0
    for path in sorted(MANUALS.glob('*/manualContent.json')):
        content = json.loads(path.read_text(encoding='utf-8'))
        changed = 0
        for manual_id, manual in content['manuals'].items():
            for experiment in manual.get('experiments', []):
                sections = experiment.get('sections', {})
                groups = [('', v) for k, v in sections.items() if k != 'technicalData']
                groups += [(k, v) for k, v in (sections.get('technicalData') or {}).items()]
                for tech_key, blocks in groups:
                    for block in blocks if isinstance(blocks, list) else []:
                        if block.get('type') not in ('text', 'note') or not block.get('text'):
                            continue
                        new = block['text']
                        if manual_id == 'bel-cot' and tech_key == 'datasheet':
                            new = strip_contents_list(new)
                        new = fix_text(new)
                        if new != block['text']:
                            block['text'] = new
                            changed += 1
        if changed:
            total_blocks += changed
            total_manuals += 1
            print(f'{path.parent.name}: {changed} text blocks tidied')
            if args.apply:
                backup = APP / 'backups' / 'text-layout' / stamp / path.parent.name
                backup.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, backup / 'manualContent.json')
                path.write_text(json.dumps(content, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'\n{total_blocks} text blocks in {total_manuals} manuals' + ('' if args.apply else ' would change. Add --apply to write.'))


if __name__ == '__main__':
    main()
