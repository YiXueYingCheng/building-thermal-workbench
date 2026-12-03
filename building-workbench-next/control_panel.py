"""Windows desktop control panel. Closing this window only closes the observer."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from queue import Empty, SimpleQueue
import sqlite3
import threading
import tkinter as tk
from tkinter import font as tkfont, messagebox, ttk
import webbrowser

from foundation import now, read_json, write_json
from panel_activity import HostActivity, activity_caption
from panel_client import Workspace
from panel_display import enable_monitor_scaling, fit_geometry, monitor, window_size


def stamp(value):
    if isinstance(value,(float,int)):
        return datetime.fromtimestamp(value).strftime('%H:%M:%S')
    return (value or '')[11:19]


def elapsed(started):
    if not started:
        return ''
    try:
        seconds = max(0, int(datetime.now().astimezone().timestamp()-datetime.fromisoformat(started).timestamp()))
    except (TypeError,ValueError):
        return ''
    return f'{seconds//3600:d}:{seconds//60%60:02d}:{seconds%60:02d}'


def queue_caption(state):
    pending = state.get('pending')
    if pending is None:
        return ''
    worker = state.get('worker',{})
    parts = [f'排队 {pending} 项']
    if state.get('phase') != 'online':
        return ' · '.join(parts)
    shared = state.get('shared_dispatch') or {}
    if shared.get('unavailable'):
        parts.append('共享名额待核对')
    elif shared.get('enabled'):
        parts.append(f"同组占用 {shared['used']}/{shared['limit']} 路")
    paused = state.get('paused_pending',0)
    if paused:
        parts.append(f'{paused} 项随批次暂停，可在计算队列继续')
        if paused == pending:
            return ' · '.join(parts)
    waiting = state.get('dispatch_wait')
    if waiting and worker.get('online'):
        name = ' · '.join(filter(None,(waiting.get('city'),waiting.get('name'))))
        parts.append(f'等待派发 · {name}' if name else '等待派发')
        parts.append(waiting['reason'])
        for label,required,available in [('可用内存','required_available_gib','available_gib'),
                                         ('系统可提交内存','required_commit_gib','available_commit_gib')]:
            need, free = waiting.get(required), waiting.get(available)
            if need is not None and free is not None and need > free:
                gap = need-free
                amount = f'约 {gap:.2f} GiB' if gap>=.01 else '不足 0.01 GiB'
                parts.append(f'{label}尚差{amount}')
    elif worker.get('online') and worker.get('reason'):
        parts.append(worker['reason'])
    elif pending and state.get('enabled') and not worker.get('online'):
        parts.append('等待计算后台就绪')
    return ' · '.join(parts)


def case_fields(row, historical=False):
    period = row.get('period')
    window = '尚未取得'
    if period and len(period)==4:
        window = f'{period[0]}月{period[1]}日 至 {period[2]}月{period[3]}日'
    minutes = row.get('step_minutes')
    step = f'方案 {minutes} 分钟' if minutes else '尚未取得'
    observed = row.get('observed_steps')
    if type(observed) is int and observed > 0:
        step += f' · 引擎实测 {60/observed:g} 分钟'
    sim_date = row.get('simulation_date')
    if sim_date:
        progress = row.get('date_source','最近报告')+' '+sim_date
    elif row.get('warmup_day'):
        progress = f'正在预热，已记录 {row["warmup_day"]} 个预热日'
    elif row.get('engine_warmup_day'):
        progress = f'引擎日志报告预热第 {row["engine_warmup_day"]} 天'
    else:
        progress = '尚无正式期日期记录'
    sample = row.get('sample',{})
    def number(key,unit):
        value = sample.get(key)
        if value is None:
            return '待采样'
        return f'{value:.2f} {unit}'
    seconds = sample.get('elapsed_seconds')
    duration = str(timedelta(seconds=int(seconds))) if seconds is not None else (
        '暂无采样' if historical else elapsed(row.get('started')))
    return [('地点',row.get('city') or '尚未取得'),('模拟时段',window),('求解步长',step),
            ('模拟日期',progress),('算例 CPU（占整机）',number('percent','%')),
            ('驻留内存',number('working_gib','GiB')),('峰值驻留内存',number('peak_working_gib','GiB')),
            ('提交内存',number('commit_gib','GiB')),('已用时长',duration),
            ('引擎进程',str(row.get('pid') or '等待启动'))]



def full_stamp(value):
    if isinstance(value,(int,float)):
        return datetime.fromtimestamp(value).strftime('%Y-%m-%d %H:%M:%S') if value else ''
    return (value or '')[:19].replace('T',' ')


def heartbeat_label(value):
    if not value:
        return '尚无心跳'
    try:
        seconds=int(datetime.now().astimezone().timestamp()-datetime.fromisoformat(value).timestamp())
    except (TypeError,ValueError):
        return '心跳时间待核对'
    if seconds<0:
        return '心跳时间待核对'
    for unit,length in [('天',86400),('小时',3600),('分钟',60),('秒',1)]:
        if seconds>=length or length==1:
            return f'上次心跳 {seconds//length} {unit}前'


def compute_status(state):
    w=state.get('worker',{})
    if w.get('online'):
        if any(r.get('source')=='计算后台' for r in state.get('operations',[])):
            return '计算中','ok'
        pending=state.get('pending',0)
        if pending and state.get('paused_pending')==pending:
            return '队列已暂停','wait'
        if pending:
            return '等待派发','wait'
        return '计算后台在线 · 空闲','ok'
    if not w or w.get('alive') is False:
        return ('计算后台未运行','idle') if state.get('phase') else ('计算后台待核对','wait')
    if w.get('alive') and w.get('stale'):
        return '计算后台心跳过期','error'
    return '计算后台状态待核对','wait'


@dataclass
class PanelRow:
    key: str
    cells: tuple
    detail: str
    action: str = ''
    target: dict | None = None
    metrics: tuple = ()


def panel_rows(state, messages=(), historical=False):
    rows={k:[] for k in ('tasks','budgets','alerts','requests')}
    for r in state.get('operations',[]):
        name=' · '.join(filter(None,(r.get('city'),r.get('name')))) or r['source']
        progress=f'{r["completed"]} / {r["total"]}' if r.get('completed') is not None and r.get('total') is not None else '—'
        fields=tuple(case_fields(r,historical)) if r['source']=='计算后台' else ()
        timing=full_stamp(r.get('updated')) or '暂无记录'
        lines=[name,r['source']+' · '+r.get('stage',''),f'最近更新 {timing}']
        if r.get('started'):
            lines.append('开始时间 '+full_stamp(r['started']))
        lines.extend(label+'  '+value for label,value in fields)
        target=dict(panel='case',batch=r['batch'],index=r['idx']) if r.get('batch') and r.get('idx') is not None else None
        rows['tasks'].append(PanelRow(r['id'],(name,r.get('stage',''),progress,stamp(r.get('updated')) or '—'),
                                     '\n'.join(lines),'查看队列记录' if target else '',target,fields))
    for r in state.get('prepared',[]):
        name=r.get('name') or '已准备的清单'
        count=r.get('total')
        if count is None:count='—'
        date=full_stamp(r.get('updated')) or '—'
        rows['budgets'].append(PanelRow(r['id'],(name,count,date),f'{name}\n待确认提交 · {count} 个算例 · {date}\n预算编号  {r["id"]}',
                                       '查看这份预算',dict(panel='budget',review=r['id'])))
    for r in state.get('alerts',[]):
        message=r.get('message','')
        source=r.get('source','提醒')
        key=source+'/'+str(r.get('id') or message)
        date=full_stamp(r.get('updated'))
        name=r.get('name') or source
        if source=='网页':
            reason=message
            if message.startswith('缺少有效参数：'):
                field=message.partition('：')[2].strip("'")
                reason=f'请求缺少参数 {field}，该次操作未执行。'
            request_info=' · '.join(str(v) for v in (r.get('route'),r.get('http_status'),r.get('error_code')) if v)
            rows['requests'].append(PanelRow(key,(name,reason,date),'\n'.join(filter(None,(name+' · '+date,reason,request_info)))))
            # Legacy notices have no HTTP status. They describe a past request.
            if (r.get('http_status') or 0)<500:continue
        status={'failed':'执行失败','review':'待复核','interrupted':'计算中断'}.get(r.get('status'),source)
        reason=message
        if status=='待复核' and reason=='请在计算队列查看复核记录。':
            reason='需查看该地点的核验依据后决定是否采用'
        detail='\n'.join(filter(None,(name,status+' · '+reason,date)))
        target=None
        if source=='算例记录':
            batch,sep,index=str(r.get('id','')).rpartition('/')
            if sep and index.isdecimal():target=dict(panel='case',batch=batch,index=index)
        elif source in ('计算调度','结果保存位置','计算后台'):
            target=dict(panel='queue')
        action=('查看复核记录' if status=='待复核' else '查看算例详情') if source=='算例记录' else '打开计算队列'
        city=r.get('city')
        record=r.get('record') or (name.removesuffix(' · '+city) if city else name)
        subject='  ·  '.join(filter(None,(city,record))) if city else name
        rows['alerts'].append(PanelRow(key,(subject,status,reason),detail,action if target else '',target))
    for message in dict.fromkeys(m for m in messages if m):
        rows['alerts'].insert(0,PanelRow('面板/'+message,('本端连接','需核对',message),message))
    return rows

class Panel:
    def __init__(self, window, workspace):
        self.window, self.workspace = window, workspace
        self.host_activity = HostActivity(workspace.root)
        self.mail = SimpleQueue()
        self.link_results = SimpleQueue()
        self.opening_link = False
        self.busy = False
        self.pending_click = None
        self.state = {}
        self.last = {}
        self.problem = ''
        self.detail = ''
        self.note_contents = {}
        self.detail_selection = None
        self.prefs = workspace.root/'data/control-panel/desktop.json'
        try:
            prefs = read_json(self.prefs)
        except (ValueError,OSError):
            prefs = {}
        if prefs.get('root') == str(workspace.root):
            self.last = prefs.get('last',{})
        self.restore_expanded = set(prefs.get('expanded',[])) if prefs.get('root')==str(workspace.root) else set()
        window.title(f'工作台控制面板 · {workspace.port}')
        geometry = prefs.get('geometry','') if prefs.get('root')==str(workspace.root) else ''
        if geometry:
            window.geometry(geometry)
            window.update_idletasks()
        self.dpi, self.work_area = monitor(window)
        work = self.work_area
        minimum, size = window_size(self.dpi,work,geometry,prefs.get('dpi',96))
        window.minsize(*minimum)
        position = (window.winfo_x(),window.winfo_y()) if geometry else None
        window.geometry(fit_geometry(size,work,self.dpi,position))
        window.configure(bg='#f3f5f2')
        self.font = tkfont.Font(window,family='Microsoft YaHei UI')
        self.heading_font = tkfont.Font(window,family='Microsoft YaHei UI',weight='bold')
        self.title_font = tkfont.Font(window,family='Microsoft YaHei UI',weight='bold')
        style = self.style = ttk.Style(window)
        style.theme_use('clam')
        style.configure('TFrame',background='#f3f5f2')
        style.configure('TLabel',background='#f3f5f2',foreground='#21382e')
        style.configure('.',font=self.font)
        style.configure('Section.TLabel',font=self.heading_font)
        style.configure('Treeview',fieldbackground='#ffffff',background='#ffffff')
        style.configure('Treeview.Heading',padding=5)
        page = self.page = ttk.Frame(window)
        page.pack(fill='both',expand=True)
        page.columnconfigure(0,weight=1)
        self.title = tk.StringVar(value='正在连接工作台…')
        ttk.Label(page,textvariable=self.title,font=self.title_font).grid(sticky='w')
        self.location = ttk.Label(page,text=f'端口 {workspace.port}')
        self.location.grid(row=0,column=1,sticky='e')
        self.status = tk.StringVar(value='正在读取计算后台状态…')
        self.status_line = ttk.Label(page,textvariable=self.status,font=self.heading_font)
        self.status_line.grid(row=1,columnspan=2,sticky='ew',pady=(3,0))
        summary = ttk.Frame(page)
        summary.grid(row=2,columnspan=2,sticky='ew',pady=(2,6))
        summary.columnconfigure(0,weight=1)
        self.queue_line = ttk.Label(summary)
        self.queue_line.grid(row=0,columnspan=2,sticky='ew')
        self.host_line = ttk.Label(summary,text='正在读取整机 EnergyPlus 活动…')
        self.host_line.grid(row=1,column=0,sticky='ew')
        self.host_button = ttk.Button(summary,text='查看进程',command=lambda:self.show_tab('host'))
        self.host_button.grid(row=1,column=1,padx=(6,0),sticky='e')
        self.toolbar = ttk.Frame(page)
        self.toolbar.grid(row=3,columnspan=2,sticky='ew',pady=(0,6))
        self.buttons = {}
        self.actions = ()
        for name,label in [('start','启动平台'),('open','打开工作台'),('queue','打开计算队列'),
                           ('wake','启动计算后台'),('stop','停止本端服务…'),('cancel','取消停止请求')]:
            self.buttons[name]=ttk.Button(self.toolbar,text=label,command=lambda n=name:self.click(n))
        self.buttons['stop'].configure(style='Stop.TButton')
        self.tabs=ttk.Notebook(page)
        self.tabs.grid(row=4,columnspan=2,sticky='nsew')
        page.rowconfigure(4,weight=1)
        self.tables={}
        self.records={}
        self.columns={}
        self.updated_labels={}
        self.tab_names={'tasks':'进行中','budgets':'待确认预算','alerts':'需要处理','requests':'请求记录','host':'整机进程','runtime':'运行详情'}
        self.view_keys=tuple(self.tab_names)
        self.add_list('tasks',[('stage','阶段',170),('progress','已完成 / 总数',105),('time','最近更新',90)],'任务 / 地点')
        self.add_list('budgets',[('total','算例数',75),('time','准备时间',135)],'方案')
        self.add_list('alerts',[('type','状态',82),('reason','原因摘要',235)],'地点 / 对象')
        self.add_list('requests',[('reason','请求说明',240),('time','记录时间',145)],'请求')
        self.add_list('host',[('pid','进程号',94),('cpu','CPU（占整机）',135),('rss','驻留内存',110)],'进程来源')
        self.runtime=self.text_tab('runtime')
        detail_box=self.detail_box=ttk.Frame(page)
        detail_box.grid(row=5,columnspan=2,sticky='ew',pady=(6,2))
        self.selection_detail=tk.Text(detail_box,height=3,width=1,wrap='char',relief='flat',
                                      font=self.font,padx=8,pady=4,state='disabled',takefocus=True)
        detail_scroll=ttk.Scrollbar(detail_box,command=self.selection_detail.yview)
        def detail_scrolled(first,last):
            if float(first)>0 or float(last)<1:
                detail_scroll.pack(side='right',fill='y',before=self.selection_detail)
            else:
                detail_scroll.pack_forget()
            detail_scroll.set(first,last)
        self.selection_detail.configure(yscrollcommand=detail_scrolled)
        self.selection_detail.pack(fill='both',expand=True)
        footer=ttk.Frame(page)
        footer.grid(row=6,columnspan=2,sticky='ew')
        footer.columnconfigure(2,weight=1)
        self.goto=ttk.Button(footer,text='查看所选记录',command=self.follow)
        self.goto.grid(row=0,column=0,sticky='w')
        self.copy_row=ttk.Button(footer,text='复制所选',command=self.copy_selected)
        self.copy_row.grid(row=0,column=1,sticky='w',padx=4)
        self.copy=ttk.Button(footer,text='复制诊断',command=self.copy_details)
        self.copy.grid(row=0,column=3,sticky='e')
        window.protocol('WM_DELETE_WINDOW', self.close)
        self.table=self.tables['tasks']
        saved=prefs if prefs.get('root')==str(workspace.root) else {}
        self.restore_views=dict(saved.get('views') or {})
        self.default_tab=saved.get('tab')
        self.choose_initial_tab=True
        self.tabs.bind('<ButtonPress-1>',self.selected_by_user,add='+')
        self.tabs.bind('<KeyPress>',self.selected_by_user,add='+')
        self.tabs.bind('<<NotebookTabChanged>>',self.on_select)
        if self.default_tab in self.view_keys:
            self.tabs.select(self.view_keys.index(self.default_tab))
        self.update_scale()
        self.layout_timer=None
        self.timer=self.click_timer=None
        window.bind('<Configure>',self.schedule_layout)
        self.poll()
        self.link_timer=self.window.after(150,self.receive_link)

    def text_tab(self,key):
        pane=ttk.Frame(self.tabs)
        self.tabs.add(pane,text=self.tab_names[key])
        pane.columnconfigure(0,weight=1)
        pane.rowconfigure(0,weight=1)
        box=tk.Text(pane,width=1,height=3,wrap='none',state='disabled',font=self.font,
                    padx=10,pady=8,relief='flat')
        scroll=ttk.Scrollbar(pane,command=box.yview)
        scroll.grid(row=0,column=1,sticky='ns')
        horizontal=ttk.Scrollbar(pane,orient='horizontal',command=box.xview)
        horizontal.grid(row=1,column=0,sticky='ew')
        box.configure(yscrollcommand=scroll.set,xscrollcommand=horizontal.set)
        box.grid(row=0,column=0,sticky='nsew')
        return box

    def selected_by_user(self,event=None):
        self.choose_initial_tab=False

    def show_tab(self,key):
        self.choose_initial_tab=False
        self.tabs.select(self.view_keys.index(key))

    def add_list(self,key,columns,title):
        pane=ttk.Frame(self.tabs)
        self.tabs.add(pane,text=self.tab_names[key])
        pane.columnconfigure(0,weight=1)
        pane.rowconfigure(0,weight=1)
        table=ttk.Treeview(pane,columns=[c for c,_,_ in columns],show=('tree','headings'),
                           height=3,selectmode='browse')
        table.grid(row=0,column=0,sticky='nsew')
        self.tables[key]=table
        self.records[key]={}
        self.columns[key]=[('#0',title,225),*columns]
        for col,label,_ in self.columns[key]:
            table.heading(col,text=label)
        for direction in ('vertical','horizontal'):
            vertical=direction=='vertical'
            bar=ttk.Scrollbar(pane,orient=direction,command=table.yview if vertical else table.xview)
            bar.grid(row=0 if vertical else 1,column=1 if vertical else 0,sticky='ns' if vertical else 'ew')
            table.configure(**{('yscrollcommand' if vertical else 'xscrollcommand'):bar.set})
        table.bind('<<TreeviewSelect>>',self.on_select)
        table.bind('<Return>',self.follow)
        table.bind('<Double-Button-1>',lambda e:self.follow() if table.identify_region(e.x,e.y) in ('tree','cell') and 'indicator' not in table.identify_element(e.x,e.y) else None)
        table.bind('<Control-c>',self.copy_selected)

    def update_scale(self):
        px=lambda n:round(n*self.dpi/96)
        self.window.tk.call('tk','scaling',self.dpi/72)
        for font,pixels in ((self.font,15),(self.heading_font,17),(self.title_font,24)):
            font.configure(size=-px(pixels))
        self.page.configure(padding=px(14))
        self.style.configure('Treeview',font=self.font,rowheight=self.font.metrics('linespace')+px(8))
        self.style.configure('Treeview.Heading',font=self.heading_font,padding=px(4))
        self.style.configure('TNotebook.Tab',font=self.font,padding=(px(6),px(4)))
        self.style.configure('TButton',font=self.font,width=0,padding=(px(9),px(5)))
        self.style.configure('Stop.TButton',foreground='#813e39')
        for key,columns in self.columns.items():
            for col,label,width in columns:
                self.tables[key].column(col,width=px(width),minwidth=px(65),stretch=col in ('#0','stage','reason'))
    def schedule_layout(self, event):
        if event.widget is self.window:
            if self.layout_timer is not None:
                self.window.after_cancel(self.layout_timer)
            self.layout_timer = self.window.after(60,self.layout)

    def layout(self):
        self.layout_timer = None
        dpi,work = monitor(self.window)
        if self.dpi != dpi or self.work_area != work:
            old_dpi = self.dpi
            self.dpi = dpi
            self.work_area = work
            geometry = self.window.geometry()
            minimum,size = window_size(dpi,work,geometry,dpi)
            self.window.minsize(*minimum)
            if self.window.state()=='normal' and size!=(self.window.winfo_width(),self.window.winfo_height()):
                position = (self.window.winfo_x(),self.window.winfo_y())
                self.window.geometry(fit_geometry(size,work,dpi,position))
            if old_dpi != dpi:
                self.update_scale()
        width = max(90,self.page.winfo_width()-round(28*self.dpi/96))
        self.queue_line.configure(wraplength=width)
        self.host_line.configure(wraplength=max(90,width-self.host_button.winfo_reqwidth()-10))
        self.status_line.configure(wraplength=width)
        self.arrange_buttons(width)

    def arrange_buttons(self, width):
        used = row = col = 0
        gap = round(6*self.dpi/96)
        for key in self.actions:
            btn = self.buttons[key]
            need = btn.winfo_reqwidth()+gap
            if used and used+need>width:
                row, col, used = row+1, 0, 0
            btn.grid(row=row,column=col,sticky='w',padx=(0,gap),pady=(0,2))
            used += need
            col += 1

    def begin(self, action):
        if self.busy:
            return
        self.busy = True
        if action != 'poll':
            self.problem = ''
            self.status.set({'start':'正在启动平台…','wake':'正在启动计算后台…','stop':'正在请求安全关闭…',
                             'cancel':'正在恢复接收任务…'}[action])
            for btn in self.buttons.values():
                btn.state(['disabled'])
        instance = self.state.get('instance')
        def task():
            error=''
            try:
                if action == 'start':
                    state = self.workspace.start()
                elif action == 'wake':
                    state = self.workspace.wake(instance)
                else:
                    if action != 'poll':
                        self.workspace.command(action,instance)
                    state = self.workspace.snapshot()
            except Exception as exc:
                state,error={},str(exc)
            try:
                state['host_activity']=self.host_activity.sample()
            except Exception as exc:
                state['host_activity']={'processes':None,'error':str(exc)}
            self.mail.put((action,state,error))
        threading.Thread(target=task,daemon=True).start()

    def poll(self):
        self.begin('poll')
        self.timer=self.window.after(100,self.receive)

    def receive(self):
        try:
            action, state, error = self.mail.get_nowait()
        except Empty:
            self.timer=self.window.after(100,self.receive)
            return
        self.busy = False
        self.state = state
        if error and action != 'poll':
            self.problem = error
        if state.get('instance'):
            self.last = {k:v for k,v in state.items() if k!='host_activity'}
        self.draw(error)
        self.timer = self.window.after(1800,self.poll)
        if self.pending_click:
            name, previous = self.pending_click
            self.pending_click = None
            if previous == state.get('instance') and not self.buttons[name].instate(['disabled']):
                self.click_timer=self.window.after_idle(lambda:self.click(name))

    def click(self,action):
        if action in ('open','queue') and self.state.get('phase')=='online':
            if action=='open':
                webbrowser.open(self.workspace.url)
            else:
                scope='paused' if self.state.get('paused_pending') else 'all'
                self.open_target(dict(panel='queue',scope=scope))
            return
        if self.busy:
            self.pending_click = (action,self.state.get('instance'))
            return
        self.window.after_cancel(self.timer)
        if action == 'stop' and not messagebox.askokcancel('停止本端服务',
                f'停止端口 {self.workspace.port} 的网页服务与计算后台？当前有 {len(self.state.get("operations",[]))} 项操作，{self.state.get("pending",0)} 项排队。请先保存网页编辑。\n\n'
                '等待已开始的计算和文件操作完成，排队项保留。等待期间可以撤销。',parent=self.window):
            self.timer = self.window.after(0,self.poll)
            return
        self.begin(action)
        self.timer=self.window.after(100,self.receive)

    def draw(self,error):
        live=self.state
        phase=live.get('phase','unknown')
        label={'online':'网页服务在线','waiting':'服务等待安全停止','closing':'服务正在停止',
               'offline':'网页服务已停止','unknown':'网页连接待核对'}[phase]
        self.title.set(label+'    '+live.get('version',''))
        worker=live.get('worker',{})
        heading,tone=compute_status(live)
        self.status.set('●  '+heading+'    ·    '+heartbeat_label(worker.get('heartbeat')))
        colors={'ok':'#326450','wait':'#92601d','error':'#923f34','idle':'#666666'}
        self.status_line.configure(foreground=colors[tone])
        queue=queue_caption(live)
        self.queue_line.configure(text=queue or '等待读取队列')
        host=live.get('host_activity') or {}
        host_text,host_warning=activity_caption(host,live)
        self.host_line.configure(text=host_text,foreground=colors['wait'] if host_warning else '#21382e')
        enabled={'open':phase=='online','queue':phase=='online','start':phase=='offline',
                 'wake':phase=='online' and live.get('enabled') and not worker.get('online') and
                        (not worker.get('pid') or worker.get('alive') is False),
                 'stop':phase=='online' and live.get('enabled'),'cancel':phase=='waiting'}
        actions=tuple(key for key in self.buttons if enabled[key])
        for key,btn in self.buttons.items():
            btn.state(['!disabled' if enabled[key] else 'disabled'])
            if key not in actions and key in self.actions:btn.grid_remove()
        if actions!=self.actions:
            self.actions=actions
            self.arrange_buttons(max(90,self.toolbar.winfo_width()))
        data=live if live.get('instance') else self.last
        historical=data is not live and bool(data)
        messages=[error,self.problem]
        if phase in ('offline','unknown') and worker.get('alive') is not False and worker.get('pid'):
            messages.append('网页已失联，计算后台可能仍在运行。请核对最近心跳。')
        rows=panel_rows(data,messages,historical)
        rows['host']=[]
        if host.get('processes') is None and self.tables['host'].get_children():
            table=self.tables['host']
            selection=table.selection()
            self.restore_views['host']=dict(selected=selection[0] if selection else '',
                                            y=table.yview()[0],x=table.xview()[0])
        for proc in host.get('processes') or []:
            source={'local':'本端','other':'其他工作台','unknown':'来源未确认'}[proc['owner']]
            if proc.get('port'):source+=f' · {proc["port"]}'
            pid=proc['pid']
            cpu='未知' if proc['cpu'] is None else f'{proc["cpu"]:.1f}%'
            rss='未知' if proc['rss'] is None else f'{proc["rss"]:.3f} GiB'
            detail=f'{source} · EnergyPlus · PID {pid}\nCPU（占整机） {cpu}    驻留内存 {rss}'
            if proc['workspace']:detail+='\n工作目录  '+proc['workspace']
            rows['host'].append(PanelRow(f'{pid}/{proc["born"]}',(source,pid,cpu,rss),detail))
        legacy='case_alert_count' not in data
        cases=sum(r.get('source')=='算例记录' for r in data.get('alerts',[]))
        hidden=max(0,data.get('case_alert_count',cases)-cases)
        if hidden or (legacy and cases>=12):
            more=f'另有 {hidden} 条算例记录' if hidden else '旧服务仅返回最近 12 条算例记录'
            rows['alerts'].append(PanelRow('all-cases',('其他算例','查看全部',more),more,'查看全部队列记录',
                                           dict(panel='queue',scope='attention')))
        self.counts={key:len(items) for key,items in rows.items()}
        for key,items in rows.items():
            count=self.counts[key]
            suffix=str(count)
            if key=='alerts' and hidden:suffix=f'{count-1} / {count-1+hidden}'
            elif key=='alerts' and legacy and cases>=12:suffix='最近记录'
            elif key=='budgets' and legacy and count==4:suffix='最近 4 份'
            if key=='host' and host.get('processes') is None:suffix='未知'
            prefix='上次' if historical and key!='host' else ''
            if key=='alerts' and count:prefix='⚠ '+prefix
            self.tabs.tab(self.view_keys.index(key),text=f'{prefix}{self.tab_names[key]}（{suffix}）')
            self.sync_table(key,items)
        if self.choose_initial_tab and (data.get('instance') or historical):
            self.choose_initial_tab=False
            if self.default_tab not in ('runtime','host') and not rows.get(self.default_tab):
                self.default_tab=next((k for k in ('alerts','budgets','tasks') if rows[k]),self.default_tab)
            if self.default_tab not in self.view_keys:self.default_tab='tasks'
            self.tabs.select(self.view_keys.index(self.default_tab))
        runtime='\n'.join([f'服务版本  {data.get("version") or "尚未取得"}',f'端口  {self.workspace.port}',
                          f'工作目录  {self.workspace.root}',f'网页服务  {dict(online="在线",waiting="等待安全停止",closing="正在停止",offline="已停止",unknown="连接待核对")[phase]}',
                          f'计算后台  {heading.removeprefix("计算后台")}',f'心跳时间  {full_stamp(worker.get("heartbeat")) or "暂无"}',
                          f'最后观测  {full_stamp(data.get("observed")) or "暂无"}'])
        if historical:runtime+='\n任务、预算和提醒使用上次成功读取的记录。'
        self.set_text(self.runtime,runtime)
        sections=[runtime,queue,host_text,host.get('error','')]
        for key,items in rows.items():
            sections.append(f'{self.tab_names[key]}（{len(items)}）')
            sections.extend(item.detail for item in items)
        self.detail='\n\n'.join(filter(None,sections))
        self.on_select()

    def sync_table(self,key,items):
        table=self.tables[key]
        old=self.records[key]
        current={r.key:r for r in items}
        selected=table.selection()
        old_keys=table.get_children()
        old_index=old_keys.index(selected[0]) if selected and selected[0] in old_keys else 0
        old_y=table.yview()[0]
        old_top=int(old_y*len(old_keys)+.5) if key=='host' else 0
        for iid in old.keys()-current.keys():
            table.delete(iid)
        old_order=table.get_children()
        for pos,r in enumerate(items):
            values=r.cells
            if r.key not in old:
                table.insert('',pos,iid=r.key,text=values[0],values=values[1:],open=r.key in self.restore_expanded)
            else:
                if old[r.key].cells!=values:
                    table.item(r.key,text=values[0],values=values[1:])
                if pos>=len(old_order) or old_order[pos]!=r.key:
                    table.move(r.key,'',pos)
            if r.metrics and (r.key not in old or old[r.key].metrics!=r.metrics):
                for index,(name,value) in enumerate(r.metrics):
                    iid=f'{r.key}/{index}'
                    if table.exists(iid):table.item(iid,values=(value,))
                    else:table.insert(r.key,'end',iid=iid,text=name,values=(value,))
        self.records[key]=current
        if items:
            saved=self.restore_views.pop(key,{})
            pick=saved.get('selected') or (selected[0] if selected else '')
            if not table.selection() or saved:
                pick=pick if pick and table.exists(pick) else items[min(old_index,len(items)-1)].key
                table.selection_set(pick)
                table.focus(pick)
            if saved:
                table.yview_moveto(saved.get('y',0))
                table.xview_moveto(saved.get('x',0))
            elif key=='host' and old_y and old_keys!=table.get_children():
                anchor=next((iid for iid in old_keys[old_top:] if iid in current),None)
                if anchor:table.yview_moveto(table.index(anchor)/len(items))

    def set_text(self,widget,value,keep_view=False):
        if self.note_contents.get(widget)==value:return
        x,y=widget.xview()[0],widget.yview()[0]
        widget.configure(state='normal')
        widget.delete('1.0','end')
        widget.insert('1.0',value)
        widget.configure(state='disabled')
        if widget is self.runtime or keep_view:
            widget.xview_moveto(x)
            widget.yview_moveto(y)
        self.note_contents[widget]=value

    def selected(self):
        key=self.view_keys[self.tabs.index('current')]
        if key not in self.tables:return key,None
        table=self.tables[key]
        selection=table.selection()
        if not selection:return key,None
        iid=selection[0]
        return key,self.records[key].get(table.parent(iid) or iid)

    def on_select(self,event=None):
        key,row=self.selected()
        text={'tasks':'当前没有进行中的操作。','budgets':'当前没有待确认的预算。',
              'alerts':'暂无需要处理的提醒。','requests':'暂无请求记录。','runtime':'',
              'host':'当前未发现 EnergyPlus 进程。' if self.state.get('host_activity',{}).get('processes') is not None else '进程列表未能读取，等待下次采样。'}[key]
        if key=='runtime':self.detail_box.grid_remove()
        else:self.detail_box.grid()
        identity=(key,row.key) if row else None
        self.set_text(self.selection_detail,row.detail if row else text,
                      keep_view=identity is not None and identity==self.detail_selection)
        self.detail_selection=identity
        can_open=row and row.target and self.state.get('phase')=='online'
        if can_open:
            self.goto.configure(text=row.action)
            self.goto.grid()
        else:self.goto.grid_remove()
        self.copy_row.configure(text='复制工作目录' if key=='runtime' else '复制所选')
        self.copy_row.state(['!disabled' if row or key=='runtime' else 'disabled'])

    def open_target(self,target):
        if self.opening_link:return
        self.opening_link=True
        def open_page():
            try:
                url=self.workspace.page_url(target)
                if not webbrowser.open(url):raise ValueError('系统未能打开默认浏览器。')
                self.link_results.put('')
            except (ValueError,OSError,KeyError,TypeError,sqlite3.Error,webbrowser.Error) as exc:
                self.link_results.put(str(exc))
        threading.Thread(target=open_page,daemon=True).start()

    def receive_link(self):
        try:
            error=self.link_results.get_nowait()
            self.opening_link=False
            if error:messagebox.showerror('无法打开对应记录',error,parent=self.window)
        except Empty:
            pass
        self.link_timer=self.window.after(150,self.receive_link)

    def follow(self,event=None):
        _,row=self.selected()
        if row and row.target and self.state.get('phase')=='online':
            self.open_target(row.target)
        return 'break' if event else None

    def copy_selected(self,event=None):
        key,row=self.selected()
        value=str(self.workspace.root) if key=='runtime' else row.detail if row else ''
        if value:
            self.window.clipboard_clear()
            self.window.clipboard_append(value)
        return 'break'

    def copy_details(self):
        self.window.clipboard_clear()
        self.window.clipboard_append(self.detail+'\n复制时间 '+now())

    def close(self):
        for timer in (self.layout_timer,self.timer,self.click_timer,self.link_timer):
            if timer is not None:self.window.after_cancel(timer)
        try:
            views=dict(self.restore_views)
            for key,table in self.tables.items():
                if table.get_children():
                    sel=table.selection()
                    views[key]=dict(selected=sel[0] if sel else '',y=table.yview()[0],x=table.xview()[0])
            expanded=[key for key in self.table.get_children() if self.table.item(key,'open')]
            write_json(self.prefs,dict(root=str(self.workspace.root),geometry=self.window.geometry(),
                       dpi=self.dpi,tab=self.view_keys[self.tabs.index('current')],last=self.last,
                       expanded=expanded,views=views),self.workspace.root)
        except OSError:
            pass
        self.window.destroy()


if __name__ == '__main__':
    enable_monitor_scaling()
    window = tk.Tk()
    try:
        Panel(window,Workspace())
        window.mainloop()
    except Exception as exc:
        messagebox.showerror('控制面板无法打开',str(exc))
