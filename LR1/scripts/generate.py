"""Deterministic, entirely synthetic event histories; no actual wallets or RPC calls."""
import hashlib, json
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SEED = 20261210
DAY = 86400
FEATURES = ['tx_count','tx_per_day','age_days','median_gap_hours','counterparty_count','first_source_size','amount_median','amount_iqr','fee_median','vote_count','vote_participation','vote_delay_median_hours','vote_delay_iqr_hours']

def identifier(s):
    return '0x'+hashlib.sha256(('synthetic-only:'+s).encode()).hexdigest()[:40]

def write_csv(df, path):
    df.to_csv(path, index=False, float_format='%.10g', lineterminator='\n')

def generate(root=ROOT):
    rng=np.random.default_rng(SEED)
    data=root/'data'/'synthetic';data.mkdir(parents=True,exist_ok=True)
    labels=[];tx=[];votes=[];proposals=[];sources={};counter=0
    # Separate nonoverlapping observation windows, all funding/owner IDs unique across splits.
    for split,n,start in [('train',3600,'2024-01-01'),('validation',1200,'2024-05-01'),('test',1200,'2024-09-01')]:
        t0=int(pd.Timestamp(start,tz='UTC').timestamp());cutoff=t0+90*DAY
        pids=[f'{split}-p{j:02}' for j in range(18)]
        starts={p:t0+(10+j*4)*DAY for j,p in enumerate(pids)}
        for p in pids: proposals.append((split,p,starts[p],starts[p]+3*DAY))
        services=[identifier(f'{split}-service-{j}') for j in range(16)]
        honest_shared=[identifier(f'{split}-shared-{j}') for j in range(max(12,n//45))]
        sources.update({s:'service' for s in services});sources.update({s:'nonservice' for s in honest_shared})
        groups=[];remain=n//5
        if split=='test': groups.append((1,30,'demo30'));remain-=30
        while remain:
            k=min(remain,int(rng.integers(5,37)));groups.append((1,k,''));remain-=k
        # Legitimate groups share behavioral preferences/funding, not ownership.
        left=n-n//5
        while left:
            k=min(left,int(rng.integers(3,23)));groups.append((0,k,''));left-=k
        rng.shuffle(groups)
        for j,(label,k,scenario) in enumerate(groups):
            group=f'{split}-g{j:03}'
            primary=identifier(group+'-fund');sources[primary]='nonservice'
            # Heterogeneous and overlapping distributions. Honest cohorts can be synchronized too.
            cohesion=float(rng.beta(3.4,2.5) if label else rng.beta(2.2,3.1))
            intensity=float(rng.normal(3.0+0.15*label,0.65))
            common_age=float(rng.uniform(12,87)); common_amount=float(rng.normal(-2.0,0.85))
            preference=rng.choice([1,2],size=len(pids));common_delays=rng.uniform(1,70,size=len(pids))
            common_probs=rng.uniform(.15,.8,size=len(pids))
            # Nonexclusive source sharing: legitimate users may use an identical nonservice source.
            common_source=primary if label or rng.random()<.35 else rng.choice(honest_shared)
            for a in range(k):
                addr=identifier(f'wallet-{counter}');counter+=1
                owner=group if label else f'{split}-owner-{counter}'
                labels.append((addr,split,cutoff,label,owner,group if label else '',scenario))
                age=int(np.clip(cohesion*common_age+(1-cohesion)*rng.uniform(5,90)+rng.normal(0,8),2,89))
                earliest=cutoff-age*DAY
                num=int(np.clip(rng.lognormal(intensity,.65),1,160))
                if rng.random()<.008:num=int(rng.integers(180,251))
                times=np.sort(rng.integers(earliest,cutoff,size=num));times[0]=earliest
                unique=identifier(f'{addr}-source');sources[unique]='nonservice'
                u=rng.random()
                source=(rng.choice(services) if u<.18 else common_source if u<.18+.70*cohesion else unique)
                if rng.random()<.09: source=None # unobserved funding; omit counterpart, do not replace by shared unknown
                others=[identifier(f'{addr}-peer-{i}') for i in range(int(rng.integers(2,18)))];sources.update({s:'nonservice' for s in others})
                for z,t in enumerate(times):
                    incoming=z==0 or rng.random()<.28
                    peer=source if z==0 else (source if incoming and rng.random()<.55 else rng.choice(others))
                    amount=float(rng.lognormal(common_amount,.9))
                    if rng.random()<.012:amount*=100
                    fee=float(rng.lognormal(-6.5,.85)) if rng.random()>.07 else np.nan
                    tx.append((f'stx-{len(tx)}',addr,int(t),'in' if incoming else 'out',peer,amount,fee))
                if rng.random()<.07: continue
                for m,p in enumerate(pids):
                    if starts[p]<earliest or rng.random()>common_probs[m]*.65+.2:continue
                    choice=int(preference[m] if rng.random()<cohesion else rng.integers(1,3))
                    delay=float(np.clip(cohesion*common_delays[m]+(1-cohesion)*rng.uniform(0,72)+rng.normal(0,3),0,71.99))
                    votes.append((addr,p,starts[p]+int(delay*3600),choice))
    labels=pd.DataFrame(labels,columns=['address','split','cutoff','label','owner_id','true_group_id','scenario'])
    tx=pd.DataFrame(tx,columns=['tx_id','address','timestamp','direction','counterparty','amount_eth','fee_eth'])
    votes=pd.DataFrame(votes,columns=['address','proposal_id','created','choice'])
    props=pd.DataFrame(proposals,columns=['split','proposal_id','start','end'])
    source_df=pd.DataFrame(sources.items(),columns=['source','kind'])
    for name,df in [('labels',labels),('transfers',tx),('votes',votes),('proposals',props),('sources',source_df)]:write_csv(df,data/f'{name}.csv')
    # Aggregate from observed events, never using class/owner/group/scenario.
    features, funding=extract_features(labels[['address','split','cutoff']],tx,votes,props,source_df)
    write_csv(features,data/'features.csv');write_csv(funding,data/'funding_links.csv')
    manifest={'source':'synthetic','seed':SEED,'addresses':len(labels),'license':'CC0-1.0 (proposed for generated data)','files':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(data.glob('*.csv'))}}
    (data/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    return features,labels

def extract_features(index,tx,votes,props,source_df):
    t=tx.merge(index[['address','cutoff']],on='address',validate='many_to_one');t=t[t.timestamp<t.cutoff].sort_values(['address','timestamp','tx_id'])
    v=votes.merge(index,on='address',validate='many_to_one').merge(props,on=['split','proposal_id'],validate='many_to_one')
    v=v[(v.created<v.cutoff)&(v.end<=v.cutoff)&(v.created>=v.start)&(v.created<v.end)].copy();v['delay']=(v.created-v.start)/3600
    t['gap']=t.groupby('address').timestamp.diff()/3600
    ag=t.groupby('address').agg(tx_count=('tx_id','size'),first_seen=('timestamp','min'),median_gap_hours=('gap','median'),counterparty_count=('counterparty','nunique'),amount_median=('amount_eth','median'),amount_iqr=('amount_eth',lambda x:x.quantile(.75)-x.quantile(.25)),fee_median=('fee_eth','median'))
    # First observed incoming transfer only, even if its source is missing.
    first=t[t.direction=='in'].drop_duplicates('address')[['address','counterparty']].rename(columns={'counterparty':'first_source'}).merge(source_df,left_on='first_source',right_on='source',how='left').drop(columns='source')
    f=index.merge(ag,on='address',how='left').merge(first,on='address',how='left')
    f['age_days']=(f.cutoff-f.first_seen)/DAY;f['tx_per_day']=f.tx_count/f.age_days.clip(lower=1/DAY)
    f['first_source_size']=np.nan
    known=f.first_source.notna();f.loc[known,'first_source_size']=f.loc[known].groupby(['split','first_source']).first_source.transform('size')
    va=v.groupby('address').agg(vote_count=('proposal_id','nunique'),vote_delay_median_hours=('delay','median'),vote_delay_iqr_hours=('delay',lambda x:x.quantile(.75)-x.quantile(.25)))
    f=f.merge(va,on='address',how='left');f['vote_count']=f.vote_count.fillna(0).astype(int)
    f['vote_participation']=f.vote_count/f.split.map(props.groupby('split').proposal_id.nunique())
    links=t[t.direction=='in'][['address','counterparty']].dropna().drop_duplicates().merge(source_df,left_on='counterparty',right_on='source',how='left');links=links[links.kind=='nonservice'][['address','source']].sort_values(['address','source'])
    return f[['address','split','cutoff','first_source','kind']+FEATURES],links

if __name__=='__main__':
    f,l=generate();print(f'Generated {len(f)} addresses; Sybil={int(l.label.sum())}')
