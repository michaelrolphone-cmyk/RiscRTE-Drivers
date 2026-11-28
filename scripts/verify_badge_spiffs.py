#!/usr/bin/env python3
"""Read back every packaged file using the pinned target SPIFFS C implementation."""
import argparse
from io import BytesIO
import json
import re
from pathlib import Path
import subprocess
from package_badge_flash import IDF, git, require, inventory, read, sha

def decode_extraction(raw, capacity):
    stream=BytesIO(raw); entries={}; total=0
    while True:
        row=stream.readline(32)
        if not re.fullmatch(rb'[0-9]{1,2} [0-9]{1,8}\n',row):
            raise ValueError('Malformed SPIFFS extraction header')
        name_size,size=map(int,row.split())
        if name_size==0:
            if size!=len(entries) or stream.read(1):
                raise ValueError('SPIFFS extraction count or trailer mismatch')
            return entries
        if not 2<=name_size<32 or len(entries)>=1024 or total+size>capacity:
            raise ValueError('SPIFFS extraction exceeds bounded image dimensions')
        name=stream.read(name_size).decode('ascii')
        if (not re.fullmatch(r'/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*',name) or
                any(v in ('.','..') for v in name.split('/'))):
            raise ValueError('Unsafe or unsupported SPIFFS logical path')
        name=name[1:]
        if name in entries:
            raise ValueError('Duplicate SPIFFS logical path')
        data=stream.read(size)
        if len(data)!=size:
            raise ValueError('Truncated SPIFFS extraction')
        total+=size;entries[name]=data


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--idf',required=True,type=Path);p.add_argument('--output',required=True,type=Path)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--package',type=Path);mode.add_argument('--extract-image',type=Path)
    p.add_argument('--sdkconfig',type=Path,help='Exact SDK configuration required for --extract-image')
    a=p.parse_args();idf=a.idf.resolve();out=a.output.resolve()
    if bool(a.extract_image)!=bool(a.sdkconfig):
        p.error('Specify --sdkconfig only and always with --extract-image')
    out.mkdir(parents=True,exist_ok=not a.extract_image)
    require(git(idf,'rev-parse','HEAD')==IDF and not git(idf,'status','--porcelain'),'Pinned clean IDF required')
    if a.extract_image:
        image=a.extract_image.resolve()
        require(image.stat().st_size==0x1bf0000,'Unexpected prototype BootFS snapshot capacity')
        cfg=read(a.sdkconfig)
        for key,value in {'SPIFFS_PAGE_SIZE':512,'SPIFFS_OBJ_NAME_LEN':32,'SPIFFS_META_LENGTH':4,
                          'SPIFFS_USE_MAGIC':True,'SPIFFS_USE_MAGIC_LENGTH':True}.items():
            require(cfg.get(key)==value,'Unexpected prototype SPIFFS geometry: '+key)
    else:
        package=a.package.resolve()
        require(inventory(package/'store')==read(package/'package.json')['store_files'],'Packaged store changed')
        cfg=read(package/'sdkconfig.json')
    (out/'sdkconfig.h').write_text('\n'.join('#define CONFIG_'+k+' '+('1' if v is True else str(v)) for k,v in cfg.items() if k.startswith('SPIFFS_') and v is not False)+'\n')
    (out/'esp_log.h').write_text('#define ESP_LOGD(...) ((void)0)\n')
    (out/'esp_assert.h').write_text('#define ESP_STATIC_ASSERT _Static_assert\n')
    src=idf/'components/spiffs/spiffs/src';root=Path(__file__).resolve().parents[1]
    command=['cc','-std=c11','-O2','-Wall','-Wextra','-Wno-unused-parameter','-I'+str(out),'-I'+str(idf/'components/spiffs/include'),'-I'+str(src),str(root/'test/badge_spiffs_readback.c'),*[str(src/n) for n in ('spiffs_cache.c','spiffs_check.c','spiffs_gc.c','spiffs_hydrogen.c','spiffs_nucleus.c')],'-o',str(out/'readback')]
    subprocess.run(command,check=True)
    if a.extract_image:
        size=image.stat().st_size
        before=sha(image)
        raw=subprocess.check_output([str(out/'readback'),str(image),'--extract',str(size),'0'])
        entries=decode_extraction(raw,size)
        if sha(image)!=before:
            raise ValueError('SPIFFS input image changed during extraction')
        if not entries:
            raise ValueError('Refusing empty prototype BootFS inventory')
        for name in entries:
            parts=name.split('/')
            if any('/'.join(parts[:i]) in entries for i in range(1,len(parts))):
                raise ValueError('Conflicting SPIFFS file and directory paths')
        for name,data in entries.items():
            path=out/'store'/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
        (out/'extraction.json').write_text(json.dumps({
            'image_sha256':before,'image_bytes':size,'store_files':inventory(out/'store'),
            'image_write_calls':0,'device_operations':0,'idf_revision':IDF},indent=2,sort_keys=True)+'\n')
        return
    expected=read(package/'package.json');count=len(expected['store_files']);size=(package/'bootfs.bin').stat().st_size
    result=subprocess.run([str(out/'readback'),str(package/'bootfs.bin'),str(package/'store'),str(size),str(count)],check=True,text=True,capture_output=True)
    (out/'readback.log').write_text(result.stdout);print(result.stdout,end='')
    (out/'readback.json').write_text(json.dumps({'passed':True,'files':count,'image_bytes':size,'write_calls':0,'physical_device_operations':0,'idf_revision':IDF,'command':command},indent=2)+'\n')
if __name__=='__main__':main()
