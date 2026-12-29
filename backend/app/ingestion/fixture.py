"""Small built-in example for the explicitly approved local validation workflow."""

from hashlib import sha256

FIXTURE_ID = 9_000_000_000_000_000
COMBINED_ID = FIXTURE_ID + 1
ISSUE = ("Boundary bug in is_eligible: age 18 returns False. Everyone aged 18 or older "
         "must qualify, and age 17 must still return False. Expected is_eligible(18) to return True.")
SOURCE = '''def is_eligible(age: int) -> bool:
    """Return whether the person is at least 18 years old."""
    return age > 18
'''
TESTS = '''from eligibility import is_eligible


def test_boundary():
    assert is_eligible(18) is True, "Age 18 must qualify"


def test_younger():
    assert is_eligible(17) is False, "Age 17 must not qualify"


def test_older():
    assert is_eligible(19) is True, "Age 19 must qualify"
'''
FILES = {"eligibility.py": SOURCE.encode(), "tests/test_eligibility.py": TESTS.encode()}
REVISION = sha256(b"".join(FILES.values())).hexdigest()[:40]
TEST_PATH = "tests/test_eligibility.py"
COMBINED_TESTS = TESTS.replace("is_eligible(18) is True", "is_eligible(18) is False")
COMBINED_FILES = {**FILES, TEST_PATH: COMBINED_TESTS.encode()}
COMBINED_REVISION = sha256(b"".join(COMBINED_FILES.values())).hexdigest()[:40]
FIXTURES = {
    FIXTURE_ID: ("Local/eligibility", REVISION, FILES, ISSUE),
    COMBINED_ID: ("Local/eligibility-with-tests", COMBINED_REVISION, COMBINED_FILES,
                  ISSUE + " Correct the existing outdated test_boundary expectation to assert True."),
}
