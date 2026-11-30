import unittest
from update_hit_timing import validate_player_timelines, merge_verified_components, summary_plays, timing_order
class NFLTimingTests(unittest.TestCase):
    def test_components(self):
        g={"passingYards":200,"rushingYards":25}
        rows={"passingYards":[[100,1,"1:00"],[200,3,"9:00"]],"rushingYards":[[25,2,"5:00"]]}
        valid=validate_player_timelines(rows,g)
        self.assertEqual(valid["passRushYards"],[[100,1,"1:00"],[125,2,"5:00"],[225,3,"9:00"]])
        self.assertNotIn("passRushYards",validate_player_timelines({"passingYards":rows["passingYards"]},g))
    def test_zero_component(self):
        self.assertEqual(validate_player_timelines({"rushingYards":[[20,1,"9:00"]]}, {"rushingYards":20})["allPurposeYards"],[[20,1,"9:00"]])
    def test_drive_fallback(self):
        self.assertEqual(summary_plays({"plays":[],"drives":{"previous":[{"plays":[{"id":"1"}]}]}}),[{"id":"1"}])
    def test_clock(self):
        self.assertLess(timing_order(2,"9:00"),timing_order(2,"3:00"))
if __name__=="__main__":unittest.main()
