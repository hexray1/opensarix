"""Wave 3 Lane 6 tests: Gmail API adapter + SMTP config wizard.

No real mail is ever sent and no network is touched: the Gmail opener and
the SMTP factory are fakes that record calls, and the dry-run proof test
asserts those counters stay at zero through the whole flow.
Run from repo root: python3 -m unittest tests.test_mail_wave3 -v
"""

import base64
import io
import json
import os
import stat
import tempfile
import unittest
import urllib.error
from email import message_from_bytes, policy as email_policy
from pathlib import Path

from sarix.mail_gmail import (
    GmailConfig,
    GmailConfigError,
    GmailMailTransport,
    build_raw_message,
)
from sarix.mail_transport import MailConfig, MailTransport
from sarix.mail_wizard import (
    WizardError,
    build_gmail_config,
    build_smtp_config,
    config_to_env,
    doctor,
    load_config,
    main as wizard_main,
    validate_config,
    write_config,
)

FAKE_TOKEN = "fake-gmail-access-token-for-tests-only"
FAKE_PASSWORD = "fake-smtp-password-for-tests-only"
FAKE_SECRET = "fake-approval-secret-for-tests-only"


def gmail_env(**overrides):
    env = {
        "SARIX_GMAIL_ACCESS_TOKEN": FAKE_TOKEN,
        "SARIX_GMAIL_FROM": "sender@example.com",
        "SARIX_MAIL_APPROVAL_SECRET": FAKE_SECRET,
    }
    env.update(overrides)
    return env


class FakeResponse:
    def __init__(self, status=200, payload=None):
        self.status = status
        self._body = json.dumps(payload or {}).encode("utf-8")

    def read(self):
        return self._body


class FakeOpener:
    """Records requests; configurable response/failure. Sends nothing."""

    def __init__(self, response=None, error=None):
        self.requests = []
        self.response = response or FakeResponse(
            200, {"id": "msg-123", "threadId": "thr-9"})
        self.error = error

    def __call__(self, request, timeout=None):
        self.requests.append((request, timeout))
        if self.error is not None:
            raise self.error
        return self.response


class FakeSMTP:
    instances = []

    def __init__(self, host, port, timeout=None):
        self.host, self.port = host, port
        FakeSMTP.instances.append(self)

    def ehlo(self):
        pass

    def starttls(self, context=None):
        pass

    def login(self, user, password):
        pass

    def send_message(self, msg, to_addrs=None):
        return {}

    def quit(self):
        pass


def send_kwargs(**overrides):
    kwargs = {"to": "friend@example.com", "subject": "Report ready",
              "body": "Namaste, report attached hai."}
    kwargs.update(overrides)
    return kwargs


class TestGmailRawMessage(unittest.TestCase):
    def test_raw_is_base64url_roundtrip_with_attachment(self):
        raw = build_raw_message(
            from_addr="sender@example.com", to="friend@example.com",
            cc="boss@example.com", subject="Report ready",
            body="Namaste, report attached hai.",
            attachments=[("note.txt", b"hello attachment", "text/plain")],
        )
        self.assertNotIn("+", raw)
        self.assertNotIn("/", raw)
        msg = message_from_bytes(base64.urlsafe_b64decode(raw), policy=email_policy.default)
        self.assertEqual(msg["From"], "sender@example.com")
        self.assertEqual(msg["To"], "friend@example.com")
        self.assertEqual(msg["Cc"], "boss@example.com")
        self.assertEqual(msg["Subject"], "Report ready")
        attachments = list(msg.iter_attachments())
        self.assertEqual(len(attachments), 1)
        self.assertEqual(attachments[0].get_filename(), "note.txt")

    def test_raw_rejects_header_injection(self):
        with self.assertRaises(ValueError):
            build_raw_message(
                from_addr="sender@example.com", to="friend@example.com",
                subject="Hi\r\nBcc: victim@example.com", body="x")


