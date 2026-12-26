"""Sarix intent parser — rule/regex based, Hinglish + Hindi (roman and
some Devanagari) + English. Python 3.12 stdlib only.

Contract (CONTRACT.md lane 6):
    parse(task: str) -> Intent
    Intent = {"intent": str, "slots": dict, "confidence": float, "raw": str}

Intents: file_find, file_rename, mail_draft, web_extract, stop, file_list,
unknown. (file_list is in the lane task; the contract's intent list omits it,
so it is included here and flagged in the lane report.)

Slots per intent:
    file_find    {"query": str} and, when the query looks like a filename
                 with an extension, also {"filename": str}
    file_rename  {"old": str, "new": str}
    mail_draft   {"to": str, "body": str}  (either may be missing)
    web_extract  {"url": str} and optionally {"query": str}
    file_list    {} or {"path": str}
    stop         {}
    unknown      {} ({"negated": True} when a negation was the reason)

Confidence is honest, not decorative:
    0.90-0.97  a full pattern matched with its slots filled
    0.75-0.89  intent verb matched but a slot is missing/ambiguous
    0.50-0.74  weak signal only (bare filename, bare URL, "cancel", ...)
    < 0.50     unknown — no pattern matched (confidence is in the *match*,
               so unknown is deliberately low, not "surely unknown")

Known weak spots (rule-based, no ML):
    - Two-word recipient names in English without a delimiter
      ("draft email to Rahul Sharma kal meeting hai") split after one word;
      Hinglish "... ko" delimiting is exact.
    - Filenames with spaces only work when quoted ("my report.pdf").
    - Negation is a blunt guard ("mat" / "don't" / "do not" -> unknown),
      it does not understand scope ("report mat, summary dhundho").
    - "mail bhejo" (send) is NOT mail_draft: it returns unknown on purpose,
      because silently downgrading a send to a draft would hide intent.
    - Devanagari coverage is a handful of common words, not full Hindi.
"""

from __future__ import annotations

import re

__all__ = ["parse"]

# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------

_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_BARE_DOMAIN_RE = re.compile(
    r"\b(?:www\.)?[a-z0-9][a-z0-9-]*(?:\.[a-z0-9][a-z0-9-]*)+"
    r"(?:/[^\s<>\"']*)?",
    re.IGNORECASE,
)
_FILENAME_RE = re.compile(r"\.[a-z0-9]{1,8}$", re.IGNORECASE)
_EMAIL_RE = re.compile(r"^[\w.+-]+@[\w-]+(?:\.[\w-]+)+$")

# filler words stripped from the edges of extracted slots
_EDGE_FILLER = {
    "please", "pls", "sarix", "karo", "kar", "do", "kardo", "karna",
    "mujhe", "mera", "meri", "mere", "the", "a", "an", "file", "files",
    "फ़ाइल", "फाइल",
}

Intent = dict  # contract shape: {"intent", "slots", "confidence", "raw"}


def _intent(name: str, slots: dict, confidence: float, raw: str) -> dict:
    return {
        "intent": name,
        "slots": slots,
        "confidence": round(float(confidence), 2),
        "raw": raw,
    }


def _clean(text: str) -> str:
    """Trim quotes/punctuation/filler from slot edges, keep inner case."""
    text = text.strip().strip("\"'“”‘’").strip()
    text = text.strip(" ,;:।.!?").strip()
    words = text.split()
    while words and words[0].lower().strip(",") in _EDGE_FILLER:
        words.pop(0)
    while words and words[-1].lower().strip(",.!?") in _EDGE_FILLER:
        words.pop()
    return " ".join(words).strip(" ,;:।.!?").strip("\"'“”‘’").strip()


def _strip_wake(text: str) -> str:
    """Drop a leading 'sarix'/'please' so patterns see the real command."""
    return re.sub(
        r"^(?:sarix|please|pls)[\s,!:]+", "", text.strip(), flags=re.IGNORECASE
    ).strip()


