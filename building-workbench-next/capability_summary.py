"""Read-only editor feedback using the unchanged model-generation authority."""
from contracts import normalize, validate
from model_adapter import capability

from public_guide import FACTORS, TASKS, TASK_DOCUMENTS
from material_registration import MODES

def describe(record,catalog):
    try:
        normalized=normalize(record)
        errors=validate(normalized,catalog['sites'])
        if errors:return dict(status='incomplete',supported=False,valid=False,reasons=errors)
        from calendar_library import status
        import surface_materials,surface_controls
        calendars=status(normalized,catalog)
        deferred=surface_materials.enabled(normalized) and surface_controls.active(normalized)
        if deferred:
            # Editor reads validate settings and saved bindings. Full model assembly
            # and evidence checks belong to explicit inspection and input generation.
            surface_controls.controls(normalized)
            result=capability(surface_materials.baseline(normalized),catalog)
            issues=[row['note'] for row in calendars if row['active'] and not row['valid']]
            if issues:result=dict(supported=False,reasons=[*result['reasons'],*issues])
        else:
            result=capability(normalized,catalog)
        return dict(status='ready' if result['supported'] else 'unsupported',supported=result['supported'],valid=True,reasons=result['reasons'],calendar_status=calendars,model_check_deferred=deferred)
    except (KeyError,TypeError,AttributeError,ValueError) as error:
        return dict(status='incomplete',supported=False,valid=False,reasons=['设置尚未完整：'+str(error)])

def factors(catalog):
    return FACTORS

def _workspace_guide(version,catalog=None,root=None):
    if catalog and catalog.get('catalog_kind')=='standalone_v1':
        from public_guide import guide as public
        return public(version,catalog,root)
    return dict(version=version,factors=FACTORS,completed=[
        '方案版本、输入生成、清单恢复、后台队列和结果核验已接通。',
        '比较关系、气候地图、单地点年度/月度图表、论文数据导出和已导出快照回看已接通。',
        'T05b / T14：建筑与材料页可查看模型平面，按标高分层、定位房间与外墙，查看当前研究材料范围并进入原房间/构造配置。',
        'T14：来源与迁移增加当前方案来源概览，已登记库版本和气象更新集中查看，再从单方案预览并显式采用；旧结果保持原绑定。',
        'T13：结果索引按建筑、地点/名称和步长查找保存比较、批次及原平台历史；各自沿用固定版本，打开结果时核验文件。',
        'T01：编辑时检查当前组合，使用模型生成器的同一能力判断。',
        'T04：统一当前能力、后续待办、维护与回归入口；历史回执保留原阶段语境。',
        'T11：清单准备后自动核验复用与需算数量，同类实测支持耗时和成果保留量估算；已有日志可核对实际并行、运行窗口及吞吐，新增执行目录磁盘采样。',
        'T12：存储与外置依赖清单、本地工作区备份及隔离恢复核验已接通，支持随时重新校验备份包。'],
        next=[dict(id='T05a / T02 / T03',name='现有建筑完整配置',status='当前 Drawing26 配置范围完成；房间复用已通过体验'),dict(id='T05b',name='普通建筑接入与新数据库导入',status='五层建筑和兼容 ACCDB 首轮接通，浏览/撤销体验通过；其他源模型和动态材料另行适配'),dict(id='T06 / T14',name='气象导入与来源更新',status='当前方案来源概览已接通；气象、建筑配置及材料支持显式更新；原路径恢复体验通过，位置登记已接通；跨建筑房间复用及累计核对已通过体验；五层建筑固定蓬松 ECA 体验及短期核查完成；固定压缩配置已接通；北京全年原构造/固定蓬松对照已完成并附说明接受，沿用原有预热；其他材料范围、批量迁移和新参考日历待推进'),dict(id='T09 / T10',name='数值可靠性整理与论文 Origin 工作流',status='固定 5/15 min 分析、五层短期热工复核已完成；单周前置诊断已收尾，0.1% 不作为推进门槛；北京全年统计与单地点导出已完成，供暖降低、制冷增加、合计需求降低 14.18%；动态可靠性和指定论文图版待推进'),dict(id='T11 / T12',name='计算预算与恢复后续',status='空间预算接入已占输入、确定新增模型副本、同类历史与本批采样，样本不足不外推；同条件性能对照与异盘备份按用户意见暂缓')])


