"""HTTP and CLI operations for fare wording, schedules and allotments."""
from domain import catalogue, editions, journeys, phrases, tickets, waitlist

ALL = ("viewer","operator","admin")
TEAM = ("operator","admin")
ADMIN = ("admin",)

OPERATIONS = {
    "browse-catalogue":(catalogue.inspect_catalogue, ALL),
    "register-terminal":(catalogue.create_terminal, ADMIN),
    "revise-bundle":(catalogue.revise_fare, ADMIN),
    "retire-bundle":(catalogue.retire_bundle, ADMIN),
    "change-timetable":(catalogue.change_segment, TEAM),
    "open-dictionary":(editions.open_edition, TEAM),
    "review-dictionary":(editions.inspect_edition, TEAM),
    "dictionary-history":(editions.edition_history, ALL),
    "compare-dictionaries":(editions.edition_diff, TEAM),
    "publish-dictionary":(editions.publish_edition, ADMIN),
    "propose-phrase":(phrases.put_phrase, TEAM),
    "inspect-phrase":(phrases.inspect_phrase, TEAM),
    "drop-phrase":(phrases.remove_phrase, TEAM),
    "approve-phrase":(phrases.approve_phrase, ADMIN),
    "rewrite-journey":(journeys.rewrite, ALL),
    "price-journey":(tickets.make_quote, ALL),
    "get-quote":(tickets.quote_status, TEAM),
    "hold-group-seats":(tickets.place_hold, TEAM),
    "release-group-seats":(tickets.release_hold, TEAM),
    "join-waitlist":(waitlist.join, TEAM),
    "list-waitlist":(waitlist.inspect, TEAM),
    "recommend-waitlist":(waitlist.recommend, TEAM),
    "promote-waitlist":(waitlist.promote, TEAM),
    "restore-waitlist-entry":(waitlist.restore, TEAM),
    "drop-waitlist-entry":(waitlist.drop, TEAM),
}

NO_REPLAY = frozenset({
    "browse-catalogue","review-dictionary","dictionary-history","inspect-phrase","compare-dictionaries",
    "rewrite-journey","price-journey","get-quote","list-waitlist","recommend-waitlist",
})


def worker_once(conn):
    tickets.expire_quotes(conn)
    waitlist.sweep(conn)
