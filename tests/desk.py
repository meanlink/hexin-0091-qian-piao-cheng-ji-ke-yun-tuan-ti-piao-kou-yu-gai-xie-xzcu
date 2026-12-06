"""Isolated service desk fixtures with real SQL constraints."""
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest

from domain import seed, tickets
from runtime.storage import connect


class DeskTest(unittest.TestCase):
    def setUp(self):
        working = TemporaryDirectory()
        self.addCleanup(working.cleanup)
        self.db = Path(working.name)/"desk.sqlite"
        self.conn = connect(self.db)
        self.addCleanup(self.conn.close)
        seed.seed(self.conn)
        self.conn.commit()

    def quote(self, **changes):
        result = tickets.make_quote(self.conn,seed.sample_query(**changes))
        self.assertEqual(result["state"],"quoted",result)
        return result["quotes"][0]

    def hold(self, quote):
        return tickets.place_hold(self.conn,{"quote_code":quote["quote_code"]})
