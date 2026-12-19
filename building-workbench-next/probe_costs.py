"""Optional, host-local calibration. No forecast grants permission to run."""
import platform
from foundation import owned, digest, read_json
from output_costs import forecast, _check


def device_key():
    return digest([platform.node(),platform.machine(),platform.processor()])


def preview(root,model,case,files,added,detail):
    out=dict(method="unknown",added_readings=added,sql_bytes=None,run_bytes=None,elapsed_seconds=None,
             note='缺少同机同条件样本，文件大小和耗时未知。仍须核对磁盘预算。')
    try:
        path=owned(root/'data/observation-samples'/(digest(model)+'.json'),root)
        if not path.is_file():
            return out
        sample=read_json(path)
        if sample['original'].get('model_digest')!=digest(model):
            return out
        report=forecast(model,case,files,machine=device_key(),base=sample['original'],high=sample['envelope'],
                        added_readings=added)
        if not report['within_sample']:
            return out
        report['method']='interpolated'
        matched=next((s for s in sample.values() if s.get('model_digest')==digest(detail)
                      and s['basis']==sample['original']['basis'] and s['rows']==sample['original']['rows']+added),None)
        if matched:
            # The optional midpoint is an independent observation. Never
            # substitute it for the estimate without checking its telemetry.
            try:
                _check(matched)
            except (ValueError, TypeError, OverflowError):
                return report
            # Publish exactly one primary resource reference. A caller reading
            # cost.elapsed_seconds gets the same figure as the user interface.
            actual={k:matched.get(k) for k in ('sql_bytes','run_bytes','elapsed_seconds','peak_gib','peak_commit_gib')}
            return dict(method='measured', measured=actual, added_readings=added, within_sample=True,
                        note='同机同模型单次试跑。引擎耗时不含排队，峰值驻留为该进程采样，不是上限或派发许可。', **actual)
        return report
    except (ValueError,KeyError,OSError,TypeError,AttributeError,OverflowError):
        return out

