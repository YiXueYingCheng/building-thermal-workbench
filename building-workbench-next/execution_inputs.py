"""Freeze executable plans; output selection changes no physical or control fields."""
import copy
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import uuid
import os
import output_resolution
from schedule_sharing import share_files
from foundation import ROOT, read_json, write_json, sha, digest, owned, now
from model_adapter import VerifiedReader

OUTPUT_CONTRACT = 'monthly_period_v1'
ENVELOPE = 'envelope_probes_v1'
DAILY_CONTRACT = 'daily_sensible_reference_v1'
CODE_FILES = ('g58_check.py','g58_outputs.py','g58_planning.py','g58_control.py','execution_inputs.py','execution_results.py','execution_queue.py','execution_worker.py','resources.py','cpu_budget.py','worker_runtime.py','daily_reference.py','resource_history.py','output_storage.py','output_resolution.py','wb_warmup.py','site_recalculation.py','schedule_sharing.py','history_locations.py','stack_response.py')

OBSERVER = {'WB Daily Warmup': {'run_during_warmup_days':'Yes',
            'python_module_name':'wb_warmup','plugin_class_name':'DailyRoomTemperatures'}}

def add_warmup_observer(model, engine):
    periods = model.get('RunPeriod', {})
    install = Path(engine).parent
    if (len(periods) != 1 or not model.get('Zone') or
            any(key.startswith('PythonPlugin:') for key in model) or
            not (install/'pyenergyplus/plugin.py').is_file() or not (install/'python_lib').is_dir()):
        return None
    model['PythonPlugin:Instance'] = copy.deepcopy(OBSERVER)
    return configure_warmup_record(model)


def configure_warmup_record(model):
    building = next(iter(model['Building'].values()))
    environment = next(iter(model['RunPeriod']))
    # Request the actual rates used by CheckWarmupConvergence. RunPeriod
    # exposes the handles without writing a second, timestep-sized data set.
    outputs = model.setdefault('Output:Variable', {})
    for variable in ('Zone Mean Air Temperature', 'Zone Air System Sensible Heating Rate',
                     'Zone Air System Sensible Cooling Rate'):
        if any(v.get('variable_name', '').casefold() == variable.casefold()
               and v.get('key_value', '*') == '*' for v in outputs.values()):
            continue
        name = 'WB warmup ' + variable
        while name in outputs:
            name += '_'
        outputs[name] = dict(key_value='*', variable_name=variable, reporting_frequency='RunPeriod')
    # Energy+.schema.epJSON (24.1 and 26.2), Building: the default minimum
    # is one day. Six is a recommendation in the note, not the engine default.
    # Report this in the observer settings only. Never modify the model's Building.
    return dict(environment=environment, tolerance=building.get('temperature_convergence_tolerance_value', 0.4),
                load_tolerance=building.get('loads_convergence_tolerance_value', 0.04), schema=3,
                maximum_days=building.get('maximum_number_of_warmup_days', 25),
                minimum_days=building.get('minimum_number_of_warmup_days', 1))

def observer_checksum(codes):
    matches = [value for path, value in codes.items() if Path(path).name == 'wb_warmup.py']
    if len(matches) != 1:
        raise ValueError('冻结清单缺少唯一的预热记录程序校验值。')
    return matches[0]


def observer_source(frozen_folder=None):
    name = 'wb_warmup.py'
    if frozen_folder is not None:
        frozen = owned(frozen_folder / name, frozen_folder)
        if frozen.exists():
            return frozen
    # Early plans may lack a private copy. Callers verify the original checksum.
    return ROOT / name


def stage_observer(folder, codes, *, frozen_folder=None):
    import shutil
    source = observer_source(frozen_folder)
    checksum = observer_checksum(codes)
    if sha(source) != checksum:
        raise ValueError('预热记录程序与冻结版本不一致，请重新准备。')
    target = folder / source.name
    shutil.copyfile(source, target)
    if sha(target) != checksum:
        raise ValueError('预热记录程序与冻结版本不一致，请重新准备。')

CODE_FILES += ('wall_observations.py','shared_dispatch.py','output_tiers.py','variable_outputs.py')
CODE_FILES += ('native_weather.py','native_meter_check.py','external_models/reuse_applicability.py',
               'native_adoption.py')
CODE_FILES += ('g59e_reuse.py','g59e_comparison.py','coverage_dispatch.py')

def code_hashes():
    return {str(ROOT/n):sha(ROOT/n) for n in CODE_FILES}

