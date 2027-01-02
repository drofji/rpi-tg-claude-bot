#!/usr/bin/env python3
"""The knowledge base: one SQLite file, records that are never changed (see README).

Sections: text rules, schema, store, search, backup, text output, command line.
Only the standard library; heavy modules are imported where they are used, the MCP shim must start fast.
"""
import os
import re
import sys
import time

# claudebot-container starts only programs with this line
CONTAINER = 1

# ---------------------------------------------------------------- text rules

# The same patterns as SECRETS in bot.py (a test keeps them equal); replacements are not needed, we refuse.
SECRETS = (
    re.compile(r"(?i)((?:password|passwd|token|secret|api[_-]?key)\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s&;\"']+)"),
    re.compile(r"(?i)(bearer\s+)[\w.~+/=-]+"),
    re.compile(r"(https?://)[^/\s@]+@"),
    re.compile(r"(?<!\d)\d{6,12}:[\w-]{30,}"),    # a Telegram bot token
)
MORE_SECRETS = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY"),
    re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}(?![\w-])"),    # an e-mail address
    re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^/\s:@`]*:[^/\s@`]+@"),    # user:password@ of any address
    # Keys that are known by their beginning: Anthropic, OpenAI, Stripe, GitHub, GitLab, AWS, Slack, Google, npm,
    # PyPI, Hugging Face, SendGrid, DigitalOcean, a JSON web token, an age key.
    re.compile(r"(?<![A-Za-z0-9])(?:sk-[\w-]{16,}|[srp]k_(?:live|test)_\w{10,}|whsec_\w{16,}|gh[pousr]_\w{16,}|"
               r"github_pat_\w{16,}|gl[a-z]{2,5}-[\w-]{16,}|(?:AKIA|ASIA)[A-Z0-9]{12,}|xox[a-z]-[\w-]{10,}|"
               r"xapp-[\w-]{10,}|AIza[\w-]{30,}|ya29\.[\w-]{16,}|GOCSPX-[\w-]{16,}|npm_\w{30,}|pypi-[\w-]{16,}|"
               r"hf_[A-Za-z0-9]{20,}|SG\.[\w-]{16,}\.[\w-]{16,}|do[opr]_v1_\w{30,}|"
               r"eyJ[\w-]{8,}\.[\w-]{8,}(?:\.[\w-]*)?|AGE-SECRET-KEY-\w{16,})"),
    re.compile(r"hooks\.slack\.com/services/\w+/\w+/\w+"),
)
# "The password is hunter2x!": the word, at most three words between, "is", then the value.
SAID = re.compile(r"(?i)\b(?:password|passwd|passphrase|passcode|pwd|secret|token|credentials?|pin|key)\b"
                  r"(?:[ \t]+[\w.@-]+){0,3}?[ \t]*(?:\b(?:is|was|are|equals|becomes|reads)\b"
                  r"(?:[ \t]+(?:now|set to|still))?[ \t]*:?|->|=>)[ \t]*(\"[^\"\n]+\"|'[^'\n]+'|`[^`\n]+`|\S+)")
KNOWN_NAMES = re.compile(r"(?i)(?:(?:base|utf-?|sha-?|md|ed|aes-?|rsa-?|hs|rs|es|python|oauth|http/?)\d+|x86|x509|"
                         r"x25519|v\d+)(?:\.\d+)*(?:[-_][a-z]+|[-_]\d+)*")
LONG_RUN = re.compile(r"[A-Za-z0-9+/_=-]{32,}")

# Common function words. Words that two of the languages share are left out of the foreign lists.
ENGLISH = frozenset("""a an the and or but not no is are was were be been being to of in on at by for with from as it
its this that these those they them their there he she we you i if when then than so do does did done can could will
would should may might must have has had only just still never always also any all each every one more most other same
new own out up off over under after before again once which who what where why how into about because while until
between both without within per via here now my your our his her him me us some such too very""".split())
FOREIGN = {
    "German": frozenset("""der das den dem des ein eine einer einen einem eines und oder aber nicht kein keine ist sind
wird werden wurde auf mit von zu zum zur bei nach aus vor fur uber unter als auch noch nur wenn weil dass ich du er sie
es wir ihr sich mich uns dieser diese dieses diesen jede jeden jeder wie wann warum hier dort schon immer nie muss soll
kann darf beim ins vom um durch gegen ohne bis seit damit dann doch sehr mehr neu alle jetzt sein haben habe ihre ihren
ihrem seine seinen wieder zwei erst sowie zwischen""".split()),
    "French": frozenset("""le la les un une des du de et est sont dans par sur avec sans sous ne pas que qui quoi dont
il elle ils nous vous je ce cette ces sa ses leur au aux mais donc quand comme etre ete fait faut peut doit tres aussi
si tous apres avant chaque alors lorsque depuis toujours jamais encore deja""".split()),
    "Spanish": frozenset("""el la los las un una unos unas de del al y que es esta estan ser para por con su sus se lo
le les como pero porque cuando donde mas muy ya hay este estos ese esa cada desde hasta entre sobre antes despues
siempre nunca si tambien solo puede debe nos una""".split()),
}
FENCE = re.compile(r"```.*?(?:```|\Z)", re.S)
CODE = re.compile(r"`[^`\n]*`")
URL = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://\S+")
WORD = re.compile(r"[^\W\d_]+")
FIELDS = ("title", "short", "full")


def secret_value(match):
    """After "token:" may follow prose. Refused is a value in quotes, with a digit or punctuation inside, or long,
    or one that ends its line ("password: letmein")."""
    value = match.group(2)
    if value[0] in "\"'":
        return len(value) > 2
    value = value.rstrip(".,:!?)]}`")
    if len(value) >= 5 and not match.string[match.end():].partition("\n")[0].strip(" .,;:!?)]}`"):
        return True
    return len(value) >= 12 or any(not c.isalpha() and c != "-" for c in value) or (
        "=" in match.group(1) and len(value) >= 6)


def said_value(match):
    """After "the password is" usually follows prose. Refused is a value of 6+ characters that mixes letters with
    digits or ! $ % and the like; names in code marks (`run_key2`) and "base64" are no secrets."""
    raw = match.group(1)
    value = raw.strip("\"'`").rstrip(".,:;?)]}\"'`")
    if len(value) < 6 or " " in value or KNOWN_NAMES.fullmatch(value):
        return False
    if re.fullmatch(r"[A-Za-z][a-z]*(?:[._/-][A-Za-z]+\d*)+(?:\(\))?|[A-Za-z_]\w*\(\S*|#\d+|\d+[a-z]{1,4}", value):
        return False    # a name, a path, a call, a number with its unit
    return any(c.isalpha() for c in value) and any(c.isdigit() or c in "!$%^&*#@+=~?" for c in value) \
        or value.isdigit()


def random_run(run):
    """A long run without words: capitals, small letters and digits mixed, as no name or path has them."""
    return (sum(c.isdigit() for c in run) >= 3 and sum(c.isupper() for c in run) >= 3
            and sum(c.islower() for c in run) >= 3 and not re.search(r"[a-z]{7}", run))


def secret_in(text):
    return (any(secret_value(m) for m in SECRETS[0].finditer(text))
            or any(p.search(text) for p in SECRETS[1:] + MORE_SECRETS)
            or any(said_value(m) for m in SAID.finditer(text))
            or any(random_run(run) for run in LONG_RUN.findall(
                URL.sub(lambda m: " " + m.group().partition("?")[2], text))))    # paths may hold a random id


def non_latin(text):
    """Words with a letter of another script."""
    import unicodedata
    found = []
    for word in WORD.findall(text):
        if not word.isascii() and any(c.isalpha() and c not in "\u00b5\u00aa\u00ba"
                                      and not unicodedata.name(c, "").startswith(("LATIN", "FULLWIDTH LATIN"))
                                      for c in word):
            found.append(word)
    return found


def plain(word):
    """Lower case without accents, so that the lists need none."""
    word = word.lower()
    if word.isascii():
        return word
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", word) if not unicodedata.combining(c))


def is_code_word(token):
    """A path, or an identifier with _ . or inner capitals: not language."""
    token = token.strip(".,;:!?()[]{}<>\"'*#-+=")
    if not token:
        return True
    if "/" in token or "\\" in token or "_" in token or "." in token:
        return not re.fullmatch(r"(?:[^\W\d_]\.){2,}", token + ".")    # "e.g" stays
    return any(c.islower() for c in token) and any(c.isupper() for c in token[1:]) and "-" not in token


def split_prose(text):
    """(words of the prose, contents of the code marks) of a text."""
    marks = []

    def take(match):
        marks.append(match.group(0).strip("`"))
        return " "
    rest = CODE.sub(take, FENCE.sub(take, text))
    rest = URL.sub(" ", rest)
    words = []
    for token in rest.split():
        if not is_code_word(token):
            words.extend(WORD.findall(token))
    return words, marks


def language_problem(words):
    """'' if the words look English, else the words that disturb."""
    lower = [plain(w) for w in words]
    english = sum(w in ENGLISH for w in lower)
    best, hits = "", []
    for name, known in FOREIGN.items():
        found = [w for w, p in zip(words, lower) if p in known and p not in ENGLISH]
        if len(found) > len(hits):
            best, hits = name, found
    if len(words) >= 12:
        # A list of nouns has hardly any function word: without a foreign one, a single English one is enough.
        # "a" and "i" do not count there, other languages have them too.
        if hits:
            wrong = english < 0.12 * len(words) or english <= len(hits)
        else:
            wrong = not any(w in ENGLISH and w not in ("a", "i") for w in lower)
    else:
        wrong = english == 0 and len(hits) >= 2
    if not wrong:
        return ""
    shown = ", ".join(list(dict.fromkeys(hits or [w for w, p in zip(words, lower) if p not in ENGLISH]))[:5])
    return "looks %s (%s)" % (best if hits else "not English", shown)


def text_problem(fields):
    """fields: (name, text) pairs. '' or a short English reason; the value of a secret is never repeated."""
    for name, text in fields:
        if secret_in(text or ""):
            return "%s holds something like a password, token, key or e-mail address" % name
    every, marks_left = [], 3
    for name, text in fields:
        text = text or ""
        words, marks = split_prose(text)
        foreign = non_latin(" ".join(words))
        if foreign:
            return "%s is not English: %s (put a foreign name in `backticks`)" % (name, ", ".join(foreign[:5]))
        for mark in marks:
            if non_latin(mark):
                marks_left -= 1
                if len(mark) > 40 or marks_left < 0:
                    return "%s: too much non-Latin text in code marks (40 characters each, 3 a record)" % name
        if name in ("title", "short"):
            inside = sum(len(WORD.findall(m)) for m in marks)
            outside = len(WORD.findall(CODE.sub(" ", FENCE.sub(" ", text))))
            if inside and outside < 0.6 * (inside + outside):
                return "%s is mostly code marks, write it in words" % name
        reason = language_problem(words)
        if reason:
            return "%s %s; write in English" % (name, reason)
        every += words
    reason = language_problem(every)    # several short foreign fields
    return "%s %s; write in English" % ("/".join(n for n, t in fields if t), reason) if reason else ""


def kb_problem(a, b, c):
    """For the triggers. title/short/full, for audit title/body."""
    return text_problem(tuple(zip(FIELDS, (a, b, c))))


def kb_words(text):
    """The parts of compound words (snake_case, CamelCase, paths), for the search index."""
    out = []
    for token in re.findall(r"[\w./\\-]+", text or ""):
        parts = []
        for piece in re.split(r"[_./\\-]+", token):
            parts += re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+|[^\W\d_A-Za-z]+", piece)
        if len(parts) > 1:
            out += parts
    return " ".join(out).lower()


# ---------------------------------------------------------------- schema

KINDS = ("decision", "pitfall", "wish", "fact", "howto")
AUDIT_KINDS = ("event", "finding", "comment", "resolved", "doubt")
LINK_KINDS = ("related", "depends", "contradicts", "text")
AUTHORS = ("user", "bot", "claude", "checker", "autopilot", "import")
SEEDS = ("interface", "backend", "auth", "database", "api", "infra", "security", "tests", "docs", "process")
KEPT = ("knowledge", "supersede", "link", "audit", "source", "area", "project")
AUTHOR_CHECK = "CHECK (author IN (%s))" % ",".join("'%s'" % a for a in AUTHORS)


