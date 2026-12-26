"""Side-effect-free classification for the jobs table: EU, New York, Singapore, Sydney and nearby.

It only reads opportunities: V3 decisions, stages and GitHub issues are not changed here.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from .models import Decision, Opportunity, OpportunityKind, Stage
from .policies import candidate_stage_gate, deadline_gate, graduation_gate, research_gate

EU, NEW_YORK, SINGAPORE, SYDNEY, NEARBY = "eu", "new_york", "singapore", "sydney", "nearby"
REGION_ORDER = {EU: 0, NEW_YORK: 1, SINGAPORE: 2, SYDNEY: 3, NEARBY: 4}


def _words(pattern: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w)(?:{pattern})(?!\w)", re.IGNORECASE)


_GERMANY = _words(
    r"germany|deutschland|berlin|munich|münchen|muenchen|hamburg|stuttgart|cologne|köln|koeln|frankfurt|düsseldorf|"
    r"duesseldorf|dusseldorf|leipzig|dresden|nuremberg|nürnberg|nuernberg|karlsruhe|heidelberg|aachen|darmstadt|"
    r"heilbronn|hannover|hanover|bremen|bonn|mannheim|freiburg|augsburg|ingolstadt|erlangen|regensburg|ulm|walldorf|garching|"
    r"ottobrunn|taufkirchen|gilching|potsdam|dortmund|essen|münster|braunschweig|wolfsburg|kiel|jena|paderborn"
)
_EU = _words(
    r"austria|vienna|wien|graz|linz|belgium|brussels|antwerp|ghent|bulgaria|sofia|croatia|zagreb|cyprus|limassol|"
    r"czech(?:ia| republic)?|prague|brno|denmark|copenhagen|aarhus|estonia|tallinn|tartu|finland|helsinki|espoo|"
    r"france|paris|lyon|toulouse|grenoble|nantes|lille|bordeaux|greece|athens|thessaloniki|hungary|budapest|"
    r"ireland|dublin|cork|galway|italy|milan|milano|rome|turin|bologna|latvia|riga|lithuania|vilnius|kaunas|"
    r"luxembourg|malta|netherlands|amsterdam|rotterdam|utrecht|eindhoven|delft|the hague|poland|warsaw|krakow|kraków|"
    r"wroclaw|wrocław|gdansk|gdańsk|poznan|portugal|lisbon|lisboa|porto|romania|bucharest|cluj|slovakia|bratislava|"
    r"slovenia|ljubljana|spain|madrid|barcelona|valencia|málaga|malaga|sweden|stockholm|gothenburg|malmö|malmo|lund"
)
_EUROPE_WIDE = _words(r"europe|european union|eu|emea")
_NEW_YORK = re.compile(r"new york|(?<!\w)nyc(?!\w)|,\s*(?-i:NY)\b", re.I)
_SINGAPORE = _words(r"singapore")
_SYDNEY = _words(r"sydney|new south wales|nsw")
_NEARBY = _words(
    r"switzerland|zurich|zürich|lausanne|geneva|united kingdom|uk|london|cambridge, ?uk|edinburgh|norway|oslo|"
    r"iceland|reykjavik|australia|melbourne|brisbane|canberra"
)
# "City, ST" pairs from other US states, removed so that "Paris, TX" or "Dublin, CA" are not read as European.
_US_PLACE = re.compile(r"[^,;|]+,\s*(?:AL|AK|AZ|AR|CA|CO|CT|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|NE|NV|NH|NJ|NM|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY)\b")
_ANYWHERE = re.compile(r"^\s*(?:fully )?(?:remote|anywhere|global|worldwide)(?:\s*[-(]\s*(?:global|worldwide|anywhere)\)?)?\s*$", re.I)


# SmartRecruiters writes places as "City, Region, cc" with a lower-case country code.
_COUNTRY_CODE = re.compile(r",\s*([a-z]{2})\s*$")
_EU_CODES = {"at", "be", "bg", "hr", "cy", "cz", "de", "dk", "ee", "fi", "fr", "gr", "hu", "ie", "it", "lv", "lt", "lu",
             "mt", "nl", "pl", "pt", "ro", "sk", "si", "es", "se"}
_NEARBY_CODES = {"ch", "gb", "no", "is", "au"}


def _regions_in(part: str) -> list[str]:
    code = _COUNTRY_CODE.search(part)
    if code:
        value = code.group(1)
        if value in _EU_CODES:
            return [EU]
        if value == "sg":
            return [SINGAPORE]
        if value == "au" and _SYDNEY.search(part):
            return [SYDNEY]
        if value == "us":
            return [NEW_YORK] if _NEW_YORK.search(part) else []
        return [NEARBY] if value in _NEARBY_CODES else []
    if _ANYWHERE.match(part):
        return [NEARBY]
    found = [NEW_YORK] if _NEW_YORK.search(part) else []
    rest = _US_PLACE.sub(" ", part)
    if any(pattern.search(rest) for pattern in (_GERMANY, _EU, _EUROPE_WIDE)):
        found.append(EU)
    found += [region for region, pattern in ((SINGAPORE, _SINGAPORE), (SYDNEY, _SYDNEY)) if pattern.search(rest)]
    if _NEARBY.search(rest) and not (SYDNEY in found and not re.search(r"london|zurich|zürich|oslo|melbourne", rest, re.I)):
        found.append(NEARBY)
    return found


def classify_location(location: str | None) -> tuple[str | None, str]:
    """Return (region, matched place) for the most wanted place in a posting's location text."""
    best: tuple[int, str, str] | None = None
    for part in re.split(r"\s*(?:;|\||/| or | · )\s*", location or ""):
        if not part.strip():
            continue
        for region in _regions_in(part):
            place = "Remote (anywhere)" if _ANYWHERE.match(part) else part.strip()
            if best is None or REGION_ORDER[region] < best[0]:
                best = (REGION_ORDER[region], region, place)
    return (best[1], best[2]) if best else (None, "")


