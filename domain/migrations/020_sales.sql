CREATE TABLE ticket_quotes (
    quote_code TEXT PRIMARY KEY,
    edition TEXT NOT NULL REFERENCES fare_editions(edition),
    release_digest TEXT NOT NULL,
    bundle_code TEXT NOT NULL,
    fare_revision INTEGER NOT NULL,
    journey_day TEXT NOT NULL,
    seat_count INTEGER NOT NULL CHECK(seat_count > 0),
    price_cents INTEGER NOT NULL CHECK(price_cents > 0),
    first_segment TEXT NOT NULL,
    first_revision INTEGER NOT NULL,
    final_segment TEXT,
    final_revision INTEGER,
    final_service_day TEXT,
    expires_at INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('offered','held','released','expired')),
    FOREIGN KEY(bundle_code,fare_revision) REFERENCES fare_revisions(bundle_code,revision),
    FOREIGN KEY(first_segment,first_revision) REFERENCES service_segments(segment_code,segment_revision),
    FOREIGN KEY(final_segment,final_revision) REFERENCES service_segments(segment_code,segment_revision),
    CHECK((final_segment IS NULL) = (final_revision IS NULL)),
    CHECK((final_segment IS NULL) = (final_service_day IS NULL))
) WITHOUT ROWID;

CREATE TABLE ticket_holds (
    hold_code TEXT PRIMARY KEY,
    quote_code TEXT NOT NULL UNIQUE REFERENCES ticket_quotes(quote_code),
    reserved_at INTEGER NOT NULL,
    hold_until INTEGER NOT NULL,
    freed_at INTEGER,
    CHECK(reserved_at<hold_until)
) WITHOUT ROWID;

CREATE INDEX ticket_hold_timing ON ticket_holds(hold_until,freed_at);
CREATE INDEX ticket_quote_capacity
    ON ticket_quotes(bundle_code, journey_day, first_segment, final_segment);
