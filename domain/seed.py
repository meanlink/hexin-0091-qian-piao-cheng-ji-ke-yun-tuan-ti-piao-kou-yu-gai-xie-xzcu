"""Reproducible fictional call-centre data and an isolated staff walkthrough."""
from datetime import date
import json
from pathlib import Path

from domain import catalogue, editions, journeys, phrases, tickets

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
SEASON = {"first_day":"2030-01-01","last_day":"2060-01-01"}
FARES = (
    {"bundle_code":"COAST-GROUP","public_name":"Coastal Group Saver","fare_kind":"group",
     "source_terminal":"CEDAR","end_terminal":"HARBOR","transfer_terminal":"MOOR","segment_limit":2,
     "unit_fare_cents":3500,"smallest_party":5,"largest_party":24,"party_capacity":28,
     "connection_min":20,"connection_max":55},
    {"bundle_code":"SCHOOL-HARBOR","public_name":"School Direct Coach","fare_kind":"school",
     "source_terminal":"CEDAR","end_terminal":"HARBOR","transfer_terminal":None,"segment_limit":1,
     "unit_fare_cents":3900,"smallest_party":8,"largest_party":24,"party_capacity":45,
     "connection_min":0,"connection_max":0},
    {"bundle_code":"IVY-SAVER","public_name":"Ivy Family Saver","fare_kind":"regular",
     "source_terminal":"IVY","end_terminal":"HARBOR","transfer_terminal":None,"segment_limit":1,
     "unit_fare_cents":3000,"smallest_party":2,"largest_party":10,"party_capacity":14,
     "connection_min":0,"connection_max":0},
)
ALIAS_TARGETS = (
    ("terminal","CEDAR","cedar terminal","杉树总站","*"),
    ("terminal","HARBOR","harbor station","港湾站","*"),
    ("terminal","MOOR","moor junction","荒原换乘站","*"),
    ("terminal","IVY","ivy coach stop","常春藤站","*"),
    ("via","VIA","via","经","*"),
    ("exclude","EXCLUDE","without","不要","*"),
    ("bundle","COAST-GROUP","group saver","团体优惠","*"),
    ("bundle","COAST-GROUP","group","团票","CEDAR"),
    ("bundle","SCHOOL-HARBOR","school party","学生团","CEDAR"),
    ("bundle","IVY-SAVER","group saver","团体优惠","IVY"),
)


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def sample_query(case="good", **overrides):
    return {
        "day":fixture("coastal-line.json")["travel_day"],"origin":"CEDAR",
        "locale":"zh" if case=="chinese" else "en","passengers":12,
        "query":fixture("call-notes.json")[case], **overrides,
    }


def fixture_fare(code="COAST-GROUP", **overrides):
    base = next(fare for fare in FARES if fare["bundle_code"] == code)
    return {"expected_revision":0,**SEASON,**base,**overrides}


def fixture_service(code="CEDAR-MOOR-AM", **overrides):
    base = next(row for row in fixture("coastal-line.json")["services"] if row["segment_code"] == code)
    return {"expected_revision":0,"running":True,**SEASON,**base,**overrides}


def seed(conn):
    if editions.live_id(conn) is None:
        for stop in fixture("coastal-line.json")["terminals"]:
            if not conn.execute("SELECT 1 FROM terminals WHERE terminal_code=?", (stop["terminal_code"],)).fetchone():
                catalogue.create_terminal(conn,{"opening_day":"2020-01-01","closing_day":"2070-01-01",**stop})
        for fare in FARES:
            if not conn.execute("SELECT 1 FROM fare_bundles WHERE bundle_code=?", (fare["bundle_code"],)).fetchone():
                catalogue.revise_fare(conn,fixture_fare(fare["bundle_code"]))
        for service in fixture("coastal-line.json")["services"]:
            code = service["segment_code"]
            if not conn.execute("SELECT 1 FROM service_segments WHERE segment_code=?", (code,)).fetchone():
                catalogue.change_segment(conn,fixture_service(code))
        editions.open_edition(conn,{"edition":"APR-TICKETS"})
        revision = 0
        for index,(kind,code,english,chinese,scope) in enumerate(ALIAS_TARGETS,1):
            for locale,phrase in (("en",english),("zh",chinese)):
                body = {"edition":"APR-TICKETS","expected_edit":revision,"locale":locale,"phrase":phrase,
                        "scope":scope,"target_scope":kind,"target_code":code,"evidence":f"CALL-BOOK-{index:02}"}
                if kind == "bundle":
                    body["target_revision"] = catalogue.read_bundle(conn,code)["head_revision"]
                revision = phrases.put_phrase(conn,body)["edit_revision"]
                revision = phrases.approve_phrase(conn,{**body,"expected_edit":revision})["edit_revision"]
        publish(conn,"APR-TICKETS",None)
    return {"fixture":"Coastal Coach Group Desk","fixture_calendar":str(date.fromisoformat(
        fixture("coastal-line.json")["travel_day"]))}


def publish(conn, key, expected_live):
    proof = editions.manifest(conn,key)
    return editions.publish_edition(conn,{"edition":key,"expected_live":expected_live,
        "expected_digest":proof["digest"],"expected_edit":proof["edition"]["edit_revision"],
        "publish_note":"Reviewed fare book wording"})


def demo(conn):
    query = sample_query()
    good = tickets.make_quote(conn,query)
    claim = tickets.place_hold(conn,{"quote_code":good["quotes"][0]["quote_code"]})
    invalid = journeys.rewrite(conn,sample_query("dirty"))
    editions.open_edition(conn,{"edition":"APR-TICKETS-2","expected_live":"APR-TICKETS"})
    publish(conn,"APR-TICKETS-2","APR-TICKETS")
    stale = journeys.rewrite(conn,{**query,"expected_dictionary":"APR-TICKETS"})
    release = tickets.release_hold(conn,{"hold_code":claim["hold_code"]})
    return {"price":good,"hold":claim,"dirty_call":invalid,"stale_lookup":stale,"released":release}