# Only named, audited executor changes can bridge an older budget. Output
# lookup and recovery of a previous preparation use the same ordered suffix.
BUDGET_UPDATES = (
    'history_location_update', 'schedule_sharing_update', 'scheduling_update',
    'output_storage_update', 'control_panel_update', 'case_monitor_update',
    'timestep_preflight_update', 'warmup_observation_update', 'warmup_review_update',
    'warmup_daily_means_update', 'warmup_detail_scope_update', 'integrated_panel_update',
    'integrated_warmup_update', 'shared_dispatch_update', 'shared_candidate_update',
    'roof_observation_update',
)
RELEASE_OUTPUT_UPDATES = (
    ('probe_outputs_update', {'output_tiers.py','execution_results.py','execution_inputs.py'}),
    ('variable_outputs_update', {'execution_inputs.py','execution_results.py','variable_outputs.py',
                                 'execution_queue.py','execution_worker.py','shared_dispatch.py'}),
    ('variable_window_update', {'execution_inputs.py','variable_outputs.py'}),
    ('warmup_zone_step_update', {'execution_inputs.py','wb_warmup.py'}),
    ('variable_month_update', {'execution_inputs.py','variable_outputs.py','execution_worker.py'}),
    ('variable_verification_update', {'execution_inputs.py','execution_results.py','variable_outputs.py','wall_observations.py'}),
    ('variable_timestep_update', {'execution_inputs.py','execution_results.py','variable_outputs.py','output_resolution.py'}),
    ('ordinary_timestep_update', {'execution_inputs.py','output_resolution.py'}),
    ('dispatch_capacity_update', {'execution_inputs.py','execution_queue.py','execution_worker.py','resources.py',
                                  'resource_history.py','output_storage.py','shared_dispatch.py','variable_outputs.py'}),
)
OUTPUT_UPDATES = RELEASE_OUTPUT_UPDATES + (
    ('thermal_recording_update', {'execution_inputs.py', 'execution_results.py', 'output_resolution.py',
                                  'g58_check.py', 'g58_outputs.py', 'g58_planning.py', 'g58_control.py'}),
    ('thermal_compatibility_update', {'execution_inputs.py'}),
    ('thermal_room_scope_update', {'execution_inputs.py', 'g58_planning.py'}),
)

# Pin the reviewed predecessor data, never this file's own installed digest.
# Both are foundation.digest() values, independent of JSON layout and paths.
# Reviewed upgrade records, public read baselines through 0.73.21 and local receipt digests.
_PRIOR_REGISTRY = 'b610affd7453656a46de0b12802eb17e9c65a498a528376216b45da47828ce85'
# Named files of the G58 builds that produced the two control trials.
_RECORDING_EXECUTOR = 'c70ec1addf2f3ac758c1995bad0355e198206f3e8cd14882a40633092977d021'


# Last checked executor before the explicit multi-room selection fix.
_ROOM_SCOPE_PREDECESSOR = '8891b465121734d2c051f9543a89b038b3f30739ef2b427e25f846e387a539c8'


# The previous public executor and each verified intermediate build.
_PUBLIC_ROOM_SCOPE = '2abec48b38ce4d3aee19d9a3a72bdbf7fa31b20449d06c7945c106dd199d1a3c'
_NATIVE_INPUTS = 'd8aba6c62399650f8aefcc90e5acfe8988509b011c3477ba0c5fddcd67d1739f'
_NATIVE_WEATHER = '0d64c98a8d0281451b883310692a822484ee9811ebcb6ac55d25a525bedae178'
_NATIVE_METER = '723d4bb5194e7733b39c34d296591a40a28762eb039dd3e3dd69b13a94181651'
_NATIVE_REVIEW = 'e1f3a02868b56842a60a703c84530dca385ea9e97c39134b8ebc650b8488cbfb'
_NATIVE_PERMISSION = 'cb52f192c8f8b4847766e141d7779903b0bbc1d9501966da116f7f6bc0ba4f1c'
_COVERAGE_DISPATCH = '3db393e54a3a58e6c068fa444a3920eda0ec69846811cf01957eecd43b90f712'
_WEATHER_BINDING = '1836a185c0e38de806cdee466056323742289eaab9a09b401cc2aac2067df0ff'
OUTPUT_UPDATES += (
    ('native_input_update', {'g58_planning.py','g58_control.py','execution_inputs.py','site_recalculation.py'}),
    ('native_weather_update', {'execution_inputs.py','execution_results.py','output_resolution.py',
                               'native_weather.py','native_meter_check.py','reuse_applicability.py'}),
    ('native_meter_field_update', {'execution_inputs.py','native_meter_check.py','reuse_applicability.py'}),
    ('native_review_update', {'execution_inputs.py','execution_queue.py','native_adoption.py'}),
    ('native_permission_update', {'execution_inputs.py','execution_queue.py','native_adoption.py'}),
    ('coverage_dispatch_update', {'execution_inputs.py','execution_queue.py','site_recalculation.py',
                                  'g59e_reuse.py','g59e_comparison.py','coverage_dispatch.py'}),
    ('weather_binding_update', {'execution_inputs.py','execution_queue.py','g59e_reuse.py'}),
    ('release_07322_update', {'execution_inputs.py','g59e_reuse.py'}),
)