def first_schema():
    steps = [
        """CREATE TABLE project (
  id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE,
  created INTEGER NOT NULL) STRICT""",
        """CREATE TABLE area (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES project(id),
  parent_id INTEGER REFERENCES area(id), path TEXT NOT NULL,
  about TEXT NOT NULL DEFAULT '', author TEXT NOT NULL, created INTEGER NOT NULL,
  UNIQUE (project_id, path),
  CHECK (path NOT GLOB '*[^a-z0-9/-]*' AND length(path) BETWEEN 2 AND 60)) STRICT""",
        """CREATE TABLE task (
  project_id INTEGER NOT NULL REFERENCES project(id), num INTEGER NOT NULL,
  label TEXT NOT NULL DEFAULT '', terms TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL, version TEXT NOT NULL DEFAULT '', updated INTEGER NOT NULL,
  PRIMARY KEY (project_id, num)) STRICT, WITHOUT ROWID""",
        """CREATE TABLE task_area (
  project_id INTEGER NOT NULL, num INTEGER NOT NULL, area_id INTEGER NOT NULL REFERENCES area(id),
  PRIMARY KEY (project_id, num, area_id),
  FOREIGN KEY (project_id, num) REFERENCES task(project_id, num)) STRICT, WITHOUT ROWID""",
        """CREATE TABLE knowledge (
  id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER NOT NULL REFERENCES project(id),
  area_id INTEGER NOT NULL REFERENCES area(id),
  kind TEXT NOT NULL CHECK (kind IN ('decision','pitfall','wish','fact','howto')),
  title TEXT NOT NULL CHECK (length(title) BETWEEN 8 AND 90),
  short TEXT NOT NULL CHECK (length(short) BETWEEN 20 AND 280),
  full TEXT NOT NULL CHECK (length(full) <= 4000),
  task_num INTEGER, author TEXT NOT NULL %s,
  run TEXT NOT NULL DEFAULT '', created INTEGER NOT NULL) STRICT""" % AUTHOR_CHECK,
        "CREATE INDEX knowledge_area ON knowledge(project_id, area_id, id DESC)",
        "CREATE INDEX knowledge_task ON knowledge(project_id, task_num) WHERE task_num IS NOT NULL",
        """CREATE TABLE supersede (
  old_id INTEGER PRIMARY KEY REFERENCES knowledge(id), new_id INTEGER NOT NULL REFERENCES knowledge(id),
  reason TEXT NOT NULL CHECK (length(reason) BETWEEN 5 AND 200), created INTEGER NOT NULL,
  CHECK (new_id > old_id)) STRICT""",
        "CREATE INDEX supersede_new ON supersede(new_id)",
        """CREATE TABLE link (
  from_id INTEGER NOT NULL REFERENCES knowledge(id), to_id INTEGER NOT NULL REFERENCES knowledge(id),
  kind TEXT NOT NULL CHECK (kind IN ('related','depends','contradicts','text')),
  why TEXT NOT NULL DEFAULT '', author TEXT NOT NULL, created INTEGER NOT NULL,
  PRIMARY KEY (from_id, to_id), CHECK (from_id <> to_id)) STRICT, WITHOUT ROWID""",
        "CREATE INDEX link_back ON link(to_id, from_id)",
        """CREATE TABLE audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER NOT NULL REFERENCES project(id),
  kind TEXT NOT NULL CHECK (kind IN ('event','finding','comment','resolved','doubt')),
  title TEXT NOT NULL CHECK (length(title) BETWEEN 5 AND 120),
  body TEXT NOT NULL DEFAULT '' CHECK (length(body) <= 2000),
  area_id INTEGER REFERENCES area(id), task_num INTEGER, knowledge_id INTEGER REFERENCES knowledge(id),
  about_id INTEGER REFERENCES audit(id),
  author TEXT NOT NULL %s,
  run TEXT NOT NULL DEFAULT '', created INTEGER NOT NULL) STRICT""" % AUTHOR_CHECK,
        "CREATE INDEX audit_project ON audit(project_id, id DESC)",
        "CREATE INDEX audit_run ON audit(run) WHERE run <> ''",    # the bot's ref makes a call safe to repeat
        "CREATE INDEX knowledge_run ON knowledge(run) WHERE run <> ''",
        "CREATE INDEX audit_about ON audit(about_id) WHERE about_id IS NOT NULL",
        "CREATE INDEX audit_knowledge ON audit(knowledge_id) WHERE knowledge_id IS NOT NULL",
        "CREATE INDEX audit_task ON audit(project_id, task_num, id) WHERE task_num IS NOT NULL",
        """CREATE TABLE source (
  id INTEGER PRIMARY KEY, knowledge_id INTEGER NOT NULL REFERENCES knowledge(id),
  kind TEXT NOT NULL CHECK (kind IN ('url','audit','file','commit','comment')),
  ref TEXT NOT NULL CHECK (length(ref) <= 500), audit_id INTEGER REFERENCES audit(id),
  note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 200), created INTEGER NOT NULL,
  CHECK ((kind = 'audit') = (audit_id IS NOT NULL))) STRICT""",
        "CREATE INDEX source_of ON source(knowledge_id)",
        "CREATE INDEX source_ref ON source(kind, ref)",
        # Derived, may be rebuilt at any time: the records that are valid now, and their index.
        "CREATE TABLE current (id INTEGER PRIMARY KEY REFERENCES knowledge(id)) STRICT",
        """CREATE VIRTUAL TABLE search USING fts5(title, short, full, words, content='',
  contentless_delete=1, tokenize='porter unicode61 remove_diacritics 2', prefix='3 4')""",
        """CREATE TRIGGER knowledge_check BEFORE INSERT ON knowledge BEGIN
  SELECT RAISE(ABORT, 'not acceptable text') WHERE kb_problem(NEW.title, NEW.short, NEW.full) <> '';
  SELECT RAISE(ABORT, 'area of another project') WHERE
    (SELECT project_id FROM area WHERE id = NEW.area_id) IS NOT NEW.project_id;
END""",
        """CREATE TRIGGER knowledge_new AFTER INSERT ON knowledge BEGIN
  INSERT INTO current VALUES (NEW.id);
  INSERT INTO search(rowid, title, short, full, words)
    VALUES (NEW.id, NEW.title, NEW.short, NEW.full, kb_words(NEW.title || ' ' || NEW.short || ' ' || NEW.full));
END""",
        """CREATE TRIGGER supersede_check BEFORE INSERT ON supersede BEGIN
  SELECT RAISE(ABORT, 'other project') WHERE (SELECT project_id FROM knowledge WHERE id = NEW.old_id)
    IS NOT (SELECT project_id FROM knowledge WHERE id = NEW.new_id);
END""",
        """CREATE TRIGGER supersede_new AFTER INSERT ON supersede BEGIN
  DELETE FROM current WHERE id = NEW.old_id;
  DELETE FROM search WHERE rowid = NEW.old_id;
END""",
        """CREATE TRIGGER audit_check BEFORE INSERT ON audit BEGIN
  SELECT RAISE(ABORT, 'not acceptable text') WHERE kb_problem(NEW.title, NEW.body, '') <> '';
END""",
        """CREATE TRIGGER source_check BEFORE INSERT ON source BEGIN
  SELECT RAISE(ABORT, 'not acceptable text') WHERE kb_problem(NEW.note, '', '') <> '';
END""",
    ]
    for table in KEPT:
        steps.append("CREATE TRIGGER %s_keep BEFORE UPDATE ON %s BEGIN "
                     "SELECT RAISE(ABORT, 'records are never changed'); END" % (table, table))
        steps.append("CREATE TRIGGER %s_stay BEFORE DELETE ON %s BEGIN "
                     "SELECT RAISE(ABORT, 'records are never deleted'); END" % (table, table))
    return steps


# One step per user_version, only additions, so that the release before still works after a rollback.
MIGRATIONS = [first_schema()]


# ---------------------------------------------------------------- store

LINK_LIMIT, SOURCE_LIMIT, READERS = 12, 8, 4
PROTOCOL = 1    # of the sockets and the shim, told by ping
# An audit entry "a" that a later one has closed.
CLOSED = ("EXISTS (SELECT 1 FROM audit r WHERE r.about_id = a.id AND r.kind = 'resolved' "
          "AND r.project_id = a.project_id)")
AREA_PATH = re.compile(r"[a-z0-9-]+(/[a-z0-9-]+){0,2}")
REF = re.compile(r"\[\[([^\[\]\n]{1,120})\]\]")


class Refused(Exception):
    """A request the store does not carry out; text says why, in English, without secret values.
    retry: the same request may work later."""

    def __init__(self, text, retry=False):
        super().__init__(text)
        self.text, self.retry = text, retry


def number(value, letter):
    """12, '12' or 'K12' -> 12."""
    match = re.fullmatch(r"%s?(\d{1,15})" % letter, str(value).strip(), re.I)
    if not match:
        raise Refused("not an id: expected %s and a number" % letter)
    return int(match.group(1))


def check_text(*fields):
    reason = text_problem(fields)
    if reason:
        raise Refused(reason)


def check_length(name, text, low, high):
    if not low <= len(text) <= high:
        raise Refused("%s needs %d to %d characters, it has %d" % (name, low, high, len(text)))


