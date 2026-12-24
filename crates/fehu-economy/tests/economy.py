#!/usr/bin/env python3
"""One set of rules for three servers of the same economy API: fehu-economy (Rust),
bifrost's examples/economy (Zig) and galdr's examples/economy (Roc).

usage: economy.py fehu=BINARY bifrost=BINARY galdr=BINARY   (any of them)
       environment: PORT (8788), TRANSPORT (httpz, or std_io for bifrost and galdr)

For each server, on a fresh database: the rules of the API, calls that race, the same
random calls (whose answers must be the same everywhere, see WALK), and a kill under
writes, after which every answered write must be there and every unit and cent accounted
for. Standard library only. The same file is in all three repositories.
"""
import collections, concurrent.futures, hashlib, json, os, random, shutil, signal, subprocess, sys, tempfile, threading, time
import http.client

PORT = int(os.environ.get("PORT", "8788"))
API = "/api/v1/economy"
# What fehu-economy answers to the random calls of `walk`. When a rule changes on purpose:
# run this against fehu and put the digest it prints here.
WALK = "b109b819cecd9364"

local = threading.local()


class Down(Exception):
    """The server went away before it answered."""


def request(method, path, body=None, token=None, key=None):
    conn = getattr(local, "conn", None)
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if key:
        headers["Idempotency-Key"] = key
    data = None if body is None else json.dumps(body)
    try:
        if conn is None:
            conn = local.conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=20)
        conn.request(method, path, data, headers)
        r = conn.getresponse()
        text = r.read()
    except (OSError, http.client.HTTPException):
        local.conn = None
        raise Down()
    if r.getheader("Connection", "").lower() == "close":
        conn.close()
        local.conn = None
    return r.status, json.loads(text) if text else None


class Server:
    """A server of the API, started on a fresh directory. Subclasses know what differs:
    how it starts, where keys come from, and the two calls that are not under API."""

    def __init__(self, binary):
        self.binary, self.dir, self.proc = os.path.abspath(binary), tempfile.mkdtemp(prefix="economy-"), None

    def start(self):
        try:
            request("GET", API + "/catalog")
            sys.exit(f"something already answers on :{PORT}; stop it first")
        except Down:
            pass
        self.log = open(os.path.join(self.dir, "log"), "ab")
        self.proc = subprocess.Popen([self.binary, *self.args], cwd=self.dir, env={**os.environ, **self.env()}, stdout=self.log, stderr=self.log)
        for _ in range(300):
            try:
                if request("GET", API + "/catalog")[0] == 200:
                    return
            except Down:
                time.sleep(0.05)
        self.fail("did not start")

    def kill(self):
        self.proc.send_signal(signal.SIGKILL)
        self.proc.wait()

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.kill()
        shutil.rmtree(self.dir)

    def fail(self, why):
        self.log.flush()
        with open(os.path.join(self.dir, "log"), errors="replace") as f:
            print("".join(f.readlines()[-20:]), file=sys.stderr)
        sys.exit(f"{self.name}: {why}")

    def code(self, body):
        return body.get("code")

    def good(self, symbol):
        return self.ok("POST", API + "/admin/goods", {"symbol": symbol}, self.operator, status=201)

    def money(self, account, cents, verb="deposit"):
        return f"{API}/admin/accounts/{account}/{verb}", {"amount_cents": cents}

    def issuer(self, symbol):
        return "issuer_" + symbol

    def ok(self, method, path, body=None, token=None, key=None, status=200):
        s, b = request(method, path, body, token, key)
        if s != status and not (status == 200 and s == 201):
            self.fail(f"{method} {path} {body}: expected {status}, got {s} {b}")
        return b

    def no(self, status, code, method, path, body=None, token=None):
        s, b = request(method, path, body, token)
        if (s, self.code(b) if b else None) != (status, code):
            self.fail(f"{method} {path} {body}: expected {status} {code}, got {s} {b}")

    def check(self, truth, what):
        if not truth:
            self.fail(what)


class Bifrost(Server):
    name = "bifrost"
    args = ["serve", "--transport", os.environ.get("TRANSPORT", "httpz")]

    def env(self):
        return {"ECONOMY_PORT": str(PORT)}

    def keys(self):
        out = subprocess.run([self.binary, "call", "world.open", '{"treasury_cents":100000000000000}'], cwd=self.dir, env={**os.environ, **self.env()}, check=True, stdout=subprocess.PIPE)
        d = json.loads(out.stdout)["data"]
        self.operator, self.game = d["operator_key"], d["game_key"]


