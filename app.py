import io
import uuid

import pandas as pd

import streamlit as st

from content_builder import (
    SECTION_KEYS,
    SECTION_LABELS,
    TECHNICAL_DATA_KEYS,
    TECHNICAL_DATA_LABELS,
    clean_slug,
    count_blocks,
    extension_allowed,
    image_path,
    json_bytes,
    load_manual_payload,
    make_block,
    make_empty_sections,
    make_experiment,
    make_manual,
    validate_manual,
    zip_bytes,
    build_submission_files,
    manual_content_destination,
    manual_index_destination,
    manual_pdf_destination,
    normalize_pdf_manual,
)
from pdf_optimizer import (
    PDF_PROFILES,
    PROFILE_HIGH_DETAIL,
    estimate_compressed_size,
    human_size as pdf_human_size,
    optimize_pdf,
    parse_page_ranges,
    render_page_thumbnail,
    validate_pdf,
)
from typist_pack import APP_SECTION_ORDER, app_experiment_for_editing, app_experiments, build_pack, experiment_has_content, manual_from_pack, read_pack
from validation import human_size, total_upload_size, validate_submission
from image_optimizer import (
    PROFILES,
    human_size as image_human_size,
    image_metadata,
    optimize_image_bytes,
    profile_for_context,
    summarize_records,
)
from product_catalog import clean_id, clean_product_id, get_categories, get_category_names, get_product_defaults, get_products, product_count
from manual_library import (
    DEFAULT_MANUAL_LIBRARY_PATH,
    MOBILE_MANUAL_BLOCK_BYTES,
    MOBILE_MANUAL_TARGET_BYTES,
    MOBILE_MANUAL_WARNING_BYTES,
    candidate_manuals,
    estimated_library_size,
    library_summary,
    scan_manual_library,
)

st.set_page_config(page_title='Akademika Experiment Filler', layout='wide')

CONTENT_TYPE_MANUAL = 'Experiment Manual'
CONTENT_TYPE_CATALOG = 'Product Catalog'


def typed_manual(defaults):
    manual = make_manual(defaults)
    for key in ('pdfFile', 'originalFilename', 'totalPages', 'compressedByteSize', 'sha256'):
        manual.pop(key, None)
    manual['contentMode'] = 'blocks'
    return manual


def typed_experiment(number):
    sections = {key: [] for key in APP_SECTION_ORDER}
    sections['technicalData'] = {key: [] for key in TECHNICAL_DATA_KEYS}
    return {
        'id': f'exp{number}',
        'experimentNumber': f'Experiment {number}',
        'title': '',
        'displayOrder': number,
        'sections': sections,
    }


def init_state():
    # One piece of work per product, so switching product in the menu never mixes experiments up.
    if 'work' not in st.session_state:
        st.session_state.work = {}
    if 'typist_name' not in st.session_state:
        st.session_state.typist_name = ''
    if 'selected_experiment_index' not in st.session_state:
        st.session_state.selected_experiment_index = 0


def activate_product(defaults):
    product_id = defaults['productId']
    work = st.session_state.work.get(product_id)
    if work is None:
        work = {'manual': typed_manual(defaults), 'image_files': {}, 'image_metadata': {}, 'records': []}
        st.session_state.work[product_id] = work
    if st.session_state.get('active_product') != product_id:
        st.session_state.active_product = product_id
        st.session_state.selected_experiment_index = 0
    st.session_state.manual = work['manual']
    st.session_state.image_files = work['image_files']
    st.session_state.image_metadata = work['image_metadata']
    st.session_state.image_optimization_records = work['records']
    sync_manual_identity(defaults)


def sync_manual_identity(defaults):
    manual = st.session_state.manual
    manual['categoryName'] = defaults['categoryName']
    manual['productName'] = defaults['productName']
    manual['categoryId'] = defaults['categoryId']
    manual['productId'] = defaults['productId']
    manual['manualId'] = defaults['manualId']




