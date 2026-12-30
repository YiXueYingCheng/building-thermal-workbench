"""External building routes of the main local workbench. No second web application."""
import re
import sqlite3
from pathlib import Path
from urllib.parse import parse_qsl
from .catalog import Problem
from .workflow import Workbench

PREFIX='/api/external/'
STATIC='/external/'
SEL={'scope','rev','model','db','proof'}
RECORD=SEL|{'env','series','start','end'}
PLAN={'selection','options','weather'}
VERSION={'project','version'}
READ={'reuse-review':{'id'},'reuse-summary':{'id','term','span'},'reuse-records':{'id','term','span'},'thumbnail':{'example','project','version','id','scope','rev','model'},'batch':{'batch','index','refresh','summary'},'library':set(),'registry':set(),'catalog':{'scope','example','refresh'},'case':SEL,'reopen':{'id'},
      'describe':SEL,'version':VERSION|{'editor'},'studies':set(),'study-source':{'group','source'},'study':{'reference','study'},'records':RECORD,
      'stock':SEL,'summary':RECORD,'example':{'example','refresh'},'features':set()}
WRITE={'reuse-check':{'target','selection','review'},'reuse-prepare':{'request','claim','items'},'import-preview':{'selection','title','model_sha256','weather','design'},
       'import-stage':{'selection','title','model_sha256','weather','design','claim'},'pick':set(),'weather-pick':set(),'register':SEL,'review':PLAN,
       'save':PLAN|{'claim','title','parent'},'start-version':{'selection','title'},
       'download-input':PLAN|{'claim'},'review-copy':PLAN|{'claim'},'saved-download':VERSION|{'claim'}}
FILES={'reuse.js','reuse.css','cards.js','home.js','view.js','history.js','plan.js','geometry.js','study.js','arrange.js','style.css',
       'geometry.css','study.css','workbench.css','arrange.css','mark.svg','stock.js','register.js','native-import.js','native-import.css'}
