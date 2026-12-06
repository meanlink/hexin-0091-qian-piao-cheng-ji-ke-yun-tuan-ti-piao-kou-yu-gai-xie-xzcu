"""Rewrite dated passenger-language requests against the current signed dictionary."""
from dataclasses import asdict, dataclass

from domain.catalogue import fare_current, terminal
from domain.editions import live
from domain.fields import bad, calendar_day, choice, identifier, number, required, tokens
from domain.phrases import DIRECTION_MARKERS
from runtime.errors import BusinessError

QUALIFIERS = {"exclude","via","origin","destination"}


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    display: str
    kind: str
    key: str
    revision: int | None


def dictionary(conn, edition, locale, origin):
    entries = {}
    rows = conn.execute(
        "SELECT * FROM fare_phrases WHERE edition=? AND locale=? AND approved=1 "
        "AND terminal_scope IN ('*',?) ORDER BY terminal_scope='*' DESC",
        (edition,locale,origin),
    ).fetchall()
    for row in rows:
        entries[tuple(row["normalization"].split())] = row
    return entries


def match(words, entries):
    if not entries:
        return []
    bound = max(map(len,entries))
    seen = []
    index = 0
    while index < len(words):
        for length in range(min(bound,len(words)-index),0,-1):
            target = entries.get(tuple(words[index:index+length]))
            if target is not None:
                seen.append(Span(index,index+length,target["display_text"],target["target_scope"],
                                 target["target_code"],target["target_revision"]))
                index += length
                break
        else:
            marker = DIRECTION_MARKERS.get(words[index])
            if marker:
                seen.append(Span(index,index+1,words[index],marker,"",None))
            index += 1
    return seen


def classify(spans, origin, words):
    included, excluded, destinations, transfers = {},set(),set(),set()
    apply = None
    consumed = []
    for span in spans:
        if span.kind in QUALIFIERS:
            if apply:
                return None,"unresolved_qualifier"
            apply = span
            continue
        qualifier = apply.kind if apply else None
        if apply and any(word not in {"the","an","a"} for word in words[apply.end:span.start]):
            return None,"unresolved_qualifier"
        if qualifier == "exclude" and span.kind == "bundle":
            excluded.add(span.key)
        elif qualifier == "via" and span.kind == "terminal":
            transfers.add(span.key)
        elif qualifier == "origin" and span.kind == "terminal":
            if span.key != origin:
                return None,"origin_scope_mismatch"
        elif qualifier == "destination" and span.kind == "terminal":
            destinations.add(span.key)
        elif apply:
            return None,"qualifier_target_mismatch"
        elif span.kind == "terminal" and span.key != origin:
            destinations.add(span.key)
        elif span.kind == "bundle":
            included[span.key] = span.revision
        consumed.append(span.display)
        apply = None
    if apply:
        return None,"unresolved_qualifier"
    if len(destinations)>1 or len(transfers)>1:
        return None,"multiple_journey_terminals"
    if origin in transfers or origin in destinations or transfers.intersection(destinations):
        return None,"repeating_terminal"
    return {
        "included":included,
        "excluded":sorted(excluded),
        "destination":next(iter(destinations),None),
        "transfer":next(iter(transfers),None),
        "recognized":consumed,
    },None


def select_fares(conn, intent, origin, day, passengers):
    available = []
    omitted = []
    for code,revision in sorted(intent["included"].items()):
        if code in intent["excluded"]:
            omitted.append({"bundle_code":code,"reason":"explicit_exclusion"})
            continue
        try:
            fare = fare_current(conn,code,revision,day)
        except BusinessError as error:
            omitted.append({"bundle_code":code,"reason":error.code})
            continue
        if fare["source_terminal"] != origin:
            reason = "wrong_origin"
        elif intent["destination"] and fare["end_terminal"] != intent["destination"]:
            reason = "wrong_destination"
        elif intent["transfer"] and fare["transfer_terminal"] != intent["transfer"]:
            reason = "wrong_transfer"
        elif not fare["smallest_party"] <= passengers <= fare["largest_party"]:
            reason = "party_size"
        else:
            available.append(fare)
            continue
        omitted.append({"bundle_code":code,"reason":reason})
    return available,omitted


def rewrite(conn, body, role=None):
    day = calendar_day(body,"day")
    locale = choice(body,"locale",("en","zh"))
    origin = identifier(body,"origin")
    passengers = number(body,"passengers",1,100)
    query = required(body,"query",maximum=250)
    edition = live(conn)
    stamp = {
        "edition":edition["edition"],
        "release_digest":edition["published_digest"],
        "origin":origin,"day":day,"passengers":passengers,
    }
    expected = body.get("expected_dictionary")
    if expected is not None and identifier(body,"expected_dictionary") != edition["edition"]:
        return {**stamp,"state":"refresh_dictionary","reason":"requested_dictionary_is_stale","candidates":[]}
    start = terminal(conn,origin,day)
    words = tokens(query)
    hits = match(words,dictionary(conn,edition["edition"],locale,origin))
    intent,reason = classify(hits,origin,words)
    trace = [asdict(span) for span in hits]
    if reason:
        return {**stamp,"state":"clarification","reason":reason,"candidates":[],"trace":trace}
    fares,omitted = select_fares(conn,intent,origin,day,passengers)
    return {
        **stamp,
        "state":"qualified" if fares else "clarification",
        "reason":None if fares else ("fare_unavailable" if omitted else "unrecognized_fare_phrase"),
        "origin_zone":start["zone"],"intent":intent,"candidates":fares,"excluded_fares":omitted,"trace":trace,
    }