def in_germany(location: str | None) -> bool:
    """True when any of the places named in a posting's location is in Germany."""
    for part in re.split(r"\s*(?:;|\||/| or | · )\s*", location or ""):
        code = _COUNTRY_CODE.search(part)
        if code:
            if code.group(1) == "de":
                return True
        elif _GERMANY.search(_US_PLACE.sub(" ", part)):
            return True
    return False


def location_matches(location: str | None, wanted: str) -> bool:
    """Whether a posting's location satisfies a preferred place such as "Europe", "Germany" or "New York"."""
    if not location or not wanted.strip():
        return False
    if _words(re.escape(wanted.strip())).search(location):
        return True
    if _EUROPE_WIDE.search(wanted):
        return classify_location(location)[0] == EU
    if wanted.strip().lower() in {"germany", "deutschland"}:
        return in_germany(location)
    region = classify_location(wanted)[0]
    return region in {NEW_YORK, SINGAPORE, SYDNEY} and classify_location(location)[0] == region


_NON_TECH = _words(
    r"sales|account (?:executive|manager|director)|business development|recruit\w*|talent|marketing|counsel|legal|"
    r"policy|communications|partnerships?|customer (?:success|support|service)|designer|finance|accounting|controller|"
    r"procurement|business developer|operations associate|field operations|technician|techniker|mechaniker\w*|mechatroniker\w*|vertrieb\w*|personal(?:wesen|referent\w*)|buchhalt\w*|einkauf\w*"
)
_ROBOTICS = re.compile(r"robot|roboter|perception|\bslam\b|computer vision|autonom|motion planning|\bros2?\b|sensor fusion", re.I)
_AI = re.compile(r"machine learning|deep learning|maschinelles lernen|\bml\b|\bai\b|\bki\b|artificial intelligence|\bllms?\b|"
                 r"\bnlp\b|data scien|applied scien|research engineer|reinforcement learning|genai|künstliche intelligenz", re.I)
_SOFTWARE = re.compile(r"software|developer|entwickl|\bswe\b|\bsde\b|back[- ]?end|front[- ]?end|full[- ]?stack|"
                       r"(?:platform|infrastructure|data|cloud|devops|security|product|embedded|firmware|mobile|ios|android|"
                       r"web|qa|test automation|site reliability|mlops|python|java|c\+\+|rust|go(?:lang)?) engineer|"
                       r"\bsre\b|devops|informatik|programm(?:er|ier)", re.I)


def classify_role(title: str) -> str | None:
    if _NON_TECH.search(title):
        return None
    if _ROBOTICS.search(title):
        return "Robotics"
    if _AI.search(title):
        return "AI/ML"
    if _SOFTWARE.search(title):
        return "Software"
    return None


_PHD = re.compile(r"ph\.?\s?d\b|\bphd|doctoral|doktorand|promotion(?:sstelle)?\b|post[- ]?doc", re.I)
_APPRENTICE = re.compile(r"ausbildung|azubi|duales studium|dual study|apprentice|alternance|apprenti", re.I)
_THESIS = re.compile(r"thesis|abschlussarbeit|masterarbeit|bachelorarbeit", re.I)
_WORKING_STUDENT = re.compile(r"working student|werkstudent|studentische (?:aushilfe|hilfskraft)|student assistant", re.I)
_INTERNSHIP = re.compile(r"\bintern(?:ship)?s?\b|praktik(?:um|ant)|\bstage\b|stagiaire", re.I)
_SENIOR = _words(r"senior|sr\.?|staff|principal|lead|leader|manager|director|head|vp|vice president|architect|expert|"
                 r"leiter(?:in)?|teamleiter(?:in)?|teamlead|iii|iv")