class Galdr(Bifrost):
    name, args = "galdr", []

    def env(self):
        return {"PORT": str(PORT), "GALDR_DB": "economy.db", "GALDR_TRANSPORT": os.environ.get("TRANSPORT", "httpz"), "GALDR_TRACE": "writes"}


class Fehu(Server):
    name, args, operator = "fehu", [], "operator-key"

    def env(self):
        return {"FEHU_ADMIN_KEY": self.operator, "FEHU_BIND": f"127.0.0.1:{PORT}", "FEHU_STATE_FILE": "market.json", "RUST_LOG": "warn", "FEHU_RATE_PER_SEC": "1000000",
                "FEHU_RATE_BURST": "1000000", "FEHU_HISTORY_DAYS": "2", "FEHU_WARMUP_HOURS": "1", "FEHU_RESUME": "catch_up", "FEHU_LEDGER_LOG": "100000", "FEHU_JOB_LOG": "100000"}

    def keys(self):
        pass

    def start(self):
        super().start()
        if not hasattr(self, "game"):
            self.game = self.ok("POST", API + "/admin/services", {"name": "game", "scopes": ["provision", "reward", "inventory"]}, self.operator)["api_key"]

    def code(self, body):
        return body["error"]["code"]

    def good(self, symbol):
        return self.ok("POST", "/api/symbols", {"symbol": symbol, "name": symbol, "kind": "good", "unit": "unit", "start_price_cents": 100}, self.operator)

    def money(self, account, cents, verb="deposit"):
        return f"/api/accounts/{account}/{verb}", {"amount_cents": cents}

    def issuer(self, symbol):
        rows = self.ok("GET", API + "/overview", token=self.operator)["wallets"]
        return next(w["wallet"] for w in rows if w["kind"] == "issuer" and w["owner"] == symbol)


class Player:
    def __init__(self, s, name, cents=0):
        p = s.ok("POST", API + "/players", {"external_id": name, "name": name}, s.game)
        self.id, self.account, self.wallet, self.key = p["trader_id"], p["account_id"], p["wallet_id"], p["api_key"]
        if cents:
            path, body = s.money(self.account, cents)
            s.ok("POST", path, body, s.operator)

    def cash(self, s):
        return s.ok("GET", f"{API}/wallets/{self.wallet}", token=self.key)["balance_cents"]

    def goods(self, s):
        return {h["symbol"]: h["qty"] for h in s.ok("GET", f"{API}/players/{self.id}/inventory", token=self.key)["inventory"] if h["qty"]}


def recipe(id, secs, **more):
    return {"id": id, "inputs": [{"symbol": "ORE", "qty": 2}], "outputs": [{"symbol": "INGOT", "qty": 1}], "cost_cents": 50, "duration_secs": secs, "refund_bps": 5000, **more}


def world(s):
    for g in ("ORE", "INGOT"):
        s.good(g)
    s.ok("POST", API + "/admin/catalog", {"symbol": "ORE", "price_cents": 100, "available": 1000000}, s.operator)
    s.ok("POST", API + "/admin/recipes", recipe("smelt", 1), s.operator)
    s.ok("POST", API + "/admin/recipes", recipe("slow", 86400), s.operator)
    s.budget = s.ok("POST", API + "/admin/budgets", {"name": "quests", "cash_cents": 100000}, s.operator)["wallet"]
    s.ok("POST", API + "/admin/rewards", {"id": "daily", "budget": s.budget, "amount_cents": 300}, s.operator)


def audit(s):
    r = s.ok("GET", API + "/reconcile", token=s.operator)
    s.check(r["valid"], f"the books are wrong: {r['issues']}")
    s.check(s.ok("GET", API + "/supply")["balanced"], "the supply does not balance")


