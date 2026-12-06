"""Phrase entry review, language and route scope."""
from domain import editions, phrases
from runtime.errors import BusinessError
from tests.desk import DeskTest


class PhraseTests(DeskTest):
    def setUp(self):
        super().setUp()
        editions.open_edition(self.conn,{"edition":"WORDS","expected_live":"APR-TICKETS"})
        self.request = {"edition":"WORDS","expected_edit":0,"locale":"en","phrase":"party deal",
                        "scope":"CEDAR","target_scope":"bundle","target_code":"COAST-GROUP",
                        "target_revision":1,"evidence":"CALL-ARCHIVE-16"}

    def test_nfkc_and_punctuation_canonicalize(self):
        row = phrases.put_phrase(self.conn,{**self.request,"phrase":"ＰＡＲＴＹ—Deal"})["phrase"]
        self.assertEqual(row["normalization"],"party deal")
        self.assertEqual(row["approved"],0)

    def test_reviewer_cannot_reuse_wrong_call_evidence(self):
        phrases.put_phrase(self.conn,self.request)
        with self.assertRaisesRegex(BusinessError,"Evidence changed"):
            phrases.approve_phrase(self.conn,{**self.request,"expected_edit":1,"evidence":"OTHER-CALL"})
        self.assertFalse(phrases.inspect_phrase(self.conn,self.request)["approved"])

    def test_wrong_origin_scope_refused(self):
        with self.assertRaisesRegex(BusinessError,"outside"):
            phrases.put_phrase(self.conn,{**self.request,"scope":"IVY"})

    def test_wrong_dictionary_language_refused(self):
        with self.assertRaisesRegex(BusinessError,"require the zh"):
            phrases.put_phrase(self.conn,{**self.request,"phrase":"大团票"})

    def test_reserved_direction_marker_refused(self):
        with self.assertRaisesRegex(BusinessError,"direction marker"):
            phrases.put_phrase(self.conn,{**self.request,"phrase":"to harbor"})

    def test_edit_after_approval_reopens_evidence_check(self):
        phrases.put_phrase(self.conn,self.request)
        approved = phrases.approve_phrase(self.conn,{**self.request,"expected_edit":1})
        self.assertEqual(approved["phrase"]["approved"],1)
        changed = phrases.put_phrase(self.conn,{**self.request,"expected_edit":2,"evidence":"CALL-ARCHIVE-18"})
        self.assertEqual(changed["edit_revision"],3)
        self.assertFalse(changed["phrase"]["approved"])

    def test_drop_phrase_only_removes_exact_target(self):
        proposed = phrases.put_phrase(self.conn,self.request)
        result = phrases.remove_phrase(self.conn,{**self.request,"expected_edit":proposed["edit_revision"]})
        self.assertEqual(result["removed"]["normalization"],"party deal")
        with self.assertRaisesRegex(BusinessError,"does not exist"):
            phrases.inspect_phrase(self.conn,self.request)