class TestGmailGates(unittest.TestCase):
    def transport(self, opener=None, **kwargs):
        kwargs.setdefault("environ", gmail_env())
        return GmailMailTransport(opener=opener or FakeOpener(), **kwargs)

    def test_dry_run_default_touches_no_network(self):
        opener = FakeOpener()
        # No config at all: dry-run still safe, opener never called.
        t = GmailMailTransport(environ={}, opener=opener)
        result = t.send(**send_kwargs())
        self.assertTrue(result["ok"])
        self.assertFalse(result["sent"])
        self.assertTrue(result["dry_run"])
        self.assertEqual(opener.requests, [])

    def test_only_literal_false_attempts_real_send(self):
        opener = FakeOpener()
        t = self.transport(opener, approve_fn=lambda action: True)
        for not_false in (True, None, 0, "", "false"):
            with self.subTest(dry_run=not_false):
                result = t.send(**send_kwargs(), dry_run=not_false)
                self.assertFalse(result["sent"])
        self.assertEqual(opener.requests, [])

    def test_no_token_fails_honestly_never_sent(self):
        opener = FakeOpener()
        env = gmail_env()
        del env["SARIX_GMAIL_ACCESS_TOKEN"]
        t = GmailMailTransport(environ=env, opener=opener,
                               approve_fn=lambda action: True)
        result = t.send(**send_kwargs(), dry_run=False)
        self.assertFalse(result["ok"])
        self.assertFalse(result["sent"])
        self.assertIn("SARIX_GMAIL_ACCESS_TOKEN", result["error"])
        self.assertEqual(opener.requests, [])

    def test_missing_approval_never_calls_api(self):
        opener = FakeOpener()
        result = self.transport(opener).send(**send_kwargs(), dry_run=False)
        self.assertFalse(result["sent"])
        self.assertIn("approval token required", result["error"])
        self.assertEqual(opener.requests, [])

    def test_approve_fn_must_return_exactly_true(self):
        opener = FakeOpener()
        for verdict in (False, None, "yes", 1):
            t = self.transport(opener, approve_fn=lambda a, v=verdict: v)
            self.assertFalse(t.send(**send_kwargs(), dry_run=False)["sent"])
        self.assertEqual(opener.requests, [])

    def test_sender_spoofing_refused(self):
        opener = FakeOpener()
        t = self.transport(opener, approve_fn=lambda action: True)
        result = t.send(**send_kwargs(), from_addr="ceo@example.com",
                        dry_run=False)
        self.assertFalse(result["sent"])
        self.assertIn("configured sender", result["error"])
        self.assertEqual(opener.requests, [])