def rules(s):
    ada, bob = Player(s, "ada", 10000), Player(s, "bob")
    known = s.ok("POST", API + "/players", {"external_id": "ada"}, s.game)
    s.check(known["trader_id"] == ada.id and not known["created"] and known["api_key"] is None, f"ada was provisioned twice: {known}")
    s.check(len(s.ok("GET", API + "/players?external_id=ada", token=s.game)["players"]) == 1, "ada is not listed")
    s.check(s.ok("GET", API + "/players?external_id=eve", token=s.game)["players"] == [], "eve is listed")
    s.no(401, "unauthenticated" if s.name == "fehu" else "unauthorized", "GET", f"{API}/wallets/{ada.wallet}")
    s.no(403, "forbidden", "GET", f"{API}/wallets/{ada.wallet}", token=bob.key)

    buy = lambda who, symbol, qty: ("POST", API + "/purchases", {"trader_id": who.id, "symbol": symbol, "qty": qty}, who.key)
    r = s.ok(*buy(ada, "ore", 7))
    s.check((r["total_cents"], r["position_qty"], r["units_outstanding"], r["available"]) == (700, 7, 7, 999993), f"a wrong receipt: {r}")
    s.no(422, "catalog_exhausted", *buy(ada, "ORE", 1000000))
    s.no(422, "insufficient_funds", *buy(ada, "ORE", 1000))
    s.no(404, "not_in_catalog", *buy(ada, "INGOT", 1))
    s.no(404, "unknown_symbol", *buy(ada, "GOLD", 1))
    s.no(400, "bad_request", *buy(ada, "ORE", 0))
    s.no(403, "forbidden", "POST", API + "/purchases", {"trader_id": ada.id, "symbol": "ORE", "qty": 1}, bob.key)
    s.ok("POST", API + "/purchases", {"trader_id": ada.id, "symbol": "ORE", "qty": 1}, s.game)
    use = ("POST", API + "/consume", {"trader_id": ada.id, "symbol": "ORE", "qty": 3}, ada.key)
    s.check(s.ok(*use)["position_qty"] == 5, "consuming 3 of 8")
    s.ok(*use)
    s.no(422, "insufficient_inventory", *use)

    pay = lambda a, b, cents: ("POST", API + "/transfers", {"from_account_id": a.account, "to_account_id": b.account, "amount_cents": cents}, ada.key)
    s.ok(*pay(ada, bob, 1000), status=201)
    s.no(400, "invalid_amount", *pay(ada, bob, 0))
    s.no(400, "same_account", *pay(ada, ada, 5))
    s.no(403, "forbidden", *pay(bob, ada, 5))
    s.no(422, "insufficient_funds", *pay(ada, bob, 1000000))
    s.check((ada.cash(s), bob.cash(s)) == (10000 - 800 - 1000, 1000), "balances after a transfer")
    log = s.ok("GET", f"{API}/wallets/{ada.wallet}/transactions", token=ada.key)["entries"]
    s.check([(e["kind"], e["amount_cents"]) for e in log if e["amount_cents"]] == [("transfer_out", -1000), ("purchase", -100), ("purchase", -700), ("deposit", 10000)], f"ada's entries: {log}")

    # One key, one purchase; the answer again; and not for another body.
    path, body = API + "/purchases", {"trader_id": ada.id, "symbol": "ORE", "qty": 5}
    first = s.ok("POST", path, body, ada.key, key="retry-1", status=201)
    s.check(s.ok("POST", path, body, ada.key, key="retry-1", status=201) == first and ada.goods(s) == {"ORE": 7}, "a retry bought again")
    status, _ = request("POST", path, {**body, "qty": 6}, ada.key, "retry-1")
    s.check(status in (409, 422), f"a key was used for two purchases: {status}")

    s.no(404, "unknown_recipe", "POST", API + "/jobs", {"trader_id": ada.id, "recipe": "alchemy"}, ada.key)
    s.no(422, "insufficient_inventory", "POST", API + "/jobs", {"trader_id": ada.id, "recipe": "smelt", "runs": 4}, ada.key)
    s.no(400, "bad_request", "POST", API + "/jobs", {"trader_id": ada.id, "recipe": "smelt", "runs": 0}, ada.key)
    before = ada.cash(s)
    job = s.ok("POST", API + "/jobs", {"trader_id": ada.id, "recipe": "smelt", "runs": 2}, ada.key, status=201)
    s.check((job["status"], job["cost_cents"], job["inputs_cost_cents"], job["outputs"]) == ("running", 100, 400, [{"symbol": "INGOT", "qty": 2}]), f"a wrong job: {job}")
    s.check(job["due_at_ms"] - job["started_at_ms"] == 1000 and ada.goods(s) == {"ORE": 3}, "what a job takes")
    slow = s.ok("POST", API + "/jobs", {"trader_id": ada.id, "recipe": "slow"}, ada.key, status=201)
    done = s.ok("POST", f"{API}/jobs/{slow['id']}/cancel", {}, ada.key)
    s.check((done["status"], done["refunded_cents"]) == ("cancelled", 25), f"a cancelled job: {done}")
    s.no(409, "job_finished", "POST", f"{API}/jobs/{slow['id']}/cancel", {}, ada.key)
    s.no(403, "forbidden", "GET", f"{API}/jobs/{job['id']}", token=bob.key)
    wait_for(s, lambda: s.ok("GET", f"{API}/jobs/{job['id']}", token=ada.key)["status"] == "done", "the job to be done")
    s.check(ada.goods(s) == {"ORE": 1, "INGOT": 2} and ada.cash(s) == before - 100 - 25, "what a job makes")
    s.no(409, "job_finished", "POST", f"{API}/jobs/{job['id']}/cancel", {}, ada.key)
    s.check([j["status"] for j in s.ok("GET", API + "/jobs", token=ada.key)["jobs"]] == ["done", "cancelled"], "ada's jobs")
    cost = {h["symbol"]: h["cost_cents"] for h in s.ok("GET", f"{API}/players/{ada.id}/inventory", token=ada.key)["inventory"]}
    s.check(cost == {"ORE": 100, "INGOT": 500}, f"what they cost: {cost}")

    s.no(400, "bad_request", "POST", API + "/admin/recipes", recipe("bad", 1, outputs=[]), s.operator)
    s.no(404, "unknown_symbol", "POST", API + "/admin/recipes", recipe("bad", 1, outputs=[{"symbol": "GOLD", "qty": 1}]), s.operator)
    s.check(s.ok("POST", API + "/admin/recipes", recipe("spare", 1), s.operator)["version"] == 1, "a recipe's first version")
    s.check(s.ok("POST", API + "/admin/recipes", recipe("spare", 2), s.operator)["version"] == 2, "a recipe's second version")
    s.check(s.ok("DELETE", API + "/admin/recipes/SPARE", token=s.operator)["version"] == 2, "a recipe removed")
    s.check([r["id"] for r in s.ok("GET", API + "/recipes")["recipes"]] == ["SLOW", "SMELT"], "the recipes")

    reward = lambda source, rule="daily": ("POST", API + "/rewards", {"rule": rule, "trader_id": bob.id, "source": source}, s.game)
    one, two = s.ok(*reward("q:1")), s.ok(*reward("q:1"))
    s.check(not one["duplicate"] and two["duplicate"] and one["tx_id"] == two["tx_id"] and bob.cash(s) == 1300, "one source, one reward")
    s.no(404, "unknown_reward_rule", *reward("q:2", "weekly"))
    s.ok("POST", API + "/admin/rewards", {"id": "huge", "budget": s.budget, "amount_cents": 10**9}, s.operator)
    s.no(422, "budget_exhausted", *reward("q:2", "huge"))
    s.ok("POST", f"{API}/admin/budgets/{s.budget}/fund", {"amount_cents": 300}, s.operator)
    budget = s.ok("GET", API + "/budgets", token=s.game)["budgets"][0]
    s.check((budget["balance_cents"], budget["paid_cents"], budget["paid_count"]) == (100000, 300, 1), f"the budget: {budget}")

    issuer = s.issuer("ORE")
    s.check(s.ok("POST", f"{API}/admin/wallets/{issuer}/sweep", {"amount_cents": 300}, s.operator)["swept_cents"] == 300, "a sweep")
    s.no(422, "not_takings", "POST", f"{API}/admin/wallets/{ada.wallet}/sweep", {}, s.operator)
    path, body = s.money(bob.account, 300, "withdraw")
    burned = s.ok("GET", API + "/supply")["burned_cents"]
    s.ok("POST", path, body, s.operator)
    s.check(s.ok("GET", API + "/supply")["burned_cents"] == burned + 300 and bob.cash(s) == 1000, "money destroyed")
    audit(s)


