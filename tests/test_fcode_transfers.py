import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import PolicyMetadata
from tests.pdf_factory import example

pytestmark = pytest.mark.integration
ENDPOINT = "/api/v1/fcode-transfers"


def create(client, number, code, **values):
    result = client.post("/api/v1/policies", json=example(number, f_code=code, **values))
    assert result.status_code == 201, result.text
    return client.get(f"/api/v1/policies/{number}").json()


def snapshot(policy):
    return {"policy_number": policy["values"]["policy_number"],
            "expected_version": policy["metadata"]["version"],
            "expected_f_code": policy["values"]["f_code"]}


def transfer(client, policies, code="NEW001", destination=None):
    body = {"policies": [snapshot(p) for p in policies], "destination_f_code": code}
    if destination:
        body["destination_policy"] = snapshot(destination)
    return client.post(ENDPOINT, json=body)


def read(client, number):
    return client.get(f"/api/v1/policies/{number}?include_archived=true").json()


def test_transfer_selected_only_including_blank_codes_preserves_other_values_and_flags(client, postgres_engine):
    first = create(client, "001", "F001")
    second = create(client, "002", "")
    untouched = create(client, "003", "F001")
    destination = create(client, "004", "F002")
    with Session(postgres_engine) as session:
        metadata = session.scalar(select(PolicyMetadata).where(PolicyMetadata.policy_number == "001"))
        metadata.created_from_commission_bill = "yes"
        metadata.updated_from_commission_bill = "yes"
        session.commit()
    first = read(client, "001")
    result = transfer(client, [first, second], "F002", destination)
    assert result.status_code == 200, result.text
    assert result.json()["updated"] == 2 and result.json()["unchanged"] == 0
    for previous in [first, second]:
        after = read(client, previous["values"]["policy_number"])
        assert after["values"] == {**previous["values"], "f_code": "F002"}
        for flag in ["created_from_commission_bill", "updated_from_commission_bill", "last_import_id", "created_at"]:
            assert after["metadata"][flag] == previous["metadata"][flag]
        assert after["metadata"]["version"] == previous["metadata"]["version"] + 1
        history = client.get(f"/api/v1/policies/{previous['values']['policy_number']}/history").json()["items"][0]
        assert history["action"] == "fcode_transfer" and history["changed_by"] == "local-developer"
        assert history["before"] == previous["values"] and history["after"] == after["values"]
    assert read(client, "003") == untouched and read(client, "004") == destination
    groups = client.get("/api/v1/families?search=F002").json()["items"]
    assert all(len(group["policies"]) == 1 for group in groups)  # Imported F Code no longer groups families.


def test_manual_new_code_is_exact_and_already_matching_policies_are_noops(client):
    first = create(client, "001", "")
    same = create(client, "002", " 000F ")
    result = transfer(client, [first, same], " 000F ")
    assert result.status_code == 200
    assert result.json()["updated"] == result.json()["unchanged"] == 1
    assert read(client, "001")["values"]["f_code"] == " 000F "
    assert read(client, "002") == same


@pytest.mark.parametrize("failure", ["stale", "changed_code", "archived", "missing", "destination_stale", "destination_mismatch"])
def test_invalid_source_or_destination_rolls_back_whole_transfer(client, failure):
    first, second = create(client, "001", "F001"), create(client, "002", "F001")
    destination = create(client, "003", "F002")
    if failure == "stale":
        client.patch("/api/v1/policies/002", json={"expected_version": 1, "values": {"mobile": "CHANGED"}})
    elif failure == "changed_code":
        second["values"]["f_code"] = "WRONG SNAPSHOT"
    elif failure == "archived":
        client.delete("/api/v1/policies/002?expected_version=1")
    elif failure == "missing":
        second["values"]["policy_number"] = "MISSING"
    elif failure == "destination_stale":
        client.patch("/api/v1/policies/003", json={"expected_version": 1, "values": {"f_code": "F003"}})
    result = transfer(client, [first, second], "F999" if failure == "destination_mismatch" else "F002", destination)
    assert result.status_code == (404 if failure == "missing" else 409), result.text
    assert read(client, "001") == first
    assert read(client, "002")["values"]["f_code"] == "F001"


def test_candidate_filters_are_exact_for_fcode_and_can_find_unlinked_policies(client):
    create(client, "001", "F001", policy_holder="Asha One")
    create(client, "002", "F0010", policy_holder="Asha Two")
    create(client, "003", "", policy_holder="Ravi Blank")
    create(client, "004", " \t\n", policy_holder="Ravi Space")
    create(client, "005", "F001", policy_holder="Archived")
    client.delete("/api/v1/policies/005?expected_version=1")
    endpoint = ENDPOINT + "/candidates"
    result = client.get(endpoint, params={"name": "aShA", "policy_number": "00", "f_code": "F001"}).json()
    assert result["total"] == 1 and result["items"][0]["values"]["policy_number"] == "001"
    blanks = client.get(endpoint, params={"without_fcode": True}).json()
    assert {p["values"]["policy_number"] for p in blanks["items"]} == {"003", "004"}
    assert client.get(endpoint, params={"name": "%"}).json()["total"] == 0
    assert client.get(endpoint, params={"limit": 1, "offset": 1}).json()["total"] == 4
    assert client.get(endpoint, params={"f_code": "F001", "without_fcode": True}).status_code == 422


@pytest.mark.parametrize("body", [
    {"destination_f_code": "", "policies": []},
    {"destination_f_code": " \t", "policies": [{"policy_number": "001", "expected_version": 1, "expected_f_code": ""}]},
    {"destination_f_code": 123, "policies": [{"policy_number": "001", "expected_version": 1, "expected_f_code": ""}]},
    {"destination_f_code": "F002", "policies": [{"policy_number": "001", "expected_version": True, "expected_f_code": ""}]},
])
def test_transfer_validation_and_authentication(client, body):
    assert client.post(ENDPOINT, json=body).status_code == 422
    assert client.post(ENDPOINT, json=body, headers={"Authorization": ""}).status_code == 401
    assert client.get(ENDPOINT + "/candidates", headers={"Authorization": ""}).status_code == 401


def test_duplicate_selection_is_rejected_without_writing(client):
    first = create(client, "001", "F001")
    assert transfer(client, [first, first]).status_code == 422
    assert read(client, "001") == first
