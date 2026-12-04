import pytest

from scout_engine.dedupe import find_duplicate
from scout_engine.europe import classify, compact_descriptions, classify_language, classify_level, classify_location, classify_role, classify_visa
from scout_engine.models import Decision, Opportunity, OpportunityKind
from scout_engine.sources.personio import parse_positions
from scout_engine.table import build_pages


def _job(title="Machine Learning Intern", location="Berlin", description="We build robots.", **extra):
    values = {"id": "ashby:acme:1", "company": "Acme", "title": title, "kind": OpportunityKind.FULL_TIME,
              "source": "ashby", "canonical_url": "https://jobs.example.com/1", "location": location,
              "description": description, "source_status": "open", "first_seen_utc": "2026-12-04T00:00:00+00:00"}
    return Opportunity(**(values | extra))


@pytest.mark.parametrize("location,region", [
    ("Berlin", "eu"), ("München, Germany", "eu"), ("Paris, France", "eu"), ("Remote - Europe", "eu"), ("London; Munich", "eu"),
    ("Timișoara, TM, ro", "eu"), ("Ulm, BW, de", "eu"), ("San Francisco, CA, London, UK", "nearby"),
    ("Singapore", "singapore"), ("Singapore, sg", "singapore"), ("Sydney, Australia", "sydney"), ("Sydney, NSW, au", "sydney"),
    ("New York, NY", "new_york"), ("NYC", "new_york"), ("San Francisco, CA | New York City, NY", "new_york"),
    ("Zurich", "nearby"), ("Remote", "nearby"), ("Melbourne, Australia", "nearby"), ("San Francisco, CA", None),
    ("Dublin, CA", None), ("Paris, TX", None), ("San Mateo, CA, us", None), ("Remote - US", None),
    ("Bengaluru, India", None), (None, None),
])
def test_location_regions(location, region):
    assert classify_location(location)[0] == region


@pytest.mark.parametrize("title,role", [
    ("Robotics Software Engineer", "Robotics"), ("AI Engineer", "AI/ML"), ("Backend Engineer", "Software"),
    ("Werkstudent Softwareentwicklung (m/w/d)", "Software"), ("AI Account Executive", None),
    ("Mechanical Engineer", None), ("Marketing Intern", None),
    ("Business Developer France", None), ("Fluid Systems Engineer", None), ("Applied Scientist (Internship)", "AI/ML"),
])
def test_role_families(title, role):
    assert classify_role(title) == role


@pytest.mark.parametrize("title,experience,level", [
    ("Software Engineering Intern", None, "Internship"), ("Praktikum Machine Learning", None, "Internship"),
    ("Werkstudent AI", None, "Working student"), ("Master Thesis: SLAM", None, "Thesis"),
    ("Junior Software Engineer", None, "Graduate"), ("Software Engineer", 1, "Graduate"),
    ("Software Engineer", 5, None), ("Senior Software Engineer", None, None), ("PhD Researcher AI", None, None),
    ("Software Engineer", None, "Not stated"), ("TEST Software Engineer", None, None),
])
def test_levels(title, experience, level):
    assert classify_level(_job(title=title, experience_min=experience)) == level


def test_german_experience_requirement_excludes_role():
    assert classify_level(_job(title="Software Engineer", description="Du hast 5 Jahre Berufserfahrung.")) is None


@pytest.mark.parametrize("text,tag", [
    ("Visa sponsorship is available.", "Sponsors"), ("We support you with your visa.", "Sponsors"),
    ("We are unable to offer visa sponsorship.", "No sponsorship"),
    ("You must already have the right to work in the EU.", "No sponsorship"), ("Great team.", "Not stated"),
])
def test_visa_tags(text, tag):
    assert classify_visa(text) == tag


