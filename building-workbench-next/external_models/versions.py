"""Versioned native inputs in the current workbench, separate from live execution records."""
from __future__ import annotations
import datetime as dt
import hmac
import json
import re
import sqlite3
import uuid
import zlib
from contextlib import closing
from pathlib import Path
from .catalog import key, sha, Problem, root_ok

def dump(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',',':'))

def revision(value):
    if isinstance(value, str) and re.fullmatch(r'[1-9][0-9]{0,8}',value):return int(value)
    if type(value) is int and value>0:return value
    raise Problem('请从外部方案库选择已保存的版本。')

class Library:
    """Append-only revisions. Unchanged input bytes are stored once. No SQL results copied."""
    def __init__(self, directory:Path):
        self.base=directory
        self.db=directory/'projects.sqlite'

    def _connection(self,write=False):
        if write:self.base.mkdir(parents=True,exist_ok=True)
        root_ok(self.base)
        if self.db.is_symlink() or self.db.resolve()!=self.db:raise Problem('方案库目录异常，请检查当前工作区。')
        db=sqlite3.connect(self.db if write else self.db.as_uri()+'?mode=ro',uri=not write,timeout=6)
        db.row_factory=sqlite3.Row
        if write:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS inputs(sha TEXT PRIMARY KEY, contents BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS revisions(
                project TEXT NOT NULL, version INTEGER NOT NULL, base_version INTEGER,
                origin TEXT NOT NULL, title TEXT NOT NULL, created TEXT NOT NULL,
                sha TEXT NOT NULL REFERENCES inputs(sha), statement TEXT NOT NULL,
                claim TEXT NOT NULL, PRIMARY KEY(project,version));
            CREATE UNIQUE INDEX IF NOT EXISTS unique_original ON revisions(origin,title) WHERE version=1;
            """)
        return db

    @staticmethod
    def _decode(row):
        spec=json.loads(row['statement'])
        if not hmac.compare_digest(key(spec),row['claim']) or any(row[k]!=spec[k] for k in (
          'project','version','base_version','origin','title','created','sha')):
            raise Problem('该版本的保存信息与登记摘要不一致，已停止打开。','version_changed',409)
        return spec

    @staticmethod
    def public(spec):
        return {k:spec[k] for k in ('project','version','title','created','base_version','sha','claim_id','format',
                   'model_name','input_name','zones','floors','details','weather_name','engine','conditions_pending',
                   'from_example','study_id','raw','anchor')}

    def listing(self):
        if not self.db.exists():return []
        with closing(self._connection()) as db:
            return [self.public(self._decode(row)) for row in db.execute(
                'SELECT * FROM revisions ORDER BY rowid DESC')]

    def read(self,project,version):
        if not self.db.exists() or not re.fullmatch(r'x_[0-9a-f]{32}',str(project)):raise Problem('未找到外部方案。','missing',404)
        with closing(self._connection()) as db:
            row=db.execute('SELECT * FROM revisions WHERE project=? AND version=?',(project,revision(version))).fetchone()
            if not row:raise Problem('未找到该方案版本。','missing',404)
            return self._decode(row)

    def contents(self,spec):
        with closing(self._connection()) as db:
            raw=db.execute('SELECT contents FROM inputs WHERE sha=?',(spec['sha'],)).fetchone()
            if not raw:raise Problem('该版本的输入快照不可用。')
            try:
                decoder=zlib.decompressobj()
                data=decoder.decompress(raw[0],spec['size']+1)
                if decoder.eof and not decoder.unused_data and len(data)==spec['size'] and sha(data)==spec['sha']:
                    return data
            except zlib.error:pass
        raise Problem('本机保存的输入与原摘要不一致，已停止使用。','unavailable',409)

    def save(self, spec, data, title, parent):
        if not isinstance(title,str) or not title.strip() or len(title.strip())>100 or re.search(r'[\x00-\x1f]',title):
            raise Problem('请输入 1 至 100 个字符的方案名称。')
        title=title.strip()
        if not isinstance(parent,dict):raise Problem('请选择起始版本。')
        if sha(data)!=spec['sha']:raise Problem('输入准备结果已失效，请重新核对。')
        with closing(self._connection(write=True)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            base_rev=None
            if parent:
                proj=parent.get('project','')
                base_rev=revision(parent.get('version'))
                parent_row=db.execute('SELECT * FROM revisions WHERE project=? AND version=?',(proj,base_rev)).fetchone()
                if not parent_row:raise Problem('起始方案已变化，请从方案库重新打开。')
                orig=self._decode(parent_row)
                if orig['claim_id']!=parent.get('claim_id') or spec['origin']!=orig['origin']:
                    raise Problem('输入来源和起始方案不一致，不能合并版本。','changed',409)
                title=orig['title']
                if orig['claim_id']==spec['claim_id']:return dict(self.public(orig),created_new=False)
                row=db.execute('SELECT * FROM revisions WHERE project=? ORDER BY version DESC LIMIT 1',(proj,)).fetchone()
                last=self._decode(row)
                if last['claim_id']==spec['claim_id']:return dict(self.public(last),created_new=False)
                rev=last['version']+1
            else:
                row=db.execute('SELECT * FROM revisions WHERE origin=? AND title=? AND version=1',(spec['origin'],title)).fetchone()
                if row:
                    existing=self._decode(row)
                    if existing['claim_id']==spec['claim_id']:return dict(self.public(existing),created_new=False)
                    raise Problem('同一来源下已有同名方案。请打开原方案另存版本，或换一个名称。','exists',409)
                proj='x_'+uuid.uuid4().hex;rev=1
            created=dt.datetime.now().astimezone().isoformat(timespec='seconds')
            saved=dict(spec,title=title,project=proj,version=rev,base_version=base_rev,created=created)
            if not db.execute('SELECT 1 FROM inputs WHERE sha=?',(spec['sha'],)).fetchone():
                db.execute('INSERT INTO inputs VALUES(?,?)',(spec['sha'],zlib.compress(data,4)))
            db.execute('INSERT INTO revisions VALUES(?,?,?,?,?,?,?,?,?)',(proj,rev,base_rev,spec['origin'],title,
                       created,spec['sha'],dump(saved),key(saved)))
            check=db.execute('SELECT contents FROM inputs WHERE sha=?',(spec['sha'],)).fetchone()
            if zlib.decompress(check[0])!=data:raise Problem('保存后回读的内容有差异，已撤销本次保存。')
            return dict(self.public(saved),created_new=True)

