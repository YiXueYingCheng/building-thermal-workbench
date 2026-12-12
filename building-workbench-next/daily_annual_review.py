"""Check the annual loads of a calendar-reviewed W00 from immutable engine outputs."""
import shutil
import tempfile
from pathlib import Path

from foundation import read_json, sha


def inspect(root, job, folder, case, execution):
    from calendar_adoption import receipt_for
    from execution_results import _read
    from warmup_review import require
    receipt = receipt_for(root, job)
    require(receipt and case['output_contract']=='daily_sensible_reference_v1'
            and case['mode']=='controlled' and case['period']==[1,1,12,31],
            '请先核对这份逐日参考的原输出和来源。')
    source=read_json(receipt['result'])
    require(source['identity']==job['identity'] and source['attempt']==job['attempt']
            and source['daily_reference']['data_checks_passed'] and source['days']==365,
            '逐日参考的地点、原运行或完整性校验不符。')
    reviewed_csv=Path(receipt['result']).with_name('daily-loads.csv')
    originals=['model.epJSON','run/eplusout.sql','run/eplusout.end','run/eplusout.err']
    if case.get('warmup_observer'):originals.append('wb_warmup.py')
    require(sha(folder/'model.epJSON')==case['model_sha256'],'模型与冻结版本不同。')
    # The engine reader writes a daily CSV. Give it its own directory and bind
    # the inspected bytes back to the frozen original files before returning.
    with tempfile.TemporaryDirectory(dir=Path(root)/'verification') as temp:
        stage=Path(temp)
        (stage/'run').mkdir()
        for name in originals:shutil.copyfile(folder/name,stage/name)
        raw=_read(stage,case,execution['returncode'],execution['elapsed_seconds'],inspect_warmup=True)
        artifacts={}
        for name in originals:
            h=raw['artifacts'][str(stage/name)]
            require(sha(folder/name)==h,'核查期间原始输出发生变化。')
            artifacts[str(folder/name)]=h
        require((stage/'daily-loads.csv').read_bytes()==reviewed_csv.read_bytes(),
                '逐日参考与原 SQL 重新汇出的数据不同。')
        artifacts[str(reviewed_csv)]=sha(reviewed_csv)
    require(raw['daily_reference']['source_sql_sha256']==source['daily_reference']['source_sql_sha256'],
            '年度核查的原始数据库与逐日来源不同。')
    raw['artifacts']=artifacts
    raw['acceptance_scope']='annual_sensible_loads_only'
    return raw
