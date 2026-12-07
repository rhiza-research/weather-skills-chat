"""Index chat text for search on Postgres.

Each chat row gets `search_tsv`, the words of its title and of every message in
its history, kept current by a trigger. SQLite keeps searching with LIKE.

Revision ID: a9b0c1d2e3f4
Revises: f8a9b0c1d2e3
Create Date: 2026-12-07 00:00:00.000000

"""

from alembic import op

revision = "a9b0c1d2e3f4"
down_revision = "f8a9b0c1d2e3"
branch_labels = None
depends_on = None

BACKFILL_BATCH = 200

# Both the indexed text and the typed query go through this, so they split into
# the same words whatever the database locale. Without it the text parser skips
# tool-call blocks as HTML tags and keeps file names and paths as single words.
WORDS_ONLY = r"regexp_replace(%s, '[^[:alnum:]]+', ' ', 'g')"

SEARCH_TEXT = r"""
CREATE OR REPLACE FUNCTION chat_search_text(title text, chat json) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
  SELECT {words_only}
  FROM (
    SELECT regexp_replace(
      regexp_replace(
        CASE WHEN json_typeof(chat -> 'history' -> 'messages') = 'object' THEN coalesce(
          (SELECT string_agg(m.value ->> 'content', ' ')
           FROM json_each(chat -> 'history' -> 'messages') m), '')
        ELSE '' END
        -- The title goes last: an oversized chat is indexed from its end.
        || ' ' || coalesce(title, ''),
        -- Inline images are most of the stored text and hold no words.
        'data:[a-z/+.-]+;base64,[A-Za-z0-9+/=]+', ' ', 'g'),
      -- Tool output keeps its newlines as a backslash and a letter.
      '\\+[nrt]', ' ', 'g') AS raw
  ) t
$$
""".format(words_only=WORDS_ONLY % "raw")

# A chat matches when it has a word starting with each word typed.
SEARCH_QUERY = r"""
CREATE OR REPLACE FUNCTION chat_search_query(typed text) RETURNS tsquery
LANGUAGE sql IMMUTABLE AS $$
  SELECT to_tsquery('simple', string_agg(word || ':*', ' & '))
  FROM regexp_split_to_table({words_only}, ' ') word
  WHERE word <> ''
$$
""".format(words_only=WORDS_ONLY % "typed")

# The index must never stop a chat from saving. A tsvector holds about 1 MB of
# distinct words, so an oversized chat keeps the newest text that fits, and a
# chat whose text cannot be read at all is saved unindexed.
TRIGGER_FUNCTION = r"""
CREATE OR REPLACE FUNCTION chat_search_tsv_update() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  body text;
  keep int;
BEGIN
  body := chat_search_text(NEW.title, NEW.chat);
  keep := length(body);
  LOOP
    BEGIN
      NEW.search_tsv := to_tsvector('simple', right(body, keep));
      EXIT;
    EXCEPTION WHEN program_limit_exceeded THEN
      keep := keep / 2;
    END;
  END LOOP;
  IF keep < length(body) THEN
    RAISE WARNING 'chat %: search covers only its last % characters', NEW.id, keep;
  END IF;
  RETURN NEW;
EXCEPTION WHEN OTHERS THEN
  RAISE WARNING 'chat %: not indexed for search: %', NEW.id, SQLERRM;
  NEW.search_tsv := ''::tsvector;
  RETURN NEW;
END
$$
"""


def _run(sql):
    # Not op.execute: text() would read the colons in the SQL as parameters.
    # The driver reads a single % as a placeholder.
    return op.get_bind().exec_driver_sql(sql.replace("%", "%%"))


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return

    # Every statement commits on its own and can run again, so the table is
    # never locked for the length of the backfill while the old pod still serves.
    with op.get_context().autocommit_block():
        for statement in (SEARCH_TEXT, SEARCH_QUERY, TRIGGER_FUNCTION):
            _run(statement)
        _run("ALTER TABLE chat ADD COLUMN IF NOT EXISTS search_tsv tsvector")
        _run("DROP TRIGGER IF EXISTS chat_search_tsv ON chat")
        _run(
            "CREATE TRIGGER chat_search_tsv BEFORE INSERT OR UPDATE OF title, chat"
            " ON chat FOR EACH ROW EXECUTE FUNCTION chat_search_tsv_update()"
        )
        _run(
            "CREATE INDEX IF NOT EXISTS chat_search_tsv_idx ON chat USING gin (search_tsv)"
        )
        # Setting the title to itself fires the trigger.
        while _run(
            "UPDATE chat SET title = title WHERE id IN"
            f" (SELECT id FROM chat WHERE search_tsv IS NULL LIMIT {BACKFILL_BATCH})"
        ).rowcount:
            pass


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    _run("DROP TRIGGER IF EXISTS chat_search_tsv ON chat")
    _run("ALTER TABLE chat DROP COLUMN IF EXISTS search_tsv")
    _run("DROP FUNCTION IF EXISTS chat_search_tsv_update()")
    _run("DROP FUNCTION IF EXISTS chat_search_query(text)")
    _run("DROP FUNCTION IF EXISTS chat_search_text(text, json)")
