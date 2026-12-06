"""Enumerate dated service segments, preserving closing dates and transfer evidence."""
from datetime import date, timedelta

from domain.catalogue import terminal
from domain.fields import bad, in_range
from runtime.errors import BusinessError


def next_day(day):
    return (date.fromisoformat(day) + timedelta(days=1)).isoformat()


def service_date(day, elapsed):
    return next_day(day) if elapsed >= 1440 else day


def active_segments(conn, origin, end, day):
    last_heads = conn.execute(
        "SELECT s.* FROM service_segments s WHERE s.origin=? AND s.destination=? "
        "AND s.segment_revision=(SELECT MAX(t.segment_revision) FROM service_segments t "
        "WHERE t.segment_code=s.segment_code) AND s.running=1 ORDER BY s.dep_minute,s.segment_code",
        (origin,end),
    )
    options = []
    for row in last_heads:
        if not in_range(row["first_day"],day,row["last_day"]):
            continue
        try:
            terminal(conn,origin,day)
            terminal(conn,end,service_date(day,row["arr_minute"]))
        except BusinessError:
            continue
        options.append(dict(row))
    return options


def describe_leg(segment, day, offset):
    return {
        "segment_code":segment["segment_code"],
        "segment_revision":segment["segment_revision"],
        "service_day":day,
        "origin":segment["origin"],
        "destination":segment["destination"],
        "depart":segment["dep_minute"] + offset,
        "arrive":segment["arr_minute"] + offset,
    }


def options(conn, fare, day):
    origin,end,via = (fare[key] for key in ("source_terminal","end_terminal","transfer_terminal"))
    if not via:
        return [{"first":describe_leg(s,day,0),"second":None,"wait_minutes":None} for s in
                active_segments(conn,origin,end,day)]
    starts = active_segments(conn,origin,via,day)
    departures = [(segment,departure_day,offset)
                  for departure_day,offset in ((day,0),(next_day(day),1440))
                  for segment in active_segments(conn,via,end,departure_day)]
    made = []
    for first in starts:
        for second,departure_day,offset in departures:
            wait = second["dep_minute"]+offset-first["arr_minute"]
            if fare["connection_min"]<=wait<=fare["connection_max"]:
                made.append({
                    "first":describe_leg(first,day,0),
                    "second":describe_leg(second,departure_day,offset),
                    "wait_minutes":wait,
                })
    return made


def matches_option(option, quote):
    first,second = option["first"],option["second"]
    if (first["segment_code"],first["segment_revision"])!=(quote["first_segment"],quote["first_revision"]):
        return False
    return (
        (second["segment_code"],second["segment_revision"],second["service_day"]) if second else (None,None,None)
    ) == (quote["final_segment"],quote["final_revision"],quote["final_service_day"])


def qualify(conn, fare, day, depart_after):
    schedules = [candidate for candidate in options(conn,fare,day) if candidate["first"]["depart"] >= depart_after]
    return sorted(
        schedules,
        key=lambda route: (
            (route["second"] or route["first"])["arrive"], route["wait_minutes"] or 0,
            route["first"]["segment_code"], (route["second"] or route["first"])["segment_code"],
        ),
    )


def guard_quote(conn, fare, quote):
    if not any(matches_option(option,quote) for option in options(conn,fare,quote["journey_day"])):
        bad("A reserved bus connection changed after quoting","timetable_changed",409)