def wait_for(s, truth, what, secs=10):
    end = time.time() + secs
    while not truth():
        s.check(time.time() < end, f"waited {secs} s for {what}")
        time.sleep(0.05)


def outbox(s):
    """Follow the outbox page by page; every number once, and one fact per change."""
    seen, after = [], 0
    while True:
        page = s.ok("GET", f"{API}/outbox?after={after}&limit=100", token=s.game)
        if not page["events"]:
            break
        seen += page["events"]
        after = page["next"]
    s.check([e["seq"] for e in seen] == list(range(1, len(seen) + 1)), "the outbox has gaps or repeats")
    kinds = collections.Counter(e["kind"] for e in seen)
    s.check(not page["gap"] and page["latest"] == len(seen), f"the outbox's end: {page}")
    s.ok("POST", API + "/outbox/ack", {"through": after}, s.game)
    s.check(s.ok("GET", API + "/outbox", token=s.game)["events"] == [], "facts after everything was acknowledged")
    return kinds


def races(s):
    """Things that only one of many callers at the same moment may get."""
    many = concurrent.futures.ThreadPoolExecutor(16)
    crowd = [Player(s, f"racer{i}", 1000) for i in range(16)]
    everyone = lambda f: collections.Counter(many.map(f, range(64)))

    got = everyone(lambda i: s.ok("POST", API + "/rewards", {"rule": "daily", "trader_id": crowd[0].id, "source": "boss:1"}, s.game)["duplicate"])
    s.check(got == {False: 1, True: 63} and crowd[0].cash(s) == 1300, f"one boss, one reward: {got}")

    body = {"from_account_id": crowd[1].account, "to_account_id": crowd[2].account, "amount_cents": 100}
    got = everyone(lambda i: request("POST", API + "/transfers", body, crowd[1].key, f"spend-{i}")[0])
    s.check(got == {201: 10, 422: 54} and (crowd[1].cash(s), crowd[2].cash(s)) == (0, 2000), f"spending 1000 ten times 100: {got}")

    got = everyone(lambda i: json.dumps(s.ok("POST", API + "/transfers", {**body, "from_account_id": crowd[3].account}, crowd[3].key, "the same", status=201), sort_keys=True))
    s.check(len(got) == 1 and crowd[3].cash(s) == 900, f"one key at the same time: {len(got)} answers")

    s.ok("POST", API + "/admin/catalog", {"symbol": "ORE", "price_cents": 100, "available": 5}, s.operator)
    got = everyone(lambda i: request("POST", API + "/purchases", {"trader_id": crowd[4 + i % 12].id, "symbol": "ORE", "qty": 1}, crowd[4 + i % 12].key)[0])
    s.check(got == {201: 5, 422: 59}, f"five units for 64 buyers: {got}")
    s.ok("POST", API + "/admin/catalog", {"symbol": "ORE", "price_cents": 100, "available": 1000000}, s.operator)

    new = many.map(lambda i: s.ok("POST", API + "/players", {"external_id": "newcomer"}, s.game), range(32))
    s.check(len({p["trader_id"] for p in new}) == 1, "one newcomer, two players")
    audit(s)


