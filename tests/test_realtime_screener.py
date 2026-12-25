import tempfile,unittest
from pathlib import Path
from realtime_screener import normalize,candidates,buy_fill,sell_fill,executable,Lifecycle
class Tests(unittest.TestCase):
 def test_unknown_volume_is_kept(self): self.assertIn("N/USDT",normalize({"N/USDT":{"bid":1,"ask":1.1}}))
 def test_bad_quotes_removed(self): self.assertEqual(set(normalize({"X/USDT":{"bid":2,"ask":1}})),set())
 def test_all_cross_venue_pairs(self):
  q=lambda b,a:{"bid":b,"ask":a}
  r=candidates({"a":{"X/USDT":q(9.8,10)},"b":{"X/USDT":q(10.5,10.6)},"c":{"X/USDT":q(10.2,10.3)}},1)
  self.assertIn(("a","c"),{(x["buy_ex"],x["sell_ex"]) for x in r})
 def test_depth_must_cover_trade(self): self.assertIsNone(buy_fill([[10,1]],100)); self.assertIsNone(sell_fill([[10,1]],2))
 def test_fees_reduce_net(self):
  r=executable("X/USDT","a","b",{"asks":[[10,20]]},{"bids":[[10.5,20]]},100,.1,.1)
  self.assertLess(r["net_pct"],r["gross_pct"])
 def test_lifecycle_close_reopen(self):
  with tempfile.TemporaryDirectory() as d:
   s=Lifecycle(Path(d)/"x.db"); row={"symbol":"X/USDT","buy_ex":"a","sell_ex":"b","net_pct":1}
   self.assertEqual(len(s.update([row.copy()],1000)[0]),1)
   self.assertEqual(s.update([],1010)[1],["X/USDT|a->b"])
   self.assertEqual(len(s.update([row.copy()],1020)[0]),1)
if __name__=="__main__": unittest.main()
