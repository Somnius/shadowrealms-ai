from services import auto_join


class Cur:
    def __init__(self, admins):
        self.admins, self.calls, self._rows = admins, [], []

    def execute(self, sql, params=()):
        self.calls.append((" ".join(sql.split()), params))
        if sql.strip().startswith("SELECT"):
            names, creator = params
            self._rows = [{"id": i} for n, i in self.admins.items() if n in names and i != creator]

    def fetchall(self):
        return self._rows


def test_nobody_configured(monkeypatch):
    monkeypatch.delenv("SR_AUTO_JOIN_USERS", raising=False)
    c = Cur({"adminator": 3})
    assert auto_join.join_new_campaign(c, 20, 1) == 0 and c.calls == []


def test_joins_configured_admins_as_admin_role(monkeypatch):
    monkeypatch.setenv("SR_AUTO_JOIN_USERS", " adminator , ghost ")
    c = Cur({"adminator": 3})
    assert auto_join.join_new_campaign(c, 20, 1) == 1
    insert = [p for s, p in c.calls if s.startswith("INSERT")][0]
    assert insert[0] == 20 and insert[1] == 3 and insert[3] == "admin"


def test_creator_is_not_added_twice(monkeypatch):
    monkeypatch.setenv("SR_AUTO_JOIN_USERS", "adminator")
    c = Cur({"adminator": 3})
    assert auto_join.join_new_campaign(c, 20, 3) == 0


def test_failure_never_raises(monkeypatch):
    monkeypatch.setenv("SR_AUTO_JOIN_USERS", "adminator")

    class Boom:
        def execute(self, *a):
            raise RuntimeError("db down")
    assert auto_join.join_new_campaign(Boom(), 20, 1) == 0
