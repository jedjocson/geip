"""Load the project's .env into os.environ before tests run.

Variables already set in the shell take precedence over the file. ${VAR} references
(e.g. TEST_DATABASE_URL built from GEIP_DB_PASSWORD) are expanded by python-dotenv.
"""
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)
