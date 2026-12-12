"""Copy the app's product list into app_products.json so the filler shows exactly the app's products.

Run from anywhere:  python3 Akademika-json-creater/tools/sync_product_list.py
Re-run it whenever products are added, renamed or hidden in src/data/products.js.
"""
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
APP = HERE.parent
SOURCE = APP / 'src' / 'data' / 'products.js'
OUTPUT = HERE / 'app_products.json'


def id_set(text, name):
    match = re.search(rf'const {name} = new Set\(\[(.*?)\]\);', text, re.S)
    return set(re.findall(r"'([^']+)'", match.group(1))) if match else set()


def main():
    text = SOURCE.read_text(encoding='utf-8')
    categories_block = re.search(r'const allProductCategories = \[(.*?)\];', text, re.S).group(1)
    categories = re.findall(r"\{\s*id:\s*'([^']+)',\s*name:\s*'([^']+)'\s*\}", categories_block)
    hidden_categories = id_set(text, 'hiddenCategoryIds')
    hidden_products = id_set(text, 'hiddenProductIds')
    catalog_only = id_set(text, 'catalogOnlyProductIds')
    products = re.findall(r"makeProduct\('([^']+)',\s*'([^']+)',\s*'((?:[^'\\]|\\.)*)'\)", text)

    out = []
    for category_id, category_name in categories:
        items = [
            {
                'productId': pid,
                'productName': name.replace("\\'", "'"),
                'hiddenInApp': pid in hidden_products or category_id in hidden_categories,
            }
            for pid, cid, name in products
            if cid == category_id and pid not in catalog_only
        ]
        if items:
            out.append({
                'categoryId': category_id,
                'categoryName': category_name,
                'hiddenInApp': category_id in hidden_categories,
                'products': items,
            })
    OUTPUT.write_text(json.dumps({'source': 'src/data/products.js', 'categories': out}, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'Wrote {OUTPUT.name}: {len(out)} categories, {sum(len(c["products"]) for c in out)} products with experiments.')


if __name__ == '__main__':
    main()
