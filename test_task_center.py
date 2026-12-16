import unittest
from datetime import datetime, timedelta
from task_center import ET, UTC, JOBS, eligible, slot, outcome


class TaskTests(unittest.TestCase):
    def test_defaults(self):
        for key, (_,_,zone,start,minute,options) in JOBS.items():
            for hours in options:
                times=[datetime(2026,12,16,h,minute,tzinfo=zone) for h in range(start,24,options[0])]
                self.assertEqual(sum(eligible(key,'schedule',t,True,hours) for t in times),24//hours)
                self.assertFalse(eligible(key,'schedule',times[0],False,hours))
                self.assertTrue(eligible(key,'workflow_dispatch',times[0],False,hours))

    def test_clocks(self):
        for month,expected in [(1,3),(7,4)]:
            t=datetime(2026,month,10,0,30,tzinfo=ET)
            self.assertEqual(slot('hou-yard',t,8,True).hour,expected)
            self.assertEqual(slot('port-morning',t,24,True).hour,10)
            self.assertEqual(slot('pnct-turns',t,4,True).hour,4)
        self.assertEqual(slot('sav-yard',datetime(2026,1,1,23,30,tzinfo=ET),1,True).day,2)

    def test_outcomes(self):
        for key,log,status in [('pnct-turns','PNCT run verified 0','预警'),
            ('pnct-turns','PNCT run verified 16\n本轮新增 0','完成'),
            ('sav-yard','共享额度下次开放','未请求'),
            ('sav-yard','明确可提判断 0\n已更新 22，剩余 0','预警'),
            ('hou-yard','verified 17 382 230','完成'),
            ('hou-sync','Houston processed 2\nSUMMARY 库存 认证失败 2','预警'),
            ('port-morning','::warning::PNCT','预警')]:
            self.assertEqual(outcome(key,log,0)[0],status)
            self.assertEqual(outcome(key,log,1)[0],'失败')