def table_file_signature(uploaded_file):
    if uploaded_file is None:
        return ""
    return f"{uploaded_file.name}:{getattr(uploaded_file, 'size', 0)}"


def image_files_signature(uploaded_files):
    if not uploaded_files:
        return ""
    return "|".join(f"{uploaded.name}:{getattr(uploaded, 'size', 0)}" for uploaded in uploaded_files)


def indexed_image_filename(filename, index, total):
    if total <= 1:
        return filename
    return f"{index + 1:02d}_{filename}"


def block_image_files(block):
    image_files = block.get('imageFiles')
    if isinstance(image_files, list):
        normalized = []
        for item in image_files:
            if isinstance(item, str) and item:
                normalized.append(item)
            elif isinstance(item, dict) and item.get('imageFile'):
                normalized.append(item['imageFile'])
        if normalized:
            return normalized
    image_file = block.get('imageFile')
    return [image_file] if image_file else []


def set_block_image_files(block, image_items):
    block['imageFiles'] = image_items
    first = image_items[0] if image_items else ''
    block['imageFile'] = first.get('imageFile') if isinstance(first, dict) else first


def existing_image_by_sha(manual_id, sha256):
    for path, metadata in st.session_state.image_metadata.items():
        if metadata.get('sha256') == sha256 and path.startswith(f'images/{manual_id}/'):
            return path
    return None


def unique_relative_path(base_path):
    if base_path not in st.session_state.image_files:
        return base_path
    stem, dot, ext = base_path.rpartition('.')
    for index in range(2, 1000):
        candidate = f'{stem}_{index}.{ext}' if dot else f'{base_path}_{index}'
        if candidate not in st.session_state.image_files:
            return candidate
    raise RuntimeError(f'Could not create a unique image path for {base_path}')


def optimization_summary(records=None):
    summary = summarize_records(records if records is not None else st.session_state.image_optimization_records)
    st.write(
        f"Original: `{image_human_size(summary['originalTotalSize'])}` | "
        f"Optimized: `{image_human_size(summary['optimizedTotalSize'])}` | "
        f"Saved: `{image_human_size(summary['bytesSaved'])}` ({summary['percentSaved']:.1f}%)"
    )
    st.write(
        f"Converted: `{summary['imagesConverted']}` | "
        f"Left unchanged: `{summary['imagesLeftUnchanged']}` | "
        f"Duplicates: `{summary['duplicatesDetected']}`"
    )
    warnings = [record.get('warning') for record in summary['records'] if record.get('warning')]
    for warning in warnings:
        st.warning(warning)


def read_table_file(uploaded_file):
    data = io.BytesIO(uploaded_file.getvalue())
    extension = uploaded_file.name.rsplit('.', 1)[-1].lower() if '.' in uploaded_file.name else ''
    if extension == 'csv':
        return pd.read_csv(data, dtype=str, keep_default_na=False)
    return pd.read_excel(data, dtype=str, keep_default_na=False)


def clean_table_cell(value):
    return str(value or "").replace("\n", " ").replace("|", "\\|").strip()


def dataframe_to_table_text(dataframe):
    columns = [clean_table_cell(column) or f"Column {index + 1}" for index, column in enumerate(dataframe.columns)]
    rows = dataframe.fillna("").values.tolist()
    header = "| " + " | ".join(columns) + " |"
    separator = "| " + " | ".join(["---"] * len(columns)) + " |"
    body = ["| " + " | ".join(clean_table_cell(cell) for cell in row) + " |" for row in rows]
    return "\n".join([header, separator, *body])


def parse_bool(value):
    if isinstance(value, str):
        return value.strip().lower() in {'1', 'true', 'yes', 'on'}
    return bool(value)


def current_experiment():
    experiments = st.session_state.manual.get('experiments', [])
    if not experiments:
        return None
    index = min(st.session_state.selected_experiment_index, len(experiments) - 1)
    st.session_state.selected_experiment_index = index
    return experiments[index]


def add_experiment():
    experiments = st.session_state.manual.setdefault('experiments', [])
    experiments.append(make_experiment(len(experiments) + 1))
    st.session_state.selected_experiment_index = len(experiments) - 1


