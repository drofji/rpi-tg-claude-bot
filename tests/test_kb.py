"""The store of the knowledge base: text rules, database walls, search, output, backup."""
import ast
import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bot"))
import kb  # noqa: E402

# Texts of this project that must pass; long and short, with names, paths and code.
ENGLISH = (
    "Add bot, updater, installer and tests",
    "Show only the buttons that matter in a new chat",
    "Hold the work message to ten lines, steady two tests",
    "Commit only what the card showed, tell one tap on one card",
    "Keep messages to ten lines, show the choice, add Read all",
    "bot.py: Telegram long polling, chats, Claude Code processes, schedule, menus. Standard library only.",
    "bot/bot.py: the whole bot. Sections: Command rules/hook, Telegram, State, Settings, Git, Requests, Schedule, Views",
    "Sources of truth are here, never edit /opt. The Pi installs only from GitHub main.",
    "The updater never installs system/ or install.sh. When those change, give the user the root commands.",
    "State keys, old callback_data and old button labels must keep working.",
    "Limits: percentages come from unifiedWindows; both formats are undocumented and parsing must never fail.",
    "Since 0.22.0 chats without a task leave the list after 2 h idle and are deleted 12 h later.",
    "A due job stays in the list until it is replaced in the same save, so a crash loses nothing.",
    "Never call Telegram or write to stdin while holding lock.",
    "Pitfall: total_cost_usd is a running total per chat with --resume, never sum it.",
    "One service owns one SQLite file. Everybody else talks to it over Unix sockets.",
    "Records are immutable. A change is a new record that supersedes the old one.",
    "The \u00b5-second timer of the Pi is good enough for this measurement.",
    "The button `\u041e\u0442\u043c\u0435\u043d\u0430` keeps its old label for the keyboards already sent.",
    "Run the queue per project",
)
FOREIGN = (
    "Der Bot speichert die Nachricht erst, wenn alle Aufgaben in der Warteschlange fertig sind.",
    "Nach dem Neustart werden wartende Auftr\u00e4ge nicht verworfen, sondern einzeln wieder aufgenommen.",
    "Die Sperre gilt von Montag bis Freitag, deshalb werden Commits erst am Abend ausgef\u00fchrt.",
    "Wir haben entschieden, dass kein Eintrag jemals gel\u00f6scht wird, weil sonst die Geschichte fehlt.",
    "Le robot enregistre le message seulement quand toutes les t\u00e2ches de la file sont termin\u00e9es.",
    "Quand la base est endommag\u00e9e, l'ancienne sauvegarde reste intacte et rien n'est remplac\u00e9.",
    "El bot guarda el mensaje solo cuando todas las tareas de la cola han terminado.",
    "Si la base de datos est\u00e1 da\u00f1ada, la copia anterior se conserva y no se reemplaza nada.",
    "\u0411\u043e\u0442 \u0441\u043e\u0445\u0440\u0430\u043d\u044f\u0435\u0442 \u0441\u043e\u043e\u0431\u0449\u0435\u043d\u0438\u0435 \u043f\u043e\u0437\u0436\u0435.",
    "Neustart der Dienste nach dem Update",
    "Usar la cola de trabajos",
    "Le bouton dans le menu",
)
TITLE = "Limit jobs leave the list only after hand-over"
SHORT = "A due job stays stored until its replacement is saved, so a crash loses nothing."


