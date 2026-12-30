"""Loopback-only research workspace; execution uses a separate persistent queue."""
from __future__ import annotations
import output_storage
import sqlite3
import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import sys
import traceback
import re
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class WorkbenchHTTPServer(ThreadingHTTPServer):
    # Multiple cold browser tabs request feature scripts at once. The default
    # five-connection backlog can reject assets before a handler accepts them.
    request_queue_size = 64

from urllib.parse import urlparse, unquote, parse_qs
from foundation import ROOT, config, read_json, loads, write_json, now, owned, sha
from manage import current, persist_building_source
from record_store import Store, Conflict, MissingResource
import planner
from contracts import differences
from input_pipeline import build_bundle
from input_preparation_jobs import Jobs as InputJobs, PreparationBusy
from preparation_gate import slot as preparation_slot
from execution_queue import Queue,ensure_worker
import preparation_recovery
import resources
import comparison_results
import comparison_library
import navigation_cache
from recent_batch_views import RecentBatches, RecentComparisons, ResultChanged
import storage_management
import archive_records
import result_storage
import result_availability
import result_timeline
import retention_cleanup
import plan_deletion
import navigation_lists
import version_history
import input_inspection
import export_history
import capability_summary
import building_configuration
import usage_schedules
import daily_library
import room_configuration
import scope_management
import china_scope
import solar_timing
import reference_readiness
import daily_reference
import daily_execution
import daily_results
import daily_workflow
import legacy_daily
import calendar_preview
import calendar_library
from calendar_inspection import Inspections
import calculation_budget
import g59e_scope
import storage_recovery
import performance_history
import disk_sampling
import accdb_import
import weather_import
import source_updates
import component_updates
from component_library import Library
import copy
import result_exports
import batch_results
import plan_activity
import plan_workflow
from layer_history import visible_review
import presentation
import result_index
import source_overview
import building_geometry
import result_review
from bulk_result_review import BulkReviews
from research_sets import Sets
import research_exports
import comparison_reading
import reading_collections
import group_candidates
import theme_groups
import pair_evidence
from research_execution import Runs as SetRuns
from panel_service import OBSERVE, PREFIX, PanelService
from panel_status import Observations

def summary(record):
    f=record['factors']
    return dict(id=record['id'],revision=record['revision'],name=record['name'],status=record['status'],archived=record['archived'],
        building=f['building']['name'],building_id=f['building']['id'],site_ids=f['scope']['site_ids'],site_count=len(f['scope']['site_ids']),step_minutes=record['numerics']['step_minutes'],
        mode=f['condition']['operation']['mode'],adapter=record['provenance']['adapter'],
        **({'external_model':True} if f['building'].get('definition_status')=='checked_energyplus_import' else {}))

API_VERSION = 1


def ordinary_material_preview(record, catalog, action, state_id):
    """Validate dual controls, adapting only the legacy geometry preview."""
    from foundation import digest
    from g58_planning import base_record, compatible
    from ordinary_materials import preview
    compatible(record, catalog)
    geometry = base_record(record)
    result = preview(geometry, catalog, action, state_id)
    if geometry is not record:
        # Keep the original thermal settings in both the record and preview identities.
        result['record_sha256'] = digest(record)
        result['preview_sha256'] = digest({k:v for k,v in result.items() if k not in ('preview_sha256', 'checked_at')})
    return result


