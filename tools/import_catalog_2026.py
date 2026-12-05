"""Import the 2026-2027 product catalog into the Akademika Learning App.

For every product below this script:
  * renders each page of its catalog PDF to src/content/catalogs/<id>/pages/page_NNN.webp
    (same renderer and quality profile as the Streamlit catalog builder),
  * writes src/content/catalogs/<id>/catalogContent.json,
  * converts the product photo to assets/products/<id>.webp,
and finally rewrites src/content/catalogIndex.json and src/data/productImages.generated.js.

Run from the app root:
  python Akademika-json-creater/tools/import_catalog_2026.py "<path to 'Catalog Separate pdf's (2026-2027)'>"

Product IDs of products that already existed are kept (even when the model name changed),
so saved workbooks and manuals stay linked.
"""
import io
import json
import shutil
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from image_optimizer import render_pdf_page  # noqa: E402
import fitz  # noqa: E402

# (categoryId, categoryName) in display order
CATEGORIES = [
    ('analog-communication', 'Analog Communication'),
    ('ai-machine-learning', 'Artificial Intelligence'),
    ('basic-electronics', 'Basic Electronics'),
    ('computer-networks', 'Computer Networks'),
    ('controls-instrumentation', 'Controls and Instrumentation'),
    ('digital-communication', 'Digital Communication'),
    ('embedded-system', 'Embedded System'),
    ('fiber-optics', 'Fiber Optics'),
    ('iot-laboratory', 'Internet of Things'),
    ('quantum-physics', 'Quantum Physics'),
    ('rf-microwave-antenna', 'RF / Microwave / Antenna / Radar'),
    ('sdr-mobile-telephony', 'SDR and Mobile Telephony'),
    ('test-measuring-instruments', 'Test and Measuring Instruments'),
    ('vlsi', 'VLSI'),
    ('workbench', 'Workbench'),
]

AC, AI, BE, CN, CI, DC, ES, FO, IOT, QP, RF, SDR, TM, VL, WB = (
    'Analog Communication', 'Artificial Intelligence', 'Basic Electronics', 'Computer Netwroks',
    'Controls & Instrumentation', 'Digital Communication', 'Embedded System', 'Fiber Optics',
    'Internet of things', 'Quantum Physics', 'RF_MICROWAVE_ANTENNA_RADAR', 'SDR & Mobile Telephony',
    'Test & Measuring Instruments', 'VLSI', 'Workbench')