def delete_selected_experiment():
    experiments = st.session_state.manual.setdefault('experiments', [])
    if not experiments:
        return None
    index = min(st.session_state.selected_experiment_index, len(experiments) - 1)
    removed = experiments.pop(index)
    st.session_state.selected_experiment_index = min(index, max(0, len(experiments) - 1))
    return removed


def add_block_ui(experiment, section_key, blocks, technical=False):
    manual_id = st.session_state.manual.get('manualId', '')
    order = len(blocks) + 1
    cols = st.columns(4)
    if cols[0].button('Add Text Block', key=f'add_text_{manual_id}_{experiment["id"]}_{section_key}_{technical}'):
        blocks.append(make_block('text', section_key, order))
        st.rerun()
    if cols[1].button('Add Image Block', key=f'add_image_{manual_id}_{experiment["id"]}_{section_key}_{technical}'):
        blocks.append(make_block('image', section_key, order))
        st.rerun()
    if cols[2].button('Add Note Block', key=f'add_note_{manual_id}_{experiment["id"]}_{section_key}_{technical}'):
        blocks.append(make_block('note', section_key, order))
        st.rerun()
    if cols[3].button('Add Table Block', key=f'add_table_{manual_id}_{experiment["id"]}_{section_key}_{technical}'):
        blocks.append(make_block('table', section_key, order))
        st.rerun()

    for index, block in enumerate(list(blocks)):
        block.setdefault('order', index + 1)
        block.setdefault('id', f'{section_key}_{index + 1:03d}')
        if '_key' not in block:
            block['_key'] = uuid.uuid4().hex[:10]
        bk = block['_key']
        with st.container(border=True):
            title_cols = st.columns([3, 1])
            title_cols[0].markdown(f'**{block["type"].title()} Block {index + 1}**  `{block["id"]}`')
            if title_cols[1].button('Delete', key=f'delete_{bk}'):
                blocks.pop(index)
                st.rerun()

            if block['type'] in ('text', 'note'):
                label = 'Note text' if block['type'] == 'note' else 'Text'
                block['text'] = st.text_area(label, value=block.get('text', ''), key=f'text_{bk}', height=160)
            elif block['type'] == 'table':
                table_key = f'table_{bk}'
                upload_key = f'upload_table_{bk}'
                upload_state_key = f'{upload_key}_loaded'
                if table_key not in st.session_state:
                    st.session_state[table_key] = block.get('tableData', '')
                uploaded_table = st.file_uploader('Upload CSV or Excel table', type=['csv', 'xlsx', 'xlsm', 'xls'], key=upload_key)
                if uploaded_table is not None:
                    try:
                        uploaded_dataframe = read_table_file(uploaded_table)
                    except Exception as exc:
                        st.error(f'Could not read table file: {exc}')
                    else:
                        signature = table_file_signature(uploaded_table)
                        if uploaded_dataframe.empty and len(uploaded_dataframe.columns) == 0:
                            st.error('Table file is empty.')
                        elif st.session_state.get(upload_state_key) != signature:
                            imported_table = dataframe_to_table_text(uploaded_dataframe)
                            block['tableData'] = imported_table
                            st.session_state[table_key] = imported_table
                            st.session_state[upload_state_key] = signature
                            st.success(f'Imported {len(uploaded_dataframe)} rows into the table block.')
                            st.rerun()
                        else:
                            block['tableData'] = st.session_state.get(table_key, block.get('tableData', ''))
                        st.dataframe(uploaded_dataframe, use_container_width=True, hide_index=True)
                block['tableData'] = st.text_area('Table data', key=table_key, height=160)
            elif block['type'] == 'image':
                upload_key = f'image_{bk}'
                upload_state_key = f'{upload_key}_loaded'
                uploaded_files = st.file_uploader(
                    'Upload images',
                    type=['png', 'jpg', 'jpeg', 'webp'],
                    accept_multiple_files=True,
                    key=upload_key,
                )
                default_profile = profile_for_context(section_key, technical)
                profile = st.selectbox(
                    'Advanced image type',
                    list(PROFILES.keys()),
                    index=list(PROFILES.keys()).index(default_profile),
                    key=f'profile_{bk}',
                )
                if uploaded_files:
                    invalid_files = [uploaded.name for uploaded in uploaded_files if not extension_allowed(uploaded.name)]
                    if invalid_files:
                        st.error('Only png, jpg, jpeg, and webp images are allowed.')
                    else:
                        signature = image_files_signature(uploaded_files) + f'|{profile}'
                        if st.session_state.get(upload_state_key) != signature:
                            for old_image_file in block_image_files(block):
                                st.session_state.image_files.pop(old_image_file, None)
                                st.session_state.image_metadata.pop(old_image_file, None)
                            image_items = []
                            records = []
                            total_files = len(uploaded_files)
                            for upload_index, uploaded in enumerate(uploaded_files):
                                original_name = indexed_image_filename(uploaded.name, upload_index, total_files)
                                try:
                                    optimized = optimize_image_bytes(uploaded.getvalue(), original_name, profile)
                                except Exception as exc:
                                    st.error(f'Could not optimize {uploaded.name}: {exc}')
                                    continue
                                duplicate_path = existing_image_by_sha(manual_id, optimized['sha256'])
                                if duplicate_path:
                                    relative_path = duplicate_path
                                    optimized['duplicateOf'] = duplicate_path
                                else:
                                    relative_path = unique_relative_path(image_path(manual_id, experiment['id'], section_key, optimized['filename'], technical=technical))
                                    st.session_state.image_files[relative_path] = optimized['bytes']
                                metadata = image_metadata(relative_path, optimized)
                                st.session_state.image_metadata[relative_path] = metadata
                                image_items.append(metadata)
                                record = {key: value for key, value in optimized.items() if key != 'bytes'}
                                record['imageFile'] = relative_path
                                records.append(record)
                                st.session_state.image_optimization_records.append(record)
                            set_block_image_files(block, image_items)
                            st.session_state[upload_state_key] = signature
                            st.success(f'Added {len(image_items)} optimized image(s) to this image block.')
                            optimization_summary(records)
                            st.rerun()

                block['caption'] = st.text_input('Optional caption for all images', value=block.get('caption', ''), key=f'caption_{bk}')
                image_files = block_image_files(block)
                if image_files:
                    st.caption(f'{len(image_files)} image(s) in this block')
                    for image_file in image_files:
                        image_bytes = st.session_state.image_files.get(image_file)
                        st.caption(image_file)
                        if image_bytes:
                            st.image(image_bytes, caption=block.get('caption') or None, use_container_width=True)
                        else:
                            st.warning('This image path is in JSON, but the image bytes are not loaded in the current Streamlit session.')


