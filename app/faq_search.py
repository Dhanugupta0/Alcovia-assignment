import re

from .authorization import Access
from .schemas import FAQView

# Apply the same vocabulary to queries and questions. Keep policy text verbatim.
ALIASES = {
    "refund": r"money back|reimbursements?|refunds",
    "reschedule": r"reschedul(?:ed|ing|es)|postpone|move|rebook|shift|minimum notice",
    "duration": r"how long|length|lasts?",
    "miss": r"misses|missed|missing|no show",
    "contact": r"reach|message|talk to|reply|respond",
    "pause": r"paused|freeze|suspend|on hold|take a break",
    "programme": r"program|enroll?ment|joining",
    "discount": r"discounts",
    "protected": r"privacy|private|secure|protection|protect|who can (?:see|view|access)",
    "application": r"applications|admissions",
    "payment": r"payments|pay|upi|instal+ments?",
    "university": r"college|universities",
    "track": r"tracked|tracking",
    "session": r"sessions|one on ones?|1 on 1s?",
    "mentor": r"mentors|mentoring",
    "workshop": r"workshops",
    "saturday": r"saturdays",
    "sibling": r"siblings|second child",
    "report": r"reports",
    "certificate": r"certificates",
    "checkin": r"check ins?|checkins",
    "whatsapp": r"whats app",
    "escalation": r"escalations",
    "hours": r"timings|opening times",
    "cancel": r"cancellation|cancelling|canceling",
    "fail": r"fails|failed|failure|declined",
    "change": r"switch|replace|replacement|modify",
    "recording": r"recordings|recorded|replay|record",
    "capacity": r"how many (?:students|people|participants)|class size|group size",
}
# Matching one of these words alone doesn't establish what the user is asking.
CONTEXT = set(
    """
a an the what which where when why who how is are can will do does i my me we you
they to of for from on in at with it there if and or about get have has please tell
could would may your our
student students parent parents mentor coach session programme policy discount
change data alcovia support hours often happens accepted held methods offer help long
""".split()
)


# A topic match alone cannot justify an answer to a different operation.
# For example, a page on downloading the app does not cover password resets.
REQUIRED_TERMS = {
    "cancel",
    "fail",
    "change",
    "delete",
    "remove",
    "reset",
    "recover",
    "transfer",
    "reschedule",
    "refund",
    "pause",
    "download",
    "miss",
    "capacity",
    "recording",
}


def terms(text):
    text = text.casefold().replace("’", "'").replace("what's", "what is")
    text = " ".join(re.findall(r"[a-z0-9]+", text))
    for canonical, pattern in ALIASES.items():
        text = re.sub(rf"\b(?:{pattern})\b", canonical, text)
    words = set(text.split())
    if "support" in words and words & {"days", "when", "open", "available"}:
        words.add("hours")
    if "data" in words and words & {"see", "view", "access", "visible"}:
        words.add("protected")
    if {"push", "session", "back"} <= words:
        words.add("reschedule")
    if {"change", "session"} <= words:
        words.remove("change")
        words.add("reschedule")
    if {"coach", "checkin", "duration"} <= words:
        words.add("session")
    return words


# A lone broad keyword needs context. Compare the remaining words against
# both the question and the answer so that unrelated objects don't match.
BROAD = {"workshop", "app", "reschedule", "pause", "refund", "miss"}
POLICY_CUES = set(
    "alcovia programme session mentor policy policies terms rules limit limits notice "
    "period timeline window deadline duration when schedule date dates time times hours "
    "days weeks".split()
)


def matches_scope(query, question, topics, answer):
    requested = query & REQUIRED_TERMS
    evidence = question | terms(answer)
    if not requested <= evidence:
        return False
    # The question may quote an obsolete limit. Keep the current policy eligible.
    if len(topics) == 1 and topics <= BROAD and not query & POLICY_CUES:
        return query <= CONTEXT | evidence
    return True


def search_faqs(access: Access, args):
    latest = {}
    for faq in access.visible_faqs():
        key = " ".join(faq["question"].casefold().split())
        if key not in latest or faq["updated_at"] > latest[key]["updated_at"]:
            latest[key] = faq

    # Independent policy questions need not be answered by the same FAQ.
    queries = [terms(part) for part in re.split(r"\b(?:and|or)\b", args.query, flags=re.I)]
    if len(queries) > 1 and not all(q & REQUIRED_TERMS for q in queries):
        queries = [terms(args.query)]
    results = {}
    for query in queries:
        for faq in rank(query, latest.values()):
            results[faq["faq_id"]] = FAQView.model_validate(faq)
    return {"results": list(results.values())}


def rank(query, faqs):
    # A timetable cannot answer a price question. The dataset has no fee schedule.
    if query & {"cost", "price", "fee", "fees", "pricing"} and not query & {
        "payment",
        "refund",
        "discount",
    }:
        return []

    ranked = []
    for faq in faqs:
        question = terms(faq["question"])
        shared = query & question
        topics = shared - CONTEXT
        # Generic terms like "mentor" or "discount" alone would give false matches.
        specific_pair = any(
            pair <= shared
            for pair in (
                {"change", "mentor"},
                {"support", "hours"},
                {"data", "student"},
                {"coach", "discount"},
            )
        )
        if query == question:
            return [faq]
        if {"alcovia", "programme"} <= question and query <= CONTEXT:
            specific_pair = "alcovia" in query and ("what" in query or "programme" in query)
        if not topics and not specific_pair:
            continue
        if not matches_scope(query, question, topics, faq["answer"]):
            continue
        if topics == {"duration"}:
            if not shared & {"mentor", "session"} or query & {"change", "reschedule"}:
                continue
        if topics == {"contact"} and "coach" not in shared:
            continue
        score = (len(topics) + int(specific_pair), len(shared))
        ranked.append((score, faq))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [faq for _, faq in ranked]
