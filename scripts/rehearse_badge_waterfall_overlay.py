#!/usr/bin/env python3
"""Rehearse a Waterfall file delta on an offline Badge BootFS snapshot.

Never modifies the snapshot, never opens a serial device and produces no flash image.
"""
import argparse
import json
from pathlib import Path
import re
import shutil

from package_badge_flash import inventory, read, record

ALLOWED = {'boot.json', 'springboard.elf', 'waterfall.elf', 'waterfall.json'} | {
    f'{provider}/{name}' for provider in ('canvas-profile', 'canvas-raster', 'canvas-input')
    for name in ('driver.elf', 'manifest.json')
}


def exact_files(root):
    if root.is_symlink() or not root.is_dir():
        raise ValueError('Expected a plain BootFS directory')
    for path in root.rglob('*'):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError('Unsafe filesystem entry in snapshot')
        name=path.relative_to(root).as_posix()
        if len(name)>=31 or not re.fullmatch(r'[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*',name):
            raise ValueError('Unsupported BootFS path: '+name)
    return inventory(root)


def rehearse(extracted, trial, out):
    source=extracted/'store'
    original=exact_files(source)
    extraction=read(extracted/'extraction.json')
    if (extraction.get('store_files')!=original or extraction.get('image_write_calls')!=0 or
            extraction.get('device_operations')!=0 or
            not re.fullmatch(r'[a-f0-9]{64}',extraction.get('image_sha256',''))):
        raise ValueError('Missing matching read-only extraction receipt')
    inputs=read(trial/'inputs.json')
    if inputs.get('schema')!=1 or inputs.get('installable') is not False:
        raise ValueError('Expected an offline-only trial receipt')
    old, new, delta=(inputs[n] for n in ('stock_store','qualified_store','bootfs_delta'))
    if (set(delta)!=ALLOWED or not set(old)<=set(new) or
            {k for k in set(old)|set(new) if old.get(k)!=new.get(k)}!=ALLOWED or
            delta!={k:{'before':old.get(k),'after':new[k]} for k in ALLOWED}):
        raise ValueError('Unexpected Waterfall BootFS delta')
    if exact_files(trial/'store-delta')!={k:delta[k]['after'] for k in ALLOWED}:
        raise ValueError('Trial file digests differ from the qualified delta')
    # Stop on any changed baseline file or collision instead of overwriting
    # files from another build. Additional unrelated files are carried across.
    mismatch=sorted(k for k in set(old)|ALLOWED if original.get(k)!=old.get(k))
    if mismatch:
        raise ValueError('Installed preimages require owning-source reconciliation: '+', '.join(mismatch))
    if any(any('/'.join(k.split('/')[:i]) in original for i in range(1,len(k.split('/'))))
           or any(p.startswith(k+'/') for p in original) for k in ALLOWED):
        raise ValueError('BootFS file or directory conflict')
    if out.is_symlink() or out.exists() or source.resolve() in out.resolve().parents:
        raise ValueError('Output must be a new location separate from the snapshot')
    out.mkdir(parents=True)
    staged=out/'store'
    shutil.copytree(source,staged)
    for k in sorted(ALLOWED):
        dest=staged/k
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(trial/'store-delta'/k,dest)
    predicted={**original,**{k:delta[k]['after'] for k in ALLOWED}}
    if exact_files(staged)!=predicted or exact_files(source)!=original:
        raise ValueError('BootFS overlay failed preservation verification')

    # Exercise recovery against the staged copy. Keep the original unchanged.
    restored=out/'restored'
    shutil.copytree(staged,restored)
    for k in sorted(ALLOWED):
        dest=restored/k
        if k in original:
            shutil.copyfile(source/k,dest)
        else:
            dest.unlink()
    if exact_files(restored)!=original or exact_files(source)!=original:
        raise ValueError('BootFS file-level recovery failed')
    receipt={'snapshot_sha256':extraction['image_sha256'],
             'trial_inputs':record(trial/'inputs.json'),'changed':sorted(ALLOWED),
             'unrelated_files_preserved':len(set(original)-ALLOWED),
             'file_level_recovery_rehearsed':True,'raw_flash_recovery_rehearsed':False,
             'installable':False,'physical_operations':0}
    (out/'overlay.json').write_text(json.dumps(receipt,indent=2,sort_keys=True)+'\n')
    return receipt


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ('extracted','trial','output'):
        p.add_argument('--'+arg,required=True,type=Path)
    a=p.parse_args()
    print(json.dumps(rehearse(a.extracted,a.trial,a.output),sort_keys=True))


if __name__=='__main__':
    main()
