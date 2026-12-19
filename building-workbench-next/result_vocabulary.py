"""Read-only Chinese search metadata for a single EnergyPlus result dictionary.

The caller owns the SQL identity, units, reporting frequency and series. Names in
the model are case insensitive. Never join observations on translated text.
"""

from __future__ import annotations

import re
from collections import defaultdict


def _build_labels():
    labels = {}

    # A leading * covers the actual Rate / Energy / Rate per Area variants in the SQL dictionary.
    def add(prefix, cn, rows):
        for line in rows.strip().splitlines():
            key, label = line.strip().split('|')
            if key.startswith('*'):
                for ending, suffix in [(' Rate', '功率'), (' Energy', '量'), (' Rate per Area', '通量密度')]:
                    labels[prefix + key[1:] + ending] = cn + label + suffix
            else:
                labels[prefix + key] = cn + label

    add('', '', """
Air System Component Model Simulation Calls|空气系统部件模型调用次数
Air System Relief Air Total Heat Loss Energy|空气系统泄压排风总热损失量
Air System Simulation Iteration Count|空气系统模拟迭代次数
Air System Simulation Maximum Iteration Count|空气系统模拟最大迭代次数
Air System Solver Iteration Count|空气系统求解器迭代次数
Debug Surface Solar Shading Model DifShdgRatioHoriz|遮阳调试 · 地平线散射遮蔽比
Debug Surface Solar Shading Model DifShdgRatioIsoSky|遮阳调试 · 各向同性天空散射遮蔽比
Debug Surface Solar Shading Model WithShdgIsoSky|遮阳调试 · 有遮挡的各向同性天空分量
Debug Surface Solar Shading Model WoShdgIsoSky|遮阳调试 · 无遮挡的各向同性天空分量
Enclosure Mean Radiant Temperature|围合空间平均辐射温度
*Enclosure Windows Total Transmitted Solar Radiation|围合空间窗透射太阳辐射总
HVAC System Solver Iteration Count|暖通系统求解器迭代次数
HVAC System Total Heat Rejection Energy|暖通系统总排热量
Liquid Precipitation Depth|液态降水深度
People Air Relative Humidity|人员所在区域空气相对湿度
People Air Temperature|人员所在区域空气温度
Schedule Value|作息时间表数值
""")
    for gas in ['CO2', 'CH4', 'N2O']:
        labels[f'Environmental Impact Total {gas} Emissions Carbon Equivalent Mass'] = f'{gas} 排放总碳当量质量'
    for side, wall in [('Exterior', '外窗'), ('Interior', '内窗')]:
        for kind, beam in [('Beam', '直射'), ('Diffuse', '散射')]:
            add('', '', f'*Enclosure {side} Windows Total Transmitted {kind} Solar Radiation|围合空间{wall}透射{beam}太阳辐射总')
    for prefix, cn in [('', ''), ('Space ', '空间'), ('Zone ', '热区')]:
        add(prefix, cn, """
*Electric Equipment Convective Heating|用电设备对流放热
*Electric Equipment Electricity|设备用电
*Electric Equipment Latent Gain|用电设备潜热得热
*Electric Equipment Lost Heat|用电设备损失热
*Electric Equipment Radiant Heating|用电设备辐射放热
*Electric Equipment Total Heating|用电设备总放热
*People Convective Heating|人员对流放热
*People Latent Gain|人员潜热得热
People Occupant Count|在室人数
*People Radiant Heating|人员辐射放热
*People Sensible Heating|人员显热放热
*People Total Heating|人员总放热
*Total Internal Convective Heating|内部热源对流总放热
*Total Internal Latent Gain|内部热源总潜热得热
*Total Internal Radiant Heating|内部热源辐射总放热
*Total Internal Total Heating|内部热源总放热
*Total Internal Visible Radiation Heating|内部热源可见光辐射放热
""")
    add('Facility ', '整栋', """
*Net Purchased Electricity|净购电
Total Building Electricity Demand Rate|建筑用电需求功率
Total Electricity Demand Rate|总用电需求功率
Total HVAC Electricity Demand Rate|暖通系统总用电需求功率
*Total Produced Electricity|总发电
*Total Purchased Electricity|总购电
*Total Surplus Electricity|剩余电
All Zones Ventilation At Target Voz Time|所有热区通风达到目标 Voz 的时长
""")
    for key, label, any_zone in [('Facility ', '整栋', 'Any Zone '), ('Zone ', '热区', '')]:
        add(key + any_zone, '整栋任一热区' if any_zone else '热区', """
Oscillating Temperatures During Occupancy Time|有人时温度振荡时长
Oscillating Temperatures Time|温度振荡时长
Oscillating Temperatures in Deadband Time|控制死区内温度振荡时长
Ventilation Above Target Voz Time|通风高于目标 Voz 的时长
Ventilation At Target Voz Time|通风达到目标 Voz 的时长
Ventilation Below Target Voz Time|通风低于目标 Voz 的时长
Ventilation When Unoccupied Time|无人时通风时长
""")
        add(key, label, """
Cooling Setpoint Not Met Time|制冷设定温度未满足时长
Heating Setpoint Not Met Time|供暖设定温度未满足时长
Cooling Setpoint Not Met While Occupied Time|有人时制冷设定温度未满足时长
Heating Setpoint Not Met While Occupied Time|有人时供暖设定温度未满足时长
Thermal Comfort ASHRAE 55 Simple Model Summer Clothes Not Comfortable Time|夏装热不舒适时长（ASHRAE 55 简化模型）
Thermal Comfort ASHRAE 55 Simple Model Winter Clothes Not Comfortable Time|冬装热不舒适时长（ASHRAE 55 简化模型）
Thermal Comfort ASHRAE 55 Simple Model Summer or Winter Clothes Not Comfortable Time|夏装或冬装热不舒适时长（ASHRAE 55 简化模型）
""")
    add('Site ', '场地', """
Beam Solar Radiation Luminous Efficacy|直射太阳辐射光效
Day Type Index|日期类型编号
Daylight Saving Time Status|夏令时状态
Daylighting Model Sky Brightness|采光模型天空亮度
Daylighting Model Sky Clearness|采光模型天空晴朗度
Deep Ground Temperature|深层土壤温度
Diffuse Solar Radiation Rate per Area|散射太阳辐射强度
Direct Solar Radiation Rate per Area|直射太阳辐射强度
Exterior Beam Normal Illuminance|室外法向直射照度
Exterior Horizontal Beam Illuminance|室外水平直射照度
Exterior Horizontal Sky Illuminance|室外水平天空照度
Ground Reflected Solar Radiation Rate per Area|地面反射太阳辐射强度
Ground Temperature|地温
Horizontal Infrared Radiation Rate per Area|水平面红外辐射强度
Mains Water Temperature|自来水温度
Opaque Sky Cover|不透明云量
Outdoor Air Barometric Pressure|室外大气压力
Outdoor Air Density|室外空气密度
Outdoor Air Dewpoint Temperature|室外空气露点温度
Outdoor Air Drybulb Temperature|室外空气干球温度
Outdoor Air Enthalpy|室外空气比焓
Outdoor Air Humidity Ratio|室外空气含湿量
Outdoor Air Relative Humidity|室外空气相对湿度
Outdoor Air Wetbulb Temperature|室外空气湿球温度
Precipitation Depth|降水深度
Precipitation Rate|降水速率
Rain Status|降雨状态
Simple Factor Model Ground Temperature|简化因子模型地温
Sky Diffuse Solar Radiation Luminous Efficacy|天空散射太阳辐射光效
Sky Temperature|天空温度
Snow on Ground Status|地面积雪状态
Solar Altitude Angle|太阳高度角
Solar Azimuth Angle|太阳方位角
Solar Hour Angle|太阳时角
Surface Ground Temperature|地表温度
Total Sky Cover|总云量
Total Surface Heat Emission to Air|各表面对空气总放热
Total Zone Exfiltration Heat Loss|各热区空气外渗总热损失
Total Zone Exhaust Air Heat Loss|各热区排风总热损失
Wind Direction|风向
Wind Speed|风速
""")
    add('System Node ', '系统节点', """
Current Density|当前密度
Current Density Volume Flow Rate|当前密度下体积流量
Dewpoint Temperature|露点温度
Enthalpy|比焓
Height|高度
Humidity Ratio|含湿量
Mass Flow Rate|质量流量
Pressure|压力
Quality|干度
Relative Humidity|相对湿度
Setpoint High Temperature|温度设定上限
Setpoint Humidity Ratio|含湿量设定值
Setpoint Low Temperature|温度设定下限
Setpoint Maximum Humidity Ratio|最大含湿量设定值
Setpoint Minimum Humidity Ratio|最小含湿量设定值
Setpoint Temperature|温度设定值
Specific Heat|比热容
Standard Density Volume Flow Rate|标准密度下体积流量
Temperature|温度
Wetbulb Temperature|湿球温度
Wind Direction|风向
Wind Speed|风速
""")
    for face, label in [('Inside Face ', '内表面'), ('Outside Face ', '外表面'), ('Average Face ', '两侧表面平均')]:
        add('Surface ' + face, label, """
Temperature|温度
*Conduction Heat Gain|导热得热
*Conduction Heat Loss|导热失热
*Conduction Heat Transfer|导热
Conduction Heat Transfer Rate per Area|导热流密度
Convection Classification Index|对流分类编号
*Convection Heat Gain|对流得热
Convection Heat Transfer Coefficient|对流换热系数
Heat Source Gain Rate per Area|热源得热通量密度
*Solar Radiation Heat Gain|太阳辐射得热
""")
    add('Surface Inside Face ', '内表面', """
*Absorbed Shortwave Radiation|吸收短波辐射
Adjacent Air Temperature|邻近空气温度
*Beam Solar Radiation Heat Gain|直射太阳辐射得热
Convection Model Equation Index|对流模型方程编号
Convection Reference Air Index|对流参考空气编号
*Exterior Windows Incident Beam Solar Radiation|经外窗入射的直射太阳辐射
*Initial Transmitted Diffuse Absorbed Solar Radiation|初次透射散射太阳辐射吸收
*Initial Transmitted Diffuse Transmitted Out Window Solar Radiation|初次透射散射太阳辐射再透出窗外
Interior Movable Insulation Temperature|内侧活动保温层温度
*Interior Windows Incident Beam Solar Radiation|经内窗入射的直射太阳辐射
*Internal Gains Radiation Heat Gain|内部热源辐射得热
*Lights Radiation Heat Gain|照明辐射得热
*Net Surface Thermal Radiation Heat Gain|表面间净热辐射得热
*System Radiation Heat Gain|系统辐射得热
""")
    add('Surface Outside Face ', '外表面', """
Beam Solar Incident Angle Cosine Value|直射太阳辐射入射角余弦
Forced Convection Model Equation Index|强制对流模型方程编号
*Heat Emission to Air|向空气放热
Incident Beam Solar Radiation Rate per Area|入射直射太阳辐射强度
Incident Beam To Beam Surface Reflected Solar Radiation Rate per Area|表面反射太阳辐射强度（直射转直射）
Incident Beam To Diffuse Ground Reflected Solar Radiation Rate per Area|地面反射太阳辐射强度（直射转散射）
Incident Beam To Diffuse Surface Reflected Solar Radiation Rate per Area|表面反射太阳辐射强度（直射转散射）
Incident Ground Diffuse Solar Radiation Rate per Area|入射地面散射太阳辐射强度
Incident Sky Diffuse Ground Reflected Solar Radiation Rate per Area|经地面反射的天空散射太阳辐射强度
Incident Sky Diffuse Solar Radiation Rate per Area|入射天空散射太阳辐射强度
Incident Sky Diffuse Surface Reflected Solar Radiation Rate per Area|经表面反射的天空散射太阳辐射强度
Incident Solar Radiation Rate per Area|入射太阳辐射强度
Natural Convection Model Equation Index|自然对流模型方程编号
*Net Thermal Radiation Heat Gain|净热辐射得热
Outdoor Air Drybulb Temperature|室外空气干球温度
Outdoor Air Wetbulb Temperature|室外空气湿球温度
Outdoor Air Wind Direction|室外风向
Outdoor Air Wind Speed|室外风速
Sunlit Area|日照面积
Sunlit Fraction|日照面积比
*Thermal Radiation to Air Heat Transfer|向空气辐射换热
Thermal Radiation to Air Heat Transfer Coefficient|对空气辐射换热系数
Thermal Radiation to Ground Heat Transfer Coefficient|对地面辐射换热系数
Thermal Radiation to Sky Heat Transfer Coefficient|对天空辐射换热系数
""")
    add('Surface ', '', """
Anisotropic Sky Multiplier|各向异性天空乘数
*Heat Storage|构件蓄热
*Heat Storage Gain|构件吸热
*Heat Storage Loss|构件放热
Outside Normal Azimuth Angle|表面外法线方位角
Shading Device Is On Time Fraction|遮阳装置开启时间比例
Solar Absorptance|表面太阳辐射吸收率
Storm Window On Off Status|附加防风窗启用状态
Thermal Absorptance|表面长波辐射吸收率
""")
    add('Surface Window ', '窗', """
BSDF Beam Direction Number|双向散射直射方向编号
BSDF Beam Phi Angle|双向散射直射方位角 φ
BSDF Beam Theta Angle|双向散射直射极角 θ
Back Face Temperature Layer 1|第 1 层背面温度
Blind Slat Angle|百叶片角度
Front Face Temperature Layer 1|第 1 层正面温度
*Gap Convective Heat Transfer|间隙对流换热
Glazing Beam to Beam Solar Transmittance|玻璃太阳透射率（直射转直射）
Glazing Beam to Diffuse Solar Transmittance|玻璃太阳透射率（直射转散射）
Glazing Diffuse to Diffuse Solar Transmittance|玻璃太阳透射率（散射转散射）
*Heat Gain|得热
*Heat Loss|失热
Inside Face Divider Condensation Status|分隔条内表面结露状态
Inside Face Frame Condensation Status|框内表面结露状态
Inside Face Glazing Condensation Status|玻璃内表面结露状态
Model Solver Iteration Count|模型求解器迭代次数
*Net Heat Transfer|净传热
*Outside Reveal Reflected Beam Solar Radiation|洞口外侧反射直射太阳辐射
*Shading Device Absorbed Solar Radiation|遮阳装置吸收太阳辐射
Solar Horizontal Profile Angle|太阳水平剖面角
Solar Vertical Profile Angle|太阳垂直剖面角
System Solar Absorptance|系统太阳吸收率
System Solar Reflectance|系统太阳反射率
System Solar Transmittance|系统太阳透射率
*Total Glazing Layers Absorbed Shortwave Radiation|各玻璃层吸收短波辐射总
*Total Glazing Layers Absorbed Solar Radiation|各玻璃层吸收太阳辐射总
*Transmitted Beam Solar Radiation|透射直射太阳辐射
*Transmitted Beam To Beam Solar Radiation|透射太阳辐射（直射转直射）
*Transmitted Beam To Diffuse Solar Radiation|透射太阳辐射（直射转散射）
*Transmitted Diffuse Solar Radiation|透射散射太阳辐射
*Transmitted Solar Radiation|透射太阳辐射
""")
    add('Zone ', '热区', """
Adaptive Comfort Operative Temperature Set Point|自适应舒适操作温度设定值
Air Heat Balance Air Energy Storage Rate|空气热平衡 · 空气蓄热功率
Air Heat Balance Internal Convective Heat Gain Rate|空气热平衡 · 内部对流得热功率
Air Heat Balance Interzone Air Transfer Rate|空气热平衡 · 区间空气交换传热功率
Air Heat Balance Outdoor Air Transfer Rate|空气热平衡 · 室外空气传热功率
Air Heat Balance Surface Convection Rate|空气热平衡 · 表面对流功率
Air Heat Balance System Air Transfer Rate|空气热平衡 · 系统送风传热功率
Air Heat Balance System Convective Heat Gain Rate|空气热平衡 · 系统对流得热功率
Air Humidity Ratio|空气含湿量
Air Relative Humidity|空气相对湿度
*Air System Sensible Cooling|空气系统显热制冷
*Air System Sensible Heating|空气系统显热供暖
Air Temperature|空气温度
*Exfiltration Heat Transfer|空气外渗传热
*Exfiltration Latent Heat Transfer|空气外渗潜热传递
*Exfiltration Sensible Heat Transfer|空气外渗显热传递
*Exhaust Air Heat Transfer|排风传热
*Exhaust Air Latent Heat Transfer|排风潜热传递
*Exhaust Air Sensible Heat Transfer|排风显热传递
Heat Index|热指数
Humidity Index|湿度指数
Mean Air Dewpoint Temperature|空气平均露点温度
Mean Air Humidity Ratio|空气平均含湿量
Mean Air Temperature|空气平均温度
Mean Radiant Temperature|平均辐射温度
Operative Temperature|操作温度
Outdoor Air Drybulb Temperature|室外空气干球温度
Outdoor Air Wetbulb Temperature|室外空气湿球温度
Outdoor Air Wind Direction|室外风向
Outdoor Air Wind Speed|室外风速
Predicted Sensible Load Room Air Correction Factor|预测显热负荷室内空气修正系数
Target Voz Ventilation Flow Rate|目标通风流量 Voz
Thermostat Air Temperature|温控器空气温度
Thermostat Control Type|温控器控制类型
Thermostat Cooling Setpoint Temperature|温控器制冷设定温度
Thermostat Heating Setpoint Temperature|温控器供暖设定温度
Wetbulb Globe Temperature|湿球黑球温度
*Windows Total Heat Gain|窗户总得热
*Windows Total Heat Loss|窗户总失热
""")
    for k, v in [('Zone ', '热区'), ('Zone System ', '热区系统')]:
        add(k + 'Predicted ', v + '预测', """
Moisture Load Moisture Transfer Rate|湿负荷水分传递速率
Moisture Load to Dehumidifying Setpoint Moisture Transfer Rate|达到除湿设定点的水分传递速率
Moisture Load to Humidifying Setpoint Moisture Transfer Rate|达到加湿设定点的水分传递速率
Sensible Load to Cooling Setpoint Heat Transfer Rate|达到制冷设定点的显热负荷
Sensible Load to Heating Setpoint Heat Transfer Rate|达到供暖设定点的显热负荷
Sensible Load to Setpoint Heat Transfer Rate|达到设定点的显热负荷
""")
    add('Zone Mechanical Ventilation ', '热区机械通风', """
Air Changes per Hour|每小时换气次数
*Cooling Load Decrease|制冷负荷减少
*Cooling Load Increase|制冷负荷增加
*Cooling Load Increase Due to Overheating|过热导致的制冷负荷增加
Current Density Volume|当前密度下体积
Current Density Volume Flow Rate|当前密度下体积流量
*Heating Load Decrease|供暖负荷减少
*Heating Load Increase|供暖负荷增加
*Heating Load Increase Due to Overcooling|过冷导致的供暖负荷增加
Mass|质量
Mass Flow Rate|质量流量
*No Load Heat Addition|无负荷时增加的热
*No Load Heat Removal|无负荷时移除的热
Standard Density Volume|标准密度下体积
Standard Density Volume Flow Rate|标准密度下体积流量
""")
    add('Zone Ideal Loads ', '理想负荷系统 · ', """
Economizer Active Time|经济器运行时长
Heat Recovery Active Time|热回收运行时长
Hybrid Ventilation Available Status|混合通风可用状态
Mixed Air Humidity Ratio|混合空气含湿量
Mixed Air Temperature|混合空气温度
Supply Air Humidity Ratio|送风含湿量
Supply Air Temperature|送风温度
""")
    for side, text in [('Heat Recovery', '热回收'), ('Zone', '热区'), ('Supply Air', '送风'), ('Outdoor Air', '新风')]:
        prefix = 'Zone Ideal Loads ' + side + ' '
        caption = '理想负荷系统 · ' + text
        add(prefix, caption, """
*Latent Cooling|潜热制冷
*Latent Heating|潜热供暖
*Sensible Cooling|显热制冷
*Sensible Heating|显热供暖
*Total Cooling|总制冷
*Total Heating|总供暖
Mass Flow Rate|质量流量
Standard Density Volume Flow Rate|标准密度下体积流量
""")
        for mode, word in [('Cooling', '制冷'), ('Heating', '供暖')]:
            name = prefix + ('Total ' if side == 'Supply Air' else '') + mode + ' Fuel Energy'
            labels[name] = caption + word + '燃料能耗'
            labels[name+' Rate'] = caption + word + '燃料消耗功率'
    return labels


