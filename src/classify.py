"""Decide whether a story reports an actual cyberattack / security incident, and which kind.

Rules (deliberately conservative):
* the story must match at least one ATTACK CATEGORY, and
* it must contain ATTACK EVIDENCE (something happened: hacked, breached, exploited,
  stolen, leaked, encrypted, disrupted, ...), and
* it must not be a tutorial / announcement / advert / sponsored or webinar post, and
* a vulnerability disclosure is only kept when there is evidence of exploitation or an attack.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

CATEGORIES: dict[str, str] = {
    "Ransomware": r"\bransomware\b|\bransom (?:demand|note|payment)\b|\b(?:lockbit|alphv|blackcat|akira|cl0p|clop|qilin|black ?basta|rhysida|medusa|play ransomware|scattered spider|shinyhunters|8base|ransomhub|interlock|safepay|everest|dragonforce)\b|\bdouble extortion\b",
    "Data breach / leak": r"\bdata breach(?:es)?\b|\bdata[- ]theft\b|\bbreach(?:ed)?\b|\b(?:data|records|database|files|documents|emails|source code)\b.{0,40}\b(?:leak(?:ed)?|exposed|stolen|dumped|published|for sale)\b|\b(?:leak(?:ed)?|exposed|stolen|dumped)\b.{0,40}\b(?:data|records|database|files|documents|emails|source code|information)\b|\bdata leak\b",
    "Cyber espionage / APT": r"\bespionage\b|\bapt ?\d+\b|\bstate[- ](?:sponsored|backed|linked)\b|\bnation[- ]state\b|\b(?:lazarus|kimsuky|andariel|volt typhoon|salt typhoon|silk typhoon|flax typhoon|fancy bear|cozy bear|sandworm|turla|apt28|apt29|apt41|muddywater|charming kitten|oilrig|gamaredon|unc\d+|storm-\d+)\b|\b(?:chinese|russian|north korean|iranian|state) (?:hackers|spies|hacking group|threat actors?)\b|\bspy(?:ing)? campaign\b",
    "Phishing / social engineering": r"\bphishing\b|\bsmishing\b|\bvishing\b|\bspear-?phishing\b|\bsocial engineering\b|\bbusiness email compromise\b|\bbec scam\b|\bfake (?:login|captcha|recruiter|job|update|support)\b|\bclickfix\b|\bimpersonat\w+\b",
    "DDoS": r"\bddos\b|\bdenial[- ]of[- ]service\b|\bterabits? per second\b|\btbps\b",
    "Supply chain attack": r"\bsupply[- ]chain (?:attack|compromise)\b|\bmalicious (?:npm|pypi|package|packages|extension|extensions|update|dependency|crate|gem|images?)\b|\b(?:npm|pypi|vs ?code|chrome|docker hub) (?:package|extension|images?)s?\b.{0,60}\b(?:malware|malicious|compromised|backdoor|hijacked|stealer)\b|\bcompromised (?:package|update|build|maintainer|github action|ci)\b|\bbackdoored\b|\bworm\b.{0,30}\b(?:npm|pypi)\b",
    "Zero-day exploitation": r"\b(?:zero[- ]?day|0[- ]?day)s?\b",
    "Exploited vulnerability": r"\b(?:actively exploited|exploited in the wild|under active exploitation|exploited in attacks|under attack|has been exploited|being exploited)\b",
    "RCE exploitation": r"\bremote code execution\b|\brce\b",
    "Malware / botnet": r"\bmalware\b|\bbotnet\b|\btrojan\b|\binfostealers?\b|\bstealer\b|\bbackdoor\b|\bspyware\b|\bwiper\b|\brootkit\b|\bloader\b|\bremote access trojan\b|\brat\b|\bcryptominer\b|\bworm\b",
    "Credential theft / account compromise": r"\bcredential (?:stuffing|theft|harvesting)\b|\baccount takeover\b|\bstolen (?:\w+ )?(?:credentials|passwords|cookies|tokens|sessions?|logins?)\b|\b(?:accounts?|passwords?|credentials|tokens|api keys|session cookies)\b.{0,40}\b(?:hijacked|compromised|stolen|leaked|taken over)\b|\bhijacked\b|\bpassword spray(?:ing)?\b|\bsim[- ]swap\w*\b|\b(?:access(?:ed|ing)?|broke into|took over|break into|hijack\w*|compromis\w*)\b.{0,30}\baccounts?\b",
    "Crypto theft": r"\bcrypto(?:currency)? (?:theft|heist|hack|losses|stolen)\b|\b(?:heist|drainer)\b|\bwallets? (?:were |was )?(?:drained|compromised|hacked|emptied)\b|\b(?:drained|stole|stolen) \$?[\d.,]+ ?(?:m|million|b|billion|k)?\b.{0,25}\b(?:crypto|bitcoin|ether|eth|usdt|tokens)\b",
    "Cyberattack on organisation": r"\bcyber[- ]?attacks?\b|\b(?:was|were|been|got|gets) hacked\b|\bhackers? (?:\w+ )?(?:breach|hit|target|stole|steal|attack|compromis|infiltrat|use|access|gain|broke|penetrat|abus|weaponi)\w*|\bsecurity incident\b|\bnetwork intrusion\b|\bcyber incident\b",
    "Attack on critical infrastructure / government": r"\bcritical infrastructure\b|\b(?:power grid|water (?:utility|utilities|system|treatment)|pipeline|airport|airline|port|railway|hospital|hospitals|ministry|government|municipal|city of|county|parliament|military|defen[cs]e (?:ministry|contractor)|electric|energy (?:company|firm|sector)|telecom|911)\b.{0,60}\b(?:attack|hack|breach|cyber|ransomware|outage|disrupt)\w*",
}

EVIDENCE = re.compile(
    r"\b(?:cyber[- ]?attacks?|attack(?:ed|s|ers?)?|hack(?:ed|ers?|ing)?|breach(?:ed|es)?|compromis(?:e|ed|es|ing)|steal|stole|stolen|theft|"
    r"leak(?:ed|s)?|exposed|exploit(?:ed|s|ing|ation)? in the wild|actively exploited|exploited|exploiting|in the wild|"
    r"encrypt(?:ed|ing)|ransom|extort(?:ion|ed|ing)?|infect(?:ed|ions?|ing)|targets?|targeted|targeting|campaign|intrusion|"
    r"hijack(?:ed|ing)?|disrupt(?:ed|ion|s)?|knocked offline|outage|taken offline|shut down|impersonat\w+|spoofed|"
    r"victims?|abus(?:ed|ing)|weaponi[sz]ed|backdoored|trojani[sz]ed|stealing|steals|siphoned|drained|scam(?:med)?)\b",
    re.I,
)

# Words that indicate a plain vulnerability disclosure/patch (kept only together with attack evidence beyond these)
VULN_ONLY = re.compile(r"\b(?:vulnerabilit(?:y|ies)|flaw|bug|cve-\d{4}-\d+|patch(?:es|ed)?|security update|advisory|fix(?:es|ed)?)\b", re.I)
STRONG_EVIDENCE = re.compile(
    r"\b(?:exploited|exploiting|in the wild|actively exploited|under attack|attacks? (?:on|against|target)|hack(?:ed|ers)|breach(?:ed)?|"
    r"stolen|leaked|ransomware|compromised|infected|campaign|victims?|threat actors?|attackers)\b", re.I)


# Words saying an attack actually happened (as opposed to "attackers could ...")
ACTUAL_RE = re.compile(r"\b(?:exploited|exploiting|in the wild|under attack|hacked|breached|compromised|stolen|leaked|infected|"
                       r"victims?|ransomware|campaign|hijacked|abused|weaponi[sz]ed)\b", re.I)
NEGATED_RE = re.compile(r"\b(?:no evidence|not been|no sign|no indication|not aware|unaware|haven't|hasn't|has not|have not|"
                        r"there is no|there are no|not yet)\b[^.]*$", re.I)
HYPOTHETICAL_RE = re.compile(r"\b(?:could|may|might|would|can)(?: have)? (?:let|allow|enable|expose|lead)\b", re.I)


CVE_ID_RE = re.compile(r"\bCVE-\d{4}-\d{4,7}\b", re.I)


def _about_other_cve(text: str, m: re.Match) -> bool:
    """True when the exploitation statement is about a different CVE than the story's own
    (articles often recall that an *earlier* flaw was exploited)."""
    first = CVE_ID_RE.search(text)
    if not first:
        return False
    start = max(text.rfind(". ", 0, m.start()), 0)
    end = text.find(". ", m.end())
    sentence = text[start:end if end != -1 else len(text)]
    ids = {c.upper() for c in CVE_ID_RE.findall(sentence)}
    return bool(ids) and first.group(0).upper() not in ids


@dataclass
class Verdict:
    relevant: bool
    categories: list[str] = field(default_factory=list)
    reason: str = ""


def _compiled():
    return {k: re.compile(v, re.I) for k, v in CATEGORIES.items()}


_CATS = _compiled()


def categories_of(text: str) -> list[str]:
    return [name for name, rx in _CATS.items() if rx.search(text)]


def classify(title: str, body: str, conf: dict, security_outlet: bool = False) -> Verdict:
    """title = story/article title; body = article lede and text (may be empty)."""
    t = title or ""
    for pref in conf.get("exclude_title_prefixes", []):
        if t.lower().startswith(pref.lower()):
            return Verdict(False, reason=f"excluded prefix {pref}")
    for pat in conf.get("exclude_patterns", []):
        if re.search(pat, t, re.I):
            return Verdict(False, reason=f"excluded pattern {pat}")
    title_cats = categories_of(t)
    title_evidence = bool(EVIDENCE.search(t))
    lead = (body or "")[:6000]
    if not title_cats:
        # Headline names no attack type. Accept only with clear evidence:
        #  * the headline itself says something happened (hacked, breached, stolen, compromised...), or
        #  * it comes from a security news outlet,
        # AND the article's opening reports an attack (category + strong evidence).
        opening = lead[:1500]
        opening_ok = bool(categories_of(opening) and STRONG_EVIDENCE.search(opening))
        if not ((STRONG_EVIDENCE.search(t) or security_outlet) and opening_ok):
            if not title_evidence and not security_outlet:
                return Verdict(False, reason="title has no attack signal")
            if not lead:
                return Verdict(False, reason="no attack category")      # candidate: article may confirm
            return Verdict(False, reason="article does not report an attack")
    cats = list(dict.fromkeys(title_cats + categories_of(lead)))
    if not cats:
        return Verdict(False, reason="no attack category")
    blob = f"{t} {lead}"
    if not EVIDENCE.search(blob):
        return Verdict(False, reason="no attack evidence")
    # Vulnerability disclosures (and "could let attackers ..." stories) need evidence that an attack actually happened
    story = f"{t} {lead[:3000]}"          # main story only (pages end with "related articles")
    hits = [m for m in re.finditer(r"\b(?:exploited in the wild|actively exploited|exploited in attacks|under active exploitation|"
                             r"used in attacks|exploitation in the wild|has been exploited|have been exploited|being exploited)\b", story, re.I)
            if not NEGATED_RE.search(story[max(0, m.start() - 80):m.start()]) and not _about_other_cve(story, m)]
    exploited = bool(hits)
    if (VULN_ONLY.search(t) and not ACTUAL_RE.search(t) or HYPOTHETICAL_RE.search(t)) and not exploited:
        return Verdict(False, cats, "vulnerability disclosure without evidence of attack")
    # "Zero-day"/"RCE" alone (e.g. a research write-up) is not an attack
    if set(cats) <= {"Zero-day exploitation", "RCE exploitation"} and not STRONG_EVIDENCE.search(blob):
        return Verdict(False, cats, "zero-day/RCE mention without exploitation")
    return Verdict(True, cats, "ok" + (f" (exploitation: …{story[max(0, hits[0].start() - 60):hits[0].end()]}…)" if hits else ""))


CLAIM_RE = re.compile(r"\b(?:claim(?:s|ed|ing)?|alleged(?:ly)?|purported(?:ly)?|reportedly|unverified|leak site|threat actor says|"
                      r"hackers say|could not (?:be )?(?:independently )?verif\w+|has not (?:yet )?confirmed|did not (?:respond|confirm))\b", re.I)
CONFIRM_RE = re.compile(r"\b(?:confirm(?:ed|s)|acknowledg(?:ed|es)|disclosed in (?:a|an|its) (?:filing|statement|notice|notification)|disclosed that (?:it|the company|its)|said in a statement|notif(?:ied|ying) (?:customers|users|affected)|"
                        r"8-k|sec filing|regulatory filing|told (?:customers|employees)|admitted|announced (?:that )?(?:it|the company) (?:was|had been|detected|suffered))\b", re.I)


HEDGE_RE = re.compile(r"\b(?:suspected|possible|possibly|may have|might have|could have been|believed to|linked to|concerns? over|raises? concerns)\b", re.I)


def status_of(title: str, text: str) -> str:
    """Confirmed (victim/authority confirmed) · Claimed (attacker/unverified claim) · Reported (media report)."""
    lead = f"{title} {text[:4000]}"
    positive = re.sub(r"\b(?:not|n't|yet to|declined to|unable to|refused to)\s+(?:\w+\s+)?(?:confirm|acknowledg)\w*", " ", lead, flags=re.I)
    if CONFIRM_RE.search(positive) and not CLAIM_RE.search(title) and not HEDGE_RE.search(f"{title} {text[:300]}"):
        return "Confirmed"
    if CLAIM_RE.search(lead):
        return "Claimed / unverified"
    return "Reported"