# id, categoryId, display name, catalog pdf (relative to source root), product photo or None, has experiments
PRODUCTS = [
    ('acs', 'analog-communication', 'ACS: Analog Communication Training System', f'{AC}/ACS .pdf', f'{AC}/Product Image/ACS.jpg', True),
    ('acl-am', 'analog-communication', 'ACL-AM: Amplitude Modulation Transmitter', f'{AC}/ACL_AM.pdf', f'{AC}/Product Image/ACL-AM.jpg', True),
    ('acl-ad', 'analog-communication', 'ACL-AD: Amplitude Demodulation Receiver', f'{AC}/ACL_AD.pdf', f'{AC}/Product Image/ACL-AD.jpg', True),
    ('acl-am-fm', 'analog-communication', 'ACL-AM-FM: AM - FM Radio Receiver Kit', f'{AC}/ACL_AM_FM.pdf', f'{AC}/Product Image/ACL-AM-FM.jpg', True),
    ('acl-fm', 'analog-communication', 'ACL-FM: Frequency Modulation Transmitter', f'{AC}/ACL_FM.pdf', f'{AC}/Product Image/ACL-FM.jpg', True),
    ('acl-fd', 'analog-communication', 'ACL-FD: Frequency Demodulation Receiver', f'{AC}/ACL_FD.pdf', f'{AC}/Product Image/ACL-FD.jpg', True),
    ('acl-np', 'analog-communication', 'ACL-NP: Noise Power Spectral Density Measurement Kit', f'{AC}/ACL_NP.pdf', f'{AC}/Product Image/ACL-NP.jpg', True),
    ('acl-fdm', 'analog-communication', 'ACL-FDM: Frequency Division Multiplexing Trainer Kit', f'{AC}/ACL_FDM.pdf', f'{AC}/Product Image/ACL-FDM.jpg', True),
    ('acl-fil', 'analog-communication', 'ACL-FIL: Filter / Noise and Audio Amplifier', f'{AC}/ACL_FIL.pdf', f'{AC}/Product Image/ACL-FIL.jpg', True),
    ('acl-fs', 'analog-communication', 'ACL-FS: Fourier Synthesis Kit', f'{AC}/ACL_FS.pdf', f'{AC}/Product Image/ACL-FS.jpg', True),

    ('ai-orin-nano', 'ai-machine-learning', 'AI-ORIN-NANO: Jetson Orin Nano Developer Kit', f'{AI}/AI-ORIN-NANO.pdf', f'{AI}/product Image/Arin Nano.jpg', True),
    ('ai-sensor', 'ai-machine-learning', 'AI-SENSOR: AI Sensor Kit', f'{AI}/AI-SENSOR.pdf', f'{AI}/product Image/AI-SENSOR.jpg', True),

    ('bel-cot', 'basic-electronics', 'BEL-COT: Discrete Component Trainer Kit', f'{BE}/BEL_COT.pdf', f'{BE}/Product images/BEL-COT.jpg', True),
    ('bel-tat', 'basic-electronics', 'BEL-TAT: Transistor Application Trainer Kit', f'{BE}/BEL_TAT.pdf', f'{BE}/Product images/BEL-TAT.jpg', True),
    ('bel-opt', 'basic-electronics', 'BEL-OPT: Op-Amp Trainer Kit', f'{BE}/BEL_OPT.pdf', f'{BE}/Product images/BEL-OPT.jpg', True),
    ('bel-nbt', 'basic-electronics', 'BEL-NBT: Networks And Bridges Trainer Kit', f'{BE}/BEL_NBT.pdf', f'{BE}/Product images/BEL-NBT.jpg', True),
    ('bel-ada', 'basic-electronics', 'BEL-ADA: Analog To Digital And Digital To Analog Converter Trainer', f'{BE}/BEL_ADA.pdf', f'{BE}/Product images/BEL-ADA.jpg', True),
    ('bel-lit', 'basic-electronics', 'BEL-LIT: Linear IC Trainer Kit', f'{BE}/BEL_LIT.pdf', f'{BE}/Product images/BEL-LIT.jpg', True),
    ('bel-dit', 'basic-electronics', 'BEL-DIT: Digital IC Trainer Kit', f'{BE}/BEL_DIT.pdf', f'{BE}/Product images/BEL-DIT.jpg', True),
    ('basic_electronics', 'basic-electronics', 'BEL-ADT: Analog And Digital Trainer Kit', f'{BE}/BEL_ADT.pdf', f'{BE}/Product images/BEL-ADT.jpg', True),
    ('bel-pet', 'basic-electronics', 'BEL-PET: Power Electronics Trainer Kit', f'{BE}/BEL_PET.pdf', f'{BE}/Product images/BEL-PET.jpg', True),
    ('dso-tc3', 'basic-electronics', 'DSO-TC3: MINI Type 3 In 1 Pocket Oscilloscope', f'{BE}/DSO-TC3.pdf', f'{BE}/Product images/DSO-TC3.jpg', False),

    ('nl-lts', 'computer-networks', 'NL-LTS: Local Area Network Trainer Kit', f'{CN}/NL-LTS .pdf', f'{CN}/Product Image/NL-LTS.jpg', True),

    ('cl-plc', 'controls-instrumentation', 'CL-PLC: Programmable Logic Controller Trainer Kit', f'{CI}/CL_PLC.pdf', f'{CI}/Product Items/CL_PLC.jpg', True),
    ('pcb-b', 'controls-instrumentation', 'PCB-B: Basic PCB Manufacturing Lab Setup', f'{CI}/PCB_B.pdf', f'{CI}/Product Items/PCB-B.jpg', False),

    ('dcs-a', 'digital-communication', 'DCS-A: Advanced Digital Communication Training System', f'{DC}/DCS_A.pdf', f'{DC}/product image/DCS-A.jpg', True),
    ('dcs-b', 'digital-communication', 'DCS-B: Basic Digital Communication Training System', f'{DC}/DCS_B.pdf', f'{DC}/product image/DCS-B .jpg', True),

    ('embedded_trainer', 'embedded-system', 'PL-ARM: LPC2478 ARM 7 Trainer Kit', f'{ES}/PL-ARM .pdf', f'{ES}/Product image/PL-ARM.jpg', True),
    ('pl-dsp', 'embedded-system', 'PL-DSP: TMS320C6745-Based DSP Trainer Kit', f'{ES}/PL-DSP.pdf', f'{ES}/Product image/PL-DSP.jpg', True),
    ('pl-stm', 'embedded-system', 'PL-STM: STM32 Series Cortex-M7 Based Embedded Development Kit', f'{ES}/PL-STM.pdf', f'{ES}/Product image/PL-STM.jpg', True),
    ('pl-universal', 'embedded-system', 'PL-UNIVERSAL: Universal Embedded Trainer Kit (Arduino, Raspberry Pi, ESP32, STM32, MSP)', f'{ES}/PL-UNIVERSAL .pdf', f'{ES}/Product image/PL-UNIVERSAL.jpg', True),

    ('fol-physics', 'fiber-optics', 'FOL-PHYSICS: Physics of Fiber Optic Lab', f'{FO}/FOL-PHYSICS.pdf', f'{FO}/Product Image/FOL-PHYSICS.jpg', True),
    ('fol-b-p', 'fiber-optics', 'FOL-B-P: Fiber Optic Communication Trainer', f'{FO}/FOL-B-P.pdf', f'{FO}/Product Image/FOL-B-P.jpg', True),
    ('fol-a-f', 'fiber-optics', 'FOL-A-P: Advanced Fiber Optic Communication Trainer Kit', f'{FO}/FOL-A-P.pdf', f'{FO}/Product Image/FOL-A-P.jpg', True),
    ('fol-m-gp', 'fiber-optics', 'FOL-M-GP: Fiber Optic Trainer Kit for Glass and Plastic Fiber', f'{FO}/FOL-M-GP.pdf', f'{FO}/Product Image/FOL-M-GP.jpg', True),
    ('fol-mi', 'fiber-optics', 'FOL-MI: Michelson Interferometer Experimental Setup', f'{FO}/FOL - MI .pdf', f'{FO}/Product Image/FOL-MI.jpg', True),
    ('fol-mzm', 'fiber-optics', 'FOL-MZ: Mach-Zehnder Interferometer Experimental Setup', f'{FO}/FOL-MZ.pdf', f'{FO}/Product Image/FOL-MZ.jpg', True),
    ('fol-wave', 'fiber-optics', 'FOL-WAVE: Construction and Study of Mode Properties of Planar Waveguide', f'{FO}/FOL-WAVE.pdf', f'{FO}/Product Image/wave.jpg', True),
    ('fol-dual', 'fiber-optics', 'FOL-DUAL: Dual-Wavelength Fiber Optics Laser Source and Detector Module', f'{FO}/FOL-DUAL.pdf', f'{FO}/Product Image/FOL-DUAL.jpg', True),
    ('fol-passive', 'fiber-optics', 'FOL-PASSIVE: Fiber Optic Passive Component Module', f'{FO}/FOL-PASSIVE.pdf', f'{FO}/Product Image/FOL-PASSIVE.jpg', True),
    ('fol-fiber', 'fiber-optics', 'FOL-FIBER / FOL-CD: Fiber Optic Cable Module and Chromatic Dispersion Module', f'{FO}/FOL -FIBER -CD.pdf', f'{FO}/Product Image/FOL-FIBER.jpg', True),
    ('fol-cwdm', 'fiber-optics', 'FOL-CWDM: Coarse WDM and Bragg Grating Module', f'{FO}/FOL-CWDM .pdf', f'{FO}/Product Image/FOL-CWDM.jpg', True),
    ('fol-edfa', 'fiber-optics', 'FOL-EDFA: Erbium-Doped Fiber Amplifier Module', f'{FO}/FOL-EDFA .pdf', f'{FO}/Product Image/FOL-EDFA.jpg', True),
    ('fol-event', 'fiber-optics', 'FOL-EVENT: Fiber Optic Event Module', f'{FO}/FOL-EVENT.pdf', f'{FO}/Product Image/FOL-EVENT.jpg', True),
    ('fol-otdr', 'fiber-optics', 'FOL-OTDR: Optical Time Domain Reflectometer', f'{FO}/FOL-OTDR.pdf', f'{FO}/Product Image/FOL-OTDR.jpg', False),
    ('fol-osa', 'fiber-optics', 'FOL-OSA: Optical Spectrum Analyser', f'{FO}/FOL-OSA .pdf', f'{FO}/Product Image/FOL-OSA.jpg', False),
    ('fol-csk', 'fiber-optics', 'FOL-CSK: Fusion Splicing Machine with Connectorization Tool Kit', f'{FO}/FOL-CSK.pdf', f'{FO}/Product Image/FOL-CSK.jpg', False),
    ('al-dl-series', 'fiber-optics', 'AL & DL Series: Fiber Optic Links', f'{FO}/AL & DL SERIES.pdf', f'{FO}/Product Image/AL and DL Series - Fiber Optics Links.jpg', True),
    ('al-dl-fol-apd', 'fiber-optics', 'AL-DL / FOL-APD: Analog/Digital Link for Plastic Fiber and Avalanche Photodiode Detector Module', f'{FO}/AL-DL and FOL-APD_FINAL.pdf', f'{FO}/Product Image/AL-DL.jpg', True),

    ('iot-laboratory', 'iot-laboratory', 'WL-WSN: Wireless Sensor and IoT Network Laboratory', f'{IOT}/WL-WSN .pdf', f'{IOT}/Product Items/WL-WSN.jpg', True),
    ('wl-iot', 'iot-laboratory', 'WL-IOT: Universal IoT Training System', f'{IOT}/WL-IoT.pdf', f'{IOT}/Product Items/IoT-UNIVERSAL.jpg', True),

    ('qp-crypto', 'quantum-physics', 'QP-CRYPTO: Quantum Cryptography Analogy Demonstration Kit', f'{QP}/QP-CRYPTO.pdf', None, True),
    ('qp-diffraction', 'quantum-physics', 'QP-DIFFRACTION: Detector Based Apparatus for Diffraction Experiments', f'{QP}/QP-DIFFRACTION.pdf', None, True),
    ('qp-eiv', 'quantum-physics', 'QP-EIV: Quantum Efficiency and IV Measurement System', f'{QP}/QP-EIV.pdf', None, True),
    ('qp-esr', 'quantum-physics', 'QP-ESR: Quantum Efficiency and Spectral Response Measurement System', f'{QP}/QP-ESR.pdf', None, True),
    ('qp-mi', 'quantum-physics', 'QP-MI: Michelson Interferometer Experimental Setup', f'{QP}/QP-MI.pdf', None, True),
    ('qp-mz', 'quantum-physics', 'QP-MZ: Mach-Zehnder Interferometer Experimental Setup', f'{QP}/QP-MZ.pdf', None, True),
    ('qp-pw', 'quantum-physics', 'QP-PW: Apparatus for the Study of Polarisation by Waveplates', f'{QP}/QP-PW.pdf', None, True),
    ('qp-solar', 'quantum-physics', 'QP-SOLAR: Solar Cell / Photo Detector Characterisation System', f'{QP}/QP-SOLAR.pdf', None, True),
    ('qp-srm', 'quantum-physics', 'QP-SRM: Spectral Response Measurement Apparatus', f'{QP}/QP-SRM.pdf', None, True),
    ('qp-zeeman', 'quantum-physics', 'QP-ZEEMAN: Zeeman Effect Apparatus', f'{QP}/QP-ZEEMAN.pdf', None, True),

    ('antenna_trainer', 'rf-microwave-antenna', 'RFL-AMS-A: 4GHz Motorised Antenna Training System', f'{RF}/RFL-AMS-A .pdf', f'{RF}/Product Image/RFL-AMS-A.jpg', True),
    ('rfl-drt', 'rf-microwave-antenna', 'RFL-DRT: 24GHz FSK Doppler Radar Training System', f'{RF}/RFL-DRT.pdf', f'{RF}/Product Image/RFL-DRT.jpg', True),
    ('rfl-mct-a-3g', 'rf-microwave-antenna', 'RFL-MCT: 3GHz Microstrip Component Training System', f'{RF}/RFL-MCT .pdf', f'{RF}/Product Image/RFL-MCT.jpg', True),
    ('rfl-mmtlt', 'rf-microwave-antenna', 'RFL-MMTLT: Motorised Transmission Line Training System', f'{RF}/RFL-MMTLT.pdf', f'{RF}/Product Image/RFL-MMTLT.jpg', True),
    ('rf_trainer', 'rf-microwave-antenna', 'RFL-RFT: RF Circuit Trainer System', f'{RF}/RFL-RFT.pdf', f'{RF}/Product Image/RFL-RFT .jpg', True),
    ('sa3600tg', 'rf-microwave-antenna', 'SA3600TG: 3GHz Spectrum Analyser with Tracking Generator', f'{RF}/SA3600TG .pdf', f'{RF}/Product Image/SA3600TG.jpg', False),
    ('vna-libre', 'rf-microwave-antenna', 'VNA-LIBRE: 6GHz PC Based Vector Network Analyser', f'{RF}/VNA-LIBRE.pdf', f'{RF}/Product Image/VNA-LIBRE.jpg', False),

    ('sdr-b', 'sdr-mobile-telephony', 'SDR-B: Software Defined Radio', f'{SDR}/SDR_B .pdf', f'{SDR}/Product Image/SDR-B.jpg', True),
    ('sdr-mimo', 'sdr-mobile-telephony', 'SDR-MIMO: 2x2 MIMO Software Defined Radio', f'{SDR}/SDR_MIMO.pdf', f'{SDR}/Product Image/SDR-MIMO.jpg', True),

    ('tm-1014d', 'test-measuring-instruments', '1014D: 100MHz Bench-top 2 In 1 Oscilloscope', f'{TM}/1014D.pdf', f'{TM}/Test & Measurement Product Item/1014D.jpg', False),
    ('dst-210', 'test-measuring-instruments', 'DST-210: 3 In 1 Multifunction Multimeter Oscilloscope', f'{TM}/DST-210.pdf', f'{TM}/Test & Measurement Product Item/DST-210.jpg', False),
    ('ips3608', 'test-measuring-instruments', 'IPS3608: DC Intelligent Power Supply', f'{TM}/IPS3608.pdf', f'{TM}/Test & Measurement Product Item/ips3608.jpg', False),
    ('tsg6020', 'test-measuring-instruments', 'TSG6020: 60MHz 2CH Function Signal Generator', f'{TM}/TSG6020.pdf', f'{TM}/Test & Measurement Product Item/TSG6020.jpg', False),

    ('vl-cpld-basic', 'vlsi', 'VL-CPLD: CPLD Trainer Kit', f'{VL}/CPLD.pdf', f'{VL}/Product Images/CPLD.jpg', True),
    ('vl-kria', 'vlsi', 'VL-KRIA: Zynq UltraScale+ MPSoC Based Vision AI Starter Kit', f'{VL}/VL-KRIA.pdf', f'{VL}/Product Images/VL-KRIA.jpg', True),
    ('spartan-7-platform', 'vlsi', 'VL-SPARTAN7: Spartan-7 SoM with Basic Carrier Board', f'{VL}/VL-SPARTAN7 .pdf', f'{VL}/Product Images/VL-SPARTAN.jpg', True),
    ('vl-zynq', 'vlsi', 'VL-ZYNQ: Zynq 7000 Series SoM with Advanced Carrier Board', f'{VL}/VL-ZYNQ.pdf', f'{VL}/Product Images/VL-ZYNQ.jpg', True),
    ('vl-zynq-ultra', 'vlsi', 'VL-ZYNQ-ULTRA: Zynq UltraScale+ MPSoC with Carrier Development Board', f'{VL}/VL-ZYNQ-ULTRA .pdf', f'{VL}/Product Images/VL-ZYNQ-ULTRA .jpg', False),

    ('wb-drone', 'workbench', 'WB-DRONE: Drone Technology Workbench', f'{WB}/WB-DRONE.pdf', f'{WB}/Product Images/WB-DRONE.jpg', False),
    ('wb-el', 'workbench', 'WB-EL: Electronic Workbench', f'{WB}/WB-EL.pdf', f'{WB}/Product Images/WB-EL.jpg', False),
    ('ftth-trainer', 'workbench', 'WB-FTTH: Fiber To The Home Network Workbench', f'{WB}/WB-FTTH.pdf', f'{WB}/Product Images/WB-FTTH.jpg', False),
    ('nl-nst', 'workbench', 'WB-NST: Computer Networks Workbench', f'{WB}/WB-NST.pdf', f'{WB}/Product Images/WB-NST.jpg', False),
]