def guide(version,catalog=None,root=None):
    result = _workspace_guide(version,catalog,root)
    result['result_queries'] = dict(
        guide='/api/workspace-docs/ask-results', catalog='/agent-tasks.html',
        roof=dict(page='/research-flow.html', guide='/api/workspace-docs/oneflow',
                  endpoint='/api/research-flow', method='GET',
                  params='city 地点，surface 屋面编号，focus 选 outside、inside、inward。'
                         '夏季三天加 season=summer&days=3。指定每几分钟加 minutes。brief=1 取摘要。',
                  select='仅按用户选择指定 batch、index、sha 或 surface。object_missing 和 choose 先问，'
                         'missing 说明缺项，ready 看 answer.days 和实际 answer.source。'),
        rules='先确认工作区与用途。只能读已有结果，不替换测点或频率，不提交、不签收。')
    result.update(tasks=TASKS, material_modes=MODES)
    if result.get('kind') == 'public_preparation':
        result['documents'] = TASK_DOCUMENTS + result['documents']
        return result
    result['completed'] += ['材料登记、公用参考库、日计划统一管理、气象批量下载及准备记录整理已回流。',
        '现有空间管理、受控删除、结果资料核对、保留汇总比较及逐日查看／导出已接入；不自动清理或提交计算。']
    result['next']=[dict(id='本地汇合',name='通用功能与研究路径',status='保留已有研究数据和实体 ECA 数值接法；新功能不会自动改写旧版本。'),
        dict(id='待收尾',name='已验证警告的通用复核入口',status='原接受依据保留；新事件仍须逐项核对，不按相似文字自动接受。'),
        dict(id='暂缓扩展',name='删除与大结果／逐时联动',status='保留当前功能，可用既有开发结果核对；尚未保存的逐时数据不能由汇总还原。'),
        dict(id='公开前',name='参考资源范围与说明',status='旧 Excel 资源公开分发范围待核对，Csc 待补来源；本次不发布。')]
    result['documents']=TASK_DOCUMENTS + [dict(id=k,name=v) for k,v in [('reference-materials','公用库、材料与气象下载'),('material-semantics','材料参数与计算方式'),('material-agent','材料版本与核对接口'),('workflow-management','作息与计算状态'),('storage-management','空间、方案与结果清理'),('result-timeline','输出频率与逐日查看')]]
    if root:
        from pathlib import Path
        for key, title, path in (
            ('readme', '工作区说明文件', 'README.md'),
            ('building-reuse', '跨建筑房间配置复用', '../docs/ROOM_CONFIGURATION_REUSE.md'),
            ('todos', '历史待办', '规划/平台改进回顾与汇总待办_20261106.md'),
            ('maintenance', '维护与回归说明', '规划/当前能力与维护入口.md'),
            ('weather', '气象与来源说明', '规划/新气象导入与来源更新_20261107.md'),
            ('component-updates', '配置与材料更新', '规划/建筑配置与材料来源更新_20261107.md'),
            ('source-recovery', '缺失来源恢复', '规划/来源核对与缺失文件恢复_20261107.md'),
            ('source-locations', '来源位置登记', '规划/来源位置登记与输入衔接_20261107.md'),
            ('ordinary-materials', '历史固定材料核对', '规划/五层建筑ECA固定应用与构造核对_20261107.md'),
        ):
            if (Path(root)/path).is_file():
                result['documents'].append(dict(id=key, name=title))
    return result