class TestGmailDeliveryViaFakeOpener(unittest.TestCase):
    def test_approved_send_posts_raw_to_gmail_endpoint(self):
        opener = FakeOpener()
        seen = {}

        def approve(action):
            seen.update(action)
            return True

        t = GmailMailTransport(environ=gmail_env(), opener=opener,
                               approve_fn=approve)
        result = t.send(**send_kwargs(cc="boss@example.com"), dry_run=False)
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["sent"])
        self.assertEqual(result["message_id"], "msg-123")
        self.assertEqual(result["thread_id"], "thr-9")
        self.assertNotIn(FAKE_TOKEN, str(result))
        self.assertEqual(seen["kind"], "mail_send")
        self.assertEqual(seen["params"]["transport"], "gmail")

        self.assertEqual(len(opener.requests), 1)
        request, _timeout = opener.requests[0]
        self.assertEqual(
            request.full_url,
            "https://gmail.googleapis.com/gmail/v1/users/me/messages/send")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.headers["Authorization"],
                         f"Bearer {FAKE_TOKEN}")
        self.assertEqual(request.headers["Content-type"], "application/json")
        payload = json.loads(request.data.decode("utf-8"))
        msg = message_from_bytes(base64.urlsafe_b64decode(payload["raw"]), policy=email_policy.default)
        self.assertEqual(msg["To"], "friend@example.com")
        self.assertEqual(msg["Cc"], "boss@example.com")
        self.assertEqual(msg["Subject"], "Report ready")

    def test_approval_token_bound_to_exact_message(self):
        opener = FakeOpener()
        t = GmailMailTransport(environ=gmail_env(), opener=opener)
        token = t.issue_approval_token(from_addr="sender@example.com",
                                       **send_kwargs())
        ok = t.send(**send_kwargs(), approval_token=token, dry_run=False)
        self.assertTrue(ok["sent"], ok)
        self.assertNotIn(token, str(ok))
        edited = t.send(**send_kwargs(body="Changed after approval."),
                        approval_token=token, dry_run=False)
        self.assertFalse(edited["sent"])
        self.assertEqual(len(opener.requests), 1)  # only the approved one

    def test_http_error_sanitizes_token_from_body(self):
        body = f'{{"error": "bad token {FAKE_TOKEN}"}}'.encode()
        error = urllib.error.HTTPError(
            "https://gmail.googleapis.com/", 401, "Unauthorized",
            hdrs=None, fp=io.BytesIO(body))
        opener = FakeOpener(error=error)
        t = GmailMailTransport(environ=gmail_env(), opener=opener,
                               approve_fn=lambda action: True)
        result = t.send(**send_kwargs(), dry_run=False)
        self.assertFalse(result["sent"])
        self.assertIn("401", result["error"])
        self.assertNotIn(FAKE_TOKEN, result["error"])
        self.assertIn("REDACTED", result["error"])

    def test_network_error_sanitized_and_not_sent(self):
        opener = FakeOpener(
            error=urllib.error.URLError(f"boom {FAKE_TOKEN}"))
        t = GmailMailTransport(environ=gmail_env(), opener=opener,
                               approve_fn=lambda action: True)
        result = t.send(**send_kwargs(), dry_run=False)
        self.assertFalse(result["sent"])
        self.assertNotIn(FAKE_TOKEN, result["error"])

    def test_200_without_message_id_is_not_sent(self):
        opener = FakeOpener(response=FakeResponse(200, {}))
        t = GmailMailTransport(environ=gmail_env(), opener=opener,
                               approve_fn=lambda action: True)
        result = t.send(**send_kwargs(), dry_run=False)
        self.assertFalse(result["ok"])
        self.assertFalse(result["sent"])
        self.assertIn("without a message id", result["error"])


class TestGmailConfig(unittest.TestCase):
    def test_token_from_json_and_plain_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            json_file = Path(tmp) / "token.json"
            json_file.write_text(json.dumps({"access_token": FAKE_TOKEN}))
            env = gmail_env(SARIX_GMAIL_TOKEN_FILE=str(json_file))
            del env["SARIX_GMAIL_ACCESS_TOKEN"]
            config = GmailConfig.from_env(env)
            self.assertEqual(config.token_source, "file")

            plain = Path(tmp) / "token.txt"
            plain.write_text(FAKE_TOKEN + "\n")
            env["SARIX_GMAIL_TOKEN_FILE"] = str(plain)
            self.assertEqual(GmailConfig.from_env(env).token_source, "file")

    def test_bad_token_file_and_whitespace_token_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "token.json"
            bad.write_text('{"nope": 1}')
            env = gmail_env(SARIX_GMAIL_TOKEN_FILE=str(bad))
            del env["SARIX_GMAIL_ACCESS_TOKEN"]
            with self.assertRaises(GmailConfigError):
                GmailConfig.from_env(env)
        with self.assertRaises(GmailConfigError):
            GmailConfig.from_env(gmail_env(
                SARIX_GMAIL_ACCESS_TOKEN="tok en\r\nInjected: 1"))

    def test_token_never_in_repr_or_status(self):
        config = GmailConfig.from_env(gmail_env())
        self.assertNotIn(FAKE_TOKEN, repr(config))
        self.assertNotIn(FAKE_TOKEN, str(config))
        status = GmailMailTransport(environ=gmail_env()).config_status()
        self.assertTrue(status["configured"])
        self.assertTrue(status["has_token"])
        self.assertNotIn(FAKE_TOKEN, str(status))
        missing = GmailMailTransport(environ={}).config_status()
        self.assertFalse(missing["configured"])
        self.assertIn("SARIX_GMAIL_FROM", missing["error"])

    def test_user_id_url_injection_rejected(self):
        with self.assertRaises(GmailConfigError):
            GmailConfig.from_env(gmail_env(SARIX_GMAIL_USER_ID="../admin"))