def _key(name):
    return name.strip().casefold() if isinstance(name, str) else ''


_LABELS = {_key(name): label for name, label in _build_labels().items()}
_ALIASES = {_key(name): words.split() for name, words in {
    'Zone Mean Air Temperature': '室温 房间气温 房间空气温度 热区气温 热区平均空气温度 室内温度 室内空气温度 空气均温',
    'Zone Air Relative Humidity': '室内湿度 房间湿度',
    'Site Outdoor Air Drybulb Temperature': '室外温度 室外气温 室外空气温度',
    'Surface Outside Face Incident Solar Radiation Rate per Area': '日照 日射 日照强度 太阳辐照度 太阳总辐射 辐射照度 太阳辐射',
    'Surface Inside Face Conduction Heat Transfer Rate per Area': '内表面热流 内表面热流密度 内表面导热热流密度 入室热流 入室热通量',
    'Surface Outside Face Conduction Heat Transfer Rate per Area': '外表面热流 外表面热流密度 外表面导热热流密度',
    'Surface Outside Face Temperature': '外表温度 表面外温 外温',
    'Surface Inside Face Temperature': '内表温度 表面内温 内温',
    'Zone Ideal Loads Zone Sensible Cooling Rate': '制冷负荷 冷负荷 显冷负荷 显热制冷负荷',
    'Zone Ideal Loads Zone Sensible Heating Rate': '供暖负荷 采暖负荷 热负荷 显热供暖负荷',
    'Zone Ideal Loads Zone Sensible Cooling Energy': '制冷需求 显热制冷需求 需冷量',
    'Zone Ideal Loads Zone Sensible Heating Energy': '供暖需求 采暖需求 显热供暖需求 需热量',
}.items()}
_GLOBAL = {'environment': '气象环境', 'site': '场地', 'facility': '整栋建筑',
           'whole building': '整栋建筑', 'ems': '能耗管理系统',
           'simair': '空气系统模拟', 'simhvac': '暖通系统模拟'}
