"""Optional worker for an authorized persistent EVP subscription. No port writes."""
import os,json,time
from urllib.parse import urlencode
from hou_ops import api,connect,ledger,schema,save,now

def ids(obj):
    if isinstance(obj,list):
        for v in obj:yield from ids(v)
    if isinstance(obj,dict):
        for k,v in obj.items():
            if k in ('unitId','ctrId','eqId','appliedToNaturalKey') and isinstance(v,str):yield v
            elif isinstance(v,(dict,list)):yield from ids(v)

def listen():
    from websockets.sync.client import connect as socket
    params={'groupId':os.environ['HOU_GROUP_ID'],'id':os.environ['HOU_SUBSCRIPTION_ID']}
    token=api._authenticate(*api._load())
    url='wss://api.america.naviscloudops.com/v3/evp/notify/stream?'+urlencode(params)
    with connect(None) as db:schema(db)
    with socket(url,additional_headers={'Authorization':'Bearer '+token},open_timeout=15) as ws:
        refresh=0
        while True:
            msg=json.loads(ws.recv())
            if time.monotonic()>refresh:
                src=ledger();refresh=time.monotonic()+300
            found=set(ids(msg))
            for ref,r in src.items():
                if r['箱号'] in found:
                    save(ref,'订阅','待刷新',[{'received':now().isoformat()}])
if __name__=='__main__':
    if not all(os.getenv(k) for k in ('HOU_GROUP_ID','HOU_SUBSCRIPTION_ID')):raise SystemExit('Missing subscription configuration')
    while True:
        try:listen()
        except Exception as exc:
            print('EVP stream disconnected',type(exc).__name__,flush=True)
            time.sleep(60)

def template(number,scac):
    import re,uuid
    if not re.fullmatch('[A-Z]{4}[0-9]{7}',number) or not re.fullmatch('[A-Z]{2,4}',scac):raise ValueError
    filters=[]
    def add(name,change,pred,fields):
        filters.append(dict(eventName=name,operation='update',changeFields={'include':[change]},filter={'predicate':pred,'fields':fields.split()}))
    add('Unit','stoppedRoad',['unitId='+number],'unitId stopFlags.stoppedRoad impediments.impedimentRoad')
    add('MoveEvent','eventTypeId',['unitId='+number,'category=IMPRT','eventTypeId=UNIT_DISCH','freightKind=FCL'],'unitId eventTypeId')
    for kind in ('DI','RM'):
        add('TruckTransaction','truckVisitStatus',['ctrId='+number,'subType='+kind,'status=COMPLETE','stageId=outgate','trkcoId='+scac],'ctrId status subType trkcoId')
    add('ChargeableUnitEvent','changed',['eventTypeId=DWELL_FEE','eqId='+number],'eventTypeId eqId')
    add('GateAppointment','state',['state=CANCEL','ctrId='+number],'state ctrId id')
    return dict(type='subscribe',channel='/nsp',transport='ws',groupId='hou'+uuid.uuid4().hex,persistence=True,filters=filters)
