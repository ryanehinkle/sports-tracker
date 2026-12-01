import unittest
from update_hit_timing import validate_player_timelines, merge_verified_components, summary_plays, timing_order, recover_event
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
    def test_full_name_long_text_recovery(self):
        names={"1":"Example Quarterback","2":"Example Receiver"}
        games={"1":{"passingYards":49,"passingAttempts":2,"passingCompletions":2,"passingLongest":30},"2":{"receivingYards":49,"receptions":2,"receivingLongest":30}}
        def play(i,clock,yards):
            return {"id":str(i),"period":{"number":2},"clock":{"displayValue":clock},"type":{"text":"Pass Reception"},"text":f"({clock}) Example Quarterback pass short right to Example Receiver for {yards} yards","shortText":"Pass reception","statYardage":yards}
        recovered=recover_event({"plays":[play(1,"10:00",19),play(2,"8:00",30)]},names,games)
        self.assertEqual(recovered["2"]["receivingYards"],[[19,2,"10:00"],[49,2,"8:00"]])
        self.assertEqual(recovered["1"]["passingYards"][-1],[49,2,"8:00"])
    def test_reversed_feed(self):
        from update_hit_timing import parse_event
        names={"1":"Example Receiver"}
        def play(i,clock,yards):
            return {"id":str(i),"period":{"number":2},"clock":{"displayValue":clock},"type":{"text":"Pass Reception"},"text":f"Pass complete to Example Receiver for {yards} yards","statYardage":yards}
        rows=parse_event({"plays":[play(2,"8:00",30),play(1,"10:00",19)]},names)
        self.assertEqual(rows["1"]["receivingYards"],[[19,2,"10:00"],[49,2,"8:00"]])
    def test_clock(self):
        self.assertLess(timing_order(2,"9:00"),timing_order(2,"3:00"))
if __name__=="__main__":unittest.main()
