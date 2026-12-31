"""Write a migration for changed tables: python -m scripts.new_migration "what changed" """

import sys

from alembic import command
from alembic.config import Config

from studio.config import ENGINE_DIR

if __name__ == "__main__":
    config = Config()
    config.set_main_option("script_location", str(ENGINE_DIR / "migrations"))
    command.upgrade(config, "head")
    command.revision(config, message=sys.argv[1], autogenerate=True)