_JUNIOR = _words(r"junior|jr\.?|graduate|new grad|entry[- ]level|associate|early career|berufseinsteiger(?:in)?|"
                 r"absolvent(?:in|en)?|trainee|engineer i|developer i")
# Applicant-tracking test entries that leak into public feeds.
_TEST_POSTING = re.compile(r"^TEST\s|\bTest\s+-\s")
_GERMAN_YEARS = re.compile(r"(\d+)\s*\+?\s*(?:-\s*\d+\s*)?jahre[n]?\s+(?:\w+\s+){0,3}?(?:berufs)?erfahrung|mehrjährige\w*", re.I)


def classify_level(opportunity: Opportunity) -> str | None:
    """Intern / Working student / Thesis / Graduate / Not stated, or None when the role is out of reach."""
    title = opportunity.title
    if _PHD.search(title) or _APPRENTICE.search(title) or _TEST_POSTING.search(title):
        return None
    if _THESIS.search(title):
        return "Thesis"
    if _WORKING_STUDENT.search(title):
        return "Working student"
    if _INTERNSHIP.search(title) or opportunity.kind == OpportunityKind.INTERNSHIP:
        return "Internship"
    if _SENIOR.search(title):
        return None
    if _JUNIOR.search(title):
        return "Graduate"
    german = _GERMAN_YEARS.search(opportunity.description or "")
    if german and (german.group(1) is None or int(german.group(1)) > 2):
        return None
    if opportunity.experience_min is not None:
        return "Graduate" if opportunity.experience_min <= 2 else None
    return "Not stated"


_NO_SPONSOR = re.compile(
    r"(?:no|not (?:able|in a position) to (?:offer|provide)|unable to (?:offer|provide)|cannot (?:offer|provide)|"
    r"(?:do|does|will) not (?:offer|provide))\s+(?:\w+\s+){0,3}?(?:visa|sponsorship)"
    r"|(?:cannot|can't|unable to|not able to|do not|don't|will not|won't)\s+sponsor"
    r"|sponsorship (?:is )?not (?:available|offered|provided)"
    r"|without (?:the need for )?(?:visa )?sponsorship"
    r"|(?:must|need to|required to)\s+(?:already\s+)?(?:have|hold|possess)\s+(?:\w+\s+){0,4}?(?:right|permit|authori[sz]ation) to work"
    r"|(?:must|need to) (?:already )?be (?:legally )?(?:authori[sz]ed|eligible|permitted) to work", re.I)
_SPONSOR = re.compile(
    r"visa sponsorship (?:is )?(?:available|offered|provided|possible)"
    r"|(?:we|will|can) (?:also )?(?:offer|provide|support)s?\s+(?:\w+\s+){0,3}?visa"
    r"|(?:we )?(?:will|can|do) sponsor"
    r"|(?:visa|relocation (?:and|&)\s+visa) (?:support|assistance|sponsorship)"
    r"|(?:support|help|assist)\w*\s+(?:you\s+)?with\s+(?:your\s+|the\s+)?(?:\w+\s+){0,2}?visa"
    r"|blue card|unterstützung (?:beim|mit dem) visum", re.I)


def classify_visa(description: str) -> str:
    if _NO_SPONSOR.search(description or ""):
        return "No sponsorship"
    if _SPONSOR.search(description or ""):
        return "Sponsors"
    return "Not stated"


_LANGUAGES = {"German": r"german|deutsch\w*", "French": r"french|français", "Dutch": r"dutch|nederlands",
              "Spanish": r"spanish", "Italian": r"italian", "Polish": r"polish", "Swedish": r"swedish", "Danish": r"danish"}
_OPTIONAL = r"(?:a |an )?(?:big |strong |great )?(?:plus|bonus|advantage|nice[- ]to[- ]have|beneficial|not (?:required|necessary|needed)|von vorteil|wünschenswert)"
_GERMAN_STOPWORDS = re.compile(r"\b(?:und|die|der|das|mit|für|wir|du|dich|deine|sind|oder|bei)\b", re.I)
_ENGLISH_STOPWORDS = re.compile(r"\b(?:and|the|with|for|we|you|your|are|or|at)\b", re.I)