def section_editor(experiment, section_key, label, technical=False):
    st.subheader(label)
    if technical:
        blocks = experiment['sections']['technicalData'].setdefault(section_key, [])
    else:
        blocks = experiment['sections'].setdefault(section_key, [])
    add_block_ui(experiment, section_key, blocks, technical=technical)


def sidebar():
    st.sidebar.caption('New here? Open **How to use this page** on the right.')
    st.sidebar.header('1. Your name')
    st.session_state.typist_name = st.sidebar.text_input('Typist name', value=st.session_state.typist_name, placeholder='e.g. Priya')

    st.sidebar.header('2. Product')
    selected_category = st.sidebar.selectbox('Category', get_category_names())
    selected_product = st.sidebar.selectbox('Product', get_products(selected_category))
    defaults = get_product_defaults(selected_category, selected_product)
    activate_product(defaults)
    st.sidebar.caption(f"Product ID: `{defaults['productId']}`")

    started = [pid for pid, work in st.session_state.work.items() if work['manual'].get('experiments')]
    if len(started) > 1:
        st.sidebar.info('You have work open for: ' + ', '.join(started) + '. Download a pack for each one.')

    st.sidebar.divider()
    st.sidebar.header('Continue a saved pack')
    st.sidebar.caption('Opens a pack you downloaded before, so you can add more or fix it.')
    uploaded = st.sidebar.file_uploader('Pack ZIP file', type=['zip'], key='continue_pack')
    if uploaded is not None and st.sidebar.button('Open this pack'):
        try:
            payload, images = read_pack(uploaded.getvalue())
        except ValueError as exc:
            st.sidebar.error(str(exc))
            return
        product_id = payload.get('productId', '')
        manual = typed_manual({key: payload.get(key, '') for key in ('manualId', 'productId', 'categoryId', 'productName', 'categoryName')})
        remapped = manual_from_pack(manual, payload, images)
        st.session_state.work[product_id] = {'manual': manual, 'image_files': remapped, 'image_metadata': {}, 'records': []}
        if payload.get('typist') and not st.session_state.typist_name:
            st.session_state.typist_name = payload['typist']
        st.sidebar.success(f"Opened {len(manual['experiments'])} experiment(s) for {payload.get('productName')}. "
                           'Pick that product above to see them.')


