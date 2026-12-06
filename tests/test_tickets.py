"""Live timetable gates, stale quote guards and transactional allotments."""
from unittest.mock import patch

from domain import catalogue, editions, seed, tickets
from runtime.errors import BusinessError
from runtime import dispatch
from tests.desk import DeskTest


class TicketTests(DeskTest):
    def test_transfer_floor_excludes_faster_tight_itinerary(self):
        quote = self.quote()
        itinerary = quote["itinerary"]
        self.assertEqual(itinerary["second"]["segment_code"],"MOOR-HARBOR-AM")
        self.assertEqual(itinerary["wait_minutes"],25)
        self.assertEqual(quote["price_cents"],42000)

    def test_overnight_transfer_uses_next_service_day(self):
        result = self.quote(depart_after=1200)
        self.assertEqual(result["itinerary"]["first"]["service_day"],"2042-04-22")
        self.assertEqual(result["itinerary"]["second"]["service_day"],"2042-04-23")
        self.assertEqual(result["itinerary"]["wait_minutes"],30)

    def test_cancelled_segment_cannot_support_existing_quote(self):
        quote = self.quote()
        catalogue.change_segment(self.conn,seed.fixture_service(expected_revision=1,running=False))
        with self.assertRaisesRegex(BusinessError,"connection changed"):
            self.hold(quote)

    def test_live_dictionary_change_invalidates_unheld_quote(self):
        quote = self.quote()
        editions.open_edition(self.conn,{"edition":"NEW","expected_live":"APR-TICKETS"})
        seed.publish(self.conn,"NEW","APR-TICKETS")
        with self.assertRaisesRegex(BusinessError,"wording was replaced"):
            self.hold(quote)

    def test_bundle_retirement_invalidates_unheld_quote(self):
        quote = self.quote()
        catalogue.retire_bundle(self.conn,{"bundle_code":"COAST-GROUP","expected_revision":1})
        with self.assertRaisesRegex(BusinessError,"is retired"):
            self.hold(quote)

    def test_hold_requires_capacity_recheck_and_release_frees_it(self):
        first = self.quote(passengers=20)
        second = self.quote(passengers=12)
        reserved = self.hold(first)
        self.assertEqual(reserved["remaining_seats"],8)
        with self.assertRaisesRegex(BusinessError,"insufficient group allotment"):
            self.hold(second)
        tickets.release_hold(self.conn,{"hold_code":reserved["hold_code"]})
        self.assertEqual(self.hold(second)["remaining_seats"],16)

    def test_expiry_boundary_is_exclusive_even_without_cleanup_worker(self):
        quote = self.quote()
        with patch("domain.tickets.now",return_value=quote["expires_at"]):
            with self.assertRaisesRegex(BusinessError,"quote has expired"):
                self.hold(quote)
            tickets.expire_quotes(self.conn)
            self.assertEqual(tickets.quote_status(self.conn,{"quote_code":quote["quote_code"]})["status"],"expired")

    def test_viewer_cannot_hold_operator_seats(self):
        self.conn.commit()
        quote = dispatch.invoke("price-journey",seed.sample_query(),"viewer",self.db)["quotes"][0]
        with self.assertRaises(BusinessError) as caught:
            dispatch.invoke("hold-group-seats",{"quote_code":quote["quote_code"]},"viewer",self.db)
        self.assertEqual(caught.exception.status,403)