def verified_output_updates(contract, running):
    """Return the ordered output upgrades only for an intact installed chain."""
    if not isinstance(contract, dict) or contract.get('schema') != 2 or not running:
        return {}
    if contract.get('to_version') != '0.73.22' or contract.get('to_code_hashes') != running:
        return {}
    previous = BUDGET_UPDATES + ('integrated_history_read', 'historical_baselines', 'local_scheduling_receipts')
    previous += tuple(key for key, _ in RELEASE_OUTPUT_UPDATES)
    if digest({key: contract.get(key) for key in previous}) != _PRIOR_REGISTRY:
        return {}
    chain = {}
    last = None
    for key, expected in OUTPUT_UPDATES:
        edge = contract.get(key)
        if not isinstance(edge, dict) or not edge.get('id'):
            return {}
        old, new = edge.get('from'), edge.get('to')
        if not isinstance(old, dict) or not isinstance(new, dict) or (last is not None and old != last):
            return {}
        changed = {name for name in old.keys() | new.keys() if old.get(name) != new.get(name)}
        if changed != expected:
            return {}
        chain[key] = edge
        last = new
    if (last != running or chain['thermal_recording_update']['id'] != 'thermal-recording-v1'
            or chain['thermal_compatibility_update']['id'] != 'verified-thermal-history-v1'
            or chain['thermal_room_scope_update']['id'] != 'thermal-room-scope-v1'
            or digest(chain['thermal_compatibility_update']['to']) != _ROOM_SCOPE_PREDECESSOR
            or chain['dispatch_capacity_update']['to'] != contract['historical_baselines']['0.73.20']
            or digest(chain['thermal_recording_update']['to']) != _RECORDING_EXECUTOR):
        return {}
    if (chain['native_input_update']['from'] != contract['historical_baselines']['0.73.21']
            or digest(chain['native_input_update']['from']) != _PUBLIC_ROOM_SCOPE
            or digest(chain['native_input_update']['to']) != _NATIVE_INPUTS
            or chain['native_input_update']['id'] != 'native-input-v1'
            or chain['native_weather_update']['id'] != 'native-weather-v1'
            or digest(chain['native_weather_update']['to']) != _NATIVE_WEATHER
            or chain['native_meter_field_update']['id'] != 'native-meter-fields-v1'
            or digest(chain['native_meter_field_update']['to']) != _NATIVE_METER
            or chain['native_review_update']['id'] != 'native-review-v1'
            or digest(chain['native_review_update']['to']) != _NATIVE_REVIEW
            or chain['native_permission_update']['id'] != 'native-permission-v1'
            or digest(chain['native_permission_update']['to']) != _NATIVE_PERMISSION
            or chain['coverage_dispatch_update']['id'] != 'coverage-dispatch-v1'
            or digest(chain['coverage_dispatch_update']['to']) != _COVERAGE_DISPATCH
            or chain['weather_binding_update']['id'] != 'weather-binding-v1'
            or digest(chain['weather_binding_update']['to']) != _WEATHER_BINDING
            or chain['release_07322_update']['id'] != 'release-0.73.22'):
        return {}
    return chain


def output_versions(updates, first):
    """Directional list of verified executors that already support one output feature."""
    keys = tuple(updates)
    if first not in keys:
        return ()
    return tuple(updates[key]['to'] for key in keys[keys.index(first):])


def reviewed_executor(named):
    """Equality of two unrecognized manifests is not evidence of a known executor."""
    running = _named_files(code_hashes())
    if named == running:
        return True
    contract = read_json(ROOT.parent/'EXECUTOR_COMPATIBILITY.json')
    updates = verified_output_updates(contract, running)
    if not updates:
        return False
    return (named in contract['historical_baselines'].values()
            or any(named == contract[key][side] for key in (*BUDGET_UPDATES, *updates)
                   for side in ('from', 'to')))


def _named_files(values):
    if not isinstance(values, dict) or not values:
        raise ValueError('冻结执行程序缺少文件清单。')
    by_name = {Path(name).name: checksum for name, checksum in values.items()}
    if len(by_name) != len(values):
        raise ValueError('冻结执行程序包含重复文件名。')
    return by_name