_NODE = re.compile(r'condfd surface temperature node ([1-9][0-9]*)')
_UNKNOWN = ('未识别', '')


def _one(values, default=''):
    values = set(values)
    return next(iter(values)) if len(values) == 1 else default


def _surface_kind(surface, boundary):
    if surface == 'wall':
        return {'outdoors': '外墙', 'surface': '内墙', 'zone': '内墙'}.get(boundary, '墙')
    if surface == 'floor':
        return '接地地面' if boundary.startswith(('ground', 'foundation')) else '楼板'
    if surface == 'roof':
        return '屋面' if boundary == 'outdoors' else '屋顶构件'
    return '顶棚' if surface == 'ceiling' else '建筑表面'


def _family(name):
    # Different epJSON namespaces may use the exact same SQL key.
    if name.startswith(('surface ', 'debug surface ', 'condfd surface ')):
        return 'surface'
    if name.startswith('zone ideal loads '):
        return 'ideal'
    if name.startswith('zone '):
        return 'zone'
    if name.startswith(('space ', 'enclosure ')):
        return 'space'
    if name.startswith('system node '):
        return 'node'
    if name == 'schedule value':
        return 'schedule'
    if name.startswith(('people ', 'electric equipment ', 'lights ')):
        return 'gain'
    if name.startswith(('site ', 'facility ', 'air system ', 'hvac system ',
                        'environmental impact ', 'liquid precipitation ')):
        return 'global'
    return ''


