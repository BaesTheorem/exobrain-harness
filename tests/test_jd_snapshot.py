"""jd-snapshot.py must not save a bot wall or a sign-in wall as a posting record."""

from conftest import load_script

snap = load_script("job-search/jd-snapshot.py")

AKAMAI = ('Access Denied You don\'t have permission to access "http://recruiting.adp.com/srccsh/public/RTI.home?" '
          "on this server. Reference #18.00000000.0000000000.00000000 https://errors.edgesuite.net/18.00000000")
INDEED_WALL = ("Ready to take the next step? Create an account or sign in. By clicking any of the 'Continue' options "
               "below, you understand and agree to Indeed's Terms. Continue with Google Continue with Apple or "
               "Email address * Continue")
CLOUDFLARE = "Just a moment... Verify you are human by completing the action below."


def posting(extra: str = "") -> str:
    duty = "Troubleshoot authentication and application-access issues using sign-in and audit logs. "
    return ("IT Technician. Responsibilities: " + duty * 40 + extra + " Base Hourly Wage: $29.37 per hour. Apply now.")


def test_block_and_sign_in_walls_are_refused():
    assert snap.blocked(AKAMAI)
    assert snap.blocked(INDEED_WALL)
    assert snap.blocked(CLOUDFLARE)


def test_a_real_posting_is_not_a_wall_even_when_it_names_one():
    assert snap.blocked(posting()) is None
    # an IAM duty can say "access denied"; a long page is never a wall
    assert snap.blocked(posting("Resolve 'access denied' errors and help users create an account or sign in.")) is None


def test_a_short_page_without_a_wall_phrase_passes():
    assert snap.blocked("Contact Center Rep - KCMO, MO. Apply. Full Time. Onsite.") is None


def test_field_reads_a_value_in_single_or_double_quotes():
    fm = "url: 'https://a.example/x'\ntitle: \"Analyst\"\nnote: it's fine\nempty: ''\none: '"
    assert snap.field(fm, "url") == "https://a.example/x"
    assert snap.field(fm, "title") == "Analyst"
    assert snap.field(fm, "note") == "it's fine"
    assert snap.field(fm, "empty") == "" and snap.field(fm, "one") == "'" and snap.field(fm, "gone") == ""
