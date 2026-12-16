import sys,types,unittest
from unittest.mock import patch
try:import db_backend
except ImportError:sys.modules['db_backend']=types.SimpleNamespace(connect=None,read_sql=None)
import hou_ops as h
class Cases(unittest.TestCase):
 def test_release(self):
    v=dict(category='IMPRT',transitState='S40_YARD',stopFlags={'stoppedRoad':False},timestamps={'timeIn':'2026-12-10'})
    r={'ATA日期':'2026-12-10'}
    self.assertEqual(h.match([v],r),v)
    self.assertFalse(h.match([v,v],r))
    self.assertFalse(h.match([v],{'ATA日期':'2025-01-01'}))
    self.assertTrue(h.api.summary(v)['提柜判断'].startswith('可提'))
    v['stopFlags']['stoppedRoad']=True
    self.assertIn('不可提',h.api.summary(v)['提柜判断'])
 def test_page(self):
    c=object.__new__(h.Client);c.token='test';c.disabled=set()
    with patch.object(h.api,'fetch',side_effect=[{'content':[],'paging':{'next':'x'}},{'content':[{'unitId':'A'}]},{'content':[{'unitId':'B'}]}]):
        self.assertEqual(c.query('库存','A'),[{'unitId':'A'}])
        with self.assertRaises(h.api.LookupFailure):c.query('库存','A')
if __name__=='__main__':unittest.main()