def _index(model):
    """Index explicit references within this model only. A shared key has no unique zone."""
    sections = {_key(k): v for k, v in model.items() if isinstance(v, dict)}
    index = defaultdict(lambda: defaultdict(set))

    def objects(section):
        for name, obj in sections.get(_key(section), {}).items():
            if _key(name) and isinstance(obj, dict):
                yield name, obj

    def put(key, family, kind, zone=''):
        if _key(key):
            index[_key(key)][family].add((kind, zone))

    for key, kind in _GLOBAL.items():
        put(key, 'global', kind)
    zones = defaultdict(set)
    for name, _ in objects('Zone'):
        zones[_key(name)].add(name)
        put(name, 'zone', '热区', name)

    def zone_of(name):
        return _one(zones.get(_key(name), ()))

    locations = {k: set(v) for k, v in zones.items()}
    spaces = defaultdict(set)
    for name, obj in objects('Space'):
        z = zone_of(obj.get('zone_name'))
        spaces[_key(name)].add(z)
        locations.setdefault(_key(name), set()).add(z)
        put(name, 'space', '空间', z)
    for section, field, ref, pool in [('ZoneList', 'zones', 'zone_name', zones),
                                      ('SpaceList', 'spaces', 'space_name', spaces)]:
        for name, obj in objects(section):
            members = [_one(pool.get(_key(r.get(ref)), ())) for r in obj.get(field, [])]
            locations.setdefault(_key(name), set()).add(_one(members))

    def location(name):
        return _one(locations.get(_key(name), ()))

    parents = defaultdict(set)
    for name, obj in objects('BuildingSurface:Detailed'):
        candidates = []
        if obj.get('zone_name'):
            candidates.append(zone_of(obj['zone_name']))
        if obj.get('space_name'):
            candidates.append(_one(spaces.get(_key(obj['space_name']), ())))
        zone = _one(candidates)
        boundary = _key(obj.get('outside_boundary_condition'))
        parents[_key(name)].add((boundary, zone))
        put(name, 'surface', _surface_kind(_key(obj.get('surface_type')), boundary), zone)
    for name, obj in objects('FenestrationSurface:Detailed'):
        parent = _key(obj.get('building_surface_name'))
        side, zone = _one(parents.get(parent, ()), ('', ''))
        prefix = {'outdoors': '外', 'surface': '内', 'zone': '内'}.get(side, '')
        kind = {'window': '窗', 'door': '门', 'glassdoor': '玻璃门'}.get(_key(obj.get('surface_type')), '开口')
        put(name, 'surface', prefix + kind, zone)

    # Follow both the equipment list and supply nodes. Never parse a room ID from a name.
    lists = {_key(n): [r.get('node_name') for r in o.get('nodes', [])]
             for n, o in objects('NodeList')}
    equipment = {_key(n): o.get('equipment', []) for n, o in objects('ZoneHVAC:EquipmentList')}
    providers = defaultdict(set)
    supply = defaultdict(set)
    for _, obj in objects('ZoneHVAC:EquipmentConnections'):
        z = zone_of(obj.get('zone_name'))
        for field, kind in [('zone_air_inlet_node_or_nodelist_name', '送风节点'),
                            ('zone_air_node_name', '空气节点'),
                            ('zone_return_air_node_or_nodelist_name', '回风节点'),
                            ('zone_air_exhaust_node_or_nodelist_name', '排风节点')]:
            ref = obj.get(field)
            for node in lists.get(_key(ref), [ref]):
                put(node, 'node', kind, z)
                if kind == '送风节点' and _key(node):
                    supply[_key(node)].add(z)
        for row in equipment.get(_key(obj.get('zone_conditioning_equipment_list_name')), []):
            if _key(row.get('zone_equipment_object_type')) == 'zonehvac:idealloadsairsystem':
                providers[_key(row.get('zone_equipment_name'))].add(z)

    schedules = {_key(k) for s in sections if s.startswith('schedule:') for k, _ in objects(s)}
    uses = defaultdict(set)

    def schedule(name, role, zone):
        if _key(name) in schedules:
            uses[_key(name)].add((role, zone))

    for name, obj in objects('ZoneHVAC:IdealLoadsAirSystem'):
        z = _one(providers[_key(name)] | supply[_key(obj.get('zone_supply_air_node_name'))])
        put(name, 'ideal', '理想负荷系统', z)
        schedule(obj.get('availability_schedule_name'), '系统启用日程', z)
    for _, obj in objects('ZoneControl:Thermostat'):
        schedule(obj.get('control_type_schedule_name'), '温控日程', location(obj.get('zone_or_zonelist_name')))
    for section, kind in [('ElectricEquipment', '用电设备'), ('People', '人员'), ('Lights', '照明')]:
        for name, obj in objects(section):
            ref = obj.get('zone_or_zonelist_or_space_or_spacelist_name') or obj.get('zone_or_zonelist_name')
            z = location(ref)
            put(name, 'gain', kind, z)
            schedule(obj.get('schedule_name'), kind + '日程', z)
            schedule(obj.get('number_of_people_schedule_name'), '人员日程', z)
            schedule(obj.get('activity_level_schedule_name'), '人员活动日程', z)
    for name in schedules:
        refs = uses[name]
        put(name, 'schedule', _one((r for r, _ in refs), '日程'), _one(z for _, z in refs))

    return index, _controls(objects, zones)


