#!/usr/bin/env python3
"""Build a reproducible source ZIP from this directory (does not run paid-model tests)."""
import argparse
from pathlib import Path
import sys
import zipfile
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'scripts'))
from ship_manifest import ship_files
from subagent_pi import __version__

p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--output',type=Path,default=ROOT.parent/f'subagent-pi-{__version__}.zip')
a=p.parse_args()
files=ship_files(ROOT)
with zipfile.ZipFile(a.output,'w',zipfile.ZIP_DEFLATED,compresslevel=9) as z:
    for f in sorted(files,key=lambda path: path.relative_to(ROOT).parts):
        info=zipfile.ZipInfo('subagent-pi/'+f.relative_to(ROOT).as_posix(),date_time=(2026,9,14,0,0,0))
        info.create_system=3
        executable=f.name=='subagent-pi' or f.parent.name=='scripts' and f.suffix in ('.py','.mjs')
        info.external_attr=((0o100755 if executable else 0o100644)<<16)
        info.compress_type=zipfile.ZIP_DEFLATED
        z.writestr(info,f.read_bytes())
print(a.output)
