"""Offline checks for paper_roll.py. Uses only temporary local state."""
import unittest
import paper_roll as p

T = 1798387200
RULES = {'MARKET_LOT_SIZE':{'stepSize':'.001','minQty':'.001','maxQty':'1000'},
         'MIN_NOTIONAL':{'notional':'5'}}


class Checks(unittest.TestCase):
    def wallet(self,side=1):
        s=p.fresh(T-1)
        self.assertTrue(p.enter(s,T,'TEST',dict(side=side,stop=100-side*2),100,RULES))
        return s

    def test_deadlines(self):
        for side in [1,-1]:
            for profitable,limit in [(False,24),(True,288)]:
                s=self.wallet(side)
                for i in range(limit):
                    bar=(100,101,99,100+side*int(profitable),1)
                    x=p.settle_bar(s,T+p.BAR*i,bar,101,99)
                    if i<limit-1:
                        self.assertIsNone(x)
                self.assertEqual(x['reason'],'timeout' if profitable else 'stale')

    def test_protect(self):
        s=self.wallet()
        self.assertIsNone(p.settle_bar(s,T,(100,103,99,101,1),103,99))
        self.assertEqual(s['position']['entry'],s['position']['stop'])
        self.assertEqual(p.settle_bar(s,T+300,(101,102,99,100,1),102,99)['reason'],'protect')

    def test_liquidation(self):
        s=self.wallet(-1)
        self.assertEqual(p.settle_bar(s,T,(100,112,99,101,1),112,99)['reason'],'liquidation')
        self.assertLess(s['cash'],.02)

    def test_ladder(self):
        for old,amount in [(0,100),(100,200),(300,400)]:
            s=self.wallet()
            s.update(bank=old,cash=2*amount-old)
            x=p.settle_bar(s,T,(100,106,99,105,1),106,99)
            self.assertEqual(x['withdrawn'],amount)
            self.assertAlmostEqual(s['cash']+s['bank'],2*amount+x['net'])

    def test_limits(self):
        s=self.wallet()
        self.assertFalse(p.eligible(s,T+14400,'OTHER'))
        s['position']=None
        self.assertFalse(p.eligible(s,T+14399,'OTHER'))
        self.assertTrue(p.eligible(s,T+14400,'OTHER'))
        self.assertFalse(p.eligible(s,T+14400,'TEST'))
        s['used']+=['B','C']
        self.assertFalse(p.eligible(s,T+14400,'OTHER'))
        self.assertTrue(p.eligible(s,T+86400,'TEST'))


    def test_missing_sqlite_is_isolated(self):
        import sys
        from unittest.mock import patch
        from app.services import paper_roll as service
        from app.api.paper_roll_api import require_storage
        from fastapi import HTTPException

        service.sqlite_driver.cache_clear()
        self.addCleanup(service.sqlite_driver.cache_clear)
        with patch.dict(sys.modules, {'sqlite3': None, 'pysqlite3': None}):
            with self.assertRaises(HTTPException) as error:
                require_storage()
            self.assertEqual(error.exception.status_code, 503)
            with self.assertLogs(service.log, level='ERROR'):
                service.tick()
            self.assertFalse(service._worker.locked())
        driver = service.sqlite_driver()
        service.sqlite_driver.cache_clear()
        with patch.dict(sys.modules, {'sqlite3': None, 'pysqlite3': driver}):
            self.assertIs(service.sqlite_driver(), driver)

    def test_pause_persists_and_preserves_position(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from app.services import paper_roll as service
        from pathlib import Path
        from contextlib import closing

        with TemporaryDirectory() as folder, patch.object(service, 'DB', Path(folder)/'test.db'):
            state = self.wallet()
            with closing(service.connect()) as con, con:
                service._save(con, state)
            service.set_paused(True)
            self.assertTrue(service.dashboard()['paused'])
            with patch.object(service.time, 'time', return_value=T+15):
                service.set_paused(False)
            with closing(service.connect()) as con:
                resumed = service._load(con)
            self.assertFalse(resumed['paused'])
            self.assertEqual(resumed['position'], state['position'])
            self.assertEqual(resumed['resume_after'], (T//p.BAR+1)*p.BAR)


if __name__=='__main__':
    unittest.main()
