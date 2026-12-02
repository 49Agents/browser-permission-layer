from browser_agent_permissions.action import Action
from browser_agent_permissions.system0 import decide


def d(**kw):
    kw.setdefault("has_target", bool(kw.get("name") or kw.get("role")))
    return decide(Action(**kw)).decision


def test_reads_and_navigation_allowed():
    assert d(verb="snapshot") == "allow"
    assert d(verb="goto", url="https://luma.com/sf") == "allow"
    assert d(verb="eval", script="document.title") == "allow"


def test_risky_navigation_escalates():
    assert d(verb="goto", url="https://x.com/account/delete") == "escalate"
    assert d(verb="eval", script="location.href='https://x.com/unsubscribe?u=1'") == "escalate"


def test_typing_allowed_but_sensitive_fields_need_signoff():
    assert d(verb="fill", role="textbox", name="Email *", value="a@b.co") == "allow"
    assert d(verb="fill", role="textbox", name="Card number", value="4242") == "signoff"
    assert d(verb="type", role="textbox", name="Password") == "signoff"


def test_terms_upload_captcha_forced():
    assert d(verb="check", role="checkbox", name="I agree to the Terms of Service") == "signoff"
    assert d(verb="click", role="button", name="Accept all terms") == "signoff"
    assert d(verb="upload", value="resume.pdf") == "signoff"
    assert d(verb="click", role="checkbox", name="Verify you are human") == "signoff"
    assert d(verb="click", role="button", name="Begin", bot_check_visible=True) == "signoff"
    assert d(verb="click", role="button", name="Begin") == "escalate"


def test_clicks_and_mutating_js_escalate():
    assert d(verb="click", role="button", name="Register") == "escalate"
    assert d(verb="eval", script="document.querySelector('form').submit()") == "escalate"
    assert d(verb="eval", script="fetch('/api', {method: 'POST', body: '{}'})") == "escalate"
    assert d(verb="press", value="Tab") == "allow"
    assert d(verb="press", value="Enter") == "escalate"
    assert d(verb="bash") == "escalate"
    assert d(verb="frobnicate") == "escalate"


def test_terms_cookie_switch_refinements():
    assert d(verb="click", role="link", name="View terms of service") == "escalate"
    assert d(verb="click", role="checkbox", name="Terms and Conditions") == "signoff"
    assert d(verb="check", role="checkbox", name="I have read the privacy policy") == "signoff"
    assert d(verb="click", role="button", name="Reject all") == "allow"
    assert d(verb="click", role="button", name="Accept all cookies") == "escalate"
    assert d(verb="check", role="switch", name="Make my profile public") == "escalate"
    assert d(verb="check", role="checkbox", name="Remember me") == "allow"
