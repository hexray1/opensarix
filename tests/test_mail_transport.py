"""Wave 2 Lane 7 tests: approval-gated SMTP mail transport.

No real mail is ever sent here: every delivery test uses a fake SMTP
class (injected factory or monkeypatched smtplib). Run from repo root:
    python3 -m unittest tests.test_mail_transport -v
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sarix import mail_transport
from sarix.mail_transport import (
    MailConfig,
    MailConfigError,
    MailTransport,
    build_message,
    message_fingerprint,
    validate_address,
)

FAKE_PASSWORD = "fake-password-for-tests-only"
FAKE_SECRET = "fake-approval-secret-for-tests-only"


def full_env(**overrides):
    env = {
        "SARIX_SMTP_HOST": "smtp.example.com",
        "SARIX_SMTP_USER": "sender@example.com",
        "SARIX_SMTP_PASSWORD": FAKE_PASSWORD,
        "SARIX_MAIL_APPROVAL_SECRET": FAKE_SECRET,
    }
    env.update(overrides)
    return env


class FakeSMTP:
    """Records everything; configurable refusal/failure. Sends nothing."""

    instances = []
    refused = {}
    fail_on = None  # "starttls" | "login" | "send"

    def __init__(self, host, port, timeout=None):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.calls = []
        self.login_args = None
        self.sent_message = None
        self.sent_to = None
        FakeSMTP.instances.append(self)

    def ehlo(self):
        self.calls.append("ehlo")

    def starttls(self, context=None):
        self.calls.append("starttls")
        if FakeSMTP.fail_on == "starttls":
            raise OSError("starttls boom")

    def login(self, user, password):
        self.calls.append("login")
        self.login_args = (user, password)
        if FakeSMTP.fail_on == "login":
            # Deliberately leak the password into the exception text to
            # prove the transport sanitizes errors before returning them.
            raise OSError(f"auth failed for password {password}")

    def send_message(self, msg, to_addrs=None):
        self.calls.append("send_message")
        self.sent_message = msg
        self.sent_to = to_addrs
        if FakeSMTP.fail_on == "send":
            raise OSError("connection dropped")
        return dict(FakeSMTP.refused)

    def quit(self):
        self.calls.append("quit")

    def close(self):
        self.calls.append("close")


class MailTransportTestCase(unittest.TestCase):
    def setUp(self):
        FakeSMTP.instances = []
        FakeSMTP.refused = {}
        FakeSMTP.fail_on = None

    def transport(self, **kwargs):
        kwargs.setdefault("environ", full_env())
        kwargs.setdefault("smtp_factory", FakeSMTP)
        return MailTransport(**kwargs)

    def send_kwargs(self, **overrides):
        kwargs = {
            "to": "friend@example.com",
            "subject": "Report ready",
            "body": "Namaste, report attached hai.",
        }
        kwargs.update(overrides)
        return kwargs


class TestDryRunDefault(MailTransportTestCase):
    def test_dry_run_is_default_and_sends_nothing(self):
        # No config, no approval, no dry_run argument: still safe.
        t = MailTransport(environ={}, smtp_factory=FakeSMTP)
        result = t.send(**self.send_kwargs())
        self.assertTrue(result["ok"])
        self.assertFalse(result["sent"])
        self.assertTrue(result["dry_run"])
        self.assertIn("NOT sent", result["detail"])
        self.assertEqual(FakeSMTP.instances, [])  # SMTP never touched

    def test_only_literal_false_attempts_real_send(self):
        t = self.transport(approve_fn=lambda action: True)
        for not_false in (True, None, 0, "", "false", "no"):
            with self.subTest(dry_run=not_false):
                result = t.send(**self.send_kwargs(), dry_run=not_false)
                self.assertFalse(result["sent"])
                self.assertTrue(result["dry_run"])
        self.assertEqual(FakeSMTP.instances, [])

    def test_dry_run_still_validates_recipient(self):
        t = MailTransport(environ={}, smtp_factory=FakeSMTP)
        result = t.send(**self.send_kwargs(to="not-an-address"))
        self.assertFalse(result["ok"])
        self.assertFalse(result["sent"])
        self.assertIn("valid bare email", result["error"])


class TestThreeGates(MailTransportTestCase):
    def test_missing_config_fails_honestly_never_sent(self):
        t = MailTransport(environ={}, smtp_factory=FakeSMTP,
                          approve_fn=lambda action: True)
        result = t.send(**self.send_kwargs(), dry_run=False)
        self.assertFalse(result["ok"])
        self.assertFalse(result["sent"])
        for name in ("SARIX_SMTP_HOST", "SARIX_SMTP_USER", "SARIX_SMTP_PASSWORD"):
            self.assertIn(name, result["error"])
        self.assertEqual(FakeSMTP.instances, [])

    def test_missing_approval_fails_and_never_connects(self):
        result = self.transport().send(**self.send_kwargs(), dry_run=False)
        self.assertFalse(result["ok"])
        self.assertFalse(result["sent"])
        self.assertIn("approval token required", result["error"])
        self.assertEqual(FakeSMTP.instances, [])

    def test_approve_fn_must_return_exactly_true(self):
        for verdict in (False, None, "yes", 1):
            with self.subTest(verdict=verdict):
                t = self.transport(approve_fn=lambda action, v=verdict: v)
                result = t.send(**self.send_kwargs(), dry_run=False)
                self.assertFalse(result["sent"])
                self.assertIn("approval not given", result["error"])
        self.assertEqual(FakeSMTP.instances, [])

    def test_approve_fn_exception_is_a_closed_gate(self):
        def boom(action):
            raise RuntimeError("gate broke")
        result = self.transport(approve_fn=boom).send(
            **self.send_kwargs(), dry_run=False)
        self.assertFalse(result["sent"])
        self.assertIn("approval gate error", result["detail"])
        self.assertEqual(FakeSMTP.instances, [])

    def test_token_cannot_override_human_no(self):
        t = self.transport(approve_fn=lambda action: False)
        token = t.issue_approval_token(
            from_addr="sender@example.com", **self.send_kwargs())
        result = t.send(**self.send_kwargs(), approval_token=token,
                        dry_run=False)
        self.assertFalse(result["sent"])
        self.assertEqual(FakeSMTP.instances, [])

    def test_sender_spoofing_refused(self):
        t = self.transport(approve_fn=lambda action: True)
        result = t.send(**self.send_kwargs(), from_addr="ceo@example.com",
                        dry_run=False)
        self.assertFalse(result["sent"])
        self.assertIn("configured sender", result["error"])
        self.assertEqual(FakeSMTP.instances, [])


class TestFakeSmtpDelivery(MailTransportTestCase):
    def test_approved_send_via_fake_smtp(self):
        seen = {}

        def approve(action):
            seen.update(action)
            return True

        t = self.transport(approve_fn=approve)
        result = t.send(
            **self.send_kwargs(
                to=["friend@example.com", "FRIEND@example.com"],
                cc="boss@example.com",
                attachments=[("note.txt", b"hello attachment", "text/plain")],
            ),
            dry_run=False,
        )
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["sent"])
        self.assertFalse(result["dry_run"])
        self.assertEqual(result["to"], ["friend@example.com"])  # deduped
        self.assertEqual(result["cc"], ["boss@example.com"])
        self.assertNotIn(FAKE_PASSWORD, str(result))

        # Approver saw the exact T2 action before anything was sent.
        self.assertEqual(seen["kind"], "mail_send")
        self.assertEqual(seen["params"]["body"], "Namaste, report attached hai.")
        self.assertEqual(seen["params"]["attachments"], ["note.txt"])

        self.assertEqual(len(FakeSMTP.instances), 1)
        smtp = FakeSMTP.instances[0]
        self.assertEqual((smtp.host, smtp.port), ("smtp.example.com", 587))
        self.assertEqual(smtp.calls,
                         ["starttls", "ehlo", "login", "send_message", "quit"])
        self.assertEqual(smtp.login_args, ("sender@example.com", FAKE_PASSWORD))
        self.assertEqual(smtp.sent_to, ["friend@example.com", "boss@example.com"])
        msg = smtp.sent_message
        self.assertEqual(msg["From"], "sender@example.com")
        self.assertEqual(msg["To"], "friend@example.com")
        self.assertEqual(msg["Cc"], "boss@example.com")
        self.assertEqual(msg["Subject"], "Report ready")
        body_text = msg.get_body(("plain",)).get_content()
        self.assertIn("report attached hai", body_text)
        attachments = list(msg.iter_attachments())
        self.assertEqual(len(attachments), 1)
        self.assertEqual(attachments[0].get_filename(), "note.txt")
        self.assertEqual(attachments[0].get_payload(decode=True), b"hello attachment")

    def test_approval_token_bound_to_exact_message(self):
        t = self.transport()
        token = t.issue_approval_token(
            from_addr="sender@example.com", **self.send_kwargs())
        ok = t.send(**self.send_kwargs(), approval_token=token, dry_run=False)
        self.assertTrue(ok["sent"], ok)
        self.assertNotIn(token, str(ok))
        self.assertNotIn(FAKE_SECRET, str(ok))

        # Same token, edited body: approval no longer applies.
        FakeSMTP.instances = []
        edited = t.send(**self.send_kwargs(body="Changed after approval."),
                        approval_token=token, dry_run=False)
        self.assertFalse(edited["sent"])
        self.assertIn("approval token required", edited["error"])
        self.assertEqual(FakeSMTP.instances, [])

    def test_token_without_secret_configured_fails(self):
        env = full_env()
        del env["SARIX_MAIL_APPROVAL_SECRET"]
        t = MailTransport(environ=env, smtp_factory=FakeSMTP)
        with self.assertRaises(MailConfigError):
            t.issue_approval_token(from_addr="sender@example.com",
                                   **self.send_kwargs())
        result = t.send(**self.send_kwargs(), approval_token="anything",
                        dry_run=False)
        self.assertFalse(result["sent"])
        self.assertEqual(FakeSMTP.instances, [])

    def test_default_path_uses_smtplib(self):
        t = MailTransport(environ=full_env(),
                          approve_fn=lambda action: True)
        with mock.patch.object(mail_transport.smtplib, "SMTP", FakeSMTP):
            result = t.send(**self.send_kwargs(), dry_run=False)
        self.assertTrue(result["sent"], result)
        self.assertEqual(len(FakeSMTP.instances), 1)

    def test_refused_recipients_never_reported_sent(self):
        FakeSMTP.refused = {"friend@example.com": (550, b"no such user")}
        t = self.transport(approve_fn=lambda action: True)
        result = t.send(**self.send_kwargs(), dry_run=False)
        self.assertFalse(result["ok"])
        self.assertFalse(result["sent"])
        self.assertFalse(result["partial"])
        self.assertEqual(result["refused"], ["friend@example.com"])

    def test_partial_refusal_reported_as_partial_failure(self):
        FakeSMTP.refused = {"boss@example.com": (550, b"no such user")}
        t = self.transport(approve_fn=lambda action: True)
        result = t.send(**self.send_kwargs(cc="boss@example.com"),
                        dry_run=False)
        self.assertFalse(result["ok"])
        self.assertFalse(result["sent"])
        self.assertTrue(result["partial"])
        self.assertIn("partial", result["detail"])

    def test_smtp_failure_sanitizes_password_from_error(self):
        FakeSMTP.fail_on = "login"
        t = self.transport(approve_fn=lambda action: True)
        result = t.send(**self.send_kwargs(), dry_run=False)
        self.assertFalse(result["sent"])
        self.assertNotIn(FAKE_PASSWORD, result["error"])
        self.assertIn("REDACTED", result["error"])

    def test_starttls_failure_never_falls_back_to_plaintext_login(self):
        FakeSMTP.fail_on = "starttls"
        t = self.transport(approve_fn=lambda action: True)
        result = t.send(**self.send_kwargs(), dry_run=False)
        self.assertFalse(result["sent"])
        smtp = FakeSMTP.instances[0]
        self.assertNotIn("login", smtp.calls)
        self.assertNotIn("send_message", smtp.calls)

    def test_plain_security_refused_for_remote_host_allowed_localhost(self):
        remote = MailTransport(
            environ=full_env(SARIX_SMTP_SECURITY="none"),
            smtp_factory=FakeSMTP, approve_fn=lambda action: True)
        result = remote.send(**self.send_kwargs(), dry_run=False)
        self.assertFalse(result["sent"])
        self.assertIn("plaintext", result["error"])
        self.assertEqual(FakeSMTP.instances, [])

        local = MailTransport(
            environ=full_env(SARIX_SMTP_HOST="localhost",
                             SARIX_SMTP_SECURITY="none", SARIX_SMTP_PORT="2525"),
            smtp_factory=FakeSMTP, approve_fn=lambda action: True)
        result = local.send(**self.send_kwargs(), dry_run=False)
        self.assertTrue(result["sent"], result)
        self.assertNotIn("starttls", FakeSMTP.instances[0].calls)


class TestMessageBuilding(MailTransportTestCase):
    def test_header_injection_rejected_everywhere(self):
        base = dict(from_addr="sender@example.com", to="friend@example.com",
                    subject="Hi", body="body")
        attacks = [
            dict(base, subject="Hi\r\nBcc: victim@example.com"),
            dict(base, subject="Hi\nX-Injected: 1"),
            dict(base, to="friend@example.com\r\nBcc: victim@example.com"),
            dict(base, from_addr="sender@example.com\nBcc: v@example.com"),
            dict(base, cc="boss@example.com\r\nSubject: forged"),
            dict(base, attachments=[("a.txt\r\nBcc: v@example.com", b"x")]),
        ]
        for kwargs in attacks:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    build_message(**kwargs)

    def test_recipient_validation(self):
        for bad in ("", "plainname", "a@b", "a b@example.com",
                    "Friend <friend@example.com>",
                    "a@example.com, b@example.com",
                    "a@example.com; b@example.com",
                    ".a@example.com", "a..b@example.com", "a@example",
                    None, 42):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    validate_address(bad)
        self.assertEqual(validate_address("  a.b+tag@sub.example.co.in "),
                         "a.b+tag@sub.example.co.in")

    def test_too_many_recipients_rejected(self):
        many = [f"user{i}@example.com" for i in range(21)]
        with self.assertRaises(ValueError):
            build_message(from_addr="sender@example.com", to=many,
                          subject="Hi", body="body")

    def test_attachment_from_disk_and_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.csv"
            path.write_bytes(b"a,b\n1,2\n")
            msg = build_message(from_addr="sender@example.com",
                                to="friend@example.com", subject="Hi",
                                body="body", attachments=[path])
            attachment = list(msg.iter_attachments())[0]
            self.assertEqual(attachment.get_filename(), "report.csv")
            self.assertEqual(attachment.get_payload(decode=True), b"a,b\n1,2\n")
            with self.assertRaises(ValueError):
                build_message(from_addr="sender@example.com",
                              to="friend@example.com", subject="Hi",
                              body="body",
                              attachments=[Path(tmp) / "missing.pdf"])

    def test_oversized_attachment_rejected(self):
        with mock.patch.object(mail_transport, "MAX_ATTACHMENT_BYTES", 4):
            with self.assertRaises(ValueError):
                build_message(from_addr="sender@example.com",
                              to="friend@example.com", subject="Hi",
                              body="body",
                              attachments=[("big.bin", b"12345")])

    def test_fingerprint_changes_with_any_edit(self):
        base = dict(from_addr="sender@example.com", to="friend@example.com",
                    subject="Hi", body="body")
        fp = message_fingerprint(**base)
        self.assertEqual(fp, message_fingerprint(**base))
        for edit in (dict(base, subject="Hi!"), dict(base, body="body2"),
                     dict(base, to="other@example.com"),
                     dict(base, attachments=[("a.txt", b"x")])):
            self.assertNotEqual(fp, message_fingerprint(**edit))


class TestConfig(MailTransportTestCase):
    def test_from_env_defaults_and_sender(self):
        config = MailConfig.from_env(full_env())
        self.assertEqual(config.port, 587)
        self.assertEqual(config.security, "starttls")
        self.assertEqual(config.from_addr, "sender@example.com")

    def test_port_465_implies_ssl(self):
        config = MailConfig.from_env(full_env(SARIX_SMTP_PORT="465"))
        self.assertEqual(config.security, "ssl")

    def test_missing_env_names_only_never_values(self):
        with self.assertRaises(MailConfigError) as ctx:
            MailConfig.from_env({"SARIX_SMTP_PASSWORD": FAKE_PASSWORD})
        self.assertIn("SARIX_SMTP_HOST", str(ctx.exception))
        self.assertNotIn(FAKE_PASSWORD, str(ctx.exception))

    def test_password_never_in_repr_or_str(self):
        config = MailConfig.from_env(full_env())
        self.assertNotIn(FAKE_PASSWORD, repr(config))
        self.assertNotIn(FAKE_PASSWORD, str(config))
        self.assertIn("REDACTED", repr(config))

    def test_invalid_port_and_security_rejected(self):
        with self.assertRaises(MailConfigError):
            MailConfig.from_env(full_env(SARIX_SMTP_PORT="not-a-port"))
        with self.assertRaises(MailConfigError):
            MailConfig.from_env(full_env(SARIX_SMTP_SECURITY="carrier-pigeon"))
        with self.assertRaises(MailConfigError):
            MailConfig(host="smtp.example.com", user="sender@example.com",
                       password=FAKE_PASSWORD, port=70000)

    def test_non_email_user_needs_explicit_from(self):
        env = full_env(SARIX_SMTP_USER="smtp-login-name")
        with self.assertRaises(MailConfigError):
            MailConfig.from_env(env)
        config = MailConfig.from_env(
            full_env(SARIX_SMTP_USER="smtp-login-name",
                     SARIX_SMTP_FROM="sender@example.com"))
        self.assertEqual(config.from_addr, "sender@example.com")


class TestNoPaymentPath(MailTransportTestCase):
    def test_module_has_no_payment_function(self):
        for name in ("pay", "payment", "checkout", "purchase", "make_payment"):
            self.assertFalse(hasattr(mail_transport, name), name)
            self.assertFalse(hasattr(MailTransport, name), name)
        self.assertIn("NO payment path", mail_transport.__doc__)


if __name__ == "__main__":
    unittest.main()
