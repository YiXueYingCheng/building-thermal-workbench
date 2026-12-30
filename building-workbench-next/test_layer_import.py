"""Offline DeST import regression. Only the Access extractor and its input are synthetic.

Run with Python -B. No real database, registered engine, server or user catalog is needed.
"""
import base64
from copy import deepcopy
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

APP=Path(__file__).resolve().parent
import accdb_import as ai
import accdb_conversion as ac
from runtime_settings import normalize_config
from foundation import digest,read_json,sha,write_json
from manage import current
from workspace_setup import initialize
from g59e_reuse import _physics
from ordinary_envelope import inventory
from layer_audit import RULE,PHYSICAL,assess,verified


def tables():
    d={k:[] for k in ai.REQUIRED}
    d['ROOM']=[dict(ID=1,NAME='R1',AREA=12,VOLUME=36,FURNITURE_COEF=1,OF_STOREY=1,OF_ROOM_GROUP=1,TYPE=1)]
    d['ROOM_GROUP']=[dict(ROOM_GROUP_ID=1,IS_AC_ROOM=True,AC_SCHEDULE_ID=1,AC_T_MIN_SCHEDULE=2,
                          SET_T_MIN_SCHEDULE=3,SET_T_MAX_SCHEDULE=4,AC_T_MAX_SCHEDULE=5)]
    d['ROOM_TYPE_DATA']=[dict(ID=1,NAME='Test')]
    d['STOREY']=[dict(ID=1,HEIGHT=3,MULTIPLE=1,NO=0)]
    d['ENVIRONMENT']=[dict(SOUTH_DIRECTION=270,CITY_NAME='Test',LATITUDE=30,LONGITUDE=120,ELEVATION=10,GROUND_REFLECT_COEF=.2)]
    d['GROUND_DATA']=[dict(HOUR=h,T=20) for h in range(8760)]
    d['CLIMATE_DATA']=[dict(HOUR=h,DRY_BULB_T=20) for h in range(8760)]
    for i,value in enumerate([1,16,18,26,28],1):
        raw=base64.b64encode(struct.pack('<d',value)*8760).decode()
        d['SCHEDULE_YEAR'].append(dict(NAME=str(i),SCHEDULE_ID=i,DATA={'base64':raw}))
    gain=dict(OF_ROOM=1,GAIN_ID=1,DIST_MODE=1,PER_AREA=False,SCHEDULE=1)
    d['DIST_MODE']=[dict(DIST_MODE_ID=1,DIST_AIR=.5)]
    d['OCCUPANT_GAINS']=[dict(**gain,MINNUMBER=0,MAXNUMBER=1,HEAT_PER_PERSON=80,DAMP_PER_PERSON=.05)]
    d['LIGHT_GAINS']=[dict(**gain,MINPOWER=0,MAXPOWER=36,HEAT_RATE=.8)]
    d['EQUIPMENT_GAINS']=[dict(**gain,MINPOWER=0,MAXPOWER=30,MIN_HUM=0,MAX_HUM=0)]
    d['SYS_MATERIAL']=[dict(MATERIAL_ID=1,CNAME='coat',CONDUCTIVITY=.2,DENSITY=200,SPECIFIC_HEAT=800),
                       dict(MATERIAL_ID=2,CNAME='core',CONDUCTIVITY=1,DENSITY=1900,SPECIFIC_HEAT=900)]
    for kind in ['OUTWALL','ROOF','GROUNDFLOOR']:
        d['SYS_'+kind+'_MATERIAL']=[dict(STRUCT_ID=1,LAYER_NO=1,LENGTH=150,MATERIAL_ID=2),
                                  dict(STRUCT_ID=1,LAYER_NO=0,LENGTH=30,MATERIAL_ID=1)]
    # Exterior room-side face alternates between SIDE1 and SIDE2. Roof is SIDE1.
    box=[[(0,0,0),(4,0,0),(4,0,3),(0,0,3)],[(4,0,0),(4,3,0),(4,3,3),(4,0,3)],
         [(4,3,0),(0,3,0),(0,3,3),(4,3,3)],[(0,3,0),(0,0,0),(0,0,3),(0,3,3)],
         [(0,0,3),(4,0,3),(4,3,3),(0,3,3)],[(0,3,0),(4,3,0),(4,0,0),(0,0,0)],
         [(1,0,1),(2,0,1),(2,0,2),(1,0,2)]]
    for i,vertices in enumerate(box,1):
        d['PLANE'].append(dict(PLANE_ID=i,GEOMETRY=i))
        d['GEOMETRY'].append(dict(GEOMETRY_ID=i,BOUNDARY_LOOP_ID=i))
        for k,(x,y,z) in enumerate(vertices):
            d['POINT'].append(dict(POINT_ID=10*i+k,X=x,Y=y,Z=z))
            d['LOOP_POINT'].append(dict(POINT=10*i+k,LOOP_ID=i,POINT_NO=k))
        ids=[i*10,i*10+1]
        for outside,sid in enumerate(ids):
            d['SURFACE'].append(dict(SURFACE_ID=sid,OF_ROOM=0 if outside else 1,GEOMETRY=i,
                TYPE=(2 if i==6 else 1) if outside else 4,AZIMUTH=[180,90,0,270,-999,999,180][i-1],
                AREA=[12,9,12,9,12,12,1][i-1],TILT=90,ABSORB_COEF=.4+outside*.2,
                BLACKNESS=.8+outside*.1,VENTILATION_COEF=8+outside*10))
        if i%2==0:ids.reverse()
        binding=dict(ID=i,MIDDLE_PLANE=i,SIDE1=ids[0],SIDE2=ids[1])
        if i<=6:d['MAIN_ENCLOSURE'].append(dict(**binding,CONSTRUCTION=1,KIND=[1,1,1,1,3,4][i-1]))
        else:d['WINDOW'].append(dict(**binding,OF_ENCLOSURE=1,TYPE=1,WINDOW_CONSTRUCTION=1,CURTAIN=0,SHADINGID=0))
    d['WINDOW_TYPE_DATA']=[dict(ID=1,NAME='window',K=2,SC=.5,LIGHT_TRANS_RATIO=.6)]
    return d


class ImportTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=r=Path(temp.name)
        write_json(r/'config.json',normalize_config(read_json(APP/'config.example.json'),APP),r)
        initialize(r)
        self.source=r/'tiny.accdb'
        self.source.write_bytes(b'synthetic source, no Access database')
        self.weather=r/'test.epw'
        self.weather.write_text('LOCATION,Test,X,CN,X,999999,30,120,8,10\n'+'header\n'*7+'0,0,0,0,0,0,20\n'*8760,encoding='ascii')
        self.enterContext(patch.dict(os.environ,{'PYTHONDONTWRITEBYTECODE':'1'}))
        self.enterContext(patch('runtime_settings.powershell_environment',return_value='no-powershell'))
        self.enterContext(patch.object(ai,'run_command',self.extract))

    def extract(self,args,log,p):
        self.assertEqual(args[0],'no-powershell')
        self.assertEqual(sha(self.source),sha(p/'source/tiny.accdb'))
        for name,value in tables().items():write_json(p/'tables'/(name+'.json'),value,self.root)
        write_json(p/'extraction.json',dict(passed=True),self.root)

    def wait(self,response,expected):
        p=ai.folder(self.root,response['id'])
        with ai.LOCK:thread=ai.JOBS.get(str(p))
        if thread:thread.join(45)
        state=ai.status(self.root,p.name)
        if state['stage']!=expected:
            logs=[x.read_text(encoding='utf8')[-1100:] for x in p.glob('*.log')]
            self.fail(str((state['stage'],state['message'],logs)))
        return p

    def stage(self):
        r=self.root
        p=self.wait(ai.start(r,'inspect',path=str(self.source)),'inspected')
        catalog=current(r)
        marker=Path(__file__).resolve()
        catalog['workspace_runtime']=dict(executable='test-marker-only',engine_files={str(marker):sha(marker)})
        catalog['sites']['test']=dict(id='test',name='Test',weather=ai.ref(self.weather),eligible=True)
        request=dict(name='Same model',mapping={'1':'source'},weather='test',mapping_confirmed=True,
                     ground='slab_default_soil',shading='reject',temperature='source',availability='source')
        return self.wait(ai.start(r,'convert',ident=p.name,request=request,catalog=catalog),'review')

    def target(self,p):
        return self.root/'data/imported-buildings'/(p.name+'.json')

    def make_legacy(self,p):
        """Recreate the old SIDE1 error on synthetic staged data, keeping face optics."""
        src=read_json(p/'source-record.json')
        _,models,d,audit=verified(src)
        deps={v['path']:v['sha256'] for v in src['dependencies']}
        before={mode:_physics(m,dict(dependencies=deps)) for mode,m in models.items()}
        for c in audit['constructions']:
            if c['direction']!='outdoor_to_room' or c['side']!=1:continue
            for m in models.values():
                con=m['Construction'][c['name']]
                names=list(con.values())
                for i,field in enumerate(con):
                    name='Old_'+c['name']+'_'+field
                    props=deepcopy(m['Material'][names[i]])
                    props.update({k:m['Material'][names[-1-i]][k] for k in PHYSICAL})
                    m['Material'][name]=props
                    con[field]=name
            layers=c['layers_outside_to_inside']
            old=deepcopy(layers[::-1])
            for item,opposite in zip(layers,old):
                item.update({k:opposite[k] for k in (*PHYSICAL,'source_layer','source_material_id','source_name')})
        with self.assertRaises(ValueError):ac.verify_exterior_order(models,d,audit)
        audit.pop('layer_order_rule')
        for c in audit['constructions']:
            for k in ('direction','first_surface_id','last_surface_id','source_table','source_structure'):c.pop(k)
        for mode,m in models.items():
            self.assertNotEqual(before[mode],_physics(m,dict(dependencies=deps)))
            model=src['models'][mode]
            write_json(model['path'],m,self.root)
            model.update(ai.ref(model['path']))
        src['building']['model_snapshot']=src['models']['controlled']
        src['record']['factors']['building']=src['building']
        src['envelope']=inventory(models['controlled'])
        ref=next(v for v in src['source_refs'] if Path(v['path']).name=='conversion-audit.json')
        write_json(ref['path'],audit,self.root)
        ref.update(ai.ref(ref['path']))
        src['record']['provenance']['source_refs']=src['source_refs']
        acceptance=read_json(p/'acceptance.json')
        for field in ('layer_order_rule','exterior_order'):
            src['evidence'].pop(field)
            acceptance.pop(field)
        src['snapshot_id']=digest({k:v for k,v in src.items() if k not in ('snapshot_id','record')})
        src['record']['provenance']['snapshot_id']=src['snapshot_id']
        acceptance.update(sha256=digest(src),building=src['building'])
        write_json(p/'source-record.json',src,self.root)
        write_json(p/'acceptance.json',acceptance,self.root)
        return src

    def test_legacy_then_same_database(self):
        p=self.stage()
        src=self.make_legacy(p)
        r=self.root
        old=assess(src)
        self.assertEqual((old['status'],old['changed_walls'],old['changed_roofs']),('legacy',2,1))
        self.assertEqual(ai.status(r,p.name)['message'],ai.OLD_ORDER_NOTICE)
        with self.assertRaisesRegex(ValueError,'重新检查原数据库'):ai.publish(r,p.name,digest(src))
        self.assertFalse(self.target(p).exists())
        # A pre-upgrade registration remains readable, including on repeated confirmation.
        original={src['building']['id']:src}
        write_json(self.target(p),dict(data=original,sha256=digest(original)),r)
        write_json(p/'status.json',dict(stage='published',id=p.name,record_id=src['record']['id']),r)
        frozen={f:sha(f) for f in [self.target(p),self.source,*p.rglob('*')] if f.is_file()}
        self.assertEqual(ai.publish(r,p.name,digest(src))['record_id'],src['record']['id'])
        q=self.stage()
        self.assertNotEqual(q,p)
        new=read_json(q/'source-record.json')
        acceptance=read_json(q/'acceptance.json')
        self.assertEqual(acceptance['exterior_order'],dict(rule=RULE,walls=4,roofs=1))
        self.assertEqual(acceptance['source_sha256'],src['evidence']['source_sha256'])
        self.assertEqual(acceptance['input_cases'],2)
        self.assertFalse(acceptance['engine_run'])
        self.assertNotEqual(acceptance['bundle_id'],read_json(p/'acceptance.json')['bundle_id'])
        self.assertNotEqual(new['snapshot_id'],src['snapshot_id'])
        self.assertEqual(assess(new)['status'],'corrected')
        with self.assertRaisesRegex(ValueError,'核对内容已变'):ai.publish(r,q.name,digest(src))
        for _ in range(2):self.assertEqual(ai.publish(r,q.name,digest(new))['new_simulations'],0)
        self.assertEqual(current(r)['ordinary_buildings'],{**original,new['building']['id']:new})
        self.assertEqual(frozen,{f:sha(f) for f in frozen})

    def test_bindings_and_collision(self):
        p=self.stage()
        r=self.root
        src=read_json(p/'source-record.json')
        _,models,d,audit=verified(src)
        for key,value in [('layer_order_rule','OLD'),('direction','reversed'),('first_surface_id',999),
                          ('last_surface_id',999),('source_structure',999),('source_table','SYS_INWALL')]:
            altered=deepcopy(audit)
            (altered if key=='layer_order_rule' else altered['constructions'][0])[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):ac.verify_exterior_order(models,d,altered)
        self.assertEqual(ai.backend(self.root),APP.parent/'dependencies/dest_compatibility')
        files={Path(v['path']).name:v['sha256'] for v in src['evidence']['conversion_programs']}
        for name in ['convert_drawing26.py','check_source_openings.py','build_drawing26_models.py','wall_assignments.py','door_mapping.py']:
            self.assertEqual(files[name],sha(ai.backend(self.root)/name))
        manifest=p/'model/source-mapped/source-manifest.json'
        self.assertIn(ai.ref(manifest),src['source_refs'])
        self.assertEqual(read_json(manifest)['destep_source_sha256'],sha(ai.backend(self.root)/'destep-source.zip'))
        ref=Path(src['dependencies'][0]['path'])
        saved=ref.read_bytes()
        ref.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'来源内容已变化'):ai.publish(r,p.name,digest(src))
        ref.write_bytes(saved)
        self.assertFalse(self.target(p).exists())
        write_json(self.target(p),dict(data={},sha256=digest({})),r)
        frozen=sha(self.target(p))
        with self.assertRaisesRegex(ValueError,'编号与已有登记冲突'):ai.publish(r,p.name,digest(src))
        self.assertEqual(frozen,sha(self.target(p)))

    def test_native_model_is_not_a_dest_room_template(self):
        catalog=current(self.root)
        before=ai.options(catalog,self.root)
        catalog.setdefault('ordinary_buildings',{})['energyplus_test']=dict(
            building=dict(name='Office',definition_status='checked_energyplus_import'),
            native_import=dict(source='Office'))
        self.assertEqual(ai.options(catalog,self.root),before)

    def test_native_share_of_publish(self):
        r=self.root
        p=ai.folder(r,'import_'+'1'*32)
        bid='energyplus_'+'1'*16
        val=dict(building=dict(id=bid,definition_status='checked_energyplus_import'),models={},weather=ai.ref(self.weather),
                 source_refs=[],dependencies=[],record=dict(id=bid+'_reference'),site=dict(id=bid+'_weather'))
        write_json(p/'source-record.json',val,r)
        write_json(p/'acceptance.json',dict(sha256=digest(val),building=val['building']),r)
        write_json(p/'status.json',dict(id=p.name,stage='review'),r)
        self.assertEqual(ai.publish(r,p.name,digest(val))['new_simulations'],0)
        self.assertEqual(current(r)['ordinary_buildings'][bid],val)


if __name__=='__main__':unittest.main(verbosity=2)
