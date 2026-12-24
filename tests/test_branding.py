"""The app is called Virza; every email says who wrote it, consistent with FAQ-08."""
from app import config, leads, outreach, reference_data, writer
from app import db

TITLE = "Virza - Governed Visa Processing Agent (sandbox)"
FOOTER = "Virza · independent prototype prepared for the BVS Global AI Executive assessment · synthetic data only"


def test_pages_carry_the_name_title_footer_and_sandbox_banner():
    for page in ("index.html", "login.html"):
        html = (config.STATIC_DIR / page).read_text(encoding="utf-8")
        assert TITLE in html and FOOTER in html
        assert 'virza<span class="dot">.</span>' in html
        assert "SANDBOX" in html


def test_email_sign_off_and_disclosure_name_virza_on_behalf_of_bvs(seeded):
    leads.import_leads()
    outreach.start_outreach("LEAD-LI-001")
    body = db.q1("SELECT body FROM mail_messages WHERE direction='outbound'")["body"]
    assert "Kind regards,\nVirza, an AI assistant, on behalf of BVS Global (sandbox demo)" in body
    assert "written and sent by Virza, an AI assistant, on behalf of BVS Global (sandbox demo), not by a person" in body


def test_disclosure_agrees_with_faq_08():
    faq08 = next(f for f in reference_data.load_faq() if f["id"] == "FAQ-08")["answer"]
    assert "AI assistant" in faq08 and "BVS Global" in faq08
    assert "AI assistant" in writer.AI_DISCLOSURE and "BVS Global" in writer.AI_DISCLOSURE
