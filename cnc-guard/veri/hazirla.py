#!/usr/bin/env python3
"""Veritabanini zip'ten cikarip dogru klasore koyar.

  python3 veri/hazirla.py            -> raspberry-pi/data/cnc_digital_twin.sqlite
  python3 veri/hazirla.py --kaggle   -> ayrica veri/cnc_guard_kaggle_data.zip (Kaggle'a yuklenecek paket)
"""
import os, sys, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PI = os.path.join(os.path.dirname(HERE), 'raspberry-pi')
DB = os.path.join(PI, 'data', 'cnc_digital_twin.sqlite')

if os.path.exists(DB):
    print('Zaten hazir:', DB)
else:
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    with zipfile.ZipFile(os.path.join(HERE, 'cnc_digital_twin.zip')) as z:
        z.extractall(os.path.dirname(DB))
    print('Hazir:', DB)

if '--kaggle' in sys.argv:
    out = os.path.join(HERE, 'cnc_guard_kaggle_data.zip')
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        z.write(DB, 'cnc_digital_twin.sqlite')
        for f in ('__init__.py', 'features.py', 'detector.py'):
            z.write(os.path.join(PI, 'guard', f), 'guard/' + f)
    print('Hazir:', out)