def reference_pdf_panel():
    manual = st.session_state.manual
    with st.expander('Manual PDF to type from (only for looking at; it is not put in the pack)', expanded=False):
        records = scan_manual_library(DEFAULT_MANUAL_LIBRARY_PATH)
        source_bytes = None
        if records:
            candidates = candidate_manuals(records, manual)
            options = candidates or records
            selected = st.selectbox('Manual PDF', options, format_func=lambda r: r['relativePath'], key=f"refpdf_{manual['productId']}")
            if selected:
                manual['referencePdf'] = selected['relativePath']
                with open(selected['path'], 'rb') as source:
                    source_bytes = source.read()
        else:
            uploaded = st.file_uploader('Upload the manual PDF', type=['pdf'], key=f"refpdf_up_{manual['productId']}")
            if uploaded is not None:
                source_bytes = uploaded.getvalue()
                manual['referencePdf'] = uploaded.name
        if not source_bytes:
            return
        total = validate_pdf(source_bytes).page_count or 1
        page = st.number_input('Page', min_value=1, max_value=total, value=1, step=1, key=f"refpage_{manual['productId']}")
        st.image(render_page_thumbnail(source_bytes, int(page), width=1100), caption=f'Page {page} of {total}', use_container_width=True)
        st.caption('To add a figure: cut it out of the page with a screenshot tool (only the figure, no page '
                   'number or logo), save it, and upload it in an Image block.')


