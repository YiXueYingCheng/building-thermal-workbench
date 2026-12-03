"""Cooperative, workspace-scoped shutdown for the HTTP service and its queue."""
from contextlib import contextmanager
import hmac
import msvcrt
import os
import secrets
import threading
import time
import uuid

from foundation import now, owned, read_json, write_json

PREFIX = '/api/control-panel/'
OBSERVE = {'/api/health', PREFIX + 'status'}


def operation_name(route):
    for pattern, label in (('export', '导出文件'), ('input', '模型输入'), ('review', '复核'),
                           ('budget', '计算预算'), ('preview', '核对预览'), ('import', '导入'),
                           ('comparison', '读取对照'), ('execution', '计算队列'),
                           ('storage', '存储管理'), ('deletion', '方案清理')):
        if pattern in route:
            return label
    return '工作台请求'


class PanelService:
    def __init__(self, root, queue, observations, enabled, version):
        self.root, self.queue, self.observations = root, queue, observations
        self.enabled, self.version = enabled, version
        self.phase = 'online'
        self.lock = threading.RLock()
        self.requests = {}
        self.instance = uuid.uuid4().hex
        self.secret = secrets.token_urlsafe(32)
        self.guard = None
        self.problem = ''
        self.notice_path = root/'data/control-panel/notices.json'
        self.notices = {}
        if self.notice_path.is_file():
            try:
                notices = read_json(self.notice_path)
                if not isinstance(notices,dict) or not all(isinstance(v,dict) for v in notices.values()):
                    raise ValueError('提醒格式无效。')
                self.notices = notices
            except (ValueError,OSError) as exc:
                self.problem = '上次的面板提醒未能读取。'+str(exc)

    def attach(self, server):
        self.server = server
        folder = owned(self.root/'data/control-panel', self.root)
        folder.mkdir(exist_ok=True)
        if self.enabled:
            guard = (folder/'service.lock').open('a+b')
            try:
                guard.seek(0)
                msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                guard.close()
                raise ValueError('此工作区已有服务持有控制权。请打开原工作区的面板。') from None
            self.guard = guard
            self.set_gate(None)
        write_json(folder/f'session-{server.server_port}.json',
                   dict(instance=self.instance, secret=self.secret, root=str(self.root)), self.root)

    def close(self):
        if self.guard:
            self.guard.close()
            self.guard = None

    def set_gate(self, phase):
        with self.queue.db() as db:
            if phase:
                db.execute("INSERT OR REPLACE INTO settings VALUES ('panel_shutdown',?)", (phase,))
            else:
                db.execute("DELETE FROM settings WHERE key='panel_shutdown'")

    def authorized(self, headers):
        return (not headers.get('Origin') and headers.get('X-Panel-Instance') == self.instance and
                hmac.compare_digest(headers.get('X-Panel-Key','').encode(), self.secret.encode()))

    @contextmanager
    def request(self, route):
        ident = uuid.uuid4().hex
        with self.lock:
            if self.phase != 'online':
                raise ValueError('平台正在等待当前操作完成后关闭。可在控制面板撤销等待。')
            self.requests[ident] = dict(source='网页', id=ident, name=operation_name(route),
                                        stage=route, started=now())
        try:
            yield
        finally:
            with self.lock:
                self.requests.pop(ident, None)

    def notice(self, key, message, route, *, source='网页', name=None, http_status=None, error_code=None):
        with self.lock:
            if message:
                self.notices[key] = dict(source=source, id=key, name=name or operation_name(route),
                                         message=str(message)[:1200], updated=now())
                if source=='网页' and http_status is not None:
                    self.notices[key].update(route=route,http_status=http_status,error_code=error_code)
            elif self.notices.pop(key, None) is None:
                return
            self.notices = dict(list(self.notices.items())[-30:])
            try:
                write_json(self.notice_path, self.notices, self.root)
            except OSError as exc:
                self.problem = '提醒无法保存到磁盘。'+str(exc)

    def agent_notice(self, body):
        task = body.get('task_id')
        name = body.get('name')
        state = body.get('state')
        message = body.get('message', '')
        if not isinstance(task,str) or not 1 <= len(task.strip()) <= 120:
            raise ValueError('请提供有效的 Agent 任务编号。')
        if not isinstance(name,str) or not 1 <= len(name.strip()) <= 160:
            raise ValueError('请提供任务名称。')
        if state not in ('error','resolved') or not isinstance(message,str) or len(message)>1200 or (state=='error' and not message.strip()):
            raise ValueError('请提供错误说明，或标记该任务已经恢复。')
        self.notice('agent/'+task, message if state=='error' else None, '', source='Agent', name=name)
        return dict(task_id=task,state=state)

    def snapshot(self):
        with self.lock:
            result = self.observations.read()
            result['operations'].extend(dict(r) for r in self.requests.values())
            result['alerts'].extend(self.notices.values())
            if self.problem:
                result['alerts'].append(dict(source='控制面板', id='monitor', message=self.problem))
            return dict(root=str(self.root), instance=self.instance, version=self.version, pid=os.getpid(),
                        enabled=self.enabled, phase=self.phase, observed=now(), **result)

    def command(self, action):
        if not self.enabled:
            raise ValueError('当前是核对专用服务，控制面板只提供查看。')
        with self.lock:
            if action == 'cancel':
                if self.phase != 'waiting':
                    raise ValueError('当前已结束等待阶段。')
                self.set_gate(None)
                self.phase = 'online'
                self.problem = ''
            elif action == 'stop':
                if self.phase == 'online':
                    self.set_gate('waiting')
                    self.phase = 'waiting'
                    self.drain_id = uuid.uuid4().hex
                    threading.Thread(target=self.drain, args=(self.drain_id,), name='workbench-shutdown', daemon=True).start()
            else:
                raise ValueError('未知的控制面板操作。')
            return dict(phase=self.phase)

    def drain(self, ident):
        while True:
            time.sleep(.4)
            try:
                with self.lock:
                    if self.phase == 'online' or self.drain_id != ident:
                        return
                    if self.requests:
                        continue
                    state = self.observations.read()
                    worker = state['worker']
                    if self.phase == 'waiting':
                        if state['operations'] or worker.get('active') and worker.get('alive') is not False:
                            continue
                        if worker and worker['alive'] is not False:
                            if not worker.get('online') or not worker.get('cooperative_stop'):
                                self.problem = '正在等待计算后台确认身份和心跳。可撤销等待并查看后台日志。'
                                continue
                        self.set_gate('closing')
                        self.phase = 'closing'
                        self.problem = ''
                    if worker and worker['alive'] is not False:
                        continue
                    break
            except Exception as exc:
                with self.lock:
                    self.problem = '未能确认所有任务已结束，将继续核对。'+str(exc)
        self.server.shutdown()
