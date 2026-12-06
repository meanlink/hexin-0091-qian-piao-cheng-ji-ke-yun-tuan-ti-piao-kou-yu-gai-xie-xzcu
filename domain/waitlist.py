"""Queue full departures and promote whole waiting groups as seats free up."""
from datetime import date, datetime, time as clock_time
import json
from secrets import token_hex

from domain.catalogue import fare_current, read_bundle
from domain.connections import guard_quote, qualify
from domain.editions import live
from domain.fields import bad, calendar_day, identifier, number
from domain.journeys import rewrite
from domain.tickets import SERVICE_ZONE, allotment_used, now
from runtime.errors import BusinessError

POLICY = "整团数最多优先，其次留下的乘客最少；同一团一起补位或一起等待"
SIGNATURE = ("bundle_code", "journey_day", "first_segment", "final_segment", "final_service_day")


def departure(body):
    chosen = {
        "bundle_code": identifier(body, "bundle_code"),
        "journey_day": calendar_day(body, "journey_day"),
        "first_segment": identifier(body, "first_segment"),
        "final_segment": identifier(body, "final_segment") if body.get("final_segment") is not None else None,
        "final_service_day": (
            calendar_day(body, "final_service_day") if body.get("final_service_day") is not None else None
        ),
    }
    if (chosen["final_segment"] is None) != (chosen["final_service_day"] is None):
        bad("final_segment and final_service_day must appear together")
    return chosen


def entry_codes(body):
    codes = body.get("entries")
    if not isinstance(codes, list) or not 1 <= len(codes) <= 50:
        bad("entries must be a list of 1 to 50 waitlist entry codes")
    seen = []
    for code in codes:
        seen.append(identifier({"entry_code": code}, "entry_code"))
    return list(dict.fromkeys(seen))


def entry_dict(row):
    return {**dict(row), "recognized": json.loads(row["recognized"])}


def read_entry(conn, code):
    row = conn.execute("SELECT * FROM waitlist_entries WHERE entry_code=?", (code,)).fetchone()
    if row is None:
        bad(f"Unknown waitlist entry {code}", "waitlist_missing", 404)
    return row


def queue(conn, chosen, *statuses):
    rows = conn.execute(
        "SELECT * FROM waitlist_entries WHERE bundle_code=? AND journey_day=? AND first_segment=? "
        "AND final_segment IS ? AND final_service_day IS ? "
        + ("AND status IN (%s) " % ",".join("?" * len(statuses)) if statuses else "")
        + "ORDER BY created_at, entry_code",
        (
            chosen["bundle_code"], chosen["journey_day"], chosen["first_segment"],
            chosen["final_segment"], chosen["final_service_day"], *statuses,
        ),
    ).fetchall()
    return rows


def bookable_fare(conn, chosen):
    head = read_bundle(conn, chosen["bundle_code"])["head_revision"]
    return fare_current(conn, chosen["bundle_code"], head, chosen["journey_day"])


def free_seats(conn, fare, chosen, current):
    used = allotment_used(conn, chosen, current)
    return max(0, fare["party_capacity"] - used)


def pack(entries, free, primary):
    """Pick entry indexes optimizing (groups, passengers, earliest) or (passengers, groups, earliest)."""
    def value(index):
        weight = entries[index]["passengers"]
        return (1, weight, -index) if primary == "groups" else (weight, 1, -index)

    zero = (0, 0, 0)
    dp = [[zero] * (free + 1) for _ in range(len(entries) + 1)]
    for i in range(1, len(entries) + 1):
        weight, gain = entries[i - 1]["passengers"], value(i - 1)
        for capacity in range(free + 1):
            best = dp[i - 1][capacity]
            if capacity >= weight:
                base = dp[i - 1][capacity - weight]
                candidate = (base[0] + gain[0], base[1] + gain[1], base[2] + gain[2])
                if candidate > best:
                    best = candidate
            dp[i][capacity] = best
    chosen, capacity = [], free
    for i in range(len(entries), 0, -1):
        if dp[i][capacity] != dp[i - 1][capacity]:
            chosen.append(i - 1)
            capacity -= entries[i - 1]["passengers"]
    chosen.reverse()
    return chosen