def private(path, mode):
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def take_lock(path, exclusive):
    """The store holds a shared lock on the file beside the database, restore needs it alone."""
    import fcntl
    handle = os.open(os.path.splitext(path)[0] + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(handle, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
    except OSError:
        os.close(handle)
        raise Refused("the knowledge base is in use" if exclusive else "the knowledge base is being restored")
    return handle


class Slots:
    """A semaphore that serves in order: a thread that reads in a loop must not starve the others."""

    def __init__(self, free):
        import threading
        self.free, self.waiting, self.mutex, self.event = free, [], threading.Lock(), threading.Event

    def acquire(self):
        with self.mutex:
            if self.free and not self.waiting:
                self.free -= 1
                return
            turn = self.event()
            self.waiting.append(turn)
        turn.wait()

    def release(self):
        with self.mutex:
            if self.waiting:
                self.waiting.pop(0).set()    # the place passes straight on
            else:
                self.free += 1


class Store:
    def __init__(self, path, clock=time.time):
        import sqlite3
        import threading
        self.path, self.clock = os.path.abspath(path), clock
        folder = os.path.dirname(self.path)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        private(folder, 0o700)
        self.lock_handle = take_lock(self.path, False)
        os.close(os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600))    # WAL and shm take these rights over
        private(self.path, 0o600)
        self.lock = threading.Lock()
        self.slots = Slots(READERS)
        self.idle, self.writer = [], None
        self.owners, self.owners_to = {}, 0
        try:
            self.start()
        except BaseException:
            self.close()
            raise

    def start(self):
        import sqlite3
        self.writer = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False, timeout=3)
        self.writer.create_function("kb_problem", 3, kb_problem, deterministic=True)
        self.writer.create_function("kb_words", 1, kb_words, deterministic=True)
        version = self.writer.execute("PRAGMA user_version").fetchone()[0]
        self.read_only = version > len(MIGRATIONS)    # written by a newer release
        if self.read_only:
            self.writer.execute("PRAGMA query_only=ON")
            return
        # trusted_schema stays on for the writer: off, SQLite refuses our functions inside triggers.
        for pragma in ("journal_mode=WAL", "synchronous=FULL", "foreign_keys=ON", "trusted_schema=ON",
                       "busy_timeout=3000", "mmap_size=67108864", "recursive_triggers=ON"):
            self.writer.execute("PRAGMA " + pragma)
        self.migrate(version)
        with self.write() as c:
            self.project_id(c, "common")

    def close(self):
        for connection in self.idle + [self.writer]:
            if connection:
                connection.close()
        self.idle = []
        if self.lock_handle is not None:
            os.close(self.lock_handle)
            self.lock_handle = None

    def migrate(self, version):
        for step in range(version, len(MIGRATIONS)):
            if step:
                backup_file(self.path, os.path.join(os.path.dirname(self.path), "backups"), "before-v%d" % (step + 1))
            with self.write() as c:
                if c.execute("PRAGMA user_version").fetchone()[0] != step:
                    continue
                for statement in MIGRATIONS[step]:
                    c.execute(statement)
                c.execute("PRAGMA user_version=%d" % (step + 1))

    def write(self):
        return Transaction(self, True)

    def read(self):
        return Transaction(self, False)

    def reader(self):
        import sqlite3
        try:
            return self.idle.pop()
        except IndexError:
            connection = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False, timeout=3)
            for pragma in ("query_only=ON", "trusted_schema=OFF", "busy_timeout=3000", "mmap_size=67108864"):
                connection.execute("PRAGMA " + pragma)
            return connection

    # -- helpers, all on an open connection

    def project_id(self, c, key):
        """The id of a project, created with the seeded areas on first use."""
        if not isinstance(key, str) or not 1 <= len(key) <= 100 or secret_in(key):
            raise Refused("not a project name")
        row = c.execute("SELECT id FROM project WHERE key = ?", (key,)).fetchone()
        if row:
            return row[0]
        now = int(self.clock())
        new = c.execute("INSERT INTO project(key, created) VALUES (?, ?)", (key, now)).lastrowid
        c.executemany("INSERT INTO area(project_id, path, author, created) VALUES (?, ?, 'bot', ?)",
                      [(new, path, now) for path in SEEDS])
        return new

    def lookup(self, c, key):
        """(own project id or 0, ids that may be read)."""
        rows = dict(c.execute("SELECT key, id FROM project WHERE key IN (?, 'common')", (key,)))
        own = rows.get(key, 0)
        return own, (own, rows.get("common", 0))

    def writable(self, project, author):
        if author not in AUTHORS:
            raise Refused("unknown author")
        if project == "common" and author not in ("user", "bot"):
            raise Refused("only the user writes knowledge for all projects")

    def readable_record(self, c, ids, value):
        num = number(value, "K")
        row = c.execute("SELECT project_id FROM knowledge WHERE id = ?", (num,)).fetchone()
        if not row or row[0] not in ids:
            raise Refused("K%d not found" % num)
        return num

    def audit_entry(self, c, pid, value):
        num = number(value, "A")
        row = c.execute("SELECT kind FROM audit WHERE id = ? AND project_id = ?", (num, pid)).fetchone()
        if not row:
            raise Refused("A%d not found" % num)
        return num, row[0]

    def newest(self, c, num):
        while True:
            row = c.execute("SELECT new_id FROM supersede WHERE old_id = ?", (num,)).fetchone()
            if not row:
                return num
            num = row[0]

    def chain(self, c, num):
        """The record and everything it replaced, directly or not."""
        return [r[0] for r in c.execute(
            "WITH RECURSIVE t(id) AS (VALUES (?) UNION SELECT s.old_id FROM supersede s JOIN t ON s.new_id = t.id) "
            "SELECT id FROM t ORDER BY id DESC", (num,))]

    def edges(self, c, num):
        """Links of a record, its predecessors' included, the other side always the newest of its chain."""
        out, seen = [], set()
        for member in self.chain(c, num):
            rows = c.execute("SELECT to_id, 'out', kind, why FROM link WHERE from_id = ? UNION ALL "
                             "SELECT from_id, 'in', kind, why FROM link WHERE to_id = ?", (member, member)).fetchall()
            for other, direction, kind, why in rows:
                if member != num and direction == "out" and kind == "text":
                    continue    # the old words are gone, and their references with them
                other = self.newest(c, other)
                if other != num and (other, direction) not in seen:
                    seen.add((other, direction))
                    out.append({"id": other, "dir": direction, "kind": kind, "why": why})
        return out

    def area_list(self, c, pid):
        return c.execute("SELECT id, path, about FROM area WHERE project_id = ? ORDER BY path", (pid,)).fetchall()

    def near(self, c, pid, path):
        """The three existing areas most like a path."""
        import difflib
        words = set(re.split("[/-]", path))

        def score(row):
            shared = len(words & set(re.findall(r"[a-z0-9]+", row[1] + " " + row[2].lower())))
            return shared + difflib.SequenceMatcher(None, path, row[1]).ratio()
        rows = [r for r in self.area_list(c, pid) if r[1] != path]
        return [r[1] for r in sorted(rows, key=score, reverse=True)[:3]]

    def area_id(self, c, pid, path, author, create):
        """(id, new?) of an area path."""
        path = (path or "").strip().strip("/")
        row = c.execute("SELECT id FROM area WHERE project_id = ? AND path = ?", (pid, path)).fetchone()
        if row:
            return row[0], False
        if not AREA_PATH.fullmatch(path) or not 2 <= len(path) <= 60 or secret_in(path):
            raise Refused("an area is like 'backend/queue': a-z, 0-9, '-', at most 3 levels, 2 to 60 characters")
        nearest = ", ".join(self.near(c, pid, path))
        if not create:
            raise Refused("unknown area; nearest: " + nearest)
        parent = None
        if "/" in path:
            row = c.execute("SELECT id FROM area WHERE project_id = ? AND path = ?",
                            (pid, path.rsplit("/", 1)[0])).fetchone()
            if not row:
                raise Refused("the parent area does not exist; nearest: " + nearest)
            parent = row[0]
        return c.execute("INSERT INTO area(project_id, parent_id, path, author, created) VALUES (?, ?, ?, ?, ?)",
                         (pid, parent, path, author, int(self.clock()))).lastrowid, True

    def parse_source(self, c, pid, text):
        """(kind, ref, audit id) of a source given as a string."""
        ref = str(text).strip()
        if not ref or len(ref) > 500:
            raise Refused("a source needs 1 to 500 characters")
        if secret_in(ref):
            raise Refused("source holds something like a password, token, key or e-mail address")
        if re.fullmatch(r"https?://\S+", ref):
            return "url", ref, None
        if re.fullmatch(r"A\d{1,15}", ref):
            return "audit", ref, self.audit_entry(c, pid, ref)[0]
        if re.fullmatch(r"(?=[a-f]*\d)[0-9a-f]{7,40}", ref):
            return "commit", ref, None
        if re.fullmatch(r"[^\s:]*(/[^\s:]*|[\w-]\.[A-Za-z][A-Za-z0-9]{0,7})(:\d+)?", ref):
            if ref.startswith(("/", "~")) or ".." in ref.split("/"):
                raise Refused("a file source is a path relative to the project")
            return "file", ref, None
        check_text(("source", ref))
        return "comment", ref, None

    # -- writing

    def ensure_project(self, key):
        with self.write() as c:
            return self.project_id(c, key)

    def save(self, project, title, short, full, area, kind, author, task=None, run="", replaces=(), reason="",
             links=(), sources=(), distinct=False):
        """One record with everything that belongs to it, in one transaction. 'saved' is False for similar ones."""
        title, short, full = (title or "").strip(), (short or "").strip(), (full or "").strip()
        reason = (reason or "").strip()
        self.writable(project, author)
        if kind not in KINDS:
            raise Refused("kind is one of " + ", ".join(KINDS))
        check_length("title", title, 8, 90)
        check_length("short", short, 20, 280)
        check_length("full", full, 0, 4000)
        check_text(("title", title), ("short", short), ("full", full))
        if task is not None:
            task = number(task, "#")
        if replaces:
            check_length("reason", reason, 5, 200)
            check_text(("reason", reason))
        if len(sources) > SOURCE_LIMIT:
            raise Refused("at most %d sources a record" % SOURCE_LIMIT)
        result = {"saved": False, "id": None, "area": area, "similar": [], "new_area": None, "near_areas": [],
                  "unresolved": [], "suggested": [], "replaced": [], "linked": []}
        with self.write() as c:
            pid = self.project_id(c, project)
            ids = self.lookup(c, project)[1]
            old = list(dict.fromkeys(number(v, "K") for v in replaces))
            for num in old:
                row = c.execute("SELECT k.kind FROM knowledge k JOIN current USING (id) "
                                "WHERE k.id = ? AND k.project_id = ?", (num, pid)).fetchone()
                if not row:
                    raise Refused("K%d not found among the current records of this project" % num)
                if row[0] == "wish" and author == "autopilot":
                    raise Refused("K%d is a wish of the user, the autopilot cannot replace it" % num)
            similar, suggested = similar_records(c, self, pid, title, short, set(old))
            if similar and not distinct:
                result["similar"] = similar
                return result
            aid, new_area = self.area_id(c, pid, area, author, True)
            now = int(self.clock())
            new = c.execute("INSERT INTO knowledge(project_id, area_id, kind, title, short, full, task_num, author, "
                            "run, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (pid, aid, kind, title, short, full, task, author, run, now)).lastrowid
            for num in old:
                c.execute("INSERT INTO supersede VALUES (?, ?, ?, ?)", (num, new, reason, now))
            targets = {}
            for value in links:
                target = self.newest(c, self.readable_record(c, ids, value))
                if target != new:
                    targets.setdefault(target, "related")
            for name in REF.findall(CODE.sub(" ", FENCE.sub(" ", full))):
                target = self.resolve(c, pid, ids, name.strip())
                if target is None:
                    result["unresolved"].append(name.strip())
                elif target != new:
                    targets.setdefault(target, "text")
            if len(targets) > LINK_LIMIT:
                raise Refused("at most %d links a record" % LINK_LIMIT)
            for found in similar:    # distinct: said on purpose, so tie them together
                if len(targets) < LINK_LIMIT:
                    targets.setdefault(found["id"], "related")
            for target, link_kind in targets.items():
                c.execute("INSERT INTO link VALUES (?, ?, ?, '', ?, ?)", (new, target, link_kind, author, now))
            for value in dict.fromkeys(str(s).strip() for s in sources):
                source_kind, ref, audit_id = self.parse_source(c, pid, value)
                c.execute("INSERT INTO source(knowledge_id, kind, ref, audit_id, created) VALUES (?, ?, ?, ?, ?)",
                          (new, source_kind, ref, audit_id, now))
            result.update(saved=True, id=new, replaced=old, linked=sorted(targets),
                          suggested=[s for s in suggested if s["id"] not in targets][:3])
            if new_area:
                result.update(new_area=area.strip().strip("/"), near_areas=self.near(c, pid, area.strip().strip("/")))
        return result

    def resolve(self, c, pid, ids, name):
        """The record meant by [[K12]] or [[exact title]], or None."""
        if re.fullmatch(r"K\d{1,15}", name):
            row = c.execute("SELECT project_id FROM knowledge WHERE id = ?", (int(name[1:]),)).fetchone()
            return self.newest(c, int(name[1:])) if row and row[0] in ids else None
        for scope in (pid, ids[1]):    # own project first
            row = c.execute("SELECT id FROM knowledge WHERE project_id = ? AND title = ? ORDER BY id DESC LIMIT 1",
                            (scope, name)).fetchone()
            if row:
                return self.newest(c, row[0])
        return None

    def log(self, project, kind, title, body, author, area=None, task=None, about=None, knowledge=None, run=""):
        title, body = (title or "").strip(), (body or "").strip()
        self.writable(project, author)
        if kind not in AUDIT_KINDS:
            raise Refused("kind is one of " + ", ".join(AUDIT_KINDS))
        check_length("title", title, 5, 120)
        check_length("text", body, 0, 2000)
        check_text(("title", title), ("text", body))
        if task is not None:
            task = number(task, "#")
        if (kind == "resolved") != (about is not None):
            raise Refused("'resolved', and only it, names the finding or doubt it closes in 'about'")
        with self.write() as c:
            pid = self.project_id(c, project)
            ids = self.lookup(c, project)[1]
            aid = self.area_id(c, pid, area, author, False)[0] if area else None
            if about is not None:
                about, about_kind = self.audit_entry(c, pid, about)
                if about_kind not in ("finding", "doubt"):
                    raise Refused("A%d is not a finding or doubt" % about)
                if c.execute("SELECT 1 FROM audit WHERE project_id = ? AND kind = 'resolved' AND about_id = ?",
                             (pid, about)).fetchone():
                    raise Refused("A%d is already resolved" % about)
            if knowledge is not None:
                knowledge = self.readable_record(c, ids, knowledge)
            new = c.execute("INSERT INTO audit(project_id, kind, title, body, area_id, task_num, knowledge_id, "
                            "about_id, author, run, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (pid, kind, title, body, aid, task, knowledge, about, author, run,
                             int(self.clock()))).lastrowid
        return {"id": new, "kind": kind, "title": title}

    def link(self, project, from_, to, kind, why, author):
        why = (why or "").strip()
        self.writable(project, author)
        if kind not in LINK_KINDS[:3]:
            raise Refused("kind is one of " + ", ".join(LINK_KINDS[:3]))
        check_length("why", why, 0, 200)
        check_text(("why", why))
        with self.write() as c:
            pid = self.project_id(c, project)
            ids = self.lookup(c, project)[1]
            from_ = self.readable_record(c, (pid,), from_)    # a link belongs to the record it starts at
            to = self.readable_record(c, ids, to)
            if self.newest(c, from_) == self.newest(c, to):
                raise Refused("a record is not linked to itself")
            if c.execute("SELECT 1 FROM link WHERE from_id = ? AND to_id = ?", (from_, to)).fetchone():
                raise Refused("K%d and K%d are linked already" % (from_, to))
            if c.execute("SELECT count(*) FROM link WHERE from_id = ?", (from_,)).fetchone()[0] >= LINK_LIMIT:
                raise Refused("at most %d links a record" % LINK_LIMIT)
            c.execute("INSERT INTO link VALUES (?, ?, ?, ?, ?, ?)", (from_, to, kind, why, author, int(self.clock())))
        return {"from": from_, "to": to, "kind": kind}

    def set_task(self, project, num, label, terms, status, version, areas=()):
        """The mirror of a roadmap task, the only rows that change. Returns the area paths that do not exist."""
        def clean(text, size):
            text = str(text or "")[:size]
            return "" if secret_in(text) else text
        num, unknown = number(num, "#"), []
        with self.write() as c:
            pid = self.project_id(c, project)
            c.execute("INSERT INTO task VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (project_id, num) DO UPDATE SET "
                      "label = excluded.label, terms = excluded.terms, status = excluded.status, "
                      "version = excluded.version, updated = excluded.updated",
                      (pid, num, clean(label, 200), clean(terms, 200), clean(status, 40), clean(version, 40),
                       int(self.clock())))
            c.execute("DELETE FROM task_area WHERE project_id = ? AND num = ?", (pid, num))
            for path in dict.fromkeys(areas):
                row = c.execute("SELECT id FROM area WHERE project_id = ? AND path = ?", (pid, path)).fetchone()
                if row:
                    c.execute("INSERT INTO task_area VALUES (?, ?, ?)", (pid, num, row[0]))
                else:
                    unknown.append(path)
        return unknown

    # -- reading

    def areas(self, project):
        """The map: [{path, count, latest, about, common}], own areas and those of 'common' that hold something."""
        with self.read() as c:
            return area_map(c, *self.lookup(c, project)[1])

    def find(self, project, q="", area=None, file=None, task=None, old=False, limit=8, boost_task=None,
             boost_areas=(), boost_files=()):
        with self.read() as c:
            own, ids = self.lookup(c, project)
            return search_records(self, c, own, ids, q or "", area, file,
                                  None if task is None else number(task, "#"), old, max(1, min(int(limit), 20)),
                                  None if boost_task is None else number(boost_task, "#"),
                                  list(boost_areas), list(boost_files))

    def open(self, project, ids, history=False):
        ids = list(dict.fromkeys([ids] if isinstance(ids, (str, int)) else ids))
        if not 1 <= len(ids) <= 5:
            raise Refused("open 1 to 5 records at once")
        result = {"records": [], "missing": []}
        with self.read() as c:
            scope = self.lookup(c, project)[1]
            for value in ids:
                num = number(value, "K")
                row = c.execute(
                    "SELECT k.kind, k.title, k.short, k.full, a.path, p.key, k.task_num, k.author, k.created, "
                    "t.label FROM knowledge k JOIN area a ON a.id = k.area_id JOIN project p ON p.id = k.project_id "
                    "LEFT JOIN task t ON t.project_id = k.project_id AND t.num = k.task_num "
                    "WHERE k.id = ? AND k.project_id IN (?, ?)", (num,) + scope).fetchone()
                if not row:
                    result["missing"].append(num)
                    continue
                record = dict(zip(("kind", "title", "short", "full", "area", "project", "task", "author", "created",
                                   "task_label"), row), id=num)
                newest = self.newest(c, num)
                record["superseded_by"] = None if newest == num else newest
                record["doubt"] = num in doubted_records(c)
                record["links"] = [dict(e, title=title_of(c, e["id"])) for e in self.edges(c, num)]
                record["sources"] = [{"kind": k, "ref": r, "note": n} for k, r, n in c.execute(
                    "SELECT kind, ref, note FROM source WHERE knowledge_id = ? ORDER BY id", (num,))]
                record["history"] = []
                if history:
                    for member in self.chain(c, num)[1:]:
                        line = c.execute("SELECT k.title, k.created, s.reason, s.new_id FROM knowledge k "
                                         "JOIN supersede s ON s.old_id = k.id WHERE k.id = ?", (member,)).fetchone()
                        record["history"].append(dict(zip(("title", "created", "reason", "replaced_by"), line),
                                                      id=member))
                result["records"].append(record)
        return result

    def stats(self):
        with self.read() as c:
            counts = {name: c.execute("SELECT count(*) FROM " + table).fetchone()[0] for name, table in
                      (("projects", "project"), ("records", "knowledge"), ("current", "current"),
                       ("superseded", "supersede"), ("areas", "area"), ("links", "link"), ("sources", "source"),
                       ("audit", "audit"), ("tasks", "task"))}
            counts["open_findings"] = c.execute(
                "SELECT count(*) FROM audit a WHERE kind = 'finding' AND NOT EXISTS "
                "(SELECT 1 FROM audit r WHERE r.project_id = a.project_id AND r.kind = 'resolved' "
                "AND r.about_id = a.id)").fetchone()[0]
            counts["version"] = c.execute("PRAGMA user_version").fetchone()[0]
        counts["read_only"], counts["bytes"] = self.read_only, os.path.getsize(self.path)
        return counts

    def backup(self, folder=None):
        return backup_file(self.path, folder or os.path.join(os.path.dirname(self.path), "backups"),
                           now=self.clock())