def experiments_panel():
    manual = st.session_state.manual
    experiments = manual.setdefault('experiments', [])
    st.header('3. Experiments you are typing')
    st.caption('Add only the experiments you are typing now (for example 2, 3 or 4). Use the number the '
               'experiment has in the manual.')
    cols = st.columns([1, 1, 2])
    used = {exp.get('displayOrder') for exp in experiments}
    next_free = next(n for n in range(1, 200) if n not in used)
    number = cols[0].number_input('Experiment number in the manual', min_value=1, max_value=199, value=next_free, step=1)
    if cols[1].button('Add experiment', use_container_width=True):
        if int(number) in used:
            st.error(f'Experiment {int(number)} is already in your list.')
        else:
            experiments.append(typed_experiment(int(number)))
            experiments.sort(key=lambda exp: int(exp.get('displayOrder') or 0))
            st.session_state.selected_experiment_index = next(i for i, exp in enumerate(experiments) if exp['displayOrder'] == int(number))
            st.rerun()

    in_app = app_experiments(manual['productId'])
    if in_app:
        st.markdown('**Or fix an experiment that is already in the app**')
        st.caption('Loads the text, tables and pictures the app has now. Correct only what is wrong, '
                   'then download the pack as usual.')
        fix_cols = st.columns([3, 1])
        options = {f"{e['experimentNumber']} - {e['title']}": e for e in in_app}
        chosen_label = fix_cols[0].selectbox('Experiment in the app', list(options), key=f"fixpick_{manual['productId']}")
        if fix_cols[1].button('Load for fixing', use_container_width=True):
            chosen = options[chosen_label]
            if any(exp['id'] == chosen['id'] for exp in experiments):
                st.error(f"{chosen['experimentNumber']} is already in your list. Remove it first to load the app's version.")
            else:
                experiment, images = app_experiment_for_editing(manual['productId'], chosen['id'])
                experiments.append(experiment)
                experiments.sort(key=lambda exp: int(exp.get('displayOrder') or 0))
                st.session_state.image_files.update(images)
                st.session_state.selected_experiment_index = next(i for i, exp in enumerate(experiments) if exp['id'] == chosen['id'])
                st.rerun()
    elif manual.get('productId'):
        st.caption('This product has no experiments in the app yet, so there is nothing to fix; type new ones above.')

    if not experiments:
        st.info('Add the first experiment you are going to type, or load one from the app to fix it.')
        return None

    labels = [f"{exp.get('experimentNumber')} - {exp.get('title') or 'no title yet'}" + (' (fixing the app version)' if exp.get('fixOfAppVersion') else '') for exp in experiments]
    index = min(st.session_state.selected_experiment_index, len(labels) - 1)
    index = cols[2].selectbox('Open experiment', range(len(labels)), format_func=lambda i: labels[i], index=index)
    st.session_state.selected_experiment_index = index
    experiment = experiments[index]

    title_cols = st.columns([3, 1])
    experiment['title'] = title_cols[0].text_input('Experiment title (as in the manual)', value=experiment.get('title', ''), key=f"title_{manual['productId']}_{experiment['id']}")
    if title_cols[1].button(f"Remove {experiment['experimentNumber']}", type='secondary', use_container_width=True):
        removed = experiments.pop(index)
        for image_file in [f for f in list(st.session_state.image_files) if f'/{removed["id"]}/' in f]:
            st.session_state.image_files.pop(image_file, None)
        st.session_state.selected_experiment_index = 0
        st.rerun()
    return experiment


def typed_section_editor(experiment):
    sections = experiment.setdefault('sections', {})
    labels = [SECTION_LABELS[key] for key in APP_SECTION_ORDER] + ['Technical Data']
    tabs = st.tabs(labels)
    for tab, key in zip(tabs, APP_SECTION_ORDER):
        with tab:
            blocks = sections.get(key)
            if not isinstance(blocks, list):
                blocks = sections[key] = []
            add_block_ui(experiment, key, blocks)
    with tabs[-1]:
        technical = sections.setdefault('technicalData', {})
        tech_tabs = st.tabs([TECHNICAL_DATA_LABELS[key] for key in TECHNICAL_DATA_KEYS])
        for tab, key in zip(tech_tabs, TECHNICAL_DATA_KEYS):
            with tab:
                blocks = technical.get(key)
                if not isinstance(blocks, list):
                    blocks = technical[key] = []
                add_block_ui(experiment, key, blocks, technical=True)


def pack_panel():
    manual = st.session_state.manual
    experiments = manual.get('experiments', [])
    st.header('4. Download pack for Claude')
    st.caption('The pack is one file with the experiments you tick and their pictures. Send the file to '
               'Dhananjay / Claude; Claude adds it to the app. Download often: if this page is refreshed, '
               'work that is not in a pack is lost.')
    if not experiments:
        st.info('Add an experiment first.')
        return
    chosen = []
    for experiment in experiments:
        status = 'has content' if experiment_has_content(experiment) else 'empty'
        label = f"{experiment['experimentNumber']} - {experiment.get('title') or 'no title yet'} ({status})"
        if st.checkbox(label, value=True, key=f"pick_{manual['productId']}_{experiment['id']}"):
            chosen.append(experiment['id'])
    note = st.text_area('Note for Claude (optional)', placeholder='e.g. Figure 3 in Experiment 2 is unclear in the PDF', key=f"note_{manual['productId']}")
    filename, data, problems = build_pack(manual, st.session_state.image_files, st.session_state.typist_name, note, chosen)
    if problems:
        st.warning('Fix these first:')
        for problem in problems:
            st.write(f'- {problem}')
    st.download_button('Download pack', data=data, file_name=filename, mime='application/zip',
                       type='primary', disabled=bool(problems))
    if not problems:
        st.caption(f'File name: {filename}  ({human_size(len(data))})')


