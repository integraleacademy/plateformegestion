import pytest
import app as platform


@pytest.mark.parametrize("course,old,new", [("APS", 1650, 1700), ("A3P", 4200, 4250), ("Dirigeant", 4300, 4350)])
def test_proposal_and_preview_use_session_start_and_respect_agreed_amount(course, old, new):
    with platform.app.test_request_context("/price-adaptator"):
        for start, expected in (("2026-11-09", old), ("2027-01-19", new), ("", new)):
            schedule = {course: {"start": start, "discount": 10}}
            proposal = platform.build_price_adaptator_message({"formation": course, "prenom": "Exemple"}, schedule)
            assert proposal["base_price"] == expected
            assert proposal["price"] == round(expected * .9)
            agreed = platform.build_price_adaptator_message({"formation": course}, schedule, price_override=1400)
            assert agreed["price"] == 1400
            assert "1 400" in agreed["html"] and "1 400" in agreed["sms"]
        assert str(new) in platform.price_adaptator()
