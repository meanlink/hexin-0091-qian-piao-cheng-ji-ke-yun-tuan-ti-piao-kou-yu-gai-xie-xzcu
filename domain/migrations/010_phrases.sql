CREATE TABLE fare_editions (
    edition TEXT PRIMARY KEY,
    parent_edition TEXT REFERENCES fare_editions(edition),
    status TEXT NOT NULL CHECK(status IN ('draft','live','archived')),
    edit_revision INTEGER NOT NULL DEFAULT 0 CHECK(edit_revision>=0),
    published_digest TEXT,
    publish_note TEXT,
    CHECK((status='draft') = (published_digest IS NULL)),
    CHECK((published_digest IS NULL)=(publish_note IS NULL))
) WITHOUT ROWID;

CREATE UNIQUE INDEX fare_editions_only_one_live ON fare_editions(status)
    WHERE status='live';

CREATE TABLE fare_phrases (
    edition TEXT NOT NULL REFERENCES fare_editions(edition),
    locale TEXT NOT NULL CHECK(locale IN ('en','zh')),
    normalization TEXT NOT NULL,
    terminal_scope TEXT NOT NULL,
    display_text TEXT NOT NULL,
    target_scope TEXT NOT NULL CHECK(target_scope IN ('bundle','terminal','exclude','via')),
    target_code TEXT NOT NULL,
    target_revision INTEGER,
    evidence TEXT NOT NULL,
    approved INTEGER NOT NULL CHECK(approved IN (0,1)),
    PRIMARY KEY(edition,locale,normalization,terminal_scope,target_scope,target_code),
    CHECK((target_scope='bundle') = (target_revision IS NOT NULL))
) WITHOUT ROWID;

CREATE INDEX fare_phrases_lookup
    ON fare_phrases(edition, locale, terminal_scope, approved);