HOW_TO_USE = """
**What this page is for:** you type out experiments from a product manual. When you finish a few, you
download one file (a *pack*) and send it to Dhananjay. Your typing is then added to the Akademika app.

#### Step by step
1. **Your name**: type it in the left menu.
2. **Product**: pick the Category, then the Product whose manual you are typing.
3. **Open the manual**: click *Manual PDF to type from* and change the **Page** number to move through it.
4. **Add an experiment**: put in the experiment's number **as it is in the manual** (e.g. 3) and click
   **Add experiment**. Add only the ones you are doing now, for example 2, 3 or 4 of them.
5. **Title**: type the experiment title exactly as in the manual.
6. **Fill the sections**: the tabs (Equipments, Objective, Theory, Functional Block, Procedure, Observation,
   Result, Conclusion, Technical Data) are what students see in the app. In each tab add blocks:
   - **Text block**: normal text. Copy it from the PDF, then check it. For a list, put each point on its own
     line starting with `- ` or `1.` `2.`
   - **Table block**: upload a CSV/Excel file **or** type it like this, one row per line:
     `| Vin | Vout |` then `| --- | --- |` then `| 1 | -2 |`
   - **Image block**: one figure (circuit, block diagram, graph or photo). Cut **only the figure** out of the
     page with a screenshot tool: no page number, header or logo, and not the whole page. Add the figure
     name (e.g. FIG 2.1) as the caption.
   - **Note block**: "Note:", "Caution:" or "Precaution:" boxes from the manual.

   Keep the same order as the manual. Leave a tab empty if the manual has nothing for it. **Delete**
   removes a block you don't want.

   **Fixing a mistake that is already in the app?** Instead of step 4, pick the experiment under **Or fix an
   experiment that is already in the app** and click **Load for fixing**. Everything the app shows comes in.
   Correct only what is wrong (text, a table, a wrong or blurry picture), then go on to step 7.
7. **Download pack**: at the bottom, tick the experiments to send and click **Download pack**. If a list of
   things to fix appears, fix them first; the button works after that.
8. **Send** the downloaded `.zip` file to Dhananjay as it is. Don't open it or rename it.

#### Important
- **Download often.** If this page is refreshed or closed, anything not downloaded is lost.
- **To continue later:** in the left menu use **Continue a saved pack**, upload your last pack, click
  **Open this pack**, then pick the same product again. Add more and download a new pack.
- **One product per pack.** If you type for two products, download one pack for each.
- **Sending an experiment again** (to fix it) replaces the earlier copy, so always send the full experiment.
- Check special characters: Ω, µ, °, ±, ×, and powers such as 10³.
"""


def how_to_use_panel():
    first_visit = not any(work['manual'].get('experiments') for work in st.session_state.work.values())
    with st.expander('📖 How to use this page (read this first)', expanded=first_visit):
        st.markdown(HOW_TO_USE)


def main():
    init_state()
    sidebar()
    manual = st.session_state.manual
    st.title('Akademika Experiment Filler')
    st.write(f"**{manual.get('productName')}**  ·  {manual.get('categoryName')}")
    how_to_use_panel()
    reference_pdf_panel()
    experiment = experiments_panel()
    if experiment is not None:
        st.subheader(f"Typing: {experiment['experimentNumber']} - {experiment.get('title') or 'no title yet'}")
        st.caption('Copy the text from the manual into Text blocks, tables into Table blocks, and each figure '
                   'as its own picture in an Image block. Leave sections empty when the manual has nothing for them.')
        typed_section_editor(experiment)
    st.divider()
    pack_panel()


if __name__ == '__main__':
    main()