def _extract_url(text: str) -> str | None:
    m = _URL_RE.search(text)
    if m:
        return m.group(0).rstrip(").,;!?\"'")
    m = _BARE_DOMAIN_RE.search(text)
    if m:
        candidate = m.group(0).rstrip(").,;!?\"'")
        # a bare "report.pdf" is a filename, not a domain
        if _FILENAME_RE.search(candidate.split("/")[0]) and "/" not in candidate:
            tld = candidate.rsplit(".", 1)[-1].lower()
            if tld not in {"com", "in", "org", "net", "io", "ai", "co", "gov", "edu"}:
                return None
        return "https://" + candidate
    return None


# --------------------------------------------------------------------------
# stop
# --------------------------------------------------------------------------

_STOP_EXACT = {
    "ruk", "ruko", "ruk jao", "rukja", "ruk ja", "stop", "halt",
    "band karo", "band kar do", "bandh karo", "band kar", "ye band karo",
    "sarix ruk", "sarix stop", "sarix band karo", "sarix ruko",
    "रुक", "रुको", "रुक जाओ", "बंद करो", "बंद कर दो", "रोको",
}


def _parse_stop(text: str, raw: str) -> dict | None:
    low = re.sub(r"\s+", " ", text.lower()).strip(" .!?,;:।")
    low = re.sub(r"\bplease\b", "", low).strip(" .!?,;:।")
    low = re.sub(r"\s+", " ", low)
    if low in _STOP_EXACT:
        return _intent("stop", {}, 0.97, raw)
    if low in {"cancel", "cancel karo", "radd karo"}:
        return _intent("stop", {}, 0.8, raw)  # could mean cancel-something
    # leading stop phrase followed by more words: "ruk, report mat dhundho"
    if re.match(
        r"^(?:sarix[\s,]+)?(?:ruk jao|ruk|stop|रुक जाओ|रुक|रुको)[\s,!]+",
        low,
    ):
        return _intent("stop", {}, 0.9, raw)
    # short "... band karo" with no other intent noun in it
    if re.search(r"\b(?:band|bandh) kar(?:o| do)?\b", low) or "बंद करो" in low:
        if len(low.split()) <= 4 and not re.search(
            r"\b(?:file|mail|email|website)\b", low
        ):
            return _intent("stop", {}, 0.9, raw)
    return None


# --------------------------------------------------------------------------
# file_rename
# --------------------------------------------------------------------------

_TOKEN = r"""(?:"[^"]+"|'[^']+'|\S+)"""

_RENAME_PATTERNS = [
    # rename [file] OLD to NEW
    re.compile(
        rf"\brename\s+(?:the\s+)?(?:file\s+)?({_TOKEN})\s+to\s+({_TOKEN})",
        re.IGNORECASE,
    ),
    # naam badlo OLD se NEW / file ka naam badal do OLD se NEW
    re.compile(
        rf"\bnaam\s+badal(?:o| do|na)?\s+({_TOKEN})\s+se\s+({_TOKEN})",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\bnaam\s+badlo\s+({_TOKEN})\s+se\s+({_TOKEN})", re.IGNORECASE
    ),
    # OLD ka naam badal ke/kar/karke NEW [karo/do/rakho]
    re.compile(
        rf"({_TOKEN})\s+ka\s+naam\s+badal\s*(?:ke|kar|karke)?\s+({_TOKEN})",
        re.IGNORECASE,
    ),
    # OLD ko rename karke/kar NEW
    re.compile(
        rf"({_TOKEN})\s+ko\s+rename\s*(?:karke|kar|karo)?\s+({_TOKEN})",
        re.IGNORECASE,
    ),
    # OLD se NEW naam badlo
    re.compile(
        rf"({_TOKEN})\s+se\s+({_TOKEN})\s+(?:ka\s+)?naam\s+badl",
        re.IGNORECASE,
    ),
    # rename karo OLD se/to NEW
    re.compile(
        rf"\brename\s+(?:karo|kar do)\s+({_TOKEN})\s+(?:se|to)\s+({_TOKEN})",
        re.IGNORECASE,
    ),
    # OLD ka naam NEW karo/do/rakho (no "badlo")
    re.compile(
        rf"({_TOKEN})\s+ka\s+naam\s+({_TOKEN})\s+(?:karo|kar do|rakho)\b",
        re.IGNORECASE,
    ),
    # Devanagari: नाम बदलो OLD से NEW / OLD का नाम बदलकर NEW
    re.compile(rf"नाम\s+बदलो\s+({_TOKEN})\s+से\s+({_TOKEN})"),
    re.compile(rf"({_TOKEN})\s+का\s+नाम\s+बदल(?:कर|के)?\s+({_TOKEN})"),
]
_RENAME_NO_TO = re.compile(
    rf"\brename\s+(?:file\s+)?({_TOKEN})\s+({_TOKEN})", re.IGNORECASE
)