class Transaction:
    """A write holds the one writing connection; a read borrows one of the reading ones and sees one snapshot."""

    def __init__(self, store, writing):
        self.store, self.writing = store, writing

    def __enter__(self):
        store = self.store
        if self.writing:
            if store.read_only:
                raise Refused("the knowledge base is from a newer version, it can only be read", True)
            store.lock.acquire()
            self.connection = store.writer
        else:
            store.slots.acquire()
        try:
            if not self.writing:
                self.connection = store.reader()
            self.connection.execute("BEGIN IMMEDIATE" if self.writing else "BEGIN")
        except BaseException:
            self.release()
            raise
        return self.connection

    def __exit__(self, kind, error, trace):
        import sqlite3
        try:
            if kind is None:
                self.connection.execute("COMMIT")
        finally:
            if self.connection.in_transaction:
                self.connection.execute("ROLLBACK")
            if not self.writing:
                self.store.idle.append(self.connection)
            self.release()
        if kind is not None and issubclass(kind, sqlite3.IntegrityError):    # the second wall
            raise Refused("refused by the database: %s" % error) from error

    def release(self):
        (self.store.lock if self.writing else self.store.slots).release()


# ---------------------------------------------------------------- search

QUERY_WORDS, SEE_ALSO, CANDIDATES = 12, 4, 100
WEIGHTS = "bm25(search, 8.0, 4.0, 1.0, 4.0)"
# Thresholds of similarity(), tried on reworded and on merely related records (tests).
SIMILAR, SUGGEST = 0.45, 0.15
STOP = ENGLISH - {"new", "own", "out", "up", "off", "over", "under", "one", "all", "per"}


def stem(word):
    for end in ("ations", "ation", "ingly", "edly", "ings", "ing", "ies", "ed", "es", "ly", "s", "e"):
        if word.endswith(end) and len(word) - len(end) >= 3:
            return word[:-len(end)]
    return word


def terms(text):
    text = text + " " + kb_words(text)
    return {stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and len(w) > 1}


def overlap(a, b):
    return 2 * len(a & b) / (len(a) + len(b)) if a and b else 0.0


def similarity(title, short, other_title, other_short):
    """0 to 1: the shared words of both fields together and of the titles alone."""
    whole = overlap(terms(title + " " + short), terms(other_title + " " + other_short))
    return 0.7 * whole + 0.3 * overlap(terms(title), terms(other_title))


def match_any(words):
    return " OR ".join('"%s"' % w for w in words)


def ranked(c, store, match, allowed):
    """[(score, id)] of the current records that match and pass. Ranked in the index alone: a join for every
    match costs more than the search itself. The project of a record never changes, so it is remembered."""
    owners = store.owners
    last = c.execute("SELECT max(id) FROM knowledge").fetchone()[0] or 0
    if last > store.owners_to:
        owners.update(c.execute("SELECT id, project_id FROM knowledge WHERE id > ?", (store.owners_to,)))
        store.owners_to = last
    rows = c.execute("SELECT rowid, -%s FROM search WHERE search MATCH ?" % WEIGHTS, (match,))
    return [(score, num) for num, score in rows if allowed(num, owners.get(num))]


def telling(c, found, terms_given, words_given):
    """Of what the search found: a term counts alone, plain words only two different ones together
    (one if only one was given)."""
    def tokens(text):
        return [w for w in re.findall(r"[^\W_]+", text.lower()) if w not in STOP and len(w) > 1]

    def matching(words):
        return {n for n, in c.execute("SELECT rowid FROM search WHERE search MATCH ?", (match_any(words),))}

    alone = tokens(" ".join(terms_given))
    strong = matching(alone) if alone else set()
    groups = {}
    for word in words_given[:40]:
        parts = tokens(word)
        if parts:
            groups.setdefault(" ".join(map(stem, parts)), parts)
    hits = {}
    for parts in groups.values():
        for num in matching(parts):
            hits[num] = hits.get(num, 0) + 1
    need = min(2, len(groups))
    return [(score, num) for score, num in found if num in strong or need and hits.get(num, 0) >= need]


def similar_records(c, store, pid, title, short, skip):
    """(too similar to save, worth a link) among the current records of a project."""
    words = [w for w in dict.fromkeys(re.findall(r"[^\W_]+", (title + " " + short).lower())) if w not in STOP][:40]
    if not words:
        return [], []
    scored = []
    best = sorted(ranked(c, store, match_any(words), lambda num, owner: owner == pid), reverse=True)[:30]
    for num, other_title, other_short in c.execute(
            "SELECT id, title, short FROM knowledge WHERE id IN (%s)" % ",".join("?" * len(best)),
            [num for _, num in best]):
        if num not in skip:
            scored.append((similarity(title, short, other_title, other_short),
                           {"id": num, "title": other_title, "short": other_short}))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    return ([r for s, r in scored if s >= SIMILAR][:3], [r for s, r in scored if SUGGEST <= s < SIMILAR][:3])


def doubted_records(c):
    """The records with an open doubt."""
    return {r[0] for r in c.execute(
        "SELECT d.knowledge_id FROM audit d WHERE d.kind = 'doubt' AND d.knowledge_id IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM audit r WHERE r.project_id = d.project_id AND r.kind = 'resolved' AND r.about_id = d.id)")}


def title_of(c, num):
    return c.execute("SELECT title FROM knowledge WHERE id = ?", (num,)).fetchone()[0]


def record_fields(c, num):
    """A record as the bot lists it."""
    row = c.execute("SELECT k.kind, k.title, k.short, a.path, k.task_num, k.created FROM knowledge k "
                    "JOIN area a ON a.id = k.area_id WHERE k.id = ?", (num,)).fetchone()
    return dict(zip(("kind", "title", "short", "area", "task", "created"), row), id=num)


def area_map(c, own, common):
    rows = c.execute(
        "SELECT a.project_id, a.path, a.about, count(cur.id), max(CASE WHEN cur.id IS NOT NULL THEN k.created END) "
        "FROM area a LEFT JOIN knowledge k ON k.project_id = a.project_id AND k.area_id = a.id "
        "LEFT JOIN current cur ON cur.id = k.id WHERE a.project_id IN (?, ?) GROUP BY a.id "
        "ORDER BY a.project_id <> ?, a.path", (own, common, own)).fetchall()
    return [{"path": path, "about": about, "count": count, "latest": latest, "common": pid == common}
            for pid, path, about, count, latest in rows if pid == own or count]


def file_matches(ref, name):
    ref = re.sub(r":\d+$", "", ref)
    return ref == name or ref.endswith("/" + name)