class TestWizardBuild(unittest.TestCase):
    def test_smtp_config_holds_env_name_never_secret(self):
        config = build_smtp_config(host="smtp.example.com",
                                   user="sender@example.com")
        self.assertEqual(config["port"], 587)
        self.assertEqual(config["security"], "starttls")
        self.assertEqual(config["password_env"], "SARIX_SMTP_PASSWORD")
        self.assertNotIn(FAKE_PASSWORD, json.dumps(config))
        self.assertNotIn("password", {k for k in config
                                      if not k.endswith("_env")})

    def test_smtp_defaults_ssl_on_465(self):
        config = build_smtp_config(host="smtp.example.com",
                                   user="sender@example.com", port=465)
        self.assertEqual(config["security"], "ssl")

    def test_smtp_validation_errors(self):
        bad_calls = [
            dict(host="https://smtp.example.com", user="sender@example.com"),
            dict(host="smtp.example.com:587", user="sender@example.com"),
            dict(host="smtp.example.com", user="sender@example.com", port=70000),
            dict(host="smtp.example.com", user="sender@example.com",
                 security="carrier-pigeon"),
            dict(host="smtp.example.com", user="sender@example.com",
                 security="none"),  # plaintext to remote host refused
            dict(host="smtp.example.com", user="login-name"),  # no from_addr
            dict(host="smtp.example.com", user="sender@example.com",
                 password_env="not a name!"),
            dict(host="smtp.example.com", user="sender@example.com",
                 password_env="lowercase_name"),
            dict(host="smtp.example.com", user="sender@example.com",
                 from_addr="not-an-address"),
        ]
        for kwargs in bad_calls:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(WizardError):
                    build_smtp_config(**kwargs)

    def test_gmail_config_validation(self):
        config = build_gmail_config(from_addr="sender@example.com",
                                    token_file="/tmp/token.json")
        self.assertEqual(config["transport"], "gmail")
        self.assertNotIn(FAKE_TOKEN, json.dumps(config))
        with self.assertRaises(WizardError):
            build_gmail_config(from_addr="bad")
        with self.assertRaises(WizardError):
            build_gmail_config(from_addr="sender@example.com",
                               user_id="../admin")

    def test_literal_secret_keys_refused_on_validate(self):
        config = build_smtp_config(host="smtp.example.com",
                                   user="sender@example.com")
        for key in ("password", "access_token", "secret", "api_key"):
            poisoned = dict(config, **{key: "oops-pasted-secret"})
            with self.subTest(key=key):
                with self.assertRaises(WizardError) as ctx:
                    validate_config(poisoned)
                self.assertNotIn("oops-pasted-secret", str(ctx.exception))