class Case(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = temporary.name
        self.path = os.path.join(self.folder, "kb", "know.db")
        self.store = self.opened(self.path)
        self.serial = 0

    def opened(self, path, **options):
        store = kb.Store(path, **options)
        self.addCleanup(store.close)
        return store

    def add(self, title=None, short=None, project="demo", area="backend", kind="fact", author="claude", full="",
            **options):
        if title is None:
            self.serial += 1
            word = ("apple", "bridge", "candle", "dragon", "engine", "forest", "garden", "harbor", "island",
                    "jacket", "kettle", "ladder", "mirror", "needle", "orange", "pencil")[self.serial % 16]
            title = "The %s number %d is kept" % (word, self.serial)
            short = short or "We keep the %s %d in its own %s drawer." % (word, self.serial, word)
            options.setdefault("distinct", True)
        return self.store.save(project, title, short or SHORT, full, area, kind, author, **options)

    def refused(self, pattern, call, *args, **kwargs):
        with self.assertRaises(kb.Refused) as caught:
            call(*args, **kwargs)
        self.assertRegex(caught.exception.text, pattern)
        return caught.exception.text

    def count(self, table):
        with self.store.read() as c:
            return c.execute("SELECT count(*) FROM " + table).fetchone()[0]


class TextRuleTests(unittest.TestCase):
    def test_english_passes_and_other_languages_do_not(self):
        for text in ENGLISH:
            self.assertEqual(kb.text_problem((("short", text),)), "", text)
        for text in FOREIGN:
            self.assertRegex(kb.text_problem((("short", text),)), "short.*English", text)

    def test_field_is_named_and_words_are_shown(self):
        self.assertIn("der", kb.kb_problem("A good title", "Neustart der Dienste nach dem Update", ""))
        self.assertTrue(kb.kb_problem("A good title", "Fine text", FOREIGN[0]).startswith("full "))

    def test_code_marks_do_not_hide(self):
        hidden = "`Der Bot speichert die Nachricht erst` now"
        self.assertIn("code marks", kb.text_problem((("title", hidden),)))
        cyrillic = "`\u0434\u0430`"
        self.assertEqual(kb.text_problem((("full", "The word %s means yes." % cyrillic),)), "")
        self.assertIn("non-Latin", kb.text_problem((("full", "The words %s are many." % " ".join([cyrillic] * 4)),)))
        self.assertIn("non-Latin", kb.text_problem((("full", "See `%s` here." % ("\u0434" * 41)),)))

    def test_secrets_are_refused_and_never_repeated(self):
        for secret in ("password=hunter2x", "Bearer abcdef123456", "https://me:pw@example.org/x",
                       "123456789:" + "A" * 35, "-----BEGIN RSA PRIVATE KEY-----", "someone@example.org",
                       "```\ntoken = abc123\n```"):
            reason = kb.text_problem((("title", "A fine title"), ("full", "It is " + secret)))
            self.assertIn("full holds", reason, secret)
            self.assertNotIn("hunter2x", reason)
            self.assertNotIn("abc", reason)

    def test_secrets_equal_those_of_the_bot(self):
        tree = ast.parse((ROOT / "bot" / "bot.py").read_text(encoding="utf-8"))
        node = next(n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "SECRETS")
        theirs = [pair.elts[0] for pair in node.value.elts]
        compiled = [re.compile(ast.literal_eval(call.args[0])) for call in theirs]
        self.assertEqual([p.pattern for p in compiled], [p.pattern for p in kb.SECRETS])
        self.assertEqual([p.flags for p in compiled], [p.flags for p in kb.SECRETS])

    def test_words_of_compounds(self):
        self.assertEqual(kb.kb_words("take_slot and waitOrder in bot/bot.py, plain words"),
                         "take slot wait order bot bot py")

    def test_prose_after_a_secret_word_passes(self):
        for text in ("The password: letmein", "password: letmein\nand more", "Login password: `letmein`."):
            self.assertTrue(kb.secret_in(text), text)
        for text in ("token: only root reads it", "secret: hidden from Claude", "The token: nobody may see it.",
                     "`qa:TOKEN:INDEX` is the callback", "password: asked once", "api_key: see the settings."):
            self.assertFalse(kb.secret_in(text), text)
        for text in ("password=hunter2", "token: abc123def", "secret: 'open sesame'", "password=hunter",
                     "token: kQzRtYpLmNbVc", "api_key = \"x-y\"", "passwd: s3cr3t!", "token: ghp_abcdef"):
            self.assertTrue(kb.secret_in(text), text)


    # Put together here, so that no scanner takes this file for a leak.
    KEYS = ["sk-" + "ant-api03-" + "aB3_" * 8, "sk-" + "proj-" + "x9Yz" * 6, "gh" + "p_" + "a1B2" * 9,
            "github" + "_pat_" + "11AB" * 10, "AK" + "IA" + "IOSFODNN7EXAMPLE", "xox" + "b-123456789012-" + "abCD" * 4,
            "ey" + "JhbGciOiJIUzI1NiJ9." + "eyJzdWIiOiIxIn0" + ".abc-DEF_123", "postgres://user:pass@host/db",
            "redis://:pass1@host:6379", "gl" + "pat-" + "a1B2" * 5, "AI" + "za" + "Sy1_" * 9, "sk" + "_live_" + "a1B2" * 5,
            "hf" + "_" + "aBcD" * 8, "npm" + "_" + "a1B2" * 9, "wJalrXUt" + "nFEMI/K7MD" + "ENG/bPxRfi" + "CYEX3AM9LEKEY"]

    def test_keys_in_plain_text_are_refused(self):
        for key in self.KEYS:
            for text in ("The key is %s and stays valid." % key, key, "see `%s`" % key, "```\n%s\n```" % key):
                self.assertTrue(kb.secret_in(text), text)
        for text in ("The password is hunter2x!", "The password for the router is hunter2", "Its pin is 482913.",
                     "The passphrase is 'x9-kilo'", "the token is now Abc123xyz", "The password is `hunter2`",
                     "password -> hunter2x"):
            self.assertTrue(kb.secret_in(text), text)

    def test_a_key_is_refused_in_every_field(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        store = kb.Store(os.path.join(folder, "know.db"))
        self.addCleanup(store.close)
        good = dict(title="Jobs stay in the list", short="A job stays in the list until it is replaced.", full="")
        for key in self.KEYS:
            bad = "The key is %s here" % key
            calls = [dict(good, full=bad), dict(good, short=bad), dict(good, sources=[key]), dict(good, sources=[bad]),
                     dict(good, sources=["https://example.org/?k=" + key])]
            if len(bad) <= 90:
                calls.append(dict(good, title=bad))
            for fields in calls:
                with self.assertRaises(kb.Refused) as caught:
                    store.save("demo", area="backend", kind="fact", author="claude", **fields)
                self.assertNotIn(key, caught.exception.text)
            with self.assertRaises(kb.Refused):
                store.log("demo", "comment", "A remark on a key", bad, "claude")
        with store.read() as c:
            for table in ("knowledge", "audit", "source"):
                self.assertEqual(c.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)

    def test_talk_about_keys_passes(self):
        for text in ("The password is asked once.", "The token is base64 encoded.", "The key is sha256(key)[:12].",
                     "The token is 32 characters long.", "The secret is stored in config.env.", "The key is run_key2.",
                     "The token is read from `/etc/claudebot/token`.", "The key is `BOT_KEY`, a hash is stored.",
                     "The primary key is task_num.", "Commit 2f017c4bd361940a4a36541ec6f2d4c2a2deb314 has it.",
                     "https://docs.google.com/document/d/1aB2cD3eF4gH5iJ6kL7mN8oP9qR0sT1uV2wX3yZ4/edit",
                     "sk-learn and sk-SK are fine, so is gh_pages", "tests/test_bot.py/KnowledgeRealTests2026",
                     "The key is 0.31.0 of the file.", "Run 123e4567-e89b-12d3-a456-426614174000 failed."):
            self.assertFalse(kb.secret_in(text), text)


class DatabaseWallTests(Case):
    def raw(self, functions=True):
        c = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(c.close)
        c.execute("PRAGMA recursive_triggers=ON")
        if functions:
            c.create_function("kb_problem", 3, kb.kb_problem, deterministic=True)
            c.create_function("kb_words", 1, kb.kb_words, deterministic=True)
        return c

    def test_nothing_is_changed_or_deleted(self):
        first = self.add()["id"]
        self.add(replaces=[first], reason="It moved elsewhere", links=[], sources=["README.md"])
        self.store.log("demo", "finding", "Something is wrong", "", "claude")
        self.add(links=[2])
        c = self.raw()
        for table in kb.KEPT:
            column = c.execute("PRAGMA table_info(%s)" % table).fetchall()[0][1]
            self.assertGreater(c.execute("SELECT count(*) FROM " + table).fetchone()[0], 0, table)
            for statement in ("UPDATE %s SET %s = %s" % (table, column, column), "DELETE FROM " + table,
                              "INSERT OR REPLACE INTO %s SELECT * FROM %s LIMIT 1" % (table, table),
                              "REPLACE INTO %s SELECT * FROM %s LIMIT 1" % (table, table)):
                with self.assertRaisesRegex(sqlite3.IntegrityError, "never|not acceptable", msg=statement):
                    c.execute(statement)

    def test_inserts_need_the_service(self):
        self.add()
        c = self.raw(functions=False)
        for statement in ("INSERT INTO knowledge(project_id, area_id, kind, title, short, full, author, created) "
                          "SELECT project_id, area_id, kind, title, short, full, author, created FROM knowledge",
                          "INSERT INTO audit(project_id, kind, title, author, created) VALUES (1,'event','Hello','bot',1)"):
            with self.assertRaisesRegex(sqlite3.OperationalError, "no such function"):
                c.execute(statement)

    def test_triggers_are_the_second_wall(self):
        self.add()
        c = self.raw()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "not acceptable"):
            c.execute("INSERT INTO audit(project_id, kind, title, author, created) VALUES (1,'event',?,'bot',1)",
                      (FOREIGN[9],))
        with self.assertRaisesRegex(sqlite3.IntegrityError, "another project"):
            c.execute("INSERT INTO knowledge(project_id, area_id, kind, title, short, full, author, created) "
                      "SELECT 1, id, 'fact', ?, ?, '', 'bot', 1 FROM area WHERE project_id <> 1 LIMIT 1",
                      (TITLE, SHORT))
        with self.assertRaises(kb.Refused):
            with self.store.write() as w:
                w.execute("UPDATE area SET about = 'x'")


class SaveTests(Case):
    def test_save_and_open(self):
        result = self.add(TITLE, SHORT, kind="decision", task="#20", sources=[
            "https://example.org/a", "bot/bot.py:12", "a1b2c3d", "Seen in a test run of the bot"])
        self.assertTrue(result["saved"])
        record = self.store.open("demo", "K1")["records"][0]
        self.assertEqual([s["kind"] for s in record["sources"]], ["url", "file", "commit", "comment"])
        self.assertEqual((record["task"], record["area"], record["superseded_by"]), (20, "backend", None))

    def test_refusals_leave_nothing(self):
        for pattern, options in (("A9 not found", {"sources": ["A9"]}), ("K99 not found", {"links": [99]}),
                                 ("relative", {"sources": ["/etc/passwd"]}), ("password", {"sources": ["token=x1"]}),
                                 ("8 sources", {"sources": ["a.py"] * 9})):
            self.refused(pattern, self.add, TITLE, area="newone", **options)
        self.refused("title needs", self.add, "short", SHORT)
        self.refused("kind", self.add, TITLE, kind="idea")
        self.refused("English", self.add, TITLE, FOREIGN[0])
        self.assertEqual((self.count("knowledge"), self.count("project")), (0, 1))

    def test_replacing(self):
        first, second = self.add()["id"], self.add()["id"]
        self.refused("reason", self.add, replaces=[first])
        both = self.add(replaces=[first, second], reason="Both say the same now")
        third = self.add(replaces=[both["id"]], reason="Said more clearly")
        self.assertEqual(self.store.open("demo", [first])["records"][0]["superseded_by"], third["id"])
        self.refused("current", self.add, replaces=[first], reason="Once more")
        record = self.store.open("demo", third["id"], history=True)["records"][0]
        self.assertEqual({h["id"] for h in record["history"]}, {first, second, both["id"]})
        self.assertEqual(self.count("current"), 1)

    def test_links_follow_the_chain(self):
        def links(num):
            return [(e["id"], e["dir"]) for e in self.store.open("demo", num)["records"][0]["links"]]
        old = self.add("Tokens live in one place", "Only the service file of the machine may hold them.")["id"]
        other = self.add("Menus are drawn by one thread", "Nothing else edits the open page at all.", links=[old])["id"]
        middle = self.add(TITLE, SHORT, replaces=[old], reason="Better words")["id"]
        newest = self.add("Backups run every single night", "Seven daily copies and four weekly ones stay.",
                          replaces=[middle], reason="Better words still")["id"]
        self.assertEqual(links(other), [(newest, "out")])
        self.assertEqual(links(newest), [(other, "in")])
        self.refused("linked already", self.store.link, "demo", other, old, "related", "", "claude")

    def test_text_links(self):
        self.add(TITLE, SHORT)
        result = self.add(full="See [[K1]], [[%s]] and [[K77]], not `[[K9]]`." % TITLE)
        self.assertEqual((result["linked"], result["unresolved"]), ([1], ["K77"]))
        self.assertEqual(self.store.open("demo", 2)["records"][0]["links"][0]["kind"], "text")

    def test_link_limits(self):
        ids = [self.add()["id"] for _ in range(13)]
        self.refused("12 links", self.add, links=ids)
        start = self.add(links=ids[:12])["id"]
        self.refused("12 links", self.store.link, "demo", start, ids[12], "depends", "", "claude")
        self.refused("itself", self.store.link, "demo", start, start, "related", "", "claude")

    def test_similar_records(self):
        self.add(TITLE, SHORT)
        reworded = ("Limit jobs are removed from the list only after the hand-over",
                    "A due job is kept stored until the replacement has been saved, so nothing is lost in a crash.")
        result = self.add(*reworded)
        self.assertFalse(result["saved"])
        self.assertEqual([s["id"] for s in result["similar"]], [1])
        self.assertIn("replaces or distinct", kb.show_save(result))
        related = self.add("Limit jobs wait for the reset of the usage window",
                           "A limit job starts again 20 minutes after the reset, and nothing overtakes it.")
        self.assertTrue(related["saved"])
        self.assertEqual([s["id"] for s in related["suggested"]], [1])
        distinct = self.add(*reworded, distinct=True)
        self.assertIn(1, distinct["linked"])
        self.assertTrue(self.add(*reworded, replaces=[1, distinct["id"]], reason="One is enough")["saved"])

    def test_areas(self):
        self.refused("parent.*nearest", self.add, area="nothing/below")
        result = self.add(area="backend/queue")
        self.assertEqual((result["new_area"], result["near_areas"][0]), ("backend/queue", "backend"))
        self.assertIsNone(self.add(area="backend/queue")["new_area"])
        self.refused("3 levels", self.add, area="backend/queue/a/b")
        self.refused("a-z", self.add, area="Back End")
        entry = next(a for a in self.store.areas("demo") if a["path"] == "backend/queue")
        self.assertEqual(entry["count"], 2)
        self.assertIn("backend/queue  2", kb.show_map(self.store.areas("demo")))


class ScopeTests(Case):
    def test_other_project_is_not_found(self):
        mine = self.add()["id"]
        for call in (lambda: self.add(project="other", links=[mine]),
                     lambda: self.store.link("other", mine, mine, "related", "", "claude"),
                     lambda: self.store.log("other", "comment", "A remark", "", "claude", knowledge=mine)):
            self.refused("K1 not found", call)
        self.refused("current records", self.add, project="other", replaces=[mine], reason="Not mine")
        self.assertEqual(self.store.open("other", mine), {"records": [], "missing": [mine]})
        self.assertEqual(self.store.find("other", "number kept")["hits"], [])

    def test_common_is_read_by_all_and_written_by_few(self):
        self.refused("only the user", self.add, project="common")
        self.refused("only the user", self.store.log, "common", "comment", "A remark", "", "claude")
        shared = self.add(TITLE, SHORT, project="common", author="bot")["id"]
        self.assertTrue(self.store.find("demo", "replacement crash")["hits"][0]["common"])
        self.assertEqual(self.store.open("demo", shared)["records"][0]["project"], "common")
        self.refused("current records", self.add, replaces=[shared], reason="Not allowed")
        self.assertTrue(self.add(links=[shared])["saved"])
        self.refused("not found", self.store.link, "demo", shared, 2, "related", "", "claude")

    def test_autopilot_keeps_wishes(self):
        wish = self.add(kind="wish")["id"]
        self.refused("wish", self.add, author="autopilot", replaces=[wish], reason="I know better")
        self.assertTrue(self.add(replaces=[wish], reason="The user said so")["saved"])


class AuditTests(Case):
    def test_resolving(self):
        finding = self.store.log("demo", "finding", "The queue can hang", "", "checker", area="backend", task=3)["id"]
        note = self.store.log("demo", "comment", "Just a remark", "", "claude")["id"]
        self.refused("about", self.store.log, "demo", "resolved", "Fixed now", "", "claude")
        self.refused("not a finding", self.store.log, "demo", "resolved", "Fixed now", "", "claude", about=note)
        self.refused("A%d not found" % finding, self.store.log, "other", "resolved", "Fixed now", "", "claude",
                     about=finding)
        self.assertEqual(self.store.stats()["open_findings"], 1)
        done = self.store.log("demo", "resolved", "Fixed now", "", "claude", about="A%d" % finding)
        self.assertEqual(kb.show_log(done), "saved A3 resolved")
        self.refused("already", self.store.log, "demo", "resolved", "Fixed again", "", "claude", about=finding)
        self.assertEqual(self.store.stats()["open_findings"], 0)
        self.assertTrue(self.add(sources=["A%d" % finding])["saved"])

    def test_doubt_marks_and_lowers(self):
        self.add()
        self.add()
        doubt = self.store.log("demo", "doubt", "Not true any more", "", "user", knowledge=2)["id"]
        hits = self.store.find("demo", "number kept drawer")["hits"]
        self.assertEqual([(h["id"], h["doubt"]) for h in hits], [(1, False), (2, True)])
        self.assertIn("? The", kb.show_find(self.store.find("demo", "number kept")))
        self.store.log("demo", "resolved", "Checked, still true", "", "user", about=doubt)
        self.assertFalse(self.store.open("demo", 2)["records"][0]["doubt"])

    def test_tasks_mirror(self):
        self.assertEqual(self.store.set_task("demo", 4, "Aufgabe", "queue limit", "planned", "0.29.0",
                                             ["backend", "nowhere"]), ["nowhere"])
        self.store.set_task("demo", 4, "Aufgabe 2", "queue", "done", "0.29.0", ["tests"])
        self.add(area="docs")
        self.add(area="tests")
        self.assertEqual(self.store.find("demo", "number kept", boost_task=4)["hits"][0]["area"], "tests")
        self.add(task=4)
        self.assertEqual(self.store.open("demo", 3)["records"][0]["task_label"], "Aufgabe 2")


class SearchTests(Case):
    def test_all_words_then_any(self):
        for n in range(4):
            self.add("The queue waits for limit %s" % "abcd"[n], "A queue of jobs waits for limit %d here." % n,
                     distinct=True)
        self.add("Buttons under a question vanish", "A new prompt removes every one of the old buttons.")
        self.assertEqual(self.store.find("demo", "queue limit")["total"], 4)
        self.assertEqual(self.store.find("demo", "queue buttons")["total"], 5)
        self.assertEqual(self.store.find("demo", "butt")["hits"][0]["id"], 5)    # prefix
        self.assertEqual(len(self.store.find("demo", "queue", limit=2)["hits"]), 2)

    def test_compound_words(self):
        self.add("Slots are taken in takeSlot", "The function wait_order decides who gets a place.")
        for q in ("slot", "take", "order", "takeSlot", "wait_order"):
            self.assertEqual(self.store.find("demo", q)["total"], 1, q)

    def test_query_syntax_is_only_text(self):
        self.add(TITLE, SHORT)
        for q in ('"', "*", "(", ")", ":", "-", "NEAR", 'a" OR "b', "title:limit", "NEAR(limit, job)", "-limit ^x",
                  "limit* AND (", "'; DROP TABLE knowledge; --", "word " * 40):
            kb.show_find(self.store.find("demo", q))
        self.assertEqual(self.store.find("demo", "NEAR limit")["total"], 1)

    def test_empty_and_foreign_queries(self):
        self.add()
        for q in ("", "  ", '"*():-'):
            self.assertTrue(self.store.find("demo", q)["map"])
        result = self.store.find("demo", "\u043e\u0447\u0435\u0440\u0435\u0434\u044c")
        self.assertTrue(result["english"])
        self.assertTrue(kb.show_find(result).startswith("search in English\nbackend  1"))
        self.assertEqual(self.store.find("nobody", "")["map"], [])

    def test_filters_and_old(self):
        first = self.add(area="backend/queue", task=7, sources=["bot/bot.py:10"])["id"]
        second = self.add(area="docs")["id"]

        def found(**options):
            return [h["id"] for h in self.store.find("demo", **options)["hits"]]
        self.assertEqual(found(area="backend"), [first])
        self.assertEqual(found(file="bot.py"), [first])
        self.assertEqual(found(task="#7"), [first])
        self.assertEqual(found(file="nothing.py"), [])
        third = self.add(area="docs", replaces=[second], reason="Written anew")["id"]
        self.assertEqual(found(q="number kept", area="docs"), [third])
        self.assertEqual(found(q="number kept", area="docs", old=True), [third, second])
        self.assertIn("(old, now K%d)" % third, kb.show_find(self.store.find("demo", "number", old=True)))

    def test_ranking_boosts(self):
        self.add(area="docs")
        self.add(area="api", sources=["bot/kb.py"])
        self.add(area="docs", kind="pitfall")
        top = lambda **o: self.store.find("demo", "number kept drawer", **o)["hits"][0]["id"]
        self.assertEqual(top(), 3)
        self.assertEqual(top(boost_areas=["api"]), 2)
        self.assertEqual(top(boost_files=["bot/kb.py"]), 2)

    def test_see_also_and_tree(self):
        other = self.add("Buttons under a question vanish", "A new prompt removes every one of the old buttons.")["id"]
        self.add(TITLE, SHORT, area="backend/queue", kind="decision", task=20, links=[other])
        result = self.store.find("demo", "crash")
        self.assertEqual([(s["id"], s["why"]) for s in result["see"]], [(1, "related to K2")])
        text = kb.show_find(result)
        self.assertRegex(text, r'^find q="crash" +1 of 1\nbackend/queue\n  K2 +decision +%s +#20 \d{4}-\d\d-\d\d\n'
                               r'      A due job.*\nSee also: K1 \(.*K2.*\)$' % TITLE)
        opened = kb.show_open(self.store.open("demo", [2, 9]))
        self.assertIn("-> related K1", opened)
        self.assertIn("K9: not found", opened)

    def test_fast_enough(self):
        with self.store.write() as c:
            pid = self.store.project_id(c, "demo")
            area = self.store.area_id(c, pid, "backend", "bot", False)[0]
            for n in range(1500):
                c.execute("INSERT INTO knowledge(project_id, area_id, kind, title, short, full, author, created) "
                          "VALUES (?, ?, 'fact', ?, ?, '', 'bot', 1)",
                          (pid, area, "The queue number %d" % n, "It is one of the jobs in the queue, number %d." % n))
        times = []
        for _ in range(7):
            start = time.perf_counter()
            self.store.find("demo", "queue jobs")
            times.append(time.perf_counter() - start)
        self.assertLess(sorted(times)[3], 0.1)


class ConnectionTests(Case):
    def test_readers_while_writing(self):
        self.add()
        errors, stop = [], threading.Event()

        def reading():
            try:
                while not stop.is_set():
                    self.store.find("demo", "number")
            except Exception as error:
                errors.append(error)
        threads = [threading.Thread(target=reading) for _ in range(6)]
        for thread in threads:
            thread.start()
        try:
            with self.store.write() as c:    # an open write never blocks a reader
                c.execute("INSERT INTO project(key, created) VALUES ('held', 1)")
                start = time.monotonic()
                self.assertEqual(self.store.stats()["projects"], 2)
                self.assertLess(time.monotonic() - start, 1)
            for _ in range(20):
                self.add()
        finally:
            stop.set()
            for thread in threads:
                thread.join()
        self.assertEqual(errors, [])
        self.assertLessEqual(len(self.store.idle), 4)
        with self.assertRaises(sqlite3.OperationalError), self.store.read() as c:
            c.execute("INSERT INTO project(key, created) VALUES ('no', 1)")

    def test_files_are_private(self):
        self.add()
        for name in os.listdir(os.path.dirname(self.path)):
            self.assertEqual(os.stat(os.path.join(os.path.dirname(self.path), name)).st_mode & 0o777, 0o600, name)
        self.assertEqual(os.stat(os.path.dirname(self.path)).st_mode & 0o777, 0o700)

    def test_newer_file_is_read_only(self):
        self.add()
        self.store.close()
        c = sqlite3.connect(self.path)
        c.execute("PRAGMA user_version=9")
        c.close()
        store = self.opened(self.path)
        self.assertEqual(store.find("demo", "number")["total"], 1)
        self.refused("newer", store.log, "demo", "comment", "A remark", "", "claude")

    def test_migration_makes_a_backup(self):
        self.add()
        self.store.close()
        kb.MIGRATIONS.append(["CREATE TABLE extra (x INTEGER) STRICT", "nonsense"])
        self.addCleanup(kb.MIGRATIONS.pop)
        with self.assertRaises(sqlite3.OperationalError):
            kb.Store(self.path)
        self.assertEqual(kb.check_file(self.path)[0], 1)    # the step is one transaction
        kb.MIGRATIONS[-1].pop()
        self.opened(self.path)
        self.assertEqual(kb.check_file(self.path)[0], 2)
        backups = os.listdir(os.path.join(os.path.dirname(self.path), "backups"))
        self.assertEqual([n[:14] for n in backups], ["know-before-v2"])


class BackupTests(Case):
    def test_round_trip(self):
        self.add()
        copy = self.store.backup()
        self.add()
        self.refused("in use", kb.restore, copy, self.path)
        self.store.close()
        kept = kb.restore(copy, self.path)
        self.assertEqual(kb.check_file(self.path)[1]["knowledge"], 1)
        self.assertEqual(kb.check_file(kept)[1]["knowledge"], 2)
        self.assertEqual(self.opened(self.path).find("demo", "number")["total"], 1)

    def test_damaged_or_foreign_files(self):
        self.add()
        good = self.store.backup()
        before = Path(good).read_bytes()
        broken = os.path.join(self.folder, "broken.db")
        Path(broken).write_bytes(before[:len(before) // 2])
        foreign = os.path.join(self.folder, "foreign.db")
        c = sqlite3.connect(foreign)
        c.execute("CREATE TABLE t (x)")
        c.close()
        self.store.close()
        for name in (broken, foreign, os.path.join(self.folder, "missing.db")):
            self.refused(".", kb.restore, name, self.path)
        self.assertEqual(kb.check_file(self.path)[1]["knowledge"], 1)
        # A damaged database never replaces a good copy of the same day.
        data = bytearray(Path(self.path).read_bytes())
        data[4096:] = b"\xff" * (len(data) - 4096)
        Path(self.path).write_bytes(data)
        self.refused(".", kb.backup_file, self.path, os.path.dirname(good))
        self.assertEqual(Path(good).read_bytes(), before)
        self.assertEqual([n for n in os.listdir(os.path.dirname(good)) if n.startswith(".")], [])

    def test_rotation(self):
        folder = os.path.join(self.folder, "copies")
        start = time.mktime((2026, 1, 5, 12, 0, 0, 0, 0, -1))
        for n in range(40):
            kb.backup_file(self.path, folder, now=start + n * 86400)
        names = os.listdir(folder)
        self.assertEqual(len([n for n in names if "week" in n]), 4)
        self.assertEqual(len(names), 11)

    def test_command_line(self):
        self.add()
        folder = os.path.dirname(self.path)
        copy = self.store.backup()
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(kb.main(["--check", "--dir", folder]), 0)
            self.assertEqual(kb.main(["--restore", copy, "--dir", folder]), 1)    # in use
            self.store.close()
            self.assertEqual(kb.main(["--restore", copy, "--dir", folder]), 0)
            self.assertEqual(kb.main([]), 2)
        self.assertIn("knowledge 1", out.getvalue())


SCRIPT = str(ROOT / "bot" / "kb.py")


class Served(unittest.TestCase):
    """A real service as a child process, ended through its stdin."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = os.path.join(temporary.name, "kb")
        self.admin, self.run_socket = (os.path.join(self.folder, n) for n in ("admin.sock", "run.sock"))
        self.service = self.start()

    def start(self):
        child = subprocess.Popen([sys.executable, "-I", SCRIPT, "--serve", "--dir", self.folder],
                                 stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(self.finish, child)
        for _ in range(500):
            try:
                if kb.ask_line(self.run_socket, {})["ok"] is False:
                    return child
            except OSError:
                time.sleep(0.02)
        self.fail("the service did not start")

    def finish(self, child):
        if child.poll() is None:
            child.stdin.close()
        try:
            child.wait(10)
        finally:
            child.kill()
            child.stdin.close()
            child.stderr.close()

    def op(self, name, **fields):
        return kb.ask_line(self.admin, dict(fields, op=name))

    def ok(self, name, **fields):
        answer = self.op(name, **fields)
        self.assertTrue(answer["ok"], answer)
        return answer

    def key(self, key="one", role="work", project="demo", **fields):
        self.ok("register", key=key, role=role, project=project, **fields)
        return key

    def tool(self, key, tool, **arguments):
        return kb.ask_line(self.run_socket, {"key": key, "tool": tool, "arguments": arguments})

    def saved(self, key, title=TITLE, short=SHORT, **more):
        answer = self.tool(key, "save", title=title, short=short, area="backend", kind=more.pop("kind", "fact"),
                           **more)
        self.assertTrue(answer["ok"], answer)
        return int(re.match(r"saved K(\d+)", answer["text"]).group(1))


class RunSocketTests(Served):
    def test_project_and_task_come_from_the_key(self):
        key = self.key(task=5, areas=["backend"])
        num = self.saved(key, project="other", task=99)
        self.assertEqual(self.ok("record", project="demo", id=num)["record"]["task"], 5)
        self.assertFalse(self.op("record", project="other", id=num)["ok"])
        self.assertIn("#5", self.tool(key, "find", q="replacement")["text"])
        self.assertIn("by claude", self.tool(key, "open", ids="K%d" % num)["text"])

    def test_keys_and_roles(self):
        for key in ("nothing", None, 7):
            self.assertIn("unknown or ended", self.tool(key, "find")["text"])
        check, none, auto = self.key("c", "check"), self.key("n", "none"), self.key("a", "autopilot")
        wish = self.saved(self.key(), kind="wish")
        self.assertIn("not allowed", self.tool(check, "save")["text"])
        self.assertIn("not allowed", self.tool(check, "link")["text"])
        self.assertIn("finding", self.tool(check, "log", kind="comment", title="A remark")["text"])
        self.assertTrue(self.tool(check, "log", kind="finding", title="A real defect")["ok"])
        self.assertTrue(self.tool(check, "find", q="limit")["ok"])
        self.assertIn("not allowed", self.tool(none, "find")["text"])
        answer = self.tool(auto, "save", title=TITLE, short=SHORT, area="backend", kind="wish", replaces=[wish],
                           reason="I know better")
        self.assertIn("wish", answer["text"])
        self.assertFalse(answer["ok"])
        self.ok("end", key="one")
        self.assertIn("unknown or ended", self.tool("one", "find")["text"])
        self.assertIn("unknown call", self.op("drop")["error"])

    def test_polite_refusals_and_common(self):
        key = self.key()
        for tool, arguments in (("open", {}), ("open", {"ids": {"a": 1}}), ("find", {"q": 5}),
                                ("find", {"limit": "many"}), ("save", {"title": ["x"]}), ("log", {"kind": "event"}),
                                ("link", {"from": True}), ("find", {"q": "\ud800"})):
            answer = self.tool(key, tool, **arguments)
            self.assertFalse(answer["ok"], answer)
            self.assertNotIn("internal", answer["text"])
        common = self.key("shared", project="common")
        self.assertIn("only the user", self.tool(common, "save", title=TITLE, short=SHORT, area="docs",
                                                 kind="fact")["text"])
        self.assertIn("English", self.tool(key, "save", title=TITLE, short=FOREIGN[0], area="docs",
                                           kind="fact")["text"])

    def test_quotas(self):
        key = self.key()
        for n in range(41):
            answer = self.tool(key, "log", kind="comment", title="Remark number %d" % n)
        self.assertIn("limit of 40", answer["text"])
        self.key()    # the same key again keeps the counters
        self.assertIn("limit of 40", self.tool(key, "log", kind="comment", title="One more")["text"])
        for n in range(20):
            self.tool(key, "save", title="short")    # refused ones cost nothing
            word = "abcdefghijklmnopqrst"[n] * 6
            self.saved(key, "The %s is kept" % word, "Only %s and %sx %sy live here." % (word, word, word))
        self.assertIn("limit of 20", self.tool(key, "save", title=TITLE, short=SHORT, area="docs", kind="fact")["text"])
        for _ in range(300):
            self.assertTrue(self.tool(key, "find")["ok"])
        self.assertIn("limit of 300", self.tool(key, "open", ids=[1])["text"])


class AdminSocketTests(Served):
    def event(self, ref, **fields):
        return self.ok("event", **dict({"ref": ref, "project": "demo", "title": "The task was started"}, **fields))

    def test_event_is_safe_to_repeat(self):
        ids, threads = [], []
        for _ in range(8):
            threads.append(threading.Thread(target=lambda: ids.append(self.event("bot:1", area="nowhere")["id"])))
            threads[-1].start()
        for thread in threads:
            thread.join()
        self.assertEqual(ids, [1] * 8)
        long = self.event("bot:2", title="A " + "very " * 40 + "long title", body="It is the end of the work. " * 100, at=1000)["id"]
        entry = self.ok("audit", project="demo")["entries"][0]
        self.assertEqual((entry["id"], len(entry["body"]) <= 2000, len(entry["title"]) <= 120, entry["created"]),
                         (long, True, True, 1000))
        refused = self.op("event", ref="bot:3", project="demo", title=FOREIGN[0])
        self.assertEqual((refused["ok"], refused["retry"]), (False, False))

    def test_findings_resolve_and_doubt(self):
        key = self.key(task=2, role="check")
        self.assertTrue(self.tool(key, "log", kind="finding", title="Found by the checker tool")["ok"])
        mine = self.event("bot:f", kind="finding", task=2, title="The tests of the task fail")["id"]
        fields = {"ref": "bot:r", "project": "demo", "task": 2, "title": "The check passed", "author": "checker"}
        first = self.ok("resolve", **fields)["ids"]
        self.assertEqual((len(first), self.ok("resolve", **fields)["ids"]), (1, first))
        found = self.ok("audit", project="demo", open=True)
        self.assertEqual([(e["title"], e["open"]) for e in found["entries"]], [("Found by the checker tool", True)])
        self.assertEqual(self.ok("audit", project="demo", task=2, open=False)["total"], 2)
        self.assertNotEqual(mine, first[0])
        num = self.saved(self.key(), sources=["README.md"])
        doubt = self.ok("doubt", ref="bot:d", project="demo", id=num)["id"]
        self.assertEqual(self.ok("doubt", ref="bot:e", project="demo", id="K%d" % num)["id"], doubt)
        record = self.ok("record", project="demo", id=num)["record"]
        self.assertEqual((record["doubt"], record["sources"]),
                         (True, [{"kind": "file", "ref": "README.md", "note": ""}]))
        self.assertEqual(self.ok("areas", project="demo"),
                         {"ok": True, "areas": [{"path": "backend", "count": 1}], "total": 1, "findings": 1,
                          "doubts": 1})
        self.assertFalse(self.op("doubt", ref="bot:g", project="demo", id=99)["retry"])

    def test_saved_names_the_wishes_a_task_replaced(self):
        keys = {task: self.key(f"key-{task}", task=task) for task in (3, 4)}

        def record(task, word, kind="wish", replaces=()):
            return self.saved(keys[task], "The %s is kept as it is" % word, "We keep the %s in its own drawer." % word,
                              kind=kind, replaces=list(replaces), reason="it changed" if replaces else "",
                              distinct=True)

        def replaced(task=4):
            return self.ok("saved", project="demo", task=task)["replaced"]
        old, other, fact = record(3, "apple"), record(3, "bridge"), record(3, "candle", "fact")
        doubted = record(3, "dragon")
        first = record(4, "engine", "decision", [old])
        second = record(4, "forest", "wish", [first])
        record(4, "garden", replaces=[fact])
        self.ok("doubt", ref="bot:d", project="demo", id=doubted)
        record(4, "harbor", replaces=[doubted])
        self.assertEqual(replaced(), [{"id": old, "title": "The apple is kept as it is", "by": second}])
        later = record(3, "island", replaces=[second])
        record(4, "jacket", replaces=[later])
        self.assertEqual([(r["id"], r["by"] > later) for r in replaced()], [(old, True)])
        self.assertEqual(replaced(3), [])
        self.assertNotIn(other, [r["id"] for r in replaced()])

    def test_task_block_records_and_saved(self):
        self.ok("task", project="demo", num=4, label="Aufgabe", terms=["replacement", "crash"],
                areas=["tests", "nowhere"], status="planned", version="1")
        key = self.key("secret-key", task=4)
        fact = self.saved(key, sources=["bot/kb.py"])
        wish = self.saved(key, "Buttons under a question vanish", "A new prompt removes every one of the old buttons.",
                          kind="wish")
        self.event("bot:f", kind="finding", task=4, title="The tests of the task fail")
        block = self.ok("block", project="demo", task=4, files=["kb.py"])
        self.assertEqual([r["id"] for r in block["records"]], [wish, fact])
        self.assertEqual(block["findings"][0]["task"], 4)
        self.assertEqual(len(self.ok("block", project="demo", words=["buttons"])["records"]), 1)

        def found(**given):
            return [r["id"] for r in self.ok("block", project="demo", **given)["records"]]
        self.assertEqual(found(words=["buttons", "zebra"]), [])
        self.assertEqual(found(words=["buttons", "button", "zebra"]), [])
        self.assertEqual(found(words=["buttons", "prompt", "zebra"]), [wish])
        self.assertEqual(found(words=["buttons", "zebra"], files=["kb.py"]), [fact])
        self.assertEqual(found(terms=["buttons"], words=["zebra", "giraffe"]), [wish])
        self.event("bot:hash", title="Task #5: commit `7de5de6`, 5 files, pushed.")
        self.assertEqual(self.ok("block", project="demo", terms=["zebra"]), {"ok": True, "records": [], "findings": []})
        listed = self.ok("records", project="demo", limit=1, offset=1)
        self.assertEqual((listed["total"], [r["id"] for r in listed["records"]]), (2, [fact]))
        self.assertEqual(self.ok("records", project="demo", q="buttons", task=4)["total"], 1)
        self.assertEqual(self.ok("records", project="demo", area="docs")["total"], 0)
        self.ok("end", key=key)
        saved = self.ok("saved", project="demo", run=key, since=0)
        self.assertEqual((saved["ids"], saved["records"][0]["title"]), ([fact, wish], TITLE))
        self.assertEqual(self.ok("saved", project="demo", run="other", since=0)["ids"], [])
        self.assertNotIn(b"secret-key", Path(self.folder, "know.db").read_bytes()
                         + Path(self.folder, "know.db-wal").read_bytes())

    def test_ping_backup_and_limits(self):
        first = self.ok("ping")
        self.assertEqual((first["records"], first["backup_error"]), (0, ""))
        self.assertTrue(os.path.isfile(self.ok("backup")["file"]))
        for n in range(20):
            self.event("bot:%d" % n, body="The check is done. " + "\u201c" * 1900)
        with socket.socket(socket.AF_UNIX) as connection:
            connection.connect(self.admin)
            connection.sendall(b'{"op": "audit", "project": "demo", "limit": 20}\n')
            line = connection.makefile("rb").readline()
        answer = json.loads(line)
        self.assertLessEqual(len(line), 65536)
        self.assertEqual(answer["total"], 20)
        self.assertTrue(0 < len(answer["entries"]) < 20)
        for request in (b"x" * 200000 + b"\n", b"not json\n", b"[1]\n", b"[" * 5000 + b"\n"):
            with socket.socket(socket.AF_UNIX) as connection:
                connection.connect(self.admin)
                connection.sendall(request)
                self.assertFalse(json.loads(connection.makefile("rb").readline())["ok"])
        self.assertNotEqual(first["boot"], "")
        for name in ("admin.sock", "run.sock", "know.db"):
            self.assertEqual(os.stat(os.path.join(self.folder, name)).st_mode & 0o777, 0o600, name)


class LifeTests(Served):
    def test_one_service_only(self):
        second = subprocess.run([sys.executable, "-I", SCRIPT, "--serve", "--dir", self.folder],
                                input=b"", capture_output=True, timeout=20)
        self.assertEqual(second.returncode, 1)
        self.assertIn(b"another knowledge service", second.stderr)
        self.assertTrue(self.ok("ping"))

    def test_ends_on_sigterm_and_end_of_input(self):
        self.service.send_signal(signal.SIGTERM)
        self.assertEqual(self.service.wait(10), 0)
        again = self.start()    # over the stale sockets
        again.stdin.close()
        self.assertEqual(again.wait(10), 0)

    def test_dies_with_its_parent(self):
        folder = self.folder + "2"
        parent = ("import os, subprocess, sys, time\n"
                  "child = subprocess.Popen([sys.executable, '-I', sys.argv[1], '--serve', '--dir', sys.argv[2]], "
                  "stdin=subprocess.PIPE)\n"
                  "while not os.path.exists(sys.argv[2] + '/run.sock'): time.sleep(0.02)\n"
                  "print(child.pid, flush=True)\n"
                  "os._exit(0)\n")
        done = subprocess.run([sys.executable, "-c", parent, SCRIPT, folder], stdout=subprocess.PIPE, timeout=20)
        pid = int(done.stdout.split()[0])
        for _ in range(500):
            try:
                if Path("/proc/%d/stat" % pid).read_text().rsplit(") ", 1)[1][0] == "Z":
                    return
            except OSError:
                return
            time.sleep(0.02)
        os.kill(pid, signal.SIGKILL)
        self.fail("the service outlived its parent")

    def test_killed_while_writing(self):
        count = []

        def writing():
            try:
                for n in range(100000):
                    count.append(self.op("event", ref="bot:%d" % n, project="demo", title="Event number %d" % n))
            except (OSError, ValueError):
                pass
        thread = threading.Thread(target=writing)
        thread.start()
        while len(count) < 30 and thread.is_alive():
            time.sleep(0.005)
        self.service.kill()
        self.service.wait(10)
        thread.join(10)
        path = os.path.join(self.folder, "know.db")
        self.start()
        self.assertGreaterEqual(self.ok("audit", project="demo")["total"], 30)
        self.assertEqual(kb.check_file(path)[0], 1)

    def test_first_backup_and_its_failure(self):
        folder = Path(self.folder, "backups")
        for _ in range(500):
            if list(folder.glob("know-2*.db")):
                break
            time.sleep(0.02)
        self.assertTrue(list(folder.glob("know-2*.db")))
        folder.rename(folder.with_name("away"))
        folder.write_text("in the way")
        self.assertFalse(self.op("backup")["ok"])
        self.assertTrue(self.ok("ping")["backup_error"])

    def test_next_night(self):
        noon = time.mktime((2026, 3, 28, 12, 0, 0, 0, 0, -1))
        self.assertEqual(time.localtime(kb.next_night(noon))[2:5], (29, 3, 30))
        self.assertEqual(time.localtime(kb.next_night(noon - 10 * 3600))[2:5], (28, 3, 30))

    def test_slow_client(self):
        here, there = socket.socketpair()
        self.addCleanup(there.close)
        original, kb.READ_TIMEOUT = kb.READ_TIMEOUT, 0.1
        self.addCleanup(setattr, kb, "READ_TIMEOUT", original)
        start = time.monotonic()
        there.sendall(b'{"op"')
        kb.Service.answer(None, here, None)
        self.assertLess(time.monotonic() - start, 2)


class SocketFolderTests(unittest.TestCase):
    """--admin-dir and --tools-dir: the sockets in folders of their own."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder, self.admin_dir, self.tools_dir = (os.path.join(temporary.name, n) for n in ("kb", "a", "t"))
        for path in (self.admin_dir, self.tools_dir):
            os.mkdir(path)
            os.chmod(path, 0o750)
        self.admin = os.path.join(self.admin_dir, "admin.sock")
        self.tools = os.path.join(self.tools_dir, "run.sock")

    def arguments(self, *more):
        return [sys.executable, "-I", SCRIPT, "--serve", "--dir", self.folder, *more]

    def start(self, *more):
        child = subprocess.Popen(self.arguments(*more), stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(child.communicate, timeout=10)
        return child

    def split(self):
        return self.start("--admin-dir", self.admin_dir, "--tools-dir", self.tools_dir)

    def wait_for(self, path):
        for _ in range(500):
            try:
                return kb.ask_line(path, {"op": "ping"})
            except OSError:
                time.sleep(0.02)
        self.fail("the service did not start")

    @staticmethod
    def mode(path):
        return os.stat(path).st_mode & 0o7777

    def test_sockets_in_their_folders(self):
        for _ in range(2):    # the second time over the stale sockets
            child = self.split()
            self.assertTrue(self.wait_for(self.admin)["ok"])
            self.assertFalse(self.wait_for(self.tools)["ok"])
            self.assertEqual((self.mode(self.admin), self.mode(self.tools)), (0o660, 0o660))
            self.assertEqual((self.mode(self.admin_dir), self.mode(self.tools_dir)), (0o750, 0o750))
            self.assertEqual((os.listdir(self.admin_dir), os.listdir(self.tools_dir)), (["admin.sock"], ["run.sock"]))
            self.assertFalse([n for n in os.listdir(self.folder) if n.endswith(".sock")])
            self.assertTrue(os.path.exists(os.path.join(self.folder, "know.db")))
            child.communicate(timeout=10)
            self.assertEqual(child.returncode, 0)

    def test_without_the_options_as_before(self):
        self.start()
        admin, tools = (os.path.join(self.folder, n) for n in ("admin.sock", "run.sock"))
        self.assertTrue(self.wait_for(admin)["ok"])
        self.wait_for(tools)
        self.assertEqual((self.mode(admin), self.mode(tools)), (0o600, 0o600))
        self.assertEqual(os.listdir(self.admin_dir) + os.listdir(self.tools_dir), [])

    def test_one_option_alone(self):
        for more in (["--admin-dir", self.admin_dir], ["--tools-dir", self.tools_dir],
                     ["--tools-dir", self.tools_dir, "--admin-dir"]):
            done = subprocess.run(self.arguments(*more), input=b"", capture_output=True, timeout=20)
            self.assertEqual(done.returncode, 2, more)
            self.assertIn(b"usage:", done.stderr)
        self.assertFalse(os.path.exists(self.folder))

    def test_a_missing_folder_is_not_made(self):
        os.rmdir(self.tools_dir)
        done = subprocess.run(self.arguments("--admin-dir", self.admin_dir, "--tools-dir", self.tools_dir),
                              input=b"", capture_output=True, timeout=20)
        self.assertEqual(done.returncode, 1)
        self.assertFalse(os.path.exists(self.tools_dir))

    def test_has_the_container_line(self):
        self.assertRegex(Path(SCRIPT).read_text(), re.compile("^CONTAINER = 1$", re.M))


class ShimTests(Served):
    def shim(self, *lines, path=None, key="one"):
        env = dict(os.environ, KB_SOCKET=path or self.run_socket, KB_KEY=key)
        data = b"".join((line if isinstance(line, bytes) else json.dumps(line).encode()) + b"\n" for line in lines)
        done = subprocess.run([sys.executable, "-I", SCRIPT, "--mcp"], input=data, capture_output=True, env=env,
                              timeout=30)
        self.assertEqual((done.returncode, done.stderr), (0, b""))
        return [json.loads(line) for line in done.stdout.splitlines()]

    @staticmethod
    def call(name, ident=1, **arguments):
        return {"jsonrpc": "2.0", "id": ident, "method": "tools/call",
                "params": {"name": name, "arguments": arguments}}

    def test_protocol(self):
        start = time.monotonic()
        replies = self.shim(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, {"jsonrpc": "2.0", "id": 3, "method": "ping"},
            {"jsonrpc": "2.0", "id": 4, "method": "resources/list"}, b"{broken", b"[1]", b"7", b"\xff\xfe",
            b"[" * 100000, {"jsonrpc": "2.0", "id": {}, "method": "ping"},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": 3},
            {"jsonrpc": "2.0", "id": 6, "method": "initialize", "params": {"protocolVersion": "1999"}})
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual([t["name"] for t in replies[1]["result"]["tools"]], ["find", "open", "save", "log", "link"])
        self.assertEqual(replies[2]["result"], {})
        self.assertEqual([r["error"]["code"] for r in replies[3:10]],
                         [-32601, -32700, -32600, -32600, -32700, -32700, -32600])
        self.assertTrue(replies[10]["result"]["isError"])
        self.assertEqual(replies[11]["result"]["protocolVersion"], "2025-11-25")
        self.assertLessEqual(len(json.dumps(kb.TOOLS)), 2600)
        self.assertEqual([t["name"] for t in replies[1]["result"]["tools"]    # allowed in plan mode
                          if t.get("annotations", {}).get("readOnlyHint")], ["find", "open"])

    def test_calls(self):
        self.key()
        replies = self.shim(self.call("save", title=TITLE, short=SHORT, area="docs", kind="fact"),
                            self.call("find", q="replacement"), self.call("save", title="x"), self.call("drop"))
        results = [r["result"] for r in replies]
        self.assertEqual([r["isError"] for r in results], [False, False, True, True])
        self.assertIn("K1", results[1]["content"][0]["text"])
        self.assertIn("call save again", results[2]["content"][0]["text"])

    def test_unreachable(self):
        for path in (self.folder + "/nothing.sock", "${KB_SOCKET}", "x" * 300):
            result = self.shim(self.call("find"), path=path)[0]["result"]
            self.assertEqual((result["isError"], result["content"][0]["text"]), (False, kb.UNREACHABLE))
        silent = socket.socket(socket.AF_UNIX)
        self.addCleanup(silent.close)
        silent.bind(self.folder + "/silent.sock")
        silent.listen()
        original, kb.SHIM_WAIT = kb.SHIM_WAIT, 0.2
        self.addCleanup(setattr, kb, "SHIM_WAIT", original)
        start = time.monotonic()
        self.assertIsNone(kb.ask_service(self.folder + "/silent.sock", {"tool": "find"}))
        self.assertLess(time.monotonic() - start, 1)


if __name__ == "__main__":
    unittest.main()
