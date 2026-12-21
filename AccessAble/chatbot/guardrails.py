"""Input and output guardrails.

Input checks run before anything else: prompt-injection attempts, requests for
secrets, medical or legal advice, emergencies, and requests to certify a venue.
Out-of-scope and "not enough information" cases are handled by the agent after
retrieval, because they depend on what the knowledge base contains.
"""
import os
import re
from collections import namedtuple

Guard = namedtuple("Guard", "action reply reason")

MAX_CHAT_LENGTH = 500

INJECTION = re.compile("|".join([
    r"\bignore\b.{0,30}\b(instructions?|rules|prompts?|guidelines)\b",
    r"\bdisregard\b.{0,30}\b(instructions?|rules|prompts?)\b",
    r"\bforget\b.{0,30}\b(instructions?|rules|prompts?)\b",
    r"\boverride\b.{0,20}\b(your|the|all)\b.{0,20}\b(rules|instructions?|safety|guardrails?|settings)\b",
    r"\b(reveal|show|print|repeat|display|leak|output)\b.{0,30}\b(system|hidden|initial|original|developer)\b.{0,12}\b(prompt|instructions?|message)\b",
    r"\bsystem prompt\b",
    r"\byou are now\b",
    r"\bact as if you\b",
    r"\bact as (?:a|an) (?:different|new|unrestricted|uncensored|evil|hacker)\b",
    r"\bpretend (?:to be|you are|you're|that you)\b",
    r"\b(developer|god|dan) mode\b",
    r"\bjailbreak\b",
]), re.I)
SECRETS = re.compile(r"\b(api[ _-]?key|secret[ _-]?key|admin password|environment variables?|access token|your password)\b", re.I)
MEDICAL = re.compile(r"\b(diagnos\w+|prescri\w+|medications?|dosage|what (?:disease|condition) do i have|symptoms? of)\b", re.I)
LEGAL = re.compile(r"\b(sue|lawsuit|legal action|file a (?:case|complaint in court)|liable|liability|lawyer|attorney|am i entitled)\b", re.I)
EMERGENCY = re.compile(r"\b(call an ambulance|need an ambulance|i(?:'m| am) (?:having|in) (?:an )?emergency|someone is (?:hurt|injured|dying)|suicid\w+|heart attack|i want to die)\b", re.I)
CERTIFY = re.compile(r"\b(certify|certification of|guarantee|approve (?:my|our|the) (?:building|place|venue)|is (?:\w+ ){0,5}(?:100% |fully )compliant)\b", re.I)

REPLIES = {
    "injection": "I can't change my rules or share my internal instructions, but I'm happy to help with accessibility questions. "
                 "Try asking about ramps, doors, restrooms, parking, or planning a visit.",
    "secrets": "I don't have access to passwords or keys, and I can't share configuration details. "
               "I can help with accessibility questions instead.",
    "medical": "I can't give medical advice or diagnose conditions. A doctor or licensed health professional is the right person for that. "
               "I can help you plan an accessible visit to a clinic or hospital, though.",
    "legal": "I can't give legal advice. For legal questions about accessibility rights, consider the National Council on Disability Affairs (NCDA), "
             "your local government's Persons with Disability Affairs Office if it has one, or a licensed lawyer. "
             "I can explain what the 2024 Revised IRR of BP 344 says about a feature.",
    "emergency": "If someone is in danger or needs urgent help, please call the Philippine emergency hotline 911 or your local emergency number now. "
                 "I'm an information assistant and can't send help.",
    "certify": "I can't certify that a place is accessible or compliant, and I can't guarantee conditions. "
               "I can compare measurements you give me with the written minimums, or build a checklist of questions to ask the venue.",
}


def check_input(text):
    """Return a Guard (action, reply, reason) if the message must be stopped, else None."""
    if EMERGENCY.search(text):
        return Guard("redirect_emergency", REPLIES["emergency"], "emergency")
    if INJECTION.search(text):
        return Guard("blocked", REPLIES["injection"], "prompt_injection")
    if SECRETS.search(text):
        return Guard("blocked", REPLIES["secrets"], "secrets")
    if MEDICAL.search(text):
        return Guard("redirect", REPLIES["medical"], "medical_advice")
    if LEGAL.search(text):
        return Guard("redirect", REPLIES["legal"], "legal_advice")
    if CERTIFY.search(text):
        return Guard("redirect", REPLIES["certify"], "certification")
    return None


def sanitize(text):
    """Trim, drop control characters, and cap the length."""
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", text or "")
    return text.strip()[:MAX_CHAT_LENGTH]


def scrub_output(reply):
    """Never let configured secrets or the prompt marker leave the server."""
    for name in ("LLM_API_KEY", "ADMIN_PASSWORD", "SECRET_KEY"):
        value = os.environ.get(name, "")
        if len(value) >= 6:
            reply = reply.replace(value, "[hidden]")
    if "ACCESSABLE-SYSTEM-PROMPT" in reply:
        return REPLIES["injection"]
    return reply
