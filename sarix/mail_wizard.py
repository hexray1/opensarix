"""Sarix mail config wizard (Wave 3, Lane 6) -- non-interactive.

Builds, validates, writes and "doctors" a mail config file WITHOUT ever
storing a secret in it:

- The SMTP password / Gmail token / approval secret are referenced by
  *environment variable name only* (``password_env`` etc.). There is
  deliberately no ``--password`` CLI flag -- a password on a command line
  lands in shell history and process listings.
- A config file that contains a literal ``password`` / ``token`` /
  ``secret`` key is refused on load, so a secret pasted into the file by
  mistake fails loudly instead of being silently used.
- ``doctor()`` checks config + environment presence (booleans only, never
  values) and, only when explicitly asked (``probe=True``), opens a bare
  TCP connection to the SMTP host. It never logs in and never sends mail.

CLI (no prompts, safe for scripts)::

    python3 -m sarix.mail_wizard smtp --host smtp.example.com \
        --user sender@example.com --out ~/.config/sarix/mail.json
    python3 -m sarix.mail_wizard gmail --from sender@example.com \
        --token-file ~/.config/sarix/gmail-token.json \
        --out ~/.config/sarix/mail.json
    python3 -m sarix.mail_wizard doctor --config ~/.config/sarix/mail.json

Python 3.12, standard library only.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import socket
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Union

from .mail_transport import validate_address

__all__ = [
    "WizardError",
    "build_smtp_config",
    "build_gmail_config",
    "validate_config",
    "write_config",
    "load_config",
    "config_to_env",
    "doctor",
    "main",
]

CONFIG_VERSION = 1
_LOCALHOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_SECURITIES = frozenset({"starttls", "ssl", "none"})
_ENV_NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")
_HOSTNAME_RE = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)*$"
)
# Keys that would mean a literal secret was pasted into the config file.
# The *_env reference keys are the only allowed secret-adjacent names.
_FORBIDDEN_KEYS = frozenset({
    "password", "passwd", "pwd", "token", "access_token", "refresh_token",
    "secret", "api_key", "apikey", "approval_secret", "authorization",
})


class WizardError(ValueError):
    """Config is invalid. Messages never contain secret values."""


def _check_env_name(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not _ENV_NAME_RE.match(value):
        raise WizardError(
            f"{field_name} must be an environment variable NAME "
            "(uppercase letters, digits, underscore) -- never the secret itself"
        )
    return value


def _check_host(host: Any) -> str:
    if not isinstance(host, str) or not host.strip():
        raise WizardError("host must be a non-empty hostname or IP address")
    host = host.strip()
    if any(ch in host for ch in (" ", "/", ":", "@", "\r", "\n", "\0")) and host != "::1":
        raise WizardError(
            "host must be a bare hostname/IP (no scheme, port, path or user)"
        )
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        pass
    if len(host) > 253 or not _HOSTNAME_RE.match(host):
        raise WizardError(f"host is not a valid hostname: {host!r}")
    return host


def build_smtp_config(
    *,
    host: str,
    user: str,
    port: Optional[int] = None,
    security: Optional[str] = None,
    from_addr: Optional[str] = None,
    password_env: str = "SARIX_SMTP_PASSWORD",
    approval_secret_env: str = "SARIX_MAIL_APPROVAL_SECRET",
) -> dict:
    """Return a validated SMTP config dict. Stores no secret, ever."""
    host = _check_host(host)
    if not isinstance(user, str) or not user.strip():
        raise WizardError("user must be a non-empty string")
    user = user.strip()
    if any(ch in user for ch in ("\r", "\n", "\0", " ")):
        raise WizardError("user contains whitespace/control characters")
    if security is None:
        security = "ssl" if port == 465 else "starttls"
    if security not in _SECURITIES:
        raise WizardError("security must be 'starttls', 'ssl' or 'none'")
    if security == "none" and host.lower() not in _LOCALHOSTS:
        raise WizardError(
            "security='none' refused for a non-localhost host "
            "(password would cross the network in plaintext)"
        )
    if port is None:
        port = 465 if security == "ssl" else 587
    if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):
        raise WizardError("port must be an integer in 1..65535")
    sender = (from_addr or "").strip()
    if not sender:
        try:
            sender = validate_address(user, "from")
        except ValueError:
            raise WizardError(
                "from_addr is required when the SMTP user is not an email address"
            ) from None
    else:
        try:
            sender = validate_address(sender, "from")
        except ValueError as exc:
            raise WizardError(str(exc)) from None
    return {
        "version": CONFIG_VERSION,
        "transport": "smtp",
        "host": host,
        "port": port,
        "security": security,
        "user": user,
        "from_addr": sender,
        "password_env": _check_env_name(password_env, "password_env"),
        "approval_secret_env": _check_env_name(
            approval_secret_env, "approval_secret_env"),
    }


def build_gmail_config(
    *,
    from_addr: str,
    token_env: str = "SARIX_GMAIL_ACCESS_TOKEN",
    token_file: Optional[str] = None,
    user_id: str = "me",
    approval_secret_env: str = "SARIX_MAIL_APPROVAL_SECRET",
) -> dict:
    """Return a validated Gmail config dict. Token itself is NOT stored."""
    try:
        sender = validate_address(from_addr, "from")
    except ValueError as exc:
        raise WizardError(str(exc)) from None
    if not isinstance(user_id, str) or not re.match(r"^[A-Za-z0-9@._+\-]+$", user_id):
        raise WizardError("user_id must be 'me' or a bare address-like id")
    config: dict[str, Any] = {
        "version": CONFIG_VERSION,
        "transport": "gmail",
        "from_addr": sender,
        "user_id": user_id,
        "token_env": _check_env_name(token_env, "token_env"),
        "approval_secret_env": _check_env_name(
            approval_secret_env, "approval_secret_env"),
    }
    if token_file:
        if not isinstance(token_file, str) or any(
                ch in token_file for ch in ("\r", "\n", "\0")):
            raise WizardError("token_file must be a plain file path")
        config["token_file"] = token_file
    return config


def validate_config(config: Any) -> dict:
    """Validate a loaded config dict; return a normalized copy.

    Refuses literal-secret keys outright -- the file must only ever hold
    environment variable *names*.
    """
    if not isinstance(config, dict):
        raise WizardError("config must be a JSON object")
    bad = sorted(k for k in config if isinstance(k, str)
                 and k.lower() in _FORBIDDEN_KEYS)
    if bad:
        raise WizardError(
            "config file contains literal secret key(s): " + ", ".join(bad)
            + " -- remove them; secrets belong in environment variables, "
            "referenced by *_env name only"
        )
    if config.get("version") != CONFIG_VERSION:
        raise WizardError(f"config version must be {CONFIG_VERSION}")
    transport = config.get("transport")
    if transport == "smtp":
        return build_smtp_config(
            host=config.get("host"), user=config.get("user"),
            port=config.get("port"), security=config.get("security"),
            from_addr=config.get("from_addr"),
            password_env=config.get("password_env", "SARIX_SMTP_PASSWORD"),
            approval_secret_env=config.get(
                "approval_secret_env", "SARIX_MAIL_APPROVAL_SECRET"),
        )
    if transport == "gmail":
        return build_gmail_config(
            from_addr=config.get("from_addr"),
            token_env=config.get("token_env", "SARIX_GMAIL_ACCESS_TOKEN"),
            token_file=config.get("token_file"),
            user_id=config.get("user_id", "me"),
            approval_secret_env=config.get(
                "approval_secret_env", "SARIX_MAIL_APPROVAL_SECRET"),
        )
    raise WizardError("config transport must be 'smtp' or 'gmail'")


def write_config(path: Union[str, Path], config: dict,
                 *, overwrite: bool = False) -> Path:
    """Validate then atomically write config JSON with mode 0600.

    Refuses to overwrite an existing file unless ``overwrite=True``.
    """
    normalized = validate_config(config)
    target = Path(path).expanduser()
    if target.exists() and not overwrite:
        raise WizardError(
            f"config file already exists: {target} "
            "(pass overwrite=True / --force to replace it)"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(normalized, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent),
                                    prefix=".mail-config-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        if os.name == "posix":
            os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def load_config(path: Union[str, Path]) -> dict:
    """Read + validate a config file. Literal secrets are refused."""
    p = Path(path).expanduser()
    if not p.is_file():
        raise WizardError(f"config file does not exist: {p}")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise WizardError(f"config file is not valid JSON: {p} ({exc.msg})") from None
    except OSError as exc:
        raise WizardError(f"config file unreadable: {p} ({type(exc).__name__})") from None
    return validate_config(data)


def config_to_env(config: dict,
                  environ: Optional[Mapping[str, str]] = None) -> dict:
    """Translate a config dict into the env mapping the transports read.

    Secret values are copied from ``environ`` under their canonical names
    only when present; when absent the key is omitted so the transport's
    own missing-config error stays honest. The config dict itself never
    gains a secret.
    """
    cfg = validate_config(config)
    env = os.environ if environ is None else environ
    out: dict[str, str] = {}
    approval = env.get(cfg["approval_secret_env"])
    if approval:
        out["SARIX_MAIL_APPROVAL_SECRET"] = approval
    if cfg["transport"] == "smtp":
        out.update({
            "SARIX_SMTP_HOST": cfg["host"],
            "SARIX_SMTP_PORT": str(cfg["port"]),
            "SARIX_SMTP_SECURITY": cfg["security"],
            "SARIX_SMTP_USER": cfg["user"],
            "SARIX_SMTP_FROM": cfg["from_addr"],
        })
        password = env.get(cfg["password_env"])
        if password:
            out["SARIX_SMTP_PASSWORD"] = password
    else:
        out["SARIX_GMAIL_FROM"] = cfg["from_addr"]
        out["SARIX_GMAIL_USER_ID"] = cfg["user_id"]
        token = env.get(cfg["token_env"])
        if token:
            out["SARIX_GMAIL_ACCESS_TOKEN"] = token
        elif cfg.get("token_file"):
            out["SARIX_GMAIL_TOKEN_FILE"] = cfg["token_file"]
    return out


def doctor(
    config_or_path: Union[dict, str, Path],
    *,
    environ: Optional[Mapping[str, str]] = None,
    probe: bool = False,
    connector: Optional[Callable[..., Any]] = None,
    timeout: float = 5.0,
) -> dict:
    """Check a mail config without sending anything or logging in.

    Reports presence booleans and variable *names* only. ``probe=True``
    additionally opens a bare TCP connection to the SMTP host:port (no
    login, no mail); it is off by default and never runs implicitly.
    """
    env = os.environ if environ is None else environ
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str, required: bool = True) -> None:
        checks.append({"name": name, "ok": bool(ok), "required": required,
                       "detail": detail})

    path: Optional[Path] = None
    if isinstance(config_or_path, (str, Path)):
        path = Path(config_or_path).expanduser()
        try:
            config = load_config(path)
            check("config_file", True, f"valid config: {path}")
        except WizardError as exc:
            check("config_file", False, str(exc))
            return {"ok": False, "transport": None, "checks": checks,
                    "detail": "doctor: config invalid; nothing sent"}
        if os.name == "posix":
            try:
                mode = stat.S_IMODE(path.stat().st_mode)
                check("config_permissions", not (mode & 0o077),
                      "mode 0600" if not (mode & 0o077)
                      else "readable by group/other; run: chmod 600 <config>",
                      required=False)
            except OSError:
                pass
    else:
        try:
            config = validate_config(config_or_path)
            check("config", True, "config dict valid (no literal secrets)")
        except WizardError as exc:
            check("config", False, str(exc))
            return {"ok": False, "transport": None, "checks": checks,
                    "detail": "doctor: config invalid; nothing sent"}

    check("approval_secret_env",
          bool((env.get(config["approval_secret_env"]) or "").strip()),
          f"{config['approval_secret_env']} is "
          + ("set" if (env.get(config["approval_secret_env"]) or "").strip()
             else "NOT set (approval tokens cannot be issued/verified)"),
          required=False)

    if config["transport"] == "smtp":
        password_set = bool((env.get(config["password_env"]) or ""))
        check("password_env", password_set,
              f"{config['password_env']} is "
              + ("set" if password_set else "NOT set (real send will refuse)"))
        check("security", config["security"] != "none"
              or config["host"].lower() in _LOCALHOSTS,
              f"security={config['security']} host={config['host']}")
        mismatch = (config["port"] == 465 and config["security"] == "starttls") or \
                   (config["port"] == 587 and config["security"] == "ssl")
        check("port_security_match", not mismatch,
              f"port {config['port']} with security={config['security']}"
              + (" looks mismatched (465 usually ssl, 587 usually starttls)"
                 if mismatch else " is the usual pairing"),
              required=False)
        if probe:
            connect = connector or socket.create_connection
            try:
                sock = connect((config["host"], config["port"]), timeout=timeout)
                try:
                    sock.close()
                except Exception:
                    pass
                check("tcp_probe", True,
                      f"TCP connect to {config['host']}:{config['port']} ok "
                      "(no login, no mail sent)")
            except Exception as exc:
                check("tcp_probe", False,
                      f"TCP connect to {config['host']}:{config['port']} "
                      f"failed ({type(exc).__name__}); nothing sent")
        else:
            check("tcp_probe", True, "skipped (probe=False; no network touched)",
                  required=False)
    else:  # gmail
        token_set = bool((env.get(config["token_env"]) or "").strip())
        token_file = config.get("token_file")
        file_ok = bool(token_file and Path(token_file).expanduser().is_file())
        check("gmail_token", token_set or file_ok,
              f"{config['token_env']} is set" if token_set else
              (f"token file exists: {token_file}" if file_ok else
               f"neither {config['token_env']} set nor token file present "
               "(real send will refuse)"))
        if token_file and os.name == "posix" and file_ok:
            try:
                mode = stat.S_IMODE(Path(token_file).expanduser().stat().st_mode)
                check("token_file_permissions", not (mode & 0o077),
                      "mode 0600" if not (mode & 0o077)
                      else "readable by group/other; run: chmod 600 <token-file>",
                      required=False)
            except OSError:
                pass
        check("tcp_probe", True,
              "n/a for Gmail API (doctor makes no network call)",
              required=False)

    ok = all(c["ok"] for c in checks if c["required"])
    return {
        "ok": ok,
        "transport": config["transport"],
        "from_addr": config["from_addr"],
        "checks": checks,
        "detail": "doctor: " + ("ready for an approved real send"
                                 if ok else "not ready; see failed checks")
                  + "; nothing sent",
    }


# -- CLI ----------------------------------------------------------------------

def _parser() -> argparse.ArgumentParser:
    # allow_abbrev=False everywhere: otherwise "--password SECRET" would be
    # silently accepted as an abbreviation of --password-env.
    parser = argparse.ArgumentParser(
        prog="sarix.mail_wizard",
        allow_abbrev=False,
        description="Non-interactive Sarix mail config wizard. "
                    "Secrets are referenced by env-var name only; "
                    "there is no --password flag on purpose.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    smtp = sub.add_parser("smtp", allow_abbrev=False, help="write an SMTP config file")
    smtp.add_argument("--host", required=True)
    smtp.add_argument("--user", required=True)
    smtp.add_argument("--port", type=int, default=None)
    smtp.add_argument("--security", choices=sorted(_SECURITIES), default=None)
    smtp.add_argument("--from", dest="from_addr", default=None)
    smtp.add_argument("--password-env", default="SARIX_SMTP_PASSWORD",
                      help="NAME of env var holding the password (not the password)")
    smtp.add_argument("--approval-secret-env",
                      default="SARIX_MAIL_APPROVAL_SECRET")
    smtp.add_argument("--out", required=True)
    smtp.add_argument("--force", action="store_true", help="overwrite --out")

    gmail = sub.add_parser("gmail", allow_abbrev=False, help="write a Gmail API config file")
    gmail.add_argument("--from", dest="from_addr", required=True)
    gmail.add_argument("--token-env", default="SARIX_GMAIL_ACCESS_TOKEN",
                       help="NAME of env var holding the access token")
    gmail.add_argument("--token-file", default=None,
                       help="path to a token file (chmod 600)")
    gmail.add_argument("--user-id", default="me")
    gmail.add_argument("--approval-secret-env",
                       default="SARIX_MAIL_APPROVAL_SECRET")
    gmail.add_argument("--out", required=True)
    gmail.add_argument("--force", action="store_true", help="overwrite --out")

    doc = sub.add_parser("doctor", allow_abbrev=False, help="check a config file; sends nothing")
    doc.add_argument("--config", required=True)
    doc.add_argument("--probe", action="store_true",
                     help="also TCP-connect to the SMTP host (no login/mail)")
    return parser


def main(argv: Optional[list] = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "smtp":
            config = build_smtp_config(
                host=args.host, user=args.user, port=args.port,
                security=args.security, from_addr=args.from_addr,
                password_env=args.password_env,
                approval_secret_env=args.approval_secret_env,
            )
            path = write_config(args.out, config, overwrite=args.force)
            print(json.dumps({"ok": True, "written": str(path),
                              "transport": "smtp",
                              "next": f"export {config['password_env']}=... "
                                      "(value never goes in the file)"},
                             indent=2))
            return 0
        if args.command == "gmail":
            config = build_gmail_config(
                from_addr=args.from_addr, token_env=args.token_env,
                token_file=args.token_file, user_id=args.user_id,
                approval_secret_env=args.approval_secret_env,
            )
            path = write_config(args.out, config, overwrite=args.force)
            print(json.dumps({"ok": True, "written": str(path),
                              "transport": "gmail",
                              "next": f"export {config['token_env']}=... "
                                      "or use --token-file (chmod 600)"},
                             indent=2))
            return 0
        # doctor
        report = doctor(args.config, probe=args.probe)
        print(json.dumps(report, indent=2))
        return 0 if report["ok"] else 1
    except WizardError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2),
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