def walk(s, calls=600):
    """Random calls in a fixed order. Returns a digest of what the server answered."""
    rng = random.Random(20261223)
    people = [Player(s, f"walker{i}", 5000) for i in range(5)]
    jobs, said = [], []
    fields = ("total_cents", "position_qty", "refunded_cents", "cost_cents", "inputs_cost_cents", "duplicate", "amount_cents", "status")
    for i in range(calls):
        a, b, n = rng.choice(people), rng.choice(people), rng.randrange(-1, 9)
        what = rng.randrange(6)
        job = rng.choice(jobs) if jobs else None
        sources = f"walk:{rng.randrange(60)}"
        if what == 0:
            r = request("POST", API + "/transfers", {"from_account_id": a.account, "to_account_id": b.account, "amount_cents": n * 200}, a.key)
        elif what == 1:
            r = request("POST", API + "/purchases", {"trader_id": a.id, "symbol": "ORE", "qty": max(n, 0)}, a.key)
        elif what == 2:
            r = request("POST", API + "/consume", {"trader_id": a.id, "symbol": rng.choice(["ORE", "INGOT", "GOLD"]), "qty": max(n, 0)}, a.key)
        elif what == 3:
            r = request("POST", API + "/jobs", {"trader_id": a.id, "recipe": rng.choice(["slow", "SLOW", "none"]), "runs": max(n, 0)}, a.key)
            if r[0] == 201:
                jobs.append((a, r[1]["id"]))
        elif what == 4 and job:
            r = request("POST", f"{API}/jobs/{job[1]}/cancel", {}, job[0].key)
        else:
            r = request("POST", API + "/rewards", {"rule": "daily", "trader_id": a.id, "source": sources}, s.game)
        status, body = r
        if status >= 500:
            s.fail(f"call {i}: {status} {body}")
        said.append([what, status if status != 201 else 200, s.code(body) if status >= 400 else {k: body[k] for k in fields if k in body}])
    for p in people:
        held = s.ok("GET", f"{API}/players/{p.id}/inventory", token=p.key)["inventory"]
        said.append([p.cash(s), sorted((h["symbol"], h["qty"], h["cost_cents"]) for h in held if h["qty"])])
        log = s.ok("GET", f"{API}/wallets/{p.wallet}/transactions?limit=100", token=p.key)["entries"]
        said.append([(e["kind"], e["amount_cents"], e["balance_cents"], e["symbol"]) for e in log if e["amount_cents"]])
    audit(s)
    if os.environ.get("WALK_LOG"):
        with open(f"{os.environ['WALK_LOG']}.{s.name}", "w") as f:
            f.writelines(json.dumps(x) + "\n" for x in said)
    return hashlib.sha256(json.dumps(said, sort_keys=True).encode()).hexdigest()[:16]


