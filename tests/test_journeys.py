"""Online recognition, exclusions, route scope and policy freshness."""
from domain import catalogue, editions, journeys, seed
from tests.desk import DeskTest


class JourneyTests(DeskTest):
    def test_longest_phrase_and_negated_fare(self):
        result = journeys.rewrite(self.conn,seed.sample_query())
        self.assertEqual(result["state"],"qualified")
        self.assertEqual(list(result["intent"]["included"]),["COAST-GROUP"])
        self.assertEqual(result["intent"]["excluded"],["SCHOOL-HARBOR"])
        self.assertEqual(result["intent"]["transfer"],"MOOR")

    def test_chinese_adjacent_direction_markers(self):
        result = journeys.rewrite(self.conn,seed.sample_query("chinese"))
        self.assertEqual(result["intent"]["destination"],"HARBOR")
        self.assertEqual(result["candidates"][0]["bundle_code"],"COAST-GROUP")

    def test_local_alias_shadows_global_fare(self):
        body = seed.sample_query(origin="IVY",query="group saver from Ivy Coach Stop to Harbor Station",passengers=7)
        result = journeys.rewrite(self.conn,body)
        self.assertEqual(result["candidates"][0]["bundle_code"],"IVY-SAVER")
        self.assertEqual(result["origin_zone"],"INLAND")

    def test_dirty_via_does_not_silently_bind_to_destination(self):
        result = journeys.rewrite(self.conn,seed.sample_query("dirty"))
        self.assertEqual(result["state"],"clarification")
        self.assertEqual(result["reason"],"unresolved_qualifier")
        self.assertFalse(result["candidates"])

    def test_terminal_marker_must_agree_with_counter(self):
        result = journeys.rewrite(self.conn,seed.sample_query(query="group saver from Ivy Coach Stop to Harbor Station"))
        self.assertEqual(result["reason"],"origin_scope_mismatch")

    def test_stale_alias_revision_degrades_to_clarification(self):
        catalogue.revise_fare(self.conn,seed.fixture_fare(expected_revision=1))
        result = journeys.rewrite(self.conn,seed.sample_query())
        self.assertEqual(result["state"],"clarification")
        self.assertEqual(result["excluded_fares"],[{"bundle_code":"COAST-GROUP","reason":"fare_superseded"}])

    def test_dictionary_precondition_rejects_client_cached_release(self):
        editions.open_edition(self.conn,{"edition":"NEW","expected_live":"APR-TICKETS"})
        seed.publish(self.conn,"NEW","APR-TICKETS")
        result = journeys.rewrite(self.conn,seed.sample_query(expected_dictionary="APR-TICKETS"))
        self.assertEqual(result["state"],"refresh_dictionary")
        self.assertEqual(result["edition"],"NEW")
        self.assertEqual(result["candidates"],[])

    def test_only_negated_fare_never_qualifies(self):
        body = seed.sample_query(query="group saver without the group saver to Harbor Station")
        result = journeys.rewrite(self.conn,body)
        self.assertEqual(result["excluded_fares"][0]["reason"],"explicit_exclusion")
        self.assertFalse(result["candidates"])