class Gateway:
    def __init__(self,workspace,profile=None):
        self.w=Workbench(workspace,profile)
        from .reuse import mount
        self.reuse=mount(self.w)
        self.static=Path(__file__).resolve().parent.parent/'static/external'
    def route(self,name,q,is_post):
        w=self.w
        if name=='reuse-check':return self.reuse.check(q)
        if name=='reuse-prepare':return self.reuse.prepare(q)
        if name=='reuse-review':return self.reuse.budget(q.get('id'))
        if name=='reuse-records':return self.reuse.series(q)
        if name=='reuse-summary':
            r=self.reuse.series(q)
            r.pop('points')
            return r
        if not is_post:
            if name=='thumbnail':
                from .model_card import card
                return card(w,q)
            if name=='features':return w.features()
            if name=='library':return {'versions':w.versions.listing(),'bookmarks':w.store.public(),'receipts':self.reuse.listing()}
            if name=='registry':return {'list':w.store.public()}
            if name=='example':
                key=q.get('example')
                if key not in w.case_names:raise Problem('请从建筑库选择现有示例。')
                c=w.catalog(dict(scope=w.case_names[key][0],example=key,refresh=q.get('refresh')))
                return w.case(dict(scope=c['id'],rev=c['rev'],**c['preset']))
            if not w.research and (name in ('studies','study','study-source') or q.get('scope')=='research'):
                raise Problem('当前工作区还没有接入对照档案。')
            if name=='studies':return w.research.cases()
            if name=='study':return w.research.compare(q.get('reference'),q.get('study'))
            if name=='study-source':return w.research.store.open(q)
            if name in ('summary','records','stock') and q.get('scope')=='research':
                r=w.research.store.resolve(q,stock=name=='stock')
                if name!='summary':return r
            elif name=='stock':return w.stock(q,self.reuse.stock_evidence)
            elif name=='summary':
                r=w.result(q)
            if name=='summary':
                return {k:v for k,v in r.items() if k in ('identity','history_only','eligible_for_reuse','summary','source','series','environment','status','audit','warnings')}|{'scope':{k:q[k] for k in ('env','series','start','end')}}
            return {'batch':w.from_batch,'case':w.case,'catalog':w.catalog,'reopen':w.reopen,'version':w.retrieve,'describe':w.describe,'records':w.result}[name](q)
        if name in ('pick','weather-pick'):
            v=w.pick()
            if v.get('cancelled'):return v
            if name=='weather-pick':return dict(weather=w.weather_options(w.scans[v['id']]))
            return w.catalog({'scope':v['id']})
        if name in ('import-preview','import-stage'):
            from .native_import import review
            return review(w,q,commit=name=='import-stage')
        if name=='review':return w.review(q)[0]
        if name=='start-version':
            # Preserve the submitted original byte-for-byte. Never attach an EPW by guessing.
            _,spec,buf=w.review({'selection':q.get('selection'),'options':{},'weather':None},force=True)
            return w.versions.save(spec,buf,q.get('title'),{})
        return {'save':w.save_revision,'download-input':w.download_input,'review-copy':w.review_copy,
                'register':w.register,'saved-download':w.saved_download}[name](q)

    def dispatch(self,h,path,q,post=False):
        name=path[len(PREFIX):]
        table=WRITE if post else READ
        if name not in table:return h.error(404,'找不到该入口。','unavailable')
        if not isinstance(q,dict) or set(q)-table[name]:return h.error(400,'当前请求含不识别的选项。','unknown_option')
        try:
            if post:
                if name in ('review','save','download-input','review-copy','start-version','import-preview','import-stage'):
                    s=q.get('selection')
                    if not isinstance(s,dict) or set(s)-SEL or not all(type(v)==str for v in s.values()):
                        raise Problem('请重新选择原始模型。')
                if name=='register' and not all(type(v)==str for v in q.values()):raise Problem('请选择要登记的原件。')
            out=self.route(name,q,post)
            if name in ('download-input','saved-download'):
                return h.send(200,out[0],'application/octet-stream')
            return h.send(200,out)
        except Problem as e:return h.error(e.status,str(e),e.code,retryable=True)
        except (ValueError,TypeError,KeyError,AttributeError,IndexError,ArithmeticError) as e:
            msg=str(e) if isinstance(e,ValueError) else ''
            if not msg or re.search(r'[A-Za-z]:[\\/]|\\\\|Traceback',msg) or not re.search('[\u3400-\u9fff]',msg):
                msg='资料与选择不符，请核对模型、对象和保存频率后重试。'
            return h.error(422,msg[:400],'external_conflict',retryable=True)
        except (OSError,sqlite3.Error,RuntimeError):
            return h.error(409,'资料暂时不可用。请确认原件仍在原处且没有被占用，再重新核对。','unavailable',retryable=True)
        except Exception as e:
            print('外部模型读取失败',name,type(e).__name__,flush=True)
            return h.error(500,'本次读取未完成。可保留当前选项并重试。','external_error',retryable=True)
    def get(self,h,path,query):
        if h.headers.get('Sec-Fetch-Site') not in (None,'same-origin','none'):
            return h.error(403,'请从本机工作台打开。','origin_not_allowed')
        if path.startswith(STATIC):
            name=path[len(STATIC):]
            if name not in FILES or not (self.static/name).is_file():return h.error(404,'缺少页面组件。','missing')
            fmt={'js':'text/javascript; charset=utf-8','css':'text/css; charset=utf-8','svg':'image/svg+xml'}[name.split('.')[-1]]
            return h.send(200,(self.static/name).read_bytes(),fmt)
        try:args=parse_qsl(query,keep_blank_values=True,strict_parsing=True,max_num_fields=16,errors='strict')
        except ValueError:return h.error(400,'查询选项无效。','invalid')
        if len(dict(args))!=len(args):return h.error(400,'请勿重复指定查询选项。','duplicate')
        return self.dispatch(h,path,dict(args))
    def post(self,h,path,body):
        return self.dispatch(h,path,body,True)

