CREATE TABLE waitlist_entries (
    entry_code TEXT PRIMARY KEY,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    origin TEXT NOT NULL REFERENCES terminals(terminal_code),
    journey_day TEXT NOT NULL,
    locale TEXT NOT NULL CHECK(locale IN ('en','zh')),
    query_text TEXT NOT NULL,
    passengers INTEGER NOT NULL CHECK(passengers > 0),
    bundle_code TEXT NOT NULL,
    fare_revision INTEGER NOT NULL,
    first_segment TEXT NOT NULL,
    first_revision INTEGER NOT NULL,
    final_segment TEXT,
    final_revision INTEGER,
    final_service_day TEXT,
    edition TEXT NOT NULL REFERENCES fare_editions(edition),
    release_digest TEXT NOT NULL,
    recognized TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('waiting','callback','promoted','settled','dropped')),
    status_note TEXT,
    quote_code TEXT REFERENCES ticket_quotes(quote_code),
    hold_code TEXT REFERENCES ticket_holds(hold_code),
    FOREIGN KEY(bundle_code,fare_revision) REFERENCES fare_revisions(bundle_code,revision),
    FOREIGN KEY(first_segment,first_revision) REFERENCES service_segments(segment_code,segment_revision),
    FOREIGN KEY(final_segment,final_revision) REFERENCES service_segments(segment_code,segment_revision),
    CHECK((final_segment IS NULL) = (final_revision IS NULL)),
    CHECK((final_segment IS NULL) = (final_service_day IS NULL)),
    CHECK((quote_code IS NULL) = (hold_code IS NULL)),
    CHECK((hold_code IS NOT NULL) = (status IN ('promoted','settled')))
) WITHOUT ROWID;

CREATE INDEX waitlist_departure
    ON waitlist_entries(bundle_code, journey_day, first_segment, final_segment, final_service_day, status);