def _parse_rename(text: str, raw: str) -> dict | None:
    for pattern in _RENAME_PATTERNS:
        m = pattern.search(text)
        if m:
            old, new = _clean(m.group(1)), _clean(m.group(2))
            if old and new:
                return _intent(
                    "file_rename", {"old": old, "new": new}, 0.95, raw
                )
    m = _RENAME_NO_TO.search(text)
    if m:
        old, new = _clean(m.group(1)), _clean(m.group(2))
        # only trust the no-"to" form when both sides look like filenames
        if not old or not new:
            return _intent("file_rename", {}, 0.65, raw)
        if _FILENAME_RE.search(old) and _FILENAME_RE.search(new):
            return _intent("file_rename", {"old": old, "new": new}, 0.7, raw)
        return _intent("file_rename", {"old": old, "new": new}, 0.55, raw)
    if re.search(r"\b(?:rename|naam\s+badl)", text, re.IGNORECASE) or (
        "नाम बदल" in text
    ):
        return _intent("file_rename", {}, 0.65, raw)
    return None


# --------------------------------------------------------------------------
# mail_draft
# --------------------------------------------------------------------------

_MAIL_WORD = r"(?:mail|email|e-mail|मेल|ईमेल)"
_DRAFT_WORD = r"(?:draft|likho|likhna|banao|bana do|tayyar karo|taiyar karo|ड्राफ्ट|लिखो|बनाओ)"


def _mail_result(to: str, body: str, raw: str) -> dict:
    slots: dict = {}
    to, body = _clean(to), _clean(re.sub(r"^(?:ki|that|saying|about)\b\s*", "", body.strip(), flags=re.IGNORECASE))
    if to:
        slots["to"] = to
    if body:
        slots["body"] = body
    confidence = 0.95 if to and body else 0.9 if to else 0.78
    return _intent("mail_draft", slots, confidence, raw)


def _parse_mail(text: str, raw: str) -> dict | None:
    # mail draft karo RAHUL ko BODY / mail likho RAHUL ko BODY
    m = re.search(
        rf"\b{_MAIL_WORD}\s+(?:draft\s+)?(?:karo|kar do|likho|banao)?\s*"
        rf"(.+?)\s+ko\s+(.+)$",
        text,
        re.IGNORECASE,
    )
    if m and re.search(rf"\b{_DRAFT_WORD}\b|draft", text, re.IGNORECASE):
        return _mail_result(m.group(1), m.group(2), raw)
    # draft [a/an] mail/email to TO [saying|about|:] BODY
    m = re.search(
        rf"\bdraft\s+(?:a\s+|an\s+)?{_MAIL_WORD}\s+to\s+(\S+)"
        rf"(?:\s+(?:saying|about)\s+|\s*:\s*|\s+)?(.*)$",
        text,
        re.IGNORECASE,
    )
    if m:
        return _mail_result(m.group(1), m.group(2), raw)
    # TO ko mail draft karo [ki] BODY / TO ko mail likho BODY
    m = re.search(
        rf"^(.+?)\s+ko\s+(?:ek\s+|a\s+|an\s+)?{_MAIL_WORD}\s+(?:draft\s+karo|draft|likho|banao|tayyar karo)"
        rf"\s*(?:ki\s+)?(.*)$",
        text,
        re.IGNORECASE,
    )
    if m:
        return _mail_result(m.group(1), m.group(2), raw)
    # Devanagari: मेल ड्राफ्ट करो राहुल को BODY
    m = re.search(rf"{_MAIL_WORD}\s+ड्राफ्ट\s+करो\s+(.+?)\s+को\s+(.+)$", text)
    if m:
        return _mail_result(m.group(1), m.group(2), raw)
    # Devanagari: राहुल को मेल ड्राफ्ट करो BODY
    m = re.search(
        rf"^(.+?)\s+को\s+(?:एक\s+)?{_MAIL_WORD}\s+(?:ड्राफ्ट\s+करो|लिखो|बनाओ)"
        rf"\s*(?:कि\s+)?(.*)$",
        text,
    )
    if m:
        return _mail_result(m.group(1), m.group(2), raw)
    # bare draft verb + mail word, no slots extractable
    if re.search(rf"\b{_MAIL_WORD}\b", text, re.IGNORECASE) and re.search(
        rf"\b{_DRAFT_WORD}\b", text, re.IGNORECASE
    ):
        return _intent("mail_draft", {}, 0.78, raw)
    return None


