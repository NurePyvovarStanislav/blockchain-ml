"""Validate dataset and split invariants, hashes and feature reconstruction."""
import hashlib,json
from pathlib import Path
import pandas as pd
from generate import ROOT,FEATURES,extract_features

def check():
    d=ROOT/'data'/'synthetic';m=json.loads((d/'manifest.json').read_text());
    for name,digest in m['files'].items():assert hashlib.sha256((d/name).read_bytes()).hexdigest()==digest,name
    f=pd.read_csv(d/'features.csv');l=pd.read_csv(d/'labels.csv');t=pd.read_csv(d/'transfers.csv');v=pd.read_csv(d/'votes.csv');p=pd.read_csv(d/'proposals.csv');s=pd.read_csv(d/'sources.csv');links=pd.read_csv(d/'funding_links.csv')
    assert len(f)==len(l)==6000 and f.address.is_unique and l.address.is_unique
    assert set(f.address)==set(l.address) and set(l.label)=={0,1}
    assert l.groupby('owner_id').split.nunique().max()==1
    assert l[l.label==1].groupby('true_group_id').split.nunique().max()==1
    assert l[l.scenario=='demo30'].shape[0]==30 and (l[l.scenario=='demo30'].split=='test').all()
    assert t.tx_id.is_unique and not v.duplicated(['address','proposal_id']).any()
    assert t.merge(l[['address','cutoff']],on='address').eval('timestamp < cutoff').all()
    assert v.merge(l[['address','cutoff']],on='address').eval('created < cutoff').all()
    assert not set(['label','owner_id','true_group_id','scenario'])&set(f.columns)
    assert f.groupby('first_source').split.nunique().max()==1
    assert links.merge(f[['address','split']],on='address').groupby('source').split.nunique().max()==1
    assert t.merge(l[['address','split']],on='address').groupby('split').timestamp.agg(['min','max']).loc['train','max'] < t.merge(l[['address','split']],on='address').groupby('split').timestamp.agg(['min','max']).loc['validation','min']
    assert l.groupby('split').cutoff.first()['train'] < l.groupby('split').cutoff.first()['validation'] < l.groupby('split').cutoff.first()['test']
    rebuilt,linked=extract_features(l[['address','split','cutoff']],t,v,p,s)
    pd.testing.assert_frame_equal(f,rebuilt,check_dtype=False,rtol=1e-8,atol=1e-10)
    pd.testing.assert_frame_equal(links,linked.reset_index(drop=True),check_dtype=False)
    print('PASS: hashes, 6000 unique addresses, split/owner/source isolation, cutoff, schema, exact feature reconstruction, test group of 30')
if __name__=='__main__':check()