def refresh_recognition(conn, chosen=None):
    """Re-recognize stored calls when the live dictionary moved; park changed fares for a callback."""
    edition = live(conn)
    clause = "status='waiting' AND edition<>?"
    params = [edition["edition"]]
    if chosen is not None:
        clause += " AND bundle_code=? AND journey_day=? AND first_segment=? AND final_segment IS ? AND final_service_day IS ?"
        params += [chosen[key] for key in SIGNATURE]
    rows = conn.execute(f"SELECT * FROM waitlist_entries WHERE {clause}", params).fetchall()
    current = now()
    for row in rows:
        lookup = rewrite(conn, {
            "day": row["journey_day"], "origin": row["origin"], "locale": row["locale"],
            "passengers": row["passengers"], "query": row["query_text"],
        })
        recognized = sorted(lookup["intent"]["included"]) if lookup["state"] == "qualified" else None
        if recognized is None:
            status, note = "callback", "recognition_lost"
        elif recognized != json.loads(row["recognized"]):
            status, note = "callback", "recognition_changed"
        else:
            status, note = None, None
        if status:
            conn.execute(
                "UPDATE waitlist_entries SET status=?, status_note=?, edition=?, release_digest=?, updated_at=? "
                "WHERE entry_code=?",
                (status, note, edition["edition"], edition["published_digest"], current, row["entry_code"]),
            )
        else:
            conn.execute(
                "UPDATE waitlist_entries SET edition=?, release_digest=?, updated_at=? WHERE entry_code=?",
                (edition["edition"], edition["published_digest"], current, row["entry_code"]),
            )


def join(conn, body, role=None):
    lookup = rewrite(conn, body)
    if lookup["state"] != "qualified":
        return lookup
    fare = next((c for c in lookup["candidates"] if c["bundle_code"] == body.get("bundle_code")), None)
    if fare is None:
        bad("The call did not recognize this fare for the party", "bundle_not_recognized", 409)
    first = identifier(body, "first_segment")
    final = identifier(body, "final_segment") if body.get("final_segment") is not None else None
    after = number({**body, "depart_after": body.get("depart_after", 0)}, "depart_after", 0, 1439)
    day = lookup["day"]
    wall = datetime.now(SERVICE_ZONE)
    if date.fromisoformat(day) < wall.date():
        return {**lookup, "state": "historical_lookup"}
    if date.fromisoformat(day) == wall.date():
        after = max(after, wall.hour * 60 + wall.minute + 1)
    option = next(
        (o for o in qualify(conn, fare, day, after)
         if o["first"]["segment_code"] == first
         and (o["second"]["segment_code"] if o["second"] else None) == final),
        None,
    )
    if option is None:
        bad("This departure is not bookable for the recognized fare", "no_valid_timetable", 409)
    chosen = {
        "bundle_code": fare["bundle_code"], "journey_day": day, "first_segment": first,
        "final_segment": final, "final_service_day": option["second"]["service_day"] if option["second"] else None,
    }
    current = now()
    available = free_seats(conn, fare, chosen, current)
    stamp = {
        "edition": lookup["edition"], "release_digest": lookup["release_digest"],
        "departure": chosen, "free_seats": available,
    }
    if available >= lookup["passengers"]:
        return {**stamp, "state": "bookable_now"}
    code = "W-" + token_hex(10).upper()
    recognized = sorted(lookup["intent"]["included"])
    conn.execute(
        "INSERT INTO waitlist_entries(entry_code,created_at,updated_at,origin,journey_day,locale,query_text,"
        "passengers,bundle_code,fare_revision,first_segment,first_revision,final_segment,final_revision,"
        "final_service_day,edition,release_digest,recognized,status,status_note,quote_code,hold_code) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'waiting',NULL,NULL,NULL)",
        (
            code, current, current, lookup["origin"], day, body.get("locale"), body.get("query").strip(),
            lookup["passengers"], fare["bundle_code"], fare["revision"], first, option["first"]["segment_revision"],
            final, option["second"]["segment_revision"] if option["second"] else None, chosen["final_service_day"],
            lookup["edition"], lookup["release_digest"], json.dumps(recognized, ensure_ascii=False),
        ),
    )
    waiting = queue(conn, chosen, "waiting")
    return {
        **stamp, "state": "waiting", "entry": entry_dict(read_entry(conn, code)),
        "waiting_count": len(waiting),
    }


