"""Bounded test history. Only confirmed ended runs lose detailed records."""
from datetime import datetime,timezone
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import time
import uuid
import zipfile

KEEP_ENDED=3
LOG_DAYS=7
LOG_BYTES=100*1024*1024
LOG_PART_BYTES=5*1024*1024
LOG_NAME=re.compile(r'^\d{8}-\d{6}-\d{6}Z(?:-\d+)?\.jsonl$')


def prune_logs(directory,*,now=None,max_bytes=LOG_BYTES,days=LOG_DAYS,protected=()):
    directory=Path(directory).resolve()
    if not directory.is_dir():return 0
    now=time.time() if now is None else now
    protected={Path(p).resolve() for p in protected}
    files=[];removed=0
    for p in directory.iterdir():
        if p.is_symlink() or not p.is_file() or not LOG_NAME.fullmatch(p.name):continue
        stat=p.stat();files.append((stat.st_mtime,p,stat.st_size))
    files.sort(key=lambda v:(v[0],v[1].name))
    total=sum(size for _,_,size in files)
    for modified,p,size in files:
        if p.resolve() in protected:continue
        if modified>=now-days*86400 and total<=max_bytes:continue
        # Only individual recognized files inside this log directory.
        if p.resolve().parent!=directory:continue
        p.unlink();total-=size;removed+=1
    return removed


def compact(db,schema):
    # Reclaim deleted pages at startup/lobby, never during a live run step.
    free=db.execute(f'PRAGMA {schema}.freelist_count').fetchone()[0]
    if not free:return False
    db.execute(f'PRAGMA {schema}.wal_checkpoint(TRUNCATE)')
    db.execute(f'VACUUM {schema}')
    db.execute(f'PRAGMA {schema}.wal_checkpoint(TRUNCATE)')
    return True


def prune_runs(bridge,rules,*,keep=KEEP_ENDED):
    bridge=Path(bridge);rules=Path(rules)
    if not bridge.is_file() or not rules.is_file():return {'pruned':[]}
    if keep<1:raise ValueError('At least one ended run must be retained')
    db=sqlite3.connect(bridge,timeout=2,isolation_level=None)
    try:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('ATTACH DATABASE ? AS rules',(str(rules),))
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'lifecycle_runs','lifecycle_boundaries','meta'}<=tables:return {'pruned':[]}
        ended=[r[0] for r in db.execute("""SELECT r.run_id FROM lifecycle_runs r
            LEFT JOIN lifecycle_boundaries b ON b.run_id=r.run_id
            WHERE r.state='ended' GROUP BY r.run_id
            ORDER BY MAX(b.rowid) DESC,r.rowid DESC""")]
        doomed=[r for r in ended[keep:] if not db.execute('SELECT 1 FROM meta WHERE key=?',('retention-pruned:'+r,)).fetchone()]
        db.execute('BEGIN IMMEDIATE')
        try:
            # Both databases are updated in one attached transaction; repeating
            # cleanup after interruption only targets the same ended runs.
            for run in doomed:
                # The small lifecycle tombstones/cursors remain so old boundary
                # retransmissions cannot recreate a retired run as a fresh run.
                item_keys=[('domain-item-key:'+r[0],) for r in db.execute('SELECT id FROM identity WHERE run=?',(run,))]
                for table in ('events','intents'):
                    db.execute(f"DELETE FROM {table} WHERE json_extract(body,'$.run')=?",(run,))
                for schema in ('main','rules'):
                    for (table,) in db.execute(f"SELECT name FROM {schema}.sqlite_master WHERE type='table'").fetchall():
                        if not re.fullmatch('[A-Za-z_][A-Za-z_0-9]*',table):continue
                        cols={r[1] for r in db.execute(f'PRAGMA {schema}.table_info("{table}")')}
                        if 'run' not in cols or table=='identity':continue
                        db.execute(f'DELETE FROM {schema}."{table}" WHERE run=?',(run,))
                db.execute('DELETE FROM identity WHERE run=?',(run,))
                db.executemany('DELETE FROM meta WHERE key=?',item_keys)
                db.execute("DELETE FROM meta WHERE instr(':'||key||':', ':'||?||':')>0",(run,))
            db.execute('COMMIT')
        except BaseException:
            db.execute('ROLLBACK');raise
        # Mark only after both database commits return. A crash before this point
        # is harmless: a repeated delete finds the remaining rows.
        db.executemany('INSERT OR REPLACE INTO meta VALUES(?,?)',
                       [('retention-pruned:'+r,'true') for r in doomed])
        reclaimed=[]
        for schema in ('main','rules'):
            if compact(db,schema):reclaimed.append(schema)
        return {'pruned':doomed,'retained_ended':ended[:keep],'compacted':reclaimed}
    finally:db.close()


