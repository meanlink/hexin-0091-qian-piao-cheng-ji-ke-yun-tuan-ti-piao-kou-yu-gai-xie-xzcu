"""Review and promote a complete fare dictionary under optimistic release control."""
from collections import Counter, defaultdict
from hashlib import sha256
import json

from domain.fields import bad, identifier, number, required
from domain.phrases import check_target, phrase_list
from runtime.errors import BusinessError


def edition_row(conn, key):
    row = conn.execute("SELECT * FROM fare_editions WHERE edition=?", (key,)).fetchone()
    if not row:
        bad(f"Unknown dictionary {key}","edition_missing",404)
    return dict(row)


def live(conn):
    row = conn.execute("SELECT * FROM fare_editions WHERE status='live'").fetchone()
    if not row:
        bad("Dictionary release is pending","edition_pending",503)
    return dict(row)


def live_id(conn):
    row = conn.execute("SELECT edition FROM fare_editions WHERE status='live'").fetchone()
    return row[0] if row else None


def expected_head(body):
    return identifier(body,"expected_live") if body.get("expected_live") is not None else None


def fresh(conn, expected):
    actual = live_id(conn)
    if actual != expected:
        bad(f"Dictionary head changed to {actual or 'unpublished'}","dictionary_head",409)


def open_edition(conn, body, role=None):
    key = identifier(body,"edition")
    parent = expected_head(body)
    fresh(conn,parent)
    conn.execute("INSERT INTO fare_editions(edition,parent_edition,status) VALUES(?,?,'draft')",(key,parent))
    if parent:
        conn.execute(
            "INSERT INTO fare_phrases "
            "SELECT ?,locale,normalization,terminal_scope,display_text,target_scope,target_code,target_revision,"
            "evidence,approved FROM fare_phrases WHERE edition=?", (key,parent),
        )
    return edition_row(conn,key)


def policy_errors(conn, phrases):
    by_scope = defaultdict(set)
    locale_targets = defaultdict(set)
    exceptions = []
    for phrase in phrases:
        locale, scope, norm, kind, target = (
            phrase[k] for k in ("locale","terminal_scope","normalization","target_scope","target_code")
        )
        by_scope[locale,scope,norm].add((kind,target))
        if scope == "*":
            locale_targets[locale].add(kind)
        if not phrase["approved"]:
            exceptions.append({"rule":"needs_review","locale":locale,"phrase":norm,"scope":scope})
        try:
            check_target(conn,scope,kind,target,phrase["target_revision"])
        except BusinessError as error:
            exceptions.append({"rule":error.code,"locale":locale,"phrase":norm,"scope":scope})
    for (locale,scope,norm), targets in by_scope.items():
        global_targets = by_scope.get((locale,"*",norm),set())
        global_markers = global_targets & {("via","VIA"),("exclude","EXCLUDE")}
        if len(targets) > 1 or (scope != "*" and global_markers and global_markers != targets):
            exceptions.append({"rule":"ambiguous_phrase","locale":locale,"phrase":norm,"scope":scope})
    for locale in sorted({row["locale"] for row in phrases}):
        missing = sorted({"terminal","exclude","via"} - locale_targets[locale])
        if missing:
            exceptions.append({"rule":"locale_scaffolding","locale":locale,"missing":missing})
    if "bundle" not in {row["target_scope"] for row in phrases}:
        exceptions.append({"rule":"no_fare_phrases"})
    return exceptions


def manifest(conn, key):
    current = edition_row(conn,key)
    rows = phrase_list(conn,key)
    stamp = {"edition":key,"parent":current["parent_edition"],"edit_revision":current["edit_revision"],
             "phrases":rows}
    checksum = sha256(json.dumps(stamp,ensure_ascii=False,separators=(",",":"),sort_keys=True).encode()).hexdigest()
    issues = policy_errors(conn,rows)
    by_kind = Counter(phrase["target_scope"] for phrase in rows)
    return {
        "edition":current,
        "digest":checksum,
        "releasable": not issues,
        "issues":issues,
        "phrase_counts":dict(by_kind),
    }


def inspect_edition(conn, body, role=None):
    return manifest(conn,identifier(body,"edition"))


def publish_edition(conn, body, role=None):
    key = identifier(body,"edition")
    parent = expected_head(body)
    expected_edit = number(body,"expected_edit",0,1000000)
    expected_digest = required(body,"expected_digest",minimum=64,maximum=64)
    note = required(body,"publish_note",minimum=8)
    fresh(conn,parent)
    proof = manifest(conn,key)
    candidate = proof["edition"]
    if candidate["status"] != "draft" or candidate["parent_edition"] != parent:
        bad("The draft is not based on this live edition","dictionary_base",409)
    if candidate["edit_revision"] != expected_edit or proof["digest"] != expected_digest:
        bad("Dictionary proof was superseded","dictionary_proof_changed",409)
    if not proof["releasable"]:
        rules = sorted({item["rule"] for item in proof["issues"]})
        bad("Publication blocked by " + ", ".join(rules),"dictionary_blocked",409)
    if parent:
        conn.execute("UPDATE fare_editions SET status='archived' WHERE edition=?", (parent,))
    conn.execute(
        "UPDATE fare_editions SET status='live',published_digest=?,publish_note=? WHERE edition=?",
        (proof["digest"],note,key),
    )
    return {"edition":edition_row(conn,key),"phrase_counts":proof["phrase_counts"]}


def edition_history(conn, body, role=None):
    return {"live":live_id(conn),"editions":[dict(row) for row in conn.execute(
        "SELECT edition,parent_edition,status,edit_revision,published_digest FROM fare_editions ORDER BY edition"
    )]}


def edition_diff(conn, body, role=None):
    left = identifier(body,"before")
    right = identifier(body,"after")
    edition_row(conn,left)
    edition_row(conn,right)
    def by_key(edition):
        return {
            (row["locale"],row["normalization"],row["terminal_scope"],row["target_scope"],row["target_code"]): row
            for row in phrase_list(conn,edition)
        }

    old, new = by_key(left),by_key(right)
    comparable = ("display_text","target_revision","evidence","approved")
    changed = []
    for key in sorted(old.keys() & new.keys()):
        edits = {field:{"before":old[key][field],"after":new[key][field]}
                 for field in comparable if old[key][field] != new[key][field]}
        if edits:
            changed.append({"phrase_key":key,"changes":edits})
    return {
        "before":left,
        "after":right,
        "added":[new[key] for key in sorted(new.keys()-old.keys())],
        "removed":[old[key] for key in sorted(old.keys()-new.keys())],
        "changed":changed,
    }
