"""User-facing scope for clean workspaces and the authorized public examples."""
from pathlib import Path
from foundation import read_json
from material_types import support_paths

from material_registration import MODES

FACTORS = [
    dict(key='building', name='建筑', available='从导入的建筑核对房间、外墙、作息与温控配置。',
         pending='实际可选构件取自这份建筑。导入检查会逐项说明几何、构造和门窗的适配情况。'),
    dict(key='materials', name='材料', available='材料库可登记' + '、'.join(mode['name'] for mode in MODES) + '。',
         pending='材料版本记录物性与来源。先选建筑上的铺设位置，再预览采用后的构件和控制。'),
    dict(key='condition', name='工况', available='选择自然室温或温控运行，设置固定状态、热阻反馈或表面光学切换。',
         pending='反馈作用于方案选定的铺设构件；按日历切换还需核对建筑、地点、运行条件和原构造参考。'),
    dict(key='scope', name='范围', available='选择已登记的气象地点、计算日期与求解步长，按需要设定输出频率。',
         pending='核对结果时查看双方的天气、时段、步长和保存频率。显热需求的单位是 kWh，设备耗电量需另有设备模型。'),
]

TASKS = [
    dict(title='我有一栋建筑，想算出第一张图', view='workspace', action='打开工作区设置',
         steps=['登记计算引擎，导入所用地点的 EPW 气象。', '在“导入建筑模型”中选模型文件，核对房间、外墙、门窗和空调归属，再加入建筑列表。', '另存研究方案。先沿用原墙，选一个地点和短时段，保存版本。']),
    dict(title='方案已保存，想看要算多久', view='editor', action='打开编辑方案',
         steps=['打开该保存版本的“计算安排”，核对地点、日期、步长。想看哪面墙的曲线，就在这里选墙、观测量和保存频率。', '生成并检查模型输入，再打开预算，查看可复用和需要新算的数量。', '只估算时停在预算。决定运行时再提交，从“计算队列”查看进度。']),
    dict(title='已经算完，想看一面墙怎么变', view='result-index', action='打开结果索引',
         steps=['找到对应方案版本、批次和地点，打开算例的结果明细。', '查原结果保存的变量与频率。墙面有分层测点时，选墙、层和日期查看两侧温度。', '在材料响应窗口可导出当前曲线。若某侧缺少逐步值，先看缺项说明，再决定是否为该侧补测。']),
    dict(title='有两个方案，想比较并出图', view='compare', action='打开对照总览',
         steps=['打开或建立两份保存版本的对照，选定基准侧和研究侧的结果批次，读取配对结果。', '先看有效地点和比较时段。全年与单月结果可查看共同完整月份及各自起算条件。', '选择供暖、制冷或合计指标。按地点查看明细，或按分区绘图并导出。']),
]

TASK_DOCUMENTS = [
    dict(id='user-guide', name='从导入建筑到计算出图'),
    dict(id='agent-guide', name='Agent 调用指南'),
    dict(id='ask-results', name='用中文查读数与方案对照'),
    dict(id='oneflow', name='查屋面与相邻房间的峰值'),
    dict(id='result-explorer', name='按对象或指标查原始记录'),
    dict(id='result-sources', name='核对实际来源和导出范围'),
]

def guide(version,catalog,root):
    folder=Path(root)/'data/examples'
    def receipt(name):
        path=folder/name
        return read_json(path) if path.exists() else {}
    fixed=receipt('fixed-comparison.json');controls=receipt('control-examples.json');flip=receipt('orientation-example.json')
    period=flip.get('period')
    flip_period=f'{period[0]} 月 {period[1]} 日—{period[2]} 月 {period[3]} 日' if period else '取得有效全年逐日参考后，选取切换日前后31日'
    examples=[dict(name='固定热阻两态对照',period='1 月 1—2 日 · 5 分钟',description='此示例的 7 段墙分别固定为 R 或 C，固定 A；其余 7 段保持 R。先熟悉保存、计算、比较与导出。',records=[dict(label=label,**row) for state,label in [('R','蓬松方案'),('C','压缩方案')] if (row:=fixed.get('records',{}).get(state))]),
      dict(name='两日热阻反馈',period='1 月 1—2 日 · 5 分钟',description='同一组 7 段墙按上一完整步的室温和热流统一反馈。低/高温阈值为 18/26 °C，热流死区 1 W/m²，最短保持 60 分钟，初始为压缩态；固定 A。',records=[dict(label='热阻反馈方案',**controls['records']['feedback'])] if controls else []),
      dict(name='跨切换日的表面光学切换对照',period=flip_period+' · 5 分钟',description='热阻固定为蓬松态，对照固定 A与全部 14 段墙按逐日日历切换表面光学参数。日历根据全年原构造冷热需求生成；31日窗口用于观察切换过程。',records=[dict(label=label,**row) for key,label in [('fixed_A','固定 A方案'),('orientation','表面光学切换方案')] if (row:=flip.get('records',{}).get(key))])]
    return dict(kind='public_preparation',version=version,title='工作区使用指南',material_support=support_paths(),
      introduction=f'围绕不透明围护结构的材料、施加位置及热工／光学配置，研究建筑冷热显热需求和自然室温；建筑、人员、作息及温控是基础，原窗户仍参与传热与太阳得热。当前版本为 {version}。自有代码采用 MIT，自有示例和文档采用 CC BY 4.0；作息和公用配置库已按作者确认的范围随包提供，保留原来源与第三方条件。',factors=FACTORS,examples=examples,
      steps=['如使用示例，先打开一个示例，查看建筑、材料、工况、地点和时段。来源与已保存历史版本保持只读。',
        '需要修改时“另存为研究方案”，编辑四因素并保存版本；查看“计算安排”，确认步长及算例。',
        '生成输入、核对清单并提交“计算队列”。结果通过核验后，在“对照总览”选择对应版本的实际结果批次。',
        '导出表格、PNG、SVG、PDF或结果包；结果保留所用方案版本、时段和来源信息。'],
      notes=['示例用于检查操作流程和既定模型行为。原设备得热 40 W/m²、原温控及求解器预热保留，不自动增加连续天气前置。',
        '反馈示例中的 R/C 切换与表面光学切换示例中的 A/B 切换分别演示；本轮不把两种控制组合成新研究结论。',
        '打开示例或查看说明不会自动开始计算。修改日期、气象或运行配置后，应重新核对支持范围和参考日历。'],
      documents=[dict(id='result-timeline',name='结果输出频率与逐日查看'),dict(id='storage-management',name='空间、方案与结果清理'),dict(id='workflow-management',name='作息、方案入口与计算状态'),dict(id='material-semantics',name='材料参数含义与推算用法'),dict(id='material-agent',name='Agent 材料版本与核对接口'),dict(id='reference-materials',name='公用库、材料与气象下载用法'),dict(id='public-examples',name='示例安装与复现'),dict(id='public-install',name='安装与首次使用'),dict(id='public-weather',name='气象来源与下载说明')])