# --------------------------------------------------------------------------
# web_extract
# --------------------------------------------------------------------------

_EXTRACT_WORD = (
    r"(?:nikalo|nikalna|nikaalo|extract|scrape|fetch|le aao|uthao|निकालो)"
)


def _parse_web(text: str, raw: str) -> dict | None:
    url = _extract_url(text)
    has_extract = bool(
        re.search(rf"\b{_EXTRACT_WORD}\b", text, re.IGNORECASE)
    ) or "निकालो" in text
    has_web_noun = bool(
        re.search(r"\b(?:website|web|site|url|link|वेबसाइट)\b", text, re.IGNORECASE)
    )
    if url and not has_extract:
        # bare URL, or "website kholo <url>" (open != extract): weak only
        return _intent("web_extract", {"url": url}, 0.5, raw)
    if not has_extract or not (url or has_web_noun):
        # "fetch report file" / "data nikalo" alone: not clearly web
        return None
    slots: dict = {}
    if url:
        slots["url"] = url
    # optional query: "extract price from URL" / "website se price nikalo URL"
    q = re.search(r"\bextract\s+(.+?)\s+from\b", text, re.IGNORECASE)
    if not q:
        q = re.search(
            r"\b(?:se|से)\s+(.+?)\s+(?:nikalo|निकालो)(?:\s|$)",
            text,
            re.IGNORECASE,
        )
    if q:
        query = _clean(q.group(1))
        if query and query.lower() not in {"data", "डेटा", "info", "information"}:
            slots["query"] = query
    confidence = 0.95 if url else 0.8
    return _intent("web_extract", slots, confidence, raw)


# --------------------------------------------------------------------------
# file_list
# --------------------------------------------------------------------------

def _parse_list(text: str, raw: str) -> dict | None:
    low = text.lower()
    # list/show/display [all] files [in PATH]
    m = re.search(
        r"\b(?:list|show|display)\s+(?:me\s+)?(?:all\s+)?(?:the\s+)?files?"
        r"(?:\s+in\s+(.+))?$",
        text,
        re.IGNORECASE,
    )
    if m:
        slots = {"path": _clean(m.group(1))} if m.group(1) and _clean(m.group(1)) else {}
        return _intent("file_list", slots, 0.95, raw)
    # [PATH ki/me] saari files dikhao / files dikhao
    m = re.search(
        r"^(?:(.+?)\s+(?:ki|me|mein|में)\s+)?"
        r"(?:saari\s+|sari\s+|sab\s+)?(?:files?|फ़ाइलें|फाइलें|फ़ाइल|फाइल)\s+"
        r"(?:dikhao|dikha do|dikhana|list karo|दिखाओ)(?:\s|$)",
        text,
        re.IGNORECASE,
    )
    if m:
        slots = {}
        if m.group(1) and _clean(m.group(1)):
            slots["path"] = _clean(m.group(1))
        return _intent("file_list", slots, 0.92, raw)
    if re.search(r"\b(?:folder|directory)\s+(?:me|mein)\s+kya\b", low):
        return _intent("file_list", {}, 0.75, raw)
    m = re.match(r"^(?:ls|dir)(?:\s+(.+))?$", text.strip(), re.IGNORECASE)
    if m:
        slots = {"path": _clean(m.group(1))} if m.group(1) else {}
        return _intent("file_list", slots, 0.85, raw)
    return None