PHOTO_MAX = 900
PHOTO_QUALITY = 78


def write_photo(src: Path, dest: Path) -> int:
    with Image.open(src) as image:
        image = image.convert('RGB')
        image.thumbnail((PHOTO_MAX, PHOTO_MAX), Image.LANCZOS)
        dest.parent.mkdir(parents=True, exist_ok=True)
        image.save(dest, 'WEBP', quality=PHOTO_QUALITY, method=6)
    return dest.stat().st_size


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    source = Path(sys.argv[1])
    app = Path.cwd()
    if not (app / 'src/data/products.js').exists():
        sys.exit('Run this from the AkademikaLearningApp folder.')

    category_names = dict(CATEGORIES)
    ids = [p[0] for p in PRODUCTS]
    assert len(ids) == len(set(ids)), 'duplicate product id'

    catalogs_root = app / 'src/content/catalogs'
    photos_root = app / 'assets/products'
    if catalogs_root.exists():
        shutil.rmtree(catalogs_root)
    if photos_root.exists():
        shutil.rmtree(photos_root)

    index = {'schemaVersion': 1, 'catalogs': {}}
    photo_lines = []
    total_pages = total_bytes = total_photo_bytes = 0

    for product_id, category_id, name, pdf_rel, photo_rel, _has_experiments in PRODUCTS:
        pdf_path = source / pdf_rel
        out_dir = catalogs_root / product_id
        (out_dir / 'pages').mkdir(parents=True, exist_ok=True)
        pages = []
        with fitz.open(pdf_path) as document:
            for number, page in enumerate(document, start=1):
                rendered = render_pdf_page(page, number)
                target = out_dir / 'pages' / rendered['filename']
                target.write_bytes(rendered['bytes'])
                total_bytes += len(rendered['bytes'])
                pages.append({'pageNumber': number, 'imageFile': f"pages/{rendered['filename']}"})
        total_pages += len(pages)
        title = f'{name} Catalog'
        content = {
            'schemaVersion': 1,
            'catalogId': product_id,
            'productId': product_id,
            'categoryId': category_id,
            'productName': name,
            'categoryName': category_names[category_id],
            'title': title,
            'version': '2026-2027',
            'revisionDate': '',
            'description': '',
            'coverImage': '',
            'pageCount': len(pages),
            'pages': pages,
        }
        (out_dir / 'catalogContent.json').write_text(json.dumps(content, indent=1) + '\n')
        index['catalogs'][product_id] = {
            'catalogId': product_id,
            'productId': product_id,
            'categoryId': category_id,
            'title': title,
            'contentFile': f'src/content/catalogs/{product_id}/catalogContent.json',
            'pageCount': len(pages),
        }
        if photo_rel:
            size = write_photo(source / photo_rel, photos_root / f'{product_id}.webp')
            total_photo_bytes += size
            photo_lines.append(f"  '{product_id}': require('../../assets/products/{product_id}.webp'),")
        print(f'{product_id:20} {len(pages)} page(s)' + ('' if photo_rel else '  (no photo)'))

    (app / 'src/content/catalogIndex.json').write_text(json.dumps(index, indent=2) + '\n')
    (app / 'src/data/productImages.generated.js').write_text(
        '// Generated by Akademika-json-creater/tools/import_catalog_2026.py. Do not edit by hand.\n'
        'export const productImages = {\n' + '\n'.join(photo_lines) + '\n};\n'
    )
    print(f'\n{len(PRODUCTS)} products, {total_pages} catalog pages ({total_bytes / 1e6:.1f} MB), '
          f'{len(photo_lines)} photos ({total_photo_bytes / 1e6:.1f} MB)')


if __name__ == '__main__':
    main()
