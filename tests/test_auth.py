import tempfile
import unittest
from pathlib import Path

from tests import helpers  # noqa: F401
import auth


class AuthAndTokens(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()) / "users.db"
        self.store = auth.AuthStore(db_path=self.tmp)

    def test_register_authenticate_and_reject_bad_inputs(self):
        user = self.store.register("Sara_Khan", "strongpass9", "Dr. Sara Khan", "sara@org.test")
        self.assertEqual(user["username"], "sara_khan")
        self.assertIsNotNone(self.store.authenticate("sara_khan", "strongpass9"))
        self.assertIsNone(self.store.authenticate("sara_khan", "wrongpass"))

        with self.assertRaises(ValueError):
            self.store.register("sara_khan", "strongpass9")
        with self.assertRaises(ValueError):
            self.store.register("demo", "strongpass9")
        with self.assertRaises(ValueError):
            self.store.register("valid_user", "123")
        with self.assertRaises(ValueError):
            self.store.register("x!", "strongpass9")

    def test_signed_tokens_verify_and_reject_tampering(self):
        tok = auth.sign_token("sara_khan", "analyst", ttl=60)
        claims = auth.verify_token(tok)
        self.assertIsNotNone(claims)
        self.assertEqual(claims["u"], "sara_khan")
        self.assertIsNone(auth.verify_token(tok + "tamper"))
        self.assertIsNone(auth.verify_token(auth.sign_token("sara_khan", ttl=-5)))


if __name__ == "__main__":
    unittest.main()