def search_records(store, c, own, ids, q, area, file, task, old, limit, boost_task, boost_areas, boost_files):
    import heapq
    result = {"q": q, "hits": [], "total": 0, "see": [], "english": False, "map": None}
    every = list(dict.fromkeys(w for w in re.findall(r"[^\W_]+", q.lower())))
    foreign = set(non_latin(" ".join(every)))
    words = [w for w in every if w not in foreign]
    if foreign and not words:
        result.update(english=True, map=area_map(c, *ids))
        return result
    words = ([w for w in words if w not in STOP] or words)[:QUERY_WORDS]
    if not words and area is None and file is None and task is None:
        result["map"] = area_map(c, *ids)
        return result

    where, args = "k.project_id IN (?, ?)", list(ids)
    if area is not None:
        area = area.strip().strip("/")
        where += " AND (a.path = ? OR a.path GLOB ?)"
        args += [area, re.sub(r"([*?\[])", r"[\1]", area) + "/*"]
    if task is not None:
        where += " AND k.project_id = ? AND k.task_num = ?"
        args += [own, task]
    if file is not None:
        name = re.sub(r":\d+$", "", file.strip())
        refs = [r for r, in c.execute("SELECT DISTINCT ref FROM source WHERE kind = 'file'") if file_matches(r, name)]
        where += " AND k.id IN (SELECT knowledge_id FROM source WHERE kind = 'file' AND ref IN (%s))" % (
            ",".join("?" * len(refs)) or "NULL")
        args += refs
    columns = "k.id, k.kind, k.title, k.short, a.path, k.project_id, k.task_num, k.created"
    joined = "knowledge k JOIN area a ON a.id = k.area_id"

    def current(match):
        if match is None:
            rows = c.execute("SELECT %s, 1.0 FROM %s JOIN current cur ON cur.id = k.id WHERE %s "
                             "ORDER BY k.id DESC LIMIT ?" % (columns, joined, where), args + [CANDIDATES]).fetchall()
            total = c.execute("SELECT count(*) FROM %s JOIN current cur ON cur.id = k.id WHERE %s" % (joined, where),
                              args).fetchone()[0]
        else:
            if area is None and task is None and file is None:
                allowed = lambda num, owner: owner in ids
            else:
                passing = {r[0] for r in c.execute("SELECT k.id FROM %s WHERE %s" % (joined, where), args)}
                allowed = lambda num, owner: num in passing
            found = ranked(c, store, match, allowed)
            total = len(found)
            best = {num: score for score, num in heapq.nlargest(CANDIDATES, found)}
            rows = [r + (best[r[0]],) for r in c.execute("SELECT %s FROM %s WHERE k.id IN (%s)" % (
                columns, joined, ",".join("?" * len(best))), list(best))]
        return rows, total

    if words:
        quoted = ['"%s"%s' % (w, "*" if len(w) >= 3 else "") for w in words]
        rows, total = current(" AND ".join(quoted))
        if total < 3 and len(words) > 1:
            more, total = current(" OR ".join(quoted))
            first = {r[0] for r in rows}
            rows = [r[:-1] + (r[-1] * 2,) for r in rows] + [r for r in more if r[0] not in first]
    else:
        rows, total = current(None)
    if old:
        sql = "SELECT %s, 0.000001 FROM %s JOIN supersede s ON s.old_id = k.id WHERE %s" % (columns, joined, where)
        extra = list(args)
        for word in words:    # the index holds current records only
            sql += " AND (k.title || ' ' || k.short || ' ' || k.full) LIKE ?"
            extra.append("%" + word + "%")
        older = c.execute(sql + " ORDER BY k.id DESC", extra).fetchall()
        rows, total = rows + older, total + len(older)

    if boost_task is not None and not boost_areas:
        boost_areas = [p for p, in c.execute("SELECT a.path FROM task_area t JOIN area a ON a.id = t.area_id "
                                             "WHERE t.project_id = ? AND t.num = ?", (own, boost_task))]
    now = store.clock()
    doubted = doubted_records(c)
    named = set()
    if boost_files:    # one query for all candidates
        named = {num for num, ref in c.execute("SELECT knowledge_id, ref FROM source WHERE kind = 'file'")
                 if any(file_matches(ref, f) for f in boost_files)}
    hits = []
    for num, kind, title, short, path, pid, task_num, created, score in rows:
        doubt = num in doubted
        if any(path == p or path.startswith(p + "/") for p in boost_areas):
            score *= 1.5
        if boost_task is not None and task_num == boost_task and pid == own:
            score *= 1.4
        if num in named:
            score *= 1.3
        if kind in ("wish", "pitfall"):
            score *= 1.2
        if now - created < 90 * 86400:
            score *= 1.1
        if doubt:
            score *= 0.5
        newest = store.newest(c, num) if old else num
        hits.append((score, num, {"id": num, "kind": kind, "title": title, "short": short, "area": path,
                                  "common": pid != own, "task": task_num, "created": created, "doubt": doubt,
                                  "superseded_by": None if newest == num else newest}))
    hits.sort(key=lambda h: (-h[0], -h[1]))
    result["hits"] = [h[2] for h in hits[:limit]]
    result["total"] = total

    shown = {h["id"] for h in result["hits"]}
    seen = {}
    for hit in result["hits"]:
        for edge in store.edges(c, hit["id"]):
            if edge["id"] not in shown:
                seen.setdefault(edge["id"], []).append((hit["id"], edge))
    for num, found in sorted(seen.items(), key=lambda p: (-len(p[1]), p[0])):
        hit, edge = found[0]
        if not c.execute("SELECT 1 FROM knowledge WHERE id = ? AND project_id IN (?, ?)", (num,) + ids).fetchone():
            continue    # a link from another project stays there
        verb = {"depends": ("K%d depends on it", "depends on K%d"), "contradicts":
                ("contradicts K%d", "contradicts K%d"), "related": ("related to K%d", "related to K%d")}.get(
                    edge["kind"], ("K%d links to it", "links to K%d"))
        result["see"].append({"id": num, "title": title_of(c, num), "why": verb[edge["dir"] == "in"] % hit})
        if len(result["see"]) == SEE_ALSO:
            break
    return result


# ---------------------------------------------------------------- backup

DAILY, WEEKLY, MIGRATION_COPIES = 7, 4, 3


def check_file(path):
    """(user_version, counts) of a knowledge base file, opened read-only; Refused if it is damaged or something else."""
    import sqlite3
    from pathlib import Path
    try:
        c = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
        try:
            if c.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise Refused("the integrity check failed")
            if c.execute("PRAGMA foreign_key_check").fetchone():
                raise Refused("the foreign key check failed")
            version = c.execute("PRAGMA user_version").fetchone()[0]
            tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if version < 1 or not set(KEPT + ("task", "current", "search")) <= tables:
                raise Refused("this is no knowledge base")
            return version, {t: c.execute("SELECT count(*) FROM " + t).fetchone()[0] for t in KEPT + ("current",)}
        finally:
            c.close()
    except sqlite3.DatabaseError as error:
        raise Refused("the file cannot be read: %s" % error)


