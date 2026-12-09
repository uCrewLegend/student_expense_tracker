import os
import tempfile
import unittest

import database
from identity.service import AccountService


class DbTestCase(unittest.TestCase):
    """Fresh SQLite database for every test."""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.conn = database.init_db(self.db_path)
        accounts = AccountService(self.conn)
        self.student = accounts.register("test@cud.ac.ae", "Test Student", "Password1")
        self.other = accounts.register("other@cud.ac.ae", "Other Student", "Password1")
        os.environ.pop("RATE_PROVIDER_OFFLINE", None)
        os.environ.pop("EMAIL_SERVICE_OFFLINE", None)

    def tearDown(self):
        self.conn.close()
        os.remove(self.db_path)
        os.environ.pop("RATE_PROVIDER_OFFLINE", None)
        os.environ.pop("EMAIL_SERVICE_OFFLINE", None)
