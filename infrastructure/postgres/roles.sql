-- The three roles Plimsoll needs, for a database you operate. Run once, as an
-- administrator, in the database that will hold it:
--
--   OWNER_PASSWORD=... APP_PASSWORD=... psql "$ADMIN_URL" -v ON_ERROR_STOP=1 -f roles.sql
--
-- The passwords come from the environment, where a process list does not show
-- them. psql 15 or later.
--
-- plimsoll_owner  owns the schema. Only the migration job signs in as it.
-- plimsoll_app    is what the API and the worker sign in as. It owns nothing,
--                 so row-level security always applies to it.
-- plimsoll_auth   cannot sign in. It owns the few functions that must look past
--                 one organisation -- finding who is signing in, and clearing
--                 out expired rows -- and nothing else.
--
-- No extension, and no superuser: an administrator who may create roles and owns
-- the database is enough, which is what managed services give you.
\getenv owner_password OWNER_PASSWORD
\getenv app_password APP_PASSWORD

CREATE ROLE plimsoll_owner LOGIN PASSWORD :'owner_password';
CREATE ROLE plimsoll_app   LOGIN PASSWORD :'app_password';
CREATE ROLE plimsoll_auth  NOLOGIN;
GRANT plimsoll_auth TO plimsoll_owner;
-- Handing something to a role takes membership of it, for anyone but a superuser.
GRANT plimsoll_owner TO CURRENT_USER;

SELECT format('ALTER DATABASE %I OWNER TO plimsoll_owner', current_database()) \gexec
ALTER SCHEMA public OWNER TO plimsoll_owner;
GRANT USAGE ON SCHEMA public TO plimsoll_app, plimsoll_auth;