def inspect(conn, body, role=None):
    chosen = departure(body)
    head = read_bundle(conn, chosen["bundle_code"])["head_revision"]
    try:
        fare = fare_current(conn, chosen["bundle_code"], head, chosen["journey_day"])
        capacity, available = fare["party_capacity"], free_seats(conn, fare, chosen, now())
    except BusinessError:
        capacity, available = None, None
    return {
        "state": "listed", "departure": chosen, "party_capacity": capacity, "free_seats": available,
        "entries": [entry_dict(row) for row in queue(conn, chosen)],
    }


def recommend(conn, body, role=None):
    chosen = departure(body)
    refresh_recognition(conn, chosen)
    try:
        fare = bookable_fare(conn, chosen)
    except BusinessError as error:
        return {"state": "not_bookable", "reason": error.code, "departure": chosen, "selection": None}
    available = free_seats(conn, fare, chosen, now())
    waiting = queue(conn, chosen, "waiting")
    parked = [entry_dict(row) for row in queue(conn, chosen, "callback")]
    groups_first = pack(waiting, available, "groups")
    passengers_first = pack(waiting, available, "passengers")
    picked = set(groups_first)
    boarded = sum(waiting[i]["passengers"] for i in groups_first)
    alternative = sum(waiting[i]["passengers"] for i in passengers_first)
    tradeoff = None
    if alternative > boarded:
        tradeoff = {
            "chosen": {"groups": len(groups_first), "passengers": boarded},
            "alternative": {"groups": len(passengers_first), "passengers": alternative},
            "note": (
                f"整团优先：接 {len(groups_first)} 团共 {boarded} 人；若少留乘客可接 "
                f"{len(passengers_first)} 团共 {alternative} 人。两头顾不及时按整团数最多推荐。"
            ),
        }
    return {
        "state": "recommended", "departure": chosen, "party_capacity": fare["party_capacity"],
        "free_seats": available, "policy": POLICY,
        "selection": {
            "groups": len(groups_first), "passengers": boarded,
            "entries": [entry_dict(waiting[i]) for i in groups_first],
        },
        "left_waiting": [entry_dict(waiting[i]) for i in range(len(waiting)) if i not in picked],
        "pending_callback": parked, "tradeoff": tradeoff,
    }


def departure_timestamp(conn, row):
    segment = conn.execute(
        "SELECT dep_minute FROM service_segments WHERE segment_code=? AND segment_revision=?",
        (row["first_segment"], row["first_revision"]),
    ).fetchone()
    day = date.fromisoformat(row["journey_day"])
    return int(datetime.combine(day, clock_time(), SERVICE_ZONE).timestamp()) + segment["dep_minute"] * 60


def place_entry_hold(conn, row, fare, edition, current, minutes):
    deadline = min(current + 60 * minutes, departure_timestamp(conn, row))
    if deadline <= current:
        return None
    quote = "Q-" + token_hex(10).upper()
    hold = "H-" + token_hex(10).upper()
    conn.execute(
        "INSERT INTO ticket_quotes(quote_code,edition,release_digest,bundle_code,fare_revision,journey_day,"
        "seat_count,price_cents,first_segment,first_revision,final_segment,final_revision,final_service_day,"
        "expires_at,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'held')",
        (
            quote, edition["edition"], edition["published_digest"], row["bundle_code"], fare["revision"],
            row["journey_day"], row["passengers"], row["passengers"] * fare["unit_fare_cents"],
            row["first_segment"], row["first_revision"], row["final_segment"], row["final_revision"],
            row["final_service_day"], deadline,
        ),
    )
    conn.execute("INSERT INTO ticket_holds VALUES(?,?,?,?,NULL)", (hold, quote, current, deadline))
    conn.execute(
        "UPDATE waitlist_entries SET status='promoted', status_note=NULL, quote_code=?, hold_code=?, updated_at=? "
        "WHERE entry_code=?",
        (quote, hold, current, row["entry_code"]),
    )
    return {"quote_code": quote, "hold_code": hold, "hold_until": deadline}