def _local_updates(path, historical, approved):
    """Read-only registrations must never become scheduling approvals by omission."""
    if not path.is_file():
        return
    metadata = read_json(path)
    rows = metadata.get('upgrades') if isinstance(metadata, dict) else None
    if not isinstance(rows, list):
        return
    for row in rows:
        if not isinstance(row, dict):
            continue
        ident = row.get('id')
        if not isinstance(ident, str) or not ident.strip():
            continue
        kind = row.get('kind')
        read_only = row.get('historical_only', False)
        exact = 'exact_historical' in row
        if type(read_only) is not bool:
            continue
        if exact:
            if not (historical and read_only and row['exact_historical'] is True
                    and kind in (None, 'audited_historical_result_read')):
                continue
        elif read_only:
            if not historical:
                continue
        elif kind not in ('audited_scheduling_update', 'audited_reference_path_update'):
            # Older installers explicitly name executable upgrades. Missing
            # historical_only on a read entry does not grant execution.
            continue
        try:
            old = _named_files(row.get('from_code_hashes'))
            new = _named_files(row.get('to_code_hashes'))
        except (ValueError, TypeError):
            continue
        if not read_only:
            # A self-declared kind or a copied id is never an approval. Only
            # the installer’s original path migration and reviewed legacy
            # receipts can supply edges beyond the installed static registry.
            if kind == 'audited_reference_path_update':
                versions = approved.get('historical_baselines', {})
                if (ident != 'public-0.73.11-to-0.73.12' or old != versions.get('0.73.11')
                        or new != versions.get('0.73.12')):
                    continue
            elif digest(row) not in approved.get('local_scheduling_receipts', ()):
                continue
            if not historical and any(Path(p).parent != ROOT for key in ('from_code_hashes', 'to_code_hashes')
                                      for p in row[key]):
                continue
        yield old, new, ident, exact, read_only


def _predecessors(root, running, *, historical=False):
    """Walk only the approved incoming edges of this installation."""
    edges = []
    path = ROOT.parent/'EXECUTOR_COMPATIBILITY.json'
    contract = read_json(path) if path.is_file() else {}
    updates = verified_output_updates(contract, running)
    if updates:
        for key in (*BUDGET_UPDATES, *updates):
            item = updates.get(key) or contract[key]
            edges.append((item['from'], item['to'], item['id'], False))
        if historical:
            for version, checksums in contract['historical_baselines'].items():
                yield checksums, version, True
            item = contract['integrated_history_read']
            edges.append((item['from'], item['to'], item['id'], True))
    path = Path(root)/'data/execution/runtime-compatibility.json'
    for old, new, ident, exact, read_only in _local_updates(path, historical, contract if updates else {}):
        if exact:
            # A directly checked pair cannot be extended to a later revision.
            if new == running:
                yield old, ident, True
        else:
            edges.append((old, new, ident, read_only))
    known = [running]
    for current in known:
        for old, new, ident, read_only in edges:
            if new == current and old and old not in known:
                yield old, ident, read_only
                known.append(old)


def installed_paths(named, actual):
    """Expand contract basenames to their reviewed installation paths."""
    installed = {Path(path).name: path for path in actual}
    return {installed.get(name,str(ROOT / name)): checksum for name, checksum in named.items()}


def prior_local_executors(root, actual):
    """Nearest eligible local executor first, excluding historical read grants."""
    for old, _, _ in _predecessors(root, _named_files(actual)):
        yield installed_paths(old, actual)


def execution_revision(frozen, root, *, historical=False):
    actual = code_hashes()
    if frozen == actual:
        return dict(kind='frozen', code_hashes=actual)
    before, running = _named_files(frozen), _named_files(actual)
    if historical and before == running:
        return dict(kind='relocated_frozen', code_hashes=actual)
    # A relocated copy may be inspected, never silently rebound for execution.
    if not historical and frozen != installed_paths(before, actual):
        raise ValueError('执行程序目录与冻结记录不一致，请在当前位置重新准备计算。')
    for old, ident, read_only in _predecessors(root, running, historical=historical):
        if before == old:
            kind = 'audited_historical_result_read' if read_only else 'audited_scheduling_update'
            return dict(kind=kind, id=ident, code_hashes=actual)
    raise ValueError('计算程序已更新，请重新准备计算。')


