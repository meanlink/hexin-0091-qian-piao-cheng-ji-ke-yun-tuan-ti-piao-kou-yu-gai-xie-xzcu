"""Issue time-limited fare quotes and atomically claim group allotments."""
from datetime import date, datetime, time as clock_time, timedelta, timezone
from secrets import token_hex
import time

from domain.catalogue import fare_current, terminal
from domain.connections import guard_quote, qualify
from domain.editions import live
from domain.fields import bad, identifier, number
from domain.journeys import rewrite


SERVICE_ZONE = timezone(timedelta(hours=8))


def now():
    return int(time.time())


def make_quote(conn, body, role=None):
    lookup = rewrite(conn,body)
    if lookup["state"] != "qualified":
        return lookup
    after = number({**body,"depart_after":body.get("depart_after",0)},"depart_after",0,1439)
    day = lookup["day"]
    wall = datetime.now(SERVICE_ZONE)
    if date.fromisoformat(day) < wall.date():
        return {**lookup,"state":"historical_lookup","quotes":[]}
    if date.fromisoformat(day) == wall.date():
        after = max(after,wall.hour*60+wall.minute+1)
    quoted,unavailable = [],[]
    current = now()
    for fare in lookup["candidates"]:
        available = qualify(conn,fare,day,after)
        if not available:
            unavailable.append({"bundle_code":fare["bundle_code"],"reason":"no_valid_timetable"})
            continue
        saved = 0
        for itinerary in available:
            first,second = itinerary["first"],itinerary["second"]
            fees = lookup["passengers"] * fare["unit_fare_cents"]
            key = "Q-" + token_hex(10).upper()
            signature = {
                "bundle_code":fare["bundle_code"],"journey_day":day,"first_segment":first["segment_code"],
                "final_segment":second["segment_code"] if second else None,
                "final_service_day":second["service_day"] if second else None,
            }
            if fare["party_capacity"] - allotment_used(conn,signature,current) < lookup["passengers"]:
                continue
            departure = datetime.combine(date.fromisoformat(day),clock_time(),SERVICE_ZONE)
            deadline = min(current+480,int(departure.timestamp())+first["depart"]*60)
            if deadline <= current:
                continue
            conn.execute(
                "INSERT INTO ticket_quotes(quote_code,edition,release_digest,bundle_code,fare_revision,journey_day,"
                "seat_count,price_cents,first_segment,first_revision,final_segment,final_revision,final_service_day,"
                "expires_at,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'offered')",
                (key,lookup["edition"],lookup["release_digest"],fare["bundle_code"],fare["revision"],day,
                 lookup["passengers"],fees,first["segment_code"],first["segment_revision"],
                 signature["final_segment"],second["segment_revision"] if second else None,
                 signature["final_service_day"],deadline),
            )
            quoted.append({
                "quote_code":key,"bundle_code":fare["bundle_code"],"fare_revision":fare["revision"],
                "destination_zone":terminal(conn,fare["end_terminal"],day)["zone"],"itinerary":itinerary,
                "price_cents":fees,"expires_at":deadline,
            })
            saved += 1
            if saved == 3:
                break
        if not saved:
            unavailable.append({"bundle_code":fare["bundle_code"],"reason":"allotment_unavailable"})
    state = "quoted" if quoted else "not_bookable"
    return {**lookup,"state":state,"quotes":quoted,
            "timetable_exclusions":unavailable}


def read_quote(conn, key):
    row = conn.execute("SELECT * FROM ticket_quotes WHERE quote_code=?", (key,)).fetchone()
    if row is None:
        bad("Unknown fare quote","quote_missing",404)
    return dict(row)


def allotment_used(conn, quote, current):
    return conn.execute(
        "SELECT COALESCE(SUM(seat_count),0) FROM ticket_holds JOIN ticket_quotes USING(quote_code) "
        "WHERE freed_at IS NULL AND hold_until>? AND bundle_code=? AND journey_day=? "
        "AND first_segment=? AND final_segment IS ? AND final_service_day IS ?",
        (current,quote["bundle_code"],quote["journey_day"],quote["first_segment"],
         quote["final_segment"],quote["final_service_day"]),
    ).fetchone()[0]


def validate_quote(conn, quote, current):
    if quote["expires_at"] <= current:
        bad("Fare quote has expired","quote_expired",409)
    edition = live(conn)
    if (quote["edition"],quote["release_digest"]) != (edition["edition"],edition["published_digest"]):
        bad("Fare wording was replaced after quoting","quote_dictionary_changed",409)
    fare = fare_current(conn,quote["bundle_code"],quote["fare_revision"],quote["journey_day"])
    guard_quote(conn,fare,quote)
    available = fare["party_capacity"] - allotment_used(conn,quote,current)
    if available < quote["seat_count"]:
        bad("This journey has insufficient group allotment","allotment_full",409)
    return available


def place_hold(conn, body, role=None):
    key = identifier(body,"quote_code")
    duration = number({**body,"minutes":body.get("minutes",5)},"minutes",1,10)
    current = now()
    quote = read_quote(conn,key)
    if quote["status"] == "expired":
        bad("Fare quote has expired","quote_expired",409)
    if quote["status"] != "offered":
        bad("This quote has already been used","quote_used",409)
    available = validate_quote(conn,quote,current)
    deadline = min(current+60*duration,quote["expires_at"])
    hold = "H-" + token_hex(10).upper()
    conn.execute("INSERT INTO ticket_holds VALUES(?,?,?,?,NULL)",(hold,key,current,deadline))
    conn.execute("UPDATE ticket_quotes SET status='held' WHERE quote_code=?",(key,))
    return {
        "hold_code":hold,"quote_code":key,"hold_until":deadline,"remaining_seats":available-quote["seat_count"],
        "edition":quote["edition"],"release_digest":quote["release_digest"],"fare_revision":quote["fare_revision"],
        "state":"held",
    }


def release_hold(conn, body, role=None):
    key = identifier(body,"hold_code")
    row = conn.execute("SELECT * FROM ticket_holds WHERE hold_code=?", (key,)).fetchone()
    if not row:
        bad("Unknown group hold","hold_missing",404)
    if row["freed_at"] is None:
        conn.execute("UPDATE ticket_holds SET freed_at=? WHERE hold_code=?", (now(),key))
        conn.execute("UPDATE ticket_quotes SET status='released' WHERE quote_code=?", (row["quote_code"],))
    return {"hold_code":key,"quote_code":row["quote_code"],"state":"released"}


def quote_status(conn,body,role=None):
    quote = read_quote(conn,identifier(body,"quote_code"))
    hold = conn.execute("SELECT * FROM ticket_holds WHERE quote_code=?",(quote["quote_code"],)).fetchone()
    deadline = hold["hold_until"] if hold else quote["expires_at"]
    if quote["status"] != "released" and deadline <= now():
        quote["status"] = "expired"
    return {**quote,"hold":dict(hold) if hold else None,"deadline":deadline}


def expire_quotes(conn):
    current = now()
    conn.execute(
        "UPDATE ticket_quotes SET status='expired' WHERE status='offered' AND expires_at<=?",
        (current,),
    )
    conn.execute(
        "UPDATE ticket_quotes SET status='expired' WHERE status='held' AND quote_code IN "
        "(SELECT quote_code FROM ticket_holds WHERE hold_until<=? AND freed_at IS NULL)",
        (current,),
    )