def sync(path):
    handle = os.open(path, os.O_RDONLY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def copy_database(source, target):
    """A checked, self-contained copy made with the backup API, moved into place only when it is good."""
    import sqlite3
    import tempfile
    from pathlib import Path
    handle, temporary = tempfile.mkstemp(prefix=".copy-", dir=os.path.dirname(target))    # 0600
    os.close(handle)
    try:
        try:
            src = sqlite3.connect(Path(source).resolve().as_uri() + "?mode=ro", uri=True)
            dst = sqlite3.connect(temporary)
            try:
                src.backup(dst)
                dst.execute("PRAGMA journal_mode=DELETE")    # no -wal beside a copy
            finally:
                dst.close()
                src.close()
        except sqlite3.DatabaseError as error:
            raise Refused("the file cannot be copied: %s" % error)
        check_file(temporary)
        sync(temporary)
        os.replace(temporary, target)
        sync(os.path.dirname(target))
    finally:
        for name in (temporary, temporary + "-wal", temporary + "-shm", temporary + "-journal"):
            if os.path.exists(name):
                os.unlink(name)


def backup_file(path, folder, label=None, now=None):
    """A daily copy (and the first of each week as weekly one), or one with a label before a migration."""
    path, folder = os.path.abspath(path), os.path.abspath(folder)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    private(folder, 0o700)
    moment = time.localtime(time.time() if now is None else now)
    day = time.strftime("%Y-%m-%d", moment)
    target = os.path.join(folder, "know-%s.db" % ("%s-%s" % (label, day) if label else day))
    copy_database(path, target)
    if not label:
        weekly = os.path.join(folder, "know-week-%s.db" % time.strftime("%G-%V", moment))
        if not os.path.exists(weekly):
            copy_database(target, weekly)
    for pattern, keep in ((r"know-\d{4}-\d\d-\d\d\.db", DAILY), (r"know-week-\d{4}-\d\d\.db", WEEKLY),
                          (r"know-before-v\d+-.*\.db", MIGRATION_COPIES)):
        names = sorted(n for n in os.listdir(folder) if re.fullmatch(pattern, n))
        for name in names[:-keep]:
            os.unlink(os.path.join(folder, name))
    return target


def restore(file, path):
    """Puts a copy in the place of the database; returns where the replaced one is now (or None)."""
    path = os.path.abspath(path)
    source = os.path.abspath(file)
    if not os.path.isfile(source):
        raise Refused("no such file")
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    handle = take_lock(path, True)
    try:
        staged = path + ".restore"
        copy_database(source, staged)    # refuses a damaged or foreign file before anything moves
        kept = None
        if os.path.exists(path):
            stamp = time.strftime("%Y%m%d-%H%M%S")
            kept, n = "%s.replaced-%s" % (path, stamp), 1
            while os.path.exists(kept):
                kept, n = "%s.replaced-%s.%d" % (path, stamp, n), n + 1
            # The -wal moves with its database under the new name: nothing is lost and none stays behind.
            if os.path.exists(path + "-wal"):
                os.rename(path + "-wal", kept + "-wal")
            os.rename(path, kept)
        for stale in (path + "-wal", path + "-shm"):
            if os.path.exists(stale):
                os.unlink(stale)
        os.replace(staged, path)
        sync(os.path.dirname(path))
        return kept
    finally:
        os.close(handle)


# ---------------------------------------------------------------- text output (short, no decoration)

def day(stamp):
    return time.strftime("%Y-%m-%d", time.localtime(stamp))


def record_line(record):
    flags = ("? " if record.get("doubt") else "") + record["title"]
    if record.get("superseded_by"):
        flags += " (old, now K%d)" % record["superseded_by"]
    line = "K%-3d %-9s %s   " % (record["id"], record["kind"], flags)
    if record.get("task"):
        line += "#%d " % record["task"]
    return line + day(record["created"])


def area_name(entry, key="area"):
    return ("common: " if entry.get("common") else "") + entry[key]


def show_map(result):
    """result: the list of areas(), or the result of find() that holds one."""
    areas = result["map"] if isinstance(result, dict) else result
    lines = ["%s  %d  %s" % (area_name(a, "path"), a["count"], day(a["latest"])) for a in areas if a["count"]]
    empty = [area_name(a, "path") for a in areas if not a["count"]]
    if empty:
        lines.append("empty: " + ", ".join(empty))
    return "\n".join(lines) or "nothing saved yet"


def show_find(result):
    if result["english"]:
        return "search in English\n" + show_map(result)
    if result["map"] is not None:
        return show_map(result)
    head = "find" + (' q="%s"' % " ".join(result["q"].split()) if result["q"].strip() else "")
    lines = ["%s      %d of %d" % (head, len(result["hits"]), result["total"])]
    groups = {}
    for hit in result["hits"]:
        groups.setdefault(area_name(hit), []).append(hit)
    for name, hits in groups.items():
        lines.append(name)
        for hit in hits:
            lines.append("  " + record_line(hit))
            lines.append("      " + " ".join(hit["short"].split()))
    if result["see"]:
        lines.append("See also: " + ", ".join("K%d (%s)" % (s["id"], s["why"]) for s in result["see"]))
    return "\n".join(lines)


def show_open(result):
    blocks = []
    for r in result["records"]:
        lines = [area_name({"area": r["area"], "common": r["project"] == "common"}), record_line(r), r["short"]]
        if r["full"]:
            lines += ["", r["full"], ""]
        lines.append("by %s%s" % (r["author"], "  task: " + r["task_label"] if r["task_label"] else ""))
        if r["sources"]:
            lines.append("sources: " + ", ".join(s["ref"] for s in r["sources"]))
        for e in r["links"]:
            lines.append("%s %s K%d %s%s" % ("->" if e["dir"] == "out" else "<-", e["kind"], e["id"], e["title"],
                                             " (%s)" % e["why"] if e["why"] else ""))
        for h in r["history"]:
            lines.append("replaced K%d %s, %s: %s" % (h["id"], h["title"], day(h["created"]), h["reason"]))
        blocks.append("\n".join(lines))
    blocks += ["K%d: not found" % n for n in result["missing"]]
    return "\n\n".join(blocks)


def show_save(result):
    if not result["saved"]:
        lines = ["not saved, similar records exist:"]
        lines += ["  K%d %s: %s" % (s["id"], s["title"], s["short"]) for s in result["similar"]]
        return "\n".join(lines + ["use replaces or distinct"])
    lines = ["saved K%d in %s" % (result["id"], result["area"])]
    if result["replaced"]:
        lines[0] += ", replaces " + ", ".join("K%d" % n for n in result["replaced"])
    if result["new_area"]:
        lines.append("new area %s; nearest existing: %s" % (result["new_area"], ", ".join(result["near_areas"])))
    if result["unresolved"]:
        lines.append("unresolved: " + ", ".join("[[%s]]" % n for n in result["unresolved"]))
    if result["suggested"]:
        lines.append("could link: " + ", ".join("K%d %s" % (s["id"], s["title"]) for s in result["suggested"]))
    return "\n".join(lines)


def show_log(result):
    return "saved A%d %s" % (result["id"], result["kind"])


# ---------------------------------------------------------------- tools of Claude (shared by service and shim)

def schema(required, **properties):
    out = {"type": "object", "properties": properties}
    if required:
        out["required"] = required.split()
    return out


def texts(*values):
    return {"enum": list(values)}


TEXT, FLAG, COUNT = {"type": "string"}, {"type": "boolean"}, {"type": "integer"}
NAMES = {"type": "array", "items": TEXT}    # ids like K12, or sources
READING = {"readOnlyHint": True}    # without it Claude Code refuses the tool in plan mode
TOOLS = [
    {"name": "find", "description": "Search project knowledge (English words). No arguments: map of areas.",
     "inputSchema": schema("", q=TEXT, area=TEXT, file=TEXT, task=COUNT, old=FLAG, limit=COUNT),
     "annotations": READING},
    {"name": "open", "description": "Full text, sources and links of 1-5 records (K12).",
     "inputSchema": schema("ids", ids=NAMES, history=FLAG), "annotations": READING},
    {"name": "save", "description": "Save lasting knowledge, in English: a decision with its reason, a pitfall, a wish "
     "of the user, a fact or a howto. Foreign names in `backticks`. Find first; to change a record pass replaces and "
     "reason. Title 8-90 characters, short 20-280. No progress notes, no secrets.",
     "inputSchema": schema("title short area kind", title=TEXT, short=TEXT, full=TEXT, area=TEXT, kind=texts(*KINDS),
                           replaces=NAMES, reason=TEXT, links=NAMES, sources=NAMES, distinct=FLAG)},
    {"name": "log", "description": "Audit entry, in English: a finding (something wrong or risky), a comment, or "
     "resolved (about: its A-id).",
     "inputSchema": schema("title kind", title=TEXT, text=TEXT, kind=texts("finding", "comment", "resolved"),
                           area=TEXT, about=TEXT)},
    {"name": "link", "description": "Connect two records.",
     "inputSchema": schema("from to kind", **{"from": TEXT, "to": TEXT, "kind": texts(*LINK_KINDS[:3]), "why": TEXT})},
]
HINTS = {
    "find": 'Example: find {"q": "usage limit"}', "open": 'Example: open {"ids": ["K12"]}',
    "save": "Fix that and call save again: title 8-90, short 20-280, full up to 4000 characters, English.",
    "log": "Fix that and call log again: title 5-120 characters, English.",
    "link": 'Example: link {"from": "K3", "to": "K1", "kind": "depends"}',
}
ROLES = {"work": ("find", "open", "save", "log", "link"), "check": ("find", "open", "log"), "none": ()}
ROLES["plan"] = ROLES["autopilot"] = ROLES["import"] = ROLES["work"]
AUTHOR_OF = {"work": "claude", "plan": "claude", "check": "checker", "autopilot": "autopilot", "import": "import"}
QUOTAS = {"save": ("saves", 20), "log": ("logs", 40), "find": ("reads", 300), "open": ("reads", 300)}
UNREACHABLE = "knowledge base not reachable, go on without it"


# ---------------------------------------------------------------- service

MESSAGE, READ_TIMEOUT, CONNECTIONS, ENDED_KEYS = 64 * 1024, 5.0, 16, 500
NIGHT = (3, 30)


def value_of(args, name, kind, default=None):
    """args[name] as str, int, bool or list; polite refusal otherwise. One string or number is a list of one."""
    value = args.get(name)
    if value is None:
        return default
    if kind is list:
        value = [value] if isinstance(value, (str, int)) and not isinstance(value, bool) else value
        if isinstance(value, list) and all(isinstance(v, (str, int)) for v in value) and len(value) <= 100:
            return value
    elif kind is int:
        if isinstance(value, (int, float, str)) and not isinstance(value, bool):
            match = re.fullmatch(r"#?(-?\d{1,15})(\.0*)?", str(value).strip())
            if match:
                return int(match.group(1))
    elif kind is str:
        if isinstance(value, str):
            value.encode("utf-8")    # a lone surrogate raises ValueError
            return value
        if name in ("from", "to", "about") and type(value) is int:
            return str(value)
    elif isinstance(value, kind):
        return value
    words = {str: "a text", int: "a number", bool: "true or false", list: "a list of texts"}
    raise Refused("'%s' must be %s" % (name, words[kind]))


def required(args, name, kind):
    value = value_of(args, name, kind)
    if value is None:
        raise Refused("'%s' is missing" % name)
    return value


def encoded(answer):
    import json
    return json.dumps(answer, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace") + b"\n"


def lists_in(node):
    if isinstance(node, dict):
        for child in node.values():
            yield from lists_in(child)
    elif isinstance(node, list):
        if node:
            yield node
        for child in node:
            yield from lists_in(child)


def fitted(answer):
    """The answer as a line of at most 64 KB, shortened by whole entries from the end of its biggest list."""
    line = encoded(answer)
    while len(line) > MESSAGE:
        lists = list(lists_in(answer))
        if not lists:
            return encoded({"ok": False, "error": "the answer is too large", "retry": False})
        max(lists, key=lambda entries: len(encoded(entries))).pop()
        line = encoded(answer)
    return line


class Service:
    def __init__(self, store):
        import hashlib
        import secrets
        import threading
        self.store, self.digest = store, hashlib.sha256
        self.boot = secrets.token_hex(8)
        self.keys = {}    # sha256 of a key -> its rights and counters; the key itself is never kept
        self.guard, self.saving, self.saving_backup = threading.Lock(), threading.Lock(), threading.Lock()
        self.backup_error = ""

    def hashed(self, key):
        return self.digest(key.encode("utf-8", "replace")).hexdigest()

    def report(self, what, error):
        """To stderr, never with contents: only the kind of the error and where it happened."""
        trace = error.__traceback__
        while trace and trace.tb_next:
            trace = trace.tb_next
        print("kb: %s: %s at line %s" % (what, type(error).__name__, trace.tb_lineno if trace else "?"),
              file=sys.stderr, flush=True)

    def failure(self, error):
        """(text, retry) of an exception."""
        import sqlite3
        if isinstance(error, Refused):
            return error.text, error.retry
        if isinstance(error, (ValueError, OverflowError, TypeError, RecursionError)):
            return "the request is not understood", False
        self.report("request failed", error)
        text = str(error).lower() if isinstance(error, (sqlite3.OperationalError, OSError)) else ""
        if any(word in text for word in ("locked", "busy", "full", "no space")):
            return "the knowledge base is busy or the disk is full", True
        return "internal error", False

    # -- the run socket

    def run_request(self, request):
        key, tool, args = request.get("key"), request.get("tool"), request.get("arguments")
        args = {} if args is None else args
        entry = self.keys.get(self.hashed(key)) if isinstance(key, str) else None
        if not entry or entry["ended"]:
            return {"ok": False, "text": "this run has no access to the knowledge base (unknown or ended key)"}
        if tool not in ROLES[entry["role"]]:
            return {"ok": False, "text": "'%s' is not allowed in this run" % str(tool)[:20]}
        if not isinstance(args, dict):
            return {"ok": False, "text": "arguments must be an object. " + HINTS[tool]}
        counter, limit = QUOTAS.get(tool, (None, None))
        if counter:
            with self.guard:
                if entry[counter] >= limit:
                    return {"ok": False, "text": "the limit of %d %s for this run is reached" % (limit, counter)}
                entry[counter] += 1
        used = False
        try:
            answer = getattr(self, "tool_" + tool)(entry, args)
            used = answer["ok"]
            return answer
        except Exception as error:
            return {"ok": False, "text": "%s. %s" % (self.failure(error)[0], HINTS[tool])}
        finally:
            if counter and counter != "reads" and not used:    # a refusal costs nothing
                with self.guard:
                    entry[counter] -= 1

    def text_answer(self, result, show, *lists):
        """show(result), shortened by whole entries of the named lists when it is too large for one message."""
        dropped = 0
        while True:
            text = show(result) + ("\n(%d more not shown, ask for fewer at once)" % dropped if dropped else "")
            answer = {"ok": True, "text": text}
            if len(encoded(answer)) <= MESSAGE:
                return answer
            found = [name for name in lists if result.get(name)]
            if not found:
                return {"ok": True, "text": text[:MESSAGE // 8]}
            result[found[0]].pop()
            dropped += 1

    def tool_find(self, entry, args):
        result = self.store.find(
            entry["project"], value_of(args, "q", str, ""), value_of(args, "area", str), value_of(args, "file", str),
            value_of(args, "task", int), value_of(args, "old", bool, False), value_of(args, "limit", int, 8),
            boost_task=entry["task"], boost_areas=entry["areas"], boost_files=entry["files"])
        return self.text_answer(result, show_find, "see", "hits")

    def tool_open(self, entry, args):
        result = self.store.open(entry["project"], required(args, "ids", list), value_of(args, "history", bool, False))
        return self.text_answer(result, show_open, "records")

    def tool_save(self, entry, args):
        with self.saving:    # two equal saves at once must see each other
            result = self.store.save(
                entry["project"], required(args, "title", str), required(args, "short", str),
                value_of(args, "full", str, ""), required(args, "area", str), required(args, "kind", str),
                AUTHOR_OF[entry["role"]], task=entry["task"], run=entry["run"],
                replaces=value_of(args, "replaces", list, []), reason=value_of(args, "reason", str, ""),
                links=value_of(args, "links", list, []), sources=value_of(args, "sources", list, []),
                distinct=value_of(args, "distinct", bool, False))
        return {"ok": result["saved"], "text": show_save(result)}

    def tool_log(self, entry, args):
        kind = required(args, "kind", str)
        allowed = ("finding",) if entry["role"] == "check" else ("finding", "comment", "resolved")
        if kind not in allowed:
            raise Refused("this run may log: " + ", ".join(allowed))
        result = self.store.log(
            entry["project"], kind, required(args, "title", str), value_of(args, "text", str, ""),
            AUTHOR_OF[entry["role"]], area=value_of(args, "area", str), task=entry["task"],
            about=value_of(args, "about", str), run=entry["run"])
        return {"ok": True, "text": show_log(result)}

    def tool_link(self, entry, args):
        done = self.store.link(entry["project"], required(args, "from", str), required(args, "to", str),
                               required(args, "kind", str), value_of(args, "why", str, ""), AUTHOR_OF[entry["role"]])
        return {"ok": True, "text": "linked K%d -> K%d (%s)" % (done["from"], done["to"], done["kind"])}

    # -- the admin socket

    def admin_request(self, request):
        name = request.get("op")
        call = getattr(self, "op_" + name, None) if isinstance(name, str) else None
        if not call:
            return {"ok": False, "error": "unknown call", "retry": False}
        try:
            return dict(call(request), ok=True)
        except Exception as error:
            text, retry = self.failure(error)
            return {"ok": False, "error": text, "retry": retry}

    def op_register(self, r):
        key, role = required(r, "key", str), required(r, "role", str)
        if role not in ROLES or not key:
            raise Refused("unknown role or empty key")
        project = required(r, "project", str)
        if not 1 <= len(project) <= 100 or secret_in(project):
            raise Refused("not a project name")
        rights = {"project": project, "task": value_of(r, "task", int), "role": role, "ended": False,
                  "areas": [str(a) for a in value_of(r, "areas", list, [])],
                  "files": [str(f) for f in value_of(r, "files", list, [])]}
        hashed = self.hashed(key)
        with self.guard:
            entry = self.keys.setdefault(hashed, {"saves": 0, "logs": 0, "reads": 0, "run": hashed[:12]})
            entry.update(rights)
            ended = [k for k, e in self.keys.items() if e["ended"]]
            for old in ended[:-ENDED_KEYS]:
                del self.keys[old]
        return {}

    def op_end(self, r):
        entry = self.keys.get(self.hashed(required(r, "key", str)))
        if entry:
            entry["ended"] = True
        return {}

    def op_ping(self, r):
        with self.store.read() as c:
            version = c.execute("PRAGMA user_version").fetchone()[0]
            records = c.execute("SELECT count(*) FROM current").fetchone()[0]
        return {"version": PROTOCOL, "format": version, "records": records, "boot": self.boot,
                "backup_error": self.backup_error}

    def backup(self):
        with self.saving_backup:
            try:
                path = self.store.backup()
            except Exception as error:
                self.backup_error = getattr(error, "text", type(error).__name__)
                self.report("backup failed", error)
                raise
            self.backup_error = ""
            return path

    def op_backup(self, r):
        return {"file": self.backup()}

    def entry_of(self, c, ref):
        """The audit entry made for a ref of the bot, so that a repeated call changes nothing."""
        if not 1 <= len(ref) <= 200:
            raise Refused("'ref' needs 1 to 200 characters")
        row = c.execute("SELECT id FROM audit WHERE run = ?", (ref,)).fetchone()
        return row[0] if row else None

    def insert_audit(self, c, pid, kind, title, body, author, run, at, area=None, task=None, knowledge=None,
                     about=None):
        check_text(("title", title), ("text", body))
        return c.execute("INSERT INTO audit(project_id, kind, title, body, area_id, task_num, knowledge_id, about_id, "
                         "author, run, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (pid, kind, title, body, area, task, knowledge, about, author, run,
                          int(self.store.clock()) if at is None else at)).lastrowid

    def op_event(self, r):
        ref, project = required(r, "ref", str), required(r, "project", str)
        kind, author = value_of(r, "kind", str, "event"), value_of(r, "author", str, "bot")
        if kind not in ("event", "finding") or author not in ("bot", "checker"):
            raise Refused("an event is kind event or finding by bot or checker")
        self.store.writable(project, author)
        title = required(r, "title", str).strip()[:120].strip()
        body = value_of(r, "body", str, "").strip()[:2000].strip()
        check_length("title", title, 5, 120)
        task, at, area = value_of(r, "task", int), value_of(r, "at", int), value_of(r, "area", str)
        with self.store.write() as c:
            old = self.entry_of(c, ref)
            if old:
                return {"id": old}
            pid = self.store.project_id(c, project)
            row = c.execute("SELECT id FROM area WHERE project_id = ? AND path = ?", (pid, area)).fetchone()
            return {"id": self.insert_audit(c, pid, kind, title, body, author, ref, at, row and row[0], task)}

    def op_resolve(self, r):
        ref, project = required(r, "ref", str), required(r, "project", str)
        author, task = value_of(r, "author", str, "checker"), required(r, "task", int)
        if author not in ("bot", "checker"):
            raise Refused("resolve is by bot or checker")
        self.store.writable(project, author)
        title = required(r, "title", str).strip()[:120].strip()
        check_length("title", title, 5, 120)
        at = value_of(r, "at", int)
        with self.store.write() as c:
            done = [i for i, in c.execute("SELECT id FROM audit WHERE run >= ? AND run < ? ORDER BY id",
                                          (ref + "/", ref + "0"))]
            if done:
                return {"ids": done}
            pid = self.store.project_id(c, project)
            # Only what came in through event: a passed check says nothing about other findings.
            found = [i for i, in c.execute(
                "SELECT id FROM audit a WHERE project_id = ? AND task_num = ? AND kind = 'finding' AND run GLOB 'bot:*' "
                "AND NOT " + CLOSED + " ORDER BY id", (pid, task))]
            return {"ids": [self.insert_audit(c, pid, "resolved", title, "", author, "%s/%d" % (ref, n), at,
                                              task=task, about=num) for n, num in enumerate(found, 1)]}

    def op_doubt(self, r):
        ref, project = required(r, "ref", str), required(r, "project", str)
        num = number(required(r, "id", str) if isinstance(r.get("id"), str) else required(r, "id", int), "K")
        with self.store.write() as c:
            old = self.entry_of(c, ref)
            if old:
                return {"id": old}
            pid = self.store.project_id(c, project)
            self.store.readable_record(c, self.store.lookup(c, project)[1], num)
            row = c.execute("SELECT id FROM audit a WHERE kind = 'doubt' AND knowledge_id = ? AND NOT " + CLOSED,
                            (num,)).fetchone()
            if row:
                return {"id": row[0]}
            task = c.execute("SELECT task_num, project_id FROM knowledge WHERE id = ?", (num,)).fetchone()
            return {"id": self.insert_audit(c, pid, "doubt", "Not true any more: K%d" % num, "", "user", ref, None,
                                            task=task[0] if task[1] == pid else None, knowledge=num)}

    def op_task(self, r):
        self.store.set_task(
            required(r, "project", str), required(r, "num", int), value_of(r, "label", str, ""),
            " ".join(map(str, value_of(r, "terms", list, []))), value_of(r, "status", str, ""),
            value_of(r, "version", str, ""), [str(a) for a in value_of(r, "areas", list, [])])
        return {}

    def page(self, r):
        return (max(0, value_of(r, "offset", int, 0)), max(1, min(value_of(r, "limit", int, 6), 20)))

    def op_block(self, r):
        project, task = required(r, "project", str), value_of(r, "task", int)
        wanted = {name: [str(v) for v in value_of(r, name, list, [])] for name in
                  ("terms", "words", "areas", "files")}
        limit, chars = max(1, min(value_of(r, "limit", int, 8), 20)), value_of(r, "chars", int, 1400)
        store = self.store
        with store.read() as c:
            own, ids = store.lookup(c, project)
            if task is not None:    # what the call leaves out comes from the mirror of the task
                row = c.execute("SELECT terms FROM task WHERE project_id = ? AND num = ?", (own, task)).fetchone()
                if row and not wanted["terms"]:
                    wanted["terms"] = row[0].split()
                wanted["areas"] = wanted["areas"] or [p for p, in c.execute(
                    "SELECT a.path FROM task_area t JOIN area a ON a.id = t.area_id "
                    "WHERE t.project_id = ? AND t.num = ?", (own, task))]
            words = dict.fromkeys(re.findall(r"[^\W_]+", " ".join(wanted["terms"] + wanted["words"]).lower()))
            words = [w for w in words if w not in STOP and len(w) > 1][:40]
            base = "SELECT k.id FROM knowledge k JOIN current cur ON cur.id = k.id "
            scores = {}
            if words:
                found = ranked(c, store, match_any(words), lambda num, owner: owner in ids)
                found = telling(c, found, wanted["terms"], wanted["words"])
                scores = {num: score for score, num in sorted(found, reverse=True)[:CANDIDATES]}
            in_area, in_file, of_task = set(), set(), set()
            for path in wanted["areas"]:
                for project_id in ids:
                    in_area.update(n for n, in c.execute(
                        base + "JOIN area a ON a.id = k.area_id WHERE k.project_id = ? AND (a.path = ? OR "
                        "substr(a.path, 1, ?) = ?) ORDER BY k.id DESC LIMIT 50",
                        (project_id, path, len(path) + 1, path + "/")))
            if wanted["files"]:
                named = {n for n, ref in c.execute("SELECT knowledge_id, ref FROM source WHERE kind = 'file'")
                         if any(file_matches(ref, f) for f in wanted["files"])}
                in_file = {n for n in named if c.execute(
                    base + "WHERE k.id = ? AND k.project_id IN (?, ?)", (n,) + ids).fetchone()}
            if task is not None:
                of_task = {n for n, in c.execute(base + "WHERE k.project_id = ? AND k.task_num = ?", (own, task))}
            for num in in_area | in_file | of_task:
                scores.setdefault(num, 1.0)
            now, doubted, entries = store.clock(), doubted_records(c), []
            for num, score in scores.items():
                record = record_fields(c, num)
                factor = ((1.5 if num in in_area else 1) * (1.4 if num in of_task else 1) *
                          (1.3 if num in in_file else 1) * (1.2 if record["kind"] in ("wish", "pitfall") else 1) *
                          (1.1 if now - record["created"] < 90 * 86400 else 1) * (0.5 if num in doubted else 1))
                del record["created"]
                record["doubt"] = num in doubted
                entries.append((score * factor, num, record))
            entries.sort(key=lambda e: (-e[0], -e[1]))
            records = sorted((e[2] for e in entries[:limit]), key=lambda rec: rec["kind"] not in ("wish", "pitfall"))
            size = 0
            for n, record in enumerate(records):
                size += len(record["title"]) + len(record["short"])
                if size > chars:
                    del records[n + 1:]
                    break
            findings = [{"id": i, "title": title, "task": num, "at": at} for i, title, num, at, path in c.execute(
                "SELECT a.id, a.title, a.task_num, a.created, x.path FROM audit a LEFT JOIN area x ON x.id = a.area_id "
                "WHERE a.project_id = ? AND a.kind = 'finding' AND NOT " + CLOSED + " ORDER BY a.id DESC", (own,))
                if task is not None and num == task
                or path and any(path == p or path.startswith(p + "/") for p in wanted["areas"])]
        return {"records": records, "findings": findings[:limit]}

    def op_saved(self, r):
        project, since = required(r, "project", str), value_of(r, "since", int, 0)
        key, task = value_of(r, "run", str), value_of(r, "task", int)
        if key is None and task is None:
            raise Refused("'run' or 'task' is missing")
        with self.store.read() as c:
            own = self.store.lookup(c, project)[0]
            column, value = ("run", self.hashed(key)[:12]) if key is not None else ("task_num", task)
            rows = c.execute("SELECT id, title FROM knowledge WHERE project_id = ? AND %s = ? AND created >= ? "
                             "ORDER BY id" % column, (own, value, since)).fetchall()
            found = {"ids": [i for i, _ in rows], "records": [{"id": i, "title": t} for i, t in rows]}
            if task is not None:
                found["replaced"] = self.replaced_wishes(c, own, task, since)
        return found

    def replaced_wishes(self, c, own, task, since):
        """The wishes that a record of this task replaced, without those the user doubts: [{id, title, by}]."""
        rows = c.execute(
            "SELECT o.id, o.title FROM supersede s JOIN knowledge o ON o.id = s.old_id "
            "JOIN knowledge n ON n.id = s.new_id WHERE n.project_id = ? AND n.task_num = ? AND s.created >= ? "
            "AND o.project_id = n.project_id AND o.kind = 'wish' AND o.task_num IS NOT n.task_num ORDER BY o.id",
            (own, task, since)).fetchall()
        doubted, found = doubted_records(c), []
        for num, title in rows:
            # What descends from a record of this task is covered by the one that record replaced.
            if num in doubted or any(c.execute("SELECT 1 FROM knowledge WHERE id = ? AND task_num = ?",
                                               (older, task)).fetchone() for older in self.store.chain(c, num)):
                continue
            found.append({"id": num, "title": title, "by": self.store.newest(c, num)})
        return found[:10]

    def op_areas(self, r):
        project, (offset, limit) = required(r, "project", str), self.page(r)
        with self.store.read() as c:
            own, common = self.store.lookup(c, project)[1]
            counts = {}
            for area in area_map(c, own, common):
                if area["count"]:
                    counts[area["path"]] = counts.get(area["path"], 0) + area["count"]
            open_now = dict(c.execute("SELECT kind, count(*) FROM audit a WHERE project_id = ? AND kind IN "
                                      "('finding', 'doubt') AND NOT " + CLOSED + " GROUP BY kind", (own,)))
        paths = sorted(counts)
        return {"areas": [{"path": p, "count": counts[p]} for p in paths[offset:offset + limit]], "total": len(paths),
                "findings": open_now.get("finding", 0), "doubts": open_now.get("doubt", 0)}

    def op_records(self, r):
        project, (offset, limit) = required(r, "project", str), self.page(r)
        area, task, q = value_of(r, "area", str), value_of(r, "task", int), value_of(r, "q", str, "")
        store = self.store
        with store.read() as c:
            own, ids = store.lookup(c, project)
            sql = ("FROM knowledge k JOIN current cur ON cur.id = k.id JOIN area a ON a.id = k.area_id "
                   "WHERE k.project_id IN (?, ?)")
            args = list(ids)
            if area:
                sql += " AND (a.path = ? OR substr(a.path, 1, ?) = ?)"
                args += [area, len(area) + 1, area + "/"]
            if task is not None:
                sql += " AND k.project_id = ? AND k.task_num = ?"
                args += [own, task]
            if q.strip():
                every = list(dict.fromkeys(re.findall(r"[^\W_]+", q.lower())))
                words = ([w for w in every if w not in STOP] or every)[:QUERY_WORDS]
                passing = {i for i, in c.execute("SELECT k.id " + sql, args)}
                found = []
                for joiner in (" AND ", " OR "):
                    if words and len(found) < 3:
                        match = joiner.join('"%s"%s' % (w, "*" if len(w) >= 3 else "") for w in words)
                        found = ranked(c, store, match, lambda num, owner: num in passing)
                total = len(found)
                page = [num for _, num in sorted(found, reverse=True)[offset:offset + limit]]
            else:
                total = c.execute("SELECT count(*) " + sql, args).fetchone()[0]
                page = [i for i, in c.execute("SELECT k.id %s ORDER BY k.id DESC LIMIT ? OFFSET ?" % sql,
                                              args + [limit, offset])]
            doubted = doubted_records(c)
            records = [dict(record_fields(c, num), doubt=num in doubted) for num in page]
        return {"total": total, "records": records}

    def op_record(self, r):
        project = required(r, "project", str)
        value = required(r, "id", str) if isinstance(r.get("id"), str) else required(r, "id", int)
        result = self.store.open(project, [value], history=True)
        if not result["records"]:
            raise Refused("K%d not found" % result["missing"][0])
        record = result["records"][0]
        links = {e["id"]: {"id": e["id"], "title": e["title"], "kind": e["kind"]} for e in record["links"]}
        return {"record": {
            **{name: record[name] for name in ("id", "kind", "title", "short", "full", "area", "task", "author",
                                               "created", "doubt", "sources")},
            "replaced_by": record["superseded_by"], "links": list(links.values()),
            "history": [{n: h[n] for n in ("id", "title", "created", "reason")} for h in record["history"]]}}

    def op_audit(self, r):
        project, (offset, limit) = required(r, "project", str), self.page(r)
        task, only_open = value_of(r, "task", int), value_of(r, "open", bool)
        is_open = "(a.kind IN ('finding', 'doubt') AND NOT %s)" % CLOSED
        with self.store.read() as c:
            sql = "FROM audit a LEFT JOIN area x ON x.id = a.area_id WHERE a.project_id = ?"
            args = [self.store.lookup(c, project)[0]]
            if task is not None:
                sql += " AND a.task_num = ?"
                args.append(task)
            if only_open is not None:
                sql += " AND " + ("" if only_open else "NOT ") + is_open
            total = c.execute("SELECT count(*) " + sql, args).fetchone()[0]
            names = ("id", "kind", "title", "body", "area", "task", "author", "created", "open")
            rows = c.execute("SELECT a.id, a.kind, a.title, a.body, x.path, a.task_num, a.author, a.created, %s %s "
                             "ORDER BY a.id DESC LIMIT ? OFFSET ?" % (is_open, sql), args + [limit, offset])
            entries = [dict(zip(names, row[:-1] + (bool(row[-1]),))) for row in rows]
        return {"total": total, "entries": entries}

    # -- connections

    def answer(self, connection, handler):
        """One line in, one line out."""
        import json
        deadline, data = time.monotonic() + READ_TIMEOUT, bytearray()
        try:
            while b"\n" not in data and len(data) <= MESSAGE:
                connection.settimeout(max(0.01, deadline - time.monotonic()))
                part = connection.recv(65536)
                if not part:
                    break
                data += part
            line = bytes(data.partition(b"\n")[0])
            if len(line) >= MESSAGE:
                request = None
                problem = "the request is larger than 64 KB"
            else:
                problem = "the request is not one line of JSON"
                try:
                    request = json.loads(line.decode("utf-8"))
                except (ValueError, RecursionError):
                    request = None
            if isinstance(request, dict):
                reply = handler(request)
            else:
                reply = {"ok": False, "error": problem, "text": problem, "retry": False}
            connection.settimeout(READ_TIMEOUT)
            connection.sendall(fitted(reply))
            if len(data) > MESSAGE:    # read the rest away, so that the answer is not lost with the connection
                connection.shutdown(1)
                while time.monotonic() < deadline and connection.recv(65536):
                    pass
        except OSError:
            pass    # the other side is gone or too slow
        except Exception as error:
            self.report("connection failed", error)
        finally:
            connection.close()

    def nightly(self, stop):
        """A backup now if the newest daily copy is older than a day, then every night."""
        folder = os.path.join(os.path.dirname(self.store.path), "backups")
        try:
            newest = max(os.path.getmtime(os.path.join(folder, n)) for n in os.listdir(folder)
                         if re.fullmatch(r"know-\d{4}-\d\d-\d\d\.db", n))
        except (OSError, ValueError):
            newest = 0
        due = time.time() if time.time() - newest > 86400 else next_night(time.time())
        while True:
            while time.time() < due:    # short steps: the clock of the Pi may jump
                if stop.wait(max(0.05, min(600.0, due - time.time()))):
                    return
            try:
                self.backup()
            except Exception:
                pass    # reported, and ping shows it
            due = next_night(time.time())


def next_night(now):
    day_of = time.localtime(now)
    for ahead in (0, 1, 2):
        moment = time.mktime((day_of.tm_year, day_of.tm_mon, day_of.tm_mday + ahead) + NIGHT + (0, 0, 0, -1))
        if moment > now:
            return moment


def serve(folder, admin=None, tools=None):
    """Runs until SIGTERM or until stdin ends: the bot holds that pipe, so the service goes with the bot.

    admin, tools: existing folders for the two sockets, which their group may then use (containers). Their owner
    and mode are not ours to set.
    """
    import fcntl
    import select
    import signal
    import socket
    import threading
    folder = os.path.abspath(folder)
    os.umask(0o077)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    private(folder, 0o700)
    alone = os.open(os.path.join(folder, "serve.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(alone, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(alone)
        raise Refused("another knowledge service already runs on this folder")
    wake, woken = os.pipe()
    os.set_blocking(woken, False)
    signal.set_wakeup_fd(woken)
    for number_of in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number_of, lambda *_: None)
    store = Store(os.path.join(folder, "know.db"))
    service = Service(store)
    listeners = {}
    for where, name, handler in ((admin or folder, "admin.sock", service.admin_request),
                                 (tools or folder, "run.sock", service.run_request)):
        path = os.path.join(os.path.abspath(where), name)
        if os.path.lexists(path):
            os.unlink(path)    # stale: the lock says nobody else serves here
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(path)
        os.chmod(path, 0o660 if admin else 0o600)
        listener.listen(64)
        listeners[listener] = handler
    stop, slots, running = threading.Event(), threading.BoundedSemaphore(CONNECTIONS), set()
    threading.Thread(target=service.nightly, args=(stop,), daemon=True).start()

    def work(connection, handler):
        try:
            service.answer(connection, handler)
        finally:
            running.discard(threading.current_thread())
            slots.release()

    watched = list(listeners) + [wake, 0]
    while True:
        ready = select.select(watched, [], [])[0]
        if wake in ready or 0 in ready and not os.read(0, 4096):
            break
        for listener in ready:
            if listener not in listeners:
                continue
            connection = listener.accept()[0]
            if not slots.acquire(timeout=0.5):
                try:
                    connection.settimeout(1)
                    connection.sendall(encoded({"ok": False, "error": "service busy", "text": "service busy, try again",
                                                "retry": True}))
                except OSError:
                    pass
                connection.close()
                continue
            thread = threading.Thread(target=work, args=(connection, listeners[listener]), daemon=True)
            running.add(thread)
            thread.start()
    stop.set()
    for listener in listeners:
        listener.close()
    for thread in list(running):
        thread.join(2)
    with store.lock:    # no write is cut in half
        store.close()
    os.close(alone)


# ---------------------------------------------------------------- MCP shim (stdio; holds no data and no rights)

MCP_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
SHIM_WAIT = 3.0


def ask_service(path, request):
    """The answer of the service, or None if it is not there in time."""
    import json
    import socket
    deadline = time.monotonic() + SHIM_WAIT
    try:
        line = json.dumps(request).encode("ascii") + b"\n"
        if len(line) > 64 * 1024:
            return {"ok": False, "text": "the request is larger than 64 KB, send less text"}
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(SHIM_WAIT)
            connection.connect(path)
            connection.sendall(line)
            data = bytearray()
            while not data.endswith(b"\n") and len(data) <= 64 * 1024:
                connection.settimeout(max(0.01, deadline - time.monotonic()))
                part = connection.recv(65536)
                if not part:
                    break
                data += part
        answer = json.loads(data.decode("utf-8"))
        return answer if isinstance(answer, dict) and isinstance(answer.get("text"), str) else None
    except (OSError, ValueError, RecursionError):
        return None


def mcp_answer(message):
    """The reply to one JSON-RPC message, or None for notifications and replies."""
    def error(code, text, ident=None):
        return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": text}}
    if not isinstance(message, dict):
        return error(-32600, "invalid request")
    method, ident = message.get("method"), message.get("id")
    if "id" not in message or method is None and ("result" in message or "error" in message):
        return None
    if not isinstance(method, str) or not isinstance(ident, (str, int, float, type(None))):
        return error(-32600, "invalid request")
    params = message.get("params") if isinstance(message.get("params"), dict) else {}
    if method == "initialize":
        asked = params.get("protocolVersion")
        result = {"protocolVersion": asked if asked in MCP_VERSIONS else MCP_VERSIONS[-1],
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "know", "version": str(PROTOCOL)}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        name, args = params.get("name"), params.get("arguments")
        if name not in HINTS:
            answer = {"ok": False, "text": "unknown tool; there are: " + ", ".join(HINTS)}
        else:
            answer = ask_service(os.environ.get("KB_SOCKET", ""),
                                 {"key": os.environ.get("KB_KEY", ""), "tool": name, "arguments": args})
        if answer is None:
            answer = {"ok": True, "text": UNREACHABLE}
        result = {"content": [{"type": "text", "text": answer["text"]}], "isError": not answer.get("ok")}
    else:
        return error(-32601, "method not found", ident)
    return {"jsonrpc": "2.0", "id": ident, "result": result}


def mcp():
    import json
    while True:
        line = sys.stdin.buffer.readline(1 << 20)
        if not line:
            return
        if not line.strip():
            continue
        try:
            try:
                message = json.loads(line.decode("utf-8"))
            except (ValueError, RecursionError):
                reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
            else:
                reply = mcp_answer(message)
        except Exception as problem:    # never die on odd input
            print("kb: shim: %s" % type(problem).__name__, file=sys.stderr)
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32603, "message": "internal error"}}
        if reply:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


# ---------------------------------------------------------------- command line

USAGE = """usage: kb.py --check --dir DIR
       kb.py --restore FILE --dir DIR     (stop the service first)
       kb.py --measure
       kb.py --serve --dir DIR            (the service; ends when stdin ends)
             [--admin-dir A --tools-dir T] (both or none: the sockets go there, for their group)
       kb.py --mcp                        (tools for Claude; KB_SOCKET and KB_KEY)"""
VOCABULARY = """queue session limit resume worker commit message button keyboard token update install service socket
backup restore search index record area task roadmap budget usage window reset retry timeout process thread lock
file folder project branch remote hook rule approval request answer card menu page setting profile model effort
prompt style voice audio upload download cache cleanup delete archive history log audit finding check verify test
deploy release version schema migration trigger column table query ranking link source comment decision pitfall""".split()


def fake_record(random, serial):
    a, b, c, d, e, f = (random.choice(VOCABULARY) for _ in range(6))
    title = "The %s of the %s waits for a %s (%d)" % (a, b, c, serial)
    short = "When the %s is %s, the %s must not %s the %s before the %s is done." % (a, b, c, d, e, f)
    full = " ".join("It is kept in the %s so that a %s can %s it after the %s." % tuple(
        random.choice(VOCABULARY) for _ in range(4)) for _ in range(random.randint(1, 5)))
    return title, short, full


def measure(records=5000, rounds=200):
    """{name: (p50, p95)} in ms, on a temporary database."""
    import random as module
    import tempfile
    random = module.Random(1)
    areas = list(SEEDS) + ["backend/queue", "interface/menu"]
    with tempfile.TemporaryDirectory() as folder:
        store = Store(os.path.join(folder, "know.db"))
        with store.write() as c:    # filled directly: save() would refuse the similar ones
            pid = store.project_id(c, "demo")
            area_ids = [store.area_id(c, pid, a, "bot", True)[0] for a in areas]
            now = int(time.time())
            for n in range(1, records + 1):
                title, short, full = fake_record(random, n)
                c.execute("INSERT INTO knowledge(project_id, area_id, kind, title, short, full, task_num, author, "
                          "created) VALUES (?, ?, ?, ?, ?, ?, ?, 'claude', ?)",
                          (pid, random.choice(area_ids), random.choice(KINDS), title, short, full, n % 60,
                           now - random.randint(0, 200 * 86400)))
                if n > 1:
                    for other in set(random.randint(1, n - 1) for _ in range(random.choice((0, 1, 2)))):
                        c.execute("INSERT INTO link VALUES (?, ?, 'related', '', 'claude', ?)", (n, other, now))
        times = {"find": [], "open": [], "save": []}

        def timed(name, call):
            start = time.perf_counter()
            call()
            times[name].append((time.perf_counter() - start) * 1000)
        for n in range(rounds):
            q = " ".join(random.sample(VOCABULARY, random.randint(2, 5)))
            timed("find", lambda: store.find("demo", q, boost_task=n % 60, boost_areas=["backend"]))
            timed("open", lambda: store.open("demo", [random.randint(1, records) for _ in range(3)]))
            title, short, full = fake_record(random, records + n)
            timed("save", lambda: store.save("demo", title, short, full, random.choice(areas), "fact", "claude",
                                             distinct=True))
        store.close()
        times.update(measure_processes(folder, rounds, random))
    return {name: (sorted(t)[len(t) // 2], sorted(t)[int(len(t) * 0.95)]) for name, t in times.items()}


def measure_processes(folder, rounds, random):
    """A find through the run socket of a real service, and the start of the shim."""
    import json
    import subprocess
    script = os.path.abspath(__file__)
    service = subprocess.Popen([sys.executable, "-I", script, "--serve", "--dir", folder], stdin=subprocess.PIPE)
    times = {"socket": [], "shim": []}
    try:
        admin, run = os.path.join(folder, "admin.sock"), os.path.join(folder, "run.sock")
        request = {"op": "register", "key": "measure", "project": "demo", "role": "work", "task": 3}
        for _ in range(200):
            if os.path.exists(run):
                break
            time.sleep(0.05)
        ask_line(admin, request)
        for _ in range(rounds):
            q = " ".join(random.sample(VOCABULARY, random.randint(2, 5)))
            start = time.perf_counter()
            ask_line(run, {"key": "measure", "tool": "find", "arguments": {"q": q}})
            times["socket"].append((time.perf_counter() - start) * 1000)
        hello = "".join(json.dumps({"jsonrpc": "2.0", "id": n, "method": m}) + "\n"
                        for n, m in enumerate(("initialize", "tools/list")))
        for _ in range(20):
            start = time.perf_counter()
            shim = subprocess.Popen([sys.executable, "-I", script, "--mcp"], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE)
            shim.stdin.write(hello.encode())
            shim.stdin.flush()
            shim.stdout.readline()
            shim.stdout.readline()
            times["shim"].append((time.perf_counter() - start) * 1000)
            shim.communicate()
    finally:
        service.communicate()
    return times


def ask_line(path, request):
    """One request to a socket of the service."""
    import json
    import socket
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(10)
        connection.connect(path)
        connection.sendall(json.dumps(request).encode() + b"\n")
        with connection.makefile("rb") as stream:
            return json.loads(stream.readline())


def main(argv):
    def option(name):
        return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else None
    folder, source = option("--dir"), option("--restore")
    admin, tools = option("--admin-dir"), option("--tools-dir")
    split = "--admin-dir" in argv or "--tools-dir" in argv
    try:
        if "--mcp" in argv:
            mcp()
        elif "--serve" in argv and folder and (not split or admin and tools):
            serve(folder, admin, tools)
        elif "--measure" in argv:
            for name, (p50, p95) in measure().items():
                print("%-6s p50 %6.1f ms   p95 %6.1f ms" % (name, p50, p95))
        elif "--check" in argv and folder:
            version, counts = check_file(os.path.join(folder, "know.db"))
            print("ok, version %d: %s" % (version, ", ".join("%s %d" % p for p in counts.items())))
        elif source and folder:
            kept = restore(source, os.path.join(folder, "know.db"))
            print("restored" + (", the replaced file is " + kept if kept else ""))
        else:
            print(USAGE, file=sys.stderr)
            return 2
    except (Refused, OSError) as error:
        print(getattr(error, "text", error), file=sys.stderr)
        return 1
    except Exception as error:    # a damaged database, for one: the kind of error, never contents
        print("kb: failed: %s" % type(error).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
