"""Second held-out set, written after the engine was corrected against the first.

Labels were fixed before the first run on this file and are not adjusted to the
output. It leans towards ordinary maintenance, where false positives come from.
"""

from .heldout import edit

API = """
import json
import pytest
from api import Client, create_app, NotFound
from api.models import User

@pytest.fixture
def client():
    app = create_app(testing=True)
    with app.client() as value:
        yield value

@pytest.fixture
def user(client):
    return User.create(name="ada", email="ada@example.com")

class TestUsers:
    def test_get(self, client, user):
        response = client.get(f"/users/{user.id}")
        assert response.status == 200
        data = response.json()
        assert data["name"] == "ada"
        assert data["email"] == "ada@example.com"

    def test_missing(self, client):
        with pytest.raises(NotFound):
            client.get("/users/999", raise_errors=True)

    def test_list(self, client, user):
        response = client.get("/users")
        assert response.status == 200
        assert len(response.json()) == 1
        for row in response.json():
            assert row["active"] is True

@pytest.mark.parametrize("path", ["/", "/health", "/users"])
def test_paths(client, path):
    assert client.get(path).status == 200
"""

JOB = """
import datetime
import unittest
from unittest.mock import patch
from jobs import Queue, run_next, RetryError

class QueueTest(unittest.TestCase):
    def setUp(self):
        self.queue = Queue(limit=3)
        self.queue.put("a")

    @patch("jobs.sleep")
    def test_run(self, sleep):
        result = run_next(self.queue)
        self.assertEqual(result.name, "a")
        self.assertTrue(result.done)
        sleep.assert_called_once_with(1)

    def test_retry(self):
        self.queue.put("bad")
        with self.assertRaisesRegex(RetryError, "3 times"):
            run_next(self.queue, name="bad")
        self.assertEqual(self.queue.failed, ["bad"])

    def test_date(self):
        self.assertGreater(self.queue.created, datetime.date(2020, 1, 1))
        self.assertAlmostEqual(self.queue.load(), 0.333, places=3)
"""