def crash(s):
    """Kill the server under writes, twice; what it answered must be there, once."""
    players = [Player(s, f"crash{i}", 10_000_000) for i in range(8)]
    bought, sure, unsure = collections.Counter(), 0, 0
    for round in range(2):
        stop, lock, pending = threading.Event(), threading.Lock(), {}

        def work(i):
            nonlocal sure
            p, n = players[i], 0
            while not stop.is_set():
                n += 1
                key, body = f"crash-{round}-{i}-{n}", {"trader_id": p.id, "symbol": "ORE", "qty": 1}
                pending[i] = (p, key, body)
                try:
                    status, b = request("POST", API + "/purchases", body, p.key, key)
                except Down:
                    return
                s.check(status == 201, f"a purchase under load: {status} {b}")
                with lock:
                    bought[i] += 1
                    sure += 1
                del pending[i]

        threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
        job = s.ok("POST", API + "/purchases", {"trader_id": players[0].id, "symbol": "ORE", "qty": 2}, players[0].key, status=201)
        bought[0] += 2
        job = s.ok("POST", API + "/jobs", {"trader_id": players[0].id, "recipe": "smelt"}, players[0].key, status=201)
        bought[0] -= 2
        for t in threads:
            t.start()
        time.sleep(0.7)
        s.kill()
        stop.set()
        for t in threads:
            t.join()
        time.sleep(1)  # the job falls due while nobody serves
        s.start()
        # The calls that got no answer, sent again: made once, whichever way it went.
        for i, (p, key, body) in list(pending.items()):
            s.ok("POST", API + "/purchases", body, p.key, key, status=201)
            bought[i] += 1
            unsure += 1
        have = {i: p.goods(s).get("ORE", 0) for i, p in enumerate(players)}
        s.check(have == {i: bought[i] for i in range(8)}, f"after a kill: {dict(bought)} were bought, {have} are there")
        wait_for(s, lambda: s.ok("GET", f"{API}/jobs/{job['id']}", token=players[0].key)["status"] == "done", "the job that fell due during the crash")
        s.check(players[0].goods(s)["INGOT"] == round + 1, "ingots after a crash")
        audit(s)
    return sure, unsure


def main():
    kinds = {c.name: c for c in (Fehu, Bifrost, Galdr)}
    if len(sys.argv) < 2 or any(a.split("=")[0] not in kinds or "=" not in a for a in sys.argv[1:]):
        sys.exit(__doc__)
    walks = {}
    for arg in sys.argv[1:]:
        name, binary = arg.split("=", 1)
        s = kinds[name](binary)
        try:
            s.keys()
            s.start()
            world(s)
            rules(s)
            kinds_seen = outbox(s)
            s.check(kinds_seen["purchased"] == 3 and kinds_seen["reward_paid"] == 1 and kinds_seen["job_done"] == 1 and kinds_seen["transferred"] == 1 and kinds_seen["consumed"] == 2, f"facts: {kinds_seen}")
            races(s)
            walks[name] = walk(s)
            sure, unsure = crash(s)
            outbox(s)
            print(f"{name}: rules, races and outbox ok; walk {walks[name]}; {sure} answered writes and {unsure} cut off survived two kills")
        finally:
            s.close()
            local.conn = None
    for name, digest in walks.items():
        if digest != WALK:
            sys.exit(f"{name} answered the random calls differently: {digest}, expected {WALK} (WALK_LOG=/tmp/walk writes what each said)")


if __name__ == "__main__":
    main()