def _controls(objects, zones):
    # Only recognize the workbench's declared controller outputs. A label alone
    # cannot prove a zone association. Check its controller's air sensor too.
    outputs = {_key(k): _key(v.get('ems_variable_name'))
               for k, v in objects('EnergyManagementSystem:OutputVariable')}
    sensors = {_key(k): _key(v.get('output_variable_or_output_meter_index_key_name'))
               for k, v in objects('EnergyManagementSystem:Sensor')
               if _key(v.get('output_variable_or_output_meter_name')) == 'zone mean air temperature'}
    controls = {}
    for zone, names in zones.items():
        z = _one(names)
        if not z:
            continue
        for suffix, var, label in [('mode', '_state', '控制模式'),
                                   ('previous mode', '_previous', '上次控制模式'),
                                   ('reference temperature', '_ref', '控制参考温度')]:
            name = zone + ' control ' + suffix
            variable = outputs.get(name, '')
            if variable.endswith(var):
                sensor = variable.removesuffix(var) + '_t'
                controls[name] = (z + ' ' + label, z if sensors.get(sensor) == zone else '')
    if outputs.get('nx_sc_stackstateoutput') == 'nx_sc_state':
        controls['nx_sc_stackstateoutput'] = ('组合材料热阻控制状态', '')
    if outputs.get('nx_sc_stackchangedoutput') == 'nx_sc_changed':
        controls['nx_sc_stackchangedoutput'] = ('组合材料热阻切换次数', '')
    return controls


def describe(model: dict, rows: list[dict]) -> list[dict]:
    """Return one search description per input row. Never collapse duplicate SQL entries."""
    index, controls = _index(model)
    result = []
    for row in rows:
        raw = row.get('name') or ''
        name, key = _key(raw), _key(row.get('object'))
        family = _family(name)
        matches = index.get(key, {})
        if family == 'space' and 'space' not in matches:
            family = 'zone'  # EnergyPlus may use the zone key for an implicit space.
        if key == 'ems' and name in controls:
            label, zone = controls[name]
            kind = _GLOBAL[key]
        else:
            entries = matches.get(family, ()) if family else set().union(*matches.values())
            kind, zone = _one(entries, _UNKNOWN)
            label = _LABELS.get(name, raw)
        aliases = list(_ALIASES.get(name, ()))
        node = _NODE.fullmatch(name)
        if node:
            label = f'有限差分节点 {node[1]} 温度'
            aliases.extend(['节点温度', '有限差分节点温度', f'节点{node[1]}温度'])
        result.append(dict(label=label, kind=kind, zone=zone, aliases=aliases))
    return result
