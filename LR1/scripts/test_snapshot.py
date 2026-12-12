"""Offline contract tests for downloader. Does not claim an actual API connection."""
import unittest
from fetch_snapshot import collect,PQ,VQ
class TestCollector(unittest.TestCase):
    def test_clean_and_dedupe(self):
        p={'id':'p1','created':90,'start':100,'end':200,'type':'single-choice','choices':['A','B'],'network':'1','snapshot':'123','space':{'id':'ens.eth'}}
        def v(i,t,c):return {'id':str(i),'voter':'0x123','created':t,'choice':c,'vp':3,'proposal':{'id':'p1'},'space':{'id':'ens.eth'}}
        def mock(q,variables):return {'proposals':[p]} if q==PQ else {'votes':[v(1,110,1),v(2,120,2),v(3,250,1),v(4,130,[1,2])]}
        props,raw,df,stats=collect('ens.eth',300,1,mock)
        self.assertEqual(len(props),1);self.assertEqual(len(raw),4);self.assertEqual(len(df),1);self.assertEqual(df.iloc[0].choice,2);self.assertEqual(stats['invalid_votes'],2);self.assertEqual(stats['repeated_address_proposal'],1)
    def test_no_proposals(self):
        with self.assertRaises(RuntimeError):collect('ens.eth',300,1,lambda q,v:{'proposals':[]})
    def test_duplicate_vote_id(self):
        p={'id':'p1','created':90,'start':100,'end':200,'type':'single-choice','choices':['A','B']}
        def mock(q,variables):return {'proposals':[p]} if q==PQ else {'votes':[{'id':'v'},{'id':'v'}]}
        with self.assertRaises(RuntimeError):collect('ens.eth',300,1,mock)
if __name__=='__main__':unittest.main()
