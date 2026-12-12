# Akademika Experiment Filler

A Streamlit page where typists type out experiments from a product manual. **Nothing goes to GitHub from
here.** The typist downloads a *pack* (one ZIP file) and gives it to Dhananjay / Claude, who adds it to the app.

## For the typist
1. Type your name (left menu), pick the **Category** and **Product**.
2. Open *Manual PDF to type from* to see the manual pages.
3. Add the experiments you are typing now (2, 3, 4 …) using their number in the manual.
4. For each one: type the title, then fill the sections (Equipments, Objective, Theory, …) with Text, Table,
   Note and Image blocks. Each figure is its own picture, cut out of the page (no page numbers or logos).
   To correct an experiment that is already in the app, use **Load for fixing** instead of adding a new one.
5. **Download pack**, tick the experiments to include, and send the ZIP file as it is.
6. To carry on later, use *Continue a saved pack* in the left menu and open the ZIP you downloaded.
   Download often: refreshing the page loses work that is not in a pack.

Pack file name: `Akademika-pack_<productId>_Exp3-4-5_<date>_<time>.zip` (one product per pack).

## For Claude / Dhananjay: adding packs to the app
```bash
cd ~/AkademikaLearningApp
python3 Akademika-json-creater/tools/import_typist_pack.py ~/Downloads/Akademika-pack_*.zip           # look first
python3 Akademika-json-creater/tools/import_typist_pack.py ~/Downloads/Akademika-pack_*.zip --apply   # write
npm run content:prepare
```
- A new experiment number is added; an existing number is **replaced**. The old version is kept in
  `backups/typist-packs/<date>/<productId>/`.
- Pictures become `images/exp<N>/typed_NNN.webp`; tables become real tables.
- Each manual keeps a `typistPacks` list saying which pack, typist and date each experiment came from.

## Product list
The menu shows the app's own products (`app_products.json`). After products change in
`src/data/products.js`, run `python3 Akademika-json-creater/tools/sync_product_list.py`.

## Copy of the app's experiments (for "Fix an existing experiment")
`app_manuals/` holds the app's current experiments. After packs are added to the app, refresh it and push,
so typists fix the latest version:
```bash
python3 Akademika-json-creater/tools/sync_app_manuals.py
```

## Run locally
```bash
cd Akademika-json-creater
pip install -r requirements.txt
streamlit run app.py
```