class TestMaintenance:
    def __init__(self,bridge,rules,log_dir):
        self.bridge=bridge;self.rules=rules;self.log_dir=log_dir;self.last_end=None

    def run(self):
        try:
            result=prune_runs(self.bridge,self.rules)
            result['logs_removed']=prune_logs(self.log_dir)
            return result
        except (OSError,sqlite3.Error) as exc:
            # Diagnostic cleanup must never disable gameplay or reset growth.
            return {'maintenance_error':type(exc).__name__}

    def after_step(self,value):
        if value.get('reason')!='native_run_ended':return None
        run=value.get('run')
        if not run or run==self.last_end:return None
        self.last_end=run
        return self.run()


def export_diagnostics(bundle):
    """SQLite backup includes committed WAL data; no game access or state writes."""
    bundle=Path(bundle).resolve();out=bundle/'Diagnostics';out.mkdir(exist_ok=True)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%SZ')+'-'+uuid.uuid4().hex[:6]
    target=out/('Nightembers-Growth-1.0.0-rc1-r1-Diagnostics-'+stamp+'.zip')
    partial=target.with_suffix('.partial')
    started=datetime.now(timezone.utc).isoformat()
    try:
        with tempfile.TemporaryDirectory(prefix='snapshot-',dir=out) as temp:
            assert Path(temp).resolve().parent==out.resolve()
            with zipfile.ZipFile(partial,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
                startup=bundle.parent/'dll/nightembers-runtime-startup.log'
                if startup.is_file():
                    with startup.open('rb') as stream:
                        stream.seek(max(0,startup.stat().st_size-LOG_PART_BYTES))
                        archive.writestr('nightembers-runtime-startup.log',stream.read())
                for mode in ('manager','redirector','seamless','solo-balance1'):
                    state=bundle/'state'/mode
                    for name in ('bridge.sqlite','rules.sqlite'):
                        source=state/name
                        if not source.is_file():continue
                        copy=Path(temp)/(mode+'-'+name)
                        src=sqlite3.connect(source.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)
                        dst=sqlite3.connect(copy)
                        deadline=time.monotonic()+30
                        def progress(*_):
                            if time.monotonic()>deadline:raise TimeoutError('Diagnostic snapshot timed out; retry after exiting the game')
                        try:src.backup(dst,pages=256,progress=progress,sleep=.02)
                        finally:dst.close();src.close()
                        archive.write(copy,f'state/{mode}/{name}')
                    for name in ('telemetry.json','telemetry-last-connected.json','errors.log','helper.log'):
                        source=state/name
                        if source.is_file():
                            with source.open('rb') as f:
                                f.seek(max(0,source.stat().st_size-LOG_PART_BYTES));data=f.read(LOG_PART_BYTES)
                            archive.writestr(f'state/{mode}/{name}',data)
                logs=bundle/'Logs';budget=LOG_BYTES
                if logs.is_dir():
                    candidates=sorted((p for p in logs.iterdir() if p.is_file() and not p.is_symlink() and LOG_NAME.fullmatch(p.name)),key=lambda p:p.stat().st_mtime,reverse=True)
                    for p in candidates:
                        size=p.stat().st_size
                        if size>budget:continue
                        archive.write(p,'Logs/'+p.name);budget-=size
                archive.writestr('diagnostic-info.json',json.dumps({'started_utc':started,'finished_utc':datetime.now(timezone.utc).isoformat(),
                    'purpose':'diagnosis only; databases captured sequentially, not a restore/save package',
                    'retention':'active runs plus 3 ended runs; logs 7 days / 100 MiB'},ensure_ascii=False))
        partial.replace(target)
        return target
    except BaseException:
        partial.unlink(missing_ok=True);raise
