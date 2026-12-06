"""Capture and review each call-centre phrase before publication."""
from domain.catalogue import read_bundle, terminal
from domain.fields import bad, choice, identifier, number, required, tokens

TARGETS = ("bundle","terminal","exclude","via")
DIRECTION_MARKERS = {"from":"origin","to":"destination","从":"origin","到":"destination"}


def normalize_phrase(display, locale):
    pieces = tokens(display)
    if not 1 <= len(pieces) <= 12:
        bad("A fare phrase must normalize to between one and twelve tokens")
    chinese = any(any("\u3400" <= part <= "\u9fff" for part in token) for token in pieces)
    if pieces[0] in DIRECTION_MARKERS:
        bad("A fare phrase cannot begin with a direction marker","reserved_direction")
    if chinese and locale != "zh":
        bad("Chinese fare phrases require the zh dictionary","locale_mismatch")
    return " ".join(pieces)


def row_key(body):
    edition = identifier(body,"edition")
    locale = choice(body,"locale",("zh","en"))
    display = required(body,"phrase",maximum=90)
    scope_value = body.get("scope")
    scope = "*" if scope_value == "*" else identifier(body,"scope")
    kind = choice(body,"target_scope",TARGETS)
    target = identifier(body,"target_code")
    return edition,locale,normalize_phrase(display,locale),scope,kind,target


def draft(conn, edition, expected):
    row = conn.execute("SELECT * FROM fare_editions WHERE edition=?", (edition,)).fetchone()
    if not row:
        bad("Unknown fare dictionary","edition_missing",404)
    if row["status"] != "draft":
        bad("Published dictionaries are immutable","edition_frozen",409)
    if expected != row["edit_revision"]:
        bad("Dictionary changed while editing","dictionary_edit_race",409)
    return row


def touched(conn, edition):
    conn.execute("UPDATE fare_editions SET edit_revision=edit_revision+1 WHERE edition=?", (edition,))
    return conn.execute("SELECT edit_revision FROM fare_editions WHERE edition=?", (edition,)).fetchone()[0]


def phrase_row(conn, key):
    row = conn.execute(
        "SELECT * FROM fare_phrases WHERE edition=? AND locale=? AND normalization=? AND terminal_scope=? "
        "AND target_scope=? AND target_code=?", key,
    ).fetchone()
    if row is None:
        bad("Fare phrase does not exist in this draft","phrase_missing",404)
    return dict(row)


def check_target(conn, scope, kind, target, revision):
    if scope != "*":
        terminal(conn,scope)
    if kind == "bundle":
        fare = read_bundle(conn,target,revision)
        if fare["sale_state"] != "selling" or fare["head_revision"] != revision:
            bad("A phrase cannot approve a retired or stale fare revision","phrase_target_stale",409)
        if scope not in ("*",fare["source_terminal"]):
            bad("Phrase scope is outside the fare's origin terminal","phrase_scope",409)
    elif revision is not None:
        bad("Only a bundle target can have a revision")
    elif kind == "terminal":
        terminal(conn,target)
    elif (kind,target) not in (("exclude","EXCLUDE"),("via","VIA")):
        bad("Markers must use canonical EXCLUDE and VIA codes")


def put_phrase(conn, body, role=None):
    key = row_key(body)
    edition, _, _, scope, kind, target = key
    draft(conn,edition,number(body,"expected_edit",0,1000000))
    revision = number(body,"target_revision",1,1000000) if kind == "bundle" else body.get("target_revision")
    check_target(conn,scope,kind,target,revision)
    display = required(body,"phrase",maximum=90)
    evidence = required(body,"evidence",minimum=6)
    conn.execute(
        "INSERT INTO fare_phrases VALUES(?,?,?,?,?,?,?,?,?,0) ON CONFLICT(edition,locale,normalization,"
        "terminal_scope,target_scope,target_code) DO UPDATE SET target_revision=excluded.target_revision, "
        "display_text=excluded.display_text,evidence=excluded.evidence,approved=0",
        (*key[:4],display,*key[4:],revision,evidence),
    )
    return {"edit_revision":touched(conn,edition),"phrase":phrase_row(conn,key)}


def approve_phrase(conn, body, role=None):
    key = row_key(body)
    edition = key[0]
    draft(conn,edition,number(body,"expected_edit",0,1000000))
    row = phrase_row(conn,key)
    if required(body,"evidence",minimum=6) != row["evidence"]:
        bad("Evidence changed after review began","evidence_changed",409)
    check_target(conn,row["terminal_scope"],row["target_scope"],row["target_code"],row["target_revision"])
    conn.execute(
        "UPDATE fare_phrases SET approved=1 WHERE edition=? AND locale=? AND normalization=? "
        "AND terminal_scope=? AND target_scope=? AND target_code=?", key,
    )
    return {"edit_revision":touched(conn,edition),"phrase":phrase_row(conn,key)}


def remove_phrase(conn, body, role=None):
    key = row_key(body)
    draft(conn,key[0],number(body,"expected_edit",0,1000000))
    removed = phrase_row(conn,key)
    conn.execute(
        "DELETE FROM fare_phrases WHERE edition=? AND locale=? AND normalization=? "
        "AND terminal_scope=? AND target_scope=? AND target_code=?",key,
    )
    return {"edit_revision":touched(conn,key[0]),"removed":removed}


def phrase_list(conn, edition):
    return [dict(row) for row in conn.execute(
        "SELECT * FROM fare_phrases WHERE edition=? "
        "ORDER BY locale,normalization,terminal_scope,target_scope,target_code",(edition,),
    )]


def inspect_phrase(conn, body, role=None):
    return phrase_row(conn,row_key(body))
