"""Operator guarantees for terminal, fare and timetable revisions."""
from domain import catalogue as catalog, seed
from runtime.errors import BusinessError
from tests.desk import DeskTest


class CatalogueTests(DeskTest):
    def test_terminal_close_is_exclusive(self):
        with self.assertRaisesRegex(BusinessError,"does not handle"):
            catalog.terminal(self.conn,"CEDAR","2070-01-01")

    def test_cross_zone_bundle_preserves_terminal_keys(self):
        fare = catalog.read_bundle(self.conn,"COAST-GROUP")
        self.assertEqual(catalog.terminal(self.conn,fare["source_terminal"])["zone"],"INLAND")
        self.assertEqual(catalog.terminal(self.conn,fare["end_terminal"])["zone"],"COAST")

    def test_bundle_cannot_outlast_destination_calendar(self):
        with self.assertRaisesRegex(BusinessError,"outlasts"):
            catalog.revise_fare(self.conn,seed.fixture_fare(expected_revision=1,last_day="2072-01-01"))

    def test_cannot_revise_beneath_current_fare_head(self):
        catalog.revise_fare(self.conn,seed.fixture_fare(expected_revision=1,unit_fare_cents=3700))
        with self.assertRaisesRegex(BusinessError,"base revision changed"):
            catalog.revise_fare(self.conn,seed.fixture_fare(expected_revision=1,unit_fare_cents=3850))
        self.assertEqual(catalog.read_bundle(self.conn,"COAST-GROUP")["unit_fare_cents"],3700)

    def test_existing_operating_segment_cannot_change_route(self):
        with self.assertRaisesRegex(BusinessError,"new segment code"):
            catalog.change_segment(self.conn,seed.fixture_service(expected_revision=1,destination="IVY"))

    def test_retirement_is_terminal(self):
        catalog.retire_bundle(self.conn,{"bundle_code":"COAST-GROUP","expected_revision":1})
        with self.assertRaisesRegex(BusinessError,"cannot be reissued"):
            catalog.revise_fare(self.conn,seed.fixture_fare(expected_revision=1))
        self.assertEqual(catalog.read_bundle(self.conn,"COAST-GROUP")["sale_state"],"retired")

    def test_segment_change_prevents_stale_dispatch_write(self):
        catalog.change_segment(self.conn,seed.fixture_service(expected_revision=1,running=False))
        with self.assertRaisesRegex(BusinessError,"Segment base revision changed"):
            catalog.change_segment(self.conn,seed.fixture_service(expected_revision=1))
