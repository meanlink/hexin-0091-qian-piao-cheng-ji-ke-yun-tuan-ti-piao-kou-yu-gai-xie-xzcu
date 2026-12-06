"""Dictionary publish proof and cross-role release invariants."""
from domain import editions, phrases, seed
from runtime.errors import BusinessError
from tests.desk import DeskTest


class EditionTests(DeskTest):
    def open(self, key="NEW"):
        return editions.open_edition(self.conn,{"edition":key,"expected_live":"APR-TICKETS"})

    def phrase(self, **changes):
        return {"edition":"NEW","expected_edit":0,"locale":"en","phrase":"group saver","scope":"*",
                "target_scope":"bundle","target_code":"SCHOOL-HARBOR","target_revision":1,
                "evidence":"CALL-BOOK-NEW",**changes}

    def test_same_scope_cannot_publish_two_targets(self):
        self.open()
        request = self.phrase()
        phrases.put_phrase(self.conn,request)
        phrases.approve_phrase(self.conn,{**request,"expected_edit":1})
        self.assertIn("ambiguous_phrase",{item["rule"] for item in editions.manifest(self.conn,"NEW")["issues"]})
        with self.assertRaisesRegex(BusinessError,"ambiguous_phrase"):
            seed.publish(self.conn,"NEW","APR-TICKETS")

    def test_reviewed_clone_promotes_and_archives_atomically(self):
        self.open()
        published = seed.publish(self.conn,"NEW","APR-TICKETS")
        self.assertEqual(published["edition"]["published_digest"],editions.live(self.conn)["published_digest"])
        self.assertEqual(editions.edition_row(self.conn,"APR-TICKETS")["status"],"archived")

    def test_replaced_parent_cannot_publish_competing_draft(self):
        self.open()
        self.open("SIBLING")
        seed.publish(self.conn,"NEW","APR-TICKETS")
        with self.assertRaisesRegex(BusinessError,"head changed"):
            seed.publish(self.conn,"SIBLING","APR-TICKETS")
        self.assertEqual(editions.edition_row(self.conn,"SIBLING")["status"],"draft")

    def test_draft_edit_invalidates_manifest(self):
        self.open()
        before = editions.manifest(self.conn,"NEW")
        phrases.put_phrase(self.conn,self.phrase(phrase="field trip"))
        with self.assertRaisesRegex(BusinessError,"proof was superseded"):
            editions.publish_edition(self.conn,{"edition":"NEW","expected_live":"APR-TICKETS",
                "expected_edit":0,"expected_digest":before["digest"],"publish_note":"Dispatch calls audited"})

    def test_unapproved_words_cannot_publish(self):
        self.open()
        phrases.put_phrase(self.conn,self.phrase(phrase="field trip"))
        with self.assertRaisesRegex(BusinessError,"needs_review"):
            seed.publish(self.conn,"NEW","APR-TICKETS")

    def test_published_edition_is_frozen(self):
        self.open()
        seed.publish(self.conn,"NEW","APR-TICKETS")
        with self.assertRaisesRegex(BusinessError,"immutable"):
            phrases.put_phrase(self.conn,self.phrase())

    def test_dictionary_diff_separates_new_alias_from_review_change(self):
        self.open()
        phrases.put_phrase(self.conn,self.phrase(phrase="field trip"))
        old_row = self.phrase(target_code="COAST-GROUP",evidence="CALL-BOOK-18",expected_edit=1)
        phrases.put_phrase(self.conn,old_row)
        changes = editions.edition_diff(self.conn,{"before":"APR-TICKETS","after":"NEW"})
        self.assertEqual(changes["added"][0]["normalization"],"field trip")
        self.assertEqual(changes["changed"][0]["changes"]["approved"],{"before":1,"after":0})
        self.assertEqual(changes["removed"],[])