def portable_reference(root,path,checksum,suffix):
    """Only Unicode/long external paths need small content-addressed local copies."""
    path=Path(path).resolve()
    if str(path).isascii() and len(str(path))<230:return str(path)
    asset_root=Path(root)/'assets'
    if not str(asset_root).isascii() or len(str(asset_root))>180:
        from foundation import config
        import tempfile
        configured=config(root).get('reference_cache_root')
        candidates=[Path(configured)] if configured else [Path(os.environ.get('LOCALAPPDATA') or tempfile.gettempdir())/'BuildingThermalWorkbench'/'references',Path(tempfile.gettempdir())/'BTWB-references']
        asset_root=None
        for base in candidates:
            if not base.is_absolute() or not str(base).isascii() or len(str(base))>150:continue
            candidate=base/('workspace_'+digest(str(Path(root).resolve()))[:16])
            try:
                candidate.mkdir(parents=True,exist_ok=True)
                marker=candidate/'workspace.json';identity=dict(workspace=str(Path(root).resolve()),kind='hashed_reference_copies_v1')
                if marker.exists() and read_json(marker)!=identity:raise ValueError('计算引用缓存归属不符，请保留核查。')
                if not marker.exists():write_json(marker,identity,candidate)
                asset_root=candidate;break
            except OSError:continue
        if asset_root is None:
            raise ValueError('工作区可以使用中文路径，但气象与作息需要可写的短英文引用目录。请在 config.json 的 reference_cache_root 中设置独立的英文文件夹，例如 D:/BTWB-references；无需移动已有工作区或结果。')
    target=owned(asset_root/(checksum[:24]+suffix),asset_root);target.parent.mkdir(parents=True,exist_ok=True)
    if not target.exists():
        data=path.read_bytes()
        import hashlib
        if hashlib.sha256(data).hexdigest()!=checksum:raise ValueError('复制期间来源内容变化。')
        temporary=target.with_name('.'+uuid.uuid4().hex)
        with temporary.open('xb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
        try:temporary.rename(target)
        except FileExistsError:temporary.unlink()
    if sha(target)!=checksum:raise ValueError('已有便携引用内容不符，请保留并核查。')
    if not str(target).isascii() or len(str(target))>=230:raise ValueError('计算运行目录需要较短的英文路径。')
    return str(target)

def retain_native(model,original,record):
    if record['factors']['building'].get('definition_status')=='checked_energyplus_import':
        from external_models.native_operations import retain_outputs
        retain_outputs(model,original,record)

def compact_model(original):
    model=copy.deepcopy(original)
    # Retain all requested variable identities, but only summary frequencies.
    requests={}
    for row in original.get('Output:Variable',{}).values():
        key=(row.get('key_value','*'),row['variable_name'],row.get('schedule_name'))
        requests[key]=row
    for name in ('Zone Mean Air Temperature','Zone Operative Temperature'):
        requests[('*',name,None)]={'key_value':'*','variable_name':name}
    if model.get('ZoneHVAC:IdealLoadsAirSystem'):
        for name in ('Zone Ideal Loads Zone Sensible Heating Energy','Zone Ideal Loads Zone Sensible Cooling Energy'):
            requests[('*',name,None)]={'key_value':'*','variable_name':name}
    rows={}
    for row in requests.values():
        for freq in ('Monthly','RunPeriod'):
            rows['NX_Output_'+str(len(rows)+1)]={**row,'reporting_frequency':freq}
    model['Output:Variable']=rows
    for kind in ('Output:Meter','Output:Meter:MeterFileOnly','Output:Meter:Cumulative','Output:Meter:Cumulative:MeterFileOnly'):
        if kind in model:
            model[kind]={n:{**v,'reporting_frequency':'RunPeriod'} for n,v in model[kind].items()}
    model['Output:SQLite']={'NX_SQLite':{'option_type':'SimpleAndTabular'}}
    # These are output controls only, never EMS/control calling points.
    model.pop('Output:JSON',None)
    model['OutputControl:Files']={'NX_Files':{'output_csv':'No','output_mtr':'No','output_eso':'No','output_sqlite':'Yes'}}
    return model

def validate_output(record, output_contract):
    if output_contract == ENVELOPE:
        if not 1 <= output_resolution.days(record['factors']['scope']['period']) <= 31:
            raise ValueError('整栋详细记录限连续 1 至 31 天。请缩短时段或使用精简记录。')
        return
    if output_contract not in (OUTPUT_CONTRACT,DAILY_CONTRACT):output_resolution.validate(record,output_contract)
    if output_contract==DAILY_CONTRACT:
        from daily_reference import require_baseline
        require_baseline(record)


def condfd_step_scope(model):
    """Match the CondFD timestep selection in EnergyPlus 26.2 SimulationManager."""
    aliases = {'conductionfinitedifference','condfd','conductionfinitedifferencedetailed',
               'conductionfinitedifferencesimplified'}
    for row in model.get('HeatBalanceAlgorithm',{}).values():
        if row.get('algorithm','').lower() in aliases:
            return '整栋建筑'
    key = 'SurfaceProperty:HeatTransferAlgorithm'
    if any(row.get('algorithm','').lower()=='conductionfinitedifference'
           for row in model.get(key,{}).values()):
        return '单个表面'
    # For these three object types the engine's timestep check reads item 1.
    # EnergyPlus enumerates epJSON object names in lexical order.
    for suffix,label in [('MultipleSurface','表面类型'),('SurfaceList','表面清单'),('Construction','构造')]:
        group = model.get(key+':'+suffix,{})
        if group and group[min(group)].get('algorithm','').lower()=='conductionfinitedifference':
            return label
    return None


def check_condfd_step(case, scope):
    if scope and case['step_minutes']>3:
        raise ValueError(f"{case.get('city') or '当前算例'}的{scope}使用有限差分导热。"
                         f"方案设为 {case['step_minutes']} 分钟，EnergyPlus 会把步长调到 3 分钟，导致结果核验失败。"
                         "请在计算安排中选择 1 或 2 分钟，保存新版本后重新生成输入。")


@lru_cache(maxsize=256)
def frozen_condfd_scope(path, checksum):
    # Cache only the classification of these exact model bytes, never the file check.
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest()!=checksum:
        raise ValueError('冻结模型在步长核对期间发生变化。')
    return condfd_step_scope(json.loads(data))


def add_envelope(model,row,record,output_contract):
    """Additional whole-building requests, separate from main frequency."""
    if output_contract != ENVELOPE:
        return None
    from output_tiers import prepare as extend
    mode=row.get('mode') or record['factors']['condition']['operation']['mode']
    case=dict(mode=mode,period=row['period'],step_minutes=row['step_minutes'])
    spec=extend(model,case,'envelope')
    model['Output:Variable']=spec['model']['Output:Variable']
    return spec['requirements']


def bundle(root,ident,expected=None,output_contract=OUTPUT_CONTRACT,*,observe_warmup=True,share_schedules=True):
    root=Path(root).resolve()
    if not re.fullmatch(r'inputs_[a-f0-9]{32}',str(ident)):raise ValueError('输入包编号不正确。')
    folder=owned(root/'data/model-inputs'/ident,root)
    manifest=read_json(folder/'manifest.json')
    if manifest['id']!=ident or (expected and sha(folder/'manifest.json')!=expected):raise ValueError('输入包清单变化，请重新准备计算。')
    record=read_json(folder/'record.json')
    if digest(record)!=manifest['identity']['record']:raise ValueError('绑定的方案快照变化。')
    validate_output(record,output_contract)
    from g58_planning import guard_contract
    guard_contract(manifest,output_contract)
    reader=VerifiedReader()
    for ref in manifest['verified_sources']:reader.check(ref)
    engine_files=manifest.get('engine_files') or record['numerics'].get('engine_files')
    if not engine_files:raise ValueError('旧输入包未绑定执行引擎，请重新生成输入。')
    for path,checksum in engine_files.items():reader.check(dict(path=path,sha256=checksum))
    engines=[p for p in engine_files if Path(p).name.lower()=='energyplus.exe']
    if len(engines)!=1:raise ValueError('未能确定唯一的已登记计算引擎。')
    cases=[]
    for row in manifest['cases']:
        model=reader.json(dict(path=str(owned(folder/row['model_file'],folder)),sha256=row['model_sha256']))
        import g58_planning as planning
        model=planning.base_model(model,row)
        if row['step_minutes']>3:
            check_condfd_step(row,condfd_step_scope(model))
        if output_contract==DAILY_CONTRACT:
            from daily_reference import prepare_model
            prepared=prepare_model(model)
        elif output_contract in output_resolution.CONTRACTS:prepared=output_resolution.prepare(model,output_contract)
        else:prepared=compact_model(model)
        retain_native(prepared,model,record)
        from stack_response import attach
        probes=attach(prepared,folder,row,record,output_contract)
        from wall_observations import attach as attach_walls
        observations=attach_walls(prepared,record,output_contract)
        extended=add_envelope(prepared,row,record,output_contract)
        climate=planning.finalize(prepared,row)
        # Verify every external schedule is already registered, never implicit cwd search.
        refs={str(Path(r['path']).resolve()):r['sha256'] for r in manifest['verified_sources']}
        weather=row['weather']['path'] if isinstance(row['weather'],dict) else row['weather']
        required={str(Path(weather).resolve()):None}
        for v in prepared.get('Schedule:File',{}).values():required[str(Path(v['file_name']).resolve())]=None
        for p in required:
            if p not in refs:raise ValueError('模型引用尚未登记的外部文件：'+p)
            required[p]=refs[p]
        sharing=share_files(prepared,required) if share_schedules else None
        for v in prepared.get('Schedule:File',{}).values():
            p=str(Path(v['file_name']).resolve());alias=portable_reference(root,p,required[p],'.txt')
            v['file_name']=alias;required[alias]=required[p]
        original_weather=str(Path(weather).resolve());weather=portable_reference(root,original_weather,required[original_weather],'.epw');required[weather]=required[original_weather]
        mode=row.get('mode') or record['factors']['condition']['operation']['mode']
        observer=add_warmup_observer(prepared,engines[0]) if observe_warmup else None
        physical={k:v for k,v in prepared.items() if not k.startswith('Output')}
        if output_contract==DAILY_CONTRACT and (mode!='controlled' or row['period']!=[1,1,12,31]):raise ValueError('逐日参考算例必须为全年温控。')
        identity=dict(model=digest(prepared),dependencies=required,engine_files=engine_files,output_contract=output_contract)
        if sharing:identity['schedule_sharing']=sharing
        if probes:identity['stack_response']=probes
        if observations:identity['wall_observations']=observations
        cases.append(dict(site_id=row['site_id'],city=row['city'],mode=mode,period=row['period'],step_minutes=row['step_minutes'],
            weather=weather,dependencies=required,model=prepared,physical_digest=digest(physical),identity=digest(identity)))
        if record['factors']['building'].get('definition_status')=='checked_energyplus_import':cases[-1]['native_output_scope']=1
        if climate:cases[-1]['thermal_recording']=climate
        if extended:cases[-1]['probe_requirements']=extended
        if observer:cases[-1]['warmup_observer']=observer
        if probes:cases[-1]['stack_response']=probes
        if observations:cases[-1]['wall_observations']=observations
        if sharing:cases[-1]['schedule_sharing']=sharing
        if output_contract!=OUTPUT_CONTRACT:cases[-1]['output_contract']=output_contract
    reader.unchanged()
    return manifest,record,engines[0],engine_files,cases

def prepare(root,ident,output_contract=OUTPUT_CONTRACT):
    root=Path(root).resolve();manifest,record,engine,engine_files,cases=bundle(root,ident,output_contract=output_contract)
    token='review_'+uuid.uuid4().hex;folder=owned(root/'data/execution/reviews'/token,root)
    codes=code_hashes()
    for index,c in enumerate(cases):
        model=c.pop('model');name=f'{index:03d}.epJSON';write_json(folder/name,model,root)
        c.update(index=index,model_file=name,model_sha256=sha(folder/name))
        c['identity']=digest(dict(inputs=c['identity'],executor=codes))
    if any(c.get('warmup_observer') for c in cases):stage_observer(folder,codes)
    plan=dict(id=token,created=now(),bundle_id=ident,bundle_sha256=sha(root/'data/model-inputs'/ident/'manifest.json'),
        record_name=record['name'],record_id=record['id'],revision=record['revision'],record_sha256=digest(record),
        engine=engine,engine_files=engine_files,cases=cases,case_count=len(cases),code_hashes=codes,
        output_contract=output_contract,conditioned_area_m2=record['factors']['building'].get('conditioned_area_m2'))
    if manifest.get('identity',{}).get('thermal'):plan['thermal_plan']=manifest['identity']['thermal']
    write_json(folder/'record.json',record,root);write_json(folder/'plan.json',plan,root)
    return public(plan,root)

def public(plan,root):
    extras={}
    if plan.get('thermal_plan'):extras['thermal_plan']=plan['thermal_plan']
    if any(c.get('thermal_recording') for c in plan['cases']):
        extras['thermal_recording']=[{k:v for k,v in (c.get('thermal_recording') or {}).items() if k not in ('new_ids','requests')} for c in plan['cases']]
    if plan.get('probe_derivation'):
        extras['probe_derivation']=plan['probe_derivation']
    if plan['output_contract']==ENVELOPE:
        series=sum(len(c['probe_requirements']) for c in plan['cases'])
        readings=sum(len(c['probe_requirements'])*output_resolution.days(c['period'])*(1440//c['step_minutes']) for c in plan['cases'])
        extras['envelope_detail']=dict(series=series,readings=readings)
    return extras | {k:plan[k] for k in ('id','created','bundle_id','record_name','record_id','revision','case_count','output_contract')} | dict(
        cases=[{k:c[k] for k in ('index','site_id','city','mode','period','step_minutes')} |
               (dict(schedule_counts=dict(original=c['schedule_sharing']['original_count'],
                                          retained=c['schedule_sharing']['retained_count'])) if c.get('schedule_sharing') else {})
               for c in plan['cases']],
        output_detail=output_resolution.description(plan['output_contract'],plan['cases'][0]['period'],plan['cases'][0]['step_minutes']) if plan['cases'] else None,
        plan_sha256=sha(Path(root)/'data/execution/reviews'/plan['id']/'plan.json'))

def indexed_case(plan, index):
    """An index in a frozen manifest identifies one row, never a relative position."""
    rows = plan.get('cases')
    if (not isinstance(rows, list) or type(plan.get('case_count')) is not int
            or plan['case_count'] != len(rows) or type(index) is not int or not 0 <= index < len(rows)):
        raise ValueError('原批次的算例数量或序号不符。')
    case = rows[index]
    if not isinstance(case, dict) or type(case.get('index')) is not int or case['index'] != index:
        raise ValueError('冻结清单中的算例序号不符。')
    return case


def weather_digest(case):
    """The selected weather is a separate field from the hashed dependency map."""
    weather = case.get('weather')
    deps = case.get('dependencies')
    value = deps.get(weather) if isinstance(deps,dict) and isinstance(weather,str) and weather else None
    if not isinstance(value,str) or not re.fullmatch('[a-f0-9]{64}', value):
        raise ValueError('所选气象文件未在本算例中登记，请重新准备输入。')
    return value


def check_input_weather(root, manifest, case, *, row=None):
    """Allow a verified path alias while retaining this input row's weather."""
    selected = weather_digest(case)
    if row is None:
        index = case.get('bundle_index',case.get('index'))
        rows = manifest.get('cases')
        if type(index) is not int or not isinstance(rows,list) or not 0 <= index < len(rows):
            raise ValueError('无法定位本算例在输入包中的气象记录，请重新准备输入。')
        row = rows[index]
    if (not isinstance(row,dict) or row.get('site_id') != case.get('site_id')
            or row.get('mode',case.get('mode')) != case.get('mode')):
        raise ValueError('气象记录对应的地点或工况与本算例不一致，请重新准备输入。')
    recorded = row.get('weather')
    if isinstance(recorded,dict):
        expected = recorded.get('sha256')
    elif isinstance(recorded,str) and recorded:
        # Single-row probe bundles store a path only. Preserve legitimate
        # rebinding of a historical dependency to a verified local copy.
        expected = case['dependencies'].get(recorded)
        if expected is None:
            VerifiedReader(history_root=root).check(dict(path=recorded,sha256=selected))
            expected = selected
    else:
        expected = None
    if expected != selected:
        raise ValueError('本算例所选气象与原输入包不一致，请重新准备输入。')


def load_review(root,ident,checksum,*,historical=False,only_index=None):
    if not re.fullmatch(r'review_[a-f0-9]{32}',str(ident)):raise ValueError('计算预览编号不正确。')
    folder=owned(Path(root)/'data/execution/reviews'/ident,root)
    if sha(folder/'plan.json')!=checksum:raise ValueError('待提交的计算清单变化，请重新预览。')
    plan=read_json(folder/'plan.json')
    if plan.get('dispatch_basis') is not None:
        from coverage_dispatch import original
        if ident!=plan['id']:raise ValueError('派发清单编号不符。')
        original(root,plan)
    cases=plan['cases'] if only_index is None else [indexed_case(plan, only_index)]
    execution_revision(plan['code_hashes'],root,historical=historical)
    record=read_json(folder/'record.json')
    if digest(record)!=plan['record_sha256']:raise ValueError('方案快照变化。')
    validate_output(record,plan['output_contract'])
    followup = plan.get('site_recalculation')
    if followup and not historical:
        from site_recalculation import validate_step
        if len(plan['cases']) != 1 or plan['cases'][0]['step_minutes'] != followup['step']:
            raise ValueError('单地点补算清单与登记的步长不符。')
        validate_step(record, followup['original_step'], followup['step'], followup.get('purpose','recovery'))
    reader=VerifiedReader(history_root=root if historical else None)
    bundle_ref=dict(path=str(Path(root)/'data/model-inputs'/plan['bundle_id']/'manifest.json'),sha256=plan['bundle_sha256'])
    if historical:
        reader.check(bundle_ref)
    else:
        manifest=reader.json(bundle_ref)
        for c in cases:
            check_input_weather(root,manifest,c)
    files = plan['engine_files']
    if historical:
        from history_locations import engine_location
        _, files = engine_location(root,plan)
    for p,h in files.items():reader.check(dict(path=p,sha256=h))
    if not historical and any(c.get('warmup_observer') for c in cases):
        reader.check(dict(path=str(observer_source(folder)),sha256=observer_checksum(plan['code_hashes'])))
    for c in cases:
        if c.get('output_contract',OUTPUT_CONTRACT)!=plan['output_contract']:raise ValueError('算例与清单的输出类型不一致。')
        if c.get('native_output_scope') is not None and (type(c['native_output_scope']) is not int or c['native_output_scope']!=1 or
                record['factors']['building'].get('definition_status')!='checked_energyplus_import'):
            raise ValueError('原生模型结果核对范围与输入不符。')
        if plan['output_contract']==ENVELOPE and not c.get('probe_requirements'):
            raise ValueError('整栋详细记录缺少正式期输出要求。')
        model_path = reader.check(dict(path=str(owned(folder/c['model_file'],folder)),sha256=c['model_sha256']))
        if not historical and (plan.get('probe_derivation',{}).get('tier')=='variables'
                               or 'variable_profile' in c):
            profile=c.get('variable_profile')
            if (not profile or len(plan['cases'])!=1 or
                    profile.get('calibration')!=plan.get('probe_derivation',{}).get('calibration')):
                raise ValueError('全变量试验缺少匹配的单算例字典依据。')
            from variable_outputs import validate
            validate(c,read_json(model_path))
        if not historical and c['step_minutes']>3:
            check_condfd_step(c,frozen_condfd_scope(model_path,c['model_sha256']))
        for p,h in c['dependencies'].items():reader.check(dict(path=p,sha256=h))
    reader.unchanged()
    return plan