@pytest.mark.parametrize("text,tag", [
    ("Fluent German and English required.", "German required"), ("Fließende Deutschkenntnisse.", "German required"),
    ("Fluent English. German is a plus.", "English"), ("Great team.", "Not stated"),
    ("Wir suchen dich und die Leidenschaft für das Team mit der du bei uns bist oder wirst und die wir sind für dich",
     "Posting in German"),
])
def test_language_tags(text, tag):
    assert classify_language("Engineer", text) == tag


def test_missing_pay_is_kept_and_no_sponsorship_and_closed_are_dropped():
    assert classify(_job(title="Junior AI Engineer")).pay == "Not listed"
    assert classify(_job(description="No visa sponsorship.")) is None
    assert classify(_job(source_status="closed")) is None


def test_table_neutralises_untrusted_text():
    page = build_pages([_job(title="AI Intern | [x](https://evil.test) <img> @someone",
                             application_url="javascript:alert(1)")])["europe.md"]
    row = next(line for line in page.splitlines() if "AI Intern" in line)
    assert "[x](" not in row and "<img>" not in row and "@someone" not in row
    assert "javascript:" not in page
    assert "&#64;someone" in row


def test_same_board_same_title_in_two_cities_stays_two_jobs():
    berlin = _job(metadata={"source_key": "ashby:acme"})
    munich = _job(id="ashby:acme:2", location="Munich", canonical_url="https://jobs.example.com/2",
                  metadata={"source_key": "ashby:acme"})
    assert find_duplicate(munich, [berlin]) is None


def test_personio_feed_is_parsed():
    feed = """<workzag-jobs><position><id>42</id><office>Munich</office><name>Robotics Intern</name>
      <employmentType>intern</employmentType><createdAt>2026-12-01T10:00:00+00:00</createdAt>
      <additionalOffices><office>Berlin</office></additionalOffices>
      <jobDescriptions><jobDescription><name>Tasks</name><value><![CDATA[<p>Build robots</p>]]></value></jobDescription></jobDescriptions>
      </position></workzag-jobs>"""
    job = parse_positions(feed, "Acme", "acme")[0]
    assert (job.id, job.location, job.kind) == ("personio:acme:42", "Munich; Berlin", OpportunityKind.INTERNSHIP)
    assert job.description == "Tasks Build robots"
    assert job.canonical_url == "https://acme.jobs.personio.de/job/42"


def test_only_rejected_out_of_region_descriptions_are_shortened():
    long = "x" * 2000
    far = _job(location="San Francisco, CA", description=long, decision=Decision.SUPPRESSED)
    near = _job(location="Berlin", description=long, decision=Decision.SUPPRESSED)
    kept = _job(location="Pune, India", description=long, decision=Decision.SURFACED)
    assert compact_descriptions([far, near, kept]) == 1
    assert (len(far.description), len(near.description), len(kept.description)) == (400, 2000, 2000)


def test_only_hopeless_new_postings_are_left_out_of_the_data_file():
    from scout_engine.engine import EngineConfig
    from scout_engine.runner import _out_of_scope

    cfg = EngineConfig(candidate_graduation_year=2027)
    assert _out_of_scope(_job(title="Senior Account Executive", location="Austin, TX"), cfg)
    assert not _out_of_scope(_job(title="Junior AI Engineer", location="Sydney"), cfg)
    assert not _out_of_scope(_job(title="AI Intern", location="Pune, India", kind=OpportunityKind.INTERNSHIP), cfg)


def test_new_page_lists_only_recent_roles_with_a_stated_level():
    from datetime import datetime, timezone

    now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
    jobs = [_job(title="Fresh AI Intern"),
            _job(id="ashby:acme:2", title="Old AI Intern", first_seen_utc="2026-11-01T00:00:00+00:00"),
            _job(id="ashby:acme:3", title="Fresh Software Engineer")]
    page = build_pages(jobs, now=now)["new.md"]
    assert "Fresh AI Intern" in page
    assert "Old AI Intern" not in page and "Fresh Software Engineer" not in page
