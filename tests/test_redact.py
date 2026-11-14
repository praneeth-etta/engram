import unittest
import _path  # noqa: F401
from engram.store.redact import MASK, redact


class RedactTest(unittest.TestCase):
    def assertRedacted(self, text, secret, keep=()):
        out = redact(text)
        self.assertNotIn(secret, out, out)
        self.assertIn(MASK, out)
        for k in keep:
            self.assertIn(k, out)

    def test_env_assignment_keeps_key(self):
        self.assertRedacted("DB_PASSWORD=s3cr3t-value", "s3cr3t-value", keep=["DB_PASSWORD="])

    def test_yaml_and_json_style(self):
        self.assertRedacted("client_secret: abcdef123456", "abcdef123456", keep=["client_secret"])
        self.assertRedacted('{"api_key": "abcdef123456"}', "abcdef123456", keep=['"api_key"'])

    def test_connection_string_keeps_user_and_host(self):
        self.assertRedacted("postgres://app:hunter2pass@db.internal:5432/main", "hunter2pass",
                            keep=["postgres://app:", "@db.internal:5432/main"])

    def test_token_formats(self):
        for secret in ["AKIAABCDEFGHIJKLMNOP", "ghp_" + "a" * 36, "github_pat_" + "B" * 30,
                       "xoxb-1234567890-abcdef", "sk-ant-" + "x" * 30, "AIza" + "y" * 35,
                       "eyJhbGciOiJIUzI1.eyJzdWIiOiIxMjM0.sig_part-123"]:
            with self.subTest(secret=secret[:8]):
                self.assertRedacted(f"value is {secret} here", secret)

    def test_bearer(self):
        self.assertRedacted("Authorization: Bearer abc.def.ghi123", "abc.def.ghi123", keep=["Bearer"])

    def test_private_key_block(self):
        pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----"
        self.assertRedacted(f"key:\n{pem}\nafter", "MIIEow", keep=["after"])

    def test_plain_text_untouched(self):
        text = "Cognito federates to Entra over SAML; the app talks OIDC to Cognito on port 443."
        self.assertEqual(redact(text), text)

    def test_auth_prose_untouched(self):
        for text in ["The id_token: carries the groups claim.",
                     "Cognito returns an access token: short-lived, one hour.",
                     "auth_type: oidc",
                     "token_endpoint: https://login.example.com/oauth2/token"]:
            with self.subTest(text=text):
                self.assertEqual(redact(text), text)

    def test_line_start_yaml_still_redacted(self):
        self.assertRedacted("db:\n  password: hunter2secret\n", "hunter2secret", keep=["password:"])
        self.assertRedacted("- api_key: abcdef123456", "abcdef123456")

    def test_idempotent(self):
        once = redact("API_KEY=abcdef123456")
        self.assertEqual(redact(once), once)


if __name__ == "__main__":
    unittest.main()
