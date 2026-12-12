import pytest
import data_masking as dm


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for k in ("LLM_MASKING", "LLM_MASK_COLUMNS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LLM_MASK_SALT", "test-salt")


def test_emails_phones_ssn_masked_in_text():
    out = dm.mask_text("Contact jane.doe@acme.com or +1 (415) 555-0134, SSN 123-45-6789.")
    assert "jane.doe" not in out and "415" not in out and "123-45" not in out
    assert "<EMAIL#" in out and "<PHONE#" in out and "<SSN#" in out


def test_same_value_same_token_different_values_differ():
    a1, a2, b = (dm.mask_text(x) for x in ("a@x.com", "A@X.com", "b@x.com"))
    assert a1 == a2 and a1 != b


def test_card_numbers_need_luhn():
    assert "<CARD#" in dm.mask_text("card 4111 1111 1111 1111 ok")
    assert dm.mask_text("order 1234567890123456") == "order 1234567890123456"


def test_dates_amounts_and_ids_are_left_alone():
    s = "2024-01-15 10:30, revenue 1,234,567.89, order 100200300, v 1.2.3"
    assert dm.mask_text(s) == s


def test_api_keys_and_password_assignments():
    out = dm.mask_text("key=gsk_abcdefghijklmnopqrstuvwx password: hunter22 token=abcd1234")
    assert "gsk_abc" not in out and "hunter22" not in out and "abcd1234" not in out


def test_column_name_rules():
    assert dm.is_sensitive_column("email") and dm.is_sensitive_column("Customer_Name")
    assert dm.is_sensitive_column("firstName") and dm.is_sensitive_column("date_of_birth")
    assert not dm.is_sensitive_column("product_name")
    assert not dm.is_sensitive_column("name")
    assert not dm.is_sensitive_column("email_count")
    assert not dm.is_sensitive_column("revenue")


def test_rows_masked_by_column_but_numbers_untouched():
    rows = [{"customer_name": "Jane Roe", "email": "j@x.com", "revenue": 120.5, "country": "DE"},
            {"customer_name": "Jane Roe", "email": "j@x.com", "revenue": 80, "country": "FR"}]
    out = dm.mask_obj(rows)
    assert out[0]["customer_name"] == out[1]["customer_name"] != "Jane Roe"
    assert "Jane" not in str(out) and "j@x.com" not in str(out)
    assert out[0]["revenue"] == 120.5 and out[0]["country"] == "DE"
    assert rows[0]["customer_name"] == "Jane Roe"          # original not mutated


def test_extra_columns_env(monkeypatch):
    monkeypatch.setenv("LLM_MASK_COLUMNS", "loyalty")
    assert dm.is_sensitive_column("loyalty_id")


def test_can_be_disabled(monkeypatch):
    monkeypatch.setenv("LLM_MASKING", "off")
    assert dm.mask_text("a@b.com") == "a@b.com"
    assert dm.mask_for_llm([{"email": "a@b.com"}]) == str([{"email": "a@b.com"}])


def test_provider_boundary_masks_tool_messages_only(monkeypatch):
    from llm_models import AdaptiveLLMClient
    from llm_client import LLMClient
    seen = {}

    class C(LLMClient):
        def chat_completion(self, model, messages=None, *a, **k):
            seen["m"] = messages
            return "ok"

        def list_models(self):
            return []
    msgs = [{"role": "user", "content": "find bob@x.com"},
            {"role": "tool", "name": "q", "tool_call_id": "1", "content": "[{'e': 'bob@x.com'}]"}]
    AdaptiveLLMClient(C(), "openai").chat_completion("m", messages=msgs)
    assert "bob@x.com" in seen["m"][0]["content"]          # user's own question untouched
    assert "bob@x.com" not in seen["m"][1]["content"]      # data masked
