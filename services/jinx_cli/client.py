"""Command line for JINX, until the desktop app takes over in Sprint 2. Started by scripts/jinx.

It talks to the gateway and nothing else, exactly like the desktop app will.
"""
import contextlib, json, os, sys
from pathlib import Path

import httpx

from jinx_runtime import http as c_http

from jinx_runtime.errors import Fault, fault_from

HELP = """In a chat:
  /idea <text>         save an idea               /ideas        list your ideas
  /principle <text>    save a principle           /principles   list your principles
  /find <words>        search everything          /new          start a new conversation
  /forget              forget this conversation   /quit         leave (the memory stays unlocked)
  /forget <code>       forget one idea; the code is shown by /ideas"""


class Client:
    def __init__(self, url=None, token=None):
        self.session = None                      # the current conversation
        self.token = token or (Path("/token").read_text().strip() if Path("/token").exists() else "none")
        # Long reads (a full answer streams for minutes) but a connect that gives up in five
        # seconds, so `jinx` against a gateway that is not running says so instead of hanging.
        self.http = c_http.client(url or os.environ.get("JINX_URL", "http://127.0.0.1:8400"), "stream",
                                  headers={"Authorization": f"Bearer {self.token}"})

    def call(self, method, path, body=None):
        try:
            r = self.http.request(method, path, json=body)
        except httpx.HTTPError as e:
            raise Fault("E_BUSY", "JINX is not running. Start it with: docker compose up -d") from e
        if r.status_code in (502, 503) and not r.text.startswith("{"):
            raise Fault("E_BUSY", "JINX is still starting, or a container is down. Look at: docker compose ps")
        if r.is_error:
            raise fault_from(r)
        return r.json()

    def verify(self):
        """Is the database intact, and does the search index still agree with it? One line each."""
        report = self.call("POST", "/internal/v1/verify", {"token": self.token})
        print(f"database: {'intact' if report['ok'] else 'PROBLEMS'}")
        for problem in report["problems"]:
            print(f"  ! {problem}")
        journal = report.get("journal") or {}
        if journal.get("total"):
            states = ", ".join(f"{n} {state}" for state, n in sorted(journal["by_state"].items()))
            print(f"agent:    {journal['total']} actions ({states})"
                  f"{', last ' + journal['last_at'][:19].replace('T', ' ') if journal.get('last_at') else ''}")
            if journal["undoable_without_undo"]:
                print(f"  ! {journal['undoable_without_undo']} of them cannot be undone")
            if journal["unfinished"]:
                print(f"  ! {journal['unfinished']} of them never finished")
        rows, found = report["rows"], report["index"]
        print(f"records:  {rows['thought_seeds']} ideas, {rows['principles']} principles, {rows['messages']} messages")
        print(f"index:    {rows['vector_points']} vectors recorded, model {found['model']}"
              f"{', ' + str(found['other_model']) + ' from another model' if found['other_model'] else ''}")
        for name in found["unreachable"]:
            print(f"  ! the {name} collection cannot be read: run setup again, or rebuild the index")
        for name, count in found["points"].items():
            expected = found["expected"].get(name, 0)
            if count is not None and count != expected:
                print(f"  ! {name}: Qdrant has {count} points, the database expects {expected}"
                      f" (the index catches up on its own; scripts/jinx find still works)")
        return report["ok"]

    # ---------- chat ----------
    def stream(self, text):
        """Yields the lines of one answer. Stopping early also stops the model."""
        body = {"text": text, **({"session_id": self.session} if self.session else {})}
        with self.http.stream("POST", "/v1/chat", json=body) as r:
            if r.is_error:
                r.read()
                raise fault_from(r)
            for line in r.iter_lines():
                part = json.loads(line)
                if part["type"] == "start":
                    self.session = part["session_id"]
                elif part["type"] == "error":
                    raise Fault(part["error"]["code"], part["error"]["message"])
                yield part

    def say(self, text):
        try:
            for part in self.stream(text):
                if part["type"] == "text":
                    print(part["text"], end="", flush=True)
                elif part["type"] == "end" and not part["stats"]["finished"]:
                    print(" […]", end="")
            print()
        except KeyboardInterrupt:
            print("\n(stopped)")

    def chat(self):
        with contextlib.suppress(ImportError):
            import readline                      # noqa: F401  arrow keys and history for input()
        print("Type a message, or /help. Ctrl+C stops an answer.")
        while True:
            try:
                text = input("\nyou > ").strip()
            except (EOFError, KeyboardInterrupt):
                return print()
            try:
                if text in ("/quit", "/exit"):
                    return
                if text.startswith("/"):
                    self.do(*text[1:].split(maxsplit=1))
                elif text:
                    self.say(text)
            except Fault as e:
                print(e.message)

    # ---------- everything else ----------
    def do(self, command, text=""):
        match command:
            case "idea" if text:
                self.call("POST", "/v1/memory/ideas", {"text": text})
                print("Saved.")
            case "principle" if text:
                self.call("POST", "/v1/memory/principles", {"statement": text})
                print("Saved.")
            case "ideas":
                for i in self.call("GET", "/v1/memory/ideas"):
                    print(f"{i['id'][-6:]}  {i['captured_at'][:10]}  {i['status']:8}  {' '.join(i['transcript'].split())[:90]}")
            case "principles":
                for p in self.call("GET", "/v1/memory/principles"):
                    print(f"{p['valid_from'][:10]}  version {p['version']}  {p['statement']}")
            case "find" if text:
                r = self.call("GET", f"/v1/memory/search?{httpx.QueryParams(q=text)}")
                for i in r["items"]:
                    print(f"{i['at'][:10]}  {i['kind']:9}  {' '.join(i['text'].split())[:100]}")
                if not r["complete"]:
                    print("(Search by meaning is not available right now, so only words were compared.)")
                elif not r["items"]:
                    print("Nothing found.")
            case "forget":
                self.forget(text)
            case "new":
                self.session = None
                print("New conversation.")
            case "help":
                print(HELP)
            case "ask" if text:
                self.say(text)
            case "backup":
                r = self.call("POST", "/v1/memory/backup")
                print(f"{r['file']} written and checked ({r['bytes'] / 1e6:.1f} MB)")
            case "status":
                for m in self.call("GET", "/v1/status")["loaded"] or [{}]:
                    print(f"{m['name']}: {round(100 * m['size_vram'] / m['size'])}% on the GPU" if m else
                          "No model is loaded. It loads with your next message.")
            case "lock":
                self.call("POST", "/v1/memory/vault/lock")
                print("Locked.")
            case _:
                print(f"Unknown command, or its text is missing: {command}\n\n{HELP}")

    def forget(self, code):
        if code:
            found = [i["id"] for i in self.call("GET", "/v1/memory/ideas?limit=500") if i["id"].endswith(code)]
            if len(found) != 1:
                raise Fault("E_NOT_FOUND", f"{len(found)} ideas have the code {code}. Look at /ideas.")
            self.call("POST", "/v1/memory/forget", {"kind": "idea", "id": found[0]})
        elif self.session:
            self.call("POST", "/v1/memory/forget", {"kind": "conversation", "id": self.session})
            self.session = None
        else:
            raise Fault("E_VALIDATION", "There is no conversation yet. To forget an idea: /forget <code>")
        print("Forgotten. Backups keep it for at most 4 more weeks.")

    # ---------- key: plain lines that scripts/jinx reads ----------
    def vault(self, action):
        if action == "state":
            s = self.call("GET", "/v1/memory/vault")
            print("unlocked" if s["unlocked"] else "locked" if s["exists"] else "new")
        elif action == "create":
            r = self.call("POST", "/v1/memory/vault/unlock", {"create": True, "device_name": "command line"})
            print(r["key"], r["recovery_code"], r["token"])
        else:                                    # the key or recovery code comes through standard input
            secret, name = sys.stdin.readline().strip(), {"device_name": "command line"} if action == "pair" else {}
            is_key = len(secret) == 64
            r = self.call("POST", "/v1/memory/vault/unlock", {"key" if is_key else "recovery_code": secret, **name})
            print(r.get("key") or secret, r["token"] or "-")


def main(args):
    client = Client()
    try:
        match args:
            case [] | ["chat"]:
                client.chat()
            case ["vault", action]:
                client.vault(action)
            case ["verify"]:
                sys.exit(not client.verify())
            case ["measure", *count]:
                from jinx_cli.measure import measure
                sys.exit(not measure(client, *map(int, count)))
            case [command, *words]:
                client.do(command, " ".join(words))
    except Fault as e:
        sys.exit(e.message)
    except httpx.HTTPError as e:
        sys.exit(f"The connection to JINX broke ({type(e).__name__}). Look at: docker compose ps")


if __name__ == "__main__":
    main(sys.argv[1:])
