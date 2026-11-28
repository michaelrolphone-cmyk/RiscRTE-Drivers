"""Offline rehearsal of strictly scoped flash changes on a synthetic Badge copy."""
import hashlib
import struct

FLASH=0x2000000
SECTOR=4096
FACTORY=(0x10000,0x310000)
BOOTFS=(0x310000,0x1f00000)
LAYOUT=[('nvs',1,2,0x9000,0x6000,0),('factory',0,0,FACTORY[0],FACTORY[1]-FACTORY[0],0),
        ('bootfs',1,0x82,BOOTFS[0],BOOTFS[1]-BOOTFS[0],0),('appdata',1,0x41,0x1f00000,0x100000,0)]


def digest(value):
    return hashlib.sha256(value).hexdigest()


def check_table(table):
    if not 160<=len(table)<=SECTOR:
        raise ValueError('Invalid prototype table extent')
    rows=[]
    for pos in range(0,len(table)-31,32):
        item=table[pos:pos+32]
        if item[:2]==b'\xeb\xeb':
            if (item[2:16]!=b'\xff'*14 or item[16:]!=hashlib.md5(table[:pos]).digest()
                    or any(x!=255 for x in table[pos+32:]) or rows!=LAYOUT):
                raise ValueError('Unexpected prototype partitions or table checksum')
            return
        if item[:2]!=b'\xaa\x50':
            raise ValueError('Unrecognized partition record')
        _,t,sub,start,size,label,flags=struct.unpack('<HBBII16sI',item)
        rows.append((label.rstrip(b'\0').decode('ascii'),t,sub,start,size,flags))
    raise ValueError('Missing partition checksum')


def padded(blob, span, whole):
    size=span[1]-span[0]
    if (whole and len(blob)!=size) or (not whole and not 0<len(blob)<=size):
        raise ValueError('Image exceeds its exact partition bounds')
    return blob.ljust(size,b'\xff')


def rehearse(stock_table, candidate_table, stock_factory, candidate_factory, stock_bootfs, candidate_bootfs):
    check_table(stock_table)
    if candidate_table!=stock_table:
        raise ValueError('Candidate partition table differs')
    orig=[padded(stock_factory,FACTORY,False),padded(stock_bootfs,BOOTFS,True)]
    new=[padded(candidate_factory,FACTORY,False),padded(candidate_bootfs,BOOTFS,True)]
    spans=[FACTORY,BOOTFS]
    flash=bytearray(b'\x31'*FLASH)
    flash[0x8000:0x8000+len(stock_table)]=stock_table
    # The ranges outside factory/BOOTFS include synthetic bootloader, NVS,
    # AppData, table and reserved bytes. No device bytes are exported.
    for (start,end),data in zip(spans,orig):flash[start:end]=data
    before=digest(flash)
    def protected():
        return [digest(flash[:FACTORY[0]]),digest(flash[BOOTFS[1]:])]
    keep=protected()
    sectors=[(start+offset,old[offset:offset+SECTOR],fresh[offset:offset+SECTOR])
             for (start,_),old,fresh in zip(spans,orig,new)
             for offset in range(0,len(old),SECTOR) if old[offset:offset+SECTOR]!=fresh[offset:offset+SECTOR]]
    boundary=sum(1 for at,_,_ in sectors if at<BOOTFS[0])
    if not 0<boundary<len(sectors):
        raise ValueError('Expected a candidate with factory and BootFS changes')
    cuts=sorted({1,boundary,boundary+1,len(sectors)})
    for cut in cuts:
        for at,_,fresh in sectors[:cut]:
            flash[at:at+SECTOR]=b'\xff'*SECTOR
            flash[at:at+SECTOR]=fresh
        if protected()!=keep:
            raise ValueError('A protected flash range changed')
        if cut==len(sectors) and any(flash[start:end]!=data for (start,end),data in zip(spans,new)):
            raise ValueError('Rehearsed flash differs from the candidate pair')
        for at,old,_ in reversed(sectors[:cut]):
            flash[at:at+SECTOR]=b'\xff'*SECTOR
            flash[at:at+SECTOR]=old
        if digest(flash)!=before:
            raise ValueError('Recovery did not restore the entire original fixture')
    return {'fixture_only':True,'physical_operations':0,'installable':False,'atomic_upgrade':False,
            'table_sha256':digest(stock_table),'protected_range_sha256':keep,
            'factory_sector_changes':boundary,'bootfs_sector_changes':len(sectors)-boundary,
            'restored_after_sector_counts':cuts,'original_fixture_sha256':before}
