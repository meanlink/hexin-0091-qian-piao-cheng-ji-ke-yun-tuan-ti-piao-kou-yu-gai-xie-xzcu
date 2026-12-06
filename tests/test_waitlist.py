"""Waitlist queues, whole-group packing, dictionary callbacks and promotion races."""
import threading
from unittest.mock import patch

from domain import catalogue, editions, phrases, seed, tickets, waitlist
from runtime import dispatch
from runtime.errors import BusinessError
from tests.desk import DeskTest

DEPARTURE = {
    "bundle_code": "COAST-GROUP",
    "journey_day": "2042-04-22",
    "first_segment": "CEDAR-MOOR-AM",
    "final_segment": "MOOR-HARBOR-AM",
    "final_service_day": "2042-04-22",
}


class WaitlistTests(DeskTest):
    def join(self, passengers, case="good", **changes):
        body = {
            **seed.sample_query(case, passengers=passengers),
            "bundle_code": "COAST-GROUP",
            "first_segment": "CEDAR-MOOR-AM",
            "final_segment": "MOOR-HARBOR-AM",
            **changes,
        }
        return waitlist.join(self.conn, body)

    def join_waiting(self, passengers, **changes):
        result = self.join(passengers, **changes)
        self.assertEqual(result["state"], "waiting", result)
        return result["entry"]["entry_code"]

    def hold_seats(self, passengers):
        quote = self.quote(passengers=passengers)
        return self.hold(quote)

    def unfreed_holds(self):
        return self.conn.execute(
            "SELECT COUNT(*) FROM ticket_holds WHERE freed_at IS NULL"
        ).fetchone()[0]

    def entry(self, code):
        return waitlist.entry_dict(waitlist.read_entry(self.conn, code))

    def test_join_queues_only_when_allotment_cannot_take_the_party(self):
        self.hold_seats(20)
        full = self.join(12)
        self.assertEqual(full["state"], "waiting")
        self.assertEqual(full["free_seats"], 8)
        self.assertEqual(full["entry"]["passengers"], 12)
        fits = self.join(6)
        self.assertEqual(fits["state"], "bookable_now")
        with self.assertRaisesRegex(BusinessError, "did not recognize this fare"):
            self.join(12, bundle_code="SCHOOL-HARBOR")

    def test_recommend_packs_whole_groups_and_explains_the_tradeoff(self):
        held = self.hold_seats(24)
        big = self.join_waiting(14)
        mid = self.join_waiting(7)
        small = self.join_waiting(6)
        tickets.release_hold(self.conn, {"hold_code": held["hold_code"]})
        self.hold_seats(14)
        result = waitlist.recommend(self.conn, DEPARTURE)
        self.assertEqual(result["free_seats"], 14)
        self.assertEqual(result["policy"], waitlist.POLICY)
        chosen = {entry["entry_code"] for entry in result["selection"]["entries"]}
        self.assertEqual(chosen, {mid, small})
        self.assertEqual(result["selection"]["groups"], 2)
        self.assertEqual(result["selection"]["passengers"], 13)
        self.assertEqual([entry["entry_code"] for entry in result["left_waiting"]], [big])
        self.assertEqual(result["tradeoff"]["chosen"], {"groups": 2, "passengers": 13})
        self.assertEqual(result["tradeoff"]["alternative"], {"groups": 1, "passengers": 14})
        self.assertIn("整团", result["tradeoff"]["note"])
        self.assertEqual(self.entry(big)["status"], "waiting")

    def test_promote_then_retry_never_books_a_group_twice(self):
        held = self.hold_seats(24)
        first = self.join_waiting(5)
        second = self.join_waiting(6)
        tickets.release_hold(self.conn, {"hold_code": held["hold_code"]})
        self.hold_seats(22)
        body = {**DEPARTURE, "entries": [first, second]}
        result = waitlist.promote(self.conn, body)
        self.assertEqual(result["state"], "promoted")
        self.assertEqual([item["entry_code"] for item in result["promoted"]], [first])
        self.assertEqual(result["skipped"], [{"entry_code": second, "reason": "insufficient_free_seats"}])
        self.assertEqual(result["free_seats_remaining"], 1)
        self.assertEqual(self.unfreed_holds(), 2)
        retry = waitlist.promote(self.conn, body)
        self.assertEqual(retry["state"], "unchanged")
        self.assertEqual([item["entry_code"] for item in retry["already_promoted"]], [first])
        self.assertEqual(retry["already_promoted"][0]["hold_code"], result["promoted"][0]["hold_code"])
        self.assertEqual(self.unfreed_holds(), 2)
        self.assertEqual(self.entry(second)["status"], "waiting")
        self.assertIsNone(self.entry(second)["hold_code"])

    def test_promote_replays_stored_reply_under_one_idempotency_key(self):
        held = self.hold_seats(24)
        code = self.join_waiting(5)
        tickets.release_hold(self.conn, {"hold_code": held["hold_code"]})
        self.hold_seats(22)
        self.conn.commit()
        body = {**DEPARTURE, "entries": [code]}
        first = dispatch.invoke("promote-waitlist", body, "operator", self.db, "counter-7-attempt-1")
        replay = dispatch.invoke("promote-waitlist", body, "operator", self.db, "counter-7-attempt-1")
        self.assertEqual(first, replay)
        self.assertEqual(len(first["promoted"]), 1)
        self.assertEqual(self.unfreed_holds(), 2)

    def test_two_counters_cannot_promise_the_same_seat(self):
        held = self.hold_seats(24)
        big = self.join_waiting(14)
        mid = self.join_waiting(7)
        small = self.join_waiting(6)
        tickets.release_hold(self.conn, {"hold_code": held["hold_code"]})
        self.hold_seats(14)
        self.conn.commit()
        barrier = threading.Barrier(2)
        outcomes, failures = [], []

        def submit(entries, key):
            try:
                barrier.wait(timeout=10)
                outcomes.append(dispatch.invoke(
                    "promote-waitlist", {**DEPARTURE, "entries": entries}, "operator", self.db, key,
                ))
            except Exception as error:  # noqa: BLE001 - surfaced by the assertions below
                failures.append(error)

        one = threading.Thread(target=submit, args=([big], "counter-1"))
        two = threading.Thread(target=submit, args=([mid, small], "counter-2"))
        one.start()
        two.start()
        one.join(30)
        two.join(30)
        self.assertEqual(failures, [])
        self.assertEqual(len(outcomes), 2)
        boarded = sum(item["passengers"] for result in outcomes for item in result["promoted"])
        self.assertIn(boarded, (13, 14))
        statuses = {code: self.entry(code)["status"] for code in (big, mid, small)}
        if boarded == 14:
            self.assertEqual(statuses, {big: "promoted", mid: "waiting", small: "waiting"})
        else:
            self.assertEqual(statuses, {big: "waiting", mid: "promoted", small: "promoted"})
        used = tickets.allotment_used(self.conn, DEPARTURE, tickets.now())
        self.assertEqual(used, 14 + boarded)
        self.assertLessEqual(used, 28)
        holds = self.conn.execute(
            "SELECT COUNT(*), COUNT(DISTINCT hold_code) FROM ticket_holds WHERE freed_at IS NULL"
        ).fetchone()
        self.assertEqual(holds[0], holds[1])

    def test_dictionary_change_parks_the_entry_for_a_callback(self):
        self.hold_seats(20)
        query = "团体优惠 学生团 从杉树总站 经荒原换乘站 到港湾站"
        code = self.join_waiting(12, case="chinese", query=query)
        self.assertEqual(self.entry(code)["recognized"], ["COAST-GROUP", "SCHOOL-HARBOR"])
        editions.open_edition(self.conn, {"edition": "NEW", "expected_live": "APR-TICKETS"})
        phrases.remove_phrase(self.conn, {
            "edition": "NEW", "expected_edit": 0, "locale": "zh", "phrase": "学生团",
            "scope": "CEDAR", "target_scope": "bundle", "target_code": "SCHOOL-HARBOR",
        })
        seed.publish(self.conn, "NEW", "APR-TICKETS")
        result = waitlist.recommend(self.conn, DEPARTURE)
        self.assertEqual(result["selection"]["entries"], [])
        self.assertEqual([entry["entry_code"] for entry in result["pending_callback"]], [code])
        self.assertEqual(self.entry(code)["status"], "callback")
        self.assertEqual(self.entry(code)["status_note"], "recognition_changed")
        restored = waitlist.restore(self.conn, {"entry_code": code})
        self.assertEqual(restored["state"], "waiting")
        self.assertEqual(restored["entry"]["recognized"], ["COAST-GROUP"])
        again = waitlist.recommend(self.conn, DEPARTURE)
        self.assertEqual(again["pending_callback"], [])
        self.assertEqual([entry["entry_code"] for entry in again["left_waiting"]], [code])

    def test_lost_recognition_stays_parked_until_the_call_is_dropped(self):
        self.hold_seats(20)
        code = self.join_waiting(12, case="chinese")
        editions.open_edition(self.conn, {"edition": "NEW", "expected_live": "APR-TICKETS"})
        seed.publish(self.conn, "NEW", "APR-TICKETS")
        editions.open_edition(self.conn, {"edition": "NEW-2", "expected_live": "NEW"})
        phrases.remove_phrase(self.conn, {
            "edition": "NEW-2", "expected_edit": 0, "locale": "zh", "phrase": "团体优惠",
            "scope": "*", "target_scope": "bundle", "target_code": "COAST-GROUP",
        })
        seed.publish(self.conn, "NEW-2", "NEW")
        waitlist.recommend(self.conn, DEPARTURE)
        self.assertEqual(self.entry(code)["status"], "callback")
        self.assertEqual(self.entry(code)["status_note"], "recognition_lost")
        with self.assertRaisesRegex(BusinessError, "still does not recognize"):
            waitlist.restore(self.conn, {"entry_code": code})
        dropped = waitlist.drop(self.conn, {"entry_code": code})
        self.assertEqual(dropped["state"], "dropped")
        with self.assertRaisesRegex(BusinessError, "not_awaiting_callback|callback"):
            waitlist.restore(self.conn, {"entry_code": code})

    def test_changed_timetable_blocks_promotion_but_keeps_the_entry_waiting(self):
        held = self.hold_seats(24)
        code = self.join_waiting(12)
        tickets.release_hold(self.conn, {"hold_code": held["hold_code"]})
        catalogue.change_segment(self.conn, seed.fixture_service(expected_revision=1, running=False))
        result = waitlist.promote(self.conn, {**DEPARTURE, "entries": [code]})
        self.assertEqual(result["state"], "unchanged")
        self.assertEqual(result["skipped"], [{"entry_code": code, "reason": "timetable_changed"}])
        self.assertEqual(self.entry(code)["status"], "waiting")
        self.assertEqual(self.unfreed_holds(), 0)

    def test_sweep_settles_released_holds_and_requeues_expired_ones(self):
        held = self.hold_seats(24)
        expired = self.join_waiting(5)
        released = self.join_waiting(6)
        tickets.release_hold(self.conn, {"hold_code": held["hold_code"]})
        self.hold_seats(16)
        result = waitlist.promote(self.conn, {**DEPARTURE, "entries": [expired, released], "minutes": 1})
        self.assertEqual(len(result["promoted"]), 2)
        by_code = {item["entry_code"]: item for item in result["promoted"]}
        tickets.release_hold(self.conn, {"hold_code": by_code[released]["hold_code"]})
        later = tickets.now() + 120
        with patch("domain.waitlist.now", return_value=later):
            waitlist.sweep(self.conn)
        self.assertEqual(self.entry(released)["status"], "settled")
        expired_entry = self.entry(expired)
        self.assertEqual(expired_entry["status"], "waiting")
        self.assertEqual(expired_entry["status_note"], "hold_expired")
        self.assertIsNone(expired_entry["hold_code"])

    def test_viewer_cannot_touch_the_waitlist(self):
        self.conn.commit()
        with self.assertRaises(BusinessError) as caught:
            dispatch.invoke("join-waitlist", {**DEPARTURE}, "viewer", self.db)
        self.assertEqual(caught.exception.status, 403)