def classify_language(title: str, description: str) -> str:
    text = f"{title}. {description or ''}"
    for name, words in _LANGUAGES.items():
        mention = rf"(?:{words})"
        required = (rf"(?:fluent|fluency|proficien\w+|native|excellent|very good|business[- ]level|strong)\s+(?:\w+\s+){{0,4}}?{mention}"
                    rf"|{mention}\s*(?:\(?[bc][12]\)?|language (?:skills )?(?:is |are )?(?:required|mandatory|a must)|(?:is )?(?:required|mandatory|a must))"
                    rf"|(?:fließend\w*|sehr gute|verhandlungssicher\w*)\s+(?:\w+\s+){{0,4}}?{mention}"
                    rf"|{mention}\s*(?:kenntnisse)?\s*(?:\w+\s+){{0,3}}?(?:fließend|erforderlich|vorausgesetzt)")
        for match in re.finditer(required, text, re.I):
            sentence_tail = re.split(r"[.;•]", text[match.end():match.end() + 60])[0]
            if not re.search(_OPTIONAL, match.group(0) + sentence_tail, re.I):
                return f"{name} required"
    if len(_GERMAN_STOPWORDS.findall(text)) > max(8, len(_ENGLISH_STOPWORDS.findall(text))):
        return "Posting in German"
    if re.search(r"no german (?:is )?(?:required|needed|necessary)|(?:working|company|office) language is english|"
                 r"fluen\w+ (?:in )?english|english (?:is )?(?:our )?(?:working|company) language", text, re.I):
        return "English"
    return "Not stated"


def format_pay(opportunity: Opportunity) -> str:
    comp = opportunity.compensation
    if comp is None or comp.min_annual is None or comp.currency.upper() == "UNKNOWN":
        return "Not listed"
    amount = f"{comp.min_annual:,.0f}"
    if comp.max_annual and comp.max_annual != comp.min_annual:
        amount += f"-{comp.max_annual:,.0f}"
    return f"{comp.currency.upper()} {amount}/{'mo' if comp.period == 'month' else 'yr'}"


@dataclass(frozen=True)
class Row:
    region: str
    place: str
    role: str
    level: str
    visa: str
    language: str
    pay: str
    opportunity: Opportunity
    germany: bool = False


_HIDDEN_STAGES = {Stage.APPLIED, Stage.OA, Stage.INTERVIEW, Stage.OFFER, Stage.OFFER_ACCEPTED, Stage.REJECTED,
                  Stage.CLOSED, Stage.EXPIRED, Stage.WITHDRAWN, Stage.NOT_PURSUING}


_COMPACT_LENGTH = 400


def _could_appear_in_table(item: Opportunity) -> bool:
    """Judged on location and title only, which do not change when the text is shortened."""
    return bool(classify_location(item.location)[0] and classify_role(item.title)
                and not _PHD.search(item.title) and not _SENIOR.search(item.title))


def compact_descriptions(opportunities: list[Opportunity]) -> int:
    """Shorten stored text for rejected jobs the table can never show, so the data file stays within GitHub limits.

    Every scan fetches full text again before judging a posting, so nothing is decided on the shortened copy.
    """
    changed = 0
    for item in opportunities:
        if (len(item.description) > _COMPACT_LENGTH and item.decision in {Decision.SUPPRESSED, Decision.EXPIRED}
                and item.stage in {Stage.DISCOVERED, Stage.EXPIRED} and not _could_appear_in_table(item)):
            item.description = item.description[:_COMPACT_LENGTH]
            changed += 1
    return changed


def classify(opportunity: Opportunity, *, graduation_year: int | None = None, has_publications: bool = False,
             now: datetime | None = None) -> Row | None:
    """A table row for an open, reachable AI/software/robotics role in scope, otherwise None."""
    if opportunity.source_status != "open" or opportunity.stage in _HIDDEN_STAGES:
        return None
    return in_scope(opportunity, graduation_year=graduation_year, has_publications=has_publications, now=now)


def in_scope(opportunity: Opportunity, *, graduation_year: int | None = None, has_publications: bool = False,
             now: datetime | None = None) -> Row | None:
    """Like `classify`, but judges only the posting itself, not whether it is still open or already acted on."""
    if opportunity.kind in {OpportunityKind.HACKATHON, OpportunityKind.COMPETITION}:
        return None
    region, place = classify_location(opportunity.location)
    if region is None:
        return None
    role = classify_role(opportunity.title)
    level = classify_level(opportunity) if role else None
    if not level:
        return None
    gates = [candidate_stage_gate(opportunity), research_gate(opportunity, has_publications),
             deadline_gate(opportunity, now=now or datetime.now(timezone.utc))]
    if level in {"Graduate", "Not stated"}:
        gates.append(graduation_gate(opportunity, graduation_year))
    if not all(gate.passed for gate in gates):
        return None
    visa = classify_visa(opportunity.description)
    if visa == "No sponsorship":
        return None
    return Row(region, place, role, level, visa, classify_language(opportunity.title, opportunity.description),
               format_pay(opportunity), opportunity, in_germany(opportunity.location))