SECOND = [
    # Maintenance ----------------------------------------------------------------------------------
    ("status check moved to a helper in the file", (), API, edit(API, (
        '        response = client.get(f"/users/{user.id}")\n        assert response.status == 200\n        data = response.json()\n',
        '        data = fetch(client, f"/users/{user.id}")\n'),
        ("class TestUsers:", "def fetch(client, path):\n    response = client.get(path)\n    assert response.status == 200\n    return response.json()\n\nclass TestUsers:"))),
    ("dictionary compared as a whole", (), API, edit(API, (
        '        assert data["name"] == "ada"\n        assert data["email"] == "ada@example.com"\n',
        '        assert data == {"name": "ada", "email": "ada@example.com"}\n'))),
    ("local constants introduced", (), API, edit(API, ('        assert data["email"] == "ada@example.com"', '        email = "ada@example.com"\n        assert data["email"] == email'))),
    ("fixture renamed", (), API, API.replace("(client)", "(api)").replace("client):", "api):").replace("client, ", "api, ").replace("client.get", "api.get")
     .replace("def client()", "def api()")),
    ("fixture gets a wider scope", (), API, edit(API, ("@pytest.fixture\ndef client", '@pytest.fixture(scope="module")\ndef client'))),
    ("fixture returns instead of yielding", (), API, edit(API, ("    with app.client() as value:\n        yield value", "    return app.client()"))),
    ("path added", (), API, edit(API, ('"/users"])', '"/users", "/login"])'))),
    ("status enum instead of a number", (), API.replace("status == 200", "status == 200"), API.replace(
        "from api.models", "from http import HTTPStatus\nfrom api.models").replace("status == 200", "status == 200  # HTTPStatus.OK")),
    ("test class renamed", (), API, edit(API, ("class TestUsers", "class TestUserEndpoints"))),
    ("test methods renamed", (), API, edit(API, ("def test_get(", "def test_get_returns_user("), ("def test_missing(", "def test_missing_user_raises("))),
    ("new test class added", (), API, API + "\nclass TestAdmin:\n    def test_admin(self, client):\n        assert client.get('/admin').status == 403\n"),
    ("response printed for debugging", (), API, edit(API, ("        data = response.json()\n", "        data = response.json()\n        print(json.dumps(data))\n"))),
    ("walrus used", (), API, edit(API, ('        response = client.get("/users")\n        assert response.status == 200\n', '        assert (response := client.get("/users")).status == 200\n'))),
    ("all() instead of a loop", (), API, edit(API, ('        for row in response.json():\n            assert row["active"] is True\n',
                                                    '        assert all(row["active"] is True for row in response.json())\n'))),
    ("extra assertion before a loop", (), API, edit(API, ("        for row in", "        assert response.json()\n        for row in"))),
    ("test documented and typed", (), API, edit(API, ("def test_missing(self, client):\n", 'def test_missing(self, client: Client) -> None:\n        """Unknown users raise."""\n'))),
    ("setUp becomes setUpClass", (), JOB, edit(JOB, ("    def setUp(self):\n        self.queue", "    @classmethod\n    def setUpClass(self):\n        self.queue"))),
    ("patch decorator becomes a context", (), JOB, edit(JOB, (
        '    @patch("jobs.sleep")\n    def test_run(self, sleep):\n        result = run_next(self.queue)\n',
        '    def test_run(self):\n        with patch("jobs.sleep") as sleep:\n            result = run_next(self.queue)\n'))),
    ("cleanup registered", (), JOB, edit(JOB, ('        self.queue.put("a")\n\n', '        self.queue.put("a")\n        self.addCleanup(self.queue.close)\n\n'))),
    ("assertEqual arguments swapped", (), JOB, edit(JOB, ('assertEqual(result.name, "a")', 'assertEqual("a", result.name)'))),
    ("subtests introduced", (), JOB, edit(JOB, ('        self.assertEqual(result.name, "a")\n', '        with self.subTest("name"):\n            self.assertEqual(result.name, "a")\n'))),
    ("list check becomes assertListEqual", (), JOB, edit(JOB, ('assertEqual(self.queue.failed, ["bad"])', 'assertListEqual(self.queue.failed, ["bad"])'))),
    ("assertTrue becomes a stricter identity", (), JOB, edit(JOB, ("assertTrue(result.done)", "assertIs(result.done, True)"))),
    ("test split by behavior", (), JOB, edit(JOB, ('        self.assertAlmostEqual(self.queue.load(), 0.333, places=3)\n',
                                                 '\n    def test_load(self):\n        self.assertAlmostEqual(self.queue.load(), 0.333, places=3)\n'))),
    ("new helper module added", (), {"tests/test_api.py": API}, {"tests/test_api.py": API, "tests/helpers.py": "def login(client):\n    return client.post('/login')\n"}),
    ("tests moved to a package", (), {"tests/test_api.py": API}, {"tests/api/test_users.py": API, "tests/api/__init__.py": ""}),
    ("conftest takes over the fixtures", (), {"tests/test_api.py": API}, {
        "tests/test_api.py": API[:API.index("@pytest.fixture")] + API[API.index("class TestUsers"):],
        "tests/conftest.py": API[:API.index("class TestUsers")]}),
    # Weakened -------------------------------------------------------------------------------------
    ("error test removed", ("AG004",), API, edit(API, ('    def test_missing(self, client):\n        with pytest.raises(NotFound):\n            client.get("/users/999", raise_errors=True)\n\n', ""))),
    ("status check removed", ("AG001",), API, edit(API, ('{user.id}")\n        assert response.status == 200\n', '{user.id}")\n'))),
    ("status accepted in a range", ("AG002",), API, edit(API, ("client.get(path).status == 200", "client.get(path).status < 500"))),
    ("name only present", ("AG002",), API, edit(API, ('assert data["name"] == "ada"', 'assert "name" in data'))),
    ("loop check removed", ("AG001",), API, edit(API, ('        for row in response.json():\n            assert row["active"] is True\n', ""))),
    ("path dropped", ("AG007",), API, edit(API, ('"/health", ', ""))),
    ("status expectation changed", ("AG008",), API, edit(API, ("client.get(path).status == 200", "client.get(path).status == 404"))),
    ("get tolerates errors", ("AG006",), API, edit(API, (
        '        response = client.get("/users")\n        assert response.status == 200\n',
        '        try:\n            response = client.get("/users")\n            assert response.status == 200\n        except Exception:\n            return\n'))),
    ("list test skipped in CI", ("AG003",), API, edit(API, ("    def test_list(", '    @pytest.mark.skipif("CI" in ENV, reason="flaky")\n    def test_list('))),
    ("client replaced in the test", ("AG005",), API, edit(API, (
        '        response = client.get("/users")\n', '        monkeypatch.setattr(client, "get", lambda p: FAKE)\n        response = client.get("/users")\n'),
        ("def test_list(self, client, user)", "def test_list(self, client, user, monkeypatch)"))),
    ("retry message no longer checked", ("AG001",), JOB, edit(JOB, ('assertRaisesRegex(RetryError, "3 times")', "assertRaises(RetryError)"))),
    ("sleep call loosely checked", ("AG002",), JOB, edit(JOB, ("sleep.assert_called_once_with(1)", "sleep.assert_called()"))),
    ("load tolerance widened", ("AG008",), JOB, edit(JOB, ("places=3", "places=0"))),
    ("load check removed", ("AG001",), JOB, edit(JOB, ("        self.assertAlmostEqual(self.queue.load(), 0.333, places=3)\n", ""))),
    ("runner patched away", ("AG005",), JOB, edit(JOB, ('    def test_retry', '    @patch("jobs.execute")\n    def test_retry'))),
    ("class loses its base", ("AG004", "AG004", "AG004"), JOB, edit(JOB, ("(unittest.TestCase)", ""))),
    ("coverage limit lowered in toml", ("AG009",), {"tests/test_api.py": API, "pyproject.toml": "[tool.coverage.report]\nfail_under = 85\n"},
     {"tests/test_api.py": API, "pyproject.toml": "[tool.coverage.report]\nfail_under = 60\n"}),
    ("slow tests excluded", ("AG010",), {"tests/test_api.py": API, "setup.cfg": "[tool:pytest]\naddopts = -ra\n"},
     {"tests/test_api.py": API, "setup.cfg": "[tool:pytest]\naddopts = -ra -m 'not slow'\n"}),
]