# --------------------------------------------------------------------------
# file_find
# --------------------------------------------------------------------------

_FIND_WORD = r"(?:dhundho|dhoondho|dhundhna|dhundh do|dhoondh|khojo|search karo|ढूंढो|ढूँढो|खोजो)"


def _find_result(query: str, confidence: float, raw: str) -> dict:
    query = _clean(query)
    # "report file" -> "report", but keep a real filename intact
    if query.lower().endswith(" file") and not _FILENAME_RE.search(query):
        query = query[: -len(" file")].strip()
    if not query:
        return _intent("file_find", {}, min(confidence, 0.65), raw)
    slots: dict = {"query": query}
    if _FILENAME_RE.search(query) and " " not in query:
        slots["filename"] = query
    return _intent("file_find", slots, confidence, raw)


def _parse_find(text: str, raw: str) -> dict | None:
    # find/search/locate [for] [the] [file] QUERY
    m = re.search(
        r"\b(?:find|search|locate)\s+(?:for\s+)?(?:the\s+)?(?:file\s+)?(.+)$",
        text,
        re.IGNORECASE,
    )
    if m:
        return _find_result(m.group(1), 0.95, raw)
    # where is QUERY / QUERY kahan hai
    m = re.search(r"\bwhere\s+is\s+(?:the\s+)?(?:file\s+)?(.+)$", text, re.IGNORECASE)
    if m:
        return _find_result(m.group(1), 0.85, raw)
    m = re.search(r"^(.+?)\s+(?:kahan|kahaan)\s+hai\b", text, re.IGNORECASE)
    if m:
        return _find_result(m.group(1), 0.85, raw)
    # file dhundho QUERY / dhundho QUERY
    m = re.search(
        rf"^(?:file\s+|फ़ाइल\s+|फाइल\s+)?{_FIND_WORD}\s+(.+)$", text, re.IGNORECASE
    )
    if m:
        return _find_result(m.group(1), 0.92, raw)
    # QUERY [file] dhundho / QUERY ko dhundho
    m = re.search(rf"^(.+?)\s+(?:ko\s+)?{_FIND_WORD}(?:\s|$|[.!?])", text, re.IGNORECASE)
    if m:
        return _find_result(m.group(1), 0.95, raw)
    # QUERY file dikhao -> find-ish (plain "photo dikhao" stays unknown)
    m = re.search(r"^(.+?)\s+file\s+(?:dikhao|dikha do)\b", text, re.IGNORECASE)
    if m:
        return _find_result(m.group(1), 0.75, raw)
    # bare filename alone is a weak find signal
    stripped = text.strip().strip("\"'")
    if " " not in stripped and _FILENAME_RE.search(stripped):
        return _find_result(stripped, 0.5, raw)
    return None


# --------------------------------------------------------------------------
# entry point
# --------------------------------------------------------------------------

_NEGATION_RE = re.compile(
    r"(?:\bmat\b|\bdon't\b|\bdo not\b|\bnever\b|मत\s)", re.IGNORECASE
)


def parse(task: str) -> Intent:
    """Parse one task string into an Intent dict. Never raises on str input."""
    raw = task if isinstance(task, str) else ""
    text = re.sub(r"\s+", " ", raw).strip()
    if not text:
        return _intent("unknown", {}, 0.0, raw)

    # stop first: a kill command must win over everything else in the line
    result = _parse_stop(text, raw)
    if result:
        return result

    body = _strip_wake(text)

    # blunt negation guard: "report mat dhundho" must not become a find
    if _NEGATION_RE.search(body):
        return _intent("unknown", {"negated": True}, 0.4, raw)

    for parser in (_parse_rename, _parse_mail, _parse_web, _parse_list, _parse_find):
        result = parser(body, raw)
        if result:
            return result

    return _intent("unknown", {}, 0.2, raw)
