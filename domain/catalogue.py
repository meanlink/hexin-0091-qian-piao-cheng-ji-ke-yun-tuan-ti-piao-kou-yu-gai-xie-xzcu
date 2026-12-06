"""Terminal, timetable and group-fare revision ledger."""
from domain.fields import bad, calendar_day, choice, identifier, in_range, number, required


def terminal(conn, code, day=None):
    row = conn.execute("SELECT * FROM terminals WHERE terminal_code=?", (code,)).fetchone()
    if not row:
        bad(f"Unknown terminal {code}", "unknown_terminal", 404)
    if day and not in_range(row["opening_day"], day, row["closing_day"]):
        bad(f"{code} does not handle passengers on {day}", "terminal_closed", 409)
    return dict(row)


def create_terminal(conn, body, role=None):
    key = identifier(body, "terminal_code")
    name = required(body, "public_name")
    zone = identifier(body, "zone")
    first = calendar_day(body, "opening_day")
    last = calendar_day(body, "closing_day")
    if last <= first:
        bad("Terminal closure must follow opening")
    conn.execute("INSERT INTO terminals VALUES(?,?,?,?,?)", (key,name,zone,first,last))
    return terminal(conn,key)


def read_bundle(conn, code, revision=None):
    row = conn.execute(
        "SELECT b.public_name,b.fare_kind,b.sale_state,b.head_revision,r.* "
        "FROM fare_bundles b JOIN fare_revisions r USING(bundle_code) "
        "WHERE b.bundle_code=? AND r.revision=coalesce(?,b.head_revision)",
        (code,revision),
    ).fetchone()
    if not row:
        bad(f"Unknown bundle revision for {code}", "unknown_bundle", 404)
    return dict(row)


def fare_current(conn, code, revision, day):
    fare = read_bundle(conn,code,revision)
    if fare["sale_state"] != "selling":
        bad(f"{code} is retired", "fare_retired", 409)
    if fare["head_revision"] != revision:
        bad(f"{code} is now revision {fare['head_revision']}", "fare_superseded", 409)
    if not in_range(fare["first_day"], day, fare["last_day"]):
        bad(f"Fare {code} does not operate on {day}", "fare_outside_window", 409)
    for key in ("source_terminal","end_terminal","transfer_terminal"):
        if fare[key]:
            terminal(conn, fare[key], day)
    return fare


def revise_fare(conn, body, role=None):
    key = identifier(body,"bundle_code")
    name = required(body,"public_name")
    kind = choice(body,"fare_kind",("group","school","regular"))
    previous = number(body,"expected_revision",0,1000000)
    first, last = (calendar_day(body,key) for key in ("first_day","last_day"))
    if first >= last:
        bad("Fare date window must contain at least one travel day")
    origin, end = (identifier(body,key) for key in ("source_terminal","end_terminal"))
    via = identifier(body,"transfer_terminal") if body.get("transfer_terminal") is not None else None
    if origin == end or via in (origin,end):
        bad("Fare stops must be distinct","repeating_terminal",409)
    for stop in filter(None,(origin,end,via)):
        active = terminal(conn,stop,first)
        if last > active["closing_day"]:
            bad("Fare window outlasts an included terminal", "terminal_coverage",409)
    smallest = number(body,"smallest_party",1,100)
    largest = number(body,"largest_party",smallest,100)
    capacity = number(body,"party_capacity",largest,1000)
    segments = number(body,"segment_limit",2 if via else 1,2 if via else 1)
    min_connection = number(body,"connection_min",0,0 if not via else 720)
    max_connection = number(body,"connection_max",min_connection,0 if not via else 720)
    fare_cents = number(body,"unit_fare_cents",1,1000000)
    row = conn.execute(
        "SELECT head_revision,fare_kind,sale_state FROM fare_bundles WHERE bundle_code=?", (key,),
    ).fetchone()
    if row is None:
        if previous:
            bad("Bundle creation requires expected revision 0","fare_head",409)
        conn.execute("INSERT INTO fare_bundles VALUES(?,?,'selling',1,?)", (key,kind,name))
    else:
        if row["sale_state"] != "selling":
            bad("A retired bundle cannot be reissued under the same code","fare_retired",409)
        if row["head_revision"] != previous:
            bad("Fare base revision changed","fare_head",409)
        if row["fare_kind"] != kind:
            bad("A bundle code cannot change fare class","fare_kind_change",409)
        conn.execute("UPDATE fare_bundles SET head_revision=?,public_name=? WHERE bundle_code=?",
                     (previous+1,name,key))
    conn.execute(
        "INSERT INTO fare_revisions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (key,previous+1,first,last,origin,end,via,smallest,largest,segments,min_connection,max_connection,
         capacity,fare_cents),
    )
    return read_bundle(conn,key)


def retire_bundle(conn, body, role=None):
    key = identifier(body,"bundle_code")
    expected = number(body,"expected_revision",1,1000000)
    fare = read_bundle(conn,key)
    if expected != fare["head_revision"]:
        bad("Fare changed before retirement","fare_head",409)
    conn.execute("UPDATE fare_bundles SET sale_state='retired' WHERE bundle_code=?", (key,))
    return read_bundle(conn,key)


def change_segment(conn, body, role=None):
    key = identifier(body,"segment_code")
    previous = number(body,"expected_revision",0,1000000)
    first, last = (calendar_day(body,k) for k in ("first_day","last_day"))
    origin,end = (identifier(body,k) for k in ("origin","destination"))
    departure = number(body,"dep_minute",0,1439)
    arrival = number(body,"arr_minute",departure+1,2879)
    running = body.get("running")
    if type(running) is not bool or first >= last or origin == end:
        bad("Segment needs service dates, distinct terminals and explicit running state")
    for key_terminal in (origin,end):
        stop = terminal(conn,key_terminal,first)
        if last > stop["closing_day"]:
            bad("Timetable outlasts terminal calendar","terminal_coverage",409)
    last_rev = conn.execute(
        "SELECT * FROM service_segments WHERE segment_code=? ORDER BY segment_revision DESC LIMIT 1",(key,),
    ).fetchone()
    if previous != (last_rev["segment_revision"] if last_rev else 0):
        bad("Segment base revision changed","segment_head",409)
    if last_rev and (origin,end) != (last_rev["origin"],last_rev["destination"]):
        bad("Use a new segment code for a route change","segment_route_change",409)
    conn.execute("INSERT INTO service_segments VALUES(?,?,?,?,?,?,?,?,?)",
                 (key,previous+1,origin,end,departure,arrival,first,last,int(running)))
    return {"segment_code":key,"revision":previous+1,"running":running}


def inspect_catalogue(conn, body, role=None):
    wants_day = calendar_day(body,"day")
    return {
        "day": wants_day,
        "terminals": [dict(row) for row in conn.execute(
            "SELECT * FROM terminals WHERE opening_day<=? AND closing_day>? ORDER BY terminal_code",
            (wants_day,wants_day),
        )],
        "bundle_heads": [dict(row) for row in conn.execute(
            "SELECT * FROM fare_bundles ORDER BY bundle_code",
        )],
    }
