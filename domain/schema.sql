CREATE TABLE terminals (
    terminal_code TEXT PRIMARY KEY,
    public_name TEXT NOT NULL,
    zone TEXT NOT NULL,
    opening_day TEXT NOT NULL,
    closing_day TEXT NOT NULL,
    CHECK (opening_day < closing_day)
) WITHOUT ROWID;

CREATE TABLE fare_bundles (
    bundle_code TEXT PRIMARY KEY,
    fare_kind TEXT NOT NULL CHECK(fare_kind IN ('group','school','regular')),
    sale_state TEXT NOT NULL CHECK(sale_state IN ('selling','retired')),
    head_revision INTEGER NOT NULL CHECK(head_revision > 0),
    public_name TEXT NOT NULL
) WITHOUT ROWID;

CREATE TABLE fare_revisions (
    bundle_code TEXT NOT NULL REFERENCES fare_bundles(bundle_code),
    revision INTEGER NOT NULL CHECK(revision > 0),
    first_day TEXT NOT NULL,
    last_day TEXT NOT NULL,
    source_terminal TEXT NOT NULL REFERENCES terminals(terminal_code),
    end_terminal TEXT NOT NULL REFERENCES terminals(terminal_code),
    transfer_terminal TEXT REFERENCES terminals(terminal_code),
    smallest_party INTEGER NOT NULL CHECK(smallest_party BETWEEN 1 AND 100),
    largest_party INTEGER NOT NULL CHECK(largest_party BETWEEN 1 AND 100),
    segment_limit INTEGER NOT NULL CHECK(segment_limit BETWEEN 1 AND 100),
    connection_min INTEGER NOT NULL CHECK(connection_min BETWEEN 0 AND 720),
    connection_max INTEGER NOT NULL CHECK(connection_max BETWEEN 0 AND 720),
    party_capacity INTEGER NOT NULL CHECK(party_capacity BETWEEN 1 AND 1000),
    unit_fare_cents INTEGER NOT NULL CHECK(unit_fare_cents > 0),
    PRIMARY KEY(bundle_code, revision),
    CHECK(first_day < last_day),
    CHECK(source_terminal <> end_terminal),
    CHECK(transfer_terminal IS NULL OR transfer_terminal NOT IN (source_terminal,end_terminal)),
    CHECK(smallest_party <= largest_party AND largest_party <= party_capacity),
    CHECK(connection_min <= connection_max)
) WITHOUT ROWID;

CREATE INDEX fare_revisions_active_day
    ON fare_revisions(first_day, last_day, source_terminal, end_terminal);

CREATE TABLE service_segments (
    segment_code TEXT NOT NULL,
    segment_revision INTEGER NOT NULL CHECK(segment_revision > 0),
    origin TEXT NOT NULL REFERENCES terminals(terminal_code),
    destination TEXT NOT NULL REFERENCES terminals(terminal_code),
    dep_minute INTEGER NOT NULL CHECK(dep_minute BETWEEN 0 AND 1439),
    arr_minute INTEGER NOT NULL CHECK(arr_minute BETWEEN 1 AND 2879),
    first_day TEXT NOT NULL,
    last_day TEXT NOT NULL,
    running INTEGER NOT NULL CHECK(running IN (0,1)),
    PRIMARY KEY(segment_code,segment_revision),
    CHECK(origin <> destination AND dep_minute < arr_minute AND first_day < last_day)
) WITHOUT ROWID;

CREATE INDEX segment_latest_revision
    ON service_segments(segment_code,segment_revision DESC);

CREATE INDEX segment_origin_connection
    ON service_segments(origin,destination,dep_minute);
