"""Download actual public Snapshot records; never substitute synthetic data on failure."""
import argparse, hashlib, json, os, time, urllib.request
from pathlib import Path
from datetime import datetime, timezone
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
URL='https://hub.snapshot.org/graphql'

def query(q, variables):
    headers={'Content-Type':'application/json','User-Agent':'DAO-ML-educational/1.0'}
    if os.getenv('SNAPSHOT_API_KEY'): headers['x-api-key']=os.environ['SNAPSHOT_API_KEY']
    req=urllib.request.Request(URL,json.dumps({'query':q,'variables':variables}).encode(),headers)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req,timeout=35) as resp: payload=json.load(resp)
            if payload.get('errors'): raise RuntimeError(str(payload['errors']))
            if not isinstance(payload.get('data'),dict):raise RuntimeError('Missing GraphQL data')
            return payload['data']
        except (OSError,ValueError,RuntimeError) as exc:
            if attempt==2:raise RuntimeError(f'Snapshot request failed: {exc}') from exc
            time.sleep(2**attempt)

PQ='''query($space:String!,$skip:Int!){proposals(first:100,skip:$skip,where:{space:$space,state:"closed"},orderBy:"created",orderDirection:desc){id title start end created choices type network snapshot space{id}}}'''
VQ='''query($id:String!,$skip:Int!){votes(first:500,skip:$skip,where:{proposal:$id},orderBy:"created",orderDirection:asc){id voter created choice vp proposal{id} space{id}}}'''

def collect(space,cutoff,n,request=query):
    proposals=[]; seen=set()
    for skip in range(0,10000,100):
        page=request(PQ,{'space':space,'skip':skip})['proposals']
        for p in page:
            if p['id'] in seen:continue
            seen.add(p['id'])
            if p['end']<=cutoff and p['type']=='single-choice' and len(p['choices'])>=2:proposals.append(p)
        if len(proposals)>=n or len(page)<100:break
    proposals=sorted(proposals,key=lambda p:(p['created'],p['id']),reverse=True)[:n]
    if len(proposals)<n:raise RuntimeError(f'Only {len(proposals)} eligible proposals; need {n}')
    rows=[];raw=[]
    for p in proposals:
        ids=set();all_votes=[]
        for skip in range(0,100000,500):
            page=request(VQ,{'id':p['id'],'skip':skip})['votes']
            for v in page:
                if v['id'] in ids:raise RuntimeError('Duplicate vote ID during pagination; retry')
                ids.add(v['id']);all_votes.append(v)
            if len(page)<500:break
        else:raise RuntimeError('Pagination limit reached; refusing partial export')
        raw.extend(all_votes)
        for v in all_votes:
            c=v['choice'];addr=v['voter'].lower()
            if not isinstance(c,int) or isinstance(c,bool) or not 1<=c<=len(p['choices']):continue
            if not (p['start']<=v['created']<=p['end']<=cutoff):continue
            if v['proposal']['id']!=p['id'] or v['space']['id']!=space:raise RuntimeError('Mismatched proposal or space')
            rows.append((v['id'],addr,p['id'],space,p['network'],p['snapshot'],v['created'],c,v.get('vp'),(v['created']-p['start'])/3600))
        time.sleep(.15)
    if not rows:raise RuntimeError('No valid votes')
    df=pd.DataFrame(rows,columns=['id','address','proposal_id','space','network','snapshot','created','choice','vp','delay_hours'])
    before=len(df);df=df.sort_values(['created','id']).drop_duplicates(['address','proposal_id'],keep='last')
    return proposals,raw,df,{'raw_votes':len(raw),'invalid_votes':len(raw)-before,'repeated_address_proposal':before-len(df)}

def save(space,cutoff,n):
    props,raw,df,counts=collect(space,cutoff,n)
    out=ROOT/'data'/'snapshot';out.mkdir(parents=True,exist_ok=True)
    # Only write after all requests have succeeded.
    for name,obj in [('proposals.json',props),('raw_votes.json',raw)]: (out/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')
    df.to_csv(out/'votes.csv',index=False)
    summary={'source':URL,'space':space,'cutoff_utc':datetime.fromtimestamp(cutoff,timezone.utc).isoformat(),'retrieved_utc':datetime.now(timezone.utc).isoformat(),'proposal_count':len(props),'valid_votes':len(df),'unique_addresses':int(df.address.nunique()),'min_vote_time':datetime.fromtimestamp(int(df.created.min()),timezone.utc).isoformat(),'max_vote_time':datetime.fromtimestamp(int(df.created.max()),timezone.utc).isoformat(),**counts,'missing_vp':int(df.vp.isna().sum()),'license':'Public API; independent data reuse license not verified; no Sybil labels.','files':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in [out/'proposals.json',out/'raw_votes.json',out/'votes.csv']}}
    (out/'manifest.json').write_text(json.dumps(summary,indent=2),encoding='utf-8');print(json.dumps(summary,indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--space',default='ens.eth');p.add_argument('--cutoff',default='2025-01-01');p.add_argument('--proposals',type=int,default=12);a=p.parse_args()
    if not 1<=a.proposals<=100: p.error('proposals must be in 1..100')
    save(a.space,int(pd.Timestamp(a.cutoff,tz='UTC').timestamp()),a.proposals)
