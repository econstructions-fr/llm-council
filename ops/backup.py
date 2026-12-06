"""Consilium-only encrypted backup, isolated restore and artifact validation."""
import hashlib
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time


def inspect(path):
    with closing(sqlite3.connect(f'file:{path}?mode=ro',uri=True)) as db:
        if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('integrity')
        rows=db.execute('SELECT run,stage,author,hash,body FROM artifacts ORDER BY run,stage,author').fetchall()
        for run,stage,author,h,body in rows:
            if hashlib.sha256(body.encode()).hexdigest()!=h:raise ValueError('artifact mismatch')
        manifest={table:db.execute(f'SELECT * FROM {table} ORDER BY rowid').fetchall() for table in ('runs','artifacts','attempts','events','outbox','metadata')}
        return {'runs':len(manifest['runs']),'artifacts':len(rows),'all_tables_sha256':hashlib.sha256(json.dumps(manifest,sort_keys=True).encode()).hexdigest()}


def backup(source,destination):
    root=Path(destination);key=root/'encryption.key'
    if not key.is_file():raise ValueError('provisioned encryption key required')
    archive=root/(time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+'-runs.enc')
    if archive.exists():raise ValueError('archive exists')
    with tempfile.TemporaryDirectory(prefix='consilium-restore-') as td:
        copy=Path(td)/'snapshot.sqlite';restore=Path(td)/'restored.sqlite'
        with closing(sqlite3.connect(source)) as src,closing(sqlite3.connect(copy)) as target:src.backup(target)
        before=inspect(copy)
        command=['openssl','enc','-aes-256-cbc','-pbkdf2','-iter','200000','-pass',f'file:{key}']
        subprocess.run(command+['-in',str(copy),'-out',str(archive)],check=True)
        subprocess.run(command+['-d','-in',str(archive),'-out',str(restore)],check=True)
        after=inspect(restore)
        if before!=after:raise ValueError('restore mismatch')
        receipt={'archive':archive.name,'sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),'restore_verified':True,**after}
        archive.chmod(0o600);archive.with_suffix('.json').write_text(json.dumps(receipt,sort_keys=True));archive.with_suffix('.json').chmod(0o600)
        print(json.dumps(receipt))
        return receipt


if __name__=='__main__':backup(*sys.argv[1:])