class TestWizardFilesAndEnv(unittest.TestCase):
    def test_write_load_roundtrip_permissions_and_overwrite_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sub" / "mail.json"
            config = build_smtp_config(host="smtp.example.com",
                                       user="sender@example.com")
            write_config(path, config)
            self.assertEqual(load_config(path), config)
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            with self.assertRaises(WizardError):
                write_config(path, config)  # exists, no overwrite
            write_config(path, config, overwrite=True)
            self.assertNotIn(FAKE_PASSWORD, path.read_text())

    def test_load_refuses_file_with_pasted_password(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mail.json"
            config = build_smtp_config(host="smtp.example.com",
                                       user="sender@example.com")
            config["password"] = FAKE_PASSWORD
            path.write_text(json.dumps(config))
            with self.assertRaises(WizardError):
                load_config(path)

    def test_config_to_env_feeds_wave2_transport_config(self):
        config = build_smtp_config(host="smtp.example.com",
                                   user="sender@example.com")
        env = config_to_env(config, {
            "SARIX_SMTP_PASSWORD": FAKE_PASSWORD,
            "SARIX_MAIL_APPROVAL_SECRET": FAKE_SECRET,
        })
        mail_config = MailConfig.from_env(env)
        self.assertEqual(mail_config.host, "smtp.example.com")
        self.assertEqual(mail_config.from_addr, "sender@example.com")
        # Password absent from environ -> omitted, transport fails honestly.
        env2 = config_to_env(config, {})
        self.assertNotIn("SARIX_SMTP_PASSWORD", env2)
        with self.assertRaises(Exception):
            MailConfig.from_env(env2)

    def test_gmail_config_to_env(self):
        config = build_gmail_config(from_addr="sender@example.com")
        env = config_to_env(config, {"SARIX_GMAIL_ACCESS_TOKEN": FAKE_TOKEN})
        self.assertEqual(GmailConfig.from_env(env).from_addr,
                         "sender@example.com")


class TestWizardDoctor(unittest.TestCase):
    def smtp_config(self):
        return build_smtp_config(host="smtp.example.com",
                                 user="sender@example.com")

    def test_doctor_ready_and_missing_password(self):
        ready = doctor(self.smtp_config(), environ={
            "SARIX_SMTP_PASSWORD": FAKE_PASSWORD,
            "SARIX_MAIL_APPROVAL_SECRET": FAKE_SECRET,
        })
        self.assertTrue(ready["ok"], ready)
        self.assertNotIn(FAKE_PASSWORD, str(ready))
        self.assertNotIn(FAKE_SECRET, str(ready))

        missing = doctor(self.smtp_config(), environ={})
        self.assertFalse(missing["ok"])
        failed = [c for c in missing["checks"] if not c["ok"] and c["required"]]
        self.assertEqual([c["name"] for c in failed], ["password_env"])
        self.assertIn("SARIX_SMTP_PASSWORD", failed[0]["detail"])

    def test_doctor_probe_off_by_default_on_with_fake_connector(self):
        calls = []

        def connector(address, timeout=None):
            calls.append(address)

            class Sock:
                def close(self):
                    pass
            return Sock()

        env = {"SARIX_SMTP_PASSWORD": FAKE_PASSWORD}
        doctor(self.smtp_config(), environ=env, connector=connector)
        self.assertEqual(calls, [])  # probe=False: no network touched
        report = doctor(self.smtp_config(), environ=env, probe=True,
                        connector=connector)
        self.assertEqual(calls, [("smtp.example.com", 587)])
        probe_check = [c for c in report["checks"]
                       if c["name"] == "tcp_probe"][0]
        self.assertTrue(probe_check["ok"])
        self.assertIn("no mail sent", probe_check["detail"])

    def test_doctor_port_security_mismatch_warns(self):
        config = build_smtp_config(host="smtp.example.com",
                                   user="sender@example.com",
                                   port=465, security="starttls")
        report = doctor(config, environ={"SARIX_SMTP_PASSWORD": FAKE_PASSWORD})
        warn = [c for c in report["checks"]
                if c["name"] == "port_security_match"][0]
        self.assertFalse(warn["ok"])
        self.assertFalse(warn["required"])
        self.assertTrue(report["ok"])  # warning only

    def test_doctor_gmail_and_bad_path(self):
        config = build_gmail_config(from_addr="sender@example.com")
        self.assertFalse(doctor(config, environ={})["ok"])
        self.assertTrue(doctor(
            config, environ={"SARIX_GMAIL_ACCESS_TOKEN": FAKE_TOKEN})["ok"])
        self.assertFalse(doctor("/nonexistent/mail.json", environ={})["ok"])


class TestWizardCli(unittest.TestCase):
    def test_cli_smtp_then_doctor(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = str(Path(tmp) / "mail.json")
            rc = wizard_main(["smtp", "--host", "smtp.example.com",
                              "--user", "sender@example.com", "--out", out])
            self.assertEqual(rc, 0)
            self.assertEqual(load_config(out)["transport"], "smtp")
            # Doctor without the password env var: not ready, exit 1.
            old = os.environ.pop("SARIX_SMTP_PASSWORD", None)
            try:
                self.assertEqual(
                    wizard_main(["doctor", "--config", out]), 1)
                os.environ["SARIX_SMTP_PASSWORD"] = FAKE_PASSWORD
                self.assertEqual(
                    wizard_main(["doctor", "--config", out]), 0)
            finally:
                os.environ.pop("SARIX_SMTP_PASSWORD", None)
                if old is not None:
                    os.environ["SARIX_SMTP_PASSWORD"] = old

    def test_cli_has_no_password_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = str(Path(tmp) / "mail.json")
            with self.assertRaises(SystemExit):
                wizard_main(["smtp", "--host", "smtp.example.com",
                             "--user", "sender@example.com",
                             "--password", FAKE_PASSWORD, "--out", out])


class TestDryRunProofFullFlow(unittest.TestCase):
    """Pura flow -- wizard config -> doctor -> approval gate -> dry-run --
    aur bheja kuch nahi: dono fake counters zero rehte hain."""

    def test_full_flow_sends_nothing(self):
        FakeSMTP.instances = []
        opener = FakeOpener()
        approvals = []

        def approve(action):
            approvals.append(action)
            return True  # human haan -- phir bhi dry-run gate jeetega

        with tempfile.TemporaryDirectory() as tmp:
            # 1. Wizard se config file (secret file me nahi).
            smtp_path = Path(tmp) / "mail-smtp.json"
            write_config(smtp_path, build_smtp_config(
                host="smtp.example.com", user="sender@example.com"))
            self.assertNotIn(FAKE_PASSWORD, smtp_path.read_text())

            # 2. Doctor: ready, bina network ke.
            env = {"SARIX_SMTP_PASSWORD": FAKE_PASSWORD,
                   "SARIX_MAIL_APPROVAL_SECRET": FAKE_SECRET,
                   "SARIX_GMAIL_ACCESS_TOKEN": FAKE_TOKEN}
            report = doctor(smtp_path, environ=env)
            self.assertTrue(report["ok"], report)

            # 3. SMTP dry-run (default) approval gate wired hone par bhi.
            smtp = MailTransport(environ=config_to_env(
                load_config(smtp_path), env),
                approve_fn=approve, smtp_factory=FakeSMTP)
            r1 = smtp.send(**send_kwargs())  # dry_run default True
            self.assertTrue(r1["ok"] and not r1["sent"] and r1["dry_run"])

            # 4. Gmail dry-run (default), approval wired.
            gmail_cfg = build_gmail_config(from_addr="sender@example.com")
            gmail = GmailMailTransport(
                environ=config_to_env(gmail_cfg, env),
                approve_fn=approve, opener=opener)
            r2 = gmail.send(**send_kwargs())
            self.assertTrue(r2["ok"] and not r2["sent"] and r2["dry_run"])

            # 5. Approval NA mile to dry_run=False par bhi kuch nahi jata.
            deny = lambda action: False  # noqa: E731
            r3 = MailTransport(environ=config_to_env(
                load_config(smtp_path), env),
                approve_fn=deny, smtp_factory=FakeSMTP).send(
                    **send_kwargs(), dry_run=False)
            r4 = GmailMailTransport(
                environ=config_to_env(gmail_cfg, env),
                approve_fn=deny, opener=opener).send(
                    **send_kwargs(), dry_run=False)
            self.assertFalse(r3["sent"])
            self.assertFalse(r4["sent"])

        # PROOF: SMTP kabhi connect nahi hua, Gmail API kabhi call nahi hui.
        self.assertEqual(FakeSMTP.instances, [])
        self.assertEqual(opener.requests, [])


if __name__ == "__main__":
    unittest.main()