def make_server(root=ROOT,port=None,start_workers=False,*,allow_calibration=None,allow_retention=None,external_profile=None):
    root=Path(root).resolve()
    recovery_copy=(root/'.recovery-copy.json').exists()
    if recovery_copy and start_workers:raise ValueError('这是隔离恢复副本，禁止启动调度；请先完成路径与外置依赖恢复核对。')
    def shared_state():
        import shared_dispatch
        try:
            return shared_dispatch.status(root)
        except (OSError, ValueError, sqlite3.Error) as error:
            return dict(enabled=True, unavailable=True, message=str(error))

    cfg=config(root)
    if cfg['initialization']=='new_workspace':
        from workspace_setup import initialize
        initialize(root)
    import plan_cleanup
    import study_relations
    plan_cleanup.recover(root)
    catalog=current(root)
    # The local reader is part of the workbench. Only a host may opt into
    # additional examples. There is no HTTP option for supplying their paths.
    from external_models.gateway import Gateway
    external=Gateway(root,external_profile)
    persist_building_source(root,catalog)
    store=Store(catalog,root);observer=None
    port=port if port is not None else cfg['port'];queue=Queue(root)
    token_path=root/'data/session-token.json'
    token=read_json(token_path).get('token') if token_path.exists() else None
    if not isinstance(token,str) or not re.fullmatch(r'[A-Za-z0-9_-]{32,128}',token):
        token=secrets.token_urlsafe(32);write_json(token_path,dict(token=token),root)
    version=(root/'VERSION').read_text(encoding='utf-8').strip()
    inspections=Inspections(root)
    def preparation_bindings(ident,revision):
        from preparation_status import approved_sources
        from research_sets import Sets
        return approved_sources(Sets(catalog,root),store.get(ident,revision))
    input_jobs=InputJobs(root,preparation_bindings)
    material_site_progress={}
    result_reviews=result_review.Reviews(root)
    bulk_reviews=BulkReviews(root,result_reviews)
    set_runs=SetRuns(root,lambda:catalog,workers=start_workers)
    def cleanup_active():
        if calibrations.active or retentions.active:return True
        return bool(bulk_reviews.active) or bool(result_reviews.active) or any(j['state'] in ('queued','running') for j in list(input_jobs.jobs.values())) or any(not f.done() for f in list(set_runs.futures.values()))
    storage_requests=result_storage.Requests()
    from daily_inspection import DailyInspections
    daily_inspections=DailyInspections(root,storage_requests)
    recent_batches=RecentBatches(root)
    candidate_receipts=group_candidates.CandidateReceipts(root)
    recent_comparisons=RecentComparisons(root)
    recent_availability=result_availability.RecentAvailability(root,limit=24)
    from regional_previews import RegionalPreviews
    regional_previews=RegionalPreviews(root)
    panel=PanelService(root,queue,Observations(root,queue,input_jobs,inspections,daily_inspections,
                       result_reviews,bulk_reviews,set_runs),start_workers,version)
    panel.recover_origins(store)
    from contextlib import contextmanager
    from variable_calibration import Calibration
    @contextmanager
    def calibration_guard():
        with panel.request('/api/variable-calibration/start'),storage_requests.enter():
            yield
    enabled=start_workers if allow_calibration is None else allow_calibration is True
    calibrations=Calibration(root,queue,enabled and not recovery_copy,calibration_guard)
    from retention_checks import RetentionChecks
    @contextmanager
    def retention_guard():
        with panel.request('/api/variable-calibration/decision'),storage_requests.enter():
            yield
    retentions=RetentionChecks(root,retention_guard)

    def record_revision(ident,value):
        # Query parameters are text. Preserve opaque catalog revisions, including
        # numeric-looking strings, while restoring integer versions for saved drafts.
        if value is not None and value.isascii() and value.isdigit():
            if not isinstance(catalog['records'].get(ident,{}).get('revision'),str):
                return int(value)
        return value

    def worker_startup(preview_message='此服务以预览模式启动；请启动带计算后台的工作台。'):
        if not start_workers:
            return dict(ready=False,error=preview_message,error_code='execution_disabled',retryable=False)
        try:
            status=ensure_worker(root)
        except OSError as error:
            status=dict(ready=False,error=str(error))
        if not status['ready']:
            return dict(status,error_code='startup_unavailable',retryable=True)
        return status

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(15)

        def log_message(self,format,*args):
            if urlparse(self.path).path in OBSERVE:
                return
            print(now(),format%args,flush=True)

        def safe_host(self):
            return self.headers.get('Host') in {f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'}

        def send(self,status,value,mime='application/json; charset=utf-8'):
            if getattr(self,'panel_issue_key',None):
                if status < 300 or status in (400,409) or status >= 500:
                    panel.notice(self.panel_issue_key, value.get('error') if isinstance(value,dict) and status >= 400 else None,
                                 urlparse(self.path).path,http_status=status,
                                 error_code=value.get('error_code') if isinstance(value,dict) else None,
                                 origin=self.panel_origin,trace=self.panel_trace)
            data=json.dumps(value,ensure_ascii=False,allow_nan=False).encode('utf-8') if mime.startswith('application/json') else value
            try:
                self.send_headers(status,mime,len(data))
                self.wfile.write(data)
            except (BrokenPipeError,ConnectionAbortedError,ConnectionResetError):
                # The handler finished; a closed browser cannot receive another response.
                self.close_connection=True

        def send_headers(self,status,mime,size):
            self.send_response(status)
            self.send_header('Content-Type',mime)
            self.send_header('Content-Length',str(size))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()

        def error(self,status,message,code,*,retryable=False,**context):
            if getattr(self,'panel_trace',None):
                context['request_id']=self.panel_trace
                print(now(),'请求',self.panel_trace,urlparse(self.path).path,status,code,flush=True)
            self.send(status,dict(error=message,error_code=code,retryable=retryable,**context))

        def do_GET(self):
            route=unquote(urlparse(self.path).path)
            try:
                if route==PREFIX+'status':
                    if not self.safe_host() or not panel.authorized(self.headers):
                        return self.error(403,'请从当前工作区的控制面板读取。','panel_unauthorized')
                    return self.send(200,dict(panel.snapshot(),shared_dispatch=shared_state()))
                if route=='/api/health':return self._do_GET()
                with panel.request(route),storage_requests.enter():return self._do_GET()
            except ValueError as e:return self.error(409,str(e),'request_conflict')

        def _do_GET(self):
            if not self.safe_host():return self.error(403,'访问主机不受支持。','host_not_allowed')
            url=urlparse(self.path);route=unquote(url.path);query=parse_qs(url.query)
            # Public brand assets only. Do not expose the rest of static/ or joined user paths.
            if route == '/favicon.ico' or route.startswith('/brand/'):
                brand_assets = {
                    '/favicon.ico': ('zhuhou.ico', 'image/x-icon'),
                    '/brand/favicon.svg': ('favicon.svg', 'image/svg+xml'),
                    '/brand/mark.svg': ('mark.svg', 'image/svg+xml'),
                    '/brand/name.svg': ('name.svg', 'image/svg+xml'),
                    '/brand/zhuhou.svg': ('zhuhou.svg', 'image/svg+xml'),
                    '/brand/icon-180.png': ('icon-180.png', 'image/png'),
                    '/brand/identity.css': ('identity.css', 'text/css; charset=utf-8'),
                }
                if route not in brand_assets:
                    return self.error(404,'未找到标志文件。','route_not_found')
                filename, content_type = brand_assets[route]
                try:
                    payload = (root/'static'/'brand'/filename).read_bytes()
                except OSError:
                    return self.error(404,'未找到标志文件。','resource_not_found')
                return self.send(200,payload,content_type)
            if route.startswith(('/external/','/api/external/')):return external.get(self,route,url.query)
            try:
                if route in ('/native-usage.css','/native-workbench.css','/thermal-flow.js','/arrangement-reuse.js','/arrangement-reuse.css','/thermal-map.js','/thermal-map.css','/thermal-outputs.js','/thermal-outputs.css','/thermal-view.js','/thermal-flow.css','/thermal-view.css','/thermal-library.js','/thermal-library.css','/thermal-ledger.js',
                             '/room-state.css','/room-state.js',
                             '/layer-review.css','/layer-review.js','/layer-history.js','/layer-history.css',
                             '/result-location.css','/result-location.js','/saved-field.css','/saved-field.js',
                             '/saved-difference.css','/saved-difference.js',
                             '/saved-study.css','/saved-study.js','/saved-plot.js','/saved-map.js','/saved-comfort.js','/saved-compare.js'):
                    kind='text/javascript' if route.endswith('.js') else 'text/css'
                    return self.send(200,(root/'static'/route[1:]).read_bytes(),kind+'; charset=utf-8')
                if route in ('/bulk-result-review.js','/output-resolution.js','/result-series.js','/drawing-wall-scope.js','/recent-views.js','/wall-input-view.js'):
                    return self.send(200,(root/'static'/route[1:]).read_bytes(),'text/javascript; charset=utf-8')
                match=re.fullmatch(r'/api/bulk-result-reviews/(bulk_[a-f0-9]{32})',route)
                if match:return self.send(200,bulk_reviews.get(match[1]))
                if route in ('/agent-tasks.html','/agent-tasks.css','/agent-tasks.js'):
                    ext=route.rsplit('.',1)[1]
                    mime={'html':'text/html','css':'text/css','js':'text/javascript'}[ext]
                    return self.send(200,(root/'static'/('agent-catalog.'+ext)).read_bytes(),mime+'; charset=utf-8')
                if route in ('/agent-examples.html','/agent-examples.css','/agent-examples.js'):
                    # Keep the installed offline document usable unchanged. Serve its style and
                    # script as first-party assets in the UI under the existing strict CSP.
                    doc=root.parent/'docs'/'AGENT_TASKS.html'
                    if not doc.is_file():doc=root/'docs'/'AGENT_TASKS.html'
                    if not doc.is_file():return self.error(404,'当前工作区没有安装只读提问指南。','doc_not_found')
                    html=doc.read_text(encoding='utf-8')
                    head,css,tail=re.split(r'</?style>',html)
                    body,js,foot=re.split(r'</?script>',tail)
                    if route.endswith('.css'):return self.send(200,css.encode(),'text/css; charset=utf-8')
                    if route.endswith('.js'):
                        js="document.getElementById('port').value=location.port;\n"+js
                        return self.send(200,js.encode(),'text/javascript; charset=utf-8')
                    head=head.replace("'unsafe-inline'","'self'")
                    body=body.replace('href="ASK_RESULTS.md"','href="/api/workspace-docs/ask-results"').replace(
                        'href="AGENT_GUIDE.md"','href="/api/workspace-docs/agent-guide"').replace('href="ONEFLOW.md"','href="/api/workspace-docs/oneflow"')
                    body=body.replace('不连接服务、不执行命令','不读取业务数据、不执行命令')
                    page=head+'<link rel="stylesheet" href="/agent-examples.css">'+body+'<script src="/agent-examples.js"></script>'+foot
                    return self.send(200,page.encode(),'text/html; charset=utf-8')
                if route=='/api/result-purpose':
                    from result_purpose import handle
                    return self.send(200,handle(root,parse_qs(url.query,keep_blank_values=True)))
                if route=='/api/research-flow':
                    from research_flow import resolve
                    return self.send(200,resolve(root,store,parse_qs(url.query,keep_blank_values=True)))
                if route=='/api/research-questions':
                    from research_questions import handle
                    return self.send(200, handle(root, parse_qs(url.query,keep_blank_values=True)))
                if route in ('/research-questions.html','/research-questions.js','/research-questions.css',
                             '/research-flow.html','/research-flow.js','/research-flow.css','/roof-query.js',
                             '/result-purpose.js','/result-purpose.css'):
                    mime={'.html':'text/html','.js':'application/javascript','.css':'text/css'}[Path(route).suffix]
                    return self.send(200,(root/'static'/route[1:]).read_bytes(),mime+'; charset=utf-8')
                if route=='/api/result-timeline/roof-peaks':
                    from roof_peaks import compare as roof_comparison
                    args=parse_qs(url.query,keep_blank_values=True)
                    required={'batch','index','sha','start','end'}
                    if (not required.issubset(args) or set(args)-required-{'surface'} or
                            any(len(v)!=1 for v in args.values())):
                        raise ValueError('请明确指定批次、算例和日期范围。')
                    return self.send(200,roof_comparison(root,**{k:v[0] for k,v in args.items()}))
                if route=='/api/recording-reference':
                    from recording_reference import reference
                    args=parse_qs(url.query,keep_blank_values=True)
                    if set(args)!={'record','revision','batch','index'} or any(len(v)!=1 or not v[0] for v in args.values()):
                        raise ValueError('请指定唯一的保存版本、批次和算例。')
                    ident=args['record'][0]
                    record=store.get(ident,record_revision(ident,args['revision'][0]))
                    return self.send(200,reference(root,record,args['batch'][0],args['index'][0]))
                if route=='/api/result-timeline/probe-preview':
                    from probe_preview import preview
                    params=parse_qs(url.query,keep_blank_values=True)
                    if set(params)!={'batch','index','sha'} or any(len(v)!=1 for v in params.values()):
                        raise ValueError('补测预览需要唯一的批次、算例和原结果标识。')
                    return self.send(200,preview(root,**{k:v[0] for k,v in params.items()}))
                if route=='/api/result-timeline/reading':
                    args=parse_qs(url.query,keep_blank_values=True)
                    required={'batch','index','variable','start','end','sha'}
                    if (not required.issubset(args) or set(args)-required-{'time'} or
                            any(len(values)!=1 or not values[0] for values in args.values())):
                        raise ValueError('读数地址不完整或重复，请重新复制。')
                    values={key:items[0] for key,items in args.items()}
                    return self.send(200,result_timeline.reading(root,**values))
                if route=='/api/result-timeline/series' and 'variables' in query:
                    ids=query['variables'][0].split(',')
                    if len(ids)>4 or not all(re.fullmatch(r'-?[1-9][0-9]{0,8}',v) for v in ids):
                        raise ValueError('请选择 1—4 个不同的输出项。')
                    return self.send(200,result_timeline.linked_series(root,query.get('batch',[''])[0],int(query.get('index',['-1'])[0]),
                        [int(v) for v in ids],query.get('start',[''])[0],query.get('end',[''])[0]))
                if route=='/api/result-timeline/series':
                    return self.send(200,result_timeline.series(root,query.get('batch',[''])[0],int(query.get('index',['-1'])[0]),int(query.get('variable',['0'])[0]),query.get('start',[''])[0],query.get('end',[''])[0]))
                if route=='/summary-retention.js':return self.send(200,(root/'static/summary-retention.js').read_bytes(),'text/javascript; charset=utf-8')
                if route in ('/observation-inventory.js','/roof-peaks.js','/probe-preview.js','/probe-preview.css','/result-explorer.js','/result-explorer.css','/result-timeline.js','/site-load-chart.js','/result-timeline.css','/stack-response.js','/stack-response.css','/spectral-response.js','/spectral-response.css','/response-tools.js','/wall-observations.js','/wall-switches.js','/probe-transfer.js'):
                    return self.send(200,(root/'static'/route[1:]).read_bytes(),'text/javascript; charset=utf-8' if route.endswith('.js') else 'text/css; charset=utf-8')
                if route in ('/api/failed-result','/api/failed-result/download'):
                    from failed_result_diagnostics import collect
                    download=route.endswith('/download')
                    return self.send(200,collect(root,query.get('batch',[''])[0],int(query.get('index',['-1'])[0]),download),'application/zip' if download else 'application/json; charset=utf-8')
                if route=='/api/warmup-trend':
                    from warmup_trends import case_view
                    return self.send(200,case_view(root,query.get('batch',[''])[0],int(query.get('index',['-1'])[0])))
                if route=='/api/result-timeline/inventory':
                    return self.send(200,result_timeline.inventory(root,query.get('batch',[''])[0],int(query.get('index',['-1'])[0]),query.get('known',[None])[0]))
                if route=='/api/result-timeline/daily':
                    return self.send(200,result_timeline.daily(root,query.get('batch',[''])[0],int(query.get('index',['-1'])[0]),query.get('system',[''])[0],query.get('start',[''])[0],query.get('end',[''])[0],query.get('scope',['system'])[0]))
                if route=='/api/result-timeline/daily-rooms':
                    return self.send(200,result_timeline.daily_rooms(root,query.get('batch',[''])[0],int(query.get('index',['-1'])[0]),query.get('start',[''])[0],query.get('end',[''])[0],query.get('known',[None])[0]))
                if route=='/result-availability.js':return self.send(200,(root/'static/result-availability.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/api/result-availability':
                    batch=query.get('batch',[''])[0];index=int(query['index'][0]) if 'index' in query else None
                    if query.get('view') in (['recent'],['refresh']):
                        return self.send(200,recent_availability.get((batch,index),None,force=query['view']==['refresh'],known=query.get('known',[None])[0]))
                    return self.send(200,result_availability.inspect(root,batch,index) if index is not None else result_availability.listing(root,batch))
                if route=='/storage-management.js':return self.send(200,(root/'static/storage-management.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/archive-records.js':return self.send(200,(root/'static/archive-records.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/api/storage-management/archives':return self.send(200,archive_records.listing(root))
                if route=='/api/storage-management':return self.send(200,storage_management.inventory(root))
                if route=='/study-relations.js':return self.send(200,(root/'static/study-relations.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/api/study-relations':return self.send(200,study_relations.listing(root))
                if route=='/plan-deletion.js':return self.send(200,(root/'static/plan-deletion.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/api/plan-deletion/history':return self.send(200,plan_deletion.history(root))
                if route=='/api/storage-management/history':return self.send(200,storage_management.history(root))
                if route=='/api/storage-management/result-impact':return self.send(200,result_storage.inspect(root,parse_qs(urlparse(self.path).query).get('attempt',[''])[0]))
                if route=='/api/material-site-budget-progress':
                    key=(query.get('token',[''])[0],query.get('site_id',[''])[0])
                    return self.send(200,material_site_progress.get(key,{}))
                if route=='/api/material-scope-design':
                    from material_scope_design import handle
                    request=dict(action='read-material-scope',id=query['design'][0],revision=int(query['revision'][0]))
                    return self.send(200,candidate_receipts.read(lambda:handle(store,request)))
                if route=='/api/material-site-confirmation':
                    from material_site_confirmation import read as read_site_confirmation
                    return self.send(200,read_site_confirmation(store,query['design'][0],int(query['revision'][0]),query['site_id'][0],
                                                               inventory=query.get('view')==['inventory'],
                                                               known_token=query.get('report_token',[None])[0]))
                if route=='/api/input-preparations/latest':
                    ident=query.get('id',[''])[0]
                    revision=record_revision(ident,query.get('revision',[None])[0])
                    return self.send(200,visible_review(root,input_jobs.latest(ident,revision,query.get('kind',[None])[0],query.get('prefer_active',['0'])[0]=='1')))
                match=re.fullmatch(r'/api/input-preparations/(job_[a-f0-9]{32})',route)
                if match:return self.send(200,visible_review(root,input_jobs.get(match[1])))
                match=re.fullmatch(r'/api/input-inspection/(inputs_[a-f0-9]{32})/cases/(\d+)',route)
                if match:return self.send(200,input_inspection.case_detail(root,match[1],int(match[2]),store))
                match=re.fullmatch(r'/api/input-inspection/(inputs_[a-f0-9]{32})/wall-model(?:/(\d+))?',route)
                if match:
                    if 'record' not in query or 'revision' not in query:
                        return self.error(400,'请指定逐墙核对的方案编号和版本。','missing_parameter')
                    ident=query['record'][0]
                    expected=dict(id=ident,revision=record_revision(ident,query['revision'][0]))
                    index=int(match[2]) if match[2] is not None else None
                    return self.send(200,input_inspection.wall_model(root,match[1],index,store,expected))
                if route=='/navigation-experience.js':return self.send(200,(root/'static/navigation-experience.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/output-storage.js':return self.send(200,(root/'static/output-storage.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/solid-eca.js':return self.send(200,(root/'static/solid-eca.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/research-sets.js':return self.send(200,(root/'static/research-sets.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/controlled-experiment.js':return self.send(200,(root/'static/controlled-experiment.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/optical-terminology.js':return self.send(200,(root/'static/optical-terminology.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/research-set-changes.js':return self.send(200,(root/'static/research-set-changes.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/design-regions.js':return self.send(200,(root/'static/design-regions.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/comparison-designs.js':return self.send(200,(root/'static/comparison-designs.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/theme-groups.js':return self.send(200,(root/'static/theme-groups.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/group-candidates.js':return self.send(200,(root/'static/group-candidates.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/reading-collections.js':return self.send(200,(root/'static/reading-collections.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/api/comparison-designs':
                    from comparison_designs import drafts
                    return self.send(200,dict(designs=drafts(store)))
                if route=='/api/reading-collections':
                    if 'candidate-receipt' in query:
                        return self.send(200,dict(current=candidate_receipts.valid(query['candidate-receipt'][0])))
                    readings=reading_collections.Readings(catalog,root)
                    if 'version-picker' in query:return self.send(200,theme_groups.options(readings))
                    if 'candidates' in query:
                        revision=int(query['revision'][0]) if query.get('revision') else None
                        def read_candidates():
                            return group_candidates.report(readings,query['candidates'][0],revision,context=query.get('context',[None])[0])
                        return self.send(200,candidate_receipts.read(read_candidates) if 'receipt' in query else read_candidates())
                    if 'options' in query:return self.send(200,readings.options(query['options'][0]))
                    if 'group' in query:return self.send(200,readings.detail(query['group'][0]))
                    return self.send(200,readings.groups(query.get('comparison',[None])[0]))
                if route=='/api/research-sets':return self.send(200,Sets(catalog,root).all())
                match=re.fullmatch(r'/api/research-sets/(set_[a-f0-9]{32})/exports',route)
                if match:
                    group=Sets(catalog,root).get(match[1],int(query['revision'][0]))
                    return self.send(200,export_history.set_version_exports(group,root))
                match=re.fullmatch(r'/api/research-set-exports/(set_export_[a-f0-9]{32})/([^/]+)',route)
                if match:
                    folder,receipt=research_exports.load_export(match[1],root);name=match[2]
                    if name not in receipt['files']:raise ValueError('未找到导出文件。')
                    return self.send(200,(folder/name).read_bytes(),'text/csv; charset=utf-8' if name.endswith('.csv') else 'application/zip' if name.endswith('.zip') else 'application/octet-stream')
                match=re.fullmatch(r'/api/research-set-preparations/(setprep_[a-f0-9]{32})',route)
                if match:return self.send(200,set_runs.get(match[1]))
                match=re.fullmatch(r'/api/research-sets/(set_[a-f0-9]{32})/progress',route)
                if match:
                    from research_progress import build as set_progress
                    revision=int(query['revision'][0]) if query.get('revision') else None
                    preparations=set_runs.listing(match[1],revision)
                    return self.send(200,set_progress(Sets(catalog,root),match[1],revision,preparations))
                match=re.fullmatch(r'/api/research-sets/(set_[a-f0-9]{32})/preparations',route)
                if match:return self.send(200,set_runs.listing(match[1],int(query['revision'][0]) if query.get('revision') else None))
                match=re.fullmatch(r'/api/research-sets/(set_[a-f0-9]{32})(/results)?',route)
                if match:
                    revision=int(query['revision'][0]) if query.get('revision') else None
                    sets=Sets(catalog,root)
                    if match[2]:
                        return self.send(200,sets.results(match[1],revision,include_monthly=query.get('monthly')==['1']))
                    return self.send(200,sets.describe(match[1],revision))
                if route.startswith('/api/calendar-inspections/'):
                    return self.send(200,inspections.get(route.rsplit('/',1)[-1]))
                if route.startswith('/api/daily-inspections/'):
                    return self.send(200,daily_inspections.get(route.rsplit('/',1)[-1]))
                if route=='/result-review.js':return self.send(200,(root/'static/result-review.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/api/result-review':
                    return self.send(200,result_reviews.latest(query['batch'][0],int(query['index'][0]),query.get('purpose',[None])[0]))
                match=re.fullmatch(r'/api/result-reviews/(review_[a-f0-9]{32})(/download)?',route)
                if match:
                    if match[2]:return self.send(200,result_review.export_review(root,match[1]),'application/zip')
                    return self.send(200,result_reviews.get(match[1]))
                if route=='/calendar-inspection.js':return self.send(200,(root/'static/calendar-inspection.js').read_bytes(),'text/javascript; charset=utf-8')
                match=re.fullmatch(r'/api/daily-reference/(batch_[a-f0-9]{32})/(\d+)/daily.csv',route)
                if match:return self.send(200,daily_results.csv_bytes(root,match[1],int(match[2])),'text/csv; charset=utf-8')
                if route=='/source-locations.js':return self.send(200,(root/'static/source-locations.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/source-recovery.js':return self.send(200,(root/'static/source-recovery.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/component-updates.js':return self.send(200,(root/'static/component-updates.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/weather-import.js':return self.send(200,(root/'static/weather-import.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/api/weather-library':return self.send(200,weather_import.listing(root))
                if route=='/api/weather-library/entries':
                    from station_climate import by_epw
                    refs=by_epw(catalog)
                    entries=weather_import.inventory(root,catalog)
                    for entry in entries:
                        if not entry['climate'] and entry['sha256'] in refs:
                            entry['map_climate_source']=refs[entry['sha256']]
                    return self.send(200,entries)
                if route=='/accdb-import.js':return self.send(200,(root/'static/accdb-import.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/workbench-theme.css':return self.send(200,(root/'static/workbench-theme.css').read_bytes(),'text/css; charset=utf-8')
                if route=='/recording-checks.css':return self.send(200,(root/'static/recording-checks.css').read_bytes(),'text/css; charset=utf-8')
                if route=='/api/building-imports':return self.send(200,accdb_import.listing(root))
                if route=='/api/building-import-options':return self.send(200,accdb_import.options(catalog,root)[0])
                match=re.fullmatch(r'/api/building-imports/(import_(?:[a-f0-9]{12}|[a-f0-9]{32}))',route)
                if match:return self.send(200,accdb_import.status(root,match[1]))
                if route=='/comparison-library.js':return self.send(200,(root/'static/comparison-library.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/comparison-months.js':return self.send(200,(root/'static/comparison-months.js').read_bytes(),'text/javascript; charset=utf-8')
                if route in ('/material-estimate.js','/material-estimate-sites.js','/estimate-map.js'):
                    return self.send(200,(root/'static'/route[1:]).read_bytes(),'text/javascript; charset=utf-8')
                if route=='/version-history.js':return self.send(200,(root/'static/version-history.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/input-review.js':return self.send(200,(root/'static/input-review.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/export-history.js':return self.send(200,(root/'static/export-history.js').read_bytes(),'text/javascript; charset=utf-8')
                match=re.fullmatch(r'/api/export-history/(comparison|batch)/([^/]+)',route)
                if match:return self.send(200,export_history.listing(match[1],match[2],root))
                if route in ('/','/index.html','/app.js','/presentation.js','/plan-activity.js','/plan-differences.js','/execution.js','/comparison-results.js','/comparison-details.js','/batch-results.js','/style.css'):
                    name='index.html' if route=='/' else route[1:]
                    mime={'index.html':'text/html; charset=utf-8','app.js':'text/javascript; charset=utf-8','presentation.js':'text/javascript; charset=utf-8','plan-activity.js':'text/javascript; charset=utf-8','plan-differences.js':'text/javascript; charset=utf-8','execution.js':'text/javascript; charset=utf-8','comparison-results.js':'text/javascript; charset=utf-8','comparison-details.js':'text/javascript; charset=utf-8','batch-results.js':'text/javascript; charset=utf-8','style.css':'text/css; charset=utf-8'}[name]
                    return self.send(200,(root/'static'/name).read_bytes(),mime)
                if route=='/capability-workflow.js':return self.send(200,(root/'static/capability-workflow.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/plan-workflow.js':return self.send(200,(root/'static/plan-workflow.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/workspace-navigation.js':return self.send(200,(root/'static/workspace-navigation.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/result-index.js':return self.send(200,(root/'static/result-index.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/api/result-index':return self.send(200,navigation_lists.results(catalog,store,root))
                if route=='/source-overview.js':return self.send(200,(root/'static/source-overview.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/building-geometry.js':return self.send(200,(root/'static/building-geometry.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/envelope-navigation.js':return self.send(200,(root/'static/envelope-navigation.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/building-viewer.js':return self.send(200,(root/'static/building-viewer.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/wall-optics-reuse.js':return self.send(200,(root/'static/wall-optics-reuse.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/room-viewer.js':return self.send(200,(root/'static/room-viewer.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/building-info.js':return self.send(200,(root/'static/building-info.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/material-viewer.js':return self.send(200,(root/'static/material-viewer.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/material-catalog.js':return self.send(200,(root/'static/material-catalog.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/scope-results-viewer.js':return self.send(200,(root/'static/scope-results-viewer.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/input-workflow.js':return self.send(200,(root/'static/input-workflow.js').read_bytes(),'text/javascript; charset=utf-8')
                if route in ('/material-types.js','/material-inputs.js','/material-registration.js','/material-transfer.js','/research-materials.js','/composite-materials.js','/reference-library.js','/weather-downloads.js','/weather-folder.js','/construction-library.js'):
                    return self.send(200,(root/'static'/route[1:]).read_bytes(),'text/javascript; charset=utf-8')
                if route=='/api/reference-library':
                    import reference_library
                    return self.send(200,reference_library.listing(root))
                match=re.fullmatch(r'/api/reference-library/(annual|construction|material)/([A-Za-z0-9_-]+)',route)
                if match:
                    import reference_library
                    function={'annual':reference_library.annual,'construction':reference_library.construction,'material':reference_library.material_draft}[match[1]]
                    return self.send(200,function(match[2]))
                if route=='/api/weather-downloads/catalog':
                    import weather_downloads
                    return self.send(200,weather_downloads.catalog())
                if route=='/api/weather-downloads':
                    import weather_downloads
                    return self.send(200,weather_downloads.listing(root))
                match=re.fullmatch(r'/api/weather-downloads/(download_[a-f0-9]{32})',route)
                if match:
                    import weather_downloads
                    return self.send(200,weather_downloads.status(root,match[1]))
                if route in ('/api/material-library','/api/material-library/source-materials'):
                    import material_catalog
                    return self.send(200,material_catalog.source_materials(catalog,root) if route.endswith('/source-materials') else material_catalog.inventory(catalog,root))
                if route=='/condition-viewer.js':return self.send(200,(root/'static/condition-viewer.js').read_bytes(),'text/javascript; charset=utf-8')
                match=re.fullmatch(r'/api/building-geometry/([^/]+)',route)
                if match:
                    revision=record_revision(match[1],query.get('revision',[None])[0])
                    return self.send(200,navigation_cache.geometry(store.get(match[1],revision),catalog,root))
                if route=='/api/source-overview':return self.send(200,navigation_lists.sources(catalog,store,root))
                if route=='/configuration-ui.js':return self.send(200,(root/'static/configuration-ui.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/ordinary-building-ui.js':return self.send(200,(root/'static/ordinary-building-ui.js').read_bytes(),'text/javascript; charset=utf-8')
                if route.startswith('/api/components/'):
                    kind=route.removeprefix('/api/components/');return self.send(200,Library(root).all(kind))
                match=re.fullmatch(r'/api/configuration/([^/]+)',route)
                if match:
                    revision=record_revision(match[1],query.get('revision',[None])[0])
                    return self.send(200,building_configuration.preview(store.get(match[1],revision),catalog,root))
                if route=='/schedules-ui.js':return self.send(200,(root/'static/schedules-ui.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/daily-library.js':return self.send(200,(root/'static/daily-library.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/scope-management.js':return self.send(200,(root/'static/scope-management.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/china-scope.js':return self.send(200,(root/'static/china-scope.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/solar-timing.js':return self.send(200,(root/'static/solar-timing.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/daily-reference.js':return self.send(200,(root/'static/daily-reference.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/reference-readiness.js':return self.send(200,(root/'static/reference-readiness.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/legacy-daily.js':return self.send(200,(root/'static/legacy-daily.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/calendar-preview.js':return self.send(200,(root/'static/calendar-preview.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/calendar-library.js':return self.send(200,(root/'static/calendar-library.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/api/china-scope':return self.send(200,china_scope.describe(catalog,root))
                if route=='/budget-recovery.js':return self.send(200,(root/'static/budget-recovery.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/performance-history.js':return self.send(200,(root/'static/performance-history.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/api/performance-history':return self.send(200,performance_history.build(root))
                if route=='/disk-sampling.js':return self.send(200,(root/'static/disk-sampling.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/api/disk-observations':return self.send(200,disk_sampling.report(root,observer))
                if route=='/api/storage-status':return self.send(200,storage_recovery.status(root))
                if route=='/api/scope-library':return self.send(200,scope_management.listing(root))
                if route=='/building-reuse.js':return self.send(200,(root/'static/building-reuse.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/ordinary-materials.js':return self.send(200,(root/'static/ordinary-materials.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/api/building-reuse/options':
                    import building_reuse
                    query=parse_qs(urlparse(self.path).query,keep_blank_values=True)
                    return self.send(200,building_reuse.options(catalog,root,query.get('target',[''])[0],query.get('source',[None])[0],query.get('version',['baseline'])[0]))
                if route=='/room-reuse.js':return self.send(200,(root/'static/room-reuse.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/api/daily-profiles':return self.send(200,daily_library.catalog(root))
                if route=='/api/daily-library':return self.send(200,daily_library.catalog(root,include_hidden=True,history=True))
                if route=='/api/workspace-guide':return self.send(200,capability_summary.guide(version,catalog,root))
                if route.startswith('/api/workspace-docs/'):
                    docs={'todos':'规划/平台改进回顾与汇总待办_20261106.md','maintenance':'规划/当前能力与维护入口.md','readme':'README.md','recovery':'规划/存储与恢复操作说明.md','weather':'规划/新气象导入与来源更新_20261107.md','component-updates':'规划/建筑配置与材料来源更新_20261107.md','source-recovery':'规划/来源核对与缺失文件恢复_20261107.md','source-locations':'规划/来源位置登记与输入衔接_20261107.md','building-reuse':'../docs/ROOM_CONFIGURATION_REUSE.md','ordinary-materials':'规划/五层建筑ECA固定应用与构造核对_20261107.md'}
                    docs.update({'storage-management':'../docs/STORAGE_MANAGEMENT.md','workflow-management':'../docs/WORKFLOW_MANAGEMENT.md','public-examples':'../examples/README.md','public-install':'../docs/INSTALL.md','public-weather':'../examples/weather/来源说明.md','reference-materials':'../docs/REFERENCE_LIBRARY_AND_MATERIALS.md','material-semantics':'../docs/MATERIAL_INPUTS.md','material-agent':'../docs/MATERIAL_AGENT_API.md'})
                    docs.update({'result-timeline':'../docs/RESULT_TIMELINE.md','user-guide':'../docs/USER_GUIDE.md','agent-guide':'../docs/AGENT_GUIDE.md','ask-results':'../docs/ASK_RESULTS.md','oneflow':'../docs/ONEFLOW.md',
                                 'result-explorer':'../docs/RESULT_EXPLORER.md','result-sources':'../docs/RESULT_SOURCES.md'})
                    name=docs.get(route.removeprefix('/api/workspace-docs/'))
                    if not name:return self.error(404,'没有该说明文件。','doc_not_found')
                    if not (root/name).is_file() and name.startswith('../docs/'):
                        name='docs/'+Path(name).name
                    if not (root/name).is_file() and name.startswith('../examples/'):
                        name='assets/reference-library/'+name[3:]
                    if not (root/name).is_file():return self.error(404,'当前公开包不包含该历史说明，请查看工作区说明。','doc_not_found')
                    return self.send(200,(root/name).read_bytes(),'text/plain; charset=utf-8')
                if route=='/api/health':return self.send(200,dict(version=version,api_version=API_VERSION,root=str(root),phase='unified_execution',external_models=True,external_reuse=True,execution_enabled=start_workers,pid=os.getpid()))
                if route=='/api/comparison-map':return self.send(200,result_exports.map_assets(root))
                if route=='/api/origin-environment':
                    from runtime_settings import origin_environment
                    try:status=dict(available=True,**origin_environment(root))
                    except (ValueError,OSError) as error:status=dict(available=False,detail=str(error))
                    return self.send(200,status)
                match=re.fullmatch(r'/api/execution/(batch_[a-f0-9]{32})/summary',route)
                if match and query.get('view') in (['recent'],['refresh']):
                    from independent_rerun import batch_links
                    view=recent_batches.get(match[1],catalog,force=query['view']==['refresh'],
                                            known=query.get('known',[None])[0])
                    return self.send(200,dict(view,independent_runs=batch_links(queue,match[1])))
                if match:
                    from native_result_details import present
                    return self.send(200,present(batch_results.build(match[1],catalog,root),root))
                match=re.fullmatch(r'/api/batch-exports/(batch_export_[a-f0-9]{32})/([^/]+)',route)
                if match:
                    folder,receipt=batch_results.load_export(match[1],root);name=match[2]
                    if name not in receipt['files'] and name!='receipt.json':return self.error(404,'没有该导出文件。','export_not_found')
                    mime={'.json':'application/json; charset=utf-8','.csv':'text/csv; charset=utf-8','.txt':'text/plain; charset=utf-8','.zip':'application/zip'}.get(Path(name).suffix,'application/octet-stream')
                    with (folder/name).open('rb') as stream:
                        self.send_headers(200,mime,os.fstat(stream.fileno()).st_size)
                        shutil.copyfileobj(stream,self.wfile,1024*1024)
                    return
                match=re.fullmatch(r'/api/comparisons/(comparison_[a-f0-9]{32})/sources',route)
                if match:return self.send(200,presentation.describe_sources(comparison_results.available(match[1],catalog,root),store,catalog,presentation.batch_index(root)))
                match=re.fullmatch(r'/api/origin-exports/(origin_[a-f0-9]{32})/(Regional(?:Pair|Standard)\.opju|OriginMap\.zip)',route)
                if match:
                    from origin_exports import project_file
                    project,receipt=project_file(root,match[1])
                    if match[2]=='OriginMap.zip' and receipt.get('package_sha256'):
                        archive=project.with_name(match[2])
                        if sha(archive)!=receipt['package_sha256']:return self.error(409,'工程包校验未通过。','checksum_mismatch')
                        with archive.open('rb') as stream:
                            self.send_headers(200,'application/zip',os.fstat(stream.fileno()).st_size)
                            shutil.copyfileobj(stream,self.wfile,1024*1024)
                        return
                    if project.name!=match[2]:return self.error(404,'工程样式不匹配。','export_style_mismatch')
                    return self.send(200,project.read_bytes(),'application/octet-stream')
                match=re.fullmatch(r'/api/comparison-exports/(comparison_export_[a-f0-9]{32})/([^/]+)',route)
                if match:
                    folder,receipt=result_exports.load_export(match[1],root);name=match[2]
                    if name not in receipt['files'] and name!='receipt.json':return self.error(404,'没有该导出文件。','export_not_found')
                    mime={'.json':'application/json; charset=utf-8','.svg':'image/svg+xml','.png':'image/png','.pdf':'application/pdf','.csv':'text/csv; charset=utf-8','.txt':'text/plain; charset=utf-8','.zip':'application/zip'}.get(Path(name).suffix,'application/octet-stream')
                    return self.send(200,read_json(folder/name) if name.endswith('.json') else (folder/name).read_bytes(),mime)
                if route=='/api/output-storage':return self.send(200,output_storage.status(root))
                if route=='/api/execution':
                    state=navigation_cache.queue_state(queue,root);state['machine']=resources.snapshot(root);state['dispatch_enabled']=start_workers
                    state['shared_dispatch']=shared_state()
                    state['cpu_budget']=resources.cpu_budget.admission(state['resources'],state['machine'],[])
                    return self.send(200,state)
                match=re.fullmatch(r'/api/execution/(batch_[a-f0-9]{32})/results',route)
                if match:
                    from result_reading import results as readable_results
                    return self.send(200,readable_results(root,match[1]))
                if route=='/workspace-setup.js':return self.send(200,(root/'static/workspace-setup.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/comparison-hub.js':return self.send(200,(root/'static/comparison-hub.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/comparison-reading.js':return self.send(200,(root/'static/comparison-reading.js').read_bytes(),'text/javascript; charset=utf-8')
                if route=='/version-notes.js':return self.send(200,(root/'static/version-notes.js').read_bytes(),'text/javascript; charset=utf-8')
                if route.startswith('/api/version-notes/'):
                    from version_notes import get as get_note
                    revision=query.get('revision',[None])[0]
                    if revision is None:raise ValueError('请指定保存版本。')
                    ident=route.removeprefix('/api/version-notes/')
                    return self.send(200,get_note(store,ident,record_revision(ident,revision)))
                if route=='/api/bootstrap':
                    from region_plan_derivation import daily_navigation,plan_origins
                    from material_types import support_paths
                    from workspace_setup import status as setup_status
                    from version_notes import listing as note_listing
                    from coverage_results import registry as coverage_registry
                    from layer_revision import summaries as layer_summaries
                    records=store.all();index=presentation.batch_index(root,compact=True);metadata=presentation.library_metadata(records,index);owners=store.member_owners()
                    proof_path=root/'verification/acceptance.json'
                    observed=coverage_registry(root)
                    return self.send(200,dict(version=version,token=token,material_support=support_paths(),version_notes=note_listing(store),workspace=setup_status(root,catalog),records=[dict(summary(r),**metadata[r['id']],research_set=owners.get(r['id'])) for r in records],
                        layer_summaries=layer_summaries(catalog),external_models=True,external_reuse=True,
                        regional_plan_origins=plan_origins(store),regional_daily_plans=daily_navigation(store,records),capability_guide=capability_summary.factors(catalog),sites=catalog['sites'],ordinary_weather_sites={k:v['site']['id'] for k,v in catalog.get('ordinary_buildings',{}).items()},climate_classes=catalog['global_bundle']['classes'],imported_at=catalog['created'],source_summary=catalog['global_bundle']['summary'],
                        comparisons=comparison_library.describe(store,index),coverage_comparisons=observed['comparisons'],adjacent_comparisons=observed.get('adjacent_comparisons',[]),verification=read_json(proof_path) if proof_path.exists() else None,
                        model_verification=read_json(root/'verification/model-input-parity.json') if (root/'verification/model-input-parity.json').exists() else None,
                        control_policy={k:catalog.get('dynamic_registry',{}).get('policy',{})[k] for k in ('cold_C','hot_C','flux_deadband_W_m2','minimum_hold_minutes') if k in catalog.get('dynamic_registry',{}).get('policy',{})},
                        control_roles={r['id']:dict(positive=max(r['factors']['materials']['definitions'][0]['states'],key=lambda s:s['resistance_m2K_W'])['id'],negative=min(r['factors']['materials']['definitions'][0]['states'],key=lambda s:s['resistance_m2K_W'])['id']) for r in catalog['records'].values() if r['factors']['condition']['reference_runs']},
                        dynamic_verification=read_json(root/'verification/dynamic-tests.json') if (root/'verification/dynamic-tests.json').exists() else None))
                if route=='/api/model-inputs':
                    return self.send(200,navigation_lists.inputs(root))
                match=re.fullmatch(r'/api/input-inspection/(inputs_[a-f0-9]{32})',route)
                if match:return self.send(200,input_inspection.inspect(root,match[1],store))
                match=re.fullmatch(r'/api/model-inputs/(inputs_[a-f0-9]{32})/(manifest\.json|record\.json|[0-9]{3,}\.epJSON|audit-[0-9]{3,}\.json)',route)
                if match:return self.send(200,read_json(root/'data/model-inputs'/match[1]/match[2]))
                match=re.fullmatch(r'/api/plan-activity/([^/]+)',route)
                if match:
                    revision=query.get('revision',[None])[0]
                    if not revision:raise ValueError('请指定已保存的方案版本。')
                    revision=record_revision(match[1],revision)
                    return self.send(200,navigation_cache.activity(store.get(match[1],revision),catalog,store,root))
                if route.startswith('/api/records/'):
                    ident=route.removeprefix('/api/records/')
                    revision=record_revision(ident,query.get('revision',[None])[0])
                    return self.send(200,store.get(ident,revision))
                if route.startswith('/api/history/'):
                    return self.send(200,store.history(route.removeprefix('/api/history/')))
                if route.startswith('/api/version-history/'):
                    return self.send(200,version_history.build(route.removeprefix('/api/version-history/'),catalog,store,root))
                if route=='/api/results':
                    if not catalog['global_bundle'].get('historical'):raise ValueError('此工作区没有原平台历史结果，请从结果索引查看本工作区计算。')
                    d=catalog['global_bundle']['historical']['dataset']
                    return self.send(200,{k:d[k] for k in ('label','created','minutes','conditioned_area_m2','energy_basis','note','sites','classes')})
                return self.error(404,'没有该入口。','route_not_found')
            except Conflict as error:return self.error(409,str(error),'version_conflict')
            except preparation_recovery.InvalidInputBundle as error:return self.error(409,str(error),'input_bundle_invalid')
            except (KeyError,FileNotFoundError) as error:return self.error(404,str(error),'resource_not_found')
            except ResultChanged as error:return self.error(400,str(error),'result_changed',retryable=True)
            except (ValueError,TypeError) as error:return self.error(400,str(error),'invalid_request')
            except Exception:
                traceback.print_exc();return self.error(500,'读取失败，请查看新工作区服务日志。','server_error')

        def do_POST(self):
            route=unquote(urlparse(self.path).path)
            try:
                ack=re.fullmatch(PREFIX+r'notice-read/([0-9a-f]{64})/([0-9a-f]{32}|[0-9a-f]{64})',route)
                if ack:
                    if not self.safe_host() or not panel.authorized(self.headers):
                        return self.error(403,'请从当前工作区的控制面板操作。','panel_unauthorized')
                    return self.send(200,panel.acknowledge(*ack.groups()))
                if route in (PREFIX+'stop',PREFIX+'cancel'):
                    if not self.safe_host() or not panel.authorized(self.headers):
                        return self.error(403,'请从当前工作区的控制面板操作。','panel_unauthorized')
                    return self.send(200,panel.command(route.rsplit('/',1)[1]))
                exclusive=unquote(urlparse(self.path).path) in ('/api/storage-management/execute','/api/storage-management/result-execute','/api/storage-management/retention-execute','/api/plan-deletion/execute','/api/study-relations/remove')
                with panel.request(route),storage_requests.enter(exclusive):return self._do_POST()
            except ValueError as e:return self.error(409,str(e),'request_conflict')

        def _do_POST(self):
            nonlocal catalog,store
            if not self.safe_host():return self.error(403,'访问主机不受支持。','host_not_allowed')
            try:
                length=int(self.headers.get('Content-Length','0'))
                # National calendar snapshots currently exceed 7 MiB. Keep a
                # finite bound while accepting saved inputs and edited copies.
                if not 0<length<=32*1024*1024:return self.error(413,'请求内容为空或超过 32 MiB，请缩小本次内容后重试。','invalid_payload_size')
                raw=self.rfile.read(length)
            except (ValueError,OSError):return self.error(400,'请求内容未能完整读取。','body_unreadable')
            origin=self.headers.get('Origin')
            if origin is not None and origin not in {f'http://127.0.0.1:{self.server.server_port}',f'http://localhost:{self.server.server_port}'}:
                return self.error(403,'该请求不是来自本地工作区。','origin_not_allowed')
            if self.headers.get('X-Workbench-Token')!=token:return self.error(403,'请从本工作区页面提交。','token_invalid',retryable=True)
            try:
                body=loads(raw.decode('utf-8'))
                if not isinstance(body,dict):raise ValueError('请求应为对象。')
                route=unquote(urlparse(self.path).path)
                if route.startswith('/api/external/'):return external.post(self,route,body)
                from foundation import digest
                identity={k:body[k] for k in ('id','revision','batch','index','review_id','path','action') if k in body}
                if route=='/api/comparison-map-preview':
                    identity.update({k:body.get(k) for k in ('left_source','right_source','mode','map_view','expected_dataset_sha256')})
                self.panel_issue_key=digest([route,identity])
                self.panel_trace=secrets.token_hex(16)
                self.panel_origin={k:v for k,v in identity.items() if k in ('id','revision','batch','index','review_id','left_source','right_source','mode')
                                   and (type(v) is int or isinstance(v,str) and 0<len(v)<=160)}
                if recovery_copy and route not in ('/api/calculation-budget','/api/capabilities','/api/preview','/api/research-input-notes'):
                    return self.error(403,'隔离恢复副本仅供核对，不提交计算或修改数据。','recovery_readonly')
                if route=='/api/agent-notices':
                    return self.send(200,panel.agent_notice(body))
                if route=='/api/study-relations/preview':
                    return self.send(200,study_relations.preview(root,body['kind'],body['id']))
                if route=='/api/study-relations/remove':
                    return self.send(200,study_relations.remove(root,body['kind'],body['id'],body['sha256'],body.get('confirmed')))
                if route=='/api/plan-deletion/preview':return self.send(200,plan_deletion.preview(root,catalog,body['id'],body['scope'],body.get('revision'),cleanup_active(),cleanup=body.get('cleanup') is True))
                if route=='/api/plan-deletion/execute':
                    receipt=plan_deletion.execute(root,catalog,body['id'],body['sha256'],body.get('confirmed'),cleanup_active())
                    if receipt.get('cleanup'):
                        with input_jobs.lock:
                            for job_id in receipt['input_jobs']:input_jobs.jobs.pop(job_id,None)
                    return self.send(200,receipt)
                if route=='/api/storage-management/archive-check':return self.send(200,archive_records.verify(root,body['revision'],body['file_id']))
                if route=='/api/storage-management/retention-preview':return self.send(200,retention_cleanup.preview(root,body['attempt'],cleanup_active()))
                if route=='/api/storage-management/retention-execute':return self.send(200,retention_cleanup.execute(root,body['id'],body['sha256'],body.get('confirmed'),cleanup_active()))
                if route=='/api/storage-management/result-preview':return self.send(200,result_storage.preview(root,body['attempt'],cleanup_active()))
                if route=='/api/storage-management/result-execute':return self.send(200,result_storage.execute(root,body['id'],body['sha256'],body.get('confirmed'),cleanup_active()))
                if route=='/api/storage-management/preview':return self.send(200,storage_management.preview(root,cleanup_active()))
                if route=='/api/storage-management/execute':return self.send(200,storage_management.execute(root,body['id'],body['sha256'],body.get('confirmed'),cleanup_active()))
                if route=='/api/workspace/engine/find':
                    from engine_discovery import candidates
                    return self.send(200,candidates(root))
                if route=='/api/workspace/engine/browse':
                    from database_picker import browse
                    return self.send(200,browse(root,body.get('path',''),kind='engine'))
                if route=='/api/workspace/engine':
                    from workspace_setup import register_engine
                    result=register_engine(root,body.get('path'))
                    catalog=current(root);store=Store(catalog,root)
                    return self.send(201,{k:result[k] for k in ('version','executable','created')})
                if route=='/api/research-input-notes':
                    from research_input_notes import describe
                    record=body.get('record')
                    if not isinstance(record,dict):raise ValueError('请提供当前方案配置。')
                    return self.send(200,dict(note=describe(record,catalog)))
                if route=='/api/research-set-preflight':return self.send(200,set_runs.preflight(body['id'],body['revision'],body['roles']))
                if route=='/api/research-set-export':
                    data=Sets(catalog,root).results(body['id'],body['revision'])
                    if data['dataset_sha256']!=body.get('dataset_sha256'):raise ValueError('结果状态已变化，请重新核对已有结果后导出。')
                    return self.send(201,research_exports.export(data,catalog,body.get('choices',{}),root))
                if route=='/api/research-set-preparations':return self.send(202,set_runs.start(body['id'],body['revision'],body['roles'],body['set_sha256'],body.get('submit',False),body.get('destination')))
                match=re.fullmatch(r'/api/research-set-preparations/(setprep_[a-f0-9]{32})/(resume|submit|pause)',route)
                if match:return self.send(200,{'resume':set_runs.resume,'submit':set_runs.submit_prepared,'pause':set_runs.pause}[match[2]](match[1]))
                if route in ('/api/research-sets/preview','/api/research-sets'):
                    sets=Sets(catalog,root)
                    return self.send(200,sets.create_preview(body['name'],body['sources']) if route.endswith('/preview') else sets.create(body['name'],body['sources'],body['preview_sha256']))
                match=re.fullmatch(r'/api/research-sets/(set_[a-f0-9]{32})/experiment/(preview|save)',route)
                if match:
                    from controlled_experiment import handle
                    return self.send(200,handle(Sets(catalog,root),match[1],match[2],body))
                match=re.fullmatch(r'/api/research-sets/(set_[a-f0-9]{32})(/preview)?',route)
                if match:
                    sets=Sets(catalog,root)
                    return self.send(200,sets.preview(match[1],body['revision'],body['request']) if match[2] else sets.save(match[1],body['revision'],body['request'],body['preview_sha256']))
                if route=='/api/source-updates/recovery-browse':
                    from database_picker import browse
                    return self.send(200,browse(root,body.get('path',''),kind='source'))
                if route=='/api/weather-import/browse':
                    from database_picker import browse
                    return self.send(200,browse(root,body.get('path',''),kind='weather'))
                if route=='/api/weather-import/inspect':
                    from station_climate import by_epw
                    checked,_=weather_import.inspect(body.get('path'))
                    checked['map_climate_source']=by_epw(catalog).get(checked.get('sha256'))
                    return self.send(200,checked)
                if route=='/api/weather-library/verify':
                    if not isinstance(body.get('id'),str):raise ValueError('请选择已登记的气象。')
                    return self.send(200,weather_import.inventory(root,catalog,body['id'])[0])
                if route=='/api/weather-import/folder-browse':
                    from output_picker import browse
                    return self.send(200,browse(root,body.get('path',''),title='选择包含 EPW 气象的文件夹'))
                if route=='/api/weather-import/folder-scan':
                    return self.send(200,weather_import.scan_folder(body.get('path'),body.get('recursive',False)))
                if route=='/api/weather-import/folder-register':
                    result=weather_import.register_folder_item(root,body['path'],body['expected_sha256'],body['metadata'],catalog)
                    catalog=current(root);store=Store(catalog,root)
                    return self.send(201,result)
                if route=='/api/weather-import/register':
                    result=weather_import.register(root,body['path'],body['expected_sha256'],body['metadata'],catalog)
                    catalog=current(root);store=Store(catalog,root)
                    return self.send(201,result)
                if route in ('/api/source-updates/components','/api/source-updates/component-preview','/api/source-updates/audit','/api/source-updates/preview','/api/source-updates/recovery-preview','/api/source-updates/recover','/api/source-updates/location-preview','/api/source-updates/location-commit'):
                    record=store.update_payload(store.get(body['id'],body['revision']),body.get('changes',{}))
                    if route.endswith('/location-preview') or route.endswith('/location-commit'):
                        import source_locations
                        if route.endswith('/location-preview'):return self.send(200,source_locations.preview(root,record,catalog,body['target'],body.get('candidate',''),body.get('action','register')))
                        result=source_locations.commit(root,record,catalog,body['target'],body.get('candidate',''),body['action'],body['expected_plan'])
                        catalog=current(root);store=Store(catalog,root)
                        return self.send(201,result)
                    if route.endswith('/recovery-preview') or route.endswith('/recover'):
                        import source_recovery
                        if route.endswith('/recovery-preview'):return self.send(200,source_recovery.preview(record,catalog,body['target'],body['candidate']))
                        return self.send(200,source_recovery.restore(root,record,catalog,body['target'],body['candidate'],body['expected_plan']))
                    if route.endswith('/components'):return self.send(200,component_updates.describe(record,root))
                    if route.endswith('/component-preview'):return self.send(200,component_updates.preview(record,body['kind'],body['target'],catalog,root))
                    if route.endswith('/audit'):return self.send(200,source_updates.audit(record,catalog,root))
                    return self.send(200,source_updates.preview(record,body['old_id'],body['new_id'],catalog))
                if route=='/api/building-imports/inspect':return self.send(202,accdb_import.start(root,'inspect',path=body.get('path')))
                if route=='/api/building-imports/browse':
                    from database_picker import browse
                    return self.send(200,browse(root,body.get('path','')))
                if route=='/api/building-imports/cancel':return self.send(200,accdb_import.cancel(root,body['id']))
                if route=='/api/building-imports/convert':return self.send(202,accdb_import.start(root,'convert',ident=body['id'],request=body['request'],catalog=catalog))
                if route=='/api/layer-order/review':
                    from layer_revision import review as review_order
                    return self.send(200,review_order(store,body,fresh=True))
                if route=='/api/layer-order/save':
                    from layer_revision import save as save_order
                    from accdb_import import LOCK as import_lock, locked as import_slot
                    with import_lock,import_slot(root):
                        result=save_order(store,body)
                        catalog=current(root);store=Store(catalog,root)
                    return self.send(200 if result['reused'] else 201,result)
                if route=='/api/building-imports/publish':
                    result=accdb_import.publish(root,body['id'],body['expected_sha256']);catalog=current(root);store=Store(catalog,root)
                    return self.send(201,result)
                if route=='/api/variable-calibration/retention-status':
                    return self.send(200,retentions.status(body))
                if route=='/api/variable-calibration/recheck':
                    return self.send(202,retentions.begin(body,kind='check'))
                if route in ('/api/variable-calibration/decision','/api/variable-calibration/retain'):
                    from variable_retention import decide
                    if not (enabled if allow_retention is None else allow_retention is True):
                        return self.error(403,'此副本仅供查看。','recovery_readonly')
                    if route.endswith('/retain'):
                        return self.send(202,retentions.begin(body,store,kind='keep'))
                    if body.get('choice')=='keep':
                        return self.send(200,retentions.begin(body,store,kind='keep',wait=True))
                    if retentions.active:
                        return self.error(409,'正在核验，暂时不能清除试跑记录。','request_conflict')
                    with preparation_slot(root):
                        return self.send(200,decide(root,store,body))
                if route in ('/api/variable-calibration/start','/api/variable-calibration/status'):
                    start=route.endswith('/start')
                    return self.send(202 if start else 200,calibrations.action(body,start))
                if route == '/api/observation-inventory':
                    from observation_inventory import inspect_request
                    return self.send(200, inspect_request(root, body))
                if route in ('/api/probe-plan', '/api/probe-prepare'):
                    from probe_planning import resolve
                    if route == '/api/probe-plan':
                        if body.pop('calibration_preview',False) is True:
                            return self.send(200,retentions.preview(body,
                                lambda:calibrations.plan(body,lambda:resolve(root,store,body))))
                        return self.send(200, resolve(root, store, body))
                    with preparation_slot(root):
                        result = resolve(root, store, body, prepare=True)
                    return self.send(200, result)
                if route=='/api/calculation-budget':
                    return self.send(200,calculation_budget.build(root,body['review_id'],body['plan_sha256'],
                        submitted_batch=body.get('submitted_batch')))
                if route=='/api/bulk-result-reviews':return self.send(202,bulk_reviews.start(body.get('batch')))
                if route=='/api/bulk-result-reviews/accept':return self.send(202,bulk_reviews.accept(body['id'],body['preview_sha256'],body.get('decision'),body.get('confirmed') is True))
                if route=='/api/result-reviews':
                    return self.send(200,result_reviews.start(body['batch'],body['index'],body.get('force') is True,body.get('purpose')))
                if route=='/api/result-reviews/accept':
                    if body.get('confirmed') is not True:raise ValueError('请先确认已查看结论及适用范围。')
                    return self.send(200,result_review.accept(root,body['id'],body['report_sha256'],body.get('decision')))
                if route=='/api/storage-verify':return self.send(200,storage_recovery.check_backup(body['id'],root))
                if route in ('/api/batch-export','/api/batch-export/options'):
                    result=batch_results.build(body['id'],catalog,root)
                    if body.get('expected_dataset_sha256')!=result['dataset_sha256']:
                        return self.error(409,'批次结果已有变化，请刷新本批结果后再导出。','result_changed',retryable=True)
                    if route.endswith('/options'):
                        from batch_timeseries import inspect
                        return self.send(200,inspect(result,root))
                    return self.send(201,batch_results.export(result,root,body.get('selection'),body.get('inventory_sha256')))
                if route=='/api/comparison-site-step':
                    from comparison_steps import choose
                    return self.send(200,choose(root,catalog,body))
                if route=='/api/material-response/floor-plan':
                    from spectral_response import response_floor_plan
                    return self.send(200,response_floor_plan(root,body))
                if route=='/api/material-response/switches':
                    from wall_switches import read
                    return self.send(200,read(root,body))
                if route=='/api/probe-transfer':
                    from probe_transfer import handle
                    return self.send(200,handle(root,catalog,store,body))
                if route=='/api/material-response/supplement':
                    from observation_followup import resolve
                    return self.send(200,resolve(root,body))
                if route=='/api/material-response/workbook':
                    from response_workbook import workbook
                    return self.send(200,workbook(body),'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
                if route=='/api/material-response/spectral':
                    from spectral_response import response
                    return self.send(200,response(root,body))
                if route=='/api/material-response':
                    if 'batch' in body:
                        from stack_response import read
                        return self.send(200,read(root,body['batch'],body['index'],body['wall'],body['layer'],body['date']))
                    from material_response import comparison_response
                    return self.send(200,comparison_response(catalog,root,body))
                if route=='/api/comparison-results':
                    scope=tuple(body[k] for k in ('id','left_source','right_source','mode'))
                    if not all(isinstance(x,str) and x for x in scope):
                        raise ValueError('请选择比较、双方结果来源及运行模式。')
                    view=body.get('view')
                    response=recent_comparisons.get(scope,catalog,force=view=='refresh',
                        known=body.get('known') if view=='recent' else None)
                    return self.send(200,response if view in ('recent','refresh') else response['summary'])
                if route=='/api/comparison-map-preview':
                    scope=tuple(body[k] for k in ('id','left_source','right_source','mode'))
                    if not all(isinstance(x,str) and x for x in scope):raise ValueError('请选择比较及双方结果来源。')
                    result=recent_comparisons.get(scope,catalog)['summary']
                    if subject := (result.get('comparison') or {}).get('name'):
                        self.panel_origin['subject']=subject
                    if result['dataset_sha256']!=body.get('expected_dataset_sha256'):
                        return self.error(409,'结果已有变化，请重新读取配对结果。','result_changed',retryable=True)
                    from estimate_maps import map_inputs
                    data,view=map_inputs(body.get('map_view'),result,store,catalog)
                    return self.send(200,dict(png=regional_previews.image(data,view)))
                if route in ('/api/comparison-export','/api/comparison-origin'):
                    result=comparison_results.build(body['id'],body['left_source'],body['right_source'],body['mode'],catalog,root)
                    if body.get('expected_dataset_sha256')!=result['dataset_sha256']:
                        return self.error(409,'结果已有变化，请重新读取配对结果后再导出。','result_changed',retryable=True)
                    from estimate_maps import map_inputs
                    result,view=map_inputs(body.get('map_view'),result,store,catalog)
                    if route=='/api/comparison-origin':
                        from origin_exports import export as export_origin
                        return self.send(201,export_origin(result,root,view))
                    return self.send(201,result_exports.export(result,root,view))
                if route=='/api/version-notes':
                    from version_notes import save as save_note
                    return self.send(200,save_note(store,body['id'],body['revision'],body['note'],body['expected_generation']))
                if route=='/api/drafts':
                    return self.send(201,store.create(body['source_id'],body['base_revision'],body.get('changes',{})))
                if route.startswith('/api/drafts/'):
                    return self.send(200,store.save(route.removeprefix('/api/drafts/'),body['expected_revision'],body.get('changes',{})))
                if route=='/api/daily-profiles':return self.send(201,daily_library.save(root,body['name'],body['content'],body.get('parent'),body.get('copied_from')))
                if route=='/api/daily-library/visibility':return self.send(200,daily_library.set_visibility(root,body['id'],body['hidden'],body['expected_revision']))
                if route=='/api/scope-library':return self.send(201,scope_management.save(root,body['name'],body['scope'],catalog,body.get('parent')))
                if route=='/api/scope-library/preview':return self.send(200,scope_management.preview(root,body['current'],body['reference'],catalog))
                if route=='/api/china-scope/preview':return self.send(200,china_scope.preview(body['current'],body['selection'],body['checksum'],catalog,root))
                if route=='/api/scope-weather':return self.send(200,scope_management.weather_detail(body['site_id'],catalog))
                if route=='/api/scope-weather/quality':return self.send(200,scope_management.weather_quality_detail(body['site_id'],catalog))
                if route=='/api/scope-weather/solar':return self.send(200,solar_timing.detail(body['site_id'],catalog))
                if route=='/api/building-reuse/preview':
                    import building_reuse
                    return self.send(200,building_reuse.preview(body,catalog,root))
                if route=='/api/building-reuse/overview':
                    import building_reuse
                    return self.send(200,building_reuse.overview(body,catalog,root,store.get(body['id'],body['revision'])))
                if route=='/api/ordinary-materials/preview':
                    record=store.update_payload(store.get(body['id'],body['revision']),body.get('changes',{}))
                    return self.send(200,ordinary_material_preview(record,catalog,body.get('action','inspect'),body.get('state_id','R')))
                if route=='/api/reference-library/save-construction':
                    import construction_library
                    construction_library.validate_content(body['content'])
                    return self.send(201,Library(root).save('construction',body['name'],body['content'],body.get('parent')))
                if route=='/api/reference-library/construction-preview':
                    import construction_library
                    record=store.update_payload(store.get(body['id'],body['revision']),body.get('changes',{}))
                    return self.send(200,construction_library.preview(root,record,catalog,body['target'],body['selection']))
                if route=='/api/reference-library/copy-construction':
                    import reference_library
                    return self.send(201,reference_library.copy_construction(root,body['id'],body['name']))
                if route=='/api/reference-library/copy-daily':
                    # Compatibility route; both entry points share validation,
                    # source preservation and duplicate-save rules.
                    return self.send(201,daily_library.copy_reference(root,body['id'],body['name'])['profile'])
                if route=='/api/material-library/import-preview':
                    from material_catalog import import_definition
                    return self.send(200,import_definition(body))
                if route=='/api/material-library/density-preview':
                    from material_types import density_preview
                    return self.send(200,density_preview(body['content'],body.get('source_state','R'),body.get('cp_rule','independent'),body.get('confirmed',False)))
                if route=='/api/material-library/optics-preview':
                    import surface_materials
                    from model_adapter import compile_case,VerifiedReader
                    record=store.update_payload(store.get(body['id'],body['revision']),body.get('changes',{}))
                    if not surface_materials.enabled(record):raise ValueError('此核对入口用于已采用的表面材料。')
                    base=surface_materials.baseline(record);reader=VerifiedReader(catalog)
                    model,_=compile_case(base,base['factors']['scope']['site_ids'][0],catalog,reader)
                    from surface_controls import active, initial_application
                    dynamic=active(record)
                    audit=initial_application(model,record) if dynamic else surface_materials.apply(model,record)
                    audit['initial_only']=dynamic
                    reader.unchanged()
                    return self.send(200,audit)
                if route=='/api/material-library/legacy-feedback-options':
                    from material_catalog import legacy_feedback_options
                    record=store.draft_payload(store.get(body['id'],body['revision']),body.get('changes',{}))
                    return self.send(200,legacy_feedback_options(record,catalog))
                if route=='/api/material-library/stack-feedback':
                    from composite_materials import configure_feedback
                    record=store.update_payload(store.get(body['id'],body['revision']),body.get('changes',{}))
                    result=configure_feedback(record,body.get('layer_number'),body['targets'])
                    return self.send(200,dict(controls=result['factors']['condition']['controls'],numerics=result['numerics']))
                if route in ('/api/material-library/wall-inventory','/api/material-library/wall-scope'):
                    import drawing_wall_scope as ws
                    record=store.update_payload(store.get(body['id'],body['revision']),body.get('changes',{}))
                    walls=ws.rows(record,catalog)
                    if route.endswith('/wall-inventory'):
                        return self.send(200,walls)
                    selected=ws.select(record,[w['id'] for w in walls],body['covered'],body['feedback'])
                    return self.send(200,dict(materials=selected['factors']['materials'],controls=selected['factors']['condition']['controls'],numerics=selected['numerics']))
                if route=='/api/material-library/legacy-feedback-options':
                    from material_catalog import legacy_feedback_options
                    record=store.draft_payload(store.get(body['id'],body['revision']),body.get('changes',{}))
                    return self.send(200,legacy_feedback_options(record,catalog))
                if route=='/api/material-library/targets':
                    import surface_materials
                    from model_adapter import compile_case, VerifiedReader
                    record=store.update_payload(store.get(body['id'],body['revision']),body.get('changes',{}))
                    base=surface_materials.baseline(record);reader=VerifiedReader(catalog)
                    model,_=compile_case(base,base['factors']['scope']['site_ids'][0],catalog,reader)
                    reader.unchanged()
                    return self.send(200,surface_materials.target_rows(model))
                if route=='/api/weather-downloads/browse':
                    from output_picker import browse
                    return self.send(200,browse(root,body.get('path',''),title='选择气象下载文件夹'))
                if route in ('/api/weather-downloads/start','/api/weather-downloads/cancel','/api/weather-downloads/resume','/api/weather-downloads/register','/api/weather-downloads/fallback-preview','/api/weather-downloads/fallback-start'):
                    import weather_downloads
                    op=route.rsplit('/',1)[1]
                    if op=='start':result=weather_downloads.start(root,body.get('ids'),body.get('output'))
                    elif op=='fallback-preview':result=weather_downloads.fallback_preview(root,body['id'])
                    elif op=='fallback-start':result=weather_downloads.fallback_start(root,body['id'],body.get('ids'),body.get('stamp'),body.get('reviewed'))
                    elif op=='register':
                        result=weather_downloads.register(root,body['id'],body.get('ids'),catalog,body.get('reviewed'),body.get('storage_mode','copy'))
                        catalog=current(root);store=Store(catalog,root)
                    else:result=getattr(weather_downloads,op)(root,body['id'])
                    return self.send(200,result)
                if route=='/api/material-library/adoption-preview':
                    import material_catalog
                    record=store.update_payload(store.get(body['id'],body['revision']),body.get('changes',{}))
                    return self.send(200,material_catalog.adoption_preview(record,body['target'],catalog,root,body.get('selection')))
                if route=='/api/room-configuration/preview':return self.send(200,room_configuration.preview(body,catalog))
                if route=='/api/components':
                    kind=body['kind'];content=body['content']
                    if kind=='usage':
                        base,_,_=building_configuration.baseline(catalog,building_id=content.get('building_id'));building_configuration.validate_content(content,base)
                    elif kind=='material':
                        from material_catalog import normalize_library_material
                        if content.get('model')=='layer_stack_v1' and body.get('assemble') is True:
                            from composite_materials import resolve
                            content=resolve(content,Library(root))
                        content=normalize_library_material(content)
                    else:raise ValueError('组件类型不受支持。')
                    return self.send(201,Library(root).save(kind,body['name'],content,body.get('parent'),example_origin=body.get('example_origin')))
                if route=='/api/capabilities':
                    saved=store.get(body['id'],body['revision'])
                    self.panel_origin['subject']=saved['name']
                    record=store.draft_payload(saved,body.get('changes',{}))
                    return self.send(200,dict(capability_summary.describe(record,catalog),check_stage='settings',model_input_verified=False))
                if route=='/api/plan-workflow':
                    saved=store.get(body['id'],body['revision'])
                    record=store.draft_payload(saved,body.get('changes',{}))
                    return self.send(200,plan_workflow.build(record,saved,catalog,store,root,body.get('batch_id'),body.get('verify_results') is True,body.get('branch') is True,body.get('defer_branch') is True))
                if route=='/api/calendar-inspections':
                    record=store.update_payload(store.get(body['id'],body['revision']),body.get('changes',{}))
                    return self.send(200,inspections.start(record,current(root),body.get('force') is True,body.get('transition_confirmations')))
                if route=='/api/plan-workflow/preparation':
                    return self.send(200,visible_review(root,plan_workflow.restore(store.get(body['id'],body['revision']),body['review'],catalog,store,root)))
                if route=='/api/plan-workflow/historical-budget':
                    return self.send(200,plan_workflow.historical_budget(root,store,body['review'],body['plan_sha256']))
                if route=='/api/reference-readiness':
                    record=store.update_payload(store.get(body['id'],body['revision']),body.get('changes',{}))
                    return self.send(200,reference_readiness.build(record,catalog,root))
                if route=='/api/reference-readiness/daily-preparation':
                    record=store.update_payload(store.get(body['id'],body['revision']),body.get('changes',{}))
                    return self.send(200,daily_workflow.enrich(daily_reference.build(record,catalog,root),record,catalog,root))
                if route=='/api/daily-inspections':
                    record=store.update_payload(store.get(body['id'],body['revision']),body.get('changes',{}))
                    return self.send(200,daily_inspections.start(record,current(root)))
                if route=='/api/reference-readiness/daily-restore':
                    return self.send(200,daily_workflow.restore(root,store.get(body['id'],body['revision']),body['review_id'],body['plan_sha256'],body['record_sha256']))
                if route=='/api/reference-readiness/daily-freeze':
                    return self.send(200,daily_execution.freeze(root,store,catalog,body['id'],body['revision'],body['record_sha256']))
                if route=='/api/reference-readiness/legacy':
                    record=store.update_payload(store.get(body['id'],body['revision']),body.get('changes',{}))
                    return self.send(200,legacy_daily.build(record,catalog,root))
                if route=='/api/calendar-preview':
                    if body!={'example':'beijing_w00'}:raise ValueError('本轮仅开放北京旧 W00 的独立规则预览。')
                    # Saved calendar evidence pins the rule module byte for byte.
                    preview=calendar_preview.build_example(catalog,root)
                    preview['note']='色带表示每天采用的表面光学参数组。此示例使用既有规则，独立于当前方案。'
                    preview['rule_explanation']=preview['rule_explanation'].replace('朝向','光学参数组')
                    preview['year_boundary']=preview['year_boundary'].replace('起始朝向','起始光学参数组')
                    return self.send(200,preview)
                if route in ('/api/calendar-library/preview','/api/calendar-library/use','/api/calendar-library/status'):
                    record=store.update_payload(store.get(body['id'],body['revision']),body.get('changes',{}))
                    if route.endswith('/status'):return self.send(200,calendar_library.status(record,catalog))
                    if route.endswith('/preview'):return self.send(200,calendar_library.prepare(record,catalog,root,transition_confirmations=body.get('transition_confirmations')))
                    if 'inspection_id' in body:
                        return self.send(200,inspections.save_or_apply(body['inspection_id'],record,catalog,body['expected_sha256'],body.get('accept'),body['action'],body['record_sha256'],body.get('parent'),transition_confirmations=body.get('transition_confirmations')))
                    return self.send(200,calendar_library.save_or_apply(record,catalog,root,body['expected_sha256'],body.get('accept'),body['action'],body['record_sha256'],body.get('parent'),transition_confirmations=body.get('transition_confirmations')))
                if route=='/api/preview':
                    record=store.get(body['id'],body.get('revision'));record=store.update_payload(record,body.get('changes',{}))
                    return self.send(200,planner.preview(record,catalog,include_natural=g59e_scope.supplied(body)))
                if route=='/api/reading-collections':
                    readings=reading_collections.Readings(catalog,root)
                    action=body.get('action','add')
                    if action=='prepare-material-site-budgets':
                        from material_scope_design import prepare_site_budgets
                        with preparation_slot(root):
                            key=(body['token'],body['site_id'])
                            def progress(**state):material_site_progress[key]=state
                            try:result=prepare_site_budgets(store,body,progress)
                            finally:material_site_progress.pop(key,None)
                        return self.send(200,result)
                    if action in ('material-scope-options','preview-material-scope','confirm-material-scope','read-material-scope','preview-original-wall','confirm-original-wall'):
                        import material_scope_design
                        if action in ('confirm-material-scope','confirm-original-wall'):
                            return self.send(200,material_scope_design.handle(store,body))
                        return self.send(200,candidate_receipts.read(lambda:material_scope_design.handle(store,body)))
                    if action in ('preview-design-cell','confirm-design-cell'):
                        from design_derivation import resolve_cell
                        return self.send(200,resolve_cell(store,body,confirm=action=='confirm-design-cell'))
                    if action=='collect-answer':return self.send(200,group_candidates.collect_answer(readings,body))
                    if action=='question-designs':
                        from comparison_designs import question_designs
                        return self.send(200,candidate_receipts.read(lambda:question_designs(readings,body)) if body.get('receipt') else question_designs(readings,body))
                    if action=='preview-design-regions':
                        from design_regions import preview as region_preview
                        return self.send(200,candidate_receipts.read(lambda:region_preview(readings,body)))
                    if action=='list-design-region-groups':
                        from design_regions import saved_groups
                        return self.send(200,dict(groups=saved_groups(store,body.get('id'))))
                    if action=='derive-design-region-group':
                        from design_regions import derive
                        return self.send(200,derive(readings,body))
                    if action=='inspect-design-region-member':
                        from design_regions import local_member
                        return self.send(200,candidate_receipts.read(lambda:local_member(readings,body)))
                    if action in ('preview-region-plans','derive-region-plans'):
                        from region_plan_derivation import derive_plans
                        if action=='preview-region-plans':
                            return self.send(200,candidate_receipts.read(lambda:derive_plans(readings,body)))
                        return self.send(200,derive_plans(readings,body,confirm=True))
                    if action=='inspect-design':
                        from comparison_designs import coverage
                        return self.send(200,candidate_receipts.read(lambda:coverage(readings,body)) if body.get('receipt') else coverage(readings,body))
                    if action=='save-design':
                        from comparison_designs import save
                        return self.send(200,save(store,body))
                    if action=='save-members':return self.send(200,theme_groups.save_members(readings,body))
                    if action in ('preview-pair','keep-pair'):return self.send(200,theme_groups.compare_members(readings,body,action=='keep-pair'))
                    if action=='read-months':return self.send(200,readings.months(body))
                    if action=='refresh':return self.send(200,readings.refresh(body))
                    if action=='add-many':return self.send(200,readings.add_many(body))
                    if action in ('remove','restore'):return self.send(200,readings.visibility(body,action=='restore'))
                    if action!='add':raise ValueError('无法识别阅读汇总操作。')
                    return self.send(200,readings.add(body))
                if route in ('/api/compare','/api/compare/related-results','/api/compare/answer'):
                    if body.get('comparison'):
                        relation=comparison_results.comparison(store,body['comparison'])
                        if any(relation[k]!={'id':body.get(k),'revision':body.get(k+'_revision')} for k in ('left','right')):
                            raise ValueError('比较绑定版本与当前选择不一致。')
                        left,right=[store.comparison_input(relation,k)[0] for k in ('left','right')]
                    else:
                        left=store.get(body['left'],body.get('left_revision'));right=store.get(body['right'],body.get('right_revision'))
                    if route.endswith('/related-results'):
                        return self.send(200,pair_evidence.candidates(left,right,catalog,root))
                    if route.endswith('/answer'):return self.send(200,pair_evidence.read(left,right,body,catalog,root))
                    pair_check=planner.compare(left,right)
                    return self.send(200,dict(left=left,right=right,comparison=pair_check,
                                              question=comparison_reading.question(left,right,pair_check)))
                if route=='/api/model-inputs':
                    record=store.get(body['id'],body['revision'])
                    with preparation_slot(root):
                        result=build_bundle(record,catalog,root,include_natural=g59e_scope.supplied(body))
                    return self.send(201,result)
                if route in ('/api/thermal/available','/api/thermal/actual','/api/thermal/drawing',
                             '/api/thermal/curve','/api/thermal/field','/api/thermal/contrast','/api/thermal/difference'):
                    import g58_saved as saved
                    if route=='/api/thermal/available':
                        return self.send(200,saved.choices(root,getattr(self,'thermal_extras',lambda:())()))
                    resolve=getattr(self,'thermal_history',lambda source:root)
                    if route in ('/api/thermal/contrast','/api/thermal/difference'):
                        from g58_contrast import contrast, difference
                        lref,rref=saved.ref(body.get('left')),saved.ref(body.get('right'))
                        query=dict(grain=body.get('grain','day'), start=body.get('start',''), end=body.get('end',''))
                        roots=(resolve(lref),lref,resolve(rref),rref)
                        if route=='/api/thermal/difference':
                            return self.send(200,difference(*roots,metric=body.get('metric'),zones=body.get('zones'),
                                                        offset=body.get('offset',0),**query))
                        if 'room_metric' in body:
                            from g59_room_contrast import read as room_contrast
                            return self.send(200,room_contrast(*roots, metric=body['room_metric'],
                                                               zone=body.get('zone'), **query))
                        return self.send(200,contrast(*roots,zone=body.get('zone','building'),**query))
                    source=saved.ref(body)
                    selected_root=resolve(source)
                    if route=='/api/thermal/drawing':
                        return self.send(200,saved.drawing(selected_root,source))
                    if route=='/api/thermal/curve':
                        return self.send(200,saved.curve(selected_root,body))
                    if route=='/api/thermal/field':
                        return self.send(200,saved.field(selected_root,body))
                    from g58_actual import actual
                    return self.send(200,actual(selected_root,**source))
                if route in ('/api/thermal/catalog','/api/thermal/series'):
                    from g58_results import catalog as inventory,series as series_read
                    reader_root=getattr(self,'thermal_history',lambda ref:root)(body)
                    args=(reader_root,body['batch'],body['index'])
                    if route.endswith('catalog'):return self.send(200,inventory(*args,sha=body.get('sha')))
                    return self.send(200,series_read(*args,body['metric'],body['object_id'],body['grain'],
                                                     day=body.get('day',''),sha=body.get('sha')))
                if route=='/api/thermal/stock':
                    from g58_stock import stock
                    return self.send(200,stock(root,store,catalog,body))
                if route=='/api/thermal/ledger':
                    from g58_ledger import ledger
                    return self.send(200,ledger(root,store,catalog,body))
                if route=='/api/thermal/assess':
                    from g58_arrangement import review_use
                    return self.send(200,review_use(store,catalog,body))
                if route=='/api/thermal/options':
                    from g58_planning import options
                    return self.send(200,options(store.get(body['id'],body['revision']),catalog))
                if route=='/api/thermal/version':
                    from g58_arrangement import save_version
                    return self.send(200,save_version(store,catalog,body))
                if route=='/api/input-preparations':
                    record=store.get(body['id'],body['revision'])
                    return self.send(202,input_jobs.start(record,catalog,body.get('kind','generate'),body.get('bundle_id'),body.get('record_sha256'),body.get('output_contract','monthly_period_v1'),body.get('thermal'),include_natural=g59e_scope.supplied(body)))
                if route=='/api/execution/prepare':
                    with preparation_slot(root):result=preparation_recovery.prepare(root,body['bundle_id'],store,body.get('record'),body.get('separate_from'),body.get('output_contract','monthly_period_v1'),include_natural=g59e_scope.supplied(body))
                    return self.send(200 if result['preparation_reused'] else 201,visible_review(root,result))
                if route=='/api/execution/shared-limit':
                    import shared_dispatch
                    if not start_workers:
                        return self.error(409,'请从已启用计算的工作区修改共享上限。','execution_disabled')
                    if type(body['expected']) is not int:
                        raise ValueError('请刷新共享上限后再应用。')
                    try:
                        state=shared_dispatch.set_limit(root,body['limit'],expected=body['expected'])
                    except (OSError,sqlite3.Error):
                        return self.error(503,'暂时无法写入共享计算目录，请核对该目录后重试。','shared_dispatch_unavailable',retryable=True)
                    return self.send(200,state)
                if route=='/api/execution/resources':return self.send(200,queue.set_policy(body))
                if route=='/api/output-storage/register':return self.send(201,output_storage.register(body.get('path'),body.get('label'),root))
                if route=='/api/output-storage/reuse':return self.send(200,output_storage.register(body.get('path'),body.get('label'),root,reuse=True))
                if route=='/api/output-storage/select':return self.send(200,output_storage.select(body['id'],root))
                if route=='/api/output-storage/check':return self.send(200,output_storage.capture(body['id'],root,True))
                if route=='/api/output-storage/browse':
                    from output_picker import browse
                    return self.send(200,browse(root,body.get('path','')))
                if route in ('/api/independent-rerun/history','/api/independent-rerun/preview','/api/independent-rerun/confirm'):
                    import independent_rerun
                    args=(queue,body['batch'],body['index'])
                    if route.endswith('/history'):
                        return self.send(200,independent_rerun.describe(*args))
                    if route.endswith('/preview'):
                        return self.send(200,independent_rerun.preview(*args))
                    result=independent_rerun.submit(*args,body['after'],body['confirmation'])
                    if not start_workers or not result['reused_submission']:
                        result['startup']=worker_startup()
                    return self.send(201,result)
                if route=='/api/site-recalculation/submit':
                    from site_recalculation import submit
                    result=submit(queue,body['parent'],body['index'],body['attempt'],body['step_minutes'],body.get('purpose','recovery'))
                    result['startup']=worker_startup()
                    return self.send(201,result)
                if route=='/api/site-recalculation/adopt':
                    from site_recalculation import adopt
                    return self.send(200,adopt(queue,body['parent'],body['index'],body['child'],body['result_sha256']))
                if route=='/api/execution/submit':
                    result=queue.submit(body['review_id'],body['plan_sha256'],body.get('destination'),
                                        reuse_sources=body.get('reuse_sources'),coverage_decision=body.get('coverage_decision'))
                    if result.get('pending')!=0 and (not start_workers or not result['reused_submission']):
                        result['startup']=worker_startup()
                    return self.send(201,result)
                if route=='/api/execution/control':
                    # Finish worker interruption recovery BEFORE applying the user's
                    # per-batch resume/retry, otherwise recovery can pause it again.
                    if start_workers and body['action'] in ('resume','retry'):
                        startup=worker_startup()
                        if not startup['ready']:return self.error(503,startup['error'],startup['error_code'],retryable=startup['retryable'])
                    result=queue.control(body['id'],body['action'])
                    return self.send(200,result)
                if route=='/api/execution/job-control':
                    action=body['action']
                    if action=='force_one' and (body.get('confirmed') is not True or body.get('risk_acknowledged') is not True):
                        return self.error(400,'请先阅读风险、勾选已充分了解可能后果，再确认强制启动。','confirmation_required')
                    if action=='force_one' and not start_workers:
                        return self.error(409,'此服务以预览模式启动，无法派发独占任务。请启用计算后台后再申请。','execution_disabled')
                    if start_workers and action in ('force_one','requeue_cancelled'):
                        startup=worker_startup()
                        if not startup['ready']:return self.error(503,startup['error'],startup['error_code'],retryable=startup['retryable'])
                    return self.send(200,queue.control_job(body['id'],body['index'],action))
                if route=='/api/execution/wake':
                    result=worker_startup('此隔离界面未启用计算后台。')
                    return self.send(200,dict(requested=True,**result))
                if route=='/api/comparisons':
                    result=store.save_comparison(body['name'],body['left'],body['right'],body['metric'])
                    return self.send(200 if result['reused_comparison'] else 201,dict(**result['comparison'],reused_comparison=result['reused_comparison']))
                if route=='/api/verify':
                    from verification import verify_catalog
                    result=verify_catalog(catalog)
                    write_json(root/'verification/acceptance.json',result,root)
                    return self.send(200,result)
                return self.error(404,'该阶段没有此操作入口。','stage_action_unsupported')
            except PreparationBusy as error:
                return self.error(400,str(error),'preparation_busy',retryable=True,active_job_id=error.job_id)
            except Conflict as error:return self.error(409,str(error),'version_conflict')
            except MissingResource as error:return self.error(404,str(error),'resource_not_found')
            except preparation_recovery.InvalidInputBundle as error:return self.error(409,str(error),'input_bundle_invalid')
            except KeyError as error:return self.error(400,'缺少有效参数：'+str(error),'missing_parameter')
            except ResultChanged as error:return self.error(400,str(error),'result_changed',retryable=True)
            except (ValueError,TypeError,AttributeError) as error:return self.error(400,str(error),'invalid_request')
            except Exception:
                print(now(),'请求',getattr(self,'panel_trace','—'),route,traceback.format_exc(),file=sys.stderr,flush=True)
                if urlparse(self.path).path=='/api/preview':
                    return self.error(500,'算例范围核对失败。可以重试；若再次失败，请查看工作区服务日志。','server_error')
                return self.error(500,'工作区未能完成这次操作。请查看服务日志及当前记录。','server_error')
    server=WorkbenchHTTPServer(('127.0.0.1',port),Handler)
    server.daemon_threads=True
    try:panel.attach(server)
    except Exception:
        panel.close();server.server_close()
        raise
    server.panel=panel
    if start_workers:
        observer=disk_sampling.Sampler(root)
        try:observer.start()
        except Exception as error:observer.last_error='磁盘采样未启动：'+str(error)
    server.disk_observer=observer
    close_server=server.server_close
    def close_with_inspections():
        retentions.close()
        calibrations.close()
        try:
            inspections.close();daily_inspections.close();input_jobs.close();bulk_reviews.close();result_reviews.close();set_runs.close();close_server()
        finally:panel.close()
    server.server_close=close_with_inspections
    return server

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--port',type=int);args=parser.parse_args()
    server=make_server(port=args.port,start_workers=True)
    write_json(ROOT/'data/service.json',dict(pid=os.getpid(),port=server.server_port,root=str(ROOT),started=now()))
    print(f'Building Workbench Next http://127.0.0.1:{server.server_port}',flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:
        if server.disk_observer:server.disk_observer.stop()
        server.server_close()