def promote(conn, body, role=None):
    chosen = departure(body)
    codes = entry_codes(body)
    minutes = number({**body, "minutes": body.get("minutes", 30)}, "minutes", 1, 120)
    refresh_recognition(conn, chosen)
    fare = bookable_fare(conn, chosen)
    edition = live(conn)
    current = now()
    available = free_seats(conn, fare, chosen, current)
    rows = {row["entry_code"]: row for row in queue(conn, chosen)}
    ordered = sorted(
        (rows[code] for code in codes if code in rows),
        key=lambda row: (row["created_at"], row["entry_code"]),
    )
    missing = [code for code in codes if code not in rows]
    if missing:
        bad(f"Unknown waitlist entry on this departure: {', '.join(missing)}", "waitlist_missing", 404)
    promoted, skipped, already = [], [], []
    for row in ordered:
        if row["status"] == "promoted":
            already.append({"entry_code": row["entry_code"], "hold_code": row["hold_code"],
                            "quote_code": row["quote_code"], "passengers": row["passengers"]})
            continue
        if row["status"] != "waiting":
            skipped.append({"entry_code": row["entry_code"], "reason": row["status"]})
            continue
        if row["passengers"] > available:
            skipped.append({"entry_code": row["entry_code"], "reason": "insufficient_free_seats"})
            continue
        try:
            guard_quote(conn, fare, dict(row))
        except BusinessError:
            skipped.append({"entry_code": row["entry_code"], "reason": "timetable_changed"})
            continue
        claim = place_entry_hold(conn, row, fare, edition, current, minutes)
        if claim is None:
            skipped.append({"entry_code": row["entry_code"], "reason": "departure_passed"})
            continue
        available -= row["passengers"]
        promoted.append({"entry_code": row["entry_code"], "passengers": row["passengers"], **claim})
    return {
        "state": "promoted" if promoted else "unchanged", "departure": chosen,
        "promoted": promoted, "already_promoted": already, "skipped": skipped,
        "free_seats_remaining": available,
    }


def restore(conn, body, role=None):
    row = read_entry(conn, identifier(body, "entry_code"))
    if row["status"] == "waiting":
        return {"state": "waiting", "entry": entry_dict(row)}
    if row["status"] != "callback":
        bad("Only an entry parked for a callback can rejoin the queue", "not_awaiting_callback", 409)
    lookup = rewrite(conn, {
        "day": row["journey_day"], "origin": row["origin"], "locale": row["locale"],
        "passengers": row["passengers"], "query": row["query_text"],
    })
    candidates = {c["bundle_code"] for c in lookup.get("candidates", [])}
    if lookup["state"] != "qualified" or row["bundle_code"] not in candidates:
        bad("The original call still does not recognize this fare", "recognition_changed", 409)
    edition = live(conn)
    recognized = sorted(lookup["intent"]["included"])
    conn.execute(
        "UPDATE waitlist_entries SET status='waiting', status_note='callback_confirmed', recognized=?, "
        "edition=?, release_digest=?, updated_at=? WHERE entry_code=?",
        (json.dumps(recognized, ensure_ascii=False), edition["edition"], edition["published_digest"],
         now(), row["entry_code"]),
    )
    return {"state": "waiting", "entry": entry_dict(read_entry(conn, row["entry_code"]))}


def drop(conn, body, role=None):
    row = read_entry(conn, identifier(body, "entry_code"))
    if row["status"] in ("promoted", "settled"):
        bad("A promoted entry must be released through its hold", "waitlist_promoted", 409)
    if row["status"] != "dropped":
        conn.execute(
            "UPDATE waitlist_entries SET status='dropped', status_note=?, updated_at=? WHERE entry_code=?",
            ("dropped_by_operator", now(), row["entry_code"]),
        )
    return {"state": "dropped", "entry": entry_dict(read_entry(conn, row["entry_code"]))}


def sweep(conn):
    """Return expired promotion holds to the queue and settle released ones."""
    current = now()
    rows = conn.execute(
        "SELECT w.entry_code, h.freed_at, h.hold_until FROM waitlist_entries w "
        "JOIN ticket_holds h ON h.hold_code = w.hold_code WHERE w.status='promoted'",
    ).fetchall()
    for row in rows:
        if row["freed_at"] is not None:
            conn.execute(
                "UPDATE waitlist_entries SET status='settled', status_note='hold_released', updated_at=? "
                "WHERE entry_code=?",
                (current, row["entry_code"]),
            )
        elif row["hold_until"] <= current:
            conn.execute(
                "UPDATE waitlist_entries SET status='waiting', status_note='hold_expired', quote_code=NULL, "
                "hold_code=NULL, updated_at=? WHERE entry_code=?",
                (current, row["entry_code"]),
            )
    refresh_recognition(conn)
